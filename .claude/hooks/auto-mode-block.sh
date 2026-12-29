#!/bin/zsh -f
# PermissionDenied hook for Claude Code, which runs it when auto mode blocks a tool call. It appends one JSON line for
# the block to ~/.local/state/agents/auto-mode/blocks.jsonl: the time, session, session name, folder, tool, tool input
# as JSON text cut to 2,000 characters, and reason. `agent-sweep --auto-mode` reads that file. It prints nothing, so
# the block stands. Each line goes in with one write, since several sessions append at once.
zmodload zsh/system
zmodload -F zsh/files b:zf_mkdir
log=$HOME/.local/state/agents/auto-mode/blocks.jsonl
native=$HOME/.claude/sessions/${CLAUDE_PID:-unknown}.json
[[ -r $native ]] || native=/dev/null
record=$(jq -c --rawfile native "$native" '{
  time: (now | todate),
  session: .session_id,
  name: (($native | fromjson? | .name?) // null),
  cwd,
  tool: .tool_name,
  input: (.tool_input | tojson | .[:2000]),
  reason
}')
[[ -n $record ]] || exit 1
zf_mkdir -p -m 700 ${log:h} && sysopen -a -o creat -m 600 -u file "$log" && syswrite -o $file -- "$record"$'\n' || exit 1
