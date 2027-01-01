#!/bin/bash
# Usage: run-tests.sh [--third-party | --needs-mac | TEST...]
# Runs every test in tests/ this machine can: all of them on a Mac, and on Linux those outside needs_mac, so a new test
# that only works on a Mac fails there until it is listed. It leaves out the tests that drive a tool only a host outside
# GitHub serves, so no check of a commit needs anything from such a host. With --third-party it runs only those, as
# Upstream does with each tool's latest release. With --needs-mac it prints the listed Mac tests and runs nothing.
# push-tests.py, which runs them before a push, runs them here too, several at a time.
{
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit

third_party=(
  tests/probe_purge.py
)
needs_mac=(
  tests/agent_history_backup.py
  tests/agent_ledger.py
  tests/agent_session.py
  tests/agent_trailers.py
  tests/background_helpers.py
  tests/command-rules.zsh
  tests/commit-own.zsh
  tests/full_screen.py
  tests/git-signing-guard.zsh
  tests/heavy-guard.zsh
  tests/heavy.py
  tests/install-guard.zsh
  tests/kid_lock.py
  tests/kid_trackpad.py
  tests/mac_to_mac.py
  tests/needs_you.py
  tests/one_run_at_a_time.py
  tests/probe_purge_plan.py
  tests/push_tests.py
  tests/repo_snapshot.py
  tests/restart_changed_agents.py
  tests/resume_schedule.py
  tests/share_file.py
  tests/simulator_hold.py
  tests/spawn_session.py
  tests/spawned_tab.py
  tests/statusline.py
  tests/trust_brew_taps.py
  tests/upgrade_tools.py
)
listed() {
  local test=$1 name
  shift
  for name in "$@"; do
    [[ $test == "$name" ]] && return 0
  done
  return 1
}

tests=()
case ${1:-} in
  "")
    for test in tests/*.py tests/*.zsh; do
      listed "$test" "${third_party[@]}" && continue
      [[ $OSTYPE == linux* ]] && listed "$test" "${needs_mac[@]}" && continue
      tests+=("$test")
    done
    ;;
  --third-party)
    tests=("${third_party[@]}")
    ;;
  --needs-mac)
    printf '%s\n' "${needs_mac[@]}"
    exit 0
    ;;
  tests/*)
    tests=("$@")
    ;;
  *)
    echo "Usage: run-tests.sh [--third-party | --needs-mac | TEST...]" >&2
    exit 2
    ;;
esac

failed=$(scripts/push-tests.py --run dotfiles "$PWD" "${tests[@]}")
status=$?
[[ -z $failed ]] || echo "::error::Failed: ${failed//$'\n'/ }"
exit "$status"
}
