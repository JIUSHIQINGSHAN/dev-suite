"""DSH observations use isolated homes and never boot the installed runtime."""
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


SOURCE = Path(__file__).resolve().parents[1] / "source"
RUN = (
    "import json,sys; from pathlib import Path; "
    "import dsh_observer; from client_adapters import skill_digest; "
    "p=json.loads(sys.argv[1]); private=p.pop('audit',None); seen=[]; "
    "sys.addaudithook(lambda e,a: seen.append(True) if e=='open' and private and "
    "isinstance(a[0],str) and str(Path(a[0]).resolve())==private else None); "
    "r=dsh_observer.candidates() if p.pop('candidates',False) else "
    "dsh_observer.inventory(Path(p['profile']),Path(p['project']) if p.get('project') else None,"
    "set(p.get('skills',['plan'])),set(p.get('mcp',['lantai'])),Path(p['package_root']),"
    "skill_digest,Path(p['runtime']) if p.get('runtime') else None,p.get('preset')); "
    "r.update(_private_reads=len(seen)) if private else None; print(json.dumps(r,ensure_ascii=False))"
)


class DshInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="suite-dsh-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.dsh = self.home / ".dsh"
        self.shared = self.home / ".agents"
        self.profile = self.dsh / "profiles" / "fixture"
        self.project = self.root / "project"
        self.runtime = self.root / "runtime"
        for folder in (self.home, self.profile, self.project, self.runtime):
            folder.mkdir(parents=True, exist_ok=True)
        self.env = {key: value for key, value in os.environ.items()
                    if not any(word in key.lower() for word in ("token", "secret", "password", "api_key"))}
        for key in tuple(self.env):
            if key.startswith("DSH_"):
                self.env.pop(key)
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), PATH="",
                        PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        self.json_file(self.runtime / "package.json", {"name": "@deepseek-ai/dsh", "version": "0.2.2-rc.5"})
        self.json_file(self.profile / "package.json", {"dsh": {"profile": {"bundles": ["fixture-base"]}}})
        self.bundle("fixture-base", [
            {"id": "skills", "name": "@deepseek-ai/dsh-skill-filesystem", "config": {}},
            {"id": "instructions", "name": "@deepseek-ai/dsh-agent-instructions", "config": {"maxBytes": 65536}},
        ])

    def json_file(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def bundle(self, name, entries, root=None):
        folder = (root or self.runtime) / "node_modules" / name
        self.json_file(folder / "package.json", {"name": name, "dsh": {"bundle": {"patch": "patch.yml"}}})
        self.json_file(folder / "patch.yml", [{"insert": entries}])
        return folder

    def patch(self, patches, home=False):
        self.json_file((self.dsh if home else self.profile) / "cordis.patch.yml", patches)

    def skill(self, root=None, name="plan", folder=None, text=None):
        destination = (root or self.shared / "skills") / (folder or name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            shutil.copytree(SOURCE / "skills" / name, destination)
        else:
            destination.mkdir()
            (destination / "SKILL.md").write_text(text, encoding="utf-8")
        return destination

    def observe(self, **options):
        payload = {"profile": str(self.profile), "project": str(self.project),
                   "runtime": str(self.runtime), "package_root": str(SOURCE), **options}
        result = subprocess.run([sys.executable, "-B", "-c", RUN, json.dumps(payload)],
                                cwd=SOURCE, env=self.env, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def snapshot(self):
        return {str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
                if path.is_file() else "directory" for path in self.root.rglob("*")}

    def test_shared_skills_are_seen_without_writes_or_runtime_claims(self):
        shared = self.skill()
        self.skill(self.profile / "skills", "github-auth")
        before = self.snapshot()
        data = self.observe(skills=["plan", "github-auth"])
        found = {item["name"]: item for item in data["skills"]}
        self.assertEqual(found["plan"]["presence"], "found")
        self.assertEqual(found["plan"]["identity"], "same_content")
        self.assertEqual(found["plan"]["observations"][0]["path"], str(shared))
        self.assertEqual(found["plan"]["loaded"], "unknown")
        self.assertEqual(found["plan"]["discovered_by_client"], "unknown")
        self.assertNotEqual(found["github-auth"]["presence"], "found")
        self.assertFalse(data["capabilities"]["component_write"])
        self.assertEqual(data["dsh"]["runtime"]["version"], "0.2.2-rc.5")
        self.assertEqual(before, self.snapshot())

    def test_project_wins_static_name_but_shadowed_shared_copy_is_retained(self):
        shared = self.skill()
        (self.project / ".git").mkdir()
        local = self.skill(self.project / ".dsh" / "skills", text="---\nname: plan\ndescription: local override\n---\nLocal\n")
        data = self.observe()
        observations = data["skills"][0]["observations"]
        self.assertEqual({item["path"] for item in observations}, {str(local), str(shared)})
        winners = [item for item in observations if item.get("static_candidate") is True]
        self.assertEqual([item["path"] for item in winners], [str(local)])
        self.assertEqual(data["skills"][0]["identity"], "conflict")

    def test_nested_and_invalid_frontmatter_are_not_claimed_as_discoverable(self):
        self.skill(self.shared / "skills" / "nested")
        self.skill(name="github-auth", text="# Missing frontmatter\n")
        data = self.observe(skills=["plan", "github-auth"])
        self.assertTrue(all(item["presence"] != "found" for item in data["skills"]))
        self.assertTrue(next(item for item in data["skills"] if item["name"] == "github-auth")["incomplete_paths"])

    def test_home_patch_replaces_whole_mcp_configuration_and_does_not_leak(self):
        self.patch([{"insert": [{"id": "mcp", "name": "@deepseek-ai/dsh-mcp-client", "config": {
            "serverName": "lantai", "transport": "stdio", "command": "private-command",
            "args": ["private-argument"], "env": {"TOKEN": "private-value"}}}]}])
        self.patch([{"id": "mcp", "config": {"serverName": "other", "transport": "streamable-http",
                    "url": "https://private-host.invalid/mcp?token=private-query",
                    "headers": {"Authorization": "private-header"}}}], home=True)
        before = self.snapshot()
        data = self.observe()
        self.assertFalse(data["mcp"][0]["configured"])
        self.assertEqual(data["dsh"]["mcp_names"], ["other"])
        rendered = json.dumps(data)
        for value in ("private-command", "private-argument", "private-value", "private-host", "private-query", "private-header"):
            self.assertNotIn(value, rendered)
        self.assertEqual(before, self.snapshot())

    def test_disabled_group_and_dynamic_disabled_never_become_confirmed_enabled(self):
        self.patch([{"insert": [{"id": "group", "name": "cordis:group", "group": True,
            "disabled": True, "config": [{"id": "mcp", "name": "@deepseek-ai/dsh-mcp-client",
            "config": {"serverName": "lantai", "transport": "stdio", "command": "never-run"}}]}]}])
        self.assertIs(self.observe()["mcp"][0]["enabled"], False)
        expression = "require('node:fs').writeFileSync('must-not-exist', 'secret-expression')"
        (self.profile / "cordis.patch.yml").write_text(
            "- id: skills\n  disabled: !!js " + json.dumps(expression) + "\n", encoding="utf-8")
        self.skill()
        before = self.snapshot()
        data = self.observe()
        self.assertNotEqual(data["skills"][0]["presence"], "found")
        self.assertNotIn(expression, json.dumps(data))
        self.assertEqual(before, self.snapshot())

    def test_explicit_custom_roots_and_flat_skill_name(self):
        custom = self.root / "custom"
        custom.mkdir()
        (custom / "filename.md").write_text("---\nname: plan\ndescription: flat skill\n---\nFlat body\n", encoding="utf-8")
        self.skill()
        self.patch([{"id": "skills", "config": {"includeDefaultRoots": False, "customSkillDirs": [str(custom)]}}])
        data = self.observe()
        item = data["skills"][0]
        self.assertEqual(item["presence"], "found")
        self.assertEqual(len(item["observations"]), 1)
        self.assertEqual(item["observations"][0]["path"], str(custom / "filename.md"))
        self.assertEqual(item["identity"], "unknown")

    def test_relative_custom_root_without_project_stays_unresolved(self):
        self.patch([{"id": "skills", "config": {"includeDefaultRoots": False, "customSkillDirs": ["skills"]}}])
        data = self.observe(project=None)
        self.assertEqual(data["skills"][0]["presence"], "unknown")
        self.assertTrue(data["coverage"]["uncovered"])

    def test_runtime_bundle_resolution_prefers_installation_and_manifest_order(self):
        self.bundle("fixture-base", [{"id": "shadow", "name": "@deepseek-ai/dsh-mcp-client", "config": {
            "serverName": "wrong-copy", "transport": "stdio", "command": "never-run"}}], root=self.profile)
        self.skill()
        data = self.observe()
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertNotIn("wrong-copy", data["dsh"]["mcp_names"])

    def test_unknown_tag_and_recursive_alias_are_bounded_and_do_not_echo_payload(self):
        for text in ("- insert: !private-secret-payload []\n", "- &loop {insert: [*loop]}\n"):
            with self.subTest(text=text):
                (self.profile / "cordis.patch.yml").write_text(text, encoding="utf-8")
                before = self.snapshot()
                data = self.observe()
                self.assertTrue(data["coverage"]["uncovered"])
                self.assertNotIn("private-secret-payload", json.dumps(data))
                self.assertEqual(before, self.snapshot())

    def test_candidate_profiles_are_unconfirmed_and_home_is_not_a_profile(self):
        (self.dsh / "profiles" / "node_modules").mkdir()
        data = self.observe(candidates=True)
        self.assertEqual(data["status"], "target_unconfirmed")
        self.assertEqual([item["profile"] for item in data["candidates"]], [str(self.profile)])
        self.assertTrue(all(item["confirmed"] is False for item in data["candidates"]))
        mistaken = self.observe(profile=str(self.dsh))
        self.assertEqual(mistaken["status"], "target_unconfirmed")

    def test_rule_candidates_are_metadata_only_and_include_local_overlays(self):
        for name in ("AGENTS.md", "CLAUDE.md", "AGENTS.local.md", "CLAUDE.local.md"):
            (self.project / name).write_text("private-rule-body", encoding="utf-8")
        data = self.observe()
        rules = data["dsh"]["instruction_candidates"]
        expected = {str(self.project / name) for name in ("AGENTS.md", "CLAUDE.md", "AGENTS.local.md", "CLAUDE.local.md")}
        self.assertTrue(expected <= {item["path"] for item in rules if item["state"] == "present"})
        self.assertNotIn("private-rule-body", json.dumps(data))

    def test_mcp_fingerprint_changes_with_private_configuration_but_never_reveals_it(self):
        item = {"id": "mcp", "name": "@deepseek-ai/dsh-mcp-client", "config": {
            "serverName": "lantai", "transport": "stdio", "command": "never-run", "env": {"TOKEN": "private-first"}}}
        self.patch([{"insert": [item]}])
        first = self.observe()
        item["config"]["env"]["TOKEN"] = "private-second"
        self.patch([{"insert": [item]}])
        second = self.observe()
        self.assertNotEqual(first["mcp"][0]["observations"][0]["declaration_fingerprint"],
                            second["mcp"][0]["observations"][0]["declaration_fingerprint"])
        self.assertNotIn("private-first", json.dumps(first))
        self.assertNotIn("private-second", json.dumps(second))

    def test_candidates_and_unknown_parse_work_without_optional_yaml_dependency(self):
        result = subprocess.run([sys.executable, "-B", "-S", "-c", RUN, json.dumps({
            "candidates": True})], cwd=SOURCE, env=self.env, capture_output=True, text=True,
            encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "target_unconfirmed")

    def test_sensitive_symlink_targets_are_not_opened_for_config_or_skill(self):
        private = self.root / ".credentials.yaml"
        private.write_text("private-sentinel-body", encoding="utf-8")
        skill = self.shared / "skills" / "plan"
        skill.mkdir(parents=True)
        try:
            (skill / "SKILL.md").symlink_to(private)
        except OSError as error:
            self.skipTest("Host does not allow file symlinks: " + str(error.winerror if hasattr(error, "winerror") else error.errno))
        self.profile.joinpath("package.json").unlink()
        self.profile.joinpath("package.json").symlink_to(private)
        before = self.snapshot()
        data = self.observe(audit=str(private.resolve()))
        self.assertEqual(data["_private_reads"], 0)
        self.assertNotIn("private-sentinel-body", json.dumps(data))
        self.assertEqual(before, self.snapshot())

    def test_unexpanded_include_prevents_claiming_a_static_winner(self):
        self.skill()
        self.patch([{"insert": [{"id": "included", "name": "cordis:include", "config": {"path": "unread.yml"}}]}])
        data = self.observe()
        self.assertTrue(data["skills"][0]["observations"])
        self.assertFalse(data["skills"][0]["observations"][0]["static_candidate"])

    def test_unresolved_provider_scope_prevents_claiming_another_provider_wins(self):
        self.skill()
        entries = (
            "  config: !!js 'private-expression-not-run'\n",
            "  config:\n    includeDefaultRoots: !!js 'private-expression-not-run'\n",
            "  disabled: !!js 'private-expression-not-run'\n  config: {}\n",
        )
        for entry in entries:
            with self.subTest(entry=entry):
                (self.profile / "cordis.patch.yml").write_text(
                    "- insert:\n  - id: unresolved-provider\n    name: '@deepseek-ai/dsh-skill-filesystem'\n" +
                    "".join("  " + line for line in entry.splitlines(keepends=True)), encoding="utf-8")
                data = self.observe()
                self.assertEqual(data["skills"][0]["presence"], "found")
                self.assertTrue(data["skills"][0]["observations"])
                self.assertTrue(all(not item["static_candidate"] for item in data["skills"][0]["observations"]))
                self.assertNotIn("private-expression-not-run", json.dumps(data))

    def test_unreadable_high_priority_skill_prevents_claiming_lower_root_wins(self):
        self.skill()
        self.skill(self.project / ".dsh" / "skills", text=(
            "---\nname: plan\ndescription: over-limit override\n---\n" + "x" * (2 * 1024 * 1024)))
        data = self.observe()
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertTrue(data["skills"][0]["incomplete_paths"])
        self.assertTrue(all(not item["static_candidate"] for item in data["skills"][0]["observations"]))

    def test_truncated_custom_roots_prevent_claiming_shared_root_wins(self):
        self.skill()
        self.skill(self.project / "unread-tail")
        self.patch([{"id": "skills", "config": {"customSkillDirs": ["empty"] * 4096 + ["unread-tail"]}}])
        data = self.observe()
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertTrue(all(not item["static_candidate"] for item in data["skills"][0]["observations"]))

    def test_sensitive_bundle_patch_is_rejected_without_opening_it(self):
        bundle = self.runtime / "node_modules" / "fixture-base"
        private = bundle / ".credentials.yaml"
        private.write_text("private-sentinel-body", encoding="utf-8")
        self.json_file(bundle / "package.json", {"dsh": {"bundle": {"patch": ".credentials.yaml"}}})
        data = self.observe(audit=str(private.resolve()))
        self.assertEqual(data["_private_reads"], 0)
        self.assertTrue(data["coverage"]["uncovered"])
        self.assertNotIn("private-sentinel-body", json.dumps(data))

    def test_disabled_source_is_reported_and_very_large_rule_budget_is_safe(self):
        self.patch([{"id": "skills", "disabled": True}, {"id": "instructions", "config": {"maxBytes": 10 ** 500}}])
        data = self.observe()
        self.assertTrue(data["dsh"]["skill_roots"])
        self.assertTrue(all(item["disabled_by"] == str(self.profile / "cordis.patch.yml")
                            for item in data["dsh"]["skill_roots"]))
        self.assertTrue(data["dsh"]["instruction_candidates"])
        self.assertTrue(all(item["enabled"] is False for item in data["dsh"]["instruction_candidates"]))

    def add_preset(self, enabled=True, duplicate=False, dynamic_custom=False):
        provider = {"id": "skills", "name": "@deepseek-ai/dsh-skill-filesystem", "config": {}}
        preset = {"id": "standard-preset", "name": "@deepseek-ai/dsh-agent-preset", "disabled": not enabled,
                  "config": {"id": "standard", "plugins": [provider]}}
        values = [{"id": "skills", "disabled": True}, {"insert": [preset]}]
        if duplicate:
            values[-1]["insert"].append({**preset, "id": "duplicate-preset"})
        self.patch(values)
        if dynamic_custom:
            import yaml
            text = yaml.safe_dump(values)
            text = text.replace("config: {}", "config:\n            customSkillDirs:\n            - !!js 'private-expression-not-run'")
            (self.profile / "cordis.patch.yml").write_text(text, encoding="utf-8")

    def test_agent_preset_is_never_implicitly_selected(self):
        self.skill()
        self.add_preset()
        data = self.observe()
        self.assertEqual(data["dsh"]["preset_candidates"][0]["id"], "standard")
        self.assertIsNone(data["dsh"]["selected_preset"])
        self.assertNotEqual(data["skills"][0]["presence"], "found")

    def test_explicit_agent_preset_reads_shared_skills_without_claiming_active(self):
        self.skill()
        self.add_preset()
        before = self.snapshot()
        data = self.observe(preset="standard")
        self.assertEqual(data["dsh"]["selected_preset"], "standard")
        self.assertEqual(data["dsh"]["preset_active"], "unknown")
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertEqual(data["skills"][0]["identity"], "same_content")
        self.assertEqual(data["skills"][0]["observations"][0]["scope"], "selected_preset")
        self.assertEqual(before, self.snapshot())

    def test_disabled_duplicate_or_wrong_preset_never_adds_its_skills(self):
        self.skill()
        for options, preset in (({"enabled": False}, "standard"), ({"duplicate": True}, "standard"), ({}, "other")):
            with self.subTest(options=options, preset=preset):
                self.add_preset(**options)
                data = self.observe(preset=preset)
                self.assertIsNone(data["dsh"]["selected_preset"])
                self.assertNotEqual(data["skills"][0]["presence"], "found")

    def test_dynamic_preset_root_retains_default_candidates_but_no_definite_winner(self):
        self.skill()
        self.add_preset(dynamic_custom=True)
        data = self.observe(preset="standard")
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertFalse(data["skills"][0]["observations"][0]["static_candidate"])
        self.assertNotIn("private-expression-not-run", json.dumps(data))

    def test_invalid_selected_preset_tree_does_not_confirm_host_winner(self):
        self.skill()
        self.patch([{"insert": [{"id": "preset", "name": "@deepseek-ai/dsh-agent-preset", "config": {
            "id": "standard", "plugins": [{"id": "invalid-group", "name": "cordis:group", "config": None}]}}]}])
        data = self.observe(preset="standard")
        self.assertIsNone(data["dsh"]["selected_preset"])
        self.assertEqual(data["skills"][0]["presence"], "found")
        self.assertTrue(all(not item["static_candidate"] for item in data["skills"][0]["observations"]))


if __name__ == "__main__":
    unittest.main()
