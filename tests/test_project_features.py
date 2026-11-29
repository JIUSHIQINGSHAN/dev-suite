from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'source' / 'project' / 'project-memory.py'


class ProjectFeatures(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / '.scratch'
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'project'
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not any(s in k.lower() for s in ('token', 'secret', 'password', 'api_key', 'credential'))}
        self.env.update(HOME=str(self.base / 'home'), USERPROFILE=str(self.base / 'home'),
                        PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0',
                        TEMP=str(self.base), TMP=str(self.base))
        result = subprocess.run(['git', 'init', '--quiet', '--template=', str(self.repo)],
                                env=self.env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def command(self, action, *args, ok=True):
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), action, '--project', str(self.repo), *map(str, args)],
                                cwd=self.repo, env=self.env, capture_output=True, text=True,
                                encoding='utf-8', timeout=30)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def apply(self, action, *args):
        preview = self.command(action, *args)
        return self.command(action, *args, '--plan-id', preview['plan_id'], '--apply')

    def test_existing_readme_is_reused_instead_of_duplicate_overview(self):
        (self.repo / 'README.md').write_text('# Product\nExisting owner goals.\n', encoding='utf-8')
        preview = self.command('prepare')
        self.assertNotIn(str(self.repo / 'docs/project/OVERVIEW.md'), preview['would_create'])
        self.assertIn('README.md', preview['documentation']['roles']['overview'])

    def test_non_object_saved_metadata_is_rejected_without_traceback_or_overwrite(self):
        state = self.repo / '.git/agent-suite-project'
        for relative, action in (('documents.json', 'prepare'), ('tasks/alpha.json', 'tasks'),
                                 ('evidence/' + 'a' * 32 + '.json', 'evidence')):
            with self.subTest(record=relative):
                path = state / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'[]')
                result = self.command(action, ok=False)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn('Traceback', result.stderr)
                self.assertEqual(path.read_bytes(), b'[]')
                path.unlink()

    def test_review_cannot_patch_git_or_client_config_through_windows_path_aliases(self):
        source = self.repo / 'README.md'
        source.write_text('# Owner facts\n', encoding='utf-8')
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        for prefix in ('.GIT', '.git.', '.git ', '.CLAUDE', '.CODEX', '.PI'):
            with self.subTest(prefix=prefix):
                target = self.repo / prefix / 'foreign.md'
                review = self.base / 'review.json'
                review.write_text(json.dumps({
                    'schema': 1, 'project': str(self.repo), 'sources': {'README.md': sha},
                    'roles': {'overview': ['README.md']},
                    'patches': [{'path': prefix + '/foreign.md', 'before_sha256': None,
                                 'text': 'Injected metadata\n',
                                 'sources': [{'path': 'README.md', 'sha256': sha, 'lines': [1, 1]}]}],
                }), encoding='utf-8')
                result = self.command('prepare', '--review', review, ok=False)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn('Traceback', result.stderr)
                self.assertFalse(target.exists())

    def test_two_tasks_keep_separate_revisions_and_reject_stale_updates(self):
        def task(name, goal, revision=0):
            path = self.base / (name + '-record.json')
            path.write_text(json.dumps({'schema': 1, 'task_id': name, 'expected_revision': revision,
                                        'goal': goal, 'state': 'paused', 'next': 'Wait for explicit authorization',
                                        'acceptance': ['A real check passes'], 'owner': name}), encoding='utf-8')
            return path
        first = task('alpha', 'First task')
        second = task('beta', 'Independent task')
        self.apply('task-update', '--record', first)
        self.apply('task-update', '--record', second)
        listing = self.command('tasks')
        self.assertIsNone(listing['selected_task'])
        self.assertEqual({t['task_id']: t['goal'] for t in listing['tasks']},
                         {'alpha': 'First task', 'beta': 'Independent task'})
        update = task('alpha', 'Updated goal', 1)
        preview = self.command('task-update', '--record', update)
        self.apply('task-update', '--record', update)
        result = self.command('task-update', '--record', update, '--plan-id', preview['plan_id'], '--apply', ok=False)
        self.assertIn('版本', result.stderr)
        listing = self.command('tasks')
        self.assertEqual({t['task_id']: t['revision'] for t in listing['tasks']}, {'alpha': 2, 'beta': 1})

    def test_verification_history_becomes_stale_after_component_configuration_change(self):
        profile = self.base / 'client-profile'
        profile.mkdir()
        config = profile / '.claude.json'
        config.write_text('{"mcpServers": {}}', encoding='utf-8')
        selection = ('--client', 'claude', '--profile', profile)
        self.apply('enroll', *selection, '--runtime-dir', self.base / 'runtime')
        verified = self.apply('verify', *selection)
        self.assertEqual(verified['evidence']['result']['runtime_integrity']['integrity'], 'passed')
        self.assertEqual(verified['evidence']['result']['mcp_handshake'], 'not_run')
        original = self.command('evidence')['evidence'][0]
        self.assertEqual(original['freshness'], 'current')
        config.write_text('{"mcpServers": {"owner": {"command": "changed"}}}', encoding='utf-8')
        history = self.command('evidence')['evidence']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['freshness'], 'stale')
        self.assertEqual(history[0]['evidence_id'], original['evidence_id'])

    def test_unread_deep_documentation_is_reported_before_creating_scaffolds(self):
        path = self.repo / 'existing/a/b/c/README.md'
        path.parent.mkdir(parents=True)
        path.write_text('# Existing authoritative docs\n', encoding='utf-8')
        preview = self.command('prepare')
        self.assertEqual(preview['status'], 'needs_review')
        self.assertTrue(preview['documentation']['issues'])
        self.assertFalse(preview['would_create'])

    def test_subproject_observes_parent_rules_without_writing_above_scope(self):
        (self.repo / 'AGENTS.md').write_text('Keep project documentation in design/.\n', encoding='utf-8')
        selected = self.repo / 'apps/one'
        selected.mkdir(parents=True)
        original = self.repo
        self.repo = selected
        preview = self.command('prepare')
        self.assertEqual(preview['status'], 'needs_review')
        self.assertIn(str(original / 'AGENTS.md'), [item['path'] for item in preview['inherited_rules']])
        self.assertFalse(preview['would_create'])

    def test_dsh_local_rules_are_read_and_inherited_before_initializing_project(self):
        names = ('AGENTS.local.md', 'CLAUDE.local.md')
        for name in names:
            (self.repo / name).write_text('Keep local project documentation in design/.\n', encoding='utf-8')
        at_root = self.command('prepare')
        for name in names:
            self.assertIn(name, at_root['documentation']['roles']['rules'])
        self.assertNotIn(str(self.repo / 'AGENTS.md'), at_root['would_create'])
        original = self.repo
        selected = original / 'apps/one'
        selected.mkdir(parents=True)
        self.repo = selected
        preview = self.command('prepare')
        self.assertEqual(preview['status'], 'needs_review')
        observed = {item['path'] for item in preview['inherited_rules']}
        for name in names:
            self.assertIn(str(original / name), observed)
        self.assertFalse(preview['would_create'])


if __name__ == '__main__':
    unittest.main()
