"""Whether anyone is still working on a run, and what a later command does when nobody is.

A record says `running` from the moment a round starts until its dispatcher writes how it ended. A
dispatcher that dies in between (killed, crashed, a closed session, a reboot) writes nothing, so the
record alone cannot be trusted. The run's lock can: its holder is alive, or the kernel has released it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import adapters
from .metrics import refresh_metrics
from .rounds import MARKER, ran_with
from .state import DEFAULT_TIMEOUT, RUNS, Busy, load_meta, run_lock, save_meta


def stamp(path: Path) -> str:
    return dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")


def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, TypeError, ValueError, OverflowError):
        return False
    except PermissionError:
        return True
    return True


def close(out: Path, meta: dict) -> None:
    """Write the end of a round nobody finished: stopped, with the session and the last sign of life
    its files show, so `followup --resume`, `run --continue`, `check` and `clean` work on it."""
    n = len(meta.get("followups", [])) + 1
    followup = n if (out / f"followup-{n}.md").exists() else None
    prefix = f"followup-{followup}." if followup else ""
    prompt = out / (f"{prefix}md" if followup else "brief.md")
    events = out / f"{prefix}events.jsonl"
    logs = (events, out / f"{prefix}stderr.log", *(() if followup else (out / "setup.log",)))
    traces = [path for path in (prompt, *logs) if path.exists()]
    ended = max(map(stamp, traces), default=meta["started"])
    session = None
    if events.exists() and meta.get("engine") in adapters.ADAPTERS:
        read = getattr(adapters.get(meta["engine"]), "session", None)  # a plugin's adapter may not have it
        try:
            session = read(events) if callable(read) else None
        except Exception:  # a damaged events file costs the session, not the round's end
            session = None
    errors = [f"the dispatcher (pid {meta.get('pid')}) ended without closing this round; the agent was "
              "stopped, and what it had written is kept"]
    try:
        settings = ran_with(meta, events) if meta.get("engine") in adapters.ADAPTERS else {}
    except Exception:
        settings = {}
    if followup:
        record = dict(n=followup, started=stamp(prompt), ended=ended, status="stopped", engine_exit=None,
                      errors=errors, ran_with=settings)
        try:  # what the round was started with: resume, clarification, its timeout, a plugin's fields
            record.update(json.loads((out / f"{prefix}fields.json").read_text()))
        except (OSError, ValueError):
            pass
        meta.setdefault("followups", []).append(record)
    else:
        meta.update(engine_exit=None, ended=ended, ran_with=settings, errors=errors,
                    timeout_seconds=meta.get("timeout_seconds", DEFAULT_TIMEOUT))
    meta.update(status="stopped", session=session or meta.get("session"))
    refresh_metrics(out, meta)
    save_meta(out, meta)
    for request in out.glob(".stop-*"):  # a stop nobody was left to read
        request.unlink(missing_ok=True)


def free(fd: int, seconds: float) -> bool:
    """Whether nothing holds the marker open at `fd`, waiting up to `seconds` for that."""
    import fcntl
    deadline = time.monotonic() + seconds
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(.05)


def holders(marker: Path) -> set[int] | None:
    """The processes that have `marker` open for reading and writing, as only a process started with
    it and the children that inherited it do; this process excepted. None when the system cannot say."""
    found = set()
    if sys.platform.startswith("linux"):
        try:
            wanted = os.stat(marker)
        except OSError:
            return found
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                fds = os.listdir(f"/proc/{pid}/fd")
            except OSError:
                continue  # ended, or another user's
            for fd in fds:
                try:
                    opened = os.stat(f"/proc/{pid}/fd/{fd}")
                    if (opened.st_dev, opened.st_ino) != (wanted.st_dev, wanted.st_ino):
                        continue
                    flags = re.search(r"^flags:\s*(\d+)", Path(f"/proc/{pid}/fdinfo/{fd}").read_text(), re.M)
                    if flags and int(flags.group(1), 8) & os.O_ACCMODE == os.O_RDWR:
                        found.add(int(pid))
                except OSError:
                    continue
    else:
        try:  # one line per field: p<pid>, then f<descriptor> and a<access> for each way it has the file open
            listed = subprocess.run(["lsof", "-F", "pfa", "--", str(marker)], capture_output=True, text=True,
                                    timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        pid = None
        for line in listed.splitlines():
            if line[:1] == "p" and line[1:].isdigit():
                pid = int(line[1:])
            elif line == "au" and pid:
                found.add(pid)
    found.discard(os.getpid())
    return found


def quiet(out: Path) -> bool:
    """Stop whatever this run's rounds started and left running in its worktree: what a dead dispatcher
    could not stop, or a child that outlived the process it came from. Only a process that holds one of
    the run's markers is signalled, with its process group: the children that closed the marker stay in
    that group, and a group never holds anyone else's processes when its session was started for the
    run. False when something still holds a marker and could not be found or stopped."""
    for marker in out.glob(f"{MARKER}*"):
        try:
            fd = os.open(marker, os.O_RDONLY)
        except FileNotFoundError:
            continue
        try:
            if not free(fd, 0):
                groups = set()
                for pid in holders(marker) or ():
                    try:
                        groups.add(os.getpgid(pid))
                    except OSError:
                        pass  # it ended meanwhile
                groups.discard(os.getpgrp())
                # Both signals, always: a child that ignores the first and has closed the marker would
                # otherwise go on writing after the ones that held it have ended.
                for sig in (signal.SIGTERM, signal.SIGKILL) if groups else ():
                    for group in groups:
                        try:
                            os.killpg(group, sig)
                        except OSError:
                            pass
                    free(fd, 2)
                if not free(fd, 0):
                    return False
            marker.unlink(missing_ok=True)
        finally:
            os.close(fd)
    return True


def settle(out: Path) -> None:
    """Close the round of a record that says running when nobody is working on the run."""
    try:
        meta = load_meta(out)
    except (OSError, ValueError):
        return
    if meta.get("status") != "running":
        return
    # A round started before runs had a lock holds none: its dispatcher's pid is all there is to go by.
    if not (out / ".lock").exists() and alive(meta.get("pid")):
        return
    try:
        with run_lock(out):
            meta = load_meta(out)  # its dispatcher may have written the end while we looked
            if meta.get("status") == "running" and quiet(out):
                close(out, meta)
    except Busy:
        pass


@contextmanager
def owned(out: Path):
    """Around a dispatcher's work on a round. If it leaves by an exception (Ctrl-C included) with the
    record still saying running, it stops what the round started and closes the round itself before it
    lets go of the run: the guard has been ended by then, and no later command should have to find
    this out."""
    try:
        yield
    except BaseException:
        try:
            meta = load_meta(out)
        except (OSError, ValueError):
            raise
        if meta.get("status") == "running" and quiet(out):
            close(out, meta)
        raise


def heal() -> None:
    """Settle every record that says running. Each command starts with this, so none of them counts,
    refuses or waits for a run whose dispatcher is gone."""
    for path in RUNS.glob("*/meta.json"):
        try:
            running = b'"status": "running"' in path.read_bytes()
        except OSError:
            continue
        if running:
            try:
                settle(path.parent)
            except OSError:
                pass  # a caller that cannot write here (an agent in a sandbox) still gets to read
            except Exception as exc:  # one record that cannot be closed must not stop every command
                print(f"agent-dispatch: could not close the dead round of {path.parent.name}: {exc!r}",
                      file=sys.stderr)


@contextmanager
def claim(out: Path, final: bool = False):
    """Hold a run for a command that changes it, or refuse: a round still running, or another command
    at work on it, would otherwise have its worktree removed or its record overwritten. `final` is for
    the command that removes the worktree: by then nothing a round started may still be running there."""
    settle(out)
    name = out.name
    running = f"agent-dispatch: {name} is still running; wait for its round to end or stop it first (stop RUN)"
    left = (f"agent-dispatch: {name}: a process that a round of this run started is still running and "
            f"could not be stopped. End it, then run this again (`lsof` on each {MARKER}* file in {out} "
            "names it)")
    # A round from before runs had a lock, its dispatcher alive: taking the lock here would make the
    # record look like one whose dispatcher has died.
    if load_meta(out).get("status") == "running" and not (out / ".lock").exists():
        sys.exit(running)
    try:
        with run_lock(out):
            # Read again under the lock: a round can have started, and its dispatcher died, since settle.
            meta = load_meta(out)
            if meta.get("status") == "running" or final:
                if not quiet(out):
                    sys.exit(left)
                if meta.get("status") == "running":
                    close(out, meta)
            yield
    except Busy:
        sys.exit(running if load_meta(out).get("status") == "running" else
                 f"agent-dispatch: another agent-dispatch command is working on {name}; wait for it to end")
