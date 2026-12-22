#!/bin/bash
# Usage: linux-checks.sh
# Runs every check of a commit that needs no Mac: the quick checks, the tests in tests/ that run on Linux and the recall
# skill's tests. All of them run even after one fails, and each failure ends in an ::error:: line naming it, which GitHub
# shows on the run.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit
failed=0
if ! scripts/ci/quick-checks.sh; then
  echo "::error::Failed: scripts/ci/quick-checks.sh"
  failed=1
fi
scripts/ci/run-tests.sh || failed=1
if ! (cd .agents/skills/recall && PYTHONPATH=scripts python3 -m unittest discover tests); then
  echo "::error::Failed: the recall skill's tests"
  failed=1
fi
exit "$failed"
