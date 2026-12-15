"""Black-box regression tests for the optional Verify fault runner."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / 'skills/verify-delivery/scripts/verify_checks.py'
PROBE = """from price import price
import sys
ok = price(3) == 6
print('PASS double' if ok else 'FAIL double')
sys.exit(0 if ok else 1)
"""


class FaultChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'price.py'
        self.source.write_text('def price(n): return n * 2\n')
        self.probe = self.root / 'probe.py'
        self.probe.write_text(PROBE)
        self.plan = dict(risk='standard', files=['price.py', 'probe.py'],
                         command=['{python}', 'probe.py'], cases=[
            {'id': 'lost', 'claim': 'Three pairs cost six', 'file': 'price.py',
             'before': 'n * 2', 'after': 'n', 'pass': 'PASS double', 'fail': 'FAIL double'},
            {'id': 'order', 'claim': 'Order of multiplication is irrelevant',
             'file': 'price.py', 'before': 'n * 2', 'after': '2 * n', 'kind': 'equivalent'}])

    def cli(self, *extra, expected=0):
        (self.root / 'plan.json').write_text(json.dumps(self.plan))
        result = subprocess.run([sys.executable, '-B', str(TOOL), 'plan.json', *extra],
                                cwd=self.root, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result.stdout.strip()

    def check(self, expected=0, *args):
        pin = self.cli('--fingerprint')
        return json.loads(self.cli('--pin', pin, *args, expected=expected))

    def test_fixed_check_rejects_fault_and_tolerates_refactor_in_fresh_copies(self):
        self.plan['risk'] = 'high'
        self.probe.write_text("open('marker', 'x').close()\n" + PROBE)
        data = self.check()
        self.assertEqual([r['status'] for r in data['cases']], ['caught', 'stable'])
        self.assertGreaterEqual(data['repeat'], 2)
        self.assertFalse((self.root / 'marker').exists())
        self.assertIn('n * 2', self.source.read_text())

    def test_constant_or_self_comparison_is_a_gap(self):
        for condition in ['True', 'price(3) == price(3)']:
            with self.subTest(condition=condition):
                self.probe.write_text(PROBE.replace('price(3) == 6', condition))
                self.assertEqual(self.check(1)['cases'][0]['status'], 'missed')

    def test_refactor_failure_is_not_a_successful_kill(self):
        self.probe.write_text(PROBE.replace('price(3) == 6', "'n * 2' in open('price.py').read()"))
        self.assertEqual(self.check(1)['cases'][1]['status'], 'brittle')

    def test_unrelated_error_missing_or_conflicting_signals_and_timeout_never_count(self):
        for injected in ["raise RuntimeError('FAIL double')", "print('FAIL double'); sys.exit(2)",
                         "print('PASS double')", "sys.exit(0)", "import time; time.sleep(4)"]:
            with self.subTest(injected=injected):
                self.probe.write_text(PROBE.replace('ok = ', 'if price(3) == 3: '+injected+'\nok = '))
                result = self.check(2, '--timeout', '1')
                self.assertEqual(result['cases'][0]['status'], 'inconclusive')

    def test_cannot_mutate_the_grader_to_manufacture_a_failure(self):
        self.plan['cases'] = [{**self.plan['cases'][0], 'file': 'probe.py',
                               'before': '== 6', 'after': '== 7'}]
        self.assertIn('probe', json.loads(self.cli('--fingerprint', expected=2))['problem'])

    def test_neighbor_can_be_inconsistent_even_while_target_fails(self):
        self.plan['risk'] = 'high'
        self.plan['cases'].append({'id': 'four', 'claim': 'Four pairs cost eight', 'file': 'price.py',
                                   'before': 'n * 2', 'after': '0 if n == 4 else n * 2',
                                   'pass': 'PASS four', 'fail': 'FAIL four'})
        self.probe.write_text(PROBE.split('sys.exit')[0] + f"""
from pathlib import Path
flag = Path({str(self.root / 'flag')!r})
other = price(4) == 8
if not ok and not flag.exists():
    other = True
    flag.touch()
print('PASS four' if other else 'FAIL four')
sys.exit(0 if ok and other else 1)
""")
        self.assertEqual(self.check(2)['cases'][0]['status'], 'inconclusive')

    def test_crash_after_failure_marker_is_inconclusive(self):
        self.probe.write_text(PROBE.replace('sys.exit(', 'if not ok: raise RuntimeError("setup")\nsys.exit('))
        self.assertEqual(self.check(2)['cases'][0]['status'], 'inconclusive')

    def test_unhealthy_baseline_and_rewritten_input_stop_the_run(self):
        for contents in ['print("skipped")', 'print("FAIL double"); raise SystemExit(1)',
                         "open('price.py','w').close(); print('PASS double')"]:
            with self.subTest(contents=contents):
                self.probe.write_text(contents)
                data = self.check(2)
                self.assertFalse(data['cases'])
                self.assertIn('baseline', data['problem'])
                self.assertIn('n * 2', self.source.read_text())

    def test_pin_covers_test_and_plan_but_allows_target_implementation_changes(self):
        pin = self.cli('--fingerprint')
        self.source.write_text('# reworked\n' + self.source.read_text())
        self.assertEqual(self.cli('--fingerprint'), pin)
        self.probe.write_text("raise SystemExit(5)")
        self.assertIn('pin', json.loads(self.cli('--pin', pin, expected=2))['problem'])
        self.probe.write_text(PROBE)
        self.plan['cases'][0]['after'] = '0'
        self.assertIn('pin', json.loads(self.cli('--pin', pin, expected=2))['problem'])

    def test_rejects_ambiguous_or_duplicate_edits_and_unsafe_inputs(self):
        self.source.write_text('def price(n): return n * 2 # n * 2')
        self.assertIn('once',json.loads(self.cli('--fingerprint', expected=2))['problem'])
        self.source.write_text('def price(n): return n * 2')
        self.plan['cases'].append({**self.plan['cases'][0], 'id':'copy'})
        self.assertIn('duplicate',json.loads(self.cli('--fingerprint',expected=2))['problem'])
        self.plan['cases'].pop()
        for bad in ['../price.py', str(self.source), 'probe.py']:
            self.plan['files'] = ['price.py','probe.py',bad]
            self.assertIn('problem', json.loads(self.cli('--fingerprint',expected=2)))

    def test_independent_fault_needs_its_own_failure(self):
        self.plan['cases'].append({'id': 'other', 'claim': 'Other calculation', 'file': 'price.py',
                                   'before': 'n * 2', 'after': 'n - 1',
                                   'pass': 'PASS other', 'fail': 'FAIL other'})
        self.probe.write_text("print('PASS other')\n" + PROBE)
        data = self.check(2)
        self.assertEqual([r['status'] for r in data['cases']], ['caught','stable','inconclusive'])
        self.assertEqual(data['exceptions'], ['other'])

    def test_reviewer_can_read_only_the_exceptions(self):
        self.plan['risk'] = 'critical'
        self.probe.write_text(PROBE.replace('price(3) == 6', 'True'))
        data = self.check(1, '--brief')
        self.assertEqual(data['repeat'], 3)
        self.assertEqual(data['status'], 'gaps')
        self.assertEqual(data['counts'], {'missed': 1, 'stable': 1})
        self.assertEqual([r['id'] for r in data['attention']], ['lost'])
        self.assertIn('claim', data['attention'][0])
        self.assertNotIn('runs', data['attention'][0])

    def test_feature_run_rejects_implicit_coverage_and_incomplete_evidence(self):
        pin = self.cli('--fingerprint')
        error = json.loads(self.cli('--feature', '--pin', pin, expected=2))
        self.assertIn('feature', error['problem'])
        for axes in [
            {},
            {'symmetry': ['lost', 'lost'], 'isolation': 'lost'},
            {'symmetry': ['lost', 'order'], 'isolation': 'lost'},
            {'symmetry': ['lost', 'unknown'], 'isolation': 'lost'},
            {'symmetry': {'not_applicable': ''}, 'isolation': 'lost'},
            {'symmetry': {'not_applicable': 'No ordering'}, 'isolation': 'order'},
        ]:
            with self.subTest(axes=axes):
                self.plan['feature'] = axes
                self.assertIn('feature', json.loads(self.cli('--fingerprint', expected=2))['problem'])

    def test_feature_cannot_double_count_one_observation_as_both_directions(self):
        self.plan['cases'].append({**self.plan['cases'][0], 'id': 'repeat', 'after': 'n + 1'})
        self.plan['feature'] = {'symmetry': ['lost', 'repeat'], 'isolation': 'lost'}
        self.assertIn('distinct', json.loads(self.cli('--fingerprint', expected=2))['problem'])

    def test_feature_exceptions_remain_visible_and_fault_detection_still_runs(self):
        axes = {'symmetry': {'not_applicable': 'No label order in multiplication'},
                'isolation': {'not_applicable': 'Pure function with one scalar input'}}
        self.plan['feature'] = axes
        data = self.check(0, '--feature', '--brief')
        self.assertEqual(data['feature'], axes)
        self.assertEqual(data['counts'], {'caught': 1, 'stable': 1})
        self.probe.write_text(PROBE.replace('price(3) == 6', 'True'))
        self.assertEqual(self.check(1, '--feature')['cases'][0]['status'], 'missed')

    def test_real_probe_from_a_clean_export(self):
        import bundle
        import shutil
        dest = self.root / 'export'
        bundle.build(dest)
        skill = dest / 'skills/verify-delivery'
        for filename in ('plan.json', 'probe.mjs'):
            shutil.copyfile(skill / 'examples/fieldnote' / filename, self.root / filename)
        shutil.copyfile(dest / 'examples/feature-blueprint/model.mjs', self.root / 'model.mjs')
        command = [sys.executable, '-B', str(skill / 'scripts/verify_checks.py'), 'plan.json']
        pin = subprocess.check_output(command + ['--fingerprint'], cwd=self.root, text=True).strip()
        raw = subprocess.check_output(command + ['--feature', '--pin', pin], cwd=self.root, text=True)
        self.assertEqual(json.loads(raw)['feature'], {
            'symmetry': ['same-day', 'backwards'], 'isolation': 'drafts'})
        results = {r['id']: r['status'] for r in json.loads(raw)['cases']}
        self.assertEqual(results, {'drafts': 'caught', 'purpose': 'caught', 'same-day': 'caught',
                                   'backwards': 'caught', 'retry': 'caught', 'history': 'caught', 'benign': 'stable'})

    @unittest.skipIf(os.name == 'nt', 'Creating a symlink may need an elevated Windows token')
    def test_no_symlink_inputs(self):
        (self.root / 'link').symlink_to(self.source)
        self.plan['files'].append('link')
        self.assertIn('problem',json.loads(self.cli('--fingerprint',expected=2)))
