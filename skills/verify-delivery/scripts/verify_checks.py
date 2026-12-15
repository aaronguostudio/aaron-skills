"""Challenge a focused, trusted local test with one reversible change at a time.

Each process sees a new copy of explicitly listed inputs. This is NOT a sandbox.
Inspect the command and code before running. Keep the reviewer's pin separate.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import signal
import subprocess
import sys
import tempfile
import time


REPEATS = {'standard': 1, 'high': 2, 'critical': 3}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), 'duplicate JSON key')
    return data


def line(s):
    return isinstance(s, str) and s.strip() == s and bool(s) and len(s.splitlines()) == 1


def digest(value):
    return hashlib.sha256(value).hexdigest()


def snapshot(root, names):
    data = {}
    seen = set()
    for name in names:
        require(line(name) and '\\' not in name and not PureWindowsPath(name).drive
                and ':' not in name, 'expected a portable relative file name')
        path = root
        for part in name.split('/'):
            require(part not in ('', '.', '..', '.git') and not part.endswith(('.', ' ')),
                    'unsafe input path')
            path = path / part
            require(not path.is_symlink(), 'symlink inputs are not supported')
        require(path.is_file() and path.resolve().is_relative_to(root.resolve()), 'missing input file')
        require(name.casefold() not in seen, 'duplicate or ambiguous file')
        seen.add(name.casefold())
        data[name] = path.read_bytes()
    return data


def validate_feature(feature, cases):
    """Bind the two behavioral checks to distinct, executable fault observations."""
    require(isinstance(feature, dict) and set(feature) == {'symmetry', 'isolation'},
            'feature requires symmetry and isolation')
    faults = {c['id']: c['fail'] for c in cases if c.get('kind', 'fault') == 'fault'}
    used = set()
    for name in ('symmetry', 'isolation'):
        value = feature[name]
        if isinstance(value, dict):
            require(set(value) == {'not_applicable'} and line(value['not_applicable']),
                    f'feature.{name} needs a concrete reason if inapplicable')
            continue
        if name == 'symmetry':
            require(isinstance(value, list) and len(value) == 2,
                    'feature.symmetry needs two opposing fault ids')
            ids = value
        else:
            ids = [value]
        for key in ids:
            require(line(key) and key in faults, f'feature.{name} must reference a fault case')
            require(faults[key] not in used, 'feature checks need distinct verdicts')
            used.add(faults[key])


def prepare(plan, root, feature_required=False):
    keys = {'risk', 'command', 'files', 'cases'}
    require(isinstance(plan, dict) and set(plan) in (keys, keys | {'feature'}),
            'expected risk, command, files, cases and optional feature')
    require(not feature_required or 'feature' in plan,
            'feature evidence missing: supply symmetry and isolation in the plan')
    require(line(plan['risk']) and plan['risk'] in REPEATS, 'unknown risk level')
    for key in ('command', 'files', 'cases'):
        require(isinstance(plan[key], list) and plan[key], f'empty or invalid {key}')
    require(all(line(arg) for arg in plan['command']), 'command must be an argument array')
    files = snapshot(root, plan['files'])
    ids, edits, targets, signals = set(), set(), set(), {}
    for case in plan['cases']:
        require(isinstance(case, dict), 'invalid case')
        kind = case.get('kind', 'fault')
        require(kind in ('fault', 'equivalent'), 'unknown case kind')
        fields = {'id', 'claim', 'file', 'before', 'after'}
        if kind == 'fault':
            fields.update(('pass', 'fail'))
        require(set(case) - {'kind'} == fields and all(isinstance(v, str) for v in case.values()),
                'missing or unexpected case fields')
        key, name = case['id'], case['file']
        require(line(key) and line(case['claim']) and key not in ids, 'empty claim or invalid/duplicate id')
        ids.add(key)
        targets.add(name)
        before, after = case['before'].encode(), case['after'].encode()
        require(name in files and before and files[name].count(before) == 1,
                f'{key}: before must occur exactly once in a listed file')
        require(before != after, f'{key}: edit has no effect')
        edit = (name, digest(files[name].replace(before, after, 1)))
        require(edit not in edits, f'{key}: duplicate edit')
        edits.add(edit)
        if kind == 'fault':
            yes, no = case['pass'], case['fail']
            require(line(yes) and line(no) and yes != no, f'{key}: expected distinct signal lines')
            if yes not in signals:
                require(not {yes, no}.intersection(signals) and not {yes, no}.intersection(signals.values()),
                        f'{key}: ambiguous signal')
                signals[yes] = no
            require(signals[yes] == no, f'{key}: inconsistent signal pair')
    require(signals, 'at least one fault is required')
    if 'feature' in plan:
        validate_feature(plan['feature'], plan['cases'])
    require(len(plan['command']) == 2 and plan['command'][1] in files.keys() - targets
            and not plan['command'][1].startswith('-'),
            'command must name an interpreter and a protected probe file, never a mutation target')
    hashes = {path: digest(content) for path, content in files.items()}
    protected = {path: value for path, value in hashes.items() if path not in targets}
    pin = digest(json.dumps([plan, protected], sort_keys=True).encode())
    return files, signals, pin, hashes


def execute(command, files, timeout):
    with tempfile.TemporaryDirectory(prefix='verify-checks-') as tmp:
        root = Path(tmp)
        for name, data in files.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        # No shell interpolation. Do not forward project tokens or loader overrides.
        env = {k: os.environ[k] for k in ('PATH', 'SYSTEMROOT', 'WINDIR', 'LANG') if k in os.environ}
        env.update(HOME=tmp, USERPROFILE=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp, PYTHONDONTWRITEBYTECODE='1')
        argv = [sys.executable if arg == '{python}' else arg for arg in command]
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors, subprocess.Popen(
            argv, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=output,
            stderr=errors, start_new_session=os.name == 'posix'
        ) as proc:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == 'posix':
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()
                proc.wait()
                return None, [], 'timeout'
            try:
                if snapshot(root, files) != files:
                    return proc.returncode, [], 'input modified'
            except (OSError, ValueError):
                return proc.returncode, [], 'input removed or replaced'
            if errors.seek(0, os.SEEK_END):
                return proc.returncode, [], 'probe diagnostics on stderr'
            output.seek(0)
            data = output.read(1_048_577)
            if len(data) > 1_048_576:
                return proc.returncode, [], 'excessive output'
            return proc.returncode, data.decode('utf-8').splitlines(), ''


def evaluate(command, files, signals, case, timeout):
    code, lines, issue = execute(command, files, timeout)
    failed = []
    if not issue:
        for yes, no in signals.items():
            if lines.count(yes) + lines.count(no) != 1:
                issue = 'missing or conflicting verdict'
                break
            if no in lines:
                failed.append(no)
    good = code == 0 and not failed
    expected_failure = code == 1 and bool(failed)
    if issue or not (good or expected_failure):
        return 'inconclusive', issue or f'exit {code} inconsistent with verdicts'
    if case is None:
        return ('passed', '') if good else ('failed', ', '.join(failed))
    if case.get('kind') == 'equivalent':
        return ('stable', '') if good else ('brittle', ', '.join(failed))
    if good:
        return 'missed', 'behavior changed without an assertion failure'
    if case['fail'] not in failed:
        return 'inconclusive', 'only unrelated assertions failed'
    return 'caught', ', '.join(failed)


def run(args, report):
    root = args.root.resolve()
    raw = args.plan.read_bytes()
    plan = json.loads(raw, object_pairs_hook=unique)
    files, signals, pin, hashes = prepare(plan, root, args.feature)
    if args.fingerprint:
        print(pin)
        return 0
    require(args.pin == pin, 'pin mismatch: review changes to the plan and protected files before running')
    require(0 < args.timeout <= 600, 'timeout must be 1–600 seconds')
    repeat = max(args.repeat, REPEATS[plan['risk']])
    require(1 <= args.repeat <= 20, 'repeat must be 1–20')
    report.update(pin=pin, inputs=hashes, command=plan['command'], risk=plan['risk'],
                  repeat=repeat, cases=[], baseline=[])
    if 'feature' in plan:
        report['feature'] = plan['feature']
    for case in [None, *plan['cases']]:
        inputs = files.copy()
        if case:
            name = case['file']
            inputs[name] = files[name].replace(case['before'].encode(), case['after'].encode(), 1)
        runs = []
        for _ in range(repeat):
            start = time.monotonic()
            status, detail = evaluate(plan['command'], inputs, signals, case, args.timeout)
            runs.append(dict(status=status, detail=detail, ms=round((time.monotonic()-start)*1000)))
        if case is None:
            report['baseline'] = runs
            require(all(r['status'] == 'passed' for r in runs),
                    'baseline failed or unverified: fix the original run before judging faults')
        else:
            if any((r['status'], r['detail']) != (status, detail) for r in runs):
                status = 'inconclusive'
            report['cases'].append(dict(id=case['id'], claim=case['claim'], status=status, runs=runs))
    require(files == snapshot(root, files) and args.plan.read_bytes() == raw,
            'original inputs changed during the run, discard this evidence')
    issues = [r for r in report['cases'] if r['status'] not in ('caught', 'stable')]
    report['exceptions'] = [r['id'] for r in issues]
    report['counts'] = dict(Counter(r['status'] for r in report['cases']))
    if any(r['status'] == 'inconclusive' for r in issues):
        report['problem'] = 'unverified checks: resolve inconsistent runs or probe errors'
        return 2
    return int(bool(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--feature', action='store_true',
                        help='require symmetry and isolation evidence for a feature')
    parser.add_argument('--brief', action='store_true', help='show counts and exceptions only')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fingerprint', action='store_true', help='print a reviewer pin without executing')
    mode.add_argument('--pin', help='expected SHA-256 from a separately reviewed plan and probes')
    args = parser.parse_args()
    report = {}
    try:
        code = run(args, report)
    except (OSError, ValueError) as error:
        report['problem'] = str(error)
        code = 2
    if not args.fingerprint or code:
        report['status'] = ['checked', 'gaps', 'unverified'][code]
        if args.brief:
            report['attention'] = [
                {key: row[key] for key in ('id', 'claim', 'status')}
                for row in report.pop('cases', []) if row['status'] not in ('caught', 'stable')]
            for key in ('inputs', 'command', 'baseline', 'exceptions'):
                report.pop(key, None)
        print(json.dumps(report, ensure_ascii=True, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
