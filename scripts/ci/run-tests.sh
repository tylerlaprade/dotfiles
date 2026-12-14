#!/bin/bash
# Usage: run-tests.sh [--third-party]
# Runs every test in tests/ but those that drive a tool only a host outside GitHub serves, which Checks leaves out so a
# push's run needs nothing from such a host. With --third-party it runs only those, as Upstream does with each tool's
# latest release.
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

failed=()
for test in tests/*.py tests/*.zsh; do
  is_third_party=0
  for name in "${third_party[@]}"; do
    [[ $test == "$name" ]] && is_third_party=1
  done
  [[ $is_third_party -eq $want_third_party ]] || continue
  echo "::group::$test"
  case $test in
    *.py)
      /opt/homebrew/bin/python3 -m unittest "$test" || failed+=("$test")
      ;;
    *.zsh)
      zsh "$test" || failed+=("$test")
      ;;
    *)
      echo "run-tests.sh has no runner for $test" >&2
      failed+=("$test")
      ;;
  esac
  echo "::endgroup::"
done

if [[ ${#failed[@]} -gt 0 ]]; then
  echo "::error::Failed: ${failed[*]}"
  exit 1
fi
exit
}
