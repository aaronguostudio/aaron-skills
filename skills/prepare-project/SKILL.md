---
name: prepare-project
description: Get a repository ready to work in, or check whether it is - its AGENTS.md and the documents it links to, one command that proves a change works, and something that runs it before every push. Use when starting a project, taking over someone else's, asked what in a project most needs improving, or keeping shared working rules current across projects. Not for clarifying a feature (feature-blueprint) or checking one change (verify-delivery).
---
# Prepare Project

A project is ready when someone new, a person or an agent, can find out what is true of it, prove with
one command that a change works, and cannot push a change that fails. Agents already know good practice;
what they lack is what this project's owner has decided.

- **A new project, or one with no `AGENTS.md`:** set it up.
- **One already set up:** run `scripts/prepare_project.py check PROJECT` (beside this file), fix what it
  reports and go on with the work you were asked for.
- **Someone else's project, or "what should we improve here":** check it. Change nothing until the owner
  picks what to fix.

## Set it up

1. **Look.** Make sure this is the current code; the default branch can be far behind the one that ships.
   Run `check`. Read the README, the manifest, CI, the documents and enough code to see how it really
   works. Where two disagree, believe the code, then the newer document, and tell the owner which are out
   of date.
2. **Draft** the files it needs, following [what each file holds](references/files.md): `AGENTS.md`
   always, the others only when they hold something a reader could not guess. Work inside a rule file
   that is already there.
3. **Never invent a decision.** Each line comes from the code, a document or the owner. General working
   habits belong in the shared rules, not here. Where only the owner can say, write `**Open:**`, the
   question and the default you would take.
4. **One command that checks everything, run before every push.** Use the command, hooks and CI the
   project has. Otherwise add the command the way the project runs its others, with at least one test of
   the main thing it does, and a `.githooks/pre-push` that runs it, or a quicker part of it when it takes
   over a minute. Give tests that start other programs a generous time limit, or a busy computer will
   refuse good pushes. If its tests call Git, start the hook with `unset $(git rev-parse --local-env-vars)`,
   since a push from a linked worktree points them at this repository. Prove that a good push goes out
   and a broken one does not.
5. **Add the shared rules** with `prepare_project.py sync PROJECT --write`, and run `check` until nothing
   is left to fix. It also tells whether this clone really runs the hook.
6. **Prove what you wrote.** Before running a command, see what it connects to: a default setting may
   point at a real database, a paid service or live analytics. Run what stays on this computer, with
   throwaway data, and list the rest as not run. Open the code behind each claim about how it behaves.
7. **Hand over** the files, at most three questions that matter most, each with your default, any
   weakness or stale document you found, and what you did not verify. Leave the change uncommitted unless
   asked.

## Check it

Read only. Try things in a copy, and write each finding to a file outside the project as soon as it is
confirmed, so a run cut short still leaves its findings.

1. Look it over as a careful user and owner would: which five things are most worth improving first? Run
   its checks, and find out what runs them when code changes.
2. Then find out whether its tests can fail. Take the code where a mistake costs the most: money, access,
   deletion, lost work. In a copy, make about ten realistic mistakes there, one at a time, and run only
   the tests that reach it. One that no test notices counts when a user or the owner would see the
   difference and nothing else stops it.
3. Report the problems people can hit today, at most five, the most important first: what goes wrong for
   whom, the file and line, how you know, the smallest fix. Below them, a line each: the mistakes no test
   notices, what runs the checks, and every other problem you confirmed, so that none is lost. No score.
   A choice the history or a document explains is a decision, not a problem, unless it leaves something
   unprotected.

## Keep projects current

- `check` takes any number of projects. It cannot tell whether a principle is still true.
- `sync` changes only the lines between its markers. The [shared rules](references/shared-rules.md) go
  into every project, so keep them few and true everywhere, and raise the version when they change.
- When an answer comes back to an open question, replace the question with the decision.
- When the same correction is made twice, prefer a type, a lint rule or a test whose message says the
  right way. Write a line only when nothing can enforce it, and delete the line once something does.
