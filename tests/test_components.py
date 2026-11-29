"""Component acceptance checks use only isolated client profiles."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

SOURCE = Path(__file__).resolve().parents[1] / "source"


class ComponentAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="suite-components-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.profile = self.root / "profile"
        self.profile.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not any(word in key.lower() for word in ("token", "secret", "password", "api_key"))}
        self.env.update(HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home"),
                        LOCALAPPDATA=str(self.root / "local"), PYTHONDONTWRITEBYTECODE="1",
                        PYTHONIOENCODING="utf-8")
        for key in ("CODEX_HOME", "HERMES_HOME", "CLAUDE_CONFIG_DIR", "PI_CODING_AGENT_DIR", "DSH_PROFILE_DIR"):
            self.env.pop(key, None)

    def run_cli(self, script, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", str(SOURCE / script), *map(str, args)],
                                cwd=SOURCE, env=self.env, capture_output=True, text=True,
                                encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        return json.loads(result.stdout) if expected == 0 else result

    def snapshot(self):
        return {str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in self.root.rglob("*") if path.is_file()}

    def test_selected_profile_nested_skill_identity_and_read_only(self):
        skill = self.profile / "skills" / "engineering" / "plan"
        skill.parent.mkdir(parents=True)
        shutil.copytree(SOURCE / "skills" / "plan", skill)
        other = self.root / "other-profile" / "skills" / "github-auth"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("# Other profile\n", encoding="utf-8")
        before = self.snapshot()
        data = self.run_cli("client_adapters.py", "--client", "hermes", "--profile", self.profile,
                            "--skill", "plan", "--skill", "github-auth")
        self.assertEqual(data["target"]["profile"], str(self.profile.resolve()))
        found = {item["name"]: item for item in data["skills"]}
        self.assertEqual(found["plan"]["presence"], "found")
        self.assertEqual(found["plan"]["identity"], "same_content")
        self.assertEqual(found["plan"]["loaded"], "unknown")
        self.assertEqual(found["github-auth"]["presence"], "not_found_in_checked_scope")
        self.assertEqual(self.snapshot(), before)

    def test_selective_install_preview_is_read_only_and_requires_matching_plan(self):
        before = self.snapshot()
        args = ["--target", "claude", "--profile", self.profile, "--only", "skills", "--skill", "plan",
                "--runtime-dir", self.root / "stable"]
        preview = self.run_cli("sync-suite.py", *args, "--dry-run")
        self.assertEqual([item["entry"] for item in preview["skills"]], ["plan"])
        self.assertEqual(self.snapshot(), before)
        failure = self.run_cli("sync-suite.py", *args, "--plan-id", "outdated", expected=2)
        self.assertIn("预览", failure.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_project_mcp_can_be_configured_but_disabled_without_disclosing_secrets(self):
        project = self.root / "project"
        project.mkdir()
        (project / ".mcp.json").write_text(json.dumps({"mcpServers": {"lantai": {
            "command": "python", "args": ["bridge.py"], "env": {"PRIVATE_TOKEN": "do-not-print-this"}}}}), encoding="utf-8")
        (self.profile / "settings.json").write_text(json.dumps({"disabledMcpjsonServers": ["lantai"]}), encoding="utf-8")
        before = self.snapshot()
        data = self.run_cli("client_adapters.py", "--client", "claude", "--profile", self.profile,
                            "--project", project, "--mcp", "lantai")
        component = data["mcp"][0]
        self.assertTrue(component["configured"])
        self.assertIs(component["enabled"], False)
        self.assertEqual(component["loaded"], "unknown")
        self.assertEqual(component["verified"], "not_run")
        self.assertNotIn("do-not-print-this", json.dumps(data))
        self.assertEqual(self.snapshot(), before)

    def test_stable_skill_survives_removing_extracted_source(self):
        extracted = self.root / "extracted"
        shutil.copytree(SOURCE, extracted, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        script = extracted / "sync-suite.py"
        args = ["--target", "claude", "--profile", self.profile, "--only", "skills", "--skill", "plan",
                "--runtime-dir", self.root / "stable", "--link-mode", "junction" if os.name == "nt" else "symlink"]
        preview = self.run_cli(script, *args, "--dry-run")
        applied = self.run_cli(script, *args, "--plan-id", preview["plan_id"])
        self.assertEqual(applied["status"], "installed")
        entry = self.profile / "skills" / "plan" / "SKILL.md"
        contents = entry.read_bytes()
        stable_root = Path(applied["runtime"]["root"])
        self.assertTrue(stable_root.is_dir())
        self.assertTrue(entry.resolve().is_relative_to(stable_root))
        shutil.rmtree(extracted)
        self.assertEqual(entry.read_bytes(), contents)
        self.assertFalse((self.profile / "skills" / "github-auth").exists())
        def verify():
            checked = subprocess.run([sys.executable, "-B", "-c",
                                      "import json,sys; from pathlib import Path; from runtime_support import verify_runtime; "
                                      "print(json.dumps(verify_runtime(Path(sys.argv[1]),sys.argv[2])))",
                                      str(stable_root), applied["runtime"]["fingerprint"]],
                                     cwd=SOURCE, env=self.env, text=True, encoding="utf-8", capture_output=True, timeout=15)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            return json.loads(checked.stdout)
        self.assertEqual(verify()["integrity"], "passed")
        entry.write_bytes(contents + b"\n# Tampered runtime\n")
        self.assertEqual(verify()["integrity"], "failed")

    def test_nested_existing_skill_is_reused_without_installing_top_level_alias(self):
        existing = self.profile / "skills" / "engineering" / "plan"
        existing.parent.mkdir(parents=True)
        shutil.copytree(SOURCE / "skills" / "plan", existing)
        before = self.snapshot()
        args = ["--target", "hermes", "--profile", self.profile, "--only", "skills", "--skill", "plan", "--portable-reference"]
        preview = self.run_cli("sync-suite.py", *args, "--dry-run")
        self.assertEqual(preview["skills"], [{"entry": "plan", "action": "unchanged"}])
        result = self.run_cli("sync-suite.py", *args, "--plan-id", preview["plan_id"])
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.profile / "skills" / "plan").exists())

    def test_conflicting_and_incomplete_skills_are_not_treated_as_missing(self):
        existing = self.profile / "skills" / "plan"
        existing.mkdir(parents=True)
        args = ["--target", "claude", "--profile", self.profile, "--only", "skills", "--skill", "plan", "--portable-reference"]
        self.run_cli("sync-suite.py", *args, "--dry-run", expected=2)
        (existing / "SKILL.md").write_text("# User-modified plan\n", encoding="utf-8")
        before = self.snapshot()
        self.run_cli("sync-suite.py", *args, "--dry-run", expected=2)
        self.assertEqual(self.snapshot(), before)
        observed = self.run_cli("client_adapters.py", "--client", "claude", "--profile", self.profile, "--skill", "plan")
        self.assertEqual(observed["skills"][0]["identity"], "conflict")

    def test_mcp_install_selects_only_requested_declaration(self):
        args = ["--target", "claude", "--profile", self.profile, "--only", "mcp", "--mcp", "lantai", "--portable-reference"]
        preview = self.run_cli("sync-suite.py", *args, "--dry-run")
        result = self.run_cli("sync-suite.py", *args, "--plan-id", preview["plan_id"])
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["active_verification"], "not_run")
        config = json.loads((self.profile / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(set(config["mcpServers"]), {"lantai"})
        self.assertFalse((self.profile / "skills").exists())

    def test_unconfirmed_or_unsupported_profile_never_reports_missing(self):
        before = self.snapshot()
        result = self.run_cli("client_adapters.py", "--client", "codex")
        self.assertEqual(result["status"], "target_unconfirmed")
        observed = self.run_cli("client_adapters.py", "--client", "workbuddy", "--profile", self.profile)
        self.assertFalse(observed["capabilities"]["component_write"])
        self.assertEqual({item["presence"] for item in observed["skills"]}, {"unknown"})
        self.assertEqual({item["presence"] for item in observed["mcp"]}, {"unknown"})
        self.assertEqual(self.snapshot(), before)

    def test_codex_shared_skills_are_observed_and_not_written_as_profile_local(self):
        shared = Path(self.env["USERPROFILE"]) / ".agents" / "skills" / "plan"
        shared.parent.mkdir(parents=True)
        shutil.copytree(SOURCE / "skills" / "plan", shared)
        data = self.run_cli("client_adapters.py", "--client", "codex", "--profile", self.profile, "--skill", "plan")
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertEqual(data["skills"][0]["identity"], "same_content")
        before = self.snapshot()
        result = self.run_cli("sync-suite.py", "--target", "codex", "--profile", self.profile,
                              "--only", "skills", "--skill", "github-auth", "--portable-reference", "--dry-run", expected=2)
        self.assertIn("共享", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_enabled_native_plugin_is_reused_and_uncertain_plugin_blocks_supplement(self):
        plugin = self.profile / "plugins" / "native-plugin"
        skill = plugin / "skills" / "plan"
        skill.parent.mkdir(parents=True)
        shutil.copytree(SOURCE / "skills" / "plan", skill)
        (plugin / ".claude-plugin").mkdir()
        metadata = plugin / ".claude-plugin" / "plugin.json"
        metadata.write_text(json.dumps({"name": "native-plugin", "skills": ["skills/plan"]}), encoding="utf-8")
        (self.profile / "settings.json").write_text(json.dumps({"enabledPlugins": {"native-plugin@local": True}}), encoding="utf-8")
        (self.profile / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {
            "native-plugin@local": [{"installPath": str(plugin)}]}}), encoding="utf-8")
        observed = self.run_cli("client_adapters.py", "--client", "claude", "--profile", self.profile, "--skill", "plan")
        self.assertEqual(observed["skills"][0]["identity"], "same_content")
        args = ["--target", "claude", "--profile", self.profile, "--only", "skills", "--skill", "plan", "--portable-reference"]
        preview = self.run_cli("sync-suite.py", *args, "--dry-run")
        self.assertEqual(preview["skills"][0]["action"], "unchanged")
        self.assertFalse((self.profile / "skills").exists())
        metadata.write_text(json.dumps({"name": "native-plugin"}), encoding="utf-8")
        result = self.run_cli("sync-suite.py", *args, "--dry-run", expected=2)
        self.assertIn("原生插件", result.stderr)

    def test_component_change_after_preview_does_not_write_old_mcp_plan(self):
        extracted = self.root / "extracted"
        shutil.copytree(SOURCE, extracted, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        script = extracted / "sync-suite.py"
        args = ["--target", "claude", "--profile", self.profile, "--only", "mcp", "--mcp", "lantai", "--portable-reference"]
        preview = self.run_cli(script, *args, "--dry-run")
        bridge = extracted / "bridge" / "lantai_mcp_bridge.py"
        bridge.write_bytes(bridge.read_bytes() + b"\n# Modified after preview\n")
        self.run_cli(script, *args, "--plan-id", preview["plan_id"], expected=2)
        self.assertFalse((self.profile / ".claude.json").exists())

    def test_runtime_verifier_handles_nonobject_receipt_as_failed_integrity(self):
        runtime = self.root / "broken-runtime"
        runtime.mkdir()
        receipt = runtime / ".suite-runtime.json"
        for text in ("[]", "null", "7", '"unexpected"'):
            with self.subTest(text=text):
                receipt.write_text(text, encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", "-c",
                                         "import json,sys; from pathlib import Path; from runtime_support import verify_runtime; "
                                         "print(json.dumps(verify_runtime(Path(sys.argv[1]),'0'*64)))", str(runtime)],
                                        cwd=SOURCE, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["integrity"], "failed")

    def test_runtime_plan_excludes_private_parent_directories(self):
        source = self.root / "minimal-runtime"
        source.mkdir()
        for name in ("sync-suite.py", "client_adapters.py", "runtime_support.py"):
            (source / name).write_text("# Public runtime fixture\n", encoding="utf-8")
        private = source / "docs" / "secrets" / "settings.json"
        private.parent.mkdir(parents=True)
        private.write_text('{"setting": "private"}', encoding="utf-8")
        metadata = source / "docs" / ".GIT" / "config"
        metadata.parent.mkdir()
        metadata.write_text("fixture metadata\n", encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", "-c",
                                 "import json,sys; from pathlib import Path; from runtime_support import plan_runtime; "
                                 "print(json.dumps(plan_runtime(Path(sys.argv[1]),Path(sys.argv[2]))))",
                                 str(source), str(self.root / "stable")], cwd=SOURCE, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("docs/secrets/settings.json", json.loads(result.stdout)["files"])
        self.assertNotIn("docs/.GIT/config", json.loads(result.stdout)["files"])
        self.assertFalse((self.root / "stable").exists())

    def test_runtime_plan_rejects_embedded_credential_without_echo_or_writes(self):
        source = self.root / "minimal-runtime"
        source.mkdir()
        for name in ("sync-suite.py", "client_adapters.py", "runtime_support.py"):
            (source / name).write_text("# Public runtime fixture\n", encoding="utf-8")
        document = source / "docs" / "example.json"
        document.parent.mkdir()
        credential = "fixture-value-never-print"
        document.write_text(json.dumps({"password": credential}), encoding="utf-8")
        before = self.snapshot()
        result = subprocess.run([sys.executable, "-B", "-c",
                                 "import sys; from pathlib import Path; from runtime_support import plan_runtime; "
                                 "plan_runtime(Path(sys.argv[1]),Path(sys.argv[2]))",
                                 str(source), str(self.root / "stable")], cwd=SOURCE, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(credential, result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_stable_mcp_preview_rejects_dependencies_excluded_from_runtime(self):
        source = self.root / "minimal-runtime"
        source.mkdir()
        for name in ("sync-suite.py", "client_adapters.py", "runtime_support.py"):
            shutil.copyfile(SOURCE / name, source / name)
        excluded = source / ".venv" / "Scripts" / "python.exe"
        excluded.parent.mkdir(parents=True)
        excluded.write_bytes(b"Not an executable; this fixture must never run.\n")
        manifest = source / "manifest.yaml"
        args = ["--target", "claude", "--profile", self.profile, "--only", "mcp", "--mcp", "demo",
                "--runtime-dir", self.root / "stable", "--dry-run"]
        for dependency in ("command", "argument", "cwd"):
            with self.subTest(dependency=dependency):
                server = {"command": sys.executable, "args": []}
                if dependency == "command":
                    server["command"] = str(excluded)
                elif dependency == "argument":
                    server["args"] = [str(excluded)]
                else:
                    server["cwd"] = str(excluded.parent)
                manifest.write_text(json.dumps({"version": 1, "suite_name": "fixture", "mcp_servers": {"demo": server}}),
                                    encoding="utf-8")
                before = self.snapshot()
                result = self.run_cli(source / "sync-suite.py", *args, expected=2)
                self.assertIn("稳定副本", result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_bundle_helper_cannot_collide_with_excluded_private_destination(self):
        private = self.root / "private.conf"
        private.write_text("fixture configuration\n", encoding="utf-8")
        manifest = self.root / "manifest.yaml"
        for helper in ("runtime_support.py", "dsh_observer.py"):
            with self.subTest(helper=helper):
                manifest.write_text(json.dumps({"version": 1, "suite_name": "fixture", "bundle": {"secrets": [
                    {"source": str(private), "destination": helper}]}}), encoding="utf-8")
                before = self.snapshot()
                self.run_cli("sync-suite.py", "--target", "server", "--manifest", manifest,
                             "--output", self.root / "bundle.zip", "--dry-run", expected=2)
                self.assertEqual(self.snapshot(), before)

    def test_stable_mcp_retains_external_interpreter_and_copies_public_bridge(self):
        source = self.root / "minimal-runtime"
        source.mkdir()
        for name in ("sync-suite.py", "client_adapters.py", "runtime_support.py"):
            shutil.copyfile(SOURCE / name, source / name)
        bridge = source / "bridge" / "fixture.py"
        bridge.parent.mkdir()
        bridge.write_text("# This bridge fixture must never run.\n", encoding="utf-8")
        (source / "manifest.yaml").write_text(json.dumps({"version": 1, "suite_name": "fixture", "mcp_servers": {
            "demo": {"command": sys.executable, "args": [str(bridge)]}}}), encoding="utf-8")
        args = ["--target", "claude", "--profile", self.profile, "--only", "mcp", "--mcp", "demo",
                "--runtime-dir", self.root / "stable"]
        preview = self.run_cli(source / "sync-suite.py", *args, "--dry-run")
        result = self.run_cli(source / "sync-suite.py", *args, "--plan-id", preview["plan_id"])
        self.assertEqual(result["status"], "installed")
        config = json.loads((self.profile / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]["demo"]
        self.assertEqual(config["command"], sys.executable)
        installed_bridge = Path(config["args"][0])
        self.assertTrue(installed_bridge.is_relative_to(Path(result["runtime"]["root"])))
        expected = bridge.read_bytes()
        shutil.rmtree(source)
        self.assertTrue(Path(config["command"]).is_file())
        self.assertEqual(installed_bridge.read_bytes(), expected)

    def test_skill_digest_and_discovery_ignore_mixed_case_git_metadata(self):
        skill = self.profile / "skills" / "fixture"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("# Public skill fixture\n", encoding="utf-8")
        def digest():
            result = subprocess.run([sys.executable, "-B", "-c",
                                     "import sys; from pathlib import Path; from client_adapters import skill_digest; "
                                     "print(skill_digest(Path(sys.argv[1])))", str(skill)], cwd=SOURCE, env=self.env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()
        before = digest()
        metadata = skill / ".GIT" / "config"
        metadata.parent.mkdir()
        metadata.write_text("fixture metadata\n", encoding="utf-8")
        hidden = self.profile / "skills" / ".GIT" / "plan"
        hidden.mkdir(parents=True)
        (hidden / "SKILL.md").write_text("# Hidden metadata fixture\n", encoding="utf-8")
        with self.subTest(check="digest"):
            self.assertEqual(digest(), before)
        with self.subTest(check="discovery"):
            observed = self.run_cli("client_adapters.py", "--client", "hermes", "--profile", self.profile, "--skill", "plan")
            self.assertEqual(observed["skills"][0]["presence"], "not_found_in_checked_scope")

    def test_public_bundle_excludes_mixed_case_git_metadata(self):
        skill = self.root / "fixture-skill"
        skill.mkdir()
        (skill / "SKILL.md").write_text("# Public skill fixture\n", encoding="utf-8")
        metadata = skill / ".GIT" / "config"
        metadata.parent.mkdir()
        metadata.write_text("fixture metadata\n", encoding="utf-8")
        manifest = self.root / "manifest.yaml"
        manifest.write_text(json.dumps({"version": 1, "suite_name": "fixture", "skills": [
            {"name": "fixture", "source": str(skill)}]}), encoding="utf-8")
        output = self.root / "bundle.zip"
        self.run_cli("sync-suite.py", "--target", "server", "--manifest", manifest, "--output", output)
        with zipfile.ZipFile(output) as archive:
            self.assertIn("skills/fixture/SKILL.md", archive.namelist())
            self.assertFalse(any(".git" in Path(name).parts for name in map(str.lower, archive.namelist())))

    def test_client_cli_requires_explicit_component_selection(self):
        before = self.snapshot()
        for scope in ("all", "skills", "mcp"):
            with self.subTest(scope=scope):
                result = self.run_cli("sync-suite.py", "--target", "claude", "--profile", self.profile,
                                      "--only", scope, "--portable-reference", "--dry-run", expected=2)
                self.assertIn("--all-components", result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_explicit_all_components_respects_only_scope(self):
        manifest = json.loads((SOURCE / "manifest.yaml").read_text(encoding="utf-8"))
        before = self.snapshot()
        for scope in ("skills", "mcp"):
            with self.subTest(scope=scope):
                preview = self.run_cli("sync-suite.py", "--target", "claude", "--profile", self.profile,
                                       "--all-components", "--only", scope, "--portable-reference", "--dry-run")
                self.assertEqual({item["entry"] for item in preview["skills"]},
                                 {item["name"] for item in manifest["skills"]} if scope == "skills" else set())
                self.assertEqual({item["entry"] for item in preview["mcp"]},
                                 set(manifest["mcp_servers"]) if scope == "mcp" else set())
                self.assertEqual(self.snapshot(), before)

    def test_all_components_rejects_per_component_selection(self):
        before = self.snapshot()
        for flag, name in (("--skill", "plan"), ("--mcp", "lantai")):
            with self.subTest(flag=flag):
                result = self.run_cli("sync-suite.py", "--target", "claude", "--profile", self.profile,
                                      "--all-components", flag, name, "--portable-reference", "--dry-run", expected=2)
                self.assertIn("不能与", result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_server_packaging_rejects_client_all_components_flag(self):
        before = self.snapshot()
        result = self.run_cli("sync-suite.py", "--target", "server", "--all-components", "--output", self.root / "bundle.zip",
                              "--dry-run", expected=2)
        self.assertIn("Server packaging", result.stderr)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
