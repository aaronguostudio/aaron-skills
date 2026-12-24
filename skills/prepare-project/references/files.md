# What each file holds

Every session loads `AGENTS.md`; the others are read when a task touches them. So `AGENTS.md` is short
and says when to open the rest. Write what is true of this project. Leave out anything an agent would do
anyway, anything the code already shows at a glance, and headings with nothing under them. Keep each of
the others under about 500 words.

## AGENTS.md

Aim for about 400 words of the project's own, links included. In this order:

- What the project is and who uses it, in two sentences.
- The commands that matter: run it, test it, check it before a change is done. Note what each needs
  (Docker, an account, a port) and which ones cost money or touch real data.
- The rules someone would break without knowing: boundaries between parts, things that look like
  mistakes and are deliberate, what must not be changed by hand. Give the reason in a few words, since
  a reason lets an agent judge a case the rule did not foresee.
- How a change reaches users: which branch, what deploys, what needs a person.
- One line per linked file: when to read it.

Claude Code reads `AGENTS.md` by itself when the repository has no `CLAUDE.md`. If there is a
`CLAUDE.md`, it must import the file with `@AGENTS.md`.

## docs/PRODUCT.md

What the product is for and how to choose when a request leaves room.

- Who it serves, in what situation, and what they come to get done.
- Three to six principles that settle a real choice. "Simple and intuitive" settles nothing. "The
  metronome works before any sign-in" does. Test each one: could a sensible team have decided the
  opposite?
- What it deliberately does not do.

## docs/DESIGN.md

How it should look and behave, for someone adding a screen.

- Where the tokens and shared components live, and that they come first.
- The choices that recur: density, type, colour, motion, the states every view needs, how errors speak.
- What it must not look like.

Point at the source of truth instead of copying values out of it; copies go stale. When the project
already has a design document that still matches the screens, link it from `AGENTS.md` and write no
second one. When it no longer matches, write a short one that says which older documents are history.

## docs/SECURITY.md

A threat model: what is worth protecting, from whom, and what is not a concern. Without one an agent
assumes the worst everywhere, or misses the one thing that matters.

- What is held that would hurt someone if it leaked or changed, and where it is.
- Who can reach what: visitor, signed-in user, administrator, service, agent. Name the check that
  enforces each boundary, with its file.
- What to guard against here, most likely first.
- What is accepted on purpose, and why. This part saves the most time. Take it from a decision the
  project has written down or built in, and tell the owner which ones you took from documents, since an
  agent may have written them. Anything else is an open question.
- Actions that need a person.

Describe where a secret is kept, never the secret. A weakness you find goes in the hand-over to the
owner, not in this file, until it is fixed. That includes an open question that would give it away.

In a public repository GitHub shows `docs/SECURITY.md` as the security policy unless a `SECURITY.md`
exists in the root or `.github`. Add that policy first, or name the file `docs/THREAT-MODEL.md` and link
it from `AGENTS.md`.
