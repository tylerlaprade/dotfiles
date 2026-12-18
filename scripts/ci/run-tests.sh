#!/bin/bash
# Usage: run-tests.sh [--third-party]
# Runs every test in tests/ but those that drive a tool only a host outside GitHub serves, which Checks leaves out so a
# push's run needs nothing from such a host. With --third-party it runs only those, as Upstream does with each tool's
# latest release. push-tests.py, which runs them before a push, runs them here too, several at a time.
{
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit

third_party=(
  tests/probe_purge.py
)
case ${1:-} in
  "")
    want_third_party=0
    ;;
  --third-party)
    want_third_party=1
    ;;
  *)
    echo "Usage: run-tests.sh [--third-party]" >&2
    exit 2
    ;;
esac

tests=()
for test in tests/*.py tests/*.zsh; do
  is_third_party=0
  for name in "${third_party[@]}"; do
    [[ $test == "$name" ]] && is_third_party=1
  done
  [[ $is_third_party -eq $want_third_party ]] && tests+=("$test")
done

failed=$(scripts/push-tests.py --run dotfiles "$PWD" "${tests[@]}")
status=$?
[[ -z $failed ]] || echo "::error::Failed: ${failed//$'\n'/ }"
exit "$status"
}
