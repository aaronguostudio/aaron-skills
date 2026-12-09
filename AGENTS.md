# Contributor instructions

- Keep work local unless the user explicitly authorizes the current push, merge to
  `main`, deployment, or other publication action. Tests must never add a Git
  remote or push. Production deploys only the website artifact through Vercel's Git
  integration from committed `main`. Follow the [path-aware deployment policy](docs/local-development.md#cloud-work-by-exception)
  for shared cover inputs, build skips, and explicitly requested previews.
- Use the public blog, licensed open-source projects, or entirely synthetic benchmark
  fixtures. Leave private projects out of case preparation. Keep raw runs and
  evidence outside every Git checkout and user configuration out of source control.
  Follow the [benchmark policy](benchmarks/PRIVACY.md), including the pre-commit
  check `python3 scripts/benchmark_privacy.py --staged`.
- Document runtime prerequisites and keep host-specific integrations optional.
  Add Demo runtime files to [the bundle manifest](bundles/demo.json).
- Run checks locally after relevant edits. Use `npm run verify:website` for website
  changes and `npm run verify:runtime -- --python <python-with-Pillow>` for runtime
  changes through [scripts/check.py](scripts/check.py). For packaging or runtime
  changes, also run [installed smoke](docs/installation.md#isolated-setup) from a
  fresh export outside Git. Preserve automatic public-source and secret checks.
  The native three-OS CI matrix runs on version tags or manual dispatch. See the
  [contributor guide](CONTRIBUTING.md#development) for what each check supports.
