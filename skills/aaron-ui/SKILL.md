---
name: aaron-ui
description: Open the Aaron Skills dashboard, a local page over the runs handed to coding agents through the dispatch engine (which agent took what, pass and rework rates, each run's brief, diff and log, and answers to questions about the runs). Use when the user asks to open, show or check the dashboard, monitor or UI of their agent runs, or invokes aaron-ui.
---
# Aaron UI

The dashboard is a page served on this computer only. The `aaron-ui` command starts it when needed and prints its address. This skill is how to put it in front of the user.

## Open it

1. Run `aaron-ui --no-open`. It starts the dashboard if it is not running and prints the address, normally `http://127.0.0.1:4747/`.
2. Show that address to the user in the way your environment offers:
   - If you have a browser or preview pane the user can see, open the address there.
   - Otherwise run `aaron-ui`, which opens it in the user's default browser.
3. Tell the user in one line that it is open and give the address. Do not describe the page.

To open one view, name it: `aaron-ui insights` (or `live`, `flow`, `history`). The same views are at `?view=NAME` on the address.

If the command is missing, say so and stop: the dashboard is not installed on this computer. It ships with the dispatch engine as `packages/dispatch/bin/aaron-ui`; [the monitor guide](../../docs/dispatch-monitor.md) says how to link it.

## What it shows

- **Live**: the runs in the chosen range around the person who handed them out, and what is running now.
- **Flow**: projects to agents to outcomes.
- **History**: one dot per run, by day. A dot opens that run.
- **Insights**: findings counted from the records, and a box for questions.

A run opens with its story, brief, the agent's report, the diff when a patch was kept, and the log.

## When the user asks about their runs

Send them to the page, or read the records through it yourself and report what you find:

- `GET /api/runs` returns the runs of the last 30 days as JSON.
- `GET /api/run/<id>` returns one run's detail.

Count from these rather than reading numbers off a screenshot. State each number with what it counts.

## Limits

- The page reads the records and never changes them.
- A question typed into the Insights box sends a summary of the runs in range (counts, run titles, project folder names, review notes) to Claude through the user's signed-in `claude` command. No other record data leaves the computer. `aaron-ui stop`, then `aaron-ui --no-ask`, starts it with questions off.
- Never put the dashboard on a network address, a tunnel or a public host, and never paste its records into a shared page: they name the user's projects.
- `aaron-ui stop` stops it. `aaron-ui status` says whether it is running.
