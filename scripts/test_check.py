"""Which suites the shared gate runs on which host."""
import unittest

import check


class Check(unittest.TestCase):
    def test_the_dispatch_suites_run_only_where_the_engine_can(self):
        # The engine locks files with fcntl and stops agents by process group: POSIX only. The gate
        # also runs on Windows for every release tag, where importing the engine fails.
        for host, expected in (('posix', 2), ('nt', 0)):
            with self.subTest(host=host):
                commands = check.suites('python3', host)
                self.assertEqual(sum('packages/dispatch' in ' '.join(c) for c in commands), expected)
        # The suites every host runs are the same on both.
        rest = [[c for c in check.suites('python3', host) if 'packages/dispatch' not in ' '.join(c)]
                for host in ('posix', 'nt')]
        self.assertEqual(rest[0], rest[1])
        self.assertTrue(any('packages/feature-blueprint' in ' '.join(c) for c in rest[1]))


if __name__ == '__main__':
    unittest.main()
