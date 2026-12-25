"""An update goes out only for a published release whose own tag passed Checks."""
import unittest

from update_gate import DESCRIPTOR, decide


def run(conclusion, tag='v1.2.3', number=7, event='push', status='completed'):
    return {'event': event, 'head_branch': tag, 'run_number': number, 'status': status, 'conclusion': conclusion, 'html_url': 'https://x.test/run'}


def release(**changes):
    return {'draft': False, 'prerelease': False, 'assets': [], **changes}


class UpdateGateTest(unittest.TestCase):
    def outcome(self, *runs, on=None, tag='v1.2.3', reason=''):
        attach, stop, text = decide(tag, release() if on is None else on, list(runs), reason)
        self.assertTrue(text)
        return attach, stop

    def test_a_passed_tag_goes_out_and_a_failed_or_cancelled_one_is_stopped(self):
        self.assertEqual(self.outcome(run('success')), (True, False))
        for conclusion in ('failure', 'cancelled', 'timed_out', 'skipped'):
            self.assertEqual(self.outcome(run(conclusion)), (False, True), conclusion)

    def test_checks_that_have_not_finished_are_waited_for(self):
        self.assertEqual(self.outcome(), (False, False))
        self.assertEqual(self.outcome(run(None, status='in_progress')), (False, False))

    def test_only_the_latest_run_of_the_tag_itself_counts(self):
        self.assertEqual(self.outcome(run('success', tag='main', number=9)), (False, False))
        self.assertEqual(self.outcome(run('success', tag='main', number=9), run('failure')), (False, True))
        self.assertEqual(self.outcome(run('success', event='pull_request', number=9), run('failure')), (False, True))
        self.assertEqual(self.outcome(run('failure', number=7), run('success', number=8)), (True, False))
        self.assertEqual(self.outcome(run('success', number=7), run('failure', number=8)), (False, True))

    def test_nothing_goes_out_before_the_release_is_published_or_twice(self):
        self.assertEqual(decide('v1.2.3', None, [run('success')])[:2], (False, False))
        self.assertEqual(self.outcome(run('success'), on=release(draft=True)), (False, False))
        self.assertEqual(self.outcome(run('success'), on=release(prerelease=True)), (False, False))
        self.assertEqual(self.outcome(run('success'), on=release(assets=[{'name': DESCRIPTOR}])), (False, False))
        # The archive alone is an upload that broke off: the next run finishes it.
        self.assertEqual(self.outcome(run('success'), on=release(assets=[{'name': 'a.tar.gz'}])), (True, False))

    def test_a_reason_overrides_failed_checks_and_nothing_else(self):
        self.assertEqual(self.outcome(run('failure'), reason='flaky runner'), (True, False))
        self.assertEqual(self.outcome(run('failure'), reason='  '), (False, True))
        self.assertEqual(self.outcome(on=release(draft=True), reason='x'), (False, False))
        self.assertEqual(self.outcome(run('success'), tag='main', reason='x'), (False, True))


if __name__ == '__main__':
    unittest.main()
