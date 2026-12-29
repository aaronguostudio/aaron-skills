# Dispatch contract (version 2)

Dispatch hands one piece of work to a coding agent in an isolated copy of a repository, keeps a
record of what happened and waits for a verdict before it cleans up. This page is the contract
between a dispatch engine and whatever drives it: a person, a supervising agent, a skill such as
Build or Verify, or a product that shows the work in its own interface.

The contract describes behavior that already runs every day. It was written down from a working
engine and its run history, not designed ahead of one. `packages/dispatch/contract.py` is its
executable half and `packages/dispatch/test_contract.py` holds an engine to it.

## The engine

The engine is `packages/dispatch`: the package `aaron_dispatch` and its launcher
`packages/dispatch/bin/aaron-dispatch`. It needs Python 3.11 or later, git, and the command line of
each coding agent it drives. It runs on macOS and Linux. It locks files with POSIX file locks and
stops agents by process group, so it does not run on native Windows, and the repository's check
skips its suites there. A symlink to the launcher named `agent-dispatch` behaves the same, and
one named `run-retro` goes straight to the `retro` command.

Two engines are built in: `claude` (Claude Code) and `codex` (Codex CLI). Every other engine, and
anything that belongs to one person's machine or accounts, is a plugin: a Python file in a directory
named by `AARON_DISPATCH_PLUGINS` (separated like `PATH`), otherwise in
`~/.config/aaron-skills/dispatch/plugins`. With no plugin the engine works with the two built-in
engines, and asking for another names the engines there are and where plugins go. The interface is
described at the top of `packages/dispatch/aaron_dispatch/adapters/__init__.py`: an adapter class for
an engine, and functions for ten hook points.

The state directory, `<state>` below, is `~/.agent-dispatch`. `AARON_DISPATCH_HOME` names another;
`AGENT_DISPATCH_HOME` is read when that is not set.

A code or review brief is sent with a block of working rules. `AARON_DISPATCH_WORKER_RULES` names
the file that holds it; otherwise the engine sends the neutral set it ships with.

Besides the commands of the contract the engine has `review`, which gathers a period's runs and
sessions into one report, and `retro`, which reports where one task's effort went.

## A run

A run is one brief given to one engine against one commit of one repository.

1. `run` creates the run directory, a branch and a git worktree at the base commit, and starts the
   engine there. The source checkout is not touched.
2. The supervisor reads `status` and `diff`.
3. `followup` resumes the same engine session with a further brief. Rounds are numbered from 1.
   `followup --resume` does so without a brief, to carry on a round that was cut off.
4. `apply` applies the reviewed change to the source checkout. It never commits or pushes.
5. `clean` records a verdict and a note, appends one line to the routing log and removes the
   worktree and the branch. The run directory stays.

A run that was refused creates nothing: no run directory, no worktree, no branch.

### A round that was cut off

An engine can stop in the middle of a round: a usage limit, an outage, a timeout or a `stop`. The
run keeps what the round did. The worktree holds the files it changed, the record holds the
session if the worker returned one, and the events file holds what it wrote. Read the final
command status before issuing a second command. A plugin may already have resumed the session.
If the run is still interrupted, inspect `status` and `diff` and choose a recovery path:

- `followup RUN --resume` carries on in the same session, once the engine can work again. The
  engine is told the round was cut off and that the step it was on may be half done. The round is
  an intervention in the metrics, not a correction, and does not count towards `--premise`.
- `run --continue RUN --engine OTHER --kind KIND --why TEXT` starts a second run in which another
  engine takes the work over. Its worktree starts at the first run's base with the first run's
  change applied and uncommitted, so its `diff` and `apply` cover the whole change. Its brief is
  written by dispatch: how the first engine stopped, the files it changed, the last three things it
  wrote, the task and every later instruction it was given, then the text of `--brief` if there is
  one. Repository, base, task id, access flags, setup and checks come from the first run; `--repo`,
  `--base`, `--with-dirty` and `--of` are refused. A review is not taken over: start it again with
  `--of`. The first run stays, to be given its own verdict.
- `clean RUN --verdict unavailable` remains for a run with nothing worth keeping.

A plugin can say that a run cut off by a limit or an outage is able to work again at once, for
example on another account (the `carry_on` hook, asked when the round ended `rate_limited` or
`unavailable` and the run has a session). The command then prints one line that starts
`carrying on by itself`, resumes the session in the same run as `followup RUN --resume` would,
with the fields the plugin named, and returns that round's exit code. The round is an ordinary
follow-up record with `resume: true` and those fields. A command does this at most once: when the
resumed round is cut off too, it returns 75 and prints the ways to go on. With no plugin, or no
answer, nothing changes.

The same holds when it is the dispatcher that stops: the `run` or `followup` process was killed,
crashed, or its session or the machine went away. A dispatcher holds its run's lock
(`<run>/.lock`) for the whole round, and the operating system releases the lock when the process
ends, however it ends. A small guard process waits on that lock beside the agent. If the lock
comes free while the agent still runs, the guard stops what the round started (terminate, then
kill), because nobody supervises it any more. The round is then closed as
`stopped`, with `engine_exit` null, the session read from the events file when the engine had
named one, the last time the round's files changed as `ended`, and an error line that names the
dispatcher. A dispatcher that is interrupted (Ctrl-C) or fails with an error closes its round this
way itself before it exits. For one that is killed, the guard does it right away. If the guard is
gone too (a reboot), the next `agent-dispatch` command of any kind does it before it does anything
else. From there the three
ways above apply. A round started before runs had a lock is judged by whether its recorded
dispatcher process is alive.

The guard can die first, or fail to start. So each process a round starts, setup and the agent
alike, baseline and `check` commands too, is started in a session of its own and holds a marker
file in the run directory (`.proc-*`), open for reading and writing, for as long as it or a child
that inherited it lives. When such a process ends, whatever it left in its process group is ended
with it: a process meant to outlive its setup, agent or check has to start a session of its own.
Holding a marker that way is what makes any other process one of the run's, and
it is the only thing the engine goes by when it stops processes: it signals each process that
holds one, with that process's group, so that children which closed the marker but stayed in the
group stop too. Nothing a file names, and no process id kept from earlier, is ever signalled.
This happens before a dead round is closed, whoever closes it, and before `clean` removes a
worktree, also for a child that left its group and outlived a finished round or check.
`followup`, `check` and `apply` leave such a child alone. When something still holds a marker and cannot be found or
stopped, the round stays `running`, or `clean` refuses, and the command says where to look. What
cannot be seen is a child that closed the marker and also left the group. A round is
therefore never closed, and its worktree never removed, while something known to be its own is still
writing there. A follow-up round closed this way keeps what it was started with (`resume`,
`clarification`, its timeout), so a round that only resumed still counts as one.

### Usage windows

An adapter may read how much of each of its engine's usage windows is used and put the reading on
the round as `limits`. The newest reading per engine is kept in `<state>/limits.json`. A plugin can
keep separate readings for runs of one engine that draw on separate allowances (`limit_key`).

- While a window is used up (the engine rejected a request and named a reset time still ahead),
  `run` and `followup` are refused with 75 before anything is created.
- When a window was at least 80% used, the next `run` prints a warning, stores it under
  `preflight.warnings`, and says how many runs are working on the same window.
  `AARON_DISPATCH_LIMIT_WARN` moves the line (`0.6` for 60%).
- A reading stops counting when its window resets. `AARON_DISPATCH_IGNORE_LIMITS=1` ignores the
  readings, for one that is known to be wrong.

## Commands

| Command | Does | Needs |
| --- | --- | --- |
| `run` | Start a run | `--engine`, `--kind`, `--brief FILE`, `--why TEXT`; optional `--repo`, `--name`, `--task`, `--base`, `--model`, `--effort`, `--timeout`, `--setup`, `--test-needs` |
| `run --continue RUN` | Start a run that takes over the unfinished work of RUN | `--engine`, `--kind` (the same as RUN's), `--why TEXT`; optional `--brief FILE` |
| `followup RUN` | Another round in the same session | `--brief FILE`, or `--resume` for a round that was cut off |
| `status RUN` | Print the run record as JSON, then a summary of the change | |
| `diff RUN` | Print the change as a patch | |
| `apply RUN` | Apply the change to the source checkout | optional `--to`, `--expect-tree HASH` |
| `clean RUN` | Record the verdict, log it, remove the worktree and branch | `--verdict`, `--note` the first time |
| `clean RUN --unreviewed` | Save the change as a patch, remove the worktree and branch, record no verdict | `--note` |
| `list` | List runs | |
| `brief check` | Inspect a brief without starting a run | `--brief FILE`, optional `--repo PATH`, `--strict`, `--kind`, `--check CMD` |
| `check RUN` | Run the declared checks again | optional repeatable `--cmd CMD` |
| `stop RUN` | Request termination of the current agent | |

`run` refuses to start without `--why` or `--kind`, and inside a process that is itself a
dispatched run (the engine sets `AGENT_DISPATCH_RUN` for the agent it starts), so a dispatched
agent never dispatches further.

`clean` refuses a run that has no verdict yet unless it is given one. The verdict is the price of
cleaning up.

`followup`, `check`, `apply` and `clean` change a run, so each holds the run's lock while it
works and refuses a run whose round is still running or that another of these commands is working
on. Wait for the round, or `stop RUN` first. `status`, `diff` and `list` never wait.

Whatever the verdict, `clean` first saves the whole change, uncommitted and untracked files
included, as `TREE.patch` in the run directory, proves on a scratch index that the patch rebuilds
the same tree, and records it as `kept` with `tree` and `patch` (null when nothing changed). If
the patch does not rebuild the tree, nothing is recorded or removed. Afterwards `diff RUN` prints
what was applied for a run that was applied, and the kept patch otherwise. A run cleaned before
this existed has neither and `diff` says so. When the checkout was already removed by hand, what
was committed on the run's branch is kept the same way before the branch is deleted. The patch is
written the same whatever the user's Git is configured to show or fix (colours, prefixes, lines of
context, whitespace), and `diff RUN` prints a kept patch byte for byte.

Two cases need more than that one patch. When the run's base is not the source repository's
commit (`--with-dirty` brought the source checkout's uncommitted state, setup changed files or
committed, or the run continues another), the base is a commit that exists only on the run's
branch, and `clean` deletes that branch. A run records the source repository's commit as
`source_sha` when it starts. `kept` then has `source_sha` too and, when the two differ in content,
`base_patch`: apply `base_patch` and then `patch` to `source_sha` to rebuild the change.

And a Git repository inside the worktree (a submodule, a clone, a `git init`) is, to the tree,
one entry naming a commit: no patch carries its files. `clean` therefore goes on only when every
such repository is one the run started with, at the same commit, and either not checked out or
holding exactly that commit and nothing else (no change, no untracked file, the same all the way
down). Otherwise it refuses, names the path and removes nothing. For a repository the change
itself made, move its files out or remove its `.git`. For one the run started with, save the work
inside it yourself and put it back as it was. Ignored files are in neither case kept, as anywhere
else in the worktree.

`clean RUN --unreviewed --note WHY` is for a run nobody will review. It records no verdict and
writes no routing-log line, so the run never counts for or against its engine. Before it removes
anything it saves the whole change, uncommitted and untracked files included, as `TREE.patch` in
the run directory and proves on a scratch index that the patch rebuilds the same tree. If it does
not, nothing is removed. Files Git ignores are not in the patch. The run gains `archived` with
`tree`, `patch` (null when nothing changed) and `note`, then `cleaned`. `diff RUN` prints the saved
patch afterwards. It refuses a run that already has a verdict, and `--verdict` or
`--fixed-by-orchestrator` beside it. The weekly review lists these runs apart from the ones still
waiting.

## Project profiles

Dispatch reads local JSON files from `AARON_DISPATCH_PROJECTS` or, by default,
`~/.config/aaron-skills/dispatch/projects/`. Treat profiles as trusted executable configuration.
For example, a file named `shop.json` could contain

```json
{
  "name": "shop",
  "match": {"remote": "example-org/shop", "path": "/work/shop"},
  "setup": "make deps",
  "test_needs": ["loopback"],
  "full_access": false,
  "checks": [{"name": "full", "command": "make check", "timeout": 1800}]
}
```

Only `name` and `match` are required. Supply one or both match keys. An origin URL containing
`remote` matches even in linked worktrees. An absolute `path` matches the repository root.
A malformed file or multiple matches stop creation. Use `--no-profile` to bypass loading.
`--setup`, `--test-needs` and `--full-access` take precedence over defaults. The record names
the chosen `profile`. A check needs a name, shell command and positive integer timeout in seconds.
A profile check with `"baseline": false` is not run before the agent starts and is still rerun by
`check RUN`: use it for a project gate too slow to run before every run.

## Brief and checks

`brief check` checks repository-relative backtick paths against HEAD, skipping globs and new paths.
It flags instructions to commit or push, credential shapes (kind and line only), and paths also
named by running briefs in the repository. With `--kind code` it warns if neither flags nor the
profile declare checks. Findings return 0 unless `--strict` requests 1. The original brief is
still stored verbatim when dispatched. Keep credentials out of briefs and command output.

Every run gets the same advisory scan against its base commit before launch. Findings are printed
to stderr as `warning:` lines and recorded as `preflight: {"warnings": [string, ...]}`. A brief
with nothing to report prints nothing and leaves no `preflight` key. Findings never prevent launch.

`run --check CMD` is repeatable. Profile checks come first. The first declaration of each command
wins. Flag commands use their command as the name and a timeout of 1800 seconds. The optional
`checks` array holds these declarations. After setup, each runs in the worktree outside the agent
sandbox unless `--no-baseline` was given. Commands can change that worktree. A baseline exit of
126 or 127 ends the run as `setup_failed` before the agent starts. Other failures and successes
are described in the preamble. A timeout counts as exit 124.

`check RUN` reruns the stored commands in that same worktree after a round, adding any `--cmd`
commands for this invocation only. It prints pass or fail and the change in exit code from the
baseline. It exits 0 for all passing, 1 for failures and 2 for no commands. Each result in
`baseline` contains `name`, `command`, integer `exit`, numeric `seconds` and a string `tail`
of the last 20 combined output lines. Each rerun appends an object to `check_runs` with start
timestamp `at` and a `results` array of the same shape.

`clean --verdict pass` warns if declared checks were never rerun after the latest round or the
last invocation had failures. It still cleans. Only runs with declarations add `checks=N/M` to
the routing log (passed declarations over total declarations at last rerun), or `checks=unrun`.

## Review and admission

`run --kind review --of RUN` takes the builder's repository and baseline commit, including its
setup baseline. Omit `--repo`, `--base` and `--with-dirty`. The new worktree receives the current
builder patch as uncommitted work visible in `git diff`. The preamble identifies the run, engine,
model and brief path. Changing content during the review fails that round. The reviewer records
`reviews_run` and the builder appends `{run, engine, model, vendor}` to `reviews` at creation.
The model in this link is the requested model and can be null. Adapters may override `vendor`.
The default is the adapter name, except for `claude` (anthropic) and `codex` (openai). Equal
vendors require `--same-vendor`.

Set `AARON_DISPATCH_MAX_UNREVIEWED=N` to refuse new runs when this orchestrator has more than
N runs with a worktree, no verdict and a latest round that ended over 24 hours ago. The message
lists up to five oldest runs. Review each with `clean RUN --verdict ... --note ...` or bypass
once with `--allow-unreviewed`. With the variable unset there is no count.

## Machine commands

The following commands print one JSON document to stdout.

- `status RUN --json` gives the record plus `contract_version` (2), `exit_code` (null while
  running), the latest round's `final_path` and `tree` (null after removal).
- `list --json` gives all runs as objects with `id`, `engine`, `status`, `kind`, `repo`, `started`,
  `ended` and `verdict`. Missing values are null.
- `diff RUN --json` needs the worktree and gives `id`, `tree`, `files` (path and Git status
  per file, renames shown as deletion and addition) and `patch_path` under the run directory.
- `run --json` gives `id` and `status` for a created or reused run. Other progress goes to stderr.

A temporary Git index captures tracked and non-ignored untracked files. The worktree's own index
and files stay untouched. `apply RUN --expect-tree HASH` compares before saving or applying a
patch. On mismatch it shows both hashes and refuses. On success the patch comes from the checked
tree. Omitting the flag retains the usual apply behavior.

`run --key KEY` stores a string `key`. Repeating it in the same state directory returns the
existing id, status and exit code (0 while running) without starting anything. Keyed creation
uses POSIX file locking. `stop RUN` asks the waiting dispatcher to terminate its own agent,
then kill it after a one-second grace period. The waiting command closes with `stopped`.
Stopping an inactive run reports its status and exits 1.

`run --clean-env` sets `clean_env: true` for the agent and its follow-ups. It conflicts with
full access and host test needs, including profile defaults. The agent inherits only `PATH`,
`HOME`, `LANG`, `LC_ALL`, `TERM`, `TMPDIR`, `USER`, `SHELL`, `AGENT_DISPATCH_*`,
`AARON_DISPATCH_*` and adapter environment additions. Setup and checks still run on the host.

## Exit codes

`run` and `followup` return the exit code of the last round started by the command. After an
automatic resume, `run --json` reports that round's status under the original run ID.

| Status | Exit code | Meaning |
| --- | --- | --- |
| `finished` | 0 | The engine exited cleanly and reported no error |
| `failed`, `setup_failed` | 1 | The engine or the setup command failed |
| `rate_limited`, `unavailable` | 75 | The engine cannot work right now. What the round did is kept: resume it later or hand it to another engine |
| `stopped` | 1 | A dispatcher stopped the agent on request |
| `timeout` | 124 | The round ran out of time; its session is kept for a follow-up |

A refused command returns a code other than 0, 75 and 124.

## Kinds and verdicts

A run has one kind: `code`, `review`, `research` or `draft`. The kind picks what the engine is
asked to return and what counts as a check.

A reviewed run has one verdict: `pass`, `rework`, `fail` or `unavailable`.

## The run directory

`<state>/runs/<run id>/`, where the run id is `YYYYMMDD-HHMMSS-<name>`.

| File | Holds |
| --- | --- |
| `meta.json` | The run record |
| `brief.md` | The brief exactly as the engine received it |
| `task.md` | The task alone, without the contract and the baseline: what a handoff passes on |
| `events.jsonl`, `stderr.log` | The engine's own output for the first round |
| `final.md` | The engine's final report, when it gave one |
| `followup-N.md`, `followup-N.events.jsonl`, `followup-N.final.md`, `followup-N.stderr.log` | The same for round N |
| `setup.log` | Output of the setup command, when one ran |
| `applied.patch` | The change as applied, once `apply` ran |

## The run record

`meta.json` is the machine interface. Text printed by the commands is for people and may change.

Every record has: `id`, `engine`, `model`, `effort`, `repo`, `worktree`, `branch`, `base_ref`,
`base_sha`, `with_dirty`, `sparse`, `network`, `started`, `status`, `pid`. `model` and `effort`
may be null: the engine then used its own default. A run also records `source_sha`, the source
repository's commit under its base, unless it reviews or continues a run from before that was
recorded.

Both versions also write `kind`, `why`, `orchestrator`, `full_access`, `test_needs`,
`test_environment` and `timeout_seconds` when the run starts.

When the first round ends it adds `ended`, `engine_exit`, `session`, `ran_with` (the model and
effort the round really ran with, and where each value came from) and `metrics`. `errors` lists
what the engine reported when it did not finish.

Each follow-up appends an object to `followups` with `n`, `started`, `ended`, `status`,
`engine_exit` and `errors`, and `resume: true` when it was started with `--resume`. A round whose
adapter read the engine's usage windows has `limits`: per window `used` (1.0 is all of it),
`resets_at` (epoch seconds) and `status` (`allowed` or `rejected`). A run started with `--continue`
has `continues_run`, and the run it took over lists it under `continued_by`. `status` at the top is always the latest round's status;
`engine_exit` at the top stays the first round's.

`apply` adds `applied` and `applied_to`. `clean` adds `verdict`, `note`, `reviewed_at`,
`metrics.delivery_seconds` and `cleaned`.

Timestamps are ISO 8601 with an offset.

Keys this page does not name are extensions. An engine may add them, for example for an account,
for token usage or for the machine's load, and a reader must ignore the ones it does not know.

`contract.py` checks records. `core` is what every record ever written satisfies.
`v1` and `v2` use the same required fields. Version 2 additions are optional and checked when
present. Version 1 records remain valid. `STATUS_EXIT_V2` and `exit_code_for` include stopped.
`STATUS_EXIT` retains the v1 enumeration.

## The routing log

`<state>/routing-log.md` gets one line per reviewed run:

```
YYYY-MM-DD | <orchestrator>→<engine> | <task or name> | <verdict> | <note> (<run id>) | <key=value, ...> | why: <why>
```

The measurements and the `why` part may be absent on old lines. `contract.routing_line_run`
returns the run id and verdict of a line, or nothing when the line is not such an entry.

## Checking

```bash
python3 packages/dispatch/contract.py check-runs ~/.agent-dispatch/runs --level core
```

```bash
python3 -m unittest discover -s packages/dispatch -p 'test_*.py'
python3 -m unittest discover -s packages/dispatch/tests -p 'test_*.py'
```

The first command runs the conformance tests against the engine in this repository;
`AARON_DISPATCH_BIN=/path/to/engine` holds another engine to the same contract. The second runs the
engine's own suite, with no plugin loaded.

The conformance tests drive the engine only through its commands, with a stand-in agent on `PATH`
and their own home, state directory and repository. They assert the points above: isolation from
the source checkout, the record at each step, one exit code per status, refusals that create
nothing, and one routing-log line per verdict.

## Remaining limitation

Dispatch does not provide a no-secrets sandbox. `--clean-env` limits environment variables only.
The agent's own sandbox decides which files it can read, including credentials in its home directory.

## Optional plans and decisions

Use a plan when the next piece needs an accepted result or a decision. Single runs keep their
existing interface. One plan is one local file under the dispatch state directory's `plans/`.
There is no service to start. The coordinator owns the next action.

```sh
agent-dispatch plan add album/index --title 'Index images'
agent-dispatch plan add album/layout --title 'Check the layout'
agent-dispatch plan ask album/cover --title 'Cover' --after index --after layout \
  --question 'Which image should open the album?' --suggestion 'The moon' --impact 'Sets the first spread'
agent-dispatch plan add album/proof --title 'Make the proof' --after cover
agent-dispatch plan show album
```

- Use a short unique plan name. Step names are local to that plan. Use lowercase letters, digits,
  underscores and hyphens. Each `--after` names a previously declared step. This rules out cycles.
- Add `--step album/index` to a normal `run` command. The dispatcher checks readiness under the
  same lock that guards idempotent starts. Two coordinators cannot start that step twice. Independent
  steps can run concurrently. A `--continue` handoff inherits the step. Only the latest attempt counts.
- A finished worker is waiting for review. Inspect the diff, run the declared checks after the last
  round, integrate the accepted work where needed, then `clean --verdict pass --note ...`. A plan
  requires a finished round and passing declared checks to accept a run. A verdict records judgment,
  it does not copy files into another checkout. Choose the right base or include reviewed dirty changes.
- A blocked attempt stays visible without asking the user. Resume or hand it off as usual. After
  closing an unsuccessful run, `plan retry album/index` makes it ready for a fresh attempt. If doing
  a ready step locally, record verification with `plan done album/layout 'Preview checked at both sizes'`.
  This cannot override a linked run or answer a question.
- Only an explicit, ready question appears in **Needs You**. Ask in the original conversation.
  After a reply, record it with `plan answer album/cover 'Use the moon'`. Read the answer in
  `plan show album` and include the relevant decision in the next brief. An answer does not grant
  permission to publish, deploy or spend. Never put credentials in a plan.
- `plan show` lists active plans. `plan show album --json` includes the history and local answers.
  Completed plans leave the monitor automatically. To retire abandoned work after settling its
  runs, use `plan close album`. This preserves the record and never approves any step.

When `clean`, `plan done` or `plan answer` reports newly ready work, the active coordinator should
start the eligible steps. The plan never executes queued commands or wakes a stopped coordinator.
If interrupted, inspect the plan and resume from the current state.
