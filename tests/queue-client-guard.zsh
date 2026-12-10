#!/usr/bin/env zsh
set -euo pipefail

repo_root=${0:A:h:h}
fixture=$(mktemp -d)
trap 'rm -rf "$fixture"' EXIT
cat > "$fixture/provider.py" <<'PY'
import json
import sys

json.load(sys.stdin)
assert sys.argv[1:] == ['--rewrite']
print('selector-reached')
PY

original='queue_calls=$HOME/.local/share/agents/current/lib/queue_calls.py'
replacement="queue_calls=$fixture/provider.py"
hook=$(<"$repo_root/.claude/hooks/heavy-guard.sh")
[[ $hook == *$original* ]]
print -r -- "${hook/$original/$replacement}" > "$fixture/guard.sh"

for command in \
  'node -e '\''import {createQueueClient} from "./scripts/queue-client.mjs"'\' \
  'cat ./scripts/queue-client.mjs' \
  'node --check ./scripts/queue-client.mjs'; do
  event=$(jq -nc --arg command "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$command}}')
  result=$(print -r -- "$event" | bash "$fixture/guard.sh")
  [[ $result == selector-reached ]] || { print -u2 -- "Selector missed: $command"; exit 1; }
done

for command in 'pwd' 'node --check ./ordinary.mjs'; do
  event=$(jq -nc --arg command "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$command}}')
  result=$(print -r -- "$event" | bash "$fixture/guard.sh")
  [[ -z $result ]] || { print -u2 -- "Ordinary command invoked queue provider: $command"; exit 1; }
done
print 'queue client selector controls passed'
