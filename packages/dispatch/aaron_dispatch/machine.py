"""Machine-readable projections and round control."""
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

import contract

from .state import RUNS, load_meta, records, run_dir
from .worktree import changes, patch_bytes, snapshot, write_patch


def show_run(meta, as_json):
    status = meta["status"]
    print(json.dumps(dict(id=meta["id"], status=status)) if as_json else f"run {meta['id']}\nstatus {status}")
    return 0 if status == "running" else contract.exit_code_for(status)


@contextmanager
def key_lock(key):
    if key is None:
        yield
        return
    # Hold through the first atomic meta write, never across setup or the agent.
    import fcntl
    RUNS.mkdir(parents=True, exist_ok=True)
    fd = os.open(RUNS, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def status(path, meta):
    followups = meta.get("followups", [])
    n = len(followups)
    if meta["status"] == "running" and (path / f"followup-{n+1}.md").exists():
        n += 1
    final = path / (f"followup-{n}.final.md" if n else "final.md")
    tree = snapshot(meta) if Path(meta["worktree"]).is_dir() else None
    code = None if meta["status"] == "running" else contract.exit_code_for(meta["status"])
    print(json.dumps({**meta, "contract_version": contract.CONTRACT_VERSION, "exit_code": code,
                      "tree": tree, "final_path": str(final)}))
    return 0


def listing():
    keys = "id engine status kind repo started ended verdict".split()
    print(json.dumps([{k: m.get(k) for k in keys} for m in records()]))
    return 0


def diff(path, meta):
    tree = snapshot(meta)
    patch = path / f"{tree}.patch"
    write_patch(patch, patch_bytes(meta, tree))
    print(json.dumps(dict(id=meta["id"], tree=tree, files=changes(meta, tree), patch_path=str(patch))))
    return 0


def stop_file(out, meta):
    return out / f".stop-{meta['pid']}-{len(meta.get('followups', []))}"


def cmd_stop(args):
    out = run_dir(args.run)
    meta = load_meta(out)
    if meta["status"] != "running":
        sys.exit(f"agent-dispatch: {meta['id']} is {meta['status']}")
    # The owner terminates its own child, never signal a pid read from an old record.
    stop_file(out, meta).touch()
    print(f"stop requested for {meta['id']}")
    return 0


def agent_env(adapter, rnd):
    supplied = adapter.env(rnd)
    if not rnd.meta.get("clean_env"):
        return supplied
    allowed = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER", "SHELL")
    return {k: v for k, v in (os.environ if supplied is None else supplied).items()
            if k in allowed or k.startswith(("AGENT_DISPATCH_", "AARON_DISPATCH_")) or os.environ.get(k) != v}
