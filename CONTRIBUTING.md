# Contributing

Bug reports and feature requests are welcome in [GitHub Issues](https://github.com/nico97118/ha-tricount/issues). Submit code and documentation improvements through [pull requests](https://github.com/nico97118/ha-tricount/pulls).

When reporting a problem, include the Home Assistant version, integration version, steps to reproduce it, and relevant logs. Remove Tricount sharing links and API credentials from reports.

## Development setup

Use Python 3.14, as configured in GitHub Actions. Clone the repository and create a virtual environment.

```bash
git clone https://github.com/nico97118/ha-tricount.git
cd ha-tricount
python3.14 -m venv .venv
source .venv/bin/activate
```

Install the development tools, the minimum supported Home Assistant version from `hacs.json`, and the integration's dependencies from its manifest.

```bash
python - <<'PY'
import json
from pathlib import Path
import subprocess
import sys

manifest = json.loads(Path('custom_components/tricount/manifest.json').read_text())
minimum = json.loads(Path('hacs.json').read_text())['homeassistant']
subprocess.run(
    [sys.executable, '-m', 'pip', 'install', '-r', 'requirements-dev.txt',
     f'homeassistant=={minimum}', *manifest['requirements']],
    check=True,
)
PY
```

## Code and pull requests

- Use English for code, comments, and repository documentation.
- Keep the English and French translations in `custom_components/tricount/translations/` up to date when changing the interface.
- Use Ruff for linting and Black for formatting, following the configuration in `pyproject.toml`.
- Run the relevant tests and quality checks before submitting a pull request. See [Testing](TESTING.md) for the commands and CI coverage.

Use Conventional Commits for commit subjects and pull request titles. For example, `fix: correct a balance` and `feat: add a sensor`. Include `!` in the subject or a `BREAKING CHANGE:` footer for incompatible changes. Squash merges preserve the pull request title as the commit subject.

## Releases

Release Please prepares the release pull request, updates `CHANGELOG.md` and the Home Assistant integration manifest, and publishes a GitHub Release only when its merged commit has passed CI on `main`.

| Change | Before 1.0.0 | From 1.0.0 |
| --- | --- | --- |
| `fix` | Patch | Patch |
| `feat` | Minor | Minor |
| Breaking change | Minor | Major |

Use a `Release-As: 1.0.0` footer when explicitly promoting the project to its first stable version. Release Please owns the versions in `.release-please-manifest.json` and `custom_components/tricount/manifest.json`.
