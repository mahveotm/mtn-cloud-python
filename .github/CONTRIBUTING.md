# Contributing to the MTN Cloud Python SDK

Contributions are welcome. Open an issue or submit a PR. Run the local checks
in a virtual environment from the repository root.

```bash
python -m pip install -e '.[dev,docs,mos,crypto]' build twine
ruff check src tests scripts
ruff format src tests scripts --check
mypy src/mtn_cloud
python -m pytest --disable-socket --cov=mtn_cloud --cov-report=term --cov-report=html
mkdocs build --strict
bash scripts/check-package.sh
```

The Linux Python 3.12 job includes both optional extras and requires at least
90% statement and 80% branch coverage. Open `htmlcov/index.html` after the
local run to inspect missed branches. Other test jobs exercise the base install.

The package check needs Bash, a clean `dist/` and full Git history with tags.
It builds both distributions, upgrades a temporary installation of the highest
reachable stable tag to the wheel, then compares the result with a clean
source install. It checks exported names, manager signatures, Pydantic fields
and a mocked inventory call. Review behavioral changes separately.
Dependency installation needs package registry access. No cloud credentials
are needed.

CI runs on pull requests, pushes to main and dev, and Mondays at 00:00 UTC.
Use the **Test / check** result for branch protection.
