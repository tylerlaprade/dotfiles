#!/bin/bash
# Usage: lint.sh
# Lints the repository's Python as Checks of a commit does, and the same from a checkout on any Mac: ruff's check and
# format check over the whole repository, then pyrefly on it and on the recall skill, which has its own configuration.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ruff check .
ruff format --check .
pyrefly check
(cd .agents/skills/recall && pyrefly check)
