#!/usr/bin/env zsh
repo_root="${0:A:h:h}"
source "$repo_root/tests/lib/output-and-status.zsh"
hook="$repo_root/.claude/hooks/auto-mode-block.sh"
failures=0
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
log=$root/.local/state/agents/auto-mode/blocks.jsonl
mkdir -p "$root/.claude/sessions"
print -r -- '{"name":"Kid tabs"}' > "$root/.claude/sessions/41.json"
print -r -- '{"name":' > "$root/.claude/sessions/42.json"
zmodload zsh/stat
pass() { print -- "ok - $1"; }
fail() { print -u2 -- "not ok - $1"; (( failures++ )); }
check() { [[ $2 == "$3" ]] && pass "$1" || fail "$1: got [$2], wanted [$3]"; }
blocked() {
  jq -cn --arg command "$1" '{session_id: "worker", cwd: "/work", hook_event_name: "PermissionDenied", permission_mode: "auto",
    tool_name: "Bash", tool_input: {command: $command}, reason: "[Production Deploy]"}'
}
output_and_status env HOME=$root CLAUDE_PID=41 "$hook" <<< "$(blocked 'make deploy')"
check 'a block leaves the denial as it was' "$code:$output" '0:'
check 'a block is one line with its session, input and reason' \
  "$(jq -c '[.session, .name, .cwd, .tool, .input, .reason]' "$log")" \
  '["worker","Kid tabs","/work","Bash","{\"command\":\"make deploy\"}","[Production Deploy]"]'
check 'the time is recent' "$(jq '(.time | fromdate) as $at | now - $at < 60' "$log")" true
check 'only the owner reads the log' "$(( [##8] $(zstat +mode "$log") & 8#777 ))" 600
blocked "${(l:9000::x:)}" | HOME=$root CLAUDE_PID=42 "$hook"
check 'a long input is cut and an unreadable session record costs only the name' \
  "$(tail -1 "$log" | jq -c '[(.input | length), .name]')" '[2000,null]'
for number in {1..20}; do blocked "${(l:1900::y:)}$number" | HOME=$root "$hook" & done
wait
check 'blocks from many sessions at once stay whole lines' "$(jq -s length "$log")" 22
exit $(( failures > 0 ))
