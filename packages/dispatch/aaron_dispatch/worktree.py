"""The run's git worktree: making it, carrying uncommitted work into it, and reading its change."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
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


def snapshot(meta):
    """Write immutable tree objects via a scratch index. Preserve sparse and staged entries."""
    worktree = Path(meta["worktree"])
    if not worktree.is_dir():
        sys.exit("agent-dispatch: worktree is missing")
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        source = Path(git(worktree, "rev-parse", "--absolute-git-dir").strip()) / "index"
        if source.exists():
            shutil.copyfile(source, index)
            # Git compares file timestamps against the index timestamp before trusting
            # cached sizes. Make entries racily clean so even a preserved mtime gets
            # a content comparison. Keep the sparse and staged path set intact.
            os.utime(index, (1, 1))
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        sh(["git", "add", "-A"], cwd=worktree, env=env)
        return sh(["git", "write-tree"], cwd=worktree, env=env).stdout.strip()


def patch_bytes(meta, tree):
    return subprocess.check_output(["git", "-C", meta["worktree"], "diff", "--binary", "--no-ext-diff",
                                    meta["base_sha"], tree])


def archive(meta, out):
    """Save the run's whole change as a patch in its run directory, after proving on a scratch
    index that the patch rebuilds the same tree. The caller removes the worktree only after this."""
    tree = snapshot(meta)
    data = patch_bytes(meta, tree)
    worktree = Path(meta["worktree"])
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        sh(["git", "read-tree", meta["base_sha"]], cwd=worktree, env=env)
        if data:
            subprocess.run(["git", "apply", "--cached", "--binary", "-"], cwd=worktree, env=env, input=data,
                           capture_output=True)
        rebuilt = sh(["git", "write-tree"], cwd=worktree, env=env).stdout.strip()
    if rebuilt != tree:
        sys.exit("agent-dispatch: the saved patch does not rebuild the run's tree; nothing removed")
    if not data:
        return dict(tree=tree, patch=None)
    patch = out / f"{tree}.patch"
    patch.write_bytes(data)
    return dict(tree=tree, patch=patch.name)


def changes(meta, tree, base=None):
    raw = git(Path(meta["worktree"]), "diff", "--no-renames", "--name-status", "-z",
              base or meta["base_sha"], tree).split("\0")
    return [dict(path=path, status=status) for status, path in zip(raw[::2], raw[1::2])]


def seed_review(builder, worktree):
    patch = patch_bytes(builder, snapshot(builder))
    if patch:
        subprocess.run(["git", "apply", "--whitespace=nowarn", "--intent-to-add", "-"],
                       cwd=worktree, input=patch, check=True)
