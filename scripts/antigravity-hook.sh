#!/bin/bash
IFS= read -r -d '' event
shaped=$(jq -c '
  .toolCall as $call
  | ($call.name == "run_command") as $shell
  | {
      hook_event_name: "PreToolUse",
      tool_name: (if $shell then "Bash" else $call.name end),
      tool_input: (if $shell then {command: $call.args.CommandLine} else $call.args end),
      session_id: .conversationId,
      conversationId: .conversationId,
      cwd: .cwd,
      transcript_path: .transcriptPath,
      transcriptPath: .transcriptPath,
      lastUserInput: .lastUserInput
    }' <<<"$event") || exit 1
answer=$("$@" <<<"$shaped")
if [[ -z $answer ]]; then
  printf '{}\n'
  exit 0
fi
jq -c '
  if .hookSpecificOutput.permissionDecision == "deny" then {decision: "deny", reason: .hookSpecificOutput.permissionDecisionReason}
  elif .hookSpecificOutput.updatedInput.command then {decision: "allow", overwrite: {CommandLine: .hookSpecificOutput.updatedInput.command}}
  else {} end' <<<"$answer"
