"""Deliverable acceptance checks through real packaging and extracted CLIs."""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "source"
SCRATCH = ROOT / ".scratch" / "bundle-delivery-tests"
GIT = shutil.which("git")
GENERATED = {
    "sync-suite.py", "requirements.txt", "README.md", "manifest.yaml",
    "values.server.example.json", "bundle-index.json",
}
PORTABLE_METADATA = {"manifest.yaml", "values.server.example.json", "bundle-index.json"}
REQUIRED = GENERATED | {
    "devsuite.py", "client_adapters.py", "dsh_observer.py", "runtime_support.py",
    "project/project-memory.py", "project/project_adapters.py",
    "project/project_documents.py", "bridge/lantai_mcp_bridge.py",
}


class BundleDeliveryTests(unittest.TestCase):
    maxDiff = 4000

    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="case-", dir=SCRATCH)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.home = self.base / "home"
        self.profile = self.home / ".claude"
        self.profile.mkdir(parents=True)
        temp = self.base / "tmp"
        temp.mkdir()
        allowed = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE"}
        self.env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        system32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
        paths = [str(Path(sys.executable).parent), str(system32)]
        if GIT:
            paths.insert(0, str(Path(GIT).parent))
        self.env.update(
            PATH=os.pathsep.join(paths), HOME=str(self.home), USERPROFILE=str(self.home),
            APPDATA=str(self.home / "AppData/Roaming"), LOCALAPPDATA=str(self.home / "AppData/Local"),
            TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), CLAUDE_CONFIG_DIR=str(self.profile),
            PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
            GCM_INTERACTIVE="Never", HTTP_PROXY="http://127.0.0.1:9",
            HTTPS_PROXY="http://127.0.0.1:9", ALL_PROXY="http://127.0.0.1:9", NO_PROXY="",
        )

    def run_cli(self, script, *args, payload=None, cwd=None):
        result = subprocess.run(
            [sys.executable, "-B", str(script), *map(str, args)], cwd=cwd or self.base,
            env=self.env, input=payload, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result.stdout

    def bundle(self, source=SOURCE, name="delivery.zip"):
        output = self.base / name
        result = json.loads(self.run_cli(source / "sync-suite.py", "--target", "server", "--output", output))
        self.assertEqual(result["status"], "packaged")
        self.assertTrue(output.is_file())
        return output

    def inspect_archive(self, path):
        manifest = json.loads((SOURCE / "manifest.yaml").read_text(encoding="utf-8"))
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), len(set(name.casefold() for name in names)), "Archive paths must be unique on Windows")
            self.assertTrue(REQUIRED <= set(names), REQUIRED - set(names))
            for name in names:
                parts = PurePosixPath(name).parts
                self.assertFalse(PurePosixPath(name).is_absolute(), name)
                self.assertFalse(ntpath.splitdrive(name)[0], name)
                self.assertNotIn("\\", name)
                self.assertFalse(any(part in ("", ".", "..") for part in name.split("/")), name)
                lowered = [part.casefold() for part in parts]
                self.assertFalse(any(part in {".git", ".venv", "secrets", "credentials"} for part in lowered), name)
                leaf = lowered[-1]
                self.assertFalse(leaf.startswith(".env") or leaf.endswith((".conf", ".key", ".pem", ".p12", ".pfx")), name)
                self.assertFalse(any(word in leaf for word in ("credential", "secret", "auth.json", "token.json")), name)
            for item in manifest["bundle"]["files"]:
                self.assertIn(item["destination"], names)
            for item in manifest["bundle"]["secrets"]:
                self.assertNotIn(item["destination"], names)
            for item in manifest["skills"]:
                self.assertIn("skills/" + item["name"] + "/SKILL.md", names)
            index = json.loads(archive.read("bundle-index.json"))
            records = index["files"]
            indexed = [item["path"] for item in records]
            self.assertEqual(len(indexed), len(set(indexed)))
            self.assertEqual(set(indexed), set(names) - GENERATED)
            for item in records:
                self.assertIs(item["private"], False)
                self.assertEqual(hashlib.sha256(archive.read(item["path"])).hexdigest(), item["sha256"], item["path"])
            for name in names:
                text = archive.read(name).decode("utf-8", errors="replace")
                self.assertIsNone(re.search(r"[A-Za-z]:[/\\]+(?:Users|AI_Workstation|AI_Cache)[/\\]+", text, re.IGNORECASE),
                                  "Public archive contains a workstation-specific path: " + name)
            return {name: archive.read(name) for name in names}

    def extract(self, archive_path):
        self.inspect_archive(archive_path)
        destination = self.base / "different-location" / "extracted"
        destination.mkdir(parents=True)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(destination)
        return destination

    def snapshot(self):
        result = {}
        for path in self.base.rglob("*"):
            key = path.relative_to(self.base).as_posix()
            result[key] = ("directory",) if path.is_dir() else (
                "file", hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns,
            )
        return result

    def test_default_bundle_has_complete_modules_verified_index_and_no_private_files(self):
        self.inspect_archive(self.bundle())

    def test_extracted_about_and_inventory_run_without_writing_files(self):
        extracted = self.extract(self.bundle())
        before = self.snapshot()
        about = self.run_cli(extracted / "devsuite.py", "about")
        self.assertTrue(about.strip())
        inventory = json.loads(self.run_cli(
            extracted / "devsuite.py", "inventory", "--client", "claude", "--profile", self.profile,
        ))
        self.assertEqual(inventory["status"], "observed")
        self.assertIs(inventory["read_only"], True)
        self.assertEqual(Path(inventory["target"]["profile"]), self.profile)
        self.assertEqual(self.snapshot(), before)

    def test_extracted_dsh_inventory_reads_shared_skills_and_native_mcp_without_running_them(self):
        extracted = self.extract(self.bundle())
        profile = self.home / '.dsh/profiles/desktop'
        profile.mkdir(parents=True)
        (profile / 'package.json').write_text(json.dumps({
            'dsh': {'profile': {'bundles': ['fixture-base']}},
        }), encoding='utf-8')
        runtime = self.base / 'dsh-runtime'
        bundle = runtime / 'node_modules/fixture-base'
        bundle.mkdir(parents=True)
        (runtime / 'package.json').write_text(json.dumps({
            'name': '@deepseek-ai/dsh', 'version': '0.2.2-rc.5',
        }), encoding='utf-8')
        (bundle / 'package.json').write_text(json.dumps({
            'name': 'fixture-base', 'dsh': {'bundle': {'patch': 'base.yml'}},
        }), encoding='utf-8')
        (bundle / 'base.yml').write_text(json.dumps([{'insert': [
            {'id': 'skills', 'name': '@deepseek-ai/dsh-skill-filesystem', 'disabled': True},
            {'id': 'preset-standard', 'name': '@deepseek-ai/dsh-agent-preset', 'config': {
                'id': 'standard', 'plugins': [
                    {'id': 'skills', 'name': '@deepseek-ai/dsh-skill-filesystem'},
                ],
            }},
            {'id': 'mcp', 'name': '@deepseek-ai/dsh-mcp-client', 'config': {
                'serverName': 'lantai', 'transport': 'stdio',
                'command': 'fixture-must-never-execute',
                'env': {'PRIVATE_FIXTURE': 'never-echo-this-value'},
            }},
        ]}]), encoding='utf-8')
        shutil.copytree(SOURCE / 'skills/plan', self.home / '.agents/skills/plan')
        before = self.snapshot()
        output = self.run_cli(
            extracted / 'devsuite.py', 'inventory', '--client', 'dsh',
            '--profile', profile, '--dsh-runtime', runtime, '--dsh-preset', 'standard',
            '--skill', 'plan', '--mcp', 'lantai',
        )
        report = json.loads(output)
        self.assertEqual(report['dsh']['selected_preset'], 'standard')
        self.assertEqual(report['skills'][0]['presence'], 'found')
        self.assertEqual(report['skills'][0]['identity'], 'same_content')
        self.assertIs(report['mcp'][0]['configured'], True)
        self.assertIs(report['mcp'][0]['enabled'], True)
        self.assertEqual(report['mcp'][0]['loaded'], 'unknown')
        self.assertNotIn('fixture-must-never-execute', output)
        self.assertNotIn('never-echo-this-value', output)
        self.assertEqual(self.snapshot(), before)

    def test_extracted_default_manifest_repackages_without_losing_resources(self):
        original = self.bundle()
        first = self.inspect_archive(original)
        extracted = self.extract(original)
        repackaged = self.bundle(extracted, "repackaged.zip")
        second = self.inspect_archive(repackaged)
        self.assertEqual(set(second), set(first))
        self.assertEqual(
            {name: data for name, data in second.items() if name not in PORTABLE_METADATA},
            {name: data for name, data in first.items() if name not in PORTABLE_METADATA},
        )

    def test_stable_hook_from_extracted_delivery_survives_removing_the_extracted_source(self):
        self.assertIsNotNone(GIT, "Git is required for the isolated delivery lifecycle check")
        extracted = self.extract(self.bundle())
        project = self.base / "project"
        project.mkdir()
        initialized = subprocess.run(
            [GIT, "init", "--quiet", "--template=", str(project)], env=self.env,
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        entry = extracted / "devsuite.py"
        preview = json.loads(self.run_cli(entry, "prepare", "--project", project))
        self.run_cli(entry, "prepare", "--project", project, "--apply", "--plan-id", preview["plan_id"])
        status = json.loads(self.run_cli(entry, "status", "--project", project))
        Path(status["work_memory"]).write_bytes(b"# Paused delivery task\n\nDELIVERED_STABLE_CONTEXT\n")
        args = (
            "enroll", "--project", project, "--client", "claude", "--profile", self.profile,
            "--runtime-dir", self.base / "stable",
        )
        preview = json.loads(self.run_cli(entry, *args))
        self.run_cli(entry, *args, "--apply", "--plan-id", preview["plan_id"])
        config = json.loads((project / ".claude/settings.local.json").read_text(encoding="utf-8"))
        handler = config["hooks"]["SessionStart"][0]["hooks"][0]
        extracted.rename(extracted.with_name("source-removed"))
        self.assertFalse(extracted.exists())
        before = self.snapshot()
        result = subprocess.run(
            [handler["command"], *handler["args"]], cwd=project, env=self.env,
            input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(project)}),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("DELIVERED_STABLE_CONTEXT", context)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
