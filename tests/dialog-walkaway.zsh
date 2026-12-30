#!/usr/bin/env zsh
repo_root="${0:A:h:h}"
source "$repo_root/tests/lib/output-and-status.zsh"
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
  local input=$1 until_hook_and_child_end
  rm -f "$CALLS"
  until_hook_and_child_end=$(print -r -- "$input" | env HOME="$root/home" REX_BLOCK=block:typed "$hook" codex 9>&1; print -r -- $?)
  print -r -- "$until_hook_and_child_end:$(cat "$CALLS" 2>/dev/null)"
}
check() {
  local name="$1" input="$2" expected="$3"
  local got
  got=$(calls_after "$input")
  [[ $got == "$expected" ]] && pass "$name" || fail "$name: got [$got], wanted [$expected]"
}
protocol=$(env HOME="$root/home" "$hook" --typing-protocol)
[[ $protocol == 2 && ! -e $CALLS ]] && pass 'protocol capability confirms the installed consumer' || fail 'protocol capability confirms the installed consumer'
input='{"session_id":"native-session","turn_id":"native-turn","prompt":"continue"}'
check 'no dialog or typing hint starts no child' "$input" '0:'
mkdir -p "$root/home/.local/state/agents/scan-ready"
print -r -- '#!/bin/sh
cat' > "$root/home/.local/share/agents/current/bossman/bin/scan-carry"
chmod +x "$root/home/.local/share/agents/current/bossman/bin/scan-carry"
print ready > "$root/home/.local/state/agents/scan-ready/native-session"
output_and_status env HOME="$root/home" CODEX_THREAD_ID=native-session "$hook" codex <<< "$input"
[[ $code == 0 && $output == "$input" && ! -e $CALLS ]] && pass 'the pending scan reaches its native session without a dialog' || fail 'the pending scan did not reach the native hook'
mkdir -p "$root/home/.local/state/agents/agent-typed"
hint='{"block":"block:typed","requestId":"request","operationId":"operation","sha256":"full-text-hash","mode":"message"}'
print -rn -- "$hint" > "$root/home/.local/state/agents/agent-typed/typed"
check 'typing callback runs even without dialogs and preserves exact native IDs' "$input" "0:submitted|codex|block:typed|pid|$hint|$input"
[[ $(<"$root/home/.local/state/agents/agent-typed/typed") == "$hint" ]] && pass 'hook leaves hint removal to operation CAS' || fail 'hook leaves hint removal to operation CAS'
for harness in claude codex; do
  output_and_status env HOME="$root/home" REX_BLOCK=block:typed CODEX_THREAD_ID=native-session zsh -fc 'print ready > "$HOME/.local/state/agents/scan-ready/$PPID"; exec "$1" "$2"' hook "$hook" "$harness" <<< "$input"
  [[ $code == 0 && $output == "$input" ]] && pass "$harness returns one object alongside the typing hint" || fail "$harness produced [$output] with a hint"
done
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
(while kill -CONT $$ 2>/dev/null; do sleep 0.05; done) >/dev/null 2>&1 &
kill -STOP $$
exit 75' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
output_and_status env HOME="$root/home" REX_BLOCK=block:typed "$hook" <<< "$input"
[[ $code == 75 && $output == 'native identity is unknown' ]] && pass 'old entry exposes unresolved identity instead of silently attesting human input' || fail 'old entry exposes unresolved identity instead of silently attesting human input'
output_and_status env HOME="$root/home" "$hook" --typing-protocol
[[ $code == 75 && $output == 'native identity is unknown' ]] && pass 'reader capability preserves the paired consumer refusal' || fail 'reader capability preserves the paired consumer refusal'
print -r -- '#!/bin/sh
printf "%s\n" "Usage: dialogs typed SESSION BLOCK PID TRANSCRIPT" >&2
exit 1' > "$root/home/.local/share/agents/current/bossman/bin/dialogs"
output_and_status env HOME="$root/home" "$hook" --typing-protocol
[[ $code == 1 && $output == 'Usage: dialogs typed SESSION BLOCK PID TRANSCRIPT' ]] && pass 'old paired consumer cannot advertise protocol2 through a new shell reader' || fail 'old paired consumer cannot advertise protocol2 through a new shell reader'
rm "$root/home/.local/share/agents/current/bossman/bin/dialogs"
output_and_status env HOME="$root/home" "$hook" --typing-protocol
[[ $code == 127 && $output != 2 ]] && pass 'missing paired consumer cannot advertise protocol2' || fail 'missing paired consumer cannot advertise protocol2'
exit $(( failures > 0 ))
