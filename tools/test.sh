#!/bin/sh
# Format, lint, types, and the tests at 100 % coverage (lines and branches).
set -eu
cd "$(dirname "$0")/.."
ruff format --check .
ruff check .
mypy
pytest --cov --cov-report=term-missing -p no:cacheprovider "$@"
