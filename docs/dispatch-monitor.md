# Dispatch monitor

The monitor is a local page over the run records the [dispatch engine](dispatch-contract.md) keeps.
It shows which agent took which piece of work, how each run ended, and where the time went, and it
opens any run down to its brief, report, diff and log. It reads the records and never changes them.

It is part of `packages/dispatch` and, like the engine, needs Python 3.11 or later on macOS or
Linux and nothing outside the standard library.

## Open it

```bash
packages/dispatch/bin/aaron-ui
```

The command starts the server on `http://127.0.0.1:4747/` if it is not running, then opens the page
in your browser. Link it into a directory on your `PATH` to call it as `aaron-ui`:

```bash
ln -s "$PWD/packages/dispatch/bin/aaron-ui" ~/.local/bin/aaron-ui
```

| Command | What it does |
| --- | --- |
| `aaron-ui` | Start it if needed and open the page |
| `aaron-ui live`, `flow`, `history`, `insights` | Open one view |
| `aaron-ui --no-open` | Start it if needed and print the address |
| `aaron-ui status` | Say whether it is running, and which records it reads |
| `aaron-ui stop` | Stop it |

`--port N` picks another port (`AARON_UI_PORT` sets the default). `--home DIR` reads another state
directory; without it the monitor reads the one the engine uses. Options apply when the command
starts the server, so stop it first to change them. The server's output goes to
`~/.local/state/aaron-skills/ui/monitor.log`.

Agents open it through the [`aaron-ui` skill](../skills/aaron-ui/SKILL.md).

## The four views

- **Live** draws the runs of the chosen range around the person who handed them out. Runs in
  progress pulse.
- **Flow** follows the work from projects to agents to outcomes.
- **History** is one dot per run, one column per day.
- **Insights** states what the records show, such as how much of the time finished work waited for
  review, and takes questions. Time a returned round sat before the next one was sent counts as waiting,
  not as the agent's work.

Every number on the page is counted from the records. Pass rates are over the runs that have a
verdict, and a run with no verdict says why: not reviewed yet, out of quota, timed out.

## What leaves the computer

The server listens on `127.0.0.1` only and refuses requests whose `Host` is not its own.

- **Records:** nothing is sent anywhere while you look at the page. What looks like a key, a token or
  a password is replaced before the page receives it, in titles, briefs, notes, patches and logs. It
  goes by common shapes, so a secret with no known prefix and no name beside it still shows.
- **Questions:** when you ask one on the Insights view, a summary of the runs in the chosen range
  goes to Claude through the `claude` command you are signed in to: counts, run titles, project
  folder names and review notes. The call runs with no tools, and API keys in the environment are
  not passed on, so it uses your plan. `--no-ask` switches questions off; without the `claude`
  command they are off already.
- **Nothing else:** the page asks no other host for anything, so it works with no network. Its
  typefaces ship with the monitor, and the server tells the browser to load from this server only.

An answer may cite only runs in the range, and each number in it must stand in the summary that was
sent. A number that does not is flagged under the answer. The check is literal: it cannot tell a
right number attached to the wrong thing, and it does not read numbers written as words.

## Typefaces

Bricolage Grotesque, Instrument Sans, Instrument Serif and Sora are served from
`packages/dispatch/aaron_dispatch/monitor/fonts/`, in their Latin and Latin Extended subsets. Each
is under the SIL Open Font License 1.1; its licence text is beside the files. Other scripts fall
back to the system's typefaces.

## Checks

```bash
python3 -m unittest discover -s packages/dispatch/tests -p 'test_monitor*.py'
```

The suite builds made-up records in a temporary folder and holds the server, the page's own logic
(run in node) and the `aaron-ui` command to them. It also opens the served page in Chromium, which
needs `npm ci --prefix packages/demo/capture` and Playwright's Chromium; without them that part is
skipped, except in `scripts/check.py`, where it must run. To hold the monitor to your own records, run
`python3 packages/dispatch/tests/monitor_checks.py --records`: it recounts them independently and
compares the result with what the server returns and the page prints.

## Plans and Needs You

Open **Plans** in the header, or use `?plans=1` on the local monitor URL. Each active plan shows
progress, prerequisites and the state of each step, independently of the selected chart range.
Open a linked run for evidence when it is in the monitor's 30-day records.

Only explicit decisions whose prerequisites have passed light up **Needs You**. Reply in the
original conversation. The coordinator records the answer and starts eligible work using the
[plan commands](dispatch-contract.md#optional-plans-and-decisions). Ready means eligible, not
started. A blocked run is for the coordinator to recover. The monitor reads the same local files
on its usual refresh and never answers or starts work. Decision answers and local verification
notes stay out of the plan data served to the browser.
