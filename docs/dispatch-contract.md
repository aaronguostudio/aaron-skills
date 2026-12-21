# Dispatch contract (version 1)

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
each coding agent it drives. A symlink to the launcher named `agent-dispatch` behaves the same, and
one named `run-retro` goes straight to the `retro` command.

Two engines are built in: `claude` (Claude Code) and `codex` (Codex CLI). Every other engine, and
anything that belongs to one person's machine or accounts, is a plugin: a Python file in a directory
named by `AARON_DISPATCH_PLUGINS` (separated like `PATH`), otherwise in
`~/.config/aaron-skills/dispatch/plugins`. With no plugin the engine works with the two built-in
engines, and asking for another names the engines there are and where plugins go. The interface is
described at the top of `packages/dispatch/aaron_dispatch/adapters/__init__.py`: an adapter class for
an engine, and functions for seven hook points.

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
4. `apply` applies the reviewed change to the source checkout. It never commits or pushes.
5. `clean` records a verdict and a note, appends one line to the routing log and removes the
   worktree and the branch. The run directory stays.

A run that was refused creates nothing: no run directory, no worktree, no branch.

## Commands

| Command | Does | Needs |
| --- | --- | --- |
| `run` | Start a run | `--engine`, `--kind`, `--brief FILE`, `--why TEXT`; optional `--repo`, `--name`, `--task`, `--base`, `--model`, `--effort`, `--timeout`, `--setup`, `--test-needs` |
| `followup RUN` | Another round in the same session | `--brief FILE` |
| `status RUN` | Print the run record as JSON, then a summary of the change | |
| `diff RUN` | Print the change as a patch | |
| `apply RUN` | Apply the change to the source checkout | optional `--to` |
| `clean RUN` | Record the verdict, log it, remove the worktree and branch | `--verdict`, `--note` the first time |
| `list` | List runs | |

`run` refuses to start without `--why` or `--kind`, and inside a process that is itself a
dispatched run (the engine sets `AGENT_DISPATCH_RUN` for the agent it starts), so a dispatched
agent never dispatches further.

`clean` refuses a run that has no verdict yet unless it is given one. The verdict is the price of
cleaning up.

## Exit codes

`run` and `followup` return the code for the status their round ended with.

| Status | Exit code | Meaning |
| --- | --- | --- |
| `finished` | 0 | The engine exited cleanly and reported no error |
| `failed`, `setup_failed` | 1 | The engine or the setup command failed |
| `rate_limited`, `unavailable` | 75 | The engine cannot work right now: do not retry it, use another |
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
| `events.jsonl`, `stderr.log` | The engine's own output for the first round |
| `final.md` | The engine's final report, when it gave one |
| `followup-N.md`, `followup-N.events.jsonl`, `followup-N.final.md`, `followup-N.stderr.log` | The same for round N |
| `setup.log` | Output of the setup command, when one ran |
| `applied.patch` | The change as applied, once `apply` ran |

## The run record

`meta.json` is the machine interface. Text printed by the commands is for people and may change.

Every record has: `id`, `engine`, `model`, `effort`, `repo`, `worktree`, `branch`, `base_ref`,
`base_sha`, `with_dirty`, `sparse`, `network`, `started`, `status`, `pid`. `model` and `effort`
may be null: the engine then used its own default.

A version 1 engine also writes `kind`, `why`, `orchestrator`, `full_access`, `test_needs`,
`test_environment` and `timeout_seconds` when the run starts.

When the first round ends it adds `ended`, `engine_exit`, `session`, `ran_with` (the model and
effort the round really ran with, and where each value came from) and `metrics`. `errors` lists
what the engine reported when it did not finish.

Each follow-up appends an object to `followups` with `n`, `started`, `ended`, `status`,
`engine_exit` and `errors`. `status` at the top is always the latest round's status;
`engine_exit` at the top stays the first round's.

`apply` adds `applied` and `applied_to`. `clean` adds `verdict`, `note`, `reviewed_at`,
`metrics.delivery_seconds` and `cleaned`.

Timestamps are ISO 8601 with an offset.

Keys this page does not name are extensions. An engine may add them, for example for an account,
for token usage or for the machine's load, and a reader must ignore the ones it does not know.

`contract.py` checks a record at two levels. `core` is what every record ever written satisfies.
`v1` is what an engine that claims this version writes today.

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

## Not in version 1

These are known needs of a product host and are not promised yet: machine-readable command
output, a `stop` command, `apply` bound to the reviewed tree, an idempotency key for `run`, and a
sandbox profile that carries no secrets by default.
