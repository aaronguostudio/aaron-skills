# Prepare

Prepare (`prepare-project`) gets a repository ready to work in and tells you what is
missing. It is not part of standard setup; copy the whole `skills/prepare-project`
folder into your agent's skills folder to use it. The tool needs Python 3.11 or later
and Git, and makes no network request.

| You are | Prepare |
| --- | --- |
| Starting a project | Writes its rule file, gives it one command that checks everything, and has that command run before every push |
| Working in one that is set up | Reports what is out of date in a second, then gets out of the way |
| Taking over someone else's, or asking what to improve | Reads and tries things in a copy. Reports at most five problems people can hit today, with evidence, then the mistakes no test would notice. Changes nothing until you pick |

## What it leaves in a project

| File | What it holds |
| --- | --- |
| `AGENTS.md` | What the project is, the commands that matter, the rules someone would break without knowing, and the rules you share between projects |
| `docs/PRODUCT.md` | Who it serves and the principles that settle a choice |
| `docs/DESIGN.md` | How it should look and behave, and where the source of truth is |
| `docs/SECURITY.md` | The threat model: what to protect, from whom, and what is accepted |
| `.githooks/pre-push` | The check, run before every push. Only when the project has no hooks or CI that do it |

The agent drafts them from the code and existing documents. Where only you can decide,
it writes `**Open:**` with the question and the default it would take. The three
documents exist only when there is something to put in them.

## The tool

```sh
tool=skills/prepare-project/scripts/prepare_project.py
python3 $tool check ~/work/site ~/work/app
python3 $tool sync ~/work/site
python3 $tool sync ~/work/site --write
```

`check` reads any number of projects and changes nothing. It reports a missing
`AGENTS.md`, shared rules that are behind or were edited, a `CLAUDE.md` that stops
Claude Code from reading `AGENTS.md`, links to missing files, scripts that no longer
exist, a project where nothing starts by itself when code changes, and a hook this
clone does not run. It exits with 1 when something needs fixing. It cannot judge
whether a written principle is still true, or whether a CI job really runs the tests.

`sync` updates the [shared rules](../skills/prepare-project/references/shared-rules.md)
between two markers in `AGENTS.md`. Without `--write` it only shows the change. It
never touches the text outside the markers, never replaces newer rules with older
ones, and refuses when someone edited the shared part. To use your own shared rules,
pass `--rules FILE`. Keep the first line `<!-- version: N -->` and raise N when you
change them.
