"""Project onboarding acceptance checks through the public, isolated CLI."""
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
import venv


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "source" / "project" / "project-memory.py"
SCRATCH = ROOT / ".scratch" / "project-scenario-tests"
GIT = shutil.which("git")


class ProjectScenarioTests(unittest.TestCase):
    maxDiff = 4000

    def setUp(self):
        if not GIT:
            self.fail("Git is required for the isolated project scenarios")
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="case-", dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        temporary = self.base / "tmp"
        temporary.mkdir()
        allowed = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE"}
        self.env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        system32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
        self.env.update(
            PATH=os.pathsep.join((str(Path(GIT).parent), str(Path(sys.executable).parent), str(system32))),
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            APPDATA=str(self.home / "AppData" / "Roaming"),
            LOCALAPPDATA=str(self.home / "AppData" / "Local"),
            TEMP=str(temporary),
            TMP=str(temporary),
            TMPDIR=str(temporary),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONUTF8="1",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_OPTIONAL_LOCKS="0",
            GCM_INTERACTIVE="Never",
            HTTP_PROXY="http://127.0.0.1:9",
            HTTPS_PROXY="http://127.0.0.1:9",
            ALL_PROXY="http://127.0.0.1:9",
            NO_PROXY="",
        )
        self.profiles = {
            "claude": self.home / ".claude",
            "codex": self.home / ".codex",
            "pi": self.home / ".pi" / "agent",
            "hermes": self.home / ".hermes",
        }
        for profile in self.profiles.values():
            profile.mkdir(parents=True)
        self.env.update(
            CLAUDE_CONFIG_DIR=str(self.profiles["claude"]),
            CODEX_HOME=str(self.profiles["codex"]),
            PI_CODING_AGENT_DIR=str(self.profiles["pi"]),
            HERMES_HOME=str(self.profiles["hermes"]),
        )
        self.project = self.base / "project"
        self.project.mkdir()
        subprocess.run(
            [GIT, "init", "--quiet", "--template=", str(self.project)],
            env=self.env, capture_output=True, check=True, timeout=15,
        )

    def cli(self, action, *args, project=None, payload=None, code=0, env=None, script=None, interpreter=None):
        selected = project or self.project
        result = subprocess.run(
            [str(interpreter or sys.executable), "-B", str(script or SCRIPT), action, "--project", str(selected), *args],
            cwd=selected, input=payload, env=self.env if env is None else env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def git(self, *args, project=None):
        result = subprocess.run(
            [GIT, "-C", str(project or self.project), *args],
            env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result.stdout

    def snapshot(self, directory=None):
        directory = directory or self.base
        result = {}
        for path in directory.rglob("*"):
            relative = path.relative_to(directory).as_posix()
            if path.is_dir():
                result[relative] = ("directory",)
            else:
                result[relative] = ("file", hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
        return result

    def apply(self, action, *args, project=None):
        preview = self.cli(action, *args, project=project)
        self.assertIsInstance(preview.get("plan_id"), str, preview)
        self.assertTrue(preview["plan_id"], preview)
        return self.cli(action, *args, "--apply", "--plan-id", preview["plan_id"], project=project)

    def enroll(self, client, *, project=None):
        return self.apply(
            "enroll", "--client", client, "--profile", str(self.profiles[client]),
            "--portable-reference", project=project,
        )

    def event(self, client="claude", *, project=None, env=None):
        selected = project or self.project
        payload = json.dumps({"hook_event_name": "SessionStart", "cwd": str(selected)})
        return self.cli(
            "hook", "--client", client, "--profile", str(self.profiles[client]),
            project=selected, payload=payload, env=env,
        )

    def write(self, relative, text, *, project=None):
        path = (project or self.project) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def review(self, roles, *, patches=None, pending=None, conflicts=None, inherited_rules=None, project=None):
        selected = project or self.project
        paths = {path for values in roles.values() for path in values}
        for patch in patches or []:
            paths.update(source["path"] for source in patch["sources"])
        sources = {path: hashlib.sha256((selected / path).read_bytes()).hexdigest() for path in paths}
        payload = {
            "schema": 1,
            "project": str(selected),
            "sources": sources,
            "roles": roles,
            "patches": patches or [],
            "pending": pending or [],
            "conflicts": conflicts or [],
            "inherited_rules": inherited_rules or {},
        }
        path = self.base / "review.json"
        path.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return path

    def test_startup_hook_reads_without_creating_project_materials(self):
        self.enroll("claude")
        before = self.snapshot()
        output = self.event()
        self.assertEqual(self.snapshot(), before, "Startup hooks must not write project or profile files")
        self.assertIn("hookSpecificOutput", output)

    def test_hermes_prepare_only_is_a_read_only_context_operation(self):
        self.enroll("hermes")
        before = self.snapshot()
        self.cli("launch-hermes", "--profile", str(self.profiles["hermes"]), "--prepare-only")
        self.assertEqual(self.snapshot(), before, "Hermes context preparation must not create missing materials")

    def test_prepare_does_not_install_components_or_enroll_a_client(self):
        skill = self.profiles["claude"] / "skills" / "existing-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(b"# Existing skill\n")
        config = self.profiles["claude"] / "settings.json"
        config.write_bytes(b'{"mcpServers":{"existing":{"command":"owner-managed"}}}\n')
        before_home = self.snapshot(self.home)
        self.apply("prepare")
        self.assertEqual(self.snapshot(self.home), before_home)
        for relative in (".claude/settings.local.json", ".codex/hooks.json", ".pi/extensions/suite-project-memory.ts"):
            self.assertFalse((self.project / relative).exists(), relative)
        before_hook = self.snapshot()
        self.assertEqual(self.event(), {})
        self.assertEqual(self.snapshot(), before_hook)

    def test_prepare_preview_has_no_filesystem_side_effects(self):
        before = self.snapshot()
        preview = self.cli("prepare")
        self.assertIsInstance(preview["plan_id"], str)
        self.assertEqual(self.snapshot(), before)

    def test_client_preview_has_no_filesystem_side_effects(self):
        before = self.snapshot()
        preview = self.cli(
            "enroll", "--client", "claude", "--profile", str(self.profiles["claude"]), "--portable-reference",
        )
        self.assertIsInstance(preview["plan_id"], str)
        self.assertEqual(self.snapshot(), before)

    def test_stable_enrollment_rejects_an_interpreter_inside_the_portable_source(self):
        portable = self.base / "portable"
        shutil.copytree(ROOT / "source", portable, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        environment = portable / ".venv"
        venv.EnvBuilder(with_pip=False).create(environment)
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        before = self.snapshot()
        self.cli(
            "enroll", "--client", "claude", "--profile", str(self.profiles["claude"]),
            "--runtime-dir", str(self.base / "stable"),
            script=portable / "project/project-memory.py", interpreter=interpreter, code=2,
        )
        self.assertEqual(self.snapshot(), before, "Reject unstable interpreter dependencies before writing")

    def test_stable_hook_runs_after_the_portable_source_is_moved(self):
        self.apply("prepare")
        note = Path(self.cli("status")["work_memory"])
        note.write_bytes(b"# Paused task\n\nSTABLE_RUNTIME_CONTEXT\n")
        portable = self.base / "portable"
        shutil.copytree(ROOT / "source", portable, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        script = portable / "project/project-memory.py"
        args = (
            "--client", "claude", "--profile", str(self.profiles["claude"]),
            "--runtime-dir", str(self.base / "stable"),
        )
        preview = self.cli("enroll", *args, script=script)
        self.cli("enroll", *args, "--apply", "--plan-id", preview["plan_id"], script=script)
        config = json.loads((self.project / ".claude/settings.local.json").read_text(encoding="utf-8"))
        handler = config["hooks"]["SessionStart"][0]["hooks"][0]
        portable.rename(self.base / "portable-removed")
        self.assertFalse(portable.exists())
        before = self.snapshot()
        result = subprocess.run(
            [handler["command"], *handler["args"]], cwd=self.project, env=self.env,
            input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(self.project)}),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("STABLE_RUNTIME_CONTEXT", context)
        self.assertEqual(self.snapshot(), before, "The registered stable hook must remain read-only after moving the source")

    def test_existing_markdown_requires_review_before_generating_synonyms(self):
        self.write("README.md", "# Application\n\nExisting product scope.\n")
        self.write("CONTRIBUTING.md", "# Contributing\n\nExisting verification instructions.\n")
        self.write("notes/review.md", "# Review\n\nExisting task evidence.\n")
        before = self.snapshot()
        preview = self.cli("prepare")
        self.assertEqual(preview["status"], "needs_review", preview)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.project / "docs/project").exists())

    def test_review_reuses_readme_contributing_and_custom_task_materials(self):
        self.write("README.md", "# Application\n\nExisting product scope.\n")
        self.write("CONTRIBUTING.md", "# Contributing\n\nExisting verification instructions.\n")
        self.write("notes/review.md", "# Review\n\nExisting task evidence.\n")
        self.write("AGENTS.md", "# Project rules\n\nRead the existing project materials.\n")
        originals = {path: (self.project / path).read_bytes() for path in (
            "README.md", "CONTRIBUTING.md", "notes/review.md", "AGENTS.md",
        )}
        review = self.review({
            "overview": ["README.md"], "development": ["CONTRIBUTING.md"],
            "tasks": ["notes/review.md"], "rules": ["AGENTS.md"],
        })
        self.apply("prepare", "--review", str(review))
        for relative, content in originals.items():
            self.assertEqual((self.project / relative).read_bytes(), content, relative)
        self.assertFalse((self.project / "docs/project").exists())
        context = self.cli("context")["context"]
        for relative in ("README.md", "CONTRIBUTING.md", "notes/review.md"):
            self.assertIn(relative, context)
        for relative in ("docs/project/OVERVIEW.md", "docs/project/DEVELOPMENT.md", "docs/project/TASKS.md"):
            self.assertNotIn(relative, context)

    def test_review_does_not_force_unselected_document_roles(self):
        self.write("handbook/project.md", "# Existing project\n\nThe project already has its own handbook.\n")
        review = self.review({"overview": ["handbook/project.md"]}, pending=["Verification command is not confirmed."])
        original = (self.project / "handbook/project.md").read_bytes()
        self.apply("prepare", "--review", str(review))
        self.assertEqual((self.project / "handbook/project.md").read_bytes(), original)
        self.assertFalse((self.project / "docs/project").exists())
        self.assertIn("handbook/project.md", self.cli("context")["context"])

    def test_review_applies_only_the_approved_document_patch(self):
        document = self.write("README.md", "# Application\n\nUsers can list tasks.\n")
        unselected = self.write("owner.txt", "This file is outside the approved patch.\n")
        source_hash = hashlib.sha256(document.read_bytes()).hexdigest()
        expected = "# Application\n\n## Known behavior\n\nUsers can list tasks.\n"
        review = self.review({"overview": ["README.md"]}, patches=[{
            "path": "README.md", "before_sha256": source_hash, "text": expected,
            "sources": [{"path": "README.md", "sha256": source_hash, "lines": [1, 3]}],
        }])
        before_home = self.snapshot(self.home)
        self.apply("prepare", "--review", str(review))
        self.assertEqual(document.read_bytes(), expected.encode("utf-8"))
        self.assertEqual(unselected.read_bytes(), b"This file is outside the approved patch.\n")
        self.assertEqual(self.snapshot(self.home), before_home)
        self.assertFalse((self.project / "docs/project").exists())

    def test_selected_subdirectory_does_not_initialize_the_repository_root(self):
        selected = self.project / "apps" / "selected"
        selected.mkdir(parents=True)
        sibling = self.write("apps/other/owner.txt", "Do not touch this application.\n")
        original_sibling = sibling.read_bytes()
        self.apply("prepare", project=selected)
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertFalse((self.project / "docs").exists())
        self.assertTrue((selected / "docs/project/OVERVIEW.md").is_file())
        self.assertEqual(sibling.read_bytes(), original_sibling)
        status = self.cli("status", project=selected)
        self.assertEqual(Path(status["project"]), selected)
        self.assertEqual(Path(status["git_root"]), self.project)

    def test_subdirectory_inherited_rules_require_review_before_preparing_materials(self):
        rules = self.write("AGENTS.md", "# Repository rules\n\nUse design/; never create docs/project/.\n")
        original = rules.read_bytes()
        selected = self.project / "apps/selected"
        selected.mkdir(parents=True)
        before = self.snapshot()
        preview = self.cli("prepare", project=selected)
        self.assertEqual(preview["status"], "needs_review", preview)
        self.assertEqual(preview["would_create"], [])
        self.assertEqual(self.snapshot(), before)
        self.assertIn(rules.resolve(), [Path(item["path"]).resolve() for item in preview["inherited_rules"]])
        self.write("design/project.md", "# Selected project\n\nUse the existing project convention.\n", project=selected)
        review = self.review(
            {"overview": ["design/project.md"]}, project=selected,
            inherited_rules={item["path"]: item["sha256"] for item in preview["inherited_rules"]},
        )
        self.apply("prepare", "--review", str(review), project=selected)
        self.assertEqual(rules.read_bytes(), original)
        self.assertFalse((selected / "AGENTS.md").exists())
        self.assertFalse((selected / "docs/project").exists())
        self.assertIn("design/project.md", self.cli("context", project=selected)["context"])

    def test_unscanned_deep_materials_are_not_treated_as_missing(self):
        self.write("existing/a/b/c/README.md", "# Existing project\n\nAuthoritative project material.\n")
        before = self.snapshot()
        preview = self.cli("prepare")
        self.assertEqual(preview["status"], "needs_review", preview)
        self.assertIn(
            {"path": "existing/a/b/c", "reason": "depth_limit_unchecked"},
            preview["documentation"]["issues"],
        )
        self.assertEqual(preview["would_create"], [])
        self.cli("prepare", "--apply", "--plan-id", preview["plan_id"], code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.project / "docs/project").exists())

    def test_non_git_project_is_rejected_without_running_git_init(self):
        # A directory inside this worktree would still belong to its Git parent.
        outside = ROOT.parent / ".scratch" / "non-git-project-scenarios"
        outside.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="case-", dir=outside)
        self.addCleanup(temporary.cleanup)
        selected = Path(temporary.name).resolve()
        discovery = subprocess.run(
            [GIT, "-C", str(selected), "rev-parse", "--is-inside-work-tree"],
            env=self.env, capture_output=True, timeout=15,
        )
        self.assertNotEqual(discovery.returncode, 0, "The negative fixture must really be outside every Git worktree")
        self.write("owner.txt", "Keep this directory unchanged.\n", project=selected)
        before = self.snapshot()
        before_project = self.snapshot(selected)
        self.cli("prepare", project=selected, code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.snapshot(selected), before_project)
        self.assertFalse((selected / ".git").exists())

    def test_prepare_apply_without_preview_token_has_zero_effect(self):
        before = self.snapshot()
        self.cli("prepare", "--apply", code=2)
        self.assertEqual(self.snapshot(), before)

    def test_disabling_second_client_preserves_first_client_and_materials(self):
        self.apply("prepare")
        self.enroll("claude")
        claude_config = self.project / ".claude/settings.local.json"
        original_claude = claude_config.read_bytes()
        docs_before = self.snapshot(self.project / "docs")
        note = Path(self.cli("status")["work_memory"])
        note.write_bytes(b"# Current task\n\nOwner-approved paused task.\n")
        note_before = note.read_bytes()
        self.enroll("codex")
        self.assertEqual(claude_config.read_bytes(), original_claude)
        self.assertIn("hookSpecificOutput", self.event("claude"))
        self.assertIn("hookSpecificOutput", self.event("codex"))
        self.apply("disable", "--client", "codex", "--profile", str(self.profiles["codex"]))
        before_hooks = self.snapshot()
        self.assertEqual(self.event("codex"), {})
        self.assertIn("hookSpecificOutput", self.event("claude"))
        self.assertEqual(self.snapshot(), before_hooks)
        self.assertEqual(claude_config.read_bytes(), original_claude)
        self.assertEqual(self.snapshot(self.project / "docs"), docs_before)
        self.assertEqual(note.read_bytes(), note_before)

    def test_repeated_enrollment_does_not_rewrite_files_or_duplicate_hooks(self):
        self.enroll("claude")
        before = self.snapshot()
        self.enroll("claude")
        self.assertEqual(self.snapshot(), before)
        self.assertIn("hookSpecificOutput", self.event())

    def test_second_profile_of_same_client_is_rejected_without_shared_writes(self):
        self.enroll("claude")
        second_profile = self.home / "second-claude-profile"
        second_profile.mkdir()
        second_environment = {**self.env, "CLAUDE_CONFIG_DIR": str(second_profile)}
        before = self.snapshot()
        self.cli(
            "enroll", "--client", "claude", "--profile", str(second_profile),
            "--portable-reference", env=second_environment, code=2,
        )
        self.assertEqual(self.snapshot(), before)
        self.assertIn("hookSpecificOutput", self.event())

    def test_worktrees_keep_separate_notes_and_client_connections(self):
        self.write(".fixture", "A committed fixture for creating an independent worktree.\n")
        self.git("add", ".fixture")
        self.git(
            "-c", "user.name=Project Scenario", "-c", "user.email=scenario@example.invalid",
            "-c", f"core.hooksPath={self.base / 'disabled-git-hooks'}", "commit", "--quiet", "-m", "fixture",
        )
        other = self.base / "other-checkout"
        self.git("worktree", "add", "--quiet", "-b", "scenario-other", str(other))
        self.apply("prepare")
        self.apply("prepare", project=other)
        first_note = Path(self.cli("status")["work_memory"])
        other_note = Path(self.cli("status", project=other)["work_memory"])
        self.assertNotEqual(first_note, other_note)
        first_note.write_bytes(b"# Task\n\nFIRST_CHECKOUT_ONLY\n")
        other_note.write_bytes(b"# Task\n\nOTHER_CHECKOUT_ONLY\n")
        self.enroll("claude")
        self.enroll("claude", project=other)
        before = self.snapshot()
        first_context = self.event()["hookSpecificOutput"]["additionalContext"]
        other_context = self.event(project=other)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("FIRST_CHECKOUT_ONLY", first_context)
        self.assertNotIn("OTHER_CHECKOUT_ONLY", first_context)
        self.assertIn("OTHER_CHECKOUT_ONLY", other_context)
        self.assertNotIn("FIRST_CHECKOUT_ONLY", other_context)
        self.assertEqual(self.snapshot(), before)
        self.apply("disable", "--client", "claude", "--profile", str(self.profiles["claude"]))
        self.assertEqual(self.event(), {})
        self.assertIn("OTHER_CHECKOUT_ONLY", self.event(project=other)["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(first_note.read_bytes(), b"# Task\n\nFIRST_CHECKOUT_ONLY\n")
        self.assertEqual(other_note.read_bytes(), b"# Task\n\nOTHER_CHECKOUT_ONLY\n")

    def test_prepare_retry_preserves_owner_edits_and_recreates_only_missing_note(self):
        self.apply("prepare")
        self.write("docs/project/OVERVIEW.md", "# Owner reviewed scope\n\nPreserve these later edits.\n")
        self.write("docs/project/TASKS.md", "# Owner task\n\nPaused until the owner resumes.\n")
        docs_before = self.snapshot(self.project / "docs")
        note = Path(self.cli("status")["work_memory"])
        note.unlink()
        home_before = self.snapshot(self.home)
        self.apply("prepare")
        self.assertEqual(self.snapshot(self.project / "docs"), docs_before)
        self.assertEqual(self.snapshot(self.home), home_before)
        self.assertTrue(note.is_file())
        self.assertEqual(self.event(), {})

    def test_profile_mismatch_does_not_load_another_configuration_context(self):
        self.enroll("claude")
        other_profile = self.home / "other-claude"
        other_profile.mkdir()
        wrong_environment = {**self.env, "CLAUDE_CONFIG_DIR": str(other_profile)}
        before = self.snapshot()
        self.assertEqual(self.event(env=wrong_environment), {})
        self.assertEqual(self.snapshot(), before)

    def test_stale_enrollment_preview_does_not_overwrite_owner_configuration(self):
        config = self.write(".claude/settings.local.json", '{"owner":"before-preview"}\n')
        args = ("--client", "claude", "--profile", str(self.profiles["claude"]), "--portable-reference")
        preview = self.cli("enroll", *args)
        config.write_bytes(b'{"owner":"changed-after-preview"}\n')
        before = self.snapshot()
        self.cli("enroll", *args, "--apply", "--plan-id", preview["plan_id"], code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(config.read_bytes(), b'{"owner":"changed-after-preview"}\n')

    def test_stale_review_preview_does_not_overwrite_owner_document(self):
        document = self.write("README.md", "# Application\n\nUsers can list tasks.\n")
        source_hash = hashlib.sha256(document.read_bytes()).hexdigest()
        review = self.review({"overview": ["README.md"]}, patches=[{
            "path": "README.md",
            "before_sha256": source_hash,
            "text": "# Application\n\n## Known behavior\n\nUsers can list tasks.\n",
            "sources": [{"path": "README.md", "sha256": source_hash, "lines": [1, 3]}],
        }])
        preview = self.cli("prepare", "--review", str(review))
        document.write_bytes(b"# Owner changed the project after preview\n")
        before = self.snapshot()
        self.cli("prepare", "--review", str(review), "--apply", "--plan-id", preview["plan_id"], code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(document.read_bytes(), b"# Owner changed the project after preview\n")

    def test_legacy_schema_one_enrollment_is_not_implicitly_activated(self):
        state = self.project / ".git" / "agent-suite-project"
        state.mkdir()
        marker = {"schema": 1, "project": str(self.project), "clients": ["claude"]}
        (state / "enrollment.json").write_bytes(json.dumps(marker).encode("utf-8"))
        (state / "WORK.md").write_bytes(b"# Legacy context\n\nDo not activate this without migration.\n")
        before = self.snapshot()
        self.assertEqual(self.event(), {})
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
