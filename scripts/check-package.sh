#!/usr/bin/env bash
# Run at the repository root with build and twine installed. Never publishes.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$PWD
version=$(python -I -c 'import runpy; print(runpy.run_path("src/mtn_cloud/_version.py")["__version__"])')
if [[ ${GITHUB_EVENT_NAME:-} == release || ${PUBLISH_TARGET:-} == pypi || ${GITHUB_REF:-} == refs/tags/* ]]; then
    if [[ ${GITHUB_REF:-} != "refs/tags/v$version" ]]; then
        {
            printf 'Selected Git ref is %s. Package version is %s.\n' "${GITHUB_REF:-<unset>}" "$version"
            if [[ ${GITHUB_ACTIONS:-} == true ]]; then
                printf '::error title=Package version and Git ref mismatch::'
            fi
            printf 'PyPI and tag builds require refs/tags/v%s. Start a new run on that tag or use TestPyPI from main.\n' "$version"
            if [[ ${PUBLISH_TARGET:-} == pypi || ${GITHUB_EVENT_NAME:-} == release ]]; then
                printf 'For PyPI, confirm that tag v%s points to the intended commit, then run\n' "$version"
                printf '  gh workflow run publish.yml --ref v%s -f target=pypi\n' "$version"
            fi
            printf 'For TestPyPI, run\n  gh workflow run publish.yml --ref main -f target=testpypi\n'
        } >&2
        exit 1
    fi
fi

baseline=$(git tag --merged HEAD --sort=-version:refname |
    awk '/^v[0-9]+\.[0-9]+\.[0-9]+$/ && "refs/tags/" $0 != ENVIRON["GITHUB_REF"] { print; exit }')
[[ -n "$baseline" ]] || { echo "Fetch stable tags and history before checking compatibility" >&2; exit 1; }
echo "Checking $baseline -> $version"
mkdir "$work/base"
git archive "refs/tags/$baseline" | tar -x -C "$work/base"

# Build the wheel from the sdist. Refuse to mix this run with old distributions.
if [[ -d dist && -n $(ls -A dist) ]]; then
    echo "Use a clean dist/ directory" >&2
    exit 1
fi
python -m build
python -m twine check --strict dist/*
files=(dist/*)
[[ ${#files[@]} == 2 && -f dist/mtn_cloud-"$version"-py3-none-any.whl && -f dist/mtn_cloud-"$version".tar.gz ]] ||
    { echo "Unexpected distribution names or versions" >&2; exit 1; }

# Use a real upgrade and a separate clean source install, both outside the checkout.
cd "$work"
python -m venv upgrade
upgrade/bin/python -m pip install -q ./base
upgrade/bin/python -I "$root/scripts/check-sdk.py" > baseline.json
upgrade/bin/python -m pip install -q --force-reinstall "$root"/dist/*.whl
upgrade/bin/python -m pip check
upgrade/bin/python -I "$root/scripts/check-sdk.py" "$version" baseline.json > wheel.json
python -m venv source
source/bin/python -m pip install -q "$root"/dist/*.tar.gz
source/bin/python -m pip check
source/bin/python -I "$root/scripts/check-sdk.py" "$version" > source.json
cmp wheel.json source.json
