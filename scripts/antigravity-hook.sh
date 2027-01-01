#!/bin/bash
refuse() {
  jq -nc --arg reason "This step waits because its safety check could not finish: $1. Report the broken check instead of working around it." '{decision: "deny", reason: $reason}' ||
    printf '{"decision":"deny","reason":"This step waits because its safety check could not run jq."}\n'
  exit 0
}

IFS= read -r -d '' event
shaped=$(jq -c '
  def text: if type == "string" and . != "" then . else error("a required field is not text") end;
  def optional_text: if . == null or type == "string" then . else error("a session field is not text") end;
  def fields: if . == null or type == "object" then . else error("the arguments are not an object") end;
  .toolCall as $call
  | ($call.args | fields) as $args
  | (.conversationId, .cwd, .transcriptPath, .lastUserInput) |= optional_text
  | {
      hook_event_name: "PreToolUse",
      session_id: .conversationId,
      conversationId: .conversationId,
      cwd: .cwd,
      transcript_path: .transcriptPath,
      transcriptPath: .transcriptPath,
      lastUserInput: .lastUserInput
    } + (
      if $call.name == "run_command" then {tool_name: "Bash", tool_input: {command: ($args.CommandLine | text)}}
      elif $call.name == "call_mcp_tool" then
        {tool_name: "mcp__\($args.ServerName | text)__\($args.ToolName | text)", tool_input: ($args.Arguments | fields)}
      else {tool_name: ($call.name | text), tool_input: $args} end
    )' <<<"$event") && [[ -n $shaped ]] || refuse 'the event could not be read'
decision='{}'
guard=()
for word in "$@" --; do
  if [[ $word != -- ]]; then
    guard+=("$word")
    continue
  fi
  answer=$("${guard[@]}" <<<"$shaped") || refuse "${guard[0]##*/} exited $?"
  guard=()
  [[ -n $answer ]] || continue
  verdict=$(jq -c '.hookSpecificOutput
    | if .permissionDecision == "deny" then {decision: "deny", reason: .permissionDecisionReason}
      elif .updatedInput.command then {decision: "allow", overwrite: {CommandLine: .updatedInput.command}}
      else empty end' <<<"$answer") || refuse 'a check answered in a form that could not be read'
  [[ -n $verdict ]] || continue
  decision=$verdict
  [[ $verdict != '{"decision":"deny"'* ]] || break
  shaped=$(jq -c --argjson verdict "$verdict" '.tool_input.command = $verdict.overwrite.CommandLine' <<<"$shaped") || refuse 'a rewritten command could not be read'
done
printf '%s\n' "$decision"
