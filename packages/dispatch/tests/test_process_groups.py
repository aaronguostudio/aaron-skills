"""Ending a round's process group when some or all of it has ended already. macOS then refuses the signal
(EPERM) where Linux accepts it, so the first two tests can only fail on macOS."""
import errno
import os
import shlex
import signal
import subprocess
import sys
import time
from unittest.mock import patch

from test_engine import DispatchBase  # puts the package on the path
from test_plugins import DONE

# A check that ends normally and leaves one process in its group: an exited one whose parent, by then in
# a group of its own, does not reap it. The check waits for that instead of trusting a delay.
LEAVES_A_ZOMBIE = """
import os, subprocess, sys, time
from pathlib import Path

ended, still = os.pipe()
if os.fork() == 0:
    child = os.fork()
    if child == 0:
        os._exit(0)
    while not subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True).stdout.startswith(b"Z"):
        time.sleep(.05)
    os.setpgid(0, 0)
    Path(sys.argv[1]).write_text(str(os.getpid()))
    os.closerange(0, 1024)  # the pipe, which lets the check end, and the round's marker
    time.sleep(600)
    os._exit(0)
os.close(still)
os.read(ended, 1)
"""


class ProcessGroups(DispatchBase):
    def setUp(self):
        super().setUp()
        self.pid_file = self.root / "left.pid"
        self.addCleanup(self.end_what_is_left)

    def end_what_is_left(self):
        # It sleeps for longer than any test takes, so the number still means that process.
        if self.pid_file.exists():
            try:
                os.kill(int(self.pid_file.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass

    def run_process(self, command, **options):
        return self.dispatch["run_process"](command, self.root, 60, subprocess.DEVNULL, subprocess.DEVNULL,
                                            shell=True, **options)

    def test_a_check_that_leaves_only_an_exited_process_passes(self):
        self.reply(events=DONE)
        meta = self.start("claude")
        self.assertIn("pass (exit 0", self.cli("check", meta["id"], "--cmd", shlex.join(
            [sys.executable, "-c", LEAVES_A_ZOMBIE, str(self.pid_file)])))
        self.assertEqual([r["exit"] for r in self.meta()["check_runs"][-1]["results"]], [0])
        self.assertEqual(list(self.out.glob(".proc-*")), [])  # what follows the signal was done too

    def test_a_stop_may_find_the_agent_already_ended(self):
        send = os.killpg
        stop = self.root / "stop"
        for late, command in ((signal.SIGTERM, "touch stop; exec sleep 30"),
                              (signal.SIGKILL, "trap '' TERM; touch stop; exec sleep 30")):
            ended = []

            def killpg(group, sig):
                if sig == late and not ended:  # the agent ends just before this signal is sent
                    ended.append(group)
                    send(group, signal.SIGKILL)
                    deadline = time.monotonic() + 30
                    while not subprocess.run(["ps", "-o", "stat=", "-p", str(group)],
                                             capture_output=True).stdout.startswith(b"Z"):
                        self.assertLess(time.monotonic(), deadline, "the agent did not end")
                        time.sleep(.05)
                send(group, sig)

            with self.subTest(late.name), patch.object(os, "killpg", killpg):
                self.assertEqual(self.run_process(command, stop=stop), -signal.SIGKILL)
                self.assertEqual(len(ended), 1)
            stop.unlink()

    def test_a_refused_signal_is_an_error_while_something_in_the_group_still_runs(self):
        # Only another user's process refuses a signal while it runs, so the refusal is made up here. What
        # is left in the group is real, and so is the listing it is found in.
        with patch.object(os, "killpg", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):
            self.assertEqual(self.run_process("true"), 0)
            with self.assertRaises(PermissionError):
                self.run_process(f"sleep 600 & echo $! > {shlex.quote(str(self.pid_file))}")

    def test_an_exiting_process_has_ended_and_a_listing_that_fails_proves_nothing(self):
        # `?Es` is what ps on macOS shows, and killpg already refuses, before an exiting process is a zombie.
        group, listing = self.root / "group", self.root / "bin" / "ps"
        check = f"echo $$ > {shlex.quote(str(group))}"
        rows = f"#!/bin/sh\nread group < {shlex.quote(str(group))}\necho '    1 Ss'\n"
        listing.touch(0o755)
        with patch.object(os, "killpg", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):
            listing.write_text(rows + 'echo "$group ZN"\necho "$group ?Es"\n')
            self.assertEqual(self.run_process(check), 0)
            listing.write_text(rows + 'echo "$group ZN"\necho "$group R+"\n')
            with self.assertRaises(PermissionError):
                self.run_process(check)
            listing.write_text("#!/bin/sh\nexit 1\n")
            with self.assertRaises((PermissionError, subprocess.SubprocessError)):
                self.run_process(check)
