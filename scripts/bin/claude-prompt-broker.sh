#!/bin/zsh
# PermissionRequest hook. Holds each prompt for the lead that handles the asking session, as
# ~/Code/agents/bossman/bin/leads names it (Queen for a Queenspawn session, Bossman for the rest and for a lead's own
# prompts), and prints that lead's decision. When that lead ends mid-hold, the hold moves to whoever covers for it.
# With no lead on duty for the session, it prints nothing, so the normal dialog shows.
set -uo pipefail
zmodload zsh/datetime

input=$(cat)
dir=$TMPDIR/claude-prompts
log=$TMPDIR/claude-permission-prompts.jsonl
mkdir -p $dir
id=${EPOCHREALTIME/./}-$$
leads=$HOME/Code/agents/bossman/bin/leads
session=$(print -r -- "$input" | jq -r .session_id)
holder=$($leads holder $session)
request() {
  print -r -- "$input" | jq -c --arg id $id --arg holder "${holder#* }" '. + {prompt_id: $id} + (if $holder == "" then {} else {holder: $holder} end)'
}
request >> $log
[[ -n $holder ]] || exit 0

fifo=$dir/$id.fifo
# Claude Code kills this hook when the dialog is answered by hand.
trap 'rm -f $fifo $dir/$id.json; exit 0' TERM HUP INT
mkfifo $fifo
request > $dir/$id.json
exec 3<>$fifo
answer=""
while [[ -n $holder ]]; do
  while kill -0 ${holder%% *} 2>/dev/null; do
    read -r -t 1 answer <&3 && break 2
  done
  holder=$($leads holder $session)
  [[ -z $holder ]] || request | tee $dir/$id.json >> $log
done
exec 3<&-
rm -f $fifo $dir/$id.json

case $answer in
  allow) jq -cn '{hookSpecificOutput: {hookEventName: "PermissionRequest", decision: {behavior: "allow"}}}' ;;
  deny\ *) jq -cn --arg message "${answer#deny }" '{hookSpecificOutput: {hookEventName: "PermissionRequest", decision: {behavior: "deny", message: $message}}}' ;;
  ask|"") ;;
  *) print -u2 "claude-prompt-broker: unknown answer: $answer"; exit 1 ;;
esac
