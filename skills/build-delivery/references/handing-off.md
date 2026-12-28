# Handing part of a build to another agent

Use this when a piece of the build goes to another coding agent and you stay
responsible for the result. It applies to any way of handing off. Where the
host has the Aaron Skills dispatch engine (`aaron-dispatch`), the commands
below do the mechanical parts; without it, do the same steps by hand. The
engine is optional and Build does not depend on it.

Handing off moves the typing, never the standard. You choose the piece, state
what done means, and check the returned work as you would check your own.

## What to hand off

A piece fits when it is self-contained, its result is a diff or a file, and a
check outside the worker can show it right. Keep the pieces that need the
conversation, the owner's decisions or anything outward-facing.

## The brief

Rework after a handoff comes mostly from the brief, and rarely because a
section is missing. The usual causes are a statement about the code that is
false or stale, a brief that contradicts itself, a behavior or design decision
left open, and a check narrower than the project's real gate. So before sending:

- **Execute what the brief claims.** Open the paths it names. Run its
  verification command on the unchanged code and write the result into the
  brief: passing, or failing and why. A count, a file name or a convention
  quoted from memory is a premise to confirm.
- **Name the project's own gate**, not only the new test. The full check the
  project runs before merge belongs in the brief or in the project's profile.
- **Decide what a worker would otherwise have to guess.** For each behavior
  the user will see, say what happens. Where you do not know, say which choice
  is the worker's and which stops the work.
- **State each invariant as a case that fails on the unchanged code**, with
  one real user sequence. "A failed save keeps the step" beats "handle errors".
- **Say what to do on a conflict** between the brief and the code: continue
  with the smaller choice and report it, or stop. Most conflicts are small;
  a worker that stops on each one costs a round.
- **Read it once as the worker.** A write rule that excludes a file a later
  step needs, or two numbers that disagree, is found by reading, not by lint.

A brief needs no fixed headings. It needs the goal, the files or area, the
decisions, the invariants with their failing cases, what not to touch, the
checks with their expected result, and what the report must contain.

## With the dispatch engine

```
aaron-dispatch brief check --brief BRIEF --repo .   # paths that do not exist, a commit instruction,
                                                    # credential-shaped text, files another run holds
aaron-dispatch run --engine NAME --kind code --brief BRIEF --why "..." --check "CMD"
aaron-dispatch diff RUN                             # read the change against the brief
aaron-dispatch check RUN                            # rerun the declared checks outside the worker's sandbox
aaron-dispatch run --kind review --of RUN --engine OTHER ...   # optional: a reviewer from another vendor
aaron-dispatch apply RUN                            # or followup RUN with findings
aaron-dispatch clean RUN --verdict pass|rework|fail --note "..."
```

`run` works in a fresh worktree, so the source checkout is untouched until
`apply`. Each declared check runs once before the worker starts, and the
worker is told which checks were already failing. A project profile supplies
the setup command, the access the tests need and the project's required
checks, so they do not depend on the author's memory. The run record keeps the
brief, the baseline, every rerun and the verdict; that record is the evidence
for the handoff note. See the engine's contract for the record's fields.

When a worker hits a limit, check the final status of the command. A host
plugin can resume the session once within the same command. If it finished,
verify the combined result. Sending another resume would repeat the work.

For a run still interrupted, inspect `status` and `diff` before choosing a
recovery path. Exit 75 can mean a quota limit or an outage. Follow the host's
account and model policy. Use `followup RUN --resume` for the same session or
`run --continue RUN --engine OTHER --kind KIND --why TEXT` to hand off the
saved changes, brief and checks, even when the worker returned no session ID.
For a review, use the original builder with `--of` instead. Keep the original
worktree until you have verified the result.

## When the work returns

- Read the diff against the brief before reading the worker's report.
- Rerun the checks yourself, outside the worker's sandbox. A worker's "all
  tests pass" is a claim until you have run them.
- Apply the software-feature checks from Build (symmetry, isolation, mutation
  testing) to the returned work, or confirm the worker's evidence for them by
  rerunning one case.
- For consequential state, access, money or deletion, ask a reviewer from a
  different model family, and keep a finding only when a command shows it.
- Then apply, send findings back, or finish it yourself, whichever gives the
  result for less. Record the verdict either way: an unreviewed run teaches
  nothing and leaves its worktree behind.
- Tell the user who did what and what you verified yourself.
