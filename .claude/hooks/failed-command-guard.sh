#!/bin/bash
# PreToolUse guard for every harness: a commit, a push, or a publish or deploy tool waits while the
# session's latest shell command failed, so a dependent step can't run on top of a failed check. heavy-guard.sh
# sources this file only for a shell command that may run git commit, git push or commit-own, so no extra process
# starts before an ordinary shell command; each harness's PreToolUse hook runs it directly for its MCP tools
# whose name holds the verb deploy or publish. Only then does scripts/latest_failed_command.py read the end of
# the transcript the event names for the latest finished command and its exit code, since Codex's own
# PostToolUse event carries a command's output but not its exit code. Any later command that succeeds clears it.

refuse_unverified() {
  local step=${1//[\"\\[:cntrl:]]/}
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "Before ${step:0:80}, something has to show whether this session's last command passed, and its record could not be read. Run this step from a session that saves its transcript."
  exit 0
}

check_failed_command() {
  local step=$2 fields transcript session data=${XDG_DATA_HOME:-$HOME/.local/share}
  fields=$(jq -r '[.transcript_path, .transcriptPath], [.session_id, .sessionId] | map(strings | select(. != ""))[0] // ""' <<<"$1") || refuse_unverified "$step"
  { IFS= read -r transcript; IFS= read -r session; } <<<"$fields"
  if [[ -n $transcript ]]; then
    session=''
  else
    [[ -n $session ]] || refuse_unverified "$step"
    case ${hook_harness:-} in
      muse) transcript=$data/muse/sessions ;;
      opencode)
        transcript=${OPENCODE_DB:-opencode.db}
        [[ $transcript == /* ]] || transcript=$data/opencode/$transcript
        ;;
      *) refuse_unverified "$step" ;;
    esac
  fi
  local guard_folder=${BASH_SOURCE[0]%/*}
  local reader
  for reader in "$guard_folder/../../scripts/latest_failed_command.py" "$HOME/.local/share/dotfiles/current/scripts/latest_failed_command.py"; do
    [[ -f $reader ]] && break
  done
  local refusal
  refusal=$(/opt/homebrew/bin/python3 -I "$reader" "$transcript" "$step" ${session:+"$session"}) || refuse_unverified "$step"
  [[ -z $refusal ]] && return 0
  printf '%s\n' "$refusal"
  exit 0
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  IFS= read -r -d '' input
  hook_harness=''
  [[ ${1:-} != --harness ]] || hook_harness=${2:-}
  tool=$(jq -r '.tool_name // .toolName // "" | strings' <<<"$input") && [[ -n $tool ]] || refuse_unverified 'this tool call'
  outward_verb='((^|[^[:alpha:]])(re|un)?(deploy|publish|DEPLOY|PUBLISH)|(Re|Un)(deploy|publish)|Deploy|Publish)([^[:lower:]]|$)'
  [[ ${tool##*__} =~ $outward_verb ]] || exit 0
  check_failed_command "$input" "$tool"
fi
