#!/bin/zsh
# PermissionRequest hook. Holds each prompt for the lead that handles the asking session, as
# ~/Code/agents/bossman/bin/leads names it (Queen for a Queenspawn session, Bossman for the rest and for a lead's own
# prompts), and prints that lead's decision. A lead whose session runs on another Mac holds through its deputy here
# (~/Code/agents/lib/deputies.py), and each held prompt records its holder's pid, so that deputy knows which are its
# own. When that lead ends mid-hold, the hold moves to whoever covers for it.
# With no lead on duty for the session, it prints nothing, so the normal dialog shows. The hold ends without a
# decision once the dialog is gone: the asking thread's transcript records the result of a tool call with this
# prompt's tool and input, or Claude Code itself has ended.
set -uo pipefail
zmodload zsh/datetime zsh/stat

input=$(cat)
dir=$TMPDIR/claude-prompts
log=$TMPDIR/claude-permission-prompts.jsonl
mkdir -p $dir
id=${EPOCHREALTIME/./}-$$
leads=$HOME/Code/agents/bossman/bin/leads
IFS=$'\t' read -r session transcript < <(print -r -- "$input" | jq -r '[.session_id, if .agent_id and .transcript_path != "" then (.transcript_path | rtrimstr(".jsonl")) + "/subagents/agent-\(.agent_id).jsonl" else .transcript_path end] | @tsv')
size=(0)
zstat -A size +size -- $transcript 2>/dev/null
start=$size[1]
seen=$start
holder=$($leads holder $session)
request() {
  print -r -- "$input" | jq -c --arg id $id --arg holder "${holder#* }" --arg holder_pid "${holder%% *}" '. + {prompt_id: $id} + (if $holder == "" then {} else {holder: $holder, holder_pid: ($holder_pid | tonumber)} end)'
}
request >> $log
[[ -n $holder ]] || exit 0

answered_by_hand() {
  zstat -A size +size -- $transcript 2>/dev/null && (( size[1] != seen )) || return 1
  seen=$size[1]
  local results=(${(f)"$(tail -c +$((start + 1)) -- $transcript | jq -rR 'fromjson? | select(.type == "user") | .message.content[]? | select(.type? == "tool_result") | .tool_use_id')"})
  (( $#results )) || return 1
  rg -F ${results/#/--regexp=\"id\":\"} -- $transcript | jq -enR --slurpfile held <(print -r -- "$input") --args '
    [inputs | fromjson? | select(.type == "assistant") | .message.content[]?
      | select(.type? == "tool_use" and IN(.id; $ARGS.positional[]) and .name == $held[0].tool_name and .input == $held[0].tool_input)]
    | length > 0' $results >/dev/null
}

fifo=$dir/$id.fifo
# Claude Code kills this hook only when the answer stops the turn (Esc or No) or when it exits; an answer that lets
# the tool run leaves it running, so answered_by_hand watches for that tool's result.
trap 'rm -f $fifo $dir/$id.json; exit 0' TERM HUP INT
mkfifo $fifo
request > $dir/$id.json
exec 3<>$fifo
answer=""
while [[ -n $holder ]]; do
  while kill -0 ${holder%% *} 2>/dev/null; do
    read -r -t 1 answer <&3 && break 2
    kill -0 $PPID 2>/dev/null || break 2
    answered_by_hand && break 2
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
