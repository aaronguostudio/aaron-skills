"""Dispatch: hand a well-specified task to a coding agent, isolated in a git worktree.

The supervising session writes a brief, runs it here (usually in the background), then reviews the
result with `status` / `diff` before choosing `apply` or `clean`.
Judge a running run by the last-activity line `status` prints, not by CPU (engines wait on remote
models) or file size: it is stalled only when its last activity is more than about 10 minutes old.

    aaron-dispatch run --engine NAME --repo PATH --brief FILE --why TEXT
                       --kind code|review|research|draft
                       # --engine and --kind are required: the orchestrator chooses each time
                       [--name SLUG] [--with-dirty]
                       [--test-needs loopback network host] [--network | --full-access] [--task ID]
                       [--setup CMD] [--setup-timeout SECONDS]
                       [--sparse DIR ...]   # only check out these directories (huge repos)
    aaron-dispatch followup RUN --brief FILE [--timeout SECONDS] [--premise TEXT]  (required from the 3rd)
    aaron-dispatch followup RUN --resume
                                      # carry on a round that a limit, an outage or a timeout cut off
    aaron-dispatch run --continue RUN --engine NAME --kind KIND --why TEXT [--brief FILE]
                                      # another engine takes the unfinished work over, in a new run
    aaron-dispatch list
    aaron-dispatch status RUN
    aaron-dispatch diff RUN
    aaron-dispatch apply RUN          # apply the reviewed change to the source checkout
    aaron-dispatch clean RUN --verdict pass|rework|fail|unavailable --note TEXT
                                      # remove the worktree and its branch, log the verdict
    aaron-dispatch clean RUN --unreviewed --note WHY
                                      # nobody will review it: save its change as a patch, no verdict
    aaron-dispatch review [--since 7d|YYYY-MM-DD] [--print]
                                      # periodic evidence: runs, verdicts, why, and the Claude and Codex
                                      # sessions that coded or dispatched
    aaron-dispatch retro --session ID [...]
                                      # where one task's effort went (also installed as run-retro)

Engines: claude (Claude Code) and codex (Codex CLI) are built in. Others are plugins: Python files in
the directories AARON_DISPATCH_PLUGINS names (os.pathsep separated), otherwise in
~/.config/aaron-skills/dispatch/plugins. The same command also answers to the name agent-dispatch.

Exit codes for run and followup: 0 finished, 75 rate limited or unavailable, 124 engine timeout,
1 setup or other failure. On 75 the work so far is kept: resume it or hand it to another engine, as
the output says. When a plugin says the run can work now (on another account, say), the command resumes
the cut-off round itself, once, and returns that round's code. What each engine last said of its usage
windows is kept in limits.json (limits.py).
Runs live in ~/.agent-dispatch (override with AARON_DISPATCH_HOME, or AGENT_DISPATCH_HOME).
Engines run with AGENT_DISPATCH_RUN set; run and followup refuse inside one, so a dispatched engine
never dispatches further. The contract is docs/dispatch-contract.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack, redirect_stdout
from pathlib import Path

from . import adapters, checks, limits, machine, plans, preflight, profiles, retro, review, supervise
from .adapters import codex, claude  # noqa: F401  (each registers its engine)
from .brief import contract, scope_line
from .metrics import log_verdict, refresh_metrics, settings_label
from .rounds import classify, ran_with, run_process
from .state import (DEFAULT_TIMEOUT, EXIT_RETRY, EXIT_TIMEOUT, GIT_ID, HOME, KINDS, RUNS, SPARSE_ABOVE_BYTES,
                    VERDICTS, WORKTREES, git, json_lines, load_meta, now, orchestrator, orchestrator_session,
                    records, run_dir, run_lock, save_meta, slugify, stamp_delta, tracked_bytes)
from .worktree import BASELINES, add_worktree, archive, changes, changed_files, copy_dirty_state, full_diff, patch_bytes, seed_review, snapshot

adapters.load_plugins()


def run_setup(out: Path, meta: dict, timeout: int) -> bool:
    worktree = Path(meta["worktree"])
    started = time.monotonic()
    log = out / "setup.log"
    with log.open("w") as output:
        code = run_process(meta["setup"], worktree, timeout, output, output, shell=True, lock=out / ".lock")
        meta["setup_seconds"] = round(time.monotonic() - started, 3)
        meta["setup_exit"] = EXIT_TIMEOUT if code is None else code
        if code is None:
            print(f"setup timed out after {timeout} seconds", file=output)
        if code == 0 and (meta.get("reviews_run") or meta.get("continues_run")):
            save_meta(out, meta)  # the base is the first run's: the work brought along stays uncommitted
            return True
        if code == 0:
            try:
                git(worktree, "add", "-A")
                if git(worktree, "diff", "--cached", "--name-only"):
                    git(worktree, *GIT_ID, "commit", "-q", "--no-verify", "-m", BASELINES[1])
                meta["base_sha"] = git(worktree, "rev-parse", "HEAD").strip()
                save_meta(out, meta)
                return True
            except subprocess.CalledProcessError as exc:
                print(f"setup baseline failed: {exc.stderr}", file=output)
    return setup_failed(out, meta, log.read_text(errors="replace")[-1500:])


def setup_failed(out, meta, reason):
    meta.update(status="setup_failed", ended=now())
    meta.update(engine_exit=None, timeout_seconds=meta.get("timeout_seconds", DEFAULT_TIMEOUT),
                ran_with=ran_with(meta, out / "events.jsonl"), errors=[reason])
    refresh_metrics(out, meta)
    save_meta(out, meta)
    print("status setup_failed\n" + reason)
    return False


RESUME = ("Your last turn was cut off before it finished ({why}). What you had already done is kept, but the "
          "step you were on may be half done: check its state, redo it if needed, then carry on with the task "
          "you were given until it is finished.")


def next_steps(meta: dict, status: str) -> str:
    """What the supervisor can do after a round its engine could not finish: a limit or an outage
    (exit 75), or the round's own timeout (exit 124)."""
    engine, run = meta["engine"], meta["id"]
    if not meta.get("session"):
        return (f"{engine} is unavailable right now: don't retry it. Pick the next best fit (another engine or "
                "yourself), then clean this run with --verdict unavailable.")
    count = len(changes(meta, snapshot(meta)))
    hit = limits.used_up(adapters.get(engine).limit_key(meta))
    until = (f": its {limits.label(hit[0])} window resets at {limits.clock(hit[1]['resets_at'])}"
             if hit and hit[1].get("resets_at") else "")
    when = ("; give it the time it needs with --timeout SECONDS" if status == "timeout" else
            f", once {engine} can work again{until}")
    steps = [f"{engine} stopped before it finished ({status}), and what it did is kept: {count} changed "
             f"file{'' if count == 1 else 's'} in the worktree, and session {meta['session']}. Don't start "
             "over. Choose:",
             f"  followup {run} --resume",
             f"      the same session carries on where it stopped{when}"]
    if meta.get("kind") != "review":
        steps += [f"  run --continue {run} --engine OTHER --kind {meta.get('kind') or 'code'} --why ...",
                  "      another engine takes over the worktree now, with a handoff brief written for it"]
    return "\n".join([*steps, f"  clean {run} --verdict unavailable --note ...",
                      "      only if nothing here is worth keeping"])


def refusal(adapter, meta: dict) -> str | None:
    """Why no round of this run can start now, or None."""
    return adapter.unavailable(meta.get("model"), meta) or limits.refusal(adapter.limit_key(meta), meta["engine"])


def carry_on(meta: dict, status: str, timeout: int | None) -> int | None:
    """A limit or an outage cut a round off and a plugin says the run can work now if these fields change
    (another account, say): start the round `followup RUN --resume` would, with them, and return its exit
    code. None when no plugin answers, or when a round could not start with what one answered: the
    command then ends as it did before plugins were asked. The caller holds the run across both rounds
    (`run` its lock, `followup` its claim). The round started here is never carried on in turn, so a
    command adds at most one, and two accounts that are both out cannot hand a run back and forth."""
    fields = next(filter(None, adapters.call("carry_on", meta, status)), None)
    if not fields or refusal(adapters.get(meta["engine"]), {**meta, **fields}):
        return None
    print(f"carrying on by itself: {meta['engine']} stopped ({status}) but can work now with "
          + ", ".join(f"{key}={value}" for key, value in fields.items()) + "; the same session resumes",
          flush=True)
    resume = ["followup", meta["id"], "--resume", *(["--timeout", str(timeout)] if timeout else [])]
    return followup_round(build_parser().parse_args(resume), fields)


def working_on(key: str) -> int:
    """How many runs are working on the usage windows of key right now."""
    return sum(1 for m in records() if m.get("status") == "running"
               and adapters.get(m.get("engine", "")).limit_key(m) == key)


def run_engine(out: Path, meta: dict, timeout: int | None, followup: int | None = None,
               clarification: bool = False, extra: dict | None = None, carry: bool = True) -> int:
    started = now()
    asked = timeout  # what the command was given: a round it adds by itself gets the same
    adapter = adapters.get(meta["engine"])
    prefix = f"followup-{followup}." if followup else ""
    final = out / f"{prefix}final.md"
    events = out / f"{prefix}events.jsonl"
    stderr_log = out / f"{prefix}stderr.log"
    rnd = adapters.Round(meta=meta, followup=followup, prompt=out / (f"{prefix}md" if followup else "brief.md"),
                         final=final, events=events, session=meta["session"] if followup else None,
                         default_timeout=DEFAULT_TIMEOUT, timeout=timeout, record={}, notes=[])
    stop = machine.stop_file(out, meta)
    review_input = meta.get("kind") == "review" and (meta.get("reviews_run") or meta.get("checks"))
    before = snapshot(meta) if review_input else None

    def note(early, timeout):
        """What this follow-up was started with, for whoever closes the round if this dispatcher dies
        during it (supervise.close)."""
        if followup:
            (out / f"{prefix}fields.json").write_text(json.dumps(
                {**early, "timeout_seconds": timeout, **({"clarification": True} if clarification else {}),
                 **(extra or {})}))

    note({}, timeout or DEFAULT_TIMEOUT)
    adapter.begin(rnd)
    early, rnd.record = rnd.record, {}
    if timeout is None:
        timeout = rnd.default_timeout
    rnd.timeout = timeout
    if not followup:
        meta["timeout_seconds"] = timeout
    note(early, timeout)
    try:
        cmd, stdin_text = adapter.command(rnd)
        with events.open("w") as stdout, stderr_log.open("w") as stderr:
            code = run_process(cmd, Path(meta["worktree"]), timeout, stdout, stderr, stdin_text,
                               base_env=machine.agent_env(adapter, rnd), stop=stop, lock=out / ".lock")
    finally:
        adapter.end(rnd)

    stderr_text = stderr_log.read_text(errors="replace")
    errors, session = adapter.finalize(rnd, code)
    if isinstance(rnd.record.get("limits"), dict):
        limits.keep(adapter.limit_key(meta), rnd.record["limits"])
        rnd.notes.append("usage: " + limits.line(rnd.record["limits"]))
    if meta.get("kind") == "review":
        changed = ([c["path"] for c in changes(meta, snapshot(meta), before)] if before
                   else changed_files(Path(meta["worktree"])))
        if changed:
            errors = [*errors, f"a review must not change files; changed: {', '.join(changed)}"]
    status, exit_code = classify(code, errors, stderr_text, adapter.outage_pattern)
    if stop.exists():
        status, exit_code = "stopped", 1
        stop.unlink()
    ended = dt.datetime.now().astimezone().isoformat() if meta.get("checks") else now()
    settings = ran_with(meta, events)
    if followup:
        final.touch(exist_ok=True)  # Keep a report file even if the turn produced no text.
        record = dict(n=followup, started=started, ended=ended,
                      status=status, engine_exit=code, errors=errors, ran_with=settings)
        record["timeout_seconds"] = timeout
        record.update(early)
        if clarification:
            record["clarification"] = True
        record.update(extra or {})
        record.update(rnd.record)
        meta.setdefault("followups", []).append(record)
    else:
        meta.update(engine_exit=code, ended=ended, ran_with=settings)
        meta.update(early)
        meta.update(rnd.record)
        if errors:
            meta["errors"] = errors
    meta.update(status=status, session=session or meta.get("session"))
    refresh_metrics(out, meta)
    save_meta(out, meta)
    print(f"status {status}\nran with {settings_label(settings)}", flush=True)
    for note in rnd.notes:
        print(note, flush=True)
    report = final.read_text().strip() if final.exists() else ""
    if report:
        print("---- final report ----\n" + report)
    if status != "finished":
        print("---- errors ----\n" + ("\n".join(errors) or stderr_text[-1500:]))
    adapters.call("round_end", meta, status, "\n".join([*errors, stderr_text]), ended)
    if carry and exit_code == EXIT_RETRY and meta.get("session"):
        # From here on the record is the file: `meta` is the round that was cut off.
        if (carried := carry_on(meta, status, asked)) is not None:
            return carried
    if exit_code == EXIT_RETRY or (status == "timeout" and meta.get("session")):
        print("---- next ----\n" + next_steps(meta, status)
              + "".join(filter(None, adapters.call("next_hint", meta, status))))
    return exit_code


def refuse_nested() -> None:
    if os.environ.get("AGENT_DISPATCH_RUN"):
        sys.exit(f"agent-dispatch: this process is itself dispatched run "
                 f"{os.environ['AGENT_DISPATCH_RUN']}; do the work here instead of dispatching it")


def cmd_run(args: argparse.Namespace) -> int:
    refuse_nested()
    with ExitStack() as held:  # the new run's lock, from its first record to the end of its round
        with machine.key_lock(args.key if args.key is not None else args.step or args.continues):
            if args.key is not None:
                for meta in records():
                    if meta.get("key") == args.key:
                        if args.step and args.step != meta.get("step"):
                            sys.exit("agent-dispatch: --key already belongs to another step")
                        return machine.show_run(meta, args.json)
            with redirect_stdout(sys.stderr if args.json else sys.stdout):
                created = create_run(args, held)
        if isinstance(created, int):
            return created
        out, meta, brief, builder = created
        with redirect_stdout(sys.stderr if args.json else sys.stdout):
            code = start_round(args, out, meta, brief, builder)
        if args.json:
            machine.show_run(load_meta(out), True)  # as it stands now: the command may have added a round
        return code


def create_run(args, held: ExitStack):
    dispatch_started = now()
    if not (args.why or "").strip():
        sys.exit("agent-dispatch: run needs --why: one line on why this engine fits this piece better "
                 "than you or the other engines. The weekly review compares it with the verdict.")
    if not args.allow_unreviewed:
        profiles.hygiene()
    builder = profiles.review_target(args) if args.of else None
    previous = profiles.continue_target(args) if args.continues else None
    planned = plans.prepare(args, previous)
    if not args.brief and not previous:
        sys.exit("agent-dispatch: run needs --brief FILE (only a run that takes another over, --continue RUN, "
                 "can do without one)")
    args.repo = args.repo or "."
    fields: dict = {}
    for added in adapters.call("before_run", args):
        fields.update(added or {})
    if args.engine == orchestrator() and not getattr(args, "allow_self_dispatch", False):
        sys.exit(f"agent-dispatch: you are {args.engine}; do this work yourself (or use a subagent) "
                 "instead of dispatching it to another copy of yourself.")
    adapter = adapters.get(args.engine)
    adapter.prepare(args)
    limit_key = adapter.limit_key({"engine": args.engine, "model": args.model, **fields})
    if reason := adapter.unavailable(args.model) or limits.refusal(limit_key, args.engine):
        print(f"status unavailable\n---- errors ----\n{reason}\n---- next ----\n{args.engine} cannot run "
              "now: pick the next best fit (another engine or yourself).", flush=True)
        return EXIT_RETRY
    adapters.call("dispatch_start")
    repo = Path(git(Path(args.repo).resolve(), "rev-parse", "--show-toplevel").strip())
    fields.update(profiles.configure(args, repo))
    if builder:
        fields["reviews_run"] = builder["id"]
    if previous:
        fields["continues_run"] = previous["id"]
    if not args.sparse and (size := tracked_bytes(repo, args.base or "HEAD")) > SPARSE_ABOVE_BYTES:
        sys.exit(f"agent-dispatch: {repo.name} tracks {size / 1e9:.1f} GB at {args.base or 'HEAD'}; pass "
                 "--sparse with the directories the task's code and tests depend on")
    brief = Path(args.brief).read_text() if args.brief else ""
    # What the hooks and the brief scan read: for a run that takes another over, the task it inherits too.
    task = f"{profiles.task_text(previous)}\n\n{brief}" if previous else brief
    for added in adapters.call("before_create", args, repo, task):
        fields.update(added or {})
    title = (brief.splitlines() or ["task"])[0]
    run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{slugify(args.name or ('task' if preflight.secrets(title) else title))}"
    out = RUNS / run_id
    worktree = WORKTREES / run_id
    branch = f"dispatch/{run_id}"
    out.mkdir(parents=True)
    held.enter_context(run_lock(out))
    held.enter_context(supervise.owned(out))  # from the first record on: whatever ends this dispatcher
    WORKTREES.mkdir(parents=True, exist_ok=True)

    base_ref = args.base or "HEAD"
    sparse = [p.strip("/") for p in (args.sparse or [])]
    add_worktree(repo, out, worktree, branch, base_ref)
    if sparse:
        git(worktree, "sparse-checkout", "set", "--cone", *sparse)
    git(worktree, "checkout", "-q", branch)
    # The source repository's commit under everything the engine or setup commits for this run. A run
    # that reviews or continues another starts from that run's base, so it has that run's source.
    inherited = builder or previous
    source_sha = inherited.get("source_sha") if inherited else git(worktree, "rev-parse", "HEAD").strip()
    if args.with_dirty:
        copy_dirty_state(repo, worktree, sparse)
        git(worktree, "add", "-A")
        git(worktree, *GIT_ID, "commit", "-q", "--no-verify", "--allow-empty", "-m", BASELINES[0])
    base_sha = git(worktree, "rev-parse", "HEAD").strip()

    meta = {
        "id": run_id, "engine": args.engine, "model": args.model, "effort": args.effort,
        "task": args.task, "kind": args.kind, "why": " ".join(args.why.split()),
        "network": args.network, "full_access": args.full_access, "repo": str(repo), "worktree": str(worktree), "branch": branch,
        "base_ref": base_ref, "base_sha": base_sha, **({"source_sha": source_sha} if source_sha else {}),
        "with_dirty": args.with_dirty,
        "sparse": sparse,
        "started": dispatch_started, "status": "running", "pid": os.getpid(),
        "orchestrator": orchestrator(), "orchestrator_session": orchestrator_session(),
        **fields,
    }
    # Every run is scanned; a brief with nothing to report leaves no trace on the record.
    warnings = list(preflight.warnings(repo, base_sha, task, args.kind == "code" and not meta.get("checks")))
    warnings += limits.warnings(limit_key, args.engine, working_on(limit_key))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if warnings:
        meta["preflight"] = {"warnings": warnings}
    if args.setup is not None:
        meta["setup"] = args.setup
    # Research needs the web whatever the verification command needs.
    meta["test_needs"] = args.test_needs + (["network"] if args.kind == "research" and "network" not in args.test_needs else [])
    meta["test_environment"] = adapter.profile(meta)
    if meta["test_needs"]:
        print(f"tests need {', '.join(meta['test_needs'])}: {args.engine} uses {meta['test_environment']}", flush=True)
    if planned:
        meta["step"] = planned[0]
    save_meta(out, meta)
    if planned:
        plans.bind(planned, run_id)
    if builder:
        brief = profiles.review_brief(builder, meta, brief)
    if previous:
        brief = profiles.handoff_brief(previous, meta, brief)
    prompt = contract(meta) + brief
    (out / "brief.md").write_text(prompt)
    (out / "task.md").write_text(brief)  # without the contract and the baseline: what a handoff passes on

    print(f"run {run_id}\nworktree {worktree}\nlog {out}" + adapter.header(meta), flush=True)
    return out, meta, brief, builder or previous


def start_round(args, out, meta, brief, earlier):
    if earlier:  # the run under review, or the run this one takes over: its work comes along uncommitted
        try:
            seed_review(earlier, Path(meta["worktree"]))
        except subprocess.CalledProcessError:
            setup_failed(out, meta, f"could not bring the work of {earlier['id']} into the worktree")
            return 1
    if args.setup is not None and not run_setup(out, meta, args.setup_timeout):
        return 1
    if meta.get("checks") and not args.no_baseline:
        if failure := checks.baseline(out, meta):
            setup_failed(out, meta, failure)
            return 1
        (out / "brief.md").write_text(contract(meta) + checks.preamble(meta) + brief)
    return run_engine(out, meta, args.timeout)


def cmd_followup(args: argparse.Namespace) -> int:
    refuse_nested()
    with supervise.claim(run_dir(args.run)):
        return followup_round(args)


def followup_round(args: argparse.Namespace, carried: dict | None = None) -> int:
    """One more round in the run's session. carried: the fields a plugin's carry_on answered with, when
    the command that was cut off starts this round by itself."""
    out = run_dir(args.run)
    meta = load_meta(out)
    if meta["engine"] not in adapters.ADAPTERS:
        sys.exit(f"agent-dispatch: engine {meta['engine']!r} is no longer supported; start a new run with another engine")
    if meta.get("cleaned"):
        sys.exit("agent-dispatch: run has been cleaned")
    if not Path(meta["worktree"]).is_dir():
        sys.exit("agent-dispatch: worktree is missing")
    if meta.get("applied"):
        sys.exit("agent-dispatch: run has already been applied")
    if not meta.get("session"):
        sys.exit("agent-dispatch: run has no session id")
    if not args.brief and not args.resume:
        sys.exit("agent-dispatch: followup needs --brief FILE, or --resume to carry on a round that was cut off")
    if args.resume and meta["status"] == "finished":
        sys.exit("agent-dispatch: the last round finished, so there is nothing to resume: send a brief "
                 "(--brief FILE)")
    rounds = [item for item in meta.get("followups", []) if isinstance(item, dict)]
    stopped = (rounds[-1] if rounds else meta).get("errors") or []
    why = meta["status"] + "".join(f": {line.strip()}" for line in str(stopped[0]).splitlines()[:1]) if stopped \
        else meta["status"]
    fields: dict = {}
    for added in adapters.call("before_followup", args, meta):
        fields.update(added or {})
    fields.update(carried or {})
    meta.update(fields)  # kept only once the round is created below
    adapter = adapters.get(meta["engine"])
    limit_key = adapter.limit_key(meta)
    if reason := refusal(adapter, meta):
        print(f"status unavailable\n---- errors ----\n{reason}\n---- next ----\nwait until it clears, "
              "or finish the work another way.", flush=True)
        return EXIT_RETRY

    n = len(meta.get("followups", [])) + 1
    # A round that only resumed a cut-off one was not a fix that failed.
    if not args.resume and sum(not item.get("resume") for item in rounds) >= 2 and not args.premise:
        sys.exit(f"agent-dispatch: follow-up {n} needs --premise. Two rounds have not fixed it: write "
                 "the assumption the fixes share as one sentence, test it directly, then pass it "
                 "(or re-brief / do it yourself)")
    parts = [RESUME.format(why=why)] if args.resume else []
    if args.brief:
        brief = Path(args.brief).read_text()
        parts.append(f"Checked premise: {args.premise}\n\n{brief}" if args.premise else brief)
    try:
        with (out / f"followup-{n}.md").open("x") as prompt:
            prompt.write(f"{scope_line(meta)} Keep the original contract: no commits, "
                         "pushes, or publishing. Finish with the three-part report (files changed, "
                         "checks and results with each claim's evidence level, unfinished work).\n\n"
                         + "\n\n".join(parts))
    except FileExistsError:
        sys.exit(f"agent-dispatch: follow-up {n} has already started")
    for warning in limits.warnings(limit_key, meta["engine"], working_on(limit_key)):
        print(f"warning: {warning}", file=sys.stderr)
    with supervise.owned(out):
        meta.update(status="running", pid=os.getpid())
        save_meta(out, meta)
        return run_engine(out, meta, args.timeout, followup=n, clarification=args.clarification,
                          extra={**fields, **({"resume": True} if args.resume else {})}, carry=carried is None)


def cmd_list(args: argparse.Namespace) -> int:
    if args.json:
        return machine.listing()
    for path in sorted(RUNS.glob("*"))[-20:]:
        try:
            meta = load_meta(path)
        except (OSError, json.JSONDecodeError):
            continue
        print(f"{meta['id']:<55} {meta['engine']:<7} {meta['status']:<13} {Path(meta['repo']).name}")
    return 0


def activity_line(out: Path, meta: dict) -> str | None:
    """Liveness of a running run from its newest events file: CPU and file size say nothing
    (engines wait on remote models, and some write nothing until the end)."""
    files = [out / "events.jsonl", *sorted(out.glob("followup-*.events.jsonl"),
                                           key=lambda f: int(f.name.split("-")[1].split(".")[0]))]
    files = [f for f in files if f.is_file()]
    if not files:
        return None
    events = files[-1]
    items = json_lines(events)
    adapter = adapters.get(meta.get("engine", ""))
    tools = [name for item in items for name in adapter.tool_names(item)]
    # An engine may repeat the update that starts one step: a (key, name) pair counts once per key.
    seen, unique = set(), []
    for name in tools:
        key = name if isinstance(name, tuple) else object()
        if key not in seen:
            seen.add(key)
            unique.append(name[1] if isinstance(name, tuple) else name)
    tools = unique
    mtime = dt.datetime.fromtimestamp(events.stat().st_mtime)
    ago = max(0, round(time.time() - events.stat().st_mtime))
    line = f"last activity: {mtime:%H:%M:%S} ({ago}s ago) · {len(items)} events · {len(tools)} tool calls"
    return line + (f" · last tool: {tools[-1]}" if tools else "")


def cmd_status(args: argparse.Namespace) -> int:
    path = run_dir(args.run)
    meta = load_meta(path)
    if args.json:
        return machine.status(path, meta)
    print(json.dumps(meta, indent=2))
    if meta.get("status") == "running":
        print(activity_line(path, meta) or "last activity: no events file yet")
    if Path(meta["worktree"]).is_dir():
        print(full_diff(meta, stat=True) or "(no changes)")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    path = run_dir(args.run)
    meta = load_meta(path)
    if args.json:
        return machine.diff(path, meta)
    # Without the worktree: what was applied if the run was applied, else what `clean` kept.
    kept = meta.get("archived") or meta.get("kept") or {}
    saved = path / ("applied.patch" if meta.get("applied") or not kept.get("patch") else kept["patch"])
    if meta.get("worktree") and Path(meta["worktree"]).is_dir():
        text = full_diff(meta)
    elif saved.is_file():
        # Byte for byte, so that what is printed still applies: text mode would drop carriage returns.
        data = saved.read_bytes()
        if raw := getattr(sys.stdout, "buffer", None):
            sys.stdout.flush()
            raw.write(data)
            return 0
        text = data.decode(errors="replace")
    elif kept.get("tree"):
        text = ""  # cleaned with nothing changed
    else:
        sys.exit(f"agent-dispatch: no worktree or saved patch for {meta['id']}")
    sys.stdout.write(text)
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    with supervise.claim(run_dir(args.run)):
        return apply_change(args)


def apply_change(args: argparse.Namespace) -> int:
    path = run_dir(args.run)
    meta = load_meta(path)
    if args.expect_tree is not None:
        tree = snapshot(meta)
        if tree != args.expect_tree:
            sys.exit(f"agent-dispatch: expected tree {args.expect_tree}, current tree {tree}; nothing changed")
        patch = patch_bytes(meta, tree)
    else:
        patch = full_diff(meta).encode()
    if not patch.strip():
        print("nothing to apply")
        return 0
    target = Path(args.to or meta["repo"])
    (path / "applied.patch").write_bytes(patch)
    check = subprocess.run(["git", "-C", str(target), "apply", "--check", "-"], input=patch,
                           capture_output=True)
    if check.returncode != 0:
        sys.stderr.write(check.stderr.decode(errors="replace"))
        sys.exit("agent-dispatch: patch does not apply cleanly; nothing changed")
    subprocess.run(["git", "-C", str(target), "apply", "-"], input=patch, check=True)
    meta.update(applied=now(), applied_to=str(target))
    save_meta(path, meta)
    print(f"applied to {target}; patch saved at {path / 'applied.patch'}")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    with supervise.claim(run_dir(args.run), final=True):
        return clean_run(args)


def cmd_check(args: argparse.Namespace) -> int:
    with supervise.claim(run_dir(args.run)):
        return checks.cmd_check(args)


def clean_run(args: argparse.Namespace) -> int:
    path = run_dir(args.run)
    meta = load_meta(path)
    if args.unreviewed:
        if meta.get("verdict"):
            sys.exit("agent-dispatch: this run already has a verdict; clean it without --unreviewed")
        if args.verdict or args.fixed_by_orchestrator or not (args.note or "").strip():
            sys.exit("agent-dispatch: clean --unreviewed takes only --note: why nobody will review this run. "
                     "It records no verdict, saves the run's change as a patch and removes the worktree.")
    elif not meta.get("verdict") and (not args.verdict or not (args.note or "").strip()):
        sys.exit("agent-dispatch: clean needs --verdict (" + "|".join(VERDICTS) + ") and --note: "
                 "what the run got right or wrong, and whether you fixed part of it yourself. "
                 "It goes into the routing log.")
    if meta.get("step") and args.verdict == "pass" and not meta.get("verdict"):
        if meta.get("status") != "finished" or checks.problem(meta):
            sys.exit("agent-dispatch: finish the planned run and pass check RUN after its last round before accepting")
    # Whatever the verdict, the change outlives the worktree: a run judged rework or fail is the one
    # someone will want to look at again. Saved and verified before anything is recorded or removed.
    saved = archive(meta, path)
    if args.unreviewed:
        meta["archived"] = dict(saved or dict(tree=None, patch=None), note=" ".join(args.note.split()))
        save_meta(path, meta)
    elif saved:
        meta["kept"] = saved
        save_meta(path, meta)
    if not args.unreviewed and not meta.get("verdict"):
        if args.verdict == "pass":
            checks.warn_if_needed(meta)
        if args.fixed_by_orchestrator:
            meta["fixed_by_orchestrator"] = True
        meta["verdict"] = args.verdict
        meta["note"] = " ".join(args.note.split())
        refresh_metrics(path, meta)
        meta["reviewed_at"] = now()
        meta["metrics"]["delivery_seconds"] = stamp_delta(meta.get("started"), meta["reviewed_at"])
        log_verdict(meta, args.verdict, args.note)
        save_meta(path, meta)
    repo = Path(meta["repo"])
    if Path(meta["worktree"]).exists():
        git(repo, "worktree", "remove", "--force", meta["worktree"])
    git(repo, "branch", "-D", meta["branch"], check=False)
    meta.update(cleaned=now())
    save_meta(path, meta)
    print(f"removed worktree and branch for {meta['id']}; logs kept in {path}")
    if meta.get("step"):
        name, _ = plans.split(meta["step"])
        plans.summary(plans.project(HOME, name, plans.load(name)))
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    report = review.build(HOME, review.parse_since(args.since))
    if args.print:
        print(report)
        return 0
    out = HOME / "reviews" / f"{dt.date.today():%Y-%m-%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report)
    print(f"review evidence written to {out}")
    return 0


def engine_name(value: str) -> str:
    if value in adapters.ADAPTERS:
        return value
    raise argparse.ArgumentTypeError(
        f"invalid choice: {value!r} (choose from {', '.join(map(repr, adapters.ADAPTERS))}). Other engines are "
        f"plugins: put a plugin's .py file in {' or '.join(map(str, adapters.plugin_dirs())) or 'a plugin directory'}")


def build_parser() -> argparse.ArgumentParser:
    launched_as = Path(sys.argv[0]).name
    parser = argparse.ArgumentParser(prog=launched_as if launched_as == "aaron-dispatch" else "agent-dispatch",
                                     description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run a brief with an engine in a fresh worktree")
    engines = list(adapters.ADAPTERS.values())
    run.add_argument("--kind", required=True, choices=KINDS,
                     help="code: change code and pass its checks; review: report findings, change no file; "
                          "research: sourced findings (network on); draft: write a document or script to given paths")
    run.add_argument("--engine", required=True, type=engine_name, metavar="{" + ",".join(adapters.ADAPTERS) + "}",
                     help="; ".join(["the coding agent that does the work", *(a.summary for a in engines if a.summary)]))
    run.add_argument("--repo")
    run.add_argument("--check", action="append", default=[], metavar="CMD")
    plans.register(sub)
    run.add_argument("--step", metavar="PLAN/STEP", help="claim one ready plan step")
    run.add_argument("--key")
    run.add_argument("--of", metavar="RUN")
    for flag in ("no-profile", "no-baseline", "allow-unreviewed", "same-vendor", "json", "clean-env"):
        run.add_argument("--" + flag, action="store_true")
    run.add_argument("--brief", help="file holding the task brief (with --continue: what you add for the handoff)")
    run.add_argument("--continue", dest="continues", metavar="RUN",
                     help="take over a run its engine could not finish: this engine starts in a new worktree "
                          "that holds the work so far, with a brief that says how the first one stopped, what "
                          "it last wrote and the task it was given. Repository, base, access and checks come "
                          "from RUN")
    run.add_argument("--why", help="required: why this engine fits this piece (for the weekly review)")
    run.add_argument("--name", help="short slug for the run id")
    run.add_argument("--task", help="free-text task id stored on the run (for example CMW-1440); "
                     "follow-ups keep it")
    run.add_argument("--base", help="git ref to start from (default HEAD)")
    run.add_argument("--with-dirty", action="store_true",
                     help="carry the source checkout's uncommitted changes into the worktree")
    run.add_argument("--setup", metavar="CMD", help="shell command to run in the worktree before "
                     "the engine, outside its sandbox (output in setup.log)")
    run.add_argument("--setup-timeout", type=int, default=1200,
                     help="seconds allowed for setup (default 1200)")
    run.add_argument("--sparse", nargs="+", metavar="DIR",
                     help="check out only these directories (plus root files); use for huge repos")
    run.add_argument("--network", action="store_true", help="allow network inside the sandbox")
    run.add_argument("--test-needs", choices=("loopback", "network", "host"), nargs="+", default=[],
                     help="select the engine profile for localhost servers, outbound network, or host tools/access")
    run.add_argument("--full-access", action="store_true",
                     help="run the engine without a sandbox (full disk and network); followups reuse it")
    defaults = ", ".join(f"{a.name} {a.default_model}" for a in engines if a.default_model)
    run.add_argument("--model", help="".join(f"{a.model_help}. " for a in engines if a.model_help)
                     + (f"Default: {defaults}; the other engines use their CLI's default. " if defaults else
                        "Without it an engine uses its CLI's default. ")
                     + "Each run records the model it actually ran.")
    run.add_argument("--effort", help="reasoning effort, chosen for this piece: low or medium for mechanical "
                                      "edits, high for ordinary code, xhigh or max for hard design, debugging or "
                                      "review. Without it an engine takes its own default: codex its config's, "
                                      "claude its CLI's. Each run records the effort it ran with.")
    run.add_argument("--timeout", type=int, help="seconds (default 3600, unless the engine's adapter sets another)")
    adapters.call("run_options", run)
    run.set_defaults(func=cmd_run)
    followup = sub.add_parser("followup", help="resume a run's engine session with a review brief")
    followup.add_argument("run")
    followup.add_argument("--brief", help="file holding the follow-up brief")
    followup.add_argument("--resume", action="store_true",
                          help="carry on a round that a limit, an outage, a timeout or a stop cut off, in the "
                               "same session; needs no brief, and is not counted as a correction")
    followup.add_argument("--timeout", type=int, help="seconds (default 3600, unless the engine's adapter sets another)")
    followup.add_argument("--premise", help="required from the third follow-up on: the shared "
                          "assumption behind the failed rounds, and how you tested it")
    followup.add_argument("--clarification", action="store_true",
                          help="this follow-up answers a question: an intervention, not a correction")
    adapters.call("followup_options", followup)
    followup.set_defaults(func=cmd_followup)
    listing = sub.add_parser("list")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_list)
    check = sub.add_parser("check")
    check.add_argument("run")
    check.add_argument("--cmd", dest="extra", action="append", default=[])
    check.set_defaults(func=cmd_check)
    stop = sub.add_parser("stop")
    stop.add_argument("run")
    stop.set_defaults(func=machine.cmd_stop)
    brief = sub.add_parser("brief").add_subparsers(required=True).add_parser("check")
    brief.add_argument("--brief", required=True)
    brief.add_argument("--repo", default=".")
    brief.add_argument("--kind", choices=KINDS)
    brief.add_argument("--check", action="append")
    brief.add_argument("--strict", action="store_true")
    brief.set_defaults(func=preflight.cmd_brief)
    for name, func in (("status", cmd_status), ("diff", cmd_diff), ("clean", cmd_clean)):
        p = sub.add_parser(name)
        p.add_argument("run")
        if name == "clean":
            p.add_argument("--verdict", choices=VERDICTS, help="logged to the routing log")
            p.add_argument("--note", help="one line for the routing log")
            p.add_argument("--fixed-by-orchestrator", action="store_true",
                           help="count one intervention: the orchestrator fixed part of this run")
            p.add_argument("--unreviewed", action="store_true",
                           help="remove a run nobody will review: no verdict, its change saved as a patch")
        else:
            p.add_argument("--json", action="store_true")
        p.set_defaults(func=func)
    apply = sub.add_parser("apply")
    apply.add_argument("run")
    apply.add_argument("--expect-tree")
    apply.add_argument("--to", help="checkout to apply to (default: the source repo)")
    apply.set_defaults(func=cmd_apply)
    review = sub.add_parser("review", help="write the periodic review evidence (runs and sessions)")
    review.add_argument("--since", default="7d", help="7d, 30d or a date YYYY-MM-DD (default 7d)")
    review.add_argument("--print", action="store_true", help="print only; do not write reviews/<date>.md")
    review.set_defaults(func=cmd_review)
    sub.add_parser("retro", add_help=False, help="report where one task's effort went (see `retro --help`)")
    return parser


def main() -> int:
    if sys.argv[1:2] == ["retro"]:
        supervise.heal()
        return retro.main(sys.argv[2:])
    args = build_parser().parse_args()
    supervise.heal()
    return args.func(args)


def entry() -> int:
    """The launcher's entry point: the same file answers to the name run-retro."""
    if Path(sys.argv[0]).name in ("run-retro", "run-retro.py"):
        supervise.heal()
        return retro.main()
    return main()
