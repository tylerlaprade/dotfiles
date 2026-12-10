#!/usr/bin/env zsh
# Tests for .claude/hooks/failed-command-guard.sh, through heavy-guard.sh for shell commands and run directly for
# publish and deploy tools: pipes PreToolUse events naming a fixture transcript into each hook and checks that a
# commit, push, publish or deploy is held after a failed command and allowed after a passing one.
# Run by hand: tests/failed-command-guard.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
heavy_guard="$repo_root/.claude/hooks/heavy-guard.sh"
direct_guard="$repo_root/.claude/hooks/failed-command-guard.sh"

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
expect allow "$heavy_guard" "$(shell_event 'git log --grep push' failed)" 'git log mentioning push'
expect allow "$heavy_guard" "$(shell_event 'git commit-tree HEAD^{tree}' failed)" 'git commit-tree'
expect allow "$heavy_guard" "$(jq -nc '{hook_event_name:"PreToolUse",tool_name:"Bash",session_id:"failed-command-fixture",tool_input:{command:"git commit -m x"}}')" 'an event without a transcript'

deploy=mcp__codex_apps__sites_save_version_and_deploy_private
expect "Before $deploy," "$direct_guard" "$(tool_event $deploy failed)" 'a deploy tool after a failed command'
expect 'Before mcp__claude-artifacts__publish_files,' "$direct_guard" "$(tool_event mcp__claude-artifacts__publish_files failed)" 'a publish tool after a failed command'
expect allow "$direct_guard" "$(tool_event $deploy passed)" 'a deploy tool after a passing command'
expect allow "$direct_guard" "$(tool_event mcp__codex_apps__sites_get_deployment_status failed)" 'a deployment status read'

(( failures == 0 )) || exit 1
