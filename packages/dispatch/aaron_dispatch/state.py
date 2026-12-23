"""Where dispatch keeps its state, and the small helpers every module shares."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def state_home() -> Path:
    """The state directory: AARON_DISPATCH_HOME, else AGENT_DISPATCH_HOME, else ~/.agent-dispatch."""
    return Path(os.environ.get("AARON_DISPATCH_HOME") or os.environ.get("AGENT_DISPATCH_HOME")
                or Path.home() / ".agent-dispatch")


HOME = state_home()
RUNS = HOME / "runs"
WORKTREES = HOME / "worktrees"
EXIT_RETRY = 75
ROUTING_LOG = HOME / "routing-log.md"
VERDICTS = ("pass", "rework", "fail", "unavailable")
# A base whose tracked files exceed this is too large to copy whole into a worktree: run needs --sparse.
SPARSE_ABOVE_BYTES = int(os.environ.get("AGENT_DISPATCH_SPARSE_ABOVE_BYTES", 1_000_000_000))
EXIT_TIMEOUT = 124
DEFAULT_TIMEOUT = 3600
GIT_ID = ["-c", "user.name=agent-dispatch", "-c", "user.email=agent-dispatch@localhost"]
KINDS = ("code", "review", "research", "draft")


def sh(cmd: list[str], cwd: Path | None = None, check: bool = True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, check=check, text=True, capture_output=True, **kw)


def git(repo: Path, *args: str, check: bool = True) -> str:
    return sh(["git", "-C", str(repo), *args], check=check).stdout


def tracked_bytes(repo: Path, ref: str) -> int:
    """Total size of the files a worktree of ref would check out."""
    listing = git(repo, "ls-tree", "-r", "-l", "-z", ref, check=False)
    return sum(int(meta.split()[3]) for meta, _, _ in (entry.partition("\t") for entry in listing.split("\0"))
               if len(meta.split()) == 4 and meta.split()[3].isdigit())


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "task"


def run_dir(run_id: str) -> Path:
    path = RUNS / run_id
    if not path.is_dir():
        matches = sorted(p for p in RUNS.glob(f"*{run_id}*") if p.is_dir())
        if len(matches) != 1:
            sys.exit(f"agent-dispatch: no unique run matches {run_id!r}")
        path = matches[0]
    return path


def load_meta(path: Path) -> dict:
    return json.loads((path / "meta.json").read_text())


def save_meta(path: Path, meta: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path, delete=False) as tmp:
        tmp.write(json.dumps(meta, indent=2) + "\n")
    os.replace(tmp.name, path / "meta.json")


class Busy(Exception):
    """Another agent-dispatch command holds the run."""


@contextmanager
def run_lock(out: Path):
    """Hold the run at `out`. A dispatcher holds it for the whole of a round; `check`, `apply` and `clean`
    hold it while they work. The kernel releases it when its holder dies, so a lock that can be taken
    means nobody is working on the run, whatever its record says. Raises Busy when someone is."""
    import fcntl
    fd = os.open(out / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy from None
        yield
    finally:
        os.close(fd)


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def json_lines(path: Path) -> list[dict]:
    items = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            items.append(value)
    return items


def json_events(events: Path) -> list[dict]:
    """A whole-file JSON object (older single-object output, possibly pretty-printed) or JSON lines."""
    raw = events.read_text(errors="replace").strip()
    if raw.startswith("{") and "\n{" not in raw:
        try:
            item = json.loads(raw)
            return [item] if isinstance(item, dict) and item else []
        except json.JSONDecodeError:
            pass
    return json_lines(events)


def toml_setting(path: Path, key: str, table: str | None = None) -> str | None:
    """A string setting of a TOML file (top level or one [table]), or None."""
    import tomllib
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, ValueError):
        return None
    value = (data.get(table) if table else data) or {}
    value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, str) else None


def orchestrator() -> str:
    # Codex first: Codex started from a Claude Code terminal inherits CLAUDECODE as well.
    if any(key.startswith("CODEX_") for key in os.environ):
        return "codex"
    if os.environ.get("CLAUDECODE"):
        return "claude"
    return "unknown"


def orchestrator_session() -> str | None:
    """The dispatching session's id, so the retro can tell runs of sessions working at the same time apart:
    Codex's thread id (its rollout file's id) or Claude Code's session id (its transcript's file name).
    Chosen as orchestrator() chooses: a Codex started from a Claude Code terminal also carries that id."""
    name = {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_CODE_SESSION_ID"}.get(orchestrator())
    return (os.environ.get(name) or None) if name else None


def stamp_delta(start, end) -> int | None:
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        return max(0, round((dt.datetime.fromisoformat(end) - dt.datetime.fromisoformat(start)).total_seconds()))
    except (TypeError, ValueError):
        return None


def records():
    for path in sorted(RUNS.glob("*/meta.json")):
        try:
            yield load_meta(path.parent)
        except (OSError, ValueError):
            continue
