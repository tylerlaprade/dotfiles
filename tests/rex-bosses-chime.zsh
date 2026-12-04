#!/usr/bin/env zsh
# Tests for .claude/hooks/rex-bosses-chime.sh and its Lua: the hook leaves every pane outside Rex's Bosses session on
# builtins, and its Stop half reads a transcript's last turn correctly. The transcript cases run the Lua through rex
# in the pane running the test, with marks arranged so no tab is muted or unmuted, and are skipped outside Rex.
# Run by hand: tests/rex-bosses-chime.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/rex-bosses-chime.sh"
pane_block=${REX_BLOCK:-}
failures=0

root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
state_dir=$root/.local/state/agents/rex-bosses-chime
mkdir -p "$state_dir"

pass() { print -- "ok - $1"; }
fail() { print -u2 -- "not ok - $1"; (( failures++ )); }

check_exit() {
  local name="$1" expected="$2"
  shift 2
  local output
  output=$(print -r -- '{}' | "$@" 2>&1)
  local code=$?
  [[ $code == "$expected" && -z $output ]] && pass "$name" || fail "$name: exit $code, output [$output]"
}

check_exit 'outside Rex' 0 env -u REX_BLOCK HOME="$root" "$hook" stop
check_exit 'no Bosses list yet' 0 env HOME="$root" REX_BLOCK=block:outside "$hook" stop
print -- block:a-boss > "$state_dir/bosses"
check_exit 'pane outside Bosses' 0 env HOME="$root" REX_BLOCK=block:a-worker "$hook" stop
check_exit 'Bosses pane resumes nothing unmuted' 0 env HOME="$root" REX_BLOCK=block:a-boss "$hook" resume

if [[ -z $pane_block ]]; then
  print -- "skip - transcript cases need a Rex pane"
  exit $(( failures > 0 ))
fi

print -- "$pane_block" > "$state_dir/bosses"
pane=$state_dir/${pane_block#block:}
transcript=$root/transcript.jsonl

message() { print -r -- "{\"parentUuid\":\"p\",\"isSidechain\":false,$1,\"uuid\":\"u\"}"; }
turn_start() { message "\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"hi\"},\"origin\":{\"kind\":\"$2\"},\"turnOrigin\":\"$1\""; }
reply() { message '"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"done"}]}'; }
tool_result() { message '"type":"user","message":{"role":"user","content":[{"tool_use_id":"t","type":"tool_result","content":"\"turnOrigin\":\"human\""}]}'; }
queued() { message "\"type\":\"attachment\",\"attachment\":{\"type\":\"queued_command\",\"prompt\":\"also\",\"origin\":{\"kind\":\"$1\"}}"; }
turn_end() { message '"type":"system","subtype":"turn_duration","durationMs":5'; }
bookkeeping() { print -r -- '{"type":"last-prompt","lastPrompt":"hi"}'; }
compact_summary() { message "\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"summary\"},\"isCompactSummary\":true,\"turnOrigin\":\"$1\""; }

check_turn() {
  local name="$1" expected="$2"
  rm -f -- "$pane.pending" "$pane.muted"
  [[ $expected == quiet ]] && : > "$pane.muted"
  local output
  output=$(jq -nc --arg t "$transcript" '{hook_event_name:"Stop",transcript_path:$t}' | HOME=$root REX_BLOCK=$pane_block "$hook" stop 2>&1)
  local code=$?
  local got=quiet
  [[ -e $pane.pending ]] && got=chime
  [[ $code == 0 && $got == "$expected" && -z $output ]] && pass "$name" || fail "$name: expected $expected, got $got, exit $code, output [$output]"
}

{ turn_start human human; reply; turn_end; turn_start peer peer; bookkeeping; tool_result; reply; } > "$transcript"
check_turn 'peer turn after a human one' quiet

{ turn_start peer peer; reply; turn_end; turn_start human human; bookkeeping; tool_result; reply; } > "$transcript"
check_turn 'typed turn' chime

{ turn_start task_notification task-notification; tool_result; queued human; tool_result; reply; } > "$transcript"
check_turn 'notification turn with a typed message queued into it' chime

{ turn_start peer peer; tool_result; queued peer; queued task-notification; reply; } > "$transcript"
check_turn 'peer turn with peer messages queued into it' quiet

{ reply; turn_end; turn_start human human; bookkeeping; turn_start peer peer; reply; } > "$transcript"
check_turn 'typed and peer prompts starting one turn' chime

{ turn_start peer peer; reply; turn_end; compact_summary human; tool_result; reply; } > "$transcript"
check_turn 'compaction summary repeating an old human origin' quiet

{ turn_start scheduled scheduled; reply; } > "$transcript"
check_turn 'scheduled turn' quiet

exit $(( failures > 0 ))
