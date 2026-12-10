#!/usr/bin/env zsh
repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/dialog-walkaway.sh"
failures=0
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
mkdir -p "$root/home/.local/state/agents" "$root/home/.local/share/agents/current/bossman/bin"
print -r -- '#!/bin/sh
if [ "$1" = --typing-protocol ]; then printf "2\n"; exit 0; fi
case $4 in *[!0-9]* | "") pid=bad ;; *) pid=pid ;; esac
input=$(cat)
printf "%s|%s|%s|%s|%s|%s\n" "$1" "$2" "$3" "$pid" "$5" "$input" >> "$CALLS"' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
chmod +x "$root/home/.local/share/agents/current/bossman/bin/dialogs"
export CALLS=$root/calls
pass() { print -- "ok - $1"; }
fail() { print -u2 -- "not ok - $1"; (( failures++ )); }
calls_after() {
  local input=$1 wait_seconds=$2
  rm -f "$CALLS"
  print -r -- "$input" | env HOME="$root/home" REX_BLOCK=block:typed "$hook" codex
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
protocol=$(env HOME="$root/home" "$hook" --typing-protocol)
[[ $protocol == 2 && ! -e $CALLS ]] && pass 'protocol capability confirms the installed consumer' || fail 'protocol capability confirms the installed consumer'
input='{"session_id":"native-session","turn_id":"native-turn","prompt":"continue"}'
check 'no dialog or typing hint starts no child' "$input" '0:'
mkdir -p "$root/home/.local/state/agents/agent-typed"
hint='{"block":"block:typed","requestId":"request","operationId":"operation","sha256":"full-text-hash","mode":"message"}'
print -rn -- "$hint" > "$root/home/.local/state/agents/agent-typed/typed"
check 'typing callback runs even without dialogs and preserves exact native IDs' "$input" "0:submitted|codex|block:typed|pid|$hint|$input"
[[ $(<"$root/home/.local/state/agents/agent-typed/typed") == "$hint" ]] && pass 'hook leaves hint removal to operation CAS' || fail 'hook leaves hint removal to operation CAS'
rm "$root/home/.local/state/agents/agent-typed/typed"
mkdir -p "$root/home/.local/state/agents/claude-dialogs"
: > "$root/home/.local/state/agents/claude-dialogs/1-2.json"
check 'dialog attention uses the same native callback' "$input" "0:submitted|codex|block:typed|pid||$input"
legacy='"allow it'
print -rn -- "$legacy" > "$root/home/.local/state/agents/agent-typed/typed"
later='{"session_id":"native-session","prompt":"allow it tomorrow"}'
check 'legacy prefix is only a snapshot, never a shell authorship decision' "$later" "0:submitted|codex|block:typed|pid|$legacy|$later"
rm "$root/home/.local/state/agents/agent-typed/typed" "$CALLS"
print -r -- "$input" | env HOME="$root/home" REX_BLOCK=block:typed "$hook"
code=$?
[[ $code == 0 && $(<"$CALLS") == "submitted|auto|block:typed|pid||$input" ]] && pass 'old entry without a harness uses synchronous native auto resolution' || fail 'old entry without a harness uses synchronous native auto resolution'
print -r -- '#!/bin/sh
printf "%s\n" "native identity is unknown" >&2
exit 75' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
error=$(print -r -- "$input" | env HOME="$root/home" REX_BLOCK=block:typed "$hook" 2>&1)
code=$?
[[ $code == 75 && $error == 'native identity is unknown' ]] && pass 'old entry exposes unresolved identity instead of silently attesting human input' || fail 'old entry exposes unresolved identity instead of silently attesting human input'
error=$(env HOME="$root/home" "$hook" --typing-protocol 2>&1)
code=$?
[[ $code == 75 && $error == 'native identity is unknown' ]] && pass 'reader capability preserves the paired consumer refusal' || fail 'reader capability preserves the paired consumer refusal'
print -r -- '#!/bin/sh
printf "%s\n" "Usage: dialogs typed SESSION BLOCK PID TRANSCRIPT" >&2
exit 1' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
error=$(env HOME="$root/home" "$hook" --typing-protocol 2>&1)
code=$?
[[ $code == 1 && $error == 'Usage: dialogs typed SESSION BLOCK PID TRANSCRIPT' ]] && pass 'old paired consumer cannot advertise protocol2 through a new shell reader' || fail 'old paired consumer cannot advertise protocol2 through a new shell reader'
rm "$root/home/.local/share/agents/current/bossman/bin/dialogs"
error=$(env HOME="$root/home" "$hook" --typing-protocol 2>&1)
code=$?
[[ $code == 127 && $error != 2 ]] && pass 'missing paired consumer cannot advertise protocol2' || fail 'missing paired consumer cannot advertise protocol2'
exit $(( failures > 0 ))
