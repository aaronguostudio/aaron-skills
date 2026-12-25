#!/usr/bin/env python3
"""Decide whether a release's update assets may be attached: only when its tag passed Checks.

Prints `attach=yes` or `attach=no` for the workflow and the reason on stderr. Exits 1 when Checks
ended without passing, so the held-back update shows as a failed run and not as a quiet success.
"""
import argparse
import json
import re
import subprocess
import sys

DESCRIPTOR = 'aaron-skills-update.json'


def decide(tag, release, runs, without_checks=''):
    """(attach, stop, reason). `release` is None when there is none; `runs` are the Checks runs of the tag's commit."""
    if not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        return False, True, f'{tag} is not a version tag.'
    if release is None or release['draft'] or release['prerelease']:
        return False, False, f'{tag} has no published release yet. Publishing it starts this again.'
    if any(asset['name'] == DESCRIPTOR for asset in release['assets']):
        return False, False, f'{tag} already has its update assets.'
    if without_checks.strip():
        return True, False, f'Attaching {tag} without passed Checks, as asked: {without_checks.strip()}'
    # The same commit also has a run for main, which leaves out the three-system matrix.
    own = [run for run in runs if run['event'] == 'push' and run['head_branch'] == tag]
    if not own:
        return False, False, f'Checks has not started on {tag}. Its success starts this again.'
    last = max(own, key=lambda run: run['run_number'])
    if last['status'] != 'completed':
        return False, False, f'Checks is still running on {tag}. Its success starts this again.'
    if last['conclusion'] == 'success':
        return True, False, f'Checks passed on {tag}: {last["html_url"]}'
    return False, True, (f'Checks ended as {last["conclusion"]} on {tag}: {last["html_url"]} '
                         'No update goes out. Rerun the failed jobs, or run this workflow by hand with a reason.')


def api(path):
    result = subprocess.run(['gh', 'api', path], capture_output=True, text=True)
    if result.returncode:
        if 'HTTP 404' in result.stderr:
            return None
        raise SystemExit(f'update_gate: {result.stderr.strip()}')
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repo', required=True)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--without-checks', default='', metavar='REASON')
    args = parser.parse_args()
    commit = api(f'repos/{args.repo}/commits/{args.tag}')
    runs = api(f'repos/{args.repo}/actions/workflows/ci.yml/runs?head_sha={commit["sha"]}&per_page=100') if commit else None
    attach, stop, reason = decide(args.tag, api(f'repos/{args.repo}/releases/tags/{args.tag}'),
                                  runs['workflow_runs'] if runs else [], args.without_checks)
    print(reason, file=sys.stderr)
    print(f'attach={"yes" if attach else "no"}')
    return int(stop)


if __name__ == '__main__':
    sys.exit(main())
