#!/usr/bin/env python3
"""Shared deterministic maintainer/CI gate. Never runs a model or voice provider."""
import argparse
import ast
import os
from pathlib import Path
import subprocess
import sys

from bundle import ROOT, metadata
from benchmark_privacy import check_repository
from release import public_files, scan_history, scan_public
from platform_tools import bun_binary, npm_command, check_media_tools
import shutil

PYTHON_SUITES = ('scripts', 'packages/demo/update/scripts', 'benchmarks/blog-v0', 'benchmarks',
                 'benchmarks/onboarding-v0', 'packages/feature-blueprint')
# The dispatch engine locks files with fcntl and stops agents by process group, so it and its suites
# are POSIX only. The gate runs on Windows too: there these suites would fail on import.
POSIX_SUITES = ('packages/dispatch', 'packages/dispatch/tests')


def suites(python, host=os.name):
    """The Python suites this host runs, in order."""
    folders = PYTHON_SUITES + (POSIX_SUITES if host == 'posix' else ())
    return [[python, '-m', 'unittest', 'discover', '-s', folder, '-p', 'test_*.py'] for folder in folders]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', default=sys.executable, help='Python with Pillow for page tests')
    parser.add_argument('--skip-browser', action='store_true', help='Quick iteration only; not the release gate')
    parser.add_argument('--public-history', action='store_true', help='Scan all reachable history for private content; commit email is unrestricted')
    args = parser.parse_args()
    check_media_tools()
    check_repository(ROOT)
    metadata()
    files = public_files()
    scan_public(files)
    if args.public_history:
        scan_history(ROOT)
    for relative, path in files.items():
        if path.suffix == '.py':
            ast.parse(path.read_text(encoding='utf-8'), filename=relative)
        elif path.suffix == '.mjs':
            subprocess.run(['node', '--check', str(path)], check=True)
    # Native Windows does not need Bash/WSL. CI parses PowerShell there;
    # validate the POSIX entry point on the POSIX matrix hosts.
    if os.name != 'nt':
        subprocess.run(['bash', '-n', 'scripts/setup.sh'], cwd=ROOT, check=True)
    commands = [
        ['node', 'node_modules/typescript/bin/tsc', '--noEmit'],
        npm_command({'npm': shutil.which('npm'), 'node': shutil.which('node')}, 'run', 'test:unit', '--prefix', 'packages/demo/capture'),
        [str(bun_binary(ROOT / 'packages/demo/renderer')), 'test', 'packages/demo/walkthrough'],
        *suites(args.python),
    ]
    if os.name != 'posix':
        print('SKIP the dispatch suites: the engine is POSIX only', flush=True)
    if not args.skip_browser:
        commands.append(npm_command({'npm': shutil.which('npm'), 'node': shutil.which('node')}, 'run', 'test:e2e', '--prefix', 'packages/demo/capture'))
    env = {**os.environ, 'AARON_DEMO_TEST_PYTHON': args.python}
    if not args.skip_browser:
        env['AARON_REQUIRE_BROWSER'] = '1'  # the monitor's page test may not skip here
    for command in commands:
        print('CHECK ' + ' '.join(command), flush=True)
        subprocess.run(command, cwd=ROOT, check=True, env=env)
    print('Deterministic checks passed. Installed smoke, host tasks and visual review are separate gates.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f'check: {error}')
