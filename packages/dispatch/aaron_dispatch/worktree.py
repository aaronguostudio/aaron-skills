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

# The commits the engine itself puts under a run, on the run's branch only: the source checkout's
# uncommitted state (--with-dirty), then what setup made.
BASELINES = ("agent-dispatch baseline (source checkout's uncommitted state)", "agent-dispatch baseline (setup)")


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
    return git(worktree, "diff", *(["--stat"] if stat else PATCH), meta["base_sha"])


def snapshot(meta):
    """Write immutable tree objects via a scratch index. Preserve sparse and staged entries."""
    worktree = Path(meta["worktree"])
    if not worktree.is_dir():
        sys.exit("agent-dispatch: worktree is missing")
    return tree_of(worktree)


def tree_of(worktree: Path) -> str:
    """The tree of everything in a checkout that Git does not ignore, written without touching its index."""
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
        # `git add` trusts the index for a file marked assume-unchanged or skip-worktree, so an edit to
        # one would be left out. The marks are dropped in the scratch index only, and skip-worktree only
        # for a file that is there: in a sparse checkout the others are absent, not deleted.
        # (-v prints assume-unchanged entries in lower case and skip-worktree ones as S or s.)
        listed = sh(["git", "ls-files", "-v", "-z"], cwd=worktree, env=env).stdout.split("\0")
        for flag, names in (("--no-assume-unchanged", [e[2:] for e in listed if e[:1].islower()]),
                            ("--no-skip-worktree", [e[2:] for e in listed if e[:1] in ("S", "s")
                                                    and os.path.lexists(worktree / e[2:])])):
            if names:
                sh(["git", "update-index", flag, "-z", "--stdin"], cwd=worktree, env=env, input="\0".join(names))
        # In a sparse checkout `git add` leaves out a path outside the checked-out directories, even one
        # that is there and was edited, unless told that those count too.
        sparse = git(worktree, "config", "--get", "--bool", "core.sparseCheckout", check=False).strip() == "true"
        sh(["git", "add", "-A", *(["--sparse"] if sparse else [])], cwd=worktree, env=env)
        return sh(["git", "write-tree"], cwd=worktree, env=env).stdout.strip()


# A patch `git apply` can read whatever the user's Git is configured to show: no colours, the usual
# prefixes, three lines of context to place each change by, no external or text-conversion drivers,
# a repository inside as its commit.
PATCH = ["--binary", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
         "-U3", "--submodule=short"]


def diff_bytes(meta, old, new):
    where = meta["worktree"] if Path(meta["worktree"]).is_dir() else meta["repo"]  # the same objects either way
    return subprocess.check_output(["git", "-C", where, "diff", *PATCH, old, new])


def patch_bytes(meta, tree):
    """The run's change up to `tree`. Plugins replace this one (to audit or filter a patch), so it keeps
    its two arguments; anything else the engine diffs goes through diff_bytes."""
    return diff_bytes(meta, meta["base_sha"], tree)


def write_patch(path: Path, data: bytes) -> None:
    """All of it or nothing: a writer that fails, or two at once, never leave a saved patch cut short."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".patch-", delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def source_commit(meta):
    """The source repository's commit under the run's base, or None when the base is that commit itself.
    A run records it when it is created. A record from before that has only the commits the engine
    itself made to go by: the baselines, which are on the run's branch and nowhere else."""
    if meta.get("source_sha"):
        return None if meta["source_sha"] == meta["base_sha"] else meta["source_sha"]
    commit = meta["base_sha"]
    while True:
        parents, _, subject = git(Path(meta["repo"]), "log", "-1", "--format=%P%n%s", commit).partition("\n")
        if subject.strip() not in BASELINES or len(parents.split()) != 1:
            return None if commit == meta["base_sha"] else commit
        commit = parents.strip()


def repositories(worktree, tree):
    """Path and commit of each Git repository `tree` holds as one entry."""
    # Read as bytes: a path may hold any byte but NUL, and text mode would turn a carriage return in
    # one into a line feed, which names another directory.
    listed = subprocess.check_output(["git", "-C", str(worktree), "ls-tree", "-r", "-z", tree]).split(b"\0")
    return {os.fsdecode(name): entry.split()[2].decode() for entry, _, name in (line.partition(b"\t") for line in listed)
            if entry.startswith(b"160000")}


def unsaved(worktree: Path, tree: str, before: dict | None = None):
    """The first repository inside `tree` holding something the tree does not: (path, whether the run
    started with it). A tree names such a repository by one commit and has none of its files, so it is
    complete only when the repository is not checked out, or is at exactly that commit with nothing
    else in it, the same all the way down. None when every one is."""
    for name, commit in repositories(worktree, tree).items():
        inside = worktree / name
        known = before is None or name in before
        if before is not None and before.get(name) != commit:
            return name, known
        if not inside.is_dir() or not any(not path.is_dir() or path.is_symlink() for path in inside.rglob("*")):
            continue  # not checked out here: nothing to lose
        if not (inside / ".git").exists():
            return name, known  # files of no repository, hidden behind the entry
        if git(inside, "rev-parse", "HEAD", check=False).strip() != commit:
            return name, known
        if tree_of(inside) != git(inside, "rev-parse", f"{commit}^{{tree}}").strip():
            return name, known
        if deeper := unsaved(inside, commit):
            return f"{name}/{deeper[0]}", known
    return None


def archive(meta, out):
    """Save the run's whole change as a patch in its run directory, after proving on a scratch
    index that the patch rebuilds the same tree. The caller removes the worktree only after this.
    When the run's base is not the source repository's commit (the source checkout's uncommitted
    state, what setup made or committed, the work of a run it continues), what lies between is
    saved as a patch of its own, so that the change can be rebuilt from the source commit once the
    run's branch is gone."""
    worktree = Path(meta["worktree"])
    if not worktree.is_dir():
        # The checkout is gone (removed by hand). What was committed on the run's branch is still
        # there, the engine's own baselines included, until `clean` deletes the branch. With the
        # branch gone too there is nothing left to keep, and nothing here may stop the verdict.
        where = Path(meta["repo"])
        tree = git(where, "rev-parse", "-q", "--verify", f"refs/heads/{meta['branch']}^{{tree}}", check=False).strip()
        if not tree:
            return None
    source = source_commit(meta)
    if worktree.is_dir():
        where, tree = worktree, snapshot(meta)
        if found := unsaved(worktree, tree, repositories(worktree, source or meta["base_sha"])):
            name, known = found
            if known:
                sys.exit(f"agent-dispatch: {name} is a Git repository inside the run's tree, and it is not as the "
                         "run found it (another commit, a change, or files where it was not checked out). A patch "
                         f"cannot carry that; nothing removed. Save that work from {worktree / name} yourself, put "
                         f"{name} back as it was, then clean again")
            sys.exit(f"agent-dispatch: the change holds a Git repository of its own at {name}, and a patch "
                     "cannot carry what is in it; nothing removed. Move its files out of it or remove its "
                     ".git, then clean again")
    data = patch_bytes(meta, tree)
    under = diff_bytes(meta, source, meta["base_sha"]) if source else b""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        sh(["git", "read-tree", source or meta["base_sha"]], cwd=where, env=env)
        for part in filter(None, (under, data)):
            # --whitespace=nowarn: a user's apply.whitespace=fix would rebuild something else.
            subprocess.run(["git", "apply", "--cached", "--binary", "--whitespace=nowarn", "-"], cwd=where,
                           env=env, input=part, capture_output=True)
        rebuilt = sh(["git", "write-tree"], cwd=where, env=env).stdout.strip()
    if rebuilt != tree:
        sys.exit("agent-dispatch: the saved patch does not rebuild the run's tree; nothing removed")
    kept = dict(tree=tree, patch=None)
    if source:
        kept["source_sha"] = source
    if under:
        write_patch(out / f"{meta['base_sha']}.base.patch", under)
        kept["base_patch"] = f"{meta['base_sha']}.base.patch"
    if data:
        write_patch(out / f"{tree}.patch", data)
        kept["patch"] = f"{tree}.patch"
    return kept


def changes(meta, tree, base=None):
    raw = git(Path(meta["worktree"]), "diff", "--no-renames", "--name-status", "-z",
              base or meta["base_sha"], tree).split("\0")
    return [dict(path=path, status=status) for status, path in zip(raw[::2], raw[1::2])]


def seed_review(builder, worktree):
    patch = patch_bytes(builder, snapshot(builder))
    if patch:
        subprocess.run(["git", "apply", "--whitespace=nowarn", "--intent-to-add", "-"],
                       cwd=worktree, input=patch, check=True)
