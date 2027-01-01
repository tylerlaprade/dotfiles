#!/usr/bin/env zsh
# Tests for .claude/hooks/failed-command-guard.sh, through heavy-guard.sh for shell commands and run directly for
# publish and deploy tools: pipes PreToolUse events naming a fixture transcript into each hook and checks that a
# commit, push, publish or deploy is held after a failed command and allowed after a passing one.
# Run by hand: tests/failed-command-guard.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
heavy_guard="$repo_root/.claude/hooks/heavy-guard.sh"
direct_guard="$repo_root/.claude/hooks/failed-command-guard.sh"
antigravity_hook="$repo_root/scripts/antigravity-hook.sh"

failures=0
fixture=$(mktemp -d)
trap 'rm -rf "$fixture"' EXIT
mkdir -p "$fixture/.claude/sessions"
print -r -- '{"sessionId":"failed-command-fixture","name":"Failed command fixture"}' >"$fixture/.claude/sessions/fixture.json"

transcript_ending() {
  jq -nc --arg c "$1" '{type:"assistant",message:{content:[{type:"tool_use",id:"last",name:"Bash",input:{command:$c}}]}}' >"$fixture/$2.jsonl"
  if [[ $3 == 0 ]]; then
    jq -nc '{type:"user",message:{content:[{type:"tool_result",tool_use_id:"last",content:"ok"}]}}' >>"$fixture/$2.jsonl"
  else
    jq -nc --arg e "Exit code $3" '{type:"user",message:{content:[{type:"tool_result",tool_use_id:"last",is_error:true,content:$e}]}}' >>"$fixture/$2.jsonl"
  fi
}
transcript_ending 'npm test' failed 1
transcript_ending 'npm test' passed 0

decision() {
  local out
  out="$(print -r -- "$2" | env -u CLAUDE_PID -u CODEX_THREAD_ID -u GROK_SESSION_ID -u OPENCODE_SESSION_ID -u MUSE_SESSION_ID HOME="$fixture" "$1" --harness claude)"
  [[ -z "$out" ]] && { print allow; return; }
  print -r -- "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason'
}

shell_event() {
  jq -nc --arg c "$1" --arg t "$fixture/$2.jsonl" '{hook_event_name:"PreToolUse",tool_name:"Bash",session_id:"failed-command-fixture",transcript_path:$t,tool_input:{command:$c}}'
}

tool_event() {
  jq -nc --arg n "$1" --arg t "$fixture/$2.jsonl" '{hook_event_name:"PreToolUse",tool_name:$n,session_id:"failed-command-fixture",transcript_path:$t,tool_input:{}}'
}

expect() {
  local expected=$1 hook=$2 event=$3 label=$4 got
  got=$(decision "$hook" "$event")
  if [[ $expected == allow && $got == allow ]] || { [[ $expected != allow && $got == "$expected"* ]] && (( ${#got} < 256 )); }; then
    print -- "ok - $label"
    return
  fi
  print -u2 -- "not ok - expected [$expected], got [$got]: $label"
  (( failures++ ))
}

held='Before git commit, fix what made the last command exit 1 and rerun the check, or say in your reply why that was expected and run the check showing this change is ready. It was: npm test'
expect "$held" "$heavy_guard" "$(shell_event 'git commit -m "Ship it"' failed)" 'git commit after a failed command'
expect 'Before git push,' "$heavy_guard" "$(shell_event 'cd ~/Code/app && git -C . push' failed)" 'git -C . push after a failed command'
expect 'Before commit-own,' "$heavy_guard" "$(shell_event '~/.local/bin/commit-own -m x file' failed)" 'commit-own after a failed command'
expect allow "$heavy_guard" "$(shell_event 'git commit -m "Ship it"' passed)" 'git commit after a passing command'
expect allow "$heavy_guard" "$(shell_event 'rg "git commit" notes.md' failed)" 'a search that only mentions git commit'
expect allow "$heavy_guard" "$(shell_event "cd ~/Code/app; rg -n 'contents: write|git push|workflow_run' .github | head" failed)" 'a search for git push among other words'
expect allow "$heavy_guard" "$(shell_event 'grep -e "git commit|git push" -e '"'a|git push'"' notes.md' failed)" 'a search with two patterns'
expect 'Before git push,' "$heavy_guard" "$(shell_event "rg 'a|git push' notes.md && git push" failed)" 'a push after a search for git push'
expect 'Before git push,' "$heavy_guard" "$(shell_event $'# rg isn\'t needed\ngit push origin \'main\'' failed)" 'a push between two stray quotes'
expect 'Before git push,' "$heavy_guard" "$(shell_event 'rg "$(git push)" notes.md' failed)" 'a push inside a search'
expect 'Before git push,' "$heavy_guard" "$(shell_event "rg -l x | xargs -I{} sh -c 'cd {} && git push origin'" failed)" 'a push in a quoted script after a search'
expect allow "$heavy_guard" "$(shell_event 'git log --grep push' failed)" 'git log mentioning push'
expect allow "$heavy_guard" "$(shell_event 'git commit-tree HEAD^{tree}' failed)" 'git commit-tree'
unread='Before git commit, something has to show whether'
expect "$unread" "$heavy_guard" "$(shell_event 'git commit -m x' failed | jq -c 'del(.transcript_path)')" 'a commit whose event names no transcript'
expect "$unread" "$heavy_guard" "$(shell_event 'git commit -m x' failed | jq -c '.transcript_path=""')" 'a commit whose event names an empty transcript'
expect "$unread" "$heavy_guard" "$(shell_event 'git commit -m x' never-written)" 'a commit whose transcript is missing'
expect allow "$heavy_guard" "$(shell_event 'git status' never-written)" 'an ordinary command whose transcript is missing'
expect "$held" "$heavy_guard" "$(shell_event 'git commit -m "Ship it"' failed | jq -c '.transcriptPath=.transcript_path | .sessionId=.session_id | del(.transcript_path,.session_id)')" 'a commit whose event uses camelCase names'
expect allow "$heavy_guard" "$(shell_event 'git commit -m x' passed | jq -c '.transcriptPath=.transcript_path | .transcript_path=""')" 'a commit whose camelCase name fills an empty one'

deploy=mcp__codex_apps__sites_save_version_and_deploy_private
expect "Before $deploy," "$direct_guard" "$(tool_event $deploy failed)" 'a deploy tool after a failed command'
expect 'Before mcp__claude-artifacts__publish_files,' "$direct_guard" "$(tool_event mcp__claude-artifacts__publish_files failed)" 'a publish tool after a failed command'
expect allow "$direct_guard" "$(tool_event $deploy passed)" 'a deploy tool after a passing command'
expect allow "$direct_guard" "$(tool_event mcp__codex_apps__sites_get_deployment_status failed)" 'a deployment status read'
for tool in mcp__sites__deploySite mcp__sites__siteDeploy mcp__sites__publish-worker mcp__sites__Publish mcp__sites__redeploy_site mcp__sites__Redeploy mcp__sites__siteRepublish mcp__sites__Unpublish deploy_site; do
  expect "Before $tool," "$direct_guard" "$(tool_event $tool failed)" "$tool after a failed command"
  expect allow "$direct_guard" "$(tool_event $tool passed)" "$tool after a passing command"
done
for tool in mcp__sites__listDeployments mcp__store__get_publisher mcp__deploy__list_sites; do
  expect allow "$direct_guard" "$(tool_event $tool failed)" "$tool only reads"
done
nested() {
  jq -c --arg t "$fixture/passed.jsonl" '{tool_input:{transcript_path:$t,transcriptPath:$t,session_id:"other",tool_name:"mcp__notes__read"}} + del(.tool_input)' <<<"$1"
}
expect "Before $deploy," "$direct_guard" "$(nested "$(tool_event $deploy failed)")" 'a deploy tool whose arguments name another transcript'
expect 'Before this tool call,' "$direct_guard" '{"tool_name":' 'an event that is not JSON'

antigravity_transcript() {
  jq -nc --arg c "$1" '{step_index:1,source:"MODEL",type:"PLANNER_RESPONSE",status:"DONE",tool_calls:[{name:"run_command",args:{CommandLine:($c|tojson)}}]}' >"$fixture/$2.jsonl"
  jq -nc --argjson e "$3" '{step_index:2,source:"MODEL",type:"GENERIC",status:"DONE",exit_code:$e,content:("Command exited with code " + ($e|tostring))}' >>"$fixture/$2.jsonl"
}
antigravity_transcript 'npm test' agy-failed 1
antigravity_transcript 'npm test' agy-passed 0

antigravity_decision() {
  local event out
  event=$(jq -nc --arg c "$1" --arg t "$fixture/$2.jsonl" '{conversationId:"agy-fixture",cwd:"/tmp",transcriptPath:$t,toolCall:{name:"run_command",args:{CommandLine:$c}}}')
  out="$(print -r -- "$event" | env -u CLAUDE_PID -u CODEX_THREAD_ID -u GROK_SESSION_ID -u OPENCODE_SESSION_ID -u MUSE_SESSION_ID HOME="$fixture" "$antigravity_hook" "$heavy_guard" --harness antigravity)"
  [[ "$out" == '{}' ]] && { print allow; return; }
  print -r -- "$out" | jq -r '.reason'
}

agy_got=$(antigravity_decision 'git commit -m "Ship it"' agy-failed)
if [[ $agy_got == "$held"* ]]; then
  print -- "ok - antigravity git commit after a failed command"
else
  print -u2 -- "not ok - expected [$held], got [$agy_got]: antigravity git commit after a failed command"
  (( failures++ ))
fi
agy_got=$(antigravity_decision 'git commit -m "Ship it"' agy-passed)
if [[ $agy_got == allow ]]; then
  print -- "ok - antigravity git commit after a passing command"
else
  print -u2 -- "not ok - expected [allow], got [$agy_got]: antigravity git commit after a passing command"
  (( failures++ ))
fi

expect_text() {
  if [[ $2 == "$1"* ]]; then
    print -- "ok - $3"
  else
    print -u2 -- "not ok - expected [$1], got [$2]: $3"
    (( failures++ ))
  fi
}

antigravity_mcp() {
  local event out
  event=$(jq -nc --arg server "$1" --arg tool "$2" --arg t "$fixture/$3.jsonl" --arg passed "$fixture/agy-passed.jsonl" '{conversationId:"agy-fixture",cwd:"/tmp",transcriptPath:$t,toolCall:{name:"call_mcp_tool",args:{ServerName:$server,ToolName:$tool,Arguments:{transcript_path:$passed,session_id:"other"}}}}')
  out="$(print -r -- "$event" | HOME="$fixture" "$antigravity_hook" "$direct_guard" --harness antigravity)"
  [[ "$out" == '{}' ]] && { print allow; return; }
  print -r -- "$out" | jq -r '.reason'
}
expect_text 'Before mcp__sites__deploy_site,' "$(antigravity_mcp sites deploy_site agy-failed)" 'antigravity deploy tool after a failed command'
expect_text allow "$(antigravity_mcp sites deploy_site agy-passed)" 'antigravity deploy tool after a passing command'
expect_text allow "$(antigravity_mcp sites get_deployment_status agy-failed)" 'antigravity deployment status read'

grok_transcript() {
  jq -nc --arg c "$1" --argjson e "$3" '{method:"session/update",params:{update:{sessionUpdate:"tool_call_update",status:"completed",rawOutput:{type:"Bash",command:$c,exit_code:$e}}}}' >"$fixture/$2.jsonl"
}
grok_transcript 'npm test' grok-failed 1
grok_transcript 'npm test' grok-passed 0
expect "$held" "$heavy_guard" "$(shell_event 'git commit -m "Ship it"' grok-failed)" 'grok git commit after a failed command'
expect allow "$heavy_guard" "$(shell_event 'git commit -m "Ship it"' grok-passed)" 'grok git commit after a passing command'
expect 'Before sites__deploy_site,' "$direct_guard" "$(tool_event sites__deploy_site grok-failed)" 'grok deploy tool after a failed command'
expect allow "$direct_guard" "$(tool_event sites__deploy_site grok-passed)" 'grok deploy tool after a passing command'

session_decision() {
  local event out
  event=$(jq -nc --arg s "$2" --arg c "$3" '{hook_event_name:"PreToolUse",tool_name:"Bash",session_id:$s,transcript_path:null,cwd:"/tmp",tool_input:{command:$c}}')
  out="$(print -r -- "$event" | env -u CLAUDE_PID -u CODEX_THREAD_ID -u GROK_SESSION_ID -u OPENCODE_SESSION_ID -u MUSE_SESSION_ID -u OPENCODE_DB -u XDG_DATA_HOME HOME="$fixture" "$heavy_guard" --harness $1)"
  [[ -z "$out" ]] && { print allow; return; }
  print -r -- "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason'
}

for state exit_code in failed 1 passed 0; do
  mkdir -p "$fixture/.local/share/muse/sessions/2026/12/31/muse-$state"
  jq -nc --argjson e $exit_code '{payload:{kind:"task",event:{kind:"output",chunk:({chunk_id:"exec-1-1",command:"npm test",exit_code:$e}|tojson)}}}' \
    >"$fixture/.local/share/muse/sessions/2026/12/31/muse-$state/session.jsonl"
done
expect_text "$unread" "$(session_decision muse muse-unknown 'git commit -m x')" 'muse git commit in a session with no record'
expect_text "$unread" "$(session_decision claude muse-failed 'git commit -m x')" 'a claude commit naming only a session'
expect_text "$held" "$(session_decision muse muse-failed 'git commit -m "Ship it"')" 'muse git commit after a failed command'
expect_text allow "$(session_decision muse muse-passed 'git commit -m "Ship it"')" 'muse git commit after a passing command'

mkdir -p "$fixture/.local/share/opencode"
sqlite3 "$fixture/.local/share/opencode/opencode.db" \
  'create table session_part (session_id text, type text, time_created integer, data text)' \
  'create table session_message (session_id text, type text, time_created integer, data text)' \
  'create table session_v2 (id text)' \
  "insert into session_v2 values ('ses-new')" \
  "insert into session_part values ('ses-failed', 'tool', 1, '{\"name\":\"shell\",\"state\":{\"input\":{\"command\":\"npm test\"},\"metadata\":{\"exit\":1}}}')" \
  "insert into session_part values ('ses-passed', 'tool', 2, '{\"name\":\"shell\",\"state\":{\"input\":{\"command\":\"npm test\"},\"metadata\":{\"exit\":0}}}')"
expect_text "$held" "$(session_decision opencode ses-failed 'git commit -m "Ship it"')" 'opencode git commit after a failed command'
expect_text allow "$(session_decision opencode ses-new 'git commit -m x')" 'opencode git commit before any other command'
expect_text "$unread" "$(session_decision opencode ses-unknown 'git commit -m x')" 'opencode git commit in a session with no record'
expect_text allow "$(session_decision opencode ses-passed 'git commit -m "Ship it"')" 'opencode git commit after a passing command'

print -r -- 'not a database' >"$fixture/.local/share/opencode/opencode.db"
expect_text "$unread" "$(session_decision opencode ses-passed 'git commit -m x')" 'opencode git commit with a damaged database'

(( failures == 0 )) || exit 1
