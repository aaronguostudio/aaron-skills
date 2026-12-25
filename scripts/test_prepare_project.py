"""Tests for the project preparation tool (skills/prepare-project/scripts/prepare_project.py).

Every case runs the real command against a made-up project in a temporary folder.

    python3 -m unittest discover -s scripts -p 'test_prepare_project.py'
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parent.parent / 'skills' / 'prepare-project'
TOOL = SKILL / 'scripts' / 'prepare_project.py'

OWN = '# Harbour\n\nBooking for a small marina.\n\n## Commands\n\n- `pnpm test:unit` runs the unit tests.\n'
RULES_1 = '<!-- version: 1 -->\n## How work is done here\n\n1. Test first.\n'
RULES_2 = '<!-- version: 2 -->\n## How work is done here\n\n1. Test first.\n2. Report what ran.\n'


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        # The person running this may have hooks of their own; the cases must not see them.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=str(self.base / 'gitconfig'), GIT_CONFIG_NOSYSTEM='1')
        (self.base / 'gitconfig').write_text('[user]\n\tname = t\n\temail = t@example.test\n')
        self.repo = self.project('harbour')
        self.v1 = self.write(self.base / 'v1.md', RULES_1)
        self.v2 = self.write(self.base / 'v2.md', RULES_2)

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def project(self, name, agents=OWN):
        repo = self.base / name
        self.write(repo / 'package.json', json.dumps({'scripts': {'test:unit': 'vitest run'}}))
        self.write(repo / '.github/workflows/ci.yml', 'on: pull_request\n')
        if agents is not None:
            self.write(repo / 'AGENTS.md', agents)
        return repo

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True,
                              text=True, encoding='utf-8', env=self.env)

    def git(self, *args, repo=None, ok=True):
        done = subprocess.run(['git', '-C', str(repo or self.repo), *map(str, args)], capture_output=True,
                              text=True, encoding='utf-8', env=self.env)
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def sync(self, *args, rules=None, repo=None):
        return self.run_tool('sync', repo or self.repo, '--rules', rules or self.v1, *args)

    def findings(self, *repos, rules=None):
        done = self.run_tool('check', *(repos or (self.repo,)), '--rules', rules or self.v1, '--json')
        self.assertIn(done.returncode, (0, 1), done.stderr)
        return json.loads(done.stdout)

    def ids(self, rules=None):
        return {item['id'] for item in self.findings(rules=rules)['projects'][0]['findings']}

    def agents(self, repo=None):
        return ((repo or self.repo) / 'AGENTS.md').read_bytes().decode('utf-8')


class Sync(Case):
    def test_without_write_it_shows_the_change_and_saves_nothing(self):
        done = self.sync()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('+1. Test first.', done.stdout)
        self.assertEqual(self.agents(), OWN)

    def test_write_adds_the_rules_and_keeps_every_byte_the_project_wrote(self):
        self.assertEqual(self.sync('--write').returncode, 0)
        self.assertTrue(self.agents().startswith(OWN))
        self.assertIn('1. Test first.', self.agents())

    def test_a_second_write_changes_nothing(self):
        self.sync('--write')
        once = self.agents()
        self.assertEqual(self.sync('--write').returncode, 0)
        self.assertEqual(self.agents(), once)

    def test_an_update_replaces_only_the_shared_part(self):
        self.sync('--write')
        after = '\n## Releases\n\nAsk the harbour master.\n'
        self.write(self.repo / 'AGENTS.md', self.agents() + after)
        self.assertEqual(self.sync('--write', rules=self.v2).returncode, 0)
        self.assertIn('2. Report what ran.', self.agents())
        self.assertEqual(self.agents().count('1. Test first.'), 1)
        self.assertTrue(self.agents().startswith(OWN))
        self.assertTrue(self.agents().endswith(after))

    def test_older_rules_never_replace_newer_ones(self):
        self.sync('--write', rules=self.v2)
        newer = self.agents()
        done = self.sync('--write', rules=self.v1)
        self.assertEqual(done.returncode, 1)
        self.assertIn('newer', done.stderr)
        self.assertEqual(self.agents(), newer)
        self.assertIn('shared-newer', self.ids(rules=self.v1))

    def test_a_shared_part_someone_edited_is_not_overwritten(self):
        self.sync('--write')
        edited = self.agents().replace('Test first.', 'Test first, except spikes.')
        self.write(self.repo / 'AGENTS.md', edited)
        done = self.sync('--write', rules=self.v2)
        self.assertEqual(done.returncode, 1)
        self.assertIn('--replace-edited', done.stderr)
        self.assertEqual(self.agents(), edited)
        self.assertEqual(self.sync('--write', '--replace-edited', rules=self.v2).returncode, 0)
        self.assertNotIn('except spikes', self.agents())

    def test_sync_and_check_agree_when_the_recorded_mark_is_wrong(self):
        self.sync('--write')
        self.write(self.repo / 'AGENTS.md', re.sub('sha=[0-9a-f]{12}', 'sha=' + '0' * 12, self.agents()))
        self.assertIn('shared-edited', self.ids())
        self.assertEqual(self.sync('--write').returncode, 1)
        self.assertEqual(self.sync('--write', '--replace-edited').returncode, 0)
        self.assertFalse({i for i in self.ids() if i.startswith('shared-')})

    def test_broken_markers_are_refused(self):
        self.sync('--write')
        good = self.agents()
        end = next(line for line in good.splitlines() if 'shared-rules:end' in line)
        for broken in (good.replace(end, ''), good + good[len(OWN):]):
            with self.subTest(broken=broken[-40:]):
                self.write(self.repo / 'AGENTS.md', broken)
                self.assertEqual(self.sync('--write', '--replace-edited').returncode, 1)
                self.assertEqual(self.agents(), broken)
                self.assertIn('shared-broken', self.ids())

    def test_windows_line_endings_stay(self):
        self.write(self.repo / 'AGENTS.md', OWN.replace('\n', '\r\n'))
        self.sync('--write')
        self.assertNotIn('\n', self.agents().replace('\r\n', ''))
        self.assertNotIn('shared-edited', self.ids())
        self.assertNotIn('shared-behind', self.ids())

    def test_mixed_line_endings_are_refused_not_rewritten(self):
        mixed = OWN.replace('\n', '\r\n', 1)
        self.write(self.repo / 'AGENTS.md', mixed)
        self.assertEqual(self.sync('--write').returncode, 1)
        self.assertEqual(self.agents(), mixed)

    @unittest.skipIf(os.name == 'nt', 'Windows has no such file modes')
    def test_saving_keeps_who_may_read_the_file(self):
        (self.repo / 'AGENTS.md').chmod(0o664)
        self.assertEqual(self.sync('--write').returncode, 0)
        self.assertEqual((self.repo / 'AGENTS.md').stat().st_mode & 0o777, 0o664)

    def test_rules_without_a_version_are_an_error(self):
        unnumbered = self.write(self.base / 'unnumbered.md', '## Rules\n\n1. Test first.\n')
        done = self.sync('--write', rules=unnumbered)
        self.assertEqual(done.returncode, 2)
        self.assertIn('version', done.stderr)
        self.assertEqual(self.agents(), OWN)

    def test_a_formatter_that_moves_white_space_is_not_an_edit(self):
        long = self.write(self.base / 'long.md', RULES_1 + '2. Say plainly\n   what you did not check.\n')
        self.sync('--write', rules=long)
        formatted = self.agents().replace('plainly\n   what', 'plainly what').replace('\n<!-- shared-rules:end', '\n\n\n<!-- shared-rules:end')
        self.assertNotEqual(formatted, self.agents())
        self.write(self.repo / 'AGENTS.md', formatted)
        self.assertFalse({i for i in self.ids(rules=long) if i.startswith('shared-')})
        self.assertEqual(self.sync('--write', rules=long).returncode, 0)
        self.assertEqual(self.agents(), formatted, 'sync and the formatter must not undo each other')
        self.assertEqual(self.sync('--write', rules=self.v2).returncode, 0)
        self.assertIn('2. Report what ran.', self.agents())

    def test_a_project_without_the_file_is_told_to_set_up_first(self):
        bare = self.project('bare', agents=None)
        done = self.sync('--write', repo=bare)
        self.assertEqual(done.returncode, 1)
        self.assertFalse((bare / 'AGENTS.md').exists())

    @unittest.skipIf(os.name == 'nt', 'Creating a symlink may need an elevated Windows token')
    def test_a_link_out_of_the_project_is_not_followed(self):
        outside = self.write(self.base / 'elsewhere.md', OWN)
        (self.repo / 'AGENTS.md').unlink()
        (self.repo / 'AGENTS.md').symlink_to(outside)
        self.assertEqual(self.sync('--write').returncode, 1)
        self.assertEqual(outside.read_text(encoding='utf-8'), OWN)

    def test_only_the_named_project_changes(self):
        neighbour = self.project('neighbour')
        self.sync('--write')
        self.assertEqual(self.agents(neighbour), OWN)


class Check(Case):
    def test_states_of_the_shared_part(self):
        self.assertIn('shared-missing', self.ids())
        self.sync('--write')
        self.assertFalse({i for i in self.ids() if i.startswith('shared-')})
        self.assertIn('shared-behind', self.ids(rules=self.v2))
        self.write(self.repo / 'AGENTS.md', self.agents().replace('Test first.', 'Test later.'))
        self.assertIn('shared-edited', self.ids())

    def test_exit_status_says_whether_anything_needs_fixing(self):
        self.assertEqual(self.run_tool('check', self.repo, '--rules', self.v1).returncode, 1)
        self.sync('--write')
        done = self.run_tool('check', self.repo, '--rules', self.v1)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_a_missing_folder_is_an_error_not_a_clean_result(self):
        self.assertEqual(self.run_tool('check', self.base / 'nowhere').returncode, 2)

    def test_claude_md_that_hides_the_rules(self):
        self.assertNotIn('claude-hides-agents', self.ids())
        for where in ('CLAUDE.md', '.claude/CLAUDE.md'):
            with self.subTest(where=where):
                path = self.write(self.repo / where, '# Notes\n')
                self.assertIn('claude-hides-agents', self.ids())
                self.write(path, '# Notes\n\n@AGENTS.md\n' if where == 'CLAUDE.md' else '@../AGENTS.md\n')
                self.assertFalse({i for i in self.ids() if i.startswith('claude-')})
                path.unlink()

    def test_claude_md_that_names_the_rules_without_importing_them_is_a_note(self):
        self.sync('--write')
        self.write(self.repo / 'CLAUDE.md', 'Read `AGENTS.md` first.\n')
        self.assertIn('claude-names-agents', self.ids())
        self.assertNotIn('claude-hides-agents', self.ids())
        self.assertEqual(self.run_tool('check', self.repo, '--rules', self.v1).returncode, 0)

    def test_a_command_the_project_does_not_have(self):
        self.assertNotIn('dead-command', self.ids())
        self.write(self.repo / 'AGENTS.md', OWN + '\n```bash\npnpm test:ghost\nnpm run ghost\n```\n')
        found = [f for f in self.findings()['projects'][0]['findings'] if f['id'] == 'dead-command']
        self.assertEqual(sorted(f['about'] for f in found), ['npm run ghost', 'pnpm test:ghost'])

    def test_ordinary_package_manager_use_is_not_reported(self):
        self.write(self.repo / 'AGENTS.md', OWN + '\n```bash\npnpm install\npnpm exec tsc --noEmit\nnpm ci\n'
                   'pnpm --filter web test:ghost\npnpm run <name>\n```\nUse pnpm workspaces.\n')
        self.assertNotIn('dead-command', self.ids())

    def test_a_link_to_a_file_that_is_gone(self):
        self.write(self.repo / 'docs/PRODUCT.md', 'See [the plan](plan.md#now), [site](https://example.com) and [top](#top).\n')
        found = [f for f in self.findings()['projects'][0]['findings'] if f['id'] == 'dead-link']
        self.assertEqual([(f['file'], f['about']) for f in found], [('docs/PRODUCT.md', 'plan.md#now')])
        self.write(self.repo / 'docs/plan.md', 'Now.\n')
        self.assertNotIn('dead-link', self.ids())

    def test_open_questions_are_counted_and_do_not_fail(self):
        self.sync('--write')
        self.write(self.repo / 'docs/SECURITY.md', '# Security\n\n**Open:** who may export bookings?\n')
        report = self.findings()
        self.assertEqual(report['projects'][0]['open'], 1)
        self.assertEqual(self.run_tool('check', self.repo, '--rules', self.v1).returncode, 0)

    def test_a_long_rule_file_is_a_note(self):
        self.write(self.repo / 'AGENTS.md', OWN + 'word ' * 1500 + '\n')
        self.sync('--write')
        self.assertIn('agents-long', self.ids())
        self.assertEqual(self.run_tool('check', self.repo, '--rules', self.v1).returncode, 0)

    def test_which_documents_exist(self):
        docs = self.findings()['projects'][0]['docs']
        self.assertEqual(docs, {'PRODUCT.md': None, 'DESIGN.md': None, 'SECURITY.md': None})
        for name in ('docs/PRODUCT.md', 'DESIGN.md', 'docs/THREAT-MODEL.md'):
            self.write(self.repo / name, 'Text.\n')
        docs = self.findings()['projects'][0]['docs']
        self.assertEqual(docs, {'PRODUCT.md': 'docs/PRODUCT.md', 'DESIGN.md': 'DESIGN.md',
                                'SECURITY.md': 'docs/THREAT-MODEL.md'})

    def test_several_projects_are_reported_apart(self):
        self.sync('--write')
        bare = self.project('bare', agents=None)
        first, second = self.findings(self.repo, bare)['projects']
        self.assertEqual([f['id'] for f in first['findings'] if f['fix']], [])
        self.assertEqual([f['id'] for f in second['findings'] if f['fix']], ['agents-missing'])


HOOK = '.githooks/pre-push'


class RunsByItself(Case):
    def setUp(self):
        super().setUp()
        self.sync('--write')
        (self.repo / '.github/workflows/ci.yml').unlink()

    def workflow(self, on, name='ci.yml'):
        self.write(self.repo / '.github/workflows' / name, f'name: x\n{on}\njobs:\n  push:\n    runs-on: ubuntu-latest\n')

    def automatic(self):
        return self.findings()['projects'][0]['automatic']

    def test_nothing_runs_the_checks(self):
        self.assertEqual({i for i in self.ids()}, {'nothing-automatic'})
        self.assertEqual(self.run_tool('check', self.repo, '--rules', self.v1).returncode, 1)

    def test_ci_counts_when_a_change_starts_it(self):
        for on in ('on: push', 'on: [push, workflow_dispatch]', '"on":\n  pull_request:', 'on:\n- push',
                   'on:\n  push:\n    branches: [main]\n    tags: [v*]', 'on:\n  merge_group:'):
            with self.subTest(on):
                self.workflow(on)
                self.assertEqual(self.automatic(), ['CI (ci.yml)'])
                self.assertNotIn('nothing-automatic', self.ids())

    def test_ci_that_waits_for_a_person_a_clock_or_a_tag_does_not_count(self):
        for on in ('on: workflow_dispatch', 'on:\n  workflow_dispatch:  # was: push and pull_request',
                   'on:\n  schedule:\n    - cron: "0 5 * * *"', 'on:\n  push:\n    tags: ["v*"]',
                   'on:\n  push:\n    tags:\n      - v*\n  workflow_dispatch:'):
            with self.subTest(on):
                self.workflow(on)
                self.assertEqual(self.automatic(), [])
                self.assertIn('nothing-automatic', self.ids())

    def test_hook_tools_and_other_ci_count(self):
        for name, said in (('.husky/pre-push', 'husky'), ('lefthook.yml', 'lefthook'), ('.pre-commit-config.yaml', 'pre-commit'),
                           ('.gitlab-ci.yml', 'CI (.gitlab-ci.yml)'), ('azure-pipelines.yml', 'CI (azure-pipelines.yml)')):
            with self.subTest(name):
                path = self.write(self.repo / name, 'x: 1\n')
                self.assertEqual(self.automatic(), [said])
                path.unlink()

    def test_a_hook_counts_only_where_it_is_switched_on(self):
        self.git('init', '-q')
        self.write(self.repo / HOOK, '#!/bin/sh\nmake check\n').chmod(0o755)
        self.assertEqual(self.automatic(), [])
        self.assertEqual(self.ids(), {'hook-off'})
        self.git('config', 'core.hooksPath', '.githooks')
        self.assertEqual(self.automatic(), ['pre-push hook'])
        self.assertEqual(self.ids(), set())
        if os.name != 'nt':
            (self.repo / HOOK).chmod(0o644)
            self.assertEqual(self.ids(), {'hook-off'})

    def off(self):
        return next(f['message'] for f in self.findings()['projects'][0]['findings'] if f['id'] == 'hook-off')

    def test_switching_a_hook_on_names_what_that_would_stop(self):
        # Git runs hooks from one folder only, and this person has one of their own.
        self.git('init', '-q')
        self.write(self.repo / HOOK, '#!/bin/sh\nmake check\n').chmod(0o755)
        self.assertNotIn('would stop', self.off())
        self.write(self.repo / '.git/hooks/post-checkout', '#!/bin/sh\n').chmod(0o755)
        self.assertIn('would stop: post-checkout', self.off())

    def test_the_command_it_gives_switches_the_hook_on(self):
        self.git('init', '-q')
        self.write(self.repo / HOOK, '#!/bin/sh\nmake check\n').chmod(0o755)
        self.assertEqual(self.off().split('with: ')[1], 'git config core.hooksPath .githooks')
        self.git('config', 'core.hooksPath', '.githooks')
        if os.name != 'nt':
            (self.repo / HOOK).chmod(0o644)
            self.assertEqual(self.off().split('with: ')[1], 'chmod +x .githooks/pre-push')

    def test_a_project_inside_a_repository_is_covered_by_what_runs_for_all_of_it(self):
        self.git('init', '-q')
        inside = self.project('harbour/apps/web')
        (inside / '.github/workflows/ci.yml').unlink()
        self.sync('--write', repo=inside)
        self.workflow('on: pull_request')
        self.assertEqual(self.findings(inside)['projects'][0]['automatic'], ['CI (ci.yml)'])


class Shipped(Case):
    def test_the_rules_that_ship_install_and_then_check_clean(self):
        self.assertEqual(self.run_tool('sync', self.repo, '--write').returncode, 0)
        done = self.run_tool('check', self.repo)
        self.assertEqual(done.returncode, 0, done.stdout)


if __name__ == '__main__':
    unittest.main()
