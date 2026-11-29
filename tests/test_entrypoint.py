"""Exercise the public launcher using isolated projects and client profiles."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "source"


class EntrypointTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".scratch"
        scratch.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="entrypoint-", dir=scratch)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        allowed = {"path", "systemroot", "windir", "comspec", "pathext", "systemdrive"}
        self.env = {k: v for k, v in os.environ.items() if k.lower() in allowed}
        self.env.update(
            HOME=str(self.home), USERPROFILE=str(self.home),
            LOCALAPPDATA=str(self.home / "Local"), APPDATA=str(self.home / "Roaming"),
            TEMP=str(self.root), TMP=str(self.root), PYTHONDONTWRITEBYTECODE="1",
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0", PYTHONUTF8="1",
        )
        self.project = self.root / "project"
        self.project.mkdir()
        result = subprocess.run(
            ["git", "init", "--quiet", "--template=", str(self.project)],
            env=self.env, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args, input_text=None):
        return subprocess.run(
            [sys.executable, "-B", str(SOURCE / "devsuite.py"), *map(str, args)],
            cwd=self.project, env=self.env, input=input_text,
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in self.root.rglob("*") if path.is_file()
        }

    def dsh_preset_profile(self):
        profile = self.home / ".dsh" / "profiles" / "daily"
        profile.mkdir(parents=True)
        (profile / "package.json").write_text('{"dsh":{"profile":{"bundles":[]}}}', encoding="utf-8")
        patch = [{"insert": [{"id": "preset", "name": "@deepseek-ai/dsh-agent-preset", "config": {
            "id": "standard", "plugins": [
                {"id": "skills", "name": "@deepseek-ai/dsh-skill-filesystem", "config": {}},
            ],
        }}]}]
        (profile / "cordis.patch.yml").write_text(json.dumps(patch), encoding="utf-8")
        self.env["PATH"] = ""
        return profile

    def test_menu_prepare_declined_leaves_project_and_profiles_unchanged(self):
        before = self.snapshot()
        result = self.run_cli(input_text=f"3\n{self.project}\nn\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIn('"status": "preview"', result.stdout)
        self.assertIn("取消", result.stdout)

    def test_skills_requires_explicit_selection_and_profile_without_writes(self):
        before = self.snapshot()
        result = self.run_cli("skills", "--target", "claude", "--apply")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("--skill", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_cli_exposes_selected_profile_and_drift_guard(self):
        before = self.snapshot()
        for action, required in (
            ("inventory", ("--client", "--profile", "--skill", "--mcp")),
            ("prepare", ("--review", "--plan-id")),
            ("enroll", ("--profile", "--runtime-dir", "--portable-reference", "--plan-id")),
            ("disable", ("--client", "--profile", "--plan-id")),
        ):
            with self.subTest(action=action):
                result = self.run_cli(action, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                for option in required:
                    self.assertIn(option, result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_inventory_help_explains_dsh_profile_and_runtime(self):
        before = self.snapshot()
        result = self.run_cli("inventory", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--dsh-runtime", result.stdout)
        self.assertIn("--dsh-preset", result.stdout)
        self.assertIn("不证明当前会话", result.stdout)
        self.assertIn("profiles/<name>", result.stdout)
        self.assertIn("DSH 主目录", result.stdout)
        self.assertIn("只读", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_dsh_runtime_option_is_not_silently_ignored_for_another_client(self):
        before = self.snapshot()
        result = self.run_cli("inventory", "--client", "claude", "--profile", self.home / "claude",
                              "--dsh-runtime", self.root / "runtime")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn('"status": "observed"', result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_inventory_dsh_normalizes_the_explicit_runtime_without_starting_it(self):
        profile = self.home / ".dsh" / "profiles" / "daily"
        profile.mkdir(parents=True)
        (profile / "package.json").write_text('{"dsh":{"profile":{"bundles":[]}}}', encoding="utf-8")
        runtime = self.root / "runtime"
        runtime.mkdir()
        (runtime / "package.json").write_text(
            '{"name":"@deepseek-ai/dsh","version":"0.2.2-rc.5"}', encoding="utf-8")
        self.env["PATH"] = ""
        before = self.snapshot()
        result = self.run_cli("inventory", "--client", "dsh", "--profile", profile,
                              "--dsh-runtime", "../runtime/.")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["dsh"]["runtime"]["path"], str(runtime.resolve()))
        self.assertEqual(report["dsh"]["runtime"]["version"], "0.2.2-rc.5")
        self.assertEqual(report["dsh"]["runtime"]["active"], "unknown")
        self.assertTrue(report["read_only"])
        self.assertEqual(self.snapshot(), before)

    def test_inventory_dsh_preserves_the_explicit_preset_id(self):
        profile = self.dsh_preset_profile()
        before = self.snapshot()
        result = self.run_cli("inventory", "--client", "dsh", "--profile", profile,
                              "--dsh-preset", "standard")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["dsh"]["selected_preset"], "standard")
        self.assertEqual(report["dsh"]["requested_preset"], "standard")
        self.assertEqual(report["dsh"]["preset_active"], "unknown")
        self.assertTrue(report["read_only"])
        self.assertEqual(self.snapshot(), before)

    def test_inventory_dsh_unknown_and_invalid_presets_are_read_only(self):
        profile = self.dsh_preset_profile()
        before = self.snapshot()
        for preset, expected_code in (("missing", 0), ("../outside", 2)):
            with self.subTest(preset=preset):
                result = self.run_cli("inventory", "--client", "dsh", "--profile", profile,
                                      "--dsh-preset", preset)
                self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
                if expected_code == 0:
                    report = json.loads(result.stdout)
                    self.assertEqual(report["dsh"]["requested_preset"], "missing")
                    self.assertIsNone(report["dsh"]["selected_preset"])
                    self.assertEqual(report["dsh"]["preset_active"], "unknown")
                    self.assertTrue(report["read_only"])
                else:
                    self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_menu_enroll_declined_uses_explicit_profile_and_changes_nothing(self):
        before = self.snapshot()
        profile = self.home / "claude"
        runtime = self.root / "runtime"
        result = self.run_cli(input_text=f"4\n{self.project}\n1\n{profile}\n{runtime}\nn\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"status": "preview"', result.stdout)
        self.assertIn("取消", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_menu_skills_declined_only_previews_selected_components(self):
        before = self.snapshot()
        profile = self.home / "claude"
        runtime = self.root / "runtime"
        result = self.run_cli(input_text=f"5\n1\n{profile}\nplan\n{runtime}\nn\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("取消", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_inventory_does_not_guess_client_from_profile_or_require_git(self):
        before = self.snapshot()
        result = self.run_cli("inventory", "--profile", self.home / "chosen", "--project", self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "target_unconfirmed")
        self.assertGreater(len(report["candidates"]), 1)
        self.assertEqual(self.snapshot(), before)

    def test_menu_inventory_checks_only_the_explicit_project(self):
        before = self.snapshot()
        profile = self.home / "claude"
        result = self.run_cli(input_text=f"6\n1\n{profile}\n{self.home}\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
        self.assertEqual(report["target"]["project"], str(self.home.resolve()))
        self.assertNotIn("预设 ID", result.stdout)
        self.assertTrue(report["read_only"])
        self.assertEqual(self.snapshot(), before)

    def test_menu_inventory_blank_project_does_not_use_current_directory(self):
        before = self.snapshot()
        profile = self.home / "claude"
        result = self.run_cli(input_text=f"6\n1\n{profile}\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
        self.assertEqual(report["target"]["profile"], str(profile.resolve()))
        self.assertIsNone(report["target"]["project"])
        self.assertEqual(self.snapshot(), before)

    def test_menu_other_clients_empty_profile_still_cancels(self):
        before = self.snapshot()
        for selection in ("1", "2", "3", "4", "6", "7"):
            with self.subTest(client_selection=selection):
                result = self.run_cli(input_text=f"6\n{selection}\n\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("已取消", result.stdout)
                self.assertNotIn("{", result.stdout)
                self.assertNotIn("项目目录（可选", result.stdout)
                self.assertEqual(self.snapshot(), before)

    def test_menu_dsh_empty_profile_lists_candidates_instead_of_cancelling(self):
        profile = self.home / ".dsh" / "profiles" / "daily"
        profile.mkdir(parents=True)
        (profile / "package.json").write_text('{"dsh":{"profile":{"bundles":[]}}}', encoding="utf-8")
        before = self.snapshot()
        result = self.run_cli(input_text="6\n5\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"status": "target_unconfirmed"', result.stdout)
        report, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
        self.assertTrue(report["read_only"])
        self.assertEqual(report["candidates"], [
            {"client": "dsh", "profile": str(profile.resolve()), "confirmed": False},
        ])
        self.assertIn("DSH 主目录", result.stdout)
        self.assertIn("profiles/<name>", result.stdout)
        self.assertNotIn("预设 ID", result.stdout)
        self.assertNotIn("项目目录（可选", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_menu_dsh_inventory_selects_preset_then_optional_project(self):
        profile = self.dsh_preset_profile()
        before = self.snapshot()
        result = self.run_cli(input_text=f"6\n5\n{profile}\nstandard\n{self.project}\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
        self.assertEqual(report["dsh"]["selected_preset"], "standard")
        self.assertEqual(report["target"]["project"], str(self.project.resolve()))
        self.assertEqual(report["dsh"]["preset_active"], "unknown")
        self.assertIn("预设 ID", result.stdout)
        self.assertTrue(report["read_only"])
        self.assertEqual(self.snapshot(), before)

    def test_menu_dsh_blank_preset_keeps_host_view_and_lists_candidates(self):
        profile = self.dsh_preset_profile()
        before = self.snapshot()
        result = self.run_cli(input_text=f"6\n5\n{profile}\n\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
        self.assertIsNone(report["dsh"]["selected_preset"])
        self.assertNotIn("requested_preset", report["dsh"])
        self.assertEqual([item["id"] for item in report["dsh"]["preset_candidates"]], ["standard"])
        self.assertNotIn("selected_preset", {item["scope"] for item in report["dsh"]["plugins"]})
        self.assertIsNone(report["target"]["project"])
        self.assertTrue(report["read_only"])
        self.assertEqual(self.snapshot(), before)

    def test_skills_cli_installs_only_selection_into_explicit_profile(self):
        profile = self.home / "claude"
        args = ("skills", "--target", "claude", "--profile", profile,
                "--skill", "plan", "--runtime-dir", self.root / "runtime")
        before = self.snapshot()
        preview = self.run_cli(*args)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        plan_id = json.loads(preview.stdout)["plan_id"]
        self.assertEqual(self.snapshot(), before)
        applied = self.run_cli(*args, "--apply", "--plan-id", plan_id)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual([p.name for p in (profile / "skills").iterdir()], ["plan"])
        skill = profile / "skills" / "plan"
        self.assertTrue((skill / "SKILL.md").is_file())
        self.assertTrue(skill.resolve().is_relative_to(self.root / "runtime"))
        self.assertFalse((profile / ".claude.json").exists())

    def test_menu_prepare_confirmed_applies_the_displayed_plan(self):
        result = self.run_cli(input_text=f"3\n{self.project}\ny\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"status": "preview"', result.stdout)
        self.assertIn('"status": "prepared"', result.stdout)
        self.assertTrue((self.project / "docs/project/OVERVIEW.md").is_file())
        self.assertFalse((self.project / ".claude").exists())

    def test_failed_project_preview_never_requests_confirmation(self):
        initialized = subprocess.run(
            ["git", "init", "--bare", "--quiet", "--template=", str(self.home)],
            env=self.env, capture_output=True, timeout=10,
        )
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        before = self.snapshot()
        result = self.run_cli(input_text=f"3\n{self.home}\n\n")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn("确认写入以上范围", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_menu_disable_declined_then_confirmed_only_changes_selected_enrollment(self):
        profiles = {name: self.home / name for name in ("claude", "codex")}
        for client, profile in profiles.items():
            args = ("enroll", "--project", self.project, "--client", client,
                    "--profile", profile, "--runtime-dir", self.root / "runtime")
            preview = self.run_cli(*args)
            self.assertEqual(preview.returncode, 0, preview.stderr)
            applied = self.run_cli(*args, "--apply", "--plan-id", json.loads(preview.stdout)["plan_id"])
            self.assertEqual(applied.returncode, 0, applied.stderr)
        before = self.snapshot()
        result = self.run_cli(input_text=f"7\n{self.project}\n2\n{profiles['codex']}\nn\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        result = self.run_cli(input_text=f"7\n{self.project}\n2\n{profiles['codex']}\ny\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        status = self.run_cli("status", "--project", self.project)
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["clients"], ["claude"])

    def test_menu_cancel_followed_by_end_of_input_exits_cleanly(self):
        before = self.snapshot()
        result = self.run_cli(input_text=f"3\n{self.project}\nn\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("Traceback", result.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows CMD launcher")
    def test_cmd_launcher_success_does_not_display_failure(self):
        before = self.snapshot()
        env = dict(self.env)
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        result = subprocess.run(
            [env.get("COMSPEC", "cmd.exe"), "/d", "/c", "call", str(SOURCE / "开发包.cmd")],
            cwd=self.project, env=env, input="0\n\n", capture_output=True,
            text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("开发便携包", result.stdout)
        self.assertNotIn("操作没有完成", result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_empty_tasks_are_read_only_and_do_not_resume_anything(self):
        before = self.snapshot()
        result = self.run_cli("tasks", "--project", self.project)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["tasks"], [])
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
