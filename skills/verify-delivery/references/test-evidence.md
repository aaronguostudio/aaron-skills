# Prove a check can catch the intended fault

The agent prepares the examples, runs the checks, repairs gaps and summarizes
exceptions. The owner settles business decisions. Use the team's existing
tests, tools and review records. Scale the work to what a wrong result costs.

| Change | Useful evidence |
| --- | --- |
| Presentation or copy | Inspect the affected output. Skip mutation work when it would add no information. |
| Ordinary behavior | Run the project's checks and demonstrate a failure on the old code or one focused counterexample per distinct claim. |
| Shared state, retries, integrations | Independently derive the promised result, challenge omissions and unintended effects, and try an equivalent edit. Confirm actual state across the relevant boundary. |
| Money, access, deletion or irreversible effects | Also exercise the real adapter on authorized disposable data where possible. Escalate unresolved policy, missing integration evidence and consequential surprises. A local pass grants no release authority. |

## Every feature

Start with the smallest real user sequence. Apply symmetry, isolation and
mutation testing to each feature using the project harness or the helper below.
For a booking, allow the same start and end date and reject the reversed range.
Check that a separate owner's draft stays private. Introduce one realistic edit
at a time in a disposable copy. Run the same assertions against both versions.
If a meaningful fault survives, add a regression and rerun the original checks.

An applicable check without evidence is unverified. A check can be inapplicable
only for a reason grounded in the feature. For a pure scalar calculation, for
example, there may be no adjacent state. Keep the reason visible. A visual
feature can use a controlled broken rendering and an unchanged adjacent region.
Scale the scope to risk. Keep routine evidence with the project's checks.

## Preserve the independent check

1. Before reading the builder's solution when practical, take expected outcomes
   from accepted examples, decisions or invariants. Specify the affected record,
   its neighbor, and the effect on retry or failure when relevant. A second
   model can share the first model's misconception.
2. The reviewer keeps the acceptance examples, probe and pin apart from the
   builder's edits. Use an independent checkout, read-only review input or
   existing protected CI job when available. Review changes to those inputs
   separately. Keep the original failure and rerun against the final revision.
3. Prefer existing red/green evidence when the same assertion already failed
   for the intended reason. For an already green check, try a realistic
   fault in a disposable copy. Pick the fault before seeing the result. Check
   that an equivalent implementation still passes.
4. Where a project already uses StrykerJS or a similar tool, complement focused
   cases with mutations on changed, consequential code. Review surviving changes
   for actual behavioral differences. Turn useful findings into regression tests.
   Ignore equivalent behavior with a reason. Treat crashes, timeouts, skips
   and uncovered behavior separately. Never trade business checks for a higher
   mutation score.

## Run the optional local helper

Use [verify_checks.py](../scripts/verify_checks.py) with Python 3.11+ for a
small deterministic module. It can exercise any language with an installed
interpreter. The ordinary project suite still runs. For large applications,
native test environments and services, run equivalent controls in the existing
isolated test harness. No new framework is required.

The plan and probe are executable inputs. Inspect both and the module first.
Run only trusted local code. A temporary directory isolates files, **not**
network, user permissions or other side effects. Never point probes at live
services or use real secrets. The runner uses fresh temporary directories, a
limited environment and copies only listed regular files. Use portable
relative paths, no symlinks, and keep raw reports outside source control.

### Try it on a working example

From the full Aaron Skills bundle root, with Node 22+ and a POSIX shell, run
the following. The supplied [plan](../examples/fieldnote/plan.json) and
[probe](../examples/fieldnote/probe.mjs) use the synthetic equipment request
model. They exercise visibility, date equality, length, retry and history.
The last case changes the order of independent conditions.

```sh
skill="$PWD/skills/verify-delivery"
tool="$skill/scripts/verify_checks.py"
trial=$(mktemp -d)
cp examples/feature-blueprint/model.mjs "$skill/examples/fieldnote/"* "$trial/"
python3 "$tool" "$trial/plan.json" --root "$trial" --feature --fingerprint
```

After inspecting the inputs, retain the printed digest in the reviewer's
record. Supply that exact value on later runs. Do not recompute it automatically.

```sh
python3 "$tool" "$trial/plan.json" --root "$trial" --feature --pin "$REVIEWED_PIN" --brief
```

The example should show six caught faults, one stable control and no exceptions.
It tests a simulated in-memory model. A standalone skill can use the same plan
format directly with a project module and its own probe.

### Adapt it to a project

The agent authors a JSON plan and a small probe, outside the builder's editable
inputs when possible. Paths are relative to `--root` (default current directory).
For a software feature run with `--feature`. A plan with the following mapping
enables feature checks automatically. The flag also refuses a missing mapping.

```json
{"feature": {"symmetry": ["same-day", "backwards"], "isolation": "drafts"}}
```

Name two opposing fault cases and a separate neighbor check. Each must refer
to a fault with a distinct verdict. For an inapplicable dimension supply
`{"not_applicable": "specific reason"}` instead of that dimension's value.
The report retains the mapping and reasons even with `--brief`. Mutation
evidence always requires an actual fault. Verify the meaning of each example
independently. The runner can validate the mapping and signals only. Focused
non-feature experiments can still use just the four base keys.

- `risk` selects the minimum repetitions per baseline and case. Use `standard`
  (one), `high` (two) or `critical` (three). Increase with `--repeat` up to 20.
- `command` is an interpreter and a protected probe file, such as
  `["{python}", "probe.py"]` or `["node", "probe.mjs"]`. Use a trusted interpreter
  on PATH or an absolute interpreter path. No shell expansion.
- `files` lists the module, probe and needed local inputs. Include no credentials.
  The pin covers the plan and all non-target files. The full result also records
  the exact source hashes. Only production modules may be edit targets.
- `cases` gives each fault a unique `id`, a `claim` with its basis, target `file`,
  a unique UTF-8 `before` fragment, its `after` replacement, and distinct
  `pass` and `fail` lines. Use `"kind":"equivalent"` without signals for a
  harmless edit. Each case starts from the unchanged candidate.

Have the probe print exactly one verdict line on stdout for each distinct
signal pair on every run. Use exit 0 for all passing, 1 for assertion failures
and 2 for setup or unexpected errors. Send no diagnostics to stderr. A crash,
missing signal, unrelated failure, changing verdict, timeout (default 30 seconds
per process) or modified input cannot satisfy the expected failure. The helper
checks observed signals, not the correctness of the business rule. A pin detects
drift only when its original value and runner are independently controlled.

## Check work another agent returned

A worker's report is a claim. Rerun its checks yourself, outside the worker's
sandbox, on the exact tree you will accept, and compare with the result on the
unchanged code: a check that was already failing is not the worker's defect,
and a check that never ran proves nothing. For consequential state, access,
money or deletion, ask a reviewer from a different model family than the
builder, and keep a finding only when a command shows it.

Where the host has the optional Aaron Skills dispatch engine, it keeps this
evidence on the run's record:

```
aaron-dispatch check RUN                          # rerun the declared checks in the run's disposable worktree
aaron-dispatch run --kind review --of RUN --engine OTHER --brief FILE --why "..."
aaron-dispatch status RUN --json                  # the tree hash that was checked
aaron-dispatch apply RUN --expect-tree HASH       # accept exactly that tree
```

The helper below can run inside the same disposable worktree, so a mutation
never touches the source checkout. Without the engine, use a disposable copy
and record the commands and results in the existing handoff.

## Resolve the result

- Exit 0, `checked`. Report only the claims exercised and the tested environment.
- Exit 1, `gaps`. For `missed`, verify that the fault changes promised behavior.
  Reproduce the gap, add a behavior assertion to the owning suite and rerun.
  For `brittle`, establish equivalence first and replace implementation-specific
  expectations. When the probe itself needs repair, preserve the old result,
  review the new expectation and issue a new pin. Never silently bless the edit.
- Exit 2, `unverified`. Inspect the original baseline or infrastructure first.
  Diagnose with the trusted probe directly in isolation. Do not count a failed
  setup as a catch. A pin mismatch requires a comparison to the reviewed inputs.

For a genuine product failure, keep the acceptance check fixed while repairing
the implementation within scope. Repeat only as new evidence warrants. Rerun
the project suite and independent checks. Respect read-only tasks. Summarize
what the receiver can do, the faults caught, unresolved risks and the smallest
decision needed. Attach commands and evidence by reference. Use `--brief` for
exceptions or omit it for per-run details and timing. No automatic release.
