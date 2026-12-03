#!/usr/bin/env bash
# Configure repository-local Git merge, clean, diff drivers and pre-commit hook for .ipynb files.
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

chmod +x scripts/ipynb_git_driver.py scripts/setup_git_notebook.sh .githooks/pre-commit

# Prefer .venv Python when present, falling back cleanly to system python3
DRIVER_PY='sh -c '\''if [ -x .venv/bin/python ]; then exec .venv/bin/python "$@"; else exec python3 "$@"; fi'\'' --'

git config merge.ipynb.name "Structural Jupyter Notebook 3-way merge driver"
git config merge.ipynb.driver "$DRIVER_PY scripts/ipynb_git_driver.py merge %O %A %B"

git config filter.ipynb-clean.clean "$DRIVER_PY scripts/ipynb_git_driver.py clean"
git config filter.ipynb-clean.smudge "cat"
git config filter.ipynb-clean.required true

git config diff.ipynb.textconv "$DRIVER_PY scripts/ipynb_git_driver.py diff"

git config core.hooksPath .githooks

echo "Configured Git structural .ipynb merge driver, clean filter, textconv diff, and .githooks/pre-commit."
