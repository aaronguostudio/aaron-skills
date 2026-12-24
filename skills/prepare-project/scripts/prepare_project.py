#!/usr/bin/env python3
"""Check a project's set-up, and keep the shared rules in its AGENTS.md current.

    prepare_project.py check PROJECT... [--json]    report what is missing, out of date or untrue
    prepare_project.py sync PROJECT                 show what an update of the shared rules would change
    prepare_project.py sync PROJECT --write         save it

`check` only reads. `sync` writes one file, AGENTS.md, and only between its own two markers.
Exit status: 0 nothing to fix, 1 something to fix or refused, 2 the command could not run.
Python 3.11+ and Git, no other dependency, no network.
"""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote

RULES = Path(__file__).resolve().parent.parent / 'references' / 'shared-rules.md'
DOCS = {'PRODUCT.md': ('docs/PRODUCT.md', 'PRODUCT.md'),
        'DESIGN.md': ('docs/DESIGN.md', 'DESIGN.md'),
        # GitHub publishes SECURITY.md as a reporting policy, so a public project may name its threat model apart.
        'SECURITY.md': ('docs/THREAT-MODEL.md', 'docs/SECURITY.md', 'SECURITY.md')}
LONG = 1500
HOOKS = '.githooks'
TOOLS = {'husky': ('.husky/pre-push', '.husky/pre-commit'), 'lefthook': ('lefthook.yml', 'lefthook.yaml', '.lefthook.yml'),
         'pre-commit': ('.pre-commit-config.yaml',)}
CI = ('.gitlab-ci.yml', 'azure-pipelines.yml', 'bitbucket-pipelines.yml', '.circleci/config.yml', 'Jenkinsfile')

START = re.compile(r'<!-- shared-rules:start version=(\d+) sha=([0-9a-f]{12}) -->\n')
END = '<!-- shared-rules:end -->'
FENCE = re.compile(r'^(```|~~~).*?^\1[^\n]*$', re.M | re.S)
LINK = re.compile(r'\[[^\]\n]*\]\(<?([^)\s>]+)>?[^)\n]*\)')
COMMAND = re.compile(r'(?<![\w/.-])(npm|pnpm|yarn|bun)[ \t]+(run[ \t]+)?([A-Za-z][\w:./-]*)')
OPEN = re.compile(r'\*\*Open:\*\*')


class Refused(Exception):
    """The project is in a state this tool will not change."""


def read(path):
    return path.read_bytes().decode('utf-8')


def digest(body):
    """Identity of the rules by their words: a formatter that re-wraps them has not edited them."""
    return hashlib.sha256(' '.join(body.split()).encode('utf-8')).hexdigest()[:12]


def load_rules(path):
    text = read(path).replace('\r\n', '\n')
    head, _, body = text.partition('\n')
    version = re.fullmatch(r'<!-- version: (\d+) -->', head.strip())
    if not version or not body.strip():
        raise ValueError(f'{path}: the first line must be "<!-- version: N -->", with the rules after it')
    if 'shared-rules:' in body:
        raise ValueError(f'{path}: the rules cannot contain the shared-rules markers')
    return int(version[1]), body.strip()


def block(version, body):
    # The blank lines are what Markdown formatters would add; without them each commit would reformat this.
    return f'<!-- shared-rules:start version={version} sha={digest(body)} -->\n\n{body}\n\n{END}'


def find_shared(text):
    """(start, end, version, recorded digest, body) of the shared part, or None when there is none."""
    starts, ends = text.count('<!-- shared-rules:start'), text.count(END)
    if not starts and not ends:
        return None
    opened = START.search(text)
    closed = text.find(END)
    if starts != 1 or ends != 1 or not opened or closed < opened.end():
        raise Refused('the shared-rules markers in AGENTS.md are broken; restore one start and one end marker')
    return opened.start(), closed + len(END), int(opened[1]), opened[2], text[opened.end():closed]


def shared_state(text, version, body):
    try:
        found = find_shared(text)
    except Refused:
        return 'broken'
    if not found:
        return 'missing'
    _, _, have, recorded, current = found
    if digest(current) != recorded:
        return 'edited'
    if have > version:
        return 'newer'
    return 'current' if have == version and recorded == digest(body) else 'behind'


def updated(text, version, body, replace_edited=False):
    """AGENTS.md with the shared part brought up to date. Everything outside the markers stays as it is."""
    crlf = '\r\n' in text
    if crlf and '\n' in text.replace('\r\n', ''):
        raise Refused('AGENTS.md mixes Windows and Unix line endings; settle on one first')
    plain = text.replace('\r\n', '\n')
    found = find_shared(plain)
    if found:
        start, end, have, recorded, current = found
        if have > version:
            raise Refused(f'AGENTS.md has newer shared rules (version {have}) than this tool (version {version}); '
                          'update the tool instead')
        if digest(current) != recorded and not replace_edited:
            raise Refused('the shared part of AGENTS.md was edited in this project. Move what this project needs '
                          'outside the markers, then run again with --replace-edited')
        if have == version and digest(current) == recorded == digest(body):
            return text
        result = plain[:start] + block(version, body) + plain[end:]
    else:
        gap = '' if not plain or plain.endswith('\n\n') else '\n' if plain.endswith('\n') else '\n\n'
        result = plain + gap + block(version, body) + '\n'
    return result.replace('\n', '\r\n') if crlf else result


def rule_files(repo):
    """The rule files the project has, by the path a person would use for them."""
    names = ['AGENTS.md', *(name for places in DOCS.values() for name in places)]
    return {name: repo / name for name in names if (repo / name).is_file()}


def scripts_of(repo):
    """Every script name in the project's package.json files, or None when it has no package.json."""
    names, found = set(), False
    for pattern in ('package.json', '*/package.json', '*/*/package.json'):
        for path in repo.glob(pattern):
            if 'node_modules' in path.relative_to(repo).parts:
                continue
            try:
                names |= set(json.loads(read(path)).get('scripts') or {})
                found = True
            except (ValueError, AttributeError, OSError):
                continue
    return names if found else None


def dead_commands(text, scripts):
    code = [match[0] for match in FENCE.finditer(text)]
    code += re.findall(r'`([^`\n]+)`', FENCE.sub('', text))
    for match in COMMAND.finditer('\n'.join(code)):
        manager, run, name = match[1], bool(match[2]), match[3].rstrip('.:')
        if name == 'run' or '/' in name or '.' in name or name in scripts:
            continue
        # Without "run", only a name with a colon can be nothing but a script: `pnpm install` is not one.
        if run or (manager != 'npm' and ':' in name):
            yield f'{manager} {"run " if run else ""}{name}'


def dead_links(path, text):
    for target in LINK.findall(FENCE.sub('', text)):
        if re.match(r'[a-z][a-z0-9+.-]*:|#|/', target, re.I):
            continue
        if not (path.parent / unquote(target.split('#')[0].split('?')[0])).exists():
            yield target


def hides_agents(repo):
    """The CLAUDE.md that stops Claude Code from reading AGENTS.md, if there is one."""
    agents = (repo / 'AGENTS.md').resolve()
    present = [repo / name for name in ('CLAUDE.md', '.claude/CLAUDE.md') if (repo / name).is_file()]
    for path in present:
        if path.resolve() == agents:
            return None
        for target in re.findall(r'(?<![\w`])@([\w./~-]+)', FENCE.sub('', read(path))):
            if (path.parent / target).resolve() == agents:
                return None
    return present[0].relative_to(repo).as_posix() if present else None


def git(folder, *args):
    """What a Git command prints, or None when it fails or there is no Git."""
    try:
        done = subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True, encoding='utf-8')
    except FileNotFoundError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def top_of(repo):
    found = git(repo, 'rev-parse', '--show-toplevel')
    return Path(found).resolve() if found else None


def live_hooks(top):
    """The folder Git takes this clone's hooks from, and the hooks in it that Git would run."""
    folder = top / git(top, 'rev-parse', '--git-path', 'hooks')
    return folder.resolve(), sorted(path.name for path in folder.glob('*')
                                    if '.' not in path.name and path.is_file() and os.access(path, os.X_OK))


def hook_tool(top):
    return next((tool for tool, places in TOOLS.items() if any((top / place).is_file() for place in places)), None)


def starts_on_change(workflow):
    """Whether a push to a branch or a pull request starts this GitHub workflow. A tag, a clock or a person does not count."""
    found = re.search(r'''^(?:on|'on'|"on"):(.*(?:\n(?:[ \t-].*|[ \t]*))*)''', re.sub(r'(^|\s)#.*', '', workflow), re.M)
    events = found[1] if found else ''
    if re.search(r'\b(pull_request|pull_request_target|merge_group)\b', events):
        return True
    push = re.search(r'^([ \t]+)push:(.*(?:\n(?:\1[ \t]+.*|[ \t]*))*)', events, re.M)
    if push:
        return 'tags' not in push[2] or 'branches' in push[2]
    return bool(re.search(r'\bpush\b', events))


def automatic(top, in_git):
    """What runs checks without anyone asking, by the evidence in the repository and in this clone."""
    found = [f'{name} hook' for name in (live_hooks(top)[1] if in_git else ()) if name in ('pre-commit', 'pre-push')]
    if tool := hook_tool(top):
        found.append(tool)
    found += [f'CI ({path.name})' for path in sorted(top.glob('.github/workflows/*.y*ml')) if starts_on_change(read(path))]
    return found + [f'CI ({name})' for name in CI if (top / name).is_file()]


def check(repo, version, body):
    findings = []

    def add(kind, file, about, message, fix=True):
        findings.append({'id': kind, 'file': file, 'about': about, 'message': message, 'fix': fix})

    files = rule_files(repo)
    scripts = scripts_of(repo)
    waiting = 0
    if 'AGENTS.md' not in files:
        add('agents-missing', 'AGENTS.md', '', 'There is no AGENTS.md. Set the project up with the prepare-project skill.')
    else:
        text = read(files['AGENTS.md']).replace('\r\n', '\n')
        state = shared_state(text, version, body)
        if state in ('missing', 'behind'):
            add(f'shared-{state}', 'AGENTS.md', '', f'The shared rules are {state}. Run sync, read the change, then sync --write.')
        elif state == 'edited':
            add('shared-edited', 'AGENTS.md', '', 'The shared rules were edited here. Move what this project needs outside '
                'the markers, then run sync --write --replace-edited.')
        elif state == 'broken':
            add('shared-broken', 'AGENTS.md', '', 'The shared-rules markers are broken. Restore one start and one end marker.')
        elif state == 'newer':
            add('shared-newer', 'AGENTS.md', '', 'The shared rules are newer than this tool. Update the tool.', fix=False)
        words = len(text.split())
        if words > LONG:
            add('agents-long', 'AGENTS.md', f'{words} words', f'Every session loads all of it. Over {LONG} words, move '
                'what only some tasks need into a linked file.', fix=False)
        hidden = hides_agents(repo)
        if hidden and 'AGENTS.md' in read(repo / hidden):
            add('claude-names-agents', hidden, '', 'Claude Code loads this file and not AGENTS.md; the text only asks it '
                'to open AGENTS.md. Write @AGENTS.md on its own line to load it every time.', fix=False)
        elif hidden:
            add('claude-hides-agents', hidden, '', 'Claude Code reads this file instead of AGENTS.md. Import AGENTS.md '
                'from it, or move its rules into AGENTS.md and delete it.')
    for name, path in files.items():
        text = read(path).replace('\r\n', '\n')
        waiting += len(OPEN.findall(FENCE.sub('', text)))
        for target in sorted(set(dead_links(path, text))):
            add('dead-link', name, target, 'This link points at a file that is not there.')
        for command in sorted(set(dead_commands(text, scripts))) if scripts is not None else ():
            add('dead-command', name, command, 'No package.json in the project has this script.')
    docs = {doc: next((name for name in places if name in files), None) for doc, places in DOCS.items()}
    top = top_of(repo)
    runs = automatic(top or repo, bool(top))
    ours = (top or repo) / HOOKS / 'pre-push'
    folder, names = live_hooks(top) if top else (None, [])
    elsewhere = folder != ours.parent.resolve()
    switch = [f'git config core.hooksPath {HOOKS}'] * elsewhere + [f'chmod +x {HOOKS}/pre-push'] * (not os.access(ours, os.X_OK))
    if top and ours.is_file() and switch:
        lost = f"First bring over the hooks that would stop: {', '.join(names)} in {folder}. " if elsewhere and names else ''
        add('hook-off', f'{HOOKS}/pre-push', '', f"This clone does not run it. {lost}Switch it on with: {' && '.join(switch)}")
    elif not runs:
        add('nothing-automatic', 'the project', '', 'Nothing runs its checks by itself: no hook, and no CI on a push or a pull '
            f'request. Give it one command that checks everything, and a {HOOKS}/pre-push that runs it.')
    return {'project': str(repo), 'docs': docs, 'automatic': runs, 'open': waiting, 'findings': findings}


def show(report):
    todo = sum(item['fix'] for item in report['findings'])
    print(f"{report['project']}: {f'{todo} to fix' if todo else 'nothing to fix'}")
    for item in report['findings']:
        about = f" ({item['about']})" if item['about'] else ''
        print(f"  {'FIX ' if item['fix'] else 'note'} {item['file']}{about}: {item['message']}")
    absent = [doc for doc, name in report['docs'].items() if not name]
    if absent:
        print(f"  note not found: {', '.join(absent)}. Fine if AGENTS.md links to where the project keeps it")
    if report['automatic']:
        print(f"  note runs by itself: {', '.join(report['automatic'])}")
    if report['open']:
        print(f"  note {report['open']} open question(s) wait for the owner")


def save(path, text):
    handle, name = tempfile.mkstemp(dir=path.parent, prefix='.prepare-')
    try:
        with os.fdopen(handle, 'wb') as out:
            out.write(text.encode('utf-8'))
        os.chmod(name, path.stat().st_mode & 0o777)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def sync(repo, version, body, write, replace_edited):
    path = repo / 'AGENTS.md'
    if not path.is_file():
        raise Refused('there is no AGENTS.md. Set the project up with the prepare-project skill first')
    target = path.resolve()
    if not target.is_relative_to(repo):
        raise Refused('AGENTS.md is a link to a file outside the project')
    before = read(target)
    after = updated(before, version, body, replace_edited)
    if after == before:
        print(f'{repo}: the shared rules are up to date (version {version})')
        return
    if write:
        save(target, after)
        print(f'{repo}: saved the shared rules (version {version}) in AGENTS.md')
        return
    sys.stdout.writelines(difflib.unified_diff(
        before.replace('\r\n', '\n').splitlines(True), after.replace('\r\n', '\n').splitlines(True),
        'AGENTS.md', 'AGENTS.md (updated)'))
    print(f'{repo}: not saved; run again with --write to save')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('check', help='report what is missing, out of date or untrue; changes nothing')
    one.add_argument('projects', nargs='+', type=Path)
    one.add_argument('--json', action='store_true')
    two = commands.add_parser('sync', help='bring the shared part of AGENTS.md up to date')
    two.add_argument('project', type=Path)
    two.add_argument('--write', action='store_true', help='save the change instead of only showing it')
    two.add_argument('--replace-edited', action='store_true', help='replace a shared part that was edited here')
    for command in (one, two):
        command.add_argument('--rules', type=Path, default=RULES, help='another shared-rules file')
    args = parser.parse_args()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    repos = [path.resolve() for path in (args.projects if args.command == 'check' else [args.project])]
    for repo in repos:
        if not repo.is_dir():
            raise ValueError(f'{repo} is not a folder')
    version, body = load_rules(args.rules)
    if args.command == 'sync':
        sync(repos[0], version, body, args.write, args.replace_edited)
        return 0
    reports = [check(repo, version, body) for repo in repos]
    if args.json:
        print(json.dumps({'rules_version': version, 'projects': reports}, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            show(report)
    return int(any(item['fix'] for report in reports for item in report['findings']))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Refused as error:
        print(f'prepare_project: {error}', file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError) as error:
        print(f'prepare_project: {error}', file=sys.stderr)
        sys.exit(2)
