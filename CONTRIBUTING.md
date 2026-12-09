# Contributing

Keep skill entry points concise and host-neutral. Document runtime prerequisites
explicitly and keep host-specific integrations optional in the capture contract.
Use public fixtures; never commit customer adapters, recordings, browser state,
credentials or generated evaluation logs. Review scope and permissions before
recording a real application.

## Development

Daily development and testing are local-first. See
[local development and release flow](docs/local-development.md) for website,
runtime, manual cloud checks and Git-only production delivery.

Requirements: the platform prerequisites in README.md and docs/installation.md. Install
source dependencies with `npm ci`, `npm ci --prefix packages/demo/capture`, and
`npm ci --prefix packages/demo/renderer`. Prepare a Demo installation as described
in docs/installation.md; use its Python virtual environment for Pillow tests.

Run `npm run check -- --python <installed-runtime>/current/.venv/bin/python3`.
On Windows, call `python scripts/check.py --python <release>/.venv/Scripts/python.exe`
instead; locate `<release>` through the runtime root’s `active.json`. POSIX uses
`current/.venv/bin/python3`. This is the shared local/CI quality command. After runtime or packaging changes,
export/install to a new directory outside Git, then run doctor and smoke. Inspect
the generated video and page. Report deterministic checks, browser tests, mocked
provider tests, model-routing evaluations, and visual acceptance separately.
Claim support only for platforms and agent hosts covered by the available evidence.
Run model evaluations explicitly and keep paid provider calls out of ordinary tests.

Both `ffmpeg` and `ffprobe` must launch from PATH before running the shared
source gate. Missing tools fail before recording; required media tests do not skip.

The on-demand/version-tag CI matrix covers macOS 15, Ubuntu 24.04 and Windows Server 2022 with Node 22
and Python 3.11. It checks the exported install, revision/media/clipboard flow,
headed synthetic sign-in and isolated recovery. `scripts/verify-windows.ps1`
provides an additional native Windows acceptance entry point with an explicit
workspace; run it under an ordinary user token. Runtime code must not depend on
Bash/WSL on Windows. Keep all lifecycle test paths under one disposable workspace
outside Git. Use independent Windows ACL assertions as well as POSIX mode checks.

## Changes and extensions

Keep one owning implementation per capability. Include a regression or public
fixture for behavior changes. The final renderer validates its own input; wrappers
must not be its only safety check. Python offline editing and JS rendering share
acceptance examples under evals/fixtures.

Update bundles/demo.json when adding runtime files. bundles/source.json lists
public source files, including tests and development configuration. A source
release must contain enough code to reproduce checks, not private history or logs.
Add new capabilities as packages and bundle declarations when there is an actual
use case; avoid prematurely generalizing the installer.

Generated WebP runtime assets need an explicit SHA-256 entry in
`bundles/source.json` under `reviewedBinaryAssets` after visual/privacy review.
Changed hashes, unregistered binaries and secret-bearing image metadata still
fail the public-source gate. Keep original generation files and QA runs outside
the checkout; include reusable delivery artwork only.

Submit a focused change with the problem, resulting behavior and relevant checks.
Follow SECURITY.md for sensitive findings. Keep publishing and customer delivery
out of tests; release actions require the maintainer's explicit authorization.

Commit email is the contributor's choice. GitHub-provided noreply addresses,
ordinary author addresses and GitHub-generated merge identities are accepted.
No history rewrite is needed to satisfy an email-domain rule.

PR, push and release checks scan every reachable blob, including merged and
deleted content, for private material. Gitleaks continues scanning history for
secrets. These content checks are independent of author/committer metadata.
