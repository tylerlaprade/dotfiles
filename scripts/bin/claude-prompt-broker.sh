#!/bin/zsh
# PermissionRequest hook for Claude and Codex (--harness codex). Holds each prompt for its lead, as
# ~/Code/agents/bossman/bin/leads names it (Queen for a Queenspawn session, Bossman for the rest and for a lead's own
# prompts), and prints that lead's decision. A lead whose session runs on another Mac holds through its deputy here
# (~/Code/agents/lib/deputies.py), and each held prompt records its holder's pid, so that deputy knows which are its
# own. When that lead ends mid-hold, or can't answer because a dialog is open in its session (Claude Code marks the
# session's record "waiting", and the deputy marks its own record the same way), the hold moves to whoever covers for
# it, or ends so the normal dialog shows if no one does.
# With no lead on duty for the session, it prints nothing, so the normal dialog shows. The hold ends without a
# decision once the dialog is gone: the asking thread's transcript records the result of a tool call with this
# prompt's tool and input, or Claude Code itself has ended.
# A question dialog (AskUserQuestion) stays recorded with ~/Code/agents/bossman/bin/dialogs for as long as it shows,
# held or not, and a lead's ask ends only the hold. Once Tyler has walked away from the dialog, as dialogs decides,
# dialogs convert runs once to record pending capture (leaving the dialog open while native capture is unavailable) or
# prints the deny message that ends the dialog.
set -uo pipefail
zmodload zsh/datetime zsh/stat zsh/zselect
harness=claude
case ${1:-} in
  '') ;;
  --harness) [[ ${2:-} == codex && $# == 2 ]] || exit 2; harness=codex ;;
  *) exit 2 ;;
esac

allow_prompt() {
  print -r -- '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}'
}

input=$(cat)
bin=$HOME/.local/share/agents/current/bossman/bin
if [[ $harness == codex ]]; then
  IFS=$'\x1f' read -r scope turn literal_read < <(print -r -- "$input" | jq -r '
    def literal_read:
      .tool_name == "Bash" and (.tool_input.command | type == "string" and (
        . == "rex version" or . == "rex hosts" or . == "rex hosts list" or
        . == "git --no-optional-locks -c core.fsmonitor=false status --ignore-submodules=all" or
        test("\\Agh issue view [0-9]+ (-R|--repo) tylerlaprade/[a-zA-Z0-9_-]+ --json (title|number|state|labels)\\z") or
        test("\\Aruff check --no-fix [a-zA-Z0-9_][a-zA-Z0-9_./-]*[.]py\\z")));
    [.session_id // "", .turn_id // "", (literal_read | tostring)] | join("\u001f")')
  subject=$($bin/leads hook-session "$scope" "$turn")
  if [[ -z $subject ]]; then
    print -u2 'claude-prompt-broker: native owning thread is unverified; the normal approval remains available'
    exit 0
  fi
  if [[ $subject == *[[:space:]]* ]]; then
    print -u2 'claude-prompt-broker: native owning thread is invalid; the normal approval remains available'
    exit 0
  fi
  input=$(print -r -- "$input" | jq -c --arg subject "$subject" '. + {harness: "codex", hook_scope_session_id: .session_id, session_id: $subject}')
fi
state=$HOME/.local/state/agents
dir=$state/claude-prompts
log=$state/claude-permission-prompts.jsonl
mkdir -p $dir
id=${EPOCHREALTIME/./}-$$
broker_protocol=''
[[ ! -r $bin/../../lib/prompt_responses.py ]] || broker_protocol=bossman-fifo/2
IFS=$'\x1f' read -r session transcript tool folder < <(print -r -- "$input" | jq -r '[.session_id, if .harness != "codex" and .agent_id and (.transcript_path // "") != "" then (.transcript_path | rtrimstr(".jsonl")) + "/subagents/agent-\(.agent_id).jsonl" else .transcript_path end, .tool_name, .cwd] | map(. // "") | join("\u001f")')
if [[ $harness == codex && ( $tool == Bash || $tool == apply_patch || $tool == write_stdin || $tool == mcp__browse__* ) && -L ${CODEX_HOME:-$HOME/.codex}/worker-$scope.config.toml ]]; then
  expected="on-request, auto_review, workspace-write"
  review=unknown
  if [[ -r $transcript ]]; then
    review=$(rg -F '"turn_context"' -- "$transcript" | jq -rs --arg turn "$turn" --arg tool "$tool" --arg folder "$folder" '
      map(select(.type == "turn_context" and .payload.turn_id == $turn)) | last.payload
      | select($tool != "apply_patch" or .cwd == $folder)
      | [.approval_policy, .approvals_reviewer, .sandbox_policy.type] | map(. // "unknown") | join(", ")') || review=unknown
  fi
  if [[ $review == "$expected" ]]; then
    case $tool in
      Bash)
        if [[ $literal_read == true ]]; then
          allow_prompt
        fi
        exit 0
        ;;
      write_stdin)
        IFS=$'\x1f' read -r item terminal decision < <(print -r -- "$input" | jq -r '
          .tool_input
          | select((.parent_call_id | type) == "string" and (.session_id | type) == "number" and (.chars | type) == "string")
          | select(.parent_call_id | test("\\Aexec-[a-zA-Z0-9-]+\\z"))
          | [.parent_call_id, .session_id, (if .chars == "" or .chars == "\u0003" or .chars == "\u0004" then "allow" else "review" end)]
          | join("\u001f")')
        if [[ -n $decision ]] && "$bin/codex-send" --owns-terminal "$session" "$item" "$terminal"; then
          if [[ $decision == allow ]]; then
            allow_prompt
          fi
          exit 0
        fi
        ;;
      apply_patch|mcp__browse__*)
        if /opt/homebrew/bin/python3 -IS "${0:A:h:h}/codex_review.py" <<< "$input"; then
          if [[ $tool == mcp__browse__* ]]; then
            allow_prompt
          fi
          exit 0
        fi
        ;;
      *) print -u2 "claude-prompt-broker: unhandled tool $tool" ;;
    esac
  elif [[ $session != $scope ]]; then
    issue="Codex helper $session has missing or mismatched Auto-review settings. Parent $scope requires $expected. Found ${review:-unknown}."
    input=$(print -r -- "$input" | jq -c --arg issue "$issue" '. + {review_issue: $issue}')
  fi
fi
size=(0)
zstat -A size +size -- $transcript 2>/dev/null
start=$size[1]
seen=$start
find_holder() {
  if [[ $harness == codex ]]; then
    $bin/leads holder "$session" "$folder" --harness codex
  else
    $bin/leads holder "$session" "$folder"
  fi
}
holder=$(find_holder)
request() {
  print -r -- "$input" | jq -c --arg id $id --arg holder "${holder#* }" --arg holder_pid "${holder%% *}" --arg broker_protocol "$broker_protocol" '. + {prompt_id: $id} + (if $broker_protocol == "" then {} else {brokerProtocol: $broker_protocol} end) + (if $holder == "" then {} else {holder: $holder, holder_pid: ($holder_pid | tonumber)} end)'
}
[[ -n $holder ]] || request >> $log
question=false
[[ $tool == AskUserQuestion ]] && question=true
$question || [[ -n $holder ]] || exit 0

answered_by_hand() {
  [[ $harness == claude ]] || return 1
  zstat -A size +size -- $transcript 2>/dev/null && (( size[1] != seen )) || return 1
  local reading=$size[1] results answered=false
  results=$(tail -c +$((start + 1)) -- $transcript | jq -rR 'fromjson? | select(.type == "user") | .message.content[]? | select(.type? == "tool_result") | .tool_use_id') || return 1
  if [[ -n $results ]]; then
    results=(${(f)results})
    answered=$(rg -F ${results/#/--regexp=\"id\":\"} -- $transcript | jq -nR --slurpfile held <(print -r -- "$input") --args '
      [inputs | fromjson? | select(.type == "assistant") | .message.content[]?
        | select(.type? == "tool_use" and IN(.id; $ARGS.positional[]) and .name == $held[0].tool_name and .input == $held[0].tool_input)]
      | length > 0' $results)
    (( $? <= 1 )) || return 1
  fi
  [[ $answered != false ]] || seen=$reading
  [[ $answered == true ]]
}

fifo=$dir/$id.fifo
staged=$dir/$id.staged
dialog_record=$state/claude-dialogs/$id.json
walked=$state/claude-dialogs/$id.walked
dialog_pending() {
  [[ -r $dialog_record ]] || return 1
  local text
  text=$(<$dialog_record) 2>/dev/null || return 1
  [[ $text == *'"queueCapture"'* && $text =~ '"queueCapture"[[:space:]]*:[[:space:]]*\{[^{}]*"state"[[:space:]]*:[[:space:]]*"pending"' ]]
}
publish() {
  local line
  line=$(request | tee $staged)
  zf_mv $staged $dir/$id.json
  print -r -- $line >> $log
}
held=false
hold() {
  zmodload -F zsh/files b:zf_mv
  mkfifo $fifo
  exec 3<>$fifo
  held=true
  publish
  deputies=$state/bossman-deputies
}
blocked() {
  local record
  for record in $HOME/.claude/sessions/$1.json $deputies/$1.json; do
    [[ -r $record && $(<$record) == *'"status":"waiting"'* ]] && return 0
  done
  return 1
}
unhold() {
  $held || return 0
  exec 3<&-
  rm -f $fifo $staged $dir/$id.json
  held=false
}
end_dialog() {
  unhold
  ! $question || $bin/dialogs close $id < /dev/null > /dev/null 2>&1 &!
}
# Claude Code kills this hook only when the answer stops the turn (Esc or No) or when it exits; an answer that lets
# the tool run leaves it running, so answered_by_hand watches for that tool's result.
trap 'end_dialog; exit 0' TERM HUP INT
! $question || request | $bin/dialogs open > /dev/null 2>&1 &!
[[ -z $holder ]] || hold
answer=""
pending_response=''
framed_answer() {
  answer=$($bin/answer-prompt --recover "$id" "$pending_response") || return $?
  $bin/answer-prompt --ready "$id" "$pending_response"
}
while kill -0 $PPID 2>/dev/null && ! answered_by_hand; do
  if $question && [[ -e $walked ]] && ! dialog_pending; then
    answer=$($bin/dialogs convert $id)
    [[ -z $answer ]] || { answer="deny $answer"; break; }
  fi
  if ! $held; then
    $question || break
    zselect -t 100
  elif kill -0 ${holder%% *} 2>/dev/null && ! blocked ${holder%% *}; then
    if [[ -z $pending_response ]]; then
      read -r -t 1 answer <&3 || continue
      [[ $answer != \{* || -z $broker_protocol ]] || pending_response=$answer
    fi
    if [[ -n $pending_response ]]; then
      if framed_answer; then
        pending_response=''
      else
        response_status=$?
        [[ $response_status != 69 ]] || pending_response=''
        answer=''
        zselect -t 100
        continue
      fi
      [[ -n $answer ]] || continue
    fi
    [[ $answer == ask ]] && $question || break
    answer=""
    unhold
  else
    holder=$(find_holder)
    if [[ -n $holder ]]; then publish; else unhold; fi
  fi
done
end_dialog

case $answer in
  allow) allow_prompt ;;
  deny\ *) jq -cn --arg message "${answer#deny }" '{hookSpecificOutput: {hookEventName: "PermissionRequest", decision: {behavior: "deny", message: $message}}}' ;;
  carded) jq -cn '{hookSpecificOutput: {hookEventName: "PermissionRequest", decision: {behavior: "deny", message: "Tyler moved on to other sessions without answering, so this question went to his phone queue as a card. Your lead writes it and will message you his answer. Do not ask it again; carry on with whatever does not depend on it."}}}' ;;
  ask|"") ;;
  *) print -u2 "claude-prompt-broker: unknown answer: $answer"; exit 1 ;;
esac
