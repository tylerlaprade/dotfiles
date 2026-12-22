#!/bin/bash
# Usage: quick-checks.sh
# Runs the checks that take under a second on the whole checkout: lint, whether the generated hook blocks match their
# source, and whether each launch agent and daemon parses. push-tests.py runs it on the pushed commit before each push,
# and Checks of a commit runs it on GitHub.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit
failed=0
scripts/ci/lint.sh || failed=1
scripts/sync/global_hooks.py || failed=1
/opt/homebrew/bin/python3 -m unittest --quiet tests/launch_agents.py || failed=1
exit "$failed"
