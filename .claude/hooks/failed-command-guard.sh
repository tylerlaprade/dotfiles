#!/bin/bash
# PreToolUse guard for Claude Code and Codex: a commit, a push, or a publish or deploy tool waits while the
# session's latest shell command failed, so a dependent step can't run on top of a failed check. heavy-guard.sh
# sources this file only for a shell command that may run git commit, git push or commit-own, so no extra process
# starts before an ordinary shell command; each harness's PreToolUse hook runs it directly for its MCP tools
# whose name holds the verb deploy or publish. Only then does scripts/latest_failed_command.py read the end of
# the transcript the event names for the latest finished command and its exit code, since Codex's own
# PostToolUse event carries a command's output but not its exit code. Any later command that succeeds clears it.

check_failed_command() {
  local transcript_field='"transcript_path"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
  [[ $1 =~ $transcript_field ]] || return 0
  local transcript=${BASH_REMATCH[1]}
  local guard_folder=${BASH_SOURCE[0]%/*}
  local reader
  for reader in "$guard_folder/../../scripts/latest_failed_command.py" "$HOME/.local/share/dotfiles/current/scripts/latest_failed_command.py"; do
    [[ -f $reader ]] && break
  done
  local refusal
  refusal=$(/opt/homebrew/bin/python3 -I "$reader" "$transcript" "$2")
  [[ -z $refusal ]] && return 0
  printf '%s\n' "$refusal"
  exit 0
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  IFS= read -r -d '' input
  tool_field='"(tool_name|toolName)"[[:space:]]*:[[:space:]]*"(mcp__[^"]*)"'
  [[ $input =~ $tool_field ]] || exit 0
  tool=${BASH_REMATCH[2]}
  outward_verb='(^|_)(deploy|publish)(_|$)'
  [[ ${tool##*__} =~ $outward_verb ]] || exit 0
  check_failed_command "$input" "$tool"
fi
