"""A round of an engine process: starting it, classifying how it ended, and reading what it ran with."""
from __future__ import annotations

import os
import re
import signal
import subprocess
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


def run_process(cmd: str | list[str], worktree: Path, timeout: int, stdout, stderr,
                stdin_text: str | None = None, *, shell: bool = False,
                base_env: dict[str, str] | None = None, stop: Path | None = None) -> int | None:
    own_group = (shell or stop is not None) and os.name == "posix"
    try:
        env = {**(os.environ if base_env is None else base_env), "AGENT_DISPATCH_RUN": worktree.name}
        proc = subprocess.Popen(cmd, shell=shell, cwd=worktree, start_new_session=own_group, env=env,
                                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr, text=True)
    except OSError as exc:
        print(exc, file=stderr)
        return 1
    with proc:
        try:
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
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
                try:
                    return proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if own_group:
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                    return proc.wait()
            return proc.returncode
        except subprocess.TimeoutExpired:
            return None
        finally:
            if proc.returncode is None:
                # Stop children too, including on interruption.
                if own_group:
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()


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
