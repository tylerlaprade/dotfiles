#!/usr/bin/env zsh
set -euo pipefail

repo_root=${0:A:h:h}
fixture=$(mktemp -d) || [[ -d $fixture ]]
trap 'rm -rf "$fixture"' EXIT
cat > "$fixture/provider.py" <<'PY'
import json
import sys

json.load(sys.stdin)
assert sys.argv[1:] == ['--rewrite']
print('selector-reached')
PY

original="queue_calls=\$HOME/.local/share/agents/current/lib/queue_calls.py"
replacement="queue_calls=$fixture/provider.py"
hook=$(<"$repo_root/.claude/hooks/heavy-guard.sh")
[[ $hook == *$original* ]]
print -r -- "${hook/$original/$replacement}" > "$fixture/guard.sh"
cp "$repo_root/.claude/hooks/command-rules.sh" "$fixture/command-rules.sh"
cp "$repo_root/.claude/hooks/session-store-guard.sh" "$fixture/session-store-guard.sh"

offered() {
  print -r -- "$1" | bash "$fixture/guard.sh" >"$fixture/stdout" 2>"$fixture/stderr" || return $?
  guard_result=$(<"$fixture/stdout")
  [[ ! -s "$fixture/stderr" ]] || {
    cat "$fixture/stderr" >&2
    print -u2 -- 'Guard fixture wrote unexpected stderr'
    return 1
  }
}

for command in \
  'node -e '\''import {createQueueClient} from "./scripts/queue-client.mjs"'\' \
  'cat ./scripts/queue-client.mjs' \
  'node --check ./scripts/queue-client.mjs'; do
  event=$(jq -nc --arg command "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$command}}') || [[ -n $event ]]
  offered "$event"
  [[ $guard_result == selector-reached ]] || { print -u2 -- "Selector missed: $command"; exit 1; }
done

for command in 'pwd' 'node --check ./ordinary.mjs'; do
  event=$(jq -nc --arg command "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$command}}') || [[ -n $event ]]
  offered "$event"
  [[ -z $guard_result ]] || { print -u2 -- "Ordinary command invoked queue provider: $command"; exit 1; }
done

print -r -- 'printf "controlled fixture prerequisite error\n" >&2' \
  'check_session_stores() { :; }' > "$fixture/session-store-guard.sh"
set +e
offered "$event" 2>"$fixture/negative.stderr"
negative_status=$?
set -e
if [[ $negative_status == 0 ]]; then
  print -u2 -- 'Fixture accepted a dependency error as an ordinary-command pass'
  exit 1
fi
grep -qF 'controlled fixture prerequisite error' "$fixture/negative.stderr"
print 'queue client selector controls passed'
