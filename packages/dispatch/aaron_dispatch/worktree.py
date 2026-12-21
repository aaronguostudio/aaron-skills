"""The run's git worktree: making it, carrying uncommitted work into it, and reading its change."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .state import git, sh


def copy_dirty_state(repo: Path, worktree: Path, paths: list[str]) -> None:
    """Bring the source checkout's uncommitted and untracked files (within paths) into the worktree."""
    scope = ["--", *paths] if paths else []
    patch = sh(["git", "-C", str(repo), "diff", "HEAD", "--binary", *scope]).stdout
    if patch.strip():
        subprocess.run(["git", "-C", str(worktree), "apply", "--whitespace=nowarn", "-"],
                       input=patch, text=True, check=True)
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "-z", *scope).split("\0")
    for rel in filter(None, untracked):
        src, dst = repo / rel, worktree / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def add_worktree(repo: Path, out: Path, worktree: Path, branch: str, base_ref: str,
                 attempts: int = 5) -> None:
    """Create the run's worktree. Parallel runs on one repository can collide on git's lock files,
    so retry those; on final failure remove the half-made branch, worktree and run directory."""
    for attempt in range(1, attempts + 1):
        try:
            git(repo, "worktree", "add", "-q", "--no-checkout", "--no-track", "-b", branch,
                str(worktree), base_ref)
            return
        except subprocess.CalledProcessError as exc:
            git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            git(repo, "worktree", "prune", check=False)
            git(repo, "branch", "-D", branch, check=False)
            locked = bool(re.search(r"\.lock\b|could not lock|unable to lock", exc.stderr or "", re.I))
            if not locked or attempt == attempts:
                shutil.rmtree(out, ignore_errors=True)
                sys.exit(f"agent-dispatch: could not create the worktree: {(exc.stderr or '').strip()}")
            time.sleep(attempt)


def changed_files(worktree: Path) -> list[str]:
    """Files the engine changed or added since the run's baseline commit."""
    lines = git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines()
    return sorted(line[3:] for line in lines if line.strip())


def full_diff(meta: dict, stat: bool = False) -> str:
    if "setup" in meta and ("setup_exit" not in meta or meta["status"] == "setup_failed"):
        return ""  # The engine has not started. Partial setup output is not an agent change.
    worktree = Path(meta["worktree"])
    git(worktree, "add", "-A", "-N")  # make new files visible to diff without staging content
    return git(worktree, "diff", "--stat" if stat else "--binary", meta["base_sha"])
