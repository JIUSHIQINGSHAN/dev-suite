"""Behavioral tests: all files are isolated beneath suite/.test-tmp/."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "source"
spec = importlib.util.spec_from_file_location("sync_suite", ROOT / "sync-suite.py")
suite = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = suite
spec.loader.exec_module(suite)
TMP = ROOT.parent / '.scratch' / 'legacy-tests'
TMP.mkdir(parents=True, exist_ok=True)
LINK_MODE = "junction" if os.name == "nt" else "symlink"


class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="case-", dir=TMP)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text("---\nname: sample\ndescription: Test skill\n---\nUse scripts/run.py.\n", encoding="utf-8")
        (self.source / "scripts").mkdir()
        (self.source / "scripts" / "run.py").write_bytes(b"print('portable')\n")
        self.bridge = self.root / "bridge-source"
        self.bridge.mkdir()
        (self.bridge / "bridge.py").write_text("import json\nprint(json.dumps({'ok': True}))\n", encoding="utf-8")
        self.manifest = {
            "version": 1, "suite_name": "fixture",
            "mcp_servers": {"sample": {"type": "stdio", "command": "${PYTHON}", "args": ["${BRIDGE_HOME}/bridge.py"]}},
            "skills": [{"name": "sample", "source": "${SKILLS_HOME}"}],
            "bundle": {"files": [{"source": "${BRIDGE_HOME}/bridge.py", "destination": "bridge/bridge.py"}],
                       "secrets": [{"source": "${BRIDGE_HOME}/private.conf", "destination": "bridge/private.conf"}]}}
        self.values = {"PYTHON": sys.executable, "BRIDGE_HOME": str(self.bridge), "SKILLS_HOME": str(self.source), "SUITE_HOME": str(ROOT)}
        self.config = self.root / "client" / "config.json"
        self.skills = self.root / "client" / "skills"

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, target="claude", manifest=None, **kwargs):
        return suite.build_install_plan(manifest or self.manifest, self.values, target,
                                        config=self.config, skills_dir=self.skills, **kwargs)

    def apply(self, plan):
        return suite.apply_install(plan, LINK_MODE)

    def write_config(self, text):
        self.config.parent.mkdir(exist_ok=True)
        self.config.write_text(text, encoding="utf-8")
        return self.config.read_bytes()

    def snapshot(self):
        result = {}
        for path in self.root.rglob("*"):
            name = path.relative_to(self.root).as_posix()
            result[name] = ("link", str(path.resolve())) if suite.is_link(path) else ("dir",) if path.is_dir() else ("file", path.read_bytes())
        return result

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = suite.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def fixture_inputs(self, values=None, manifest=None):
        mf, vf = self.root / "manifest.yaml", self.root / "values.json"
        mf.write_text(json.dumps(manifest or self.manifest), encoding="utf-8")
        vf.write_text(json.dumps(values if values is not None else self.values), encoding="utf-8")
        return ["--manifest", str(mf), "--values", str(vf)]

    def test_json_preserves_unrelated_values_and_existing_servers(self):
        old = {"theme": "dark", "oauthAccount": {"token": "KEEP-PRIVATE"}, "mcpServers": {"unrelated": {"command": "old", "env": {"KEY": "KEEP"}}}}
        self.write_config(json.dumps(old))
        result = self.apply(self.plan())
        got = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual({k: got[k] for k in old if k != "mcpServers"}, {k: old[k] for k in old if k != "mcpServers"})
        self.assertEqual(got["mcpServers"]["unrelated"], old["mcpServers"]["unrelated"])
        self.assertEqual(Path(result["backup"]).read_bytes(), json.dumps(old).encode())
        self.assertTrue((self.skills / "sample" / "scripts" / "run.py").is_file())

    def test_toml_preserves_comments_all_values_and_other_mcp(self):
        old = '# keep this exact comment\nmodel = "test"\n[model_providers.gateway]\nbase_url = "https://example.invalid"\nexperimental_bearer_token = "PRIVATE-TOML"\n[mcp_servers.old]\ncommand = "old"\n[mcp_servers.old.env]\nTOKEN = "keep-this"\n'
        self.write_config(old)
        original = tomllib.loads(old)
        self.apply(self.plan("codex"))
        text = self.config.read_text(encoding="utf-8")
        got = tomllib.loads(text)
        self.assertIn("# keep this exact comment", text)
        self.assertEqual(got["model_providers"], original["model_providers"])
        self.assertEqual(got["mcp_servers"]["old"], original["mcp_servers"]["old"])
        self.assertNotIn("type", got["mcp_servers"]["sample"])

    def test_toml_inline_existing_mcp_is_preserved(self):
        old = 'mcp_servers = { old = { command = "old", args = ["a"] } }\nmodel="abc"\n'
        self.write_config(old)
        self.apply(self.plan("codex"))
        got = tomllib.loads(self.config.read_text())
        self.assertEqual(got["mcp_servers"]["old"], {"command": "old", "args": ["a"]})
        self.assertIn("sample", got["mcp_servers"])

    def test_yaml_preserves_model_auth_unknown_and_servers(self):
        old = 'model:\n  default: my-model\ncustom:\n  private: PRIVATE-YAML\nmcp_servers:\n  old:\n    command: old\n'
        self.write_config(old)
        self.apply(self.plan("hermes"))
        got = suite.parse_config(self.config.read_bytes(), "yaml")
        self.assertEqual(got["custom"], {"private": "PRIVATE-YAML"})
        self.assertEqual(got["model"], {"default": "my-model"})
        self.assertEqual(got["mcp_servers"]["old"], {"command": "old"})

    def test_equivalent_missing_stdio_type_empty_env_and_slashes_no_write(self):
        cfg = suite.render(self.manifest["mcp_servers"]["sample"], self.values)
        cfg.pop("type")
        cfg["env"] = {}
        if os.name == "nt":
            cfg["command"] = cfg["command"].replace("\\", "/")
            cfg["args"] = [arg.replace("\\", "/") for arg in cfg["args"]]
        original = self.write_config(json.dumps({"mcpServers": {"sample": cfg}}, indent=3))
        plan = self.plan(only="mcp")
        self.assertEqual(plan.after, original)
        self.assertEqual(self.apply(plan)["status"], "unchanged")
        self.assertFalse(list(self.config.parent.glob("*.bak-suite-*")))

    def test_conflict_refused_before_any_write(self):
        self.write_config('{"mcpServers":{"sample":{"command":"different"}}}')
        before = self.snapshot()
        with self.assertRaisesRegex(suite.SuiteError, "conflict"):
            self.plan()
        self.assertEqual(self.snapshot(), before)

    def test_explicit_replace_only_named_entry(self):
        self.write_config('{"mcpServers":{"sample":{"command":"different"},"keep":{"command":"keep"}}}')
        self.apply(self.plan(replacements={"sample"}))
        got = json.loads(self.config.read_text())
        self.assertEqual(got["mcpServers"]["keep"], {"command": "keep"})
        self.assertEqual(got["mcpServers"]["sample"]["command"], sys.executable)
        with self.assertRaises(suite.SuiteError):
            self.plan(replacements={"unknown"})

    def test_real_skill_directory_protected_even_replace(self):
        (self.skills / "sample").mkdir(parents=True)
        (self.skills / "sample" / "mine.txt").write_text("mine")
        before = self.snapshot()
        with self.assertRaises(suite.SuiteError):
            self.plan(replacements={"sample"})
        self.assertEqual(self.snapshot(), before)

    def test_repeat_install_is_idempotent_no_backup_or_timestamp_change(self):
        self.apply(self.plan())
        before = self.snapshot()
        stamp = self.config.stat().st_mtime_ns
        result = self.apply(self.plan())
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.config.stat().st_mtime_ns, stamp)

    def test_missing_placeholder_dry_run_zero_write(self):
        flags = self.fixture_inputs(values={"PYTHON": sys.executable})
        before = self.snapshot()
        code, out, err = self.cli("--target", "claude", "--all-components", *flags, "--config", str(self.config), "--skills-dir", str(self.skills), "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("Missing placeholder", err)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(out, "")

    def test_successful_dry_run_also_zero_write(self):
        flags = self.fixture_inputs()
        before = self.snapshot()
        code, out, err = self.cli("--target", "claude", "--all-components", *flags, "--config", str(self.config), "--skills-dir", str(self.skills), "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertIn('"status": "dry-run"', out)
        self.assertEqual(self.snapshot(), before)

    def test_illegal_configs_rejected_without_printing_secret(self):
        examples = [("claude", '{"a":"VERY-PRIVATE", bad}'),
                    ("claude", '{"x":1,"x":"VERY-PRIVATE"}'),
                    ("codex", 'token = "VERY-PRIVATE"\nbad [syntax'),
                    ("hermes", 'a: 1\na: VERY-PRIVATE\n'),
                    ("hermes", 'x: !!python/object/apply:os.system [VERY-PRIVATE]')]
        flags = self.fixture_inputs()
        for target, text in examples:
            with self.subTest(target=target, text=text):
                original = self.write_config(text)
                code, out, err = self.cli("--target", target, "--all-components", *flags, "--config", str(self.config), "--skills-dir", str(self.skills))
                self.assertEqual(code, 2)
                self.assertNotIn("VERY-PRIVATE", out + err)
                self.assertEqual(self.config.read_bytes(), original)
                self.assertFalse(self.skills.exists())

    def test_secret_values_and_manifest_env_are_rejected(self):
        mf = copy.deepcopy(self.manifest)
        mf["mcp_servers"]["sample"]["env"] = {"API_KEY": "PRIVATE"}
        with self.assertRaises(suite.SuiteError):
            suite.validate_manifest(mf)
        vf = self.root / "private-values.json"
        vf.write_text('{"API_KEY":"PRIVATE"}')
        with self.assertRaises(suite.SuiteError):
            suite.load_values(vf)

    def test_stdout_and_stderr_never_echo_config_credentials(self):
        self.write_config('{"oauthAccount":{"token":"DO-NOT-PRINT-ME"},"mcpServers":{"other":{"command":"old","env":{"SECRET":"NEVER-PRINT"}}}}')
        flags = self.fixture_inputs()
        code, out, err = self.cli("--target", "claude", "--all-components", *flags, "--config", str(self.config), "--skills-dir", str(self.skills), "--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("DO-NOT-PRINT-ME", out + err)
        self.assertNotIn("NEVER-PRINT", out + err)

    def test_config_write_failure_rolls_back_new_links_and_keeps_original(self):
        original = self.write_config('{"existing":"original"}')
        real_write = suite.atomic_write
        def broken(path, data):
            if path == self.config:
                raise OSError("PRIVATE-EXCEPTION")
            return real_write(path, data)
        with mock.patch.object(suite, "atomic_write", side_effect=broken):
            with self.assertRaises(suite.SuiteError):
                self.apply(self.plan())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.skills / "sample").exists())
        self.assertEqual(len(list(self.config.parent.glob("*.bak-suite-*"))), 1)

    def test_postwrite_validation_failure_restores_original_bytes(self):
        original = self.write_config('{ "keep" : "original bytes" }\n')
        plan = self.plan()
        original_parser = suite.parse_config
        hits = 0
        def broken(data, kind):
            nonlocal hits
            hits += 1
            if hits == 1:
                raise suite.SuiteError("simulated post-write validation error")
            return original_parser(data, kind)
        with mock.patch.object(suite, "parse_config", side_effect=broken):
            with self.assertRaises(suite.SuiteError):
                self.apply(plan)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.skills / "sample").exists())

    def test_link_failure_restores_replaced_link(self):
        other = self.root / "original-skill"
        other.mkdir()
        self.skills.mkdir(parents=True)
        suite.make_link(other, self.skills / "sample", LINK_MODE)
        plan = self.plan(replacements={"sample"})
        real_make = suite.make_link
        def broken(source, destination, mode):
            if source == self.source:
                raise suite.SuiteError("simulated link error")
            return real_make(source, destination, mode)
        with mock.patch.object(suite, "make_link", side_effect=broken):
            with self.assertRaises(suite.SuiteError):
                self.apply(plan)
        self.assertEqual((self.skills / "sample").resolve(), other.resolve())
        self.assertFalse(self.config.exists())

    def test_concurrent_config_change_is_not_overwritten(self):
        self.write_config('{"keep":1}')
        plan = self.plan()
        changed = b'{"keep":2,"owner":"another process"}'
        self.config.write_bytes(changed)
        with self.assertRaises(suite.SuiteError):
            self.apply(plan)
        self.assertEqual(self.config.read_bytes(), changed)
        self.assertFalse(self.skills.exists())

    def test_bundle_defaults_do_not_read_secret_and_dereference_skills(self):
        # Deliberately no private.conf exists. Default packaging must still work.
        (self.source / ".env").write_text("DO-NOT-BUNDLE")
        (self.source / "private.key").write_text("DO-NOT-BUNDLE")
        plan = suite.build_bundle_plan(self.manifest, self.values, self.root / "public.zip")
        suite.write_bundle(plan)
        with zipfile.ZipFile(plan.output) as archive:
            names = archive.namelist()
            self.assertNotIn("bridge/private.conf", names)
            self.assertFalse(any(name.endswith((".env", ".key")) for name in names))
            self.assertEqual(archive.read("skills/sample/scripts/run.py"), b"print('portable')\n")
            mf = json.loads(archive.read("manifest.yaml"))
            self.assertEqual(mf["mcp_servers"]["sample"]["args"], ["${SUITE_HOME}/bridge/bridge.py"])
            self.assertEqual(mf["skills"][0]["source"], "${SUITE_HOME}/skills/sample")
            self.assertNotIn(str(self.root), archive.read("manifest.yaml").decode())
            for info in archive.infolist():
                self.assertEqual(stat.S_IFMT(info.external_attr >> 16), stat.S_IFREG)
                self.assertEqual(stat.S_IMODE(info.external_attr >> 16), 0o600)

    def test_bundle_include_explicit_secrets_no_stdout_and_private_permissions(self):
        (self.bridge / "private.conf").write_text("UNIQUE-PRIVATE-VALUE")
        flags = self.fixture_inputs()
        output = self.root / "private.zip"
        code, out, err = self.cli("--target", "server", *flags, "--output", str(output), "--include-secrets")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("UNIQUE-PRIVATE-VALUE", out + err)
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(archive.read("bridge/private.conf"), b"UNIQUE-PRIVATE-VALUE")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_public_bundle_rejects_embedded_secret_without_echo(self):
        (self.bridge / "bridge.py").write_text('config = {"api_key": "SECRET-THAT-MUST-NOT-APPEAR"}\n')
        flags = self.fixture_inputs()
        code, out, err = self.cli("--target", "server", *flags, "--output", str(self.root / "bad.zip"))
        self.assertEqual(code, 2)
        self.assertNotIn("SECRET-THAT-MUST-NOT-APPEAR", out + err)
        self.assertFalse((self.root / "bad.zip").exists())

    def test_bundle_zip_extracts_to_other_location_and_installs(self):
        plan = suite.build_bundle_plan(self.manifest, self.values, self.root / "portable.zip")
        suite.write_bundle(plan)
        relocated = self.root / "other-machine" / "extracted-suite"
        with zipfile.ZipFile(plan.output) as archive:
            archive.extractall(relocated)
        server_values = json.loads((relocated / "values.server.example.json").read_text())
        server_values["PYTHON"] = sys.executable
        vf = relocated / "values.server.json"
        vf.write_text(json.dumps(server_values))
        target = self.root / "other-machine" / "client"
        command = [sys.executable, '-B', str(relocated / 'sync-suite.py'), '--target', 'claude', '--all-components', '--values', str(vf),
                   '--config', str(target / 'config.json'), '--skills-dir', str(target / 'skills'),
                   '--link-mode', LINK_MODE, '--portable-reference']
        preview = subprocess.run([*command, '--dry-run'], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(preview.returncode, 0, preview.stderr)
        result = subprocess.run([*command, '--plan-id', json.loads(preview.stdout)['plan_id']],
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads((target / "config.json").read_text())
        self.assertEqual(Path(config["mcpServers"]["sample"]["args"][0]), relocated / "bridge" / "bridge.py")
        self.assertEqual((target / "skills" / "sample").resolve(), relocated / "skills" / "sample")

    def test_bundle_rejects_unmapped_machine_path_and_traversal(self):
        mf = copy.deepcopy(self.manifest)
        mf["mcp_servers"]["sample"]["args"].append(str(self.root / "unregistered.py"))
        with self.assertRaises(suite.SuiteError):
            suite.build_bundle_plan(mf, self.values, self.root / "bad.zip")
        mf = copy.deepcopy(self.manifest)
        mf["bundle"]["files"][0]["destination"] = "../escape.py"
        with self.assertRaises(suite.SuiteError):
            suite.validate_manifest(mf)

    def test_existing_bundle_never_overwritten(self):
        output = self.root / "existing.zip"
        output.write_bytes(b"original")
        with self.assertRaises(suite.SuiteError):
            suite.build_bundle_plan(self.manifest, self.values, output)
        self.assertEqual(output.read_bytes(), b"original")

    def test_bundle_dry_run_is_zero_write(self):
        flags = self.fixture_inputs()
        before = self.snapshot()
        code, out, err = self.cli("--target", "server", *flags, "--output", str(self.root / "new-parent" / "public.zip"), "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.snapshot(), before)

    def test_pi_mcp_requires_proven_native_schema_but_skills_work(self):
        with mock.patch.object(suite.shutil, "which", return_value=None):
            with self.assertRaisesRegex(suite.SuiteError, "Pi MCP schema"):
                self.plan("pi")
        plan = self.plan("pi", only="skills")
        self.apply(plan)
        self.assertTrue((self.skills / "sample" / "SKILL.md").exists())
        self.assertFalse(self.config.exists())

    def test_pi_verified_schema_accepts_native_mcp(self):
        package = self.root / "pi-package"
        (package / "docs").mkdir(parents=True)
        (package / "package.json").write_text('{"name":"@earendil-works/pi-coding-agent"}')
        (package / "docs" / "mcp.md").write_text('Config ~/.pi/agent/mcp.json uses "mcpServers".')
        self.apply(self.plan("pi", pi_package=package))
        cfg = json.loads(self.config.read_text())
        self.assertNotIn("type", cfg["mcpServers"]["sample"])

    def test_unsupported_clients_reject_without_writes(self):
        for target in ("workbuddy", "dsh"):
            with self.assertRaises(suite.SuiteError):
                self.plan(target)
        self.assertFalse(self.config.exists())

    def test_private_source_cannot_be_disguised_as_public_destination(self):
        mf = copy.deepcopy(self.manifest)
        mf["bundle"]["files"][0] = {"source": "${BRIDGE_HOME}/private.conf", "destination": "bridge/not-private.py"}
        with self.assertRaises(suite.SuiteError):
            suite.validate_manifest(mf)

    def test_separate_secret_argument_flag_is_rejected(self):
        mf = copy.deepcopy(self.manifest)
        mf["mcp_servers"]["sample"]["args"] += ["--api-key", "DO-NOT-ACCEPT"]
        with self.assertRaises(suite.SuiteError):
            suite.validate_manifest(mf)

    def test_skills_only_transaction_lock_blocks_combined_install(self):
        self.skills.parent.mkdir(parents=True)
        lock = self.skills.parent / ".suite-skills.lock"
        lock.write_text("another transaction")
        plan = self.plan()
        with self.assertRaisesRegex(suite.SuiteError, "lock"):
            self.apply(plan)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.skills.exists())
        self.assertEqual(lock.read_text(), "another transaction")

    def test_missing_registered_bridge_refused_before_config_write(self):
        (self.bridge / "bridge.py").unlink()
        with self.assertRaisesRegex(suite.SuiteError, "MCP resource"):
            self.plan()
        self.assertFalse(self.config.exists())

    def test_interrupt_rolls_back_links(self):
        original = self.write_config('{"keep":"original"}')
        plan = self.plan()
        original_write = suite.atomic_write
        def interrupted(path, data):
            if path == self.config:
                raise KeyboardInterrupt()
            return original_write(path, data)
        with mock.patch.object(suite, "atomic_write", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.apply(plan)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.skills / "sample").exists())

    def test_skill_nested_external_link_is_not_bundled(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "data.txt").write_text("must stay outside")
        suite.make_link(outside, self.source / "external", LINK_MODE)
        with self.assertRaisesRegex(suite.SuiteError, "escapes"):
            suite.build_bundle_plan(self.manifest, self.values, self.root / "bad.zip")

    def test_hermes_source_library_is_already_discovered_without_duplicate_links(self):
        plan = suite.build_install_plan(self.manifest, self.values, "hermes", config=self.config,
                                        skills_dir=self.root, only="skills")
        self.assertEqual(self.apply(plan)["status"], "unchanged")
        self.assertFalse((self.root / "sample").exists())

    def test_cycle_and_missing_values_rejected(self):
        with self.assertRaisesRegex(suite.SuiteError, "Cyclic"):
            suite.render("${A}", {"A": "${B}", "B": "${A}"})
        with self.assertRaisesRegex(suite.SuiteError, "Missing placeholder"):
            suite.render("${PYTHON}", {})


if __name__ == "__main__":
    unittest.main()
