#!/bin/bash
# Usage: lint.sh
# Lints the repository's Python as GitHub's checks do, and the same from a checkout on any Mac: ruff's check and
# format check over the whole repository, then pyrefly on it and on the recall skill, which has its own configuration.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ruff check .
ruff format --check .
pyrefly check
(cd .agents/skills/recall && pyrefly check)
(cd .config/biome && RAYON_NUM_THREADS=2 biome check --error-on-warnings ../opencode/plugins)
(cd .config/hex && RAYON_NUM_THREADS=2 biome check --config-path=../biome/biome.jsonc --error-on-warnings .)
(cd claude-plugins/sent-time && RAYON_NUM_THREADS=2 biome check --error-on-warnings .)
