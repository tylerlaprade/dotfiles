#!/usr/bin/env zsh
# Tests for .claude/hooks/dialog-walkaway.sh: it does nothing while no dialog is recorded, and otherwise hands each
# prompt Tyler typed or pasted to ~/Code/agents/bossman/bin/dialogs, never a prompt the harness wrote or a line an
# agent typed into the terminal with a marker left for it.
# Run by hand: tests/dialog-walkaway.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/dialog-walkaway.sh"
failures=0

root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
mkdir -p "$root/home/.local/state/agents" "$root/home/.local/share/agents/current/bossman/bin"
print -r -- '#!/bin/sh
case $4 in *[!0-9]* | "") pid=bad ;; *) pid=pid ;; esac
echo "$1 $2 $3 $pid [$5]" >> "$CALLS"' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
chmod +x "$root/home/.local/share/agents/current/bossman/bin/dialogs"
export CALLS=$root/calls

pass() { print -- "ok - $1"; }
fail() { print -u2 -- "not ok - $1"; (( failures++ )); }

calls_after() {
  local input=$1 wait_seconds=$2
  rm -f "$CALLS"
  print -r -- "$input" | env HOME="$root/home" REX_BLOCK=block:typed "$hook"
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
mkdir -p "$root/home/.local/state/agents/claude-dialogs"
: > "$root/home/.local/state/agents/claude-dialogs/1-2.json"
check 'a typed prompt' '{"session_id":"s1","transcript_path":"/t/s1.jsonl","prompt":"hi"}' '0:typed s1 block:typed pid [/t/s1.jsonl]'
check 'a pasted prompt' '{"session_id": "s2", "transcriptPath": "/t/s2", "prompt": "<pasted_content id=1>text"}' '0:typed s2 block:typed pid [/t/s2]'
check "another session's message" '{"session_id":"s3","prompt":"<cross-session-message from=x>"}' '0:'
check 'a task notification' '{"session_id":"s4","prompt":"<task-notification>"}' '0:'
check 'no session id' '{"prompt":"hi"}' '0:'
mkdir -p "$root/home/.local/state/agents/agent-typed"
print -rn -- '"allow it' > "$root/home/.local/state/agents/agent-typed/typed"
check 'a line an agent typed here' '{"session_id":"s5","prompt":"allow it"}' '0:'
[[ ! -e $root/home/.local/state/agents/agent-typed/typed ]] && pass 'its marker is used once' || fail 'its marker is used once'
print -rn -- '"something else' > "$root/home/.local/state/agents/agent-typed/typed"
check 'Tyler typing past a stale marker' '{"session_id":"s6","prompt":"allow it"}' '0:typed s6 block:typed pid []'
[[ ! -e $root/home/.local/state/agents/agent-typed/typed ]] && pass 'the stale marker is removed' || fail 'the stale marker is removed'

exit $(( failures > 0 ))
