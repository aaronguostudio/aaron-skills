"""The dispatch monitor, held to made-up records: the server's counts and redaction, the page's own
numbers, the questions endpoint with a stand-in model, the page working with no network, and the
aaron-ui command on a spare port.

The checks live in monitor_checks.py, which also runs by itself. Each one is reported here as its
own subtest, so a failure names the check that failed.
"""
import os
import shutil
import unittest

import monitor_checks


@unittest.skipIf(os.name == "nt", "the dispatch engine and its monitor are POSIX-only")
@unittest.skipUnless(shutil.which("node"), "the page checks run the page's own logic in node")
class MonitorHoldsToMadeUpRecords(unittest.TestCase):
    def test_every_check_on_made_up_records(self):
        monitor_checks.RESULTS.clear()
        monitor_checks.FAILED.clear()
        monitor_checks.QUIET = True
        monitor_checks.made_up_records()
        results = list(monitor_checks.RESULTS)
        # A run that stops early would pass by silence: every part must have reported.
        for part in ("made-up:", "redact:", "rounds:", "ask:", "page:", "launcher:"):
            self.assertTrue([name for name, _, _ in results if name.startswith(part)], f"no {part} check ran")
        self.assertEqual(len({name for name, _, _ in results}), len(results), "two checks share a name")
        for name, passed, detail in results:
            with self.subTest(check=name):
                self.assertTrue(passed, detail)


if __name__ == "__main__":
    unittest.main()
