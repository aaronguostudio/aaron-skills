"""A round of an engine process: starting it, classifying how it ended, and reading what it ran with."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import adapters
from .state import EXIT_RETRY, EXIT_TIMEOUT, json_events

RATE_LIMIT_RE = re.compile(
    r"usage limit|rate[ _-]?limit|too many requests|\b429\b|quota exceeded|try again (in|at)"
    r"|resource[ _-]?exhausted|hit your (?:[\w-]+ )?limit",
    re.IGNORECASE,
)
UNAVAILABLE_RE = re.compile(
    r"retry_deadline|\b503\b|service (?:temporarily )?unavailable|\boverloaded\b|502 bad gateway"
    r"|failed to authenticate|authentication required|not logged in|please run /login"
    r"|insufficient balance",
    re.IGNORECASE,
)
LAUNCHER = Path(__file__).resolve().parents[1] / "bin" / "aaron-dispatch"
# Runs beside an agent for as long as its dispatcher lives. The dispatcher holds the run's lock for the
# whole round and ends this guard before it lets go, so the guard is granted the lock only when the
# dispatcher died (killed, crashed, its session closed). It then stops what the round left running, by
# the one rule the engine has for that (supervise.quiet), and runs one command so the round is closed
# on the record. It stops the agent even when the command line cannot start.
MARKER = ".proc-"  # one per supervised process, in the run directory
GUARD = """
import fcntl, os, subprocess, sys
from pathlib import Path
lock, package, launcher = sys.argv[1:4]
fd = os.open(lock, os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
try:
    sys.path.insert(0, package)
    from aaron_dispatch.supervise import quiet
    quiet(Path(lock).parent)
except Exception:
    pass
os.close(fd)
subprocess.run([sys.executable, launcher, "list"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
"""


def unheld(marker: Path, seconds: float = 0) -> bool:
    """Whether no process holds `marker` any more, waiting up to `seconds` for that."""
    import fcntl
    deadline = time.monotonic() + seconds
    try:
        with marker.open("rb") as probe:
            while True:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(.05)
    except FileNotFoundError:
        return True


def signal_group(group: int, sig: int) -> None:
    """Send `sig` to a process group. One that has already ended needs none. macOS says so with EPERM
    when all that is left of the group has exited and waits to be reaped (Z in ps) or is on its way out
    (E), so a refusal is an error only while something in the group still runs."""
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        pass
    except PermissionError:
        listed = subprocess.check_output(["ps", "-A", "-o", "pgid=,stat="], text=True)
        if any(int(pgid) == group and not {"Z", "E"} & set(state)
               for pgid, state in map(str.split, listed.splitlines())):
            raise


def run_process(cmd: str | list[str], worktree: Path, timeout: int, stdout, stderr,
                stdin_text: str | None = None, *, shell: bool = False,
                base_env: dict[str, str] | None = None, stop: Path | None = None,
                lock: Path | None = None) -> int | None:
    """Run one process of a round. `stop` is the file whose appearance ends it; `lock` is the run's
    lock, held by this dispatcher. A process started with it is supervised two ways: a guard waits on
    the lock and stops the process when this dispatcher dies, and the process holds a marker file in
    the run directory, open for reading and writing, for as long as it or a child that inherited it
    lives. When the process ends, what is left of its process group is ended with it. Holding the
    marker is what makes any other process one of this run's: it is how a later command knows that
    something is still running there, and the only thing it ever signals (supervise.quiet)."""
    supervised = lock is not None and os.name == "posix"
    own_group = (shell or stop is not None or supervised) and os.name == "posix"
    guard = marker = held = None
    try:
        if supervised:
            import fcntl
            held, name = tempfile.mkstemp(prefix=MARKER, dir=lock.parent)
            marker = Path(name)
            fcntl.flock(held, fcntl.LOCK_SH)  # the lock belongs to the open file, which the process inherits
        env = {**(os.environ if base_env is None else base_env), "AGENT_DISPATCH_RUN": worktree.name}
        proc = subprocess.Popen(cmd, shell=shell, cwd=worktree, start_new_session=own_group, env=env,
                                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr, text=True,
                                pass_fds=() if held is None else (held,))
    except OSError as exc:
        print(exc, file=stderr)
        if held is not None:
            os.close(held)
            marker.unlink(missing_ok=True)
        return 1
    with proc:
        try:
            if supervised:
                os.write(held, str(proc.pid).encode())  # for a person who looks: nothing reads it
                os.close(held)
                held = None
                try:
                    guard = subprocess.Popen(
                        [sys.executable, "-c", GUARD, str(lock), str(LAUNCHER.parents[1]), str(LAUNCHER)],
                        start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
                except OSError:
                    pass  # without a guard the next command stops the process, by its marker
            if stop is None:
                proc.communicate(stdin_text, timeout=timeout)
            else:
                deadline = time.monotonic() + timeout
                while not stop.exists():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    try:
                        proc.communicate(stdin_text, timeout=min(.25, remaining))
                        return proc.returncode
                    except subprocess.TimeoutExpired:
                        stdin_text = None  # communicate resumes the original input on retry
                if own_group:
                    signal_group(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
                try:
                    return proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if own_group:
                        signal_group(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                    return proc.wait()
            return proc.returncode
        except subprocess.TimeoutExpired:
            return None
        finally:
            if held is not None:
                os.close(held)
            killed = proc.returncode is None
            if own_group:
                # Whatever is left of its process group ends with it, however it ended: a child it left
                # running would go on writing in the worktree with nothing to show for it (a child that
                # closed the marker is not found later). A process meant to outlive it starts a session
                # of its own.
                signal_group(proc.pid, signal.SIGKILL)
            elif killed:
                proc.kill()
            if guard is not None:  # while the lock is still held: the guard never sees it free
                guard.kill()
                guard.wait()
            # A marker something still holds stays: a child that left the group is still at work in
            # the worktree, and `clean` has to know (supervise.claim).
            if marker is not None and unheld(marker, 1):
                marker.unlink(missing_ok=True)


def classify(code: int | None, errors: list[str], stderr: str, outage: str = "") -> tuple[str, int]:
    """The status a round ended with and its exit code. outage is the adapter's own pattern for
    diagnostics that mean the engine cannot work right now."""
    if code is None:
        return "timeout", EXIT_TIMEOUT
    if code == 0 and not errors:
        return "finished", 0
    # A report can discuss rate limits and outages. Only inspect diagnostics.
    diagnostics = "\n".join([*errors, stderr])
    if RATE_LIMIT_RE.search(diagnostics):
        return "rate_limited", EXIT_RETRY
    if UNAVAILABLE_RE.search(diagnostics) or (outage and re.search(outage, diagnostics, re.IGNORECASE)):
        return "unavailable", EXIT_RETRY
    return "failed", 1


def event_model(events: Path) -> str | None:
    """The model the engine names in its own event stream, on an event or under its `init` object.
    Claude Code names it in its init event; Codex names none."""
    if not events.exists():
        return None
    for item in json_events(events):
        for source in (item, item.get("init")):
            if isinstance(source, dict) and isinstance(source.get("model"), str) and source["model"]:
                return source["model"]
    return None


def ran_with(meta: dict, events: Path) -> dict:
    """The model and effort a round actually ran with, and where each was read. The periodic review
    compares runs by these, so an engine's CLI changing its default does not mix two models in one row."""
    adapter = adapters.get(meta["engine"])
    if model := event_model(events):
        model_source = "events"
    elif meta.get("model"):
        model, model_source = meta["model"], "flag"
    elif adapter.default_model:
        model, model_source = adapter.default_model, "dispatch default"
    else:
        model, model_source = None, "cli default, not reported"
    effort, effort_source = meta.get("effort"), "flag"
    if not effort:
        effort, effort_source = adapter.effort(model)
    return {"model": model, "model_source": model_source, "effort": effort, "effort_source": effort_source}
