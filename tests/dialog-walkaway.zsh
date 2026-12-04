#!/usr/bin/env zsh
# Tests for .claude/hooks/dialog-walkaway.sh: it does nothing while no dialog is recorded, and otherwise hands each
# prompt Tyler typed or pasted to ~/Code/agents/bossman/bin/dialogs, never a prompt the harness wrote.
# Run by hand: tests/dialog-walkaway.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/dialog-walkaway.sh"
failures=0

root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
mkdir -p "$root/tmp" "$root/home/Code/agents/bossman/bin"
print -r -- '#!/bin/sh
echo "$*" >> "$CALLS"' > "$root/home/Code/agents/bossman/bin/dialogs"
chmod +x "$root/home/Code/agents/bossman/bin/dialogs"
export CALLS=$root/calls

pass() { print -- "ok - $1"; }
fail() { print -u2 -- "not ok - $1"; (( failures++ )); }

calls_after() {
  local input=$1 wait_seconds=$2
  rm -f "$CALLS"
  print -r -- "$input" | env TMPDIR="$root/tmp/" HOME="$root/home" REX_BLOCK=block:typed "$hook"
  local code=$?
  local deadline=$(( SECONDS + wait_seconds ))
  while [[ ! -s $CALLS ]] && (( SECONDS < deadline )); do sleep 0.1; done
  print -r -- "$code:$(cat "$CALLS" 2>/dev/null)"
}

check() {
  local name="$1" input="$2" expected="$3"
  local got
  got=$(calls_after "$input" $(( ${#expected} > 2 ? 5 : 1 )))
  [[ $got == "$expected" ]] && pass "$name" || fail "$name: got [$got], wanted [$expected]"
}

check 'no dialog recorded' '{"session_id":"s1","prompt":"hi"}' '0:'
mkdir -p "$root/tmp/claude-dialogs"
: > "$root/tmp/claude-dialogs/1-2.json"
check 'a typed prompt' '{"session_id":"s1","prompt":"hi"}' '0:typed s1 block:typed'
check 'a pasted prompt' '{"session_id": "s2", "prompt": "<pasted_content id=1>text"}' '0:typed s2 block:typed'
check "another session's message" '{"session_id":"s3","prompt":"<cross-session-message from=x>"}' '0:'
check 'a task notification' '{"session_id":"s4","prompt":"<task-notification>"}' '0:'
check 'no session id' '{"prompt":"hi"}' '0:'

exit $(( failures > 0 ))
