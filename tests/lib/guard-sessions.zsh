# Sourced by the tests of heavy-guard.sh's command rules (command-rules.sh, command-rules.jq and dependencies.jq), with
# repo_root set: pipes PreToolUse events into the hooks
# with a scratch HOME holding a leads.json, spawn records, Claude session records, a child session's note and approvals,
# and checks each decision.
guard="$repo_root/.claude/hooks/heavy-guard.sh"
manifest_guard="$repo_root/.claude/hooks/manifest-guard.sh"
approve="$repo_root/scripts/approve-install.sh"
source "$repo_root/tests/lib/json-strings.zsh"
failures=0

fake=$(mktemp -d)
trap 'rm -rf "$fake"' EXIT
project=$fake/project
mkdir -p $fake/.local/share/agents/current $fake/.local/state/agents/bossman-deputies $fake/.claude/sessions \
  $fake/notes/project/s-boss/started $fake/notes/project/s-other/started $fake/.npm/_npx/abc/node_modules/playwright \
  $project/node_modules/.bin
print -r -- '{"Bossman": {"parent": null, "sessions": ["Social"], "owns": []}, "Bossman Pro": {"parent": "Bossman", "owns": ["~/Code/dotfiles"]}, "Queen": {"parent": "Bossman", "owns": ["~/Code/QueenspawnGames"]}}' \
  >$fake/.local/share/agents/current/leads.json
print -rl -- '{"session":"s-worker","spawner":{"name":"Bossman Pro","cwd":"/x"}}' \
  '{"session":"s-queen","spawner":{"name":"Bossman","cwd":"/x"}}' \
  '{"session":"s-queens-worker","spawner":{"name":"Queen 2","cwd":"/x"}}' \
  '{"session":"s-review-worker","spawner":{"name":"cw review","cwd":"'$fake'/Code/QueenspawnGames/queen"}}' \
  '{"session":"s-card-worker","spawner":{"name":"Dialog to card","cwd":"'$fake'/Code/agents"}}' \
  '{"session":"s-social","spawner":{"name":"Bossman Pro","cwd":"/x"}}' \
  '{"session":"s-popups","spawner":{"name":"Bossman Pro","cwd":"/x"}}' >$fake/.local/state/agents/spawned-sessions.jsonl
print -r -- '{"session":"s-deputys-worker","spawner":{"name":"Bossman","cwd":"/x"}}' >$fake/.local/state/agents/bossman-deputies/9.spawns.jsonl
typeset -A pid_of
pid=1
for session name in s-worker 'Worker one' s-queen 'Queen 2' s-boss 'Bossman Pro' s-tyler "Tyler's own" s-child 'Child job' \
  s-queens-worker 'Gate keeper' s-root Bossman s-deputys-worker 'Deputy help' s-review-worker Reviewer s-card-worker 'Card job' \
  s-social Social s-popups 'Popup worker'; do
  jq -nc --argjson pid $pid --arg session $session --arg name $name '{pid: $pid, sessionId: $session, name: $name}' >$fake/.claude/sessions/$pid.json
  pid_of[$session]=$pid
  ((pid++))
done
: >$fake/notes/project/s-boss/started/s-child.1a2b3c
print -r -- '{"name": "playwright"}' >$fake/.npm/_npx/abc/node_modules/playwright/package.json
mkdir -p $fake/.npm/_npx/abc/node_modules/playwright-core
print -r -- '{"name": "playwright-core"}' >$fake/.npm/_npx/abc/node_modules/playwright-core/package.json
print -r -- $'{\n  "dependencies": {\n    "playwright": "1.66.0"\n  },\n  "_npx": {\n    "packages": [\n      "playwright@1.66.0"\n    ]\n  }\n}' >$fake/.npm/_npx/abc/package.json
print -r -- '#!/bin/sh' >$project/node_modules/.bin/localtool
chmod +x $project/node_modules/.bin/localtool
print -r -- $'[package]\nname = "demo"\nversion = "0.1.0"\n\n[dependencies]\nserde = "1"\nmine = { path = "../mine" }\n\n[workspace.dependencies]\nanyhow = "1"' >$project/Cargo.toml
print -r -- '{"name": "demo", "dependencies": {"react": "^18.0.0"}, "devDependencies": {"vitest": "^3.0.0"}}' >$project/package.json
print -r -- $'// swift-tools-version: 6.0\nlet package = Package(name: "Demo", dependencies: [\n    .package(url: "https://github.com/apple/swift-argument-parser", from: "1.5.0"),\n])' >$project/Package.swift
print -r -- $'tap "homebrew/core"\nbrew "jq"\ncask "ghostty"' >$project/Brewfile
print -r -- $'[project]\nname = "demo"\ndependencies = [\n    "listed-http>=2.31",\n    "Listed_Web[async]==3.0",\n]\n\n[dependency-groups]\ndev = ["listed-test>=8", {include-group = "lint"}]\n\n[tool.ruff]\nselect = ["ruff-only-setting"]' >$project/pyproject.toml
print -r -- $'Listed.Formatter==24.1\n# a comment\nZope.Interface>=5' >$project/requirements-dev.txt
mkdir -p $fake/homebrew/Cellar/installed-formula $fake/homebrew/Caskroom/installed-cask $fake/homebrew/lib/node_modules/installed-cli \
  $fake/homebrew/lib/node_modules/@scope/installed-cli $fake/Library/pnpm/global/5/node_modules/installed-pnpm-cli \
  $fake/.bun/install/global/node_modules/installed-bun-cli $fake/.config/yarn/global/node_modules/installed-yarn-cli \
  $fake/.local/share/uv/tools/installed-uv-tool $fake/.local/pipx/venvs/installed-pipx \
  $fake/homebrew/lib/ruby/gems/3.4.0/gems/installed-gem-1.2.3 $fake/go/bin $fake/.cargo $fake/homebrew/Cellar/installed-formula/1.0 \
  $fake/homebrew/Cellar/tapped-formula/2.0 $fake/homebrew/Caskroom/installed-cask/.metadata $fake/bin
print -r -- '{"source": {"tap": "homebrew/core", "spec": "stable"}}' >$fake/homebrew/Cellar/installed-formula/1.0/INSTALL_RECEIPT.json
print -r -- '{"source": {"tap": "someone/tap"}}' >$fake/homebrew/Cellar/tapped-formula/2.0/INSTALL_RECEIPT.json
print -r -- '{"source": {"tap": "homebrew/cask"}}' >$fake/homebrew/Caskroom/installed-cask/.metadata/INSTALL_RECEIPT.json
print -r -- $'[v1]\n"git-crate 0.1.0 (git+https://github.com/x/git-crate#abc)" = ["gc"]\n"installed-crate 1.0.0 (registry+https://github.com/rust-lang/crates.io-index)" = ["ic"]' >$fake/.cargo/.crates.toml
print -r -- $'#!/bin/sh\n\tpath\texample.com/x/installed-go\n\tmod\texample.com/x' >$fake/go/bin/installed-go
print -r -- $'#!/bin/sh\n\tpath\texample.com/installed-go-tool/v2\n\tmod\texample.com/installed-go-tool/v2' >$fake/go/bin/installed-go-tool
print -r -- $'#!/bin/sh\n[ "$1 $2" = "version -m" ] && cat "$3"' >$fake/bin/go
chmod +x $fake/go/bin/installed-go $fake/go/bin/installed-go-tool $fake/bin/go

hook_env=(HOME=$fake CLAUDE_CODE_CHILD_NOTES_DIR=$fake/notes/project/s-other/started HOMEBREW_PREFIX=$fake/homebrew npm_config_prefix=
  PNPM_HOME= BUN_INSTALL= CARGO_HOME= UV_TOOL_DIR= PIPX_HOME= GEM_HOME= GOPATH= GOBIN= PATH=$fake/bin:$PATH)
approve_source=$approve
approve_snapshot=$fake/approver-snapshot
mkdir -p "$approve_snapshot/scripts"
cp "$approve_source" "$approve_snapshot/scripts/approve-install.sh"
ln -s "$repo_root/.claude" "$approve_snapshot/.claude"
approve=$approve_snapshot/scripts/approve-install.sh
cat >"$approve_snapshot/scripts/package_check.py" <<'PYTHON'
import json,sys
if sys.argv[-2:] != ["--accept","fixture"] or not all(x.strip() for x in sys.argv[4:8]):
    sys.exit("Missing comparison")
print(json.dumps({"manifest":sys.argv[4],"choices":[sys.argv[2],sys.argv[5]]}))
PYTHON
npm_review=(--compare "$project/package.json" other job stdlib --accept fixture)
cargo_review=(--compare "$project/Cargo.toml" other job stdlib --accept fixture)
hook_env+=(FIXTURE_IDENTITY_SOURCE=$repo_root/scripts/agent_session.py)
cat >"$approve_snapshot/scripts/agent_session.py" <<'PYTHON'
import importlib.util,os,sys
spec=importlib.util.spec_from_file_location('fixture_agent_session',os.environ['FIXTURE_IDENTITY_SOURCE'])
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
select=module.current_session
module.current_session=lambda:select(lineage=lambda:iter(()))
def emitter():
    declared=os.environ.get('FIXTURE_EMITTER')
    if declared=='none':raise module.SessionError('native emitter is unverified')
    if declared:return declared
    if os.environ.get('CODEX_THREAD_ID'):return 'codex'
    if os.environ.get('CLAUDE_PID'):return 'claude'
    raise module.SessionError('native emitter is unverified')
module.hook_harness=emitter
sys.exit(module.main())
PYTHON
mkdir -p $fake/.local/share/agents/current/lib $fake/.local/share/agents/current/bossman/bin
cat >$fake/.local/share/agents/current/lib/runtime_sessions.py <<'PYTHON'
import json,os
from pathlib import Path

def recovery_process(tool,pid):
    source=Path.home()/'.claude/sessions'/f"{os.environ.get('CLAUDE_PID','')}.json"
    if tool!='codex' or not source.exists():return None
    row=json.loads(source.read_text())
    return {'session_id':row['sessionId'],'session_name':row.get('name',''),'directory':str(Path.home()/'project')}
PYTHON
jq -n '{"s-root":{sessionId:"s-root",name:"Bossman",harness:"codex",worker:false,registeredLead:"Bossman"},"s-boss":{sessionId:"s-boss",name:"Bossman Pro",harness:"codex",worker:false,registeredLead:"Bossman Pro"},"s-queen":{sessionId:"s-queen",name:"Queen 2",harness:"codex",worker:false,registeredLead:"Queen"},"s-worker":{sessionId:"s-worker",name:"Native caller fixture",harness:"codex",parentSessionId:"s-boss",worker:true,managingLead:{sessionId:"s-boss",harness:"codex",registeredLead:"Bossman Pro"}},"s-popups":{pid:12,sessionId:"s-popups",name:"Popup worker"}}' >$fake/native-sessions.json
print -r -- '{"nodes":[{"host":"local","records":{}}],"degraded":[]}' >$fake/session-hosts.json
cat >$fake/.local/share/agents/current/bossman/bin/leads <<'SCRIPT'
#!/bin/sh
case "$1" in
  resolve-hook)
    own=$(jq -er --arg scope "$2" --arg turn "$3" '.[$turn] | select(.scope==$scope) | .session' "$HOME/native-turns.json") || exit 75
    "$0" resolve "$own" --harness codex | jq --arg scope "$2" --arg turn "$3" '. + {hookScopeSessionId:$scope,hookTurnId:$turn}'
    ;;
  sessions)
    if [ "${2:-}" = --hosts ]; then
      cat "$HOME/session-hosts.json"
    else
      jq -s '.[0] as $native | (.[1:] | map({key: .sessionId, value: .}) | from_entries) + $native' "$HOME/native-sessions.json" "$HOME"/.claude/sessions/*.json
    fi
    ;;
  resolve|session) jq -e --arg id "$2" --arg harness "${4:-}" --slurpfile spawns "$HOME/.local/state/agents/spawned-sessions.jsonl" '.[$id] // empty | . as $record | ($spawns | map(select(.session==$id)) | last // {}) as $spawn | $record + {worker:($spawn.worker // $record.worker),starterSessionId:$spawn.spawner.sessionId,starterHarness:$spawn.spawner.harness} | select($harness=="" or .harness==$harness)' "$HOME/native-sessions.json" ;;
  *) exit 2 ;;
esac
SCRIPT
chmod +x $fake/.local/share/agents/current/bossman/bin/leads

tool_event() {
  json_strings "$1" "$3" "$project"
  print -r -- '{"hook_event_name":"PreToolUse","transcript_path":"/dev/null","tool_name":'$reply[1]',"tool_input":'$2',"session_id":'$reply[2]',"cwd":'$reply[3]${4:-}'}'
}

shell_event() {
  local turn=''
  [[ $1 != 00000000-* ]] || turn=',"turn_id":"turn-'$1'"'
  json_strings "$2"
  tool_event Bash '{"command":'$reply[1]'}' $1 $turn
}

denial_opening='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"'
denial_closing='"}}'

# decide HOOK EVENT SESSION_ENV HOST: the hook's decision for the event, run as a session whose environment names
# SESSION_ENV (a Claude hook's own session, or the Claude session that started a Codex one) on the Mac named HOST.
decide() {
  local out reason harness=${5:-claude}
  local -a inherited_native
  [[ -z ${6:-} ]] || inherited_native=(GROK_SESSION_ID=$6)
  [[ "$2" != *'"turn_id"'* ]] || harness=codex
  out=$(print -r -- $2 | env -u GROK_SESSION_ID -u CODEX_THREAD_ID -u CLAUDE_CODE_SESSION_ID $hook_env $inherited_native CLAUDE_PID=${pid_of[$3]:-} HOSTNAME=${4:-Tylers-MacBook-Air} $1 --harness $harness)
  reason=${${out#$denial_opening}%$denial_closing}
  if [[ -z $out ]]; then
    print allow
  elif [[ $out == "$denial_opening$reason$denial_closing" && $reason != *[\"\\[:cntrl:]]* ]]; then
    print -r -- "deny: $reason"
  else
    print -r -- "not one valid denial: $out"
  fi
}

report() {
  local expected=$1 got=$2 label=$3 shown_by_grok
  # Grok cuts a hook's reason at 256 characters, so everything before the lead's exact command must fit in it.
  shown_by_grok=${${got#deny: }%%The lead runs: *}
  [[ $shown_by_grok != compare-packages* ]] || shown_by_grok=${shown_by_grok%%. Ask *}
  if [[ $got == deny:* ]] && (( ${#shown_by_grok} >= 256 )); then
    print -u2 -- "not ok - $label: ${#shown_by_grok} characters before the lead's command, past the 256 Grok shows: $got"
    ((failures++))
    return
  fi
  if [[ $expected == allow && $got == allow ]] || [[ $expected != allow && $got == deny:*"$expected"* ]]; then
    print -- "ok - $label"
  else
    print -u2 -- "not ok - $label: expected [$expected], got [$got]"
    ((failures++))
  fi
}

# check EXPECTED SESSION COMMAND [HOST [STARTER]]: EXPECTED is allow, or text the denial holds.
check() {
  local got
  got=$(decide $guard "$(shell_event $2 $3)" ${5:-$2} ${4:-})
  report $1 $got "$2: $3"
}

check_denial() {
  local session=$1 command=$2 got expected
  shift 2
  got=$(decide $guard "$(shell_event $session $command)" $session)
  for expected; do
    report $expected $got "$session: $command"
  done
}

approve_as() {
  local caller_pid=$1
  shift
  if [[ -n $caller_pid ]]; then
    env -u CODEX_THREAD_ID -u GROK_SESSION_ID $hook_env CLAUDE_PID=$caller_pid $approve "$@" 2>&1
  else
    env -u CODEX_THREAD_ID -u GROK_SESSION_ID $hook_env CLAUDE_PID=7 $approve "$@" 2>&1
  fi
}

edit_event() {
  json_strings "$3" "$4" "$5"
  if [[ $2 == Write ]]; then
    tool_event Write '{"file_path":'$reply[1]',"content":'$reply[3]'}' "$1"
  else
    tool_event "$2" '{"file_path":'$reply[1]',"old_string":'$reply[2]',"new_string":'$reply[3]'}' "$1"
  fi
}
check_edit() {
  local got
  got=$(decide $manifest_guard "$(edit_event "$2" "$3" "$4" "$5" "$6")" ${7:-$2})
  report $1 $got "$2: $3 ${4:t}: ${6//$'\n'/ }"
}
patch_event() {
  json_strings "$2"
  tool_event apply_patch '{"command":'$reply[1]'}' $1
}

