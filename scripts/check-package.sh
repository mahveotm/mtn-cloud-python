#!/usr/bin/env bash
# Run at the repository root with build and twine installed. Never publishes.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$PWD
version=$(python -I -c 'import runpy; print(runpy.run_path("src/mtn_cloud/_version.py")["__version__"])')
ref=${GITHUB_REF:-}
if [[ ${GITHUB_EVENT_NAME:-} == release || $ref == refs/tags/* ]]; then
    if [[ $ref != "refs/tags/v$version" ]]; then
        printf '::error::Expected refs/tags/v%s for this package, got %s. Use the matching tag or start a manual run from main.\n' "$version" "${ref:-<unset>}" >&2
        exit 1
    fi
elif [[ ${PUBLISH_TARGET:-} == pypi && ( ${GITHUB_EVENT_NAME:-} != workflow_dispatch || $ref != refs/heads/main ) ]]; then
    printf '::error::Cannot publish %s to PyPI. Start a new run from main or v%s.\n' "${ref:-<unset>}" "$version" >&2
    exit 1
fi

# Exclude the release being built, even when a maintainer selects main after tagging.
exclude=""
if [[ ${PUBLISH_TARGET:-} == pypi || $ref == refs/tags/* ]]; then
    exclude="v$version"
fi
baseline=$(git tag --merged HEAD --sort=-version:refname |
    awk -v exclude="$exclude" '/^v[0-9]+\.[0-9]+\.[0-9]+$/ && $0 != exclude { print; exit }')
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
