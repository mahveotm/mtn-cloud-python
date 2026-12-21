# Contributing to the MTN Cloud Python SDK

Contributions are welcome. Open an issue or submit a PR. Run the local checks
in a virtual environment from the repository root.

```bash
python -m pip install -e '.[dev,docs]' build twine
ruff check src tests scripts
ruff format src tests scripts --check
mypy src/mtn_cloud
python -m pytest --disable-socket
mkdocs build --strict
bash scripts/check-package.sh
```

The package check needs Bash, a clean `dist/` and full Git history with tags.
It builds both distributions, upgrades a temporary installation of the highest
reachable stable tag to the wheel, then compares the result with a clean
source install. It checks exported names, manager signatures, Pydantic fields
and a mocked inventory call. Review behavioral changes separately.
Dependency installation needs package registry access. No cloud credentials
are needed.

CI runs on pull requests, pushes to main and dev, and Mondays at 00:00 UTC.
Use the **Test / check** result for branch protection.

## Manual publishing for maintainers

The [Publish to PyPI workflow](https://github.com/mahveotm/mtn-cloud-python/actions/workflows/publish.yml)
runs CI on the selected commit and uploads the verified packages from that run.
Pushing a tag alone does not publish a package. You can start the workflow
manually or publish a GitHub release. Choose one route per version.

Run the commands below from the repository root with the
[GitHub CLI](https://cli.github.com/manual/gh_workflow_run) signed in to an
account with write access. Keep the PyPI and TestPyPI trusted publishing
environments separate.

### TestPyPI

In GitHub Actions, open **Publish to PyPI**, choose **Run workflow**, select
`main` and leave the target set to `testpypi`. You can also use the CLI.

```bash
gh workflow run publish.yml --ref main -f target=testpypi
```

### Production PyPI

Production requires a pushed tag named `v` followed by the exact package
version. From the intended release checkout, use Hatch to read the version.
Verify the signature, commit and version before dispatching the workflow.

```bash
git fetch origin --tags
tag="v$(hatch version)"
git verify-tag "$tag"
git log -1 --oneline "$tag"
git show "$tag:src/mtn_cloud/_version.py"
```

After confirming the tag points to the intended release, start the production
run in the same shell.

```bash
gh workflow run publish.yml --ref "$tag" -f target=pypi
```

If verification reports a ref mismatch, start a **new run** with the correct
ref. Rerunning the failed job keeps its original ref. Check the verification
and upload jobs in Actions, then confirm the version on
[TestPyPI](https://test.pypi.org/project/mtn-cloud/) or
[PyPI](https://pypi.org/project/mtn-cloud/).
