#!/usr/bin/env bash
# commit-turn [PID NAME] — take this checkout's commit turn and hold it until a process exits.
# Every commit in a checkout writes its message to the one COMMIT_EDITMSG in the checkout's git dir, and the agent
# trailer hook stamps that file, so commits there take turns under a lock beside it.
# With no arguments it is Git's pre-commit hook for every repository (hook.commit-turn in .gitconfig), which runs before
# git writes that file: it holds the turn for the git process committing, or refuses the commit while another commit
# holds it, since git fixed this commit's parent when it started and cannot land it after the other one.
# commit-own runs it with its own PID and name before it reads HEAD, so it waits for the turn instead, and exports
# COMMIT_TURN_HOLDER so its own commit's hook finds the turn already held.
set -euo pipefail

turn=$(git rev-parse --path-format=absolute --git-path COMMIT_EDITMSG)
turn="${turn%/*}/commit-turn.lock"
holder=${1:-$PPID}
holder_name=${2:-git commit}
lock_busy=75

hold_turn() {
  # caffeinate -w is the stock macOS command that waits for the exit of a process it did not start.
  turn_status=
  read -r turn_status < <(
    exec </dev/null 2>/dev/null
    /usr/bin/lockf -k "$@" "$turn" /bin/sh -c 'echo "$1 $2" >"$3" && echo 0 && exec /usr/bin/caffeinate -w "$1" >/dev/null' \
      commit-turn "$holder" "$holder_name" "$turn" || echo "$?"
  ) || true
}

fail() {
  echo "$1" >&2
  exit 1
}

hold_turn -t 0
[[ $turn_status == 0 ]] && exit 0
[[ $turn_status == "$lock_busy" ]] || fail "commit-turn: could not lock $turn (lockf: ${turn_status:-no answer})"

read -r pid name <"$turn" || true
[[ $# -eq 0 && -n ${COMMIT_TURN_HOLDER:-} && $pid == "$COMMIT_TURN_HOLDER" ]] && exit 0
other_commit="another commit"
[[ -n $pid ]] && kill -0 "$pid" 2>/dev/null && other_commit="$name (process $pid)"

[[ $# -eq 0 ]] && fail "commit-turn: $other_commit is committing in this checkout, and this commit could not land after it. \
Commit again once it finishes, or use commit-own, which waits its turn."
echo "$holder_name: waiting for $other_commit, which is committing in this checkout..." >&2
hold_turn
[[ $turn_status == 0 ]] || fail "$holder_name: could not lock $turn (lockf: ${turn_status:-no answer})"
