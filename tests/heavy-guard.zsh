#!/usr/bin/env zsh
# Tests for .claude/hooks/heavy-guard.sh (heavy commands, open -a without -g,
# rex run, split or window new without --focus=false, rex server stop or
# restart without -S, claude purge): pipes shell-tool PreToolUse events
# in the Claude/Codex and Grok shapes into the hook and checks the decision
# and the command it offers or runs instead. Run by hand: tests/heavy-guard.zsh —
# exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/heavy-guard.sh"
source "$repo_root/tests/lib/json-strings.zsh"

failures=0
heavy_fixture_home=$(mktemp -d)
trap 'rm -rf "$heavy_fixture_home"' EXIT
mkdir -p "$heavy_fixture_home/.claude/sessions"
print -r -- '{"sessionId":"heavy-rule-fixture","name":"Heavy rule fixture"}' >"$heavy_fixture_home/.claude/sessions/fixture.json"

# Grok cuts a hook's denial reason at 256 characters, so everything before the corrected command must fit in it.
grok_reason_limit=256
denial_opening='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"'
denial_closing='"}}'
reason_fits() {
  local reason=${${1#$denial_opening}%%Corrected command: *}
  (( ${#reason} < grok_reason_limit )) && return
  reason=$(print -r -- "$1" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  reason=${reason%%Corrected command: *}
  (( ${#reason} < grok_reason_limit ))
}

claude_event() {
  json_strings "$1"
  REPLY='{"hook_event_name":"PreToolUse","transcript_path":"/dev/null","tool_name":"Bash",'$3'"tool_input":{"command":'$reply[1]$2'}'$4'}'
}

grok_event() {
  json_strings "$1"
  REPLY=$'{\n  "hook_event_name": "PreToolUse",\n  "transcriptPath": "/dev/null",\n  "toolName": "run_terminal_command",\n'$2$'  "toolInput": {\n    "command": '$reply[1]$'\n  }'$3$'\n}'
}

fixture_session='"session_id":"heavy-rule-fixture",'

heavy_says() {
  print -r -- "$1" | env -u CLAUDE_PID -u CODEX_THREAD_ID -u GROK_SESSION_ID -u OPENCODE_SESSION_ID -u MUSE_SESSION_ID HOME="$heavy_fixture_home" "$hook" --harness claude
}

offers() {
  local out="$1" reason=${${1#$denial_opening}%$denial_closing} before
  before=${reason%%Corrected command: *}
  json_strings "$2"
  [[ $out == "$denial_opening$reason$denial_closing" && $before != *[\"\\[:cntrl:]]* \
    && '"'${reason#*Corrected command: }'"' == "$reply[1]" ]] && (( ${#before} < grok_reason_limit ))
}

offered() {
  local out="$1" reason
  [[ -z "$out" ]] && { print allow; return; }
  reason_fits "$out" || { print "a reason too long for Grok: $out"; return; }
  reason=$(print -r -- "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason')
  print -r -- "${reason#*Corrected command: }"
}

check_whole_reason_fits() {
  local reason
  claude_event "$1" '' $fixture_session
  reason=$(print -r -- "$REPLY" | HOME="$heavy_fixture_home" "$hook" --harness claude | jq -r '.hookSpecificOutput.permissionDecisionReason // empty')
  if [[ -n "$reason" ]] && (( ${#reason} < grok_reason_limit )); then
    print -- "ok - whole reason fits Grok (${#reason}): $1"
  else
    print -u2 -- "not ok - whole reason ${#reason} characters, Grok shows $grok_reason_limit: $1: $reason"
    (( failures++ ))
  fi
}

check() {
  local expected="$1" command="$2" got event REPLY
  local -a events reply
  claude_event "$command" ',"description":"cargo build"' $fixture_session
  events=("$REPLY")
  grok_event "$command" $'  "session_id": "heavy-rule-fixture",\n'
  for event in $events "$REPLY"; do
    got="$(heavy_says "$event")"
    [[ $expected == allow && -z $got ]] || offers "$got" "$expected" && continue
    got="$(offered "$got")"
    [[ "$got" == "$expected" ]] && continue
    print -u2 -- "not ok - expected [$expected], got [$got]: $command"
    (( failures++ ))
    return
  done
  print -- "ok - $command"
}

focus_added="Added --focus=false to this command's rex run, split or window new, so the new block doesn't take Tyler's focus. Write it yourself next time."
send_checked="Ran rex send through checked-rex, which refuses words aimed at an agent's chat, where they would pass for Tyler's. Message a session with agent-send."
run_on_host_advice=" For a command's output from another Mac, use run-on-host HOST COMMAND, which opens no tab."

check_changed() {
  local expected="$1" command="$2" context="${3-$focus_added}" got shape opening REPLY
  local -a reply
  local -A events wanted_of
  claude_event "$command" ',"description":"Say \"hi\"","timeout":5000,"run_in_background":true' $fixture_session
  events[claude]=$REPLY
  claude_event "$command" '' $fixture_session'"turn_id":"turn",'
  events[codex]=$REPLY
  json_strings "$command" "$expected" "$context"
  events[grok]=$'{\n  "hookEventName": "pre_tool_use",\n  "toolName": "run_terminal_command",\n  "sessionId": "heavy-rule-fixture",\n  "toolInput": {\n    "command": '$reply[1]$',\n    "description": "a tab",\n    "background": false\n  }\n}'
  opening='{"hookSpecificOutput":{"additionalContext":'$reply[3]',"hookEventName":"PreToolUse"'
  wanted_of[claude]=$opening',"updatedInput":{"command":'$reply[2]',"description":"Say \"hi\"","run_in_background":true,"timeout":5000}}}'
  wanted_of[codex]=$opening',"permissionDecision":"allow","updatedInput":{"command":'$reply[2]'}}}'
  wanted_of[grok]=$opening',"updatedInput":{"background":false,"command":'$reply[2]',"description":"a tab"}}}'
  for shape in claude codex grok; do
    got=$(print -r -- "${events[$shape]}" | HOME="$heavy_fixture_home" "$hook" --harness "$shape")
    [[ "$(print -r -- "$got" | jq -cS .)" == "${wanted_of[$shape]}" ]] && continue
    print -u2 -- "not ok - $shape expected ${wanted_of[$shape]}, got [$got]: $command"
    (( failures++ ))
    return
  done
  print -- "ok - changed: $command"
}

unknown_fixture=$(jq -nc '{hook_event_name:"PreToolUse",tool_name:"Bash",session_id:"unknown-fixture",tool_input:{command:"npm install unapproved-fixture"}}')
unknown_decision=$(offered "$(heavy_says "$unknown_fixture")")
if [[ $unknown_decision != *'install authority is unknown'* ]]; then
  print -u2 -- "not ok - unknown native fixture must stay denied: $unknown_decision"
  (( failures++ ))
fi

check 'heavy cargo build' 'cargo build'
check 'codex-job build heavy cargo test' 'codex-job build cargo test'
check 'heavy cargo test --release -- --nocapture' 'cargo test --release -- --nocapture'
check 'heavy cargo +nightly clippy --all-targets' 'cargo +nightly clippy --all-targets'
check 'heavy cargo -q t' 'cargo -q t'
check 'cd ~/Code/app && heavy cargo test 2>&1 | tail -20' 'cd ~/Code/app && cargo test 2>&1 | tail -20'
check 'heavy cargo build && heavy cargo test' 'cargo build && cargo test'
check 'heavy cargo build;heavy cargo test' 'cargo build;cargo test'
check 'RUST_LOG=debug heavy cargo run -p app' 'RUST_LOG=debug cargo run -p app'
check 'timeout 600 heavy cargo nextest run' 'timeout 600 cargo nextest run'
check '(cd app && heavy ~/.cargo/bin/cargo build)' '(cd app && ~/.cargo/bin/cargo build)'
check 'heavy xcodebuild -scheme App -destination generic/platform=iOS build' 'xcodebuild -scheme App -destination generic/platform=iOS build'
check 'heavy xcodebuild test -scheme App' 'xcodebuild test -scheme App'
check 'heavy swift test --parallel' 'swift test --parallel'
check 'heavy hex transcribe ~/clip.m4a' 'hex transcribe ~/clip.m4a'
check 'heavy /Applications/Hex.app/Contents/MacOS/hex model use cohere-transcribe' '/Applications/Hex.app/Contents/MacOS/hex model use cohere-transcribe'
check 'heavy npx playwright test' 'npx playwright test'
check 'heavy pnpm exec playwright test --workers=2' 'pnpm exec playwright test --workers=2'
check 'heavy node --test tests/menu-close.test.js' 'node --test tests/menu-close.test.js'
check 'heavy node --test-concurrency=2 --test tests/' 'node --test-concurrency=2 --test tests/'
check 'heavy npm test' 'npm test'
check 'heavy pnpm run test:e2e' 'pnpm run test:e2e'
check 'heavy npx vitest run' 'npx vitest run'
check 'heavy .venv/bin/demucs -n htdemucs song.wav' '.venv/bin/demucs -n htdemucs song.wav'
check 'heavy .venv/bin/python -m demucs song.wav' '.venv/bin/python -m demucs song.wav'
check 'heavy uv run python -m demucs song.wav' 'uv run python -m demucs song.wav'
check 'heavy ollama run llama3' 'ollama run llama3'
check $'git status\nheavy cargo test' $'git status\ncargo test'
check $'cat > notes.md <<\'EOF\'\ncargo build\nEOF\nheavy cargo test' $'cat > notes.md <<\'EOF\'\ncargo build\nEOF\ncargo test'
check $'heavy cargo test -- \'it builds\' && echo "a; cargo build" && heavy swift test' $'cargo test -- \'it builds\' && echo "a; cargo build" && swift test'

check 'open -g -a Ghostty' 'open -a Ghostty'
check 'killall Ghostty && open -g -a Ghostty' 'killall Ghostty && open -a Ghostty'
check 'open -g -n -a "Google Chrome" --args --headless' 'open -n -a "Google Chrome" --args --headless'
check '/usr/bin/open -g -a Preview ~/x.pdf; echo done' '/usr/bin/open -a Preview ~/x.pdf; echo done'
check 'checked-rex send -b 2 "`cat note`"' 'rex send -b 2 "`cat note`"'
check 'rex -S HOST server stop' 'rex server stop'
check 'rex -S HOST server restart' 'rex server restart'
check 'rex -S HOST -v server stop' 'rex -v server stop'
check 'rex -S HOST --timeout 5s server restart' 'rex --timeout 5s server restart'
check 'echo hi && rex -S HOST server stop && open -g -a Rex' 'echo hi && rex server stop && open -a Rex'
check $'git status\nrex -S HOST server restart' $'git status\nrex server restart'
check_changed 'rex run --focus=false' 'rex run'
check_changed 'rex run --focus=false -- htop' 'rex run -- htop'
check_changed 'rex -S air run --focus=false -- uptime' 'rex -S air run -- uptime' "$focus_added$run_on_host_advice"
check_changed 'rex --server air -v split --focus=false --split=below -- tail -f x' 'rex --server air -v split --split=below -- tail -f x'
check_changed 'echo go | rex split --focus=false -- cat | tail -1' 'echo go | rex split -- cat | tail -1'
check_changed 'rex split --focus=false' 'rex split'
check_changed 'checked-rex send -b block:1 "server stop"' 'rex send -b block:1 "server stop"' "$send_checked"
check_changed 'checked-rex send -b block:1 "rex run -- htop"' 'rex send -b block:1 "rex run -- htop"' "$send_checked"
check_changed 'checked-rex -S air block send --submit -b "$pane" hi' 'rex -S air block send --submit -b "$pane" hi' "$send_checked"
check_changed 'checked-rex -Sair send -b 2 hi' 'rex -Sair send -b 2 hi' "$send_checked"
check_changed 'for b in 1 2; do checked-rex send -b $b "$text"; done' 'for b in 1 2; do /opt/homebrew/bin/rex send -b $b "$text"; done' "$send_checked"
check_changed 'rex run --focus=false -- zsh && checked-rex send -b 2 ls' 'rex run -- zsh && rex send -b 2 ls' "$focus_added $send_checked"
check_changed 'rex window new --focus=false logs -- tail -f app.log' 'rex window new logs -- tail -f app.log'
check_changed '/opt/homebrew/bin/rex run --focus=false --wait -- make' '/opt/homebrew/bin/rex run --wait -- make'
check_changed 'rex run --focus=false -- printf "%s" --focus=false' 'rex run -- printf "%s" --focus=false'
check_changed $'rex hosts 2>&1 | head -5; rex -S pro run --focus=false -- zsh -lc "rg -l \'a|b\' ~/x --glob \'*.jsonl\' | xargs ls -t" 2>&1 | head -12' $'rex hosts 2>&1 | head -5; rex -S pro run -- zsh -lc "rg -l \'a|b\' ~/x --glob \'*.jsonl\' | xargs ls -t" 2>&1 | head -12' "$focus_added$run_on_host_advice"
check_changed $'cd ~/Code && rex -S "MacBook Air" run --focus=false \'jq -r "to_entries[]|.key as \\$k|\\"\\\\(.value)\\"" x.json; rex run -- y\' 2>&1' $'cd ~/Code && rex -S "MacBook Air" run \'jq -r "to_entries[]|.key as \\$k|\\"\\\\(.value)\\"" x.json; rex run -- y\' 2>&1' "$focus_added$run_on_host_advice"
check_changed $'a=$(rex run --focus=false --json -- make)\n\techo "${a#block:} $(date) é" && rex window new --focus=false logs' $'a=$(rex run --json -- make)\n\techo "${a#block:} $(date) é" && rex window new logs'
check_changed 'rex run --focus=false; rex split --focus=false' 'rex run --focus=false; rex split'

check $'# don\'t, can\'t\nrex run --focus=false -- a' $'# don\'t, can\'t\nrex run -- a'
check $'echo "say \\"hi; rex run --focus=false x\\""' $'echo "say \\"hi; rex run x\\""'
check $'echo it\\\'s what\\\'s; rex run --focus=false -- a' $'echo it\\\'s what\\\'s; rex run -- a'
check $'rex -S "$(rex hosts | jq -r ".[0]")" run --focus=false uptime' $'rex -S "$(rex hosts | jq -r ".[0]")" run uptime'
check $'cat > x.sh <<\'EOF\'\nrex run -- a\nEOF\nrex run --focus=false -- zsh x.sh' $'cat > x.sh <<\'EOF\'\nrex run -- a\nEOF\nrex run -- zsh x.sh'
check $'echo \\\nrex run --focus=false x' $'echo \\\nrex run x'
check $'echo `date`; rex run --focus=false x' $'echo `date`; rex run x'
check 'open -g -a Rex; rex run --focus=false' 'open -a Rex; rex run'
check 'heavy cargo build; rex run --focus=false' 'cargo build; rex run'
check 'rex run --focus --focus=false -- htop' 'rex run --focus -- htop'
check 'rex run --focus=false --focus=true --focus=false 2>&1 | tail -1' 'rex run --focus=false --focus=true 2>&1 | tail -1'
check 'rex -S HOST server stop; rex split --focus=false' 'rex server stop; rex split'
check 'rex --focus=true --focus=false run -- htop' 'rex --focus=true run -- htop'

check $'rex run --focus=false -- zsh -c \'"$@" >LOG 2>&1\' - npm test' $'rex run --keep-open --focus=false -- npm test'
check $'rex run --focus=false --wait -- zsh -c \'"$@" >LOG 2>&1\' - make' $'rex run --focus=false --keep-open --wait -- make'
check $'rex -S air run --focus=false -s Workers --json -- zsh -c \'"$@" >LOG 2>&1\' - uptime' $'rex -S air run -s Workers --keep-open --json -- uptime'
check $'rex run --focus --focus=false --wait -- zsh -c \'"$@" >LOG 2>&1\' - make' $'rex run --keep-open --focus --wait -- make'
check $'rex window new logs --focus=false -- zsh -c \'"$@" >LOG 2>&1\' - tail -f app.log' $'rex window new logs --focus=false --keep-open=true -- tail -f app.log'
check $'rex split --focus=false -- zsh -c \'"$@" >LOG 2>&1\' - sh -c "a; b" | tail -1' $'rex split --focus=false --keep-open -- sh -c "a; b" | tail -1'
check $'rex window new --focus=false shell' $'rex window new shell --keep-open'
check $'rex run --focus=false -- zsh -c \'"$@" >LOG 2>&1\' - a && rex run --focus=false -- zsh -c \'"$@" >LOG 2>&1\' - b' $'rex run --focus=false --keep-open -- a && rex run --focus=false --keep-open -- b'
check 'rex split --focus=false|cat' 'rex split --focus=false --keep-open|cat'
check allow $'rex run --focus=false --keep-open=false -- make'
check allow $'rex run --focus=false -- npx serve --keep-open'
review_refused="Run ~/Code/agents/bossman/bin/review-open for a Review tab with the thing itself, the question and an answer box. To move a tab that has them, run review-tab [-S host] <window>, which refuses one where Tyler has nowhere to answer."
check "$review_refused" $'rex run -s Review --focus=false --keep-open -- cat notes.md'
check allow $'rex run --session="Needs you" --focus=false --keep-open -- sudo true'
check allow $'echo "rex run --keep-open -- make"'
raw_keep_open_refused='Leave out on_completion false, or the tab never closes. Use rex run --focus=false --wait instead, which returns the exit status, and send the output to a file, which keeps even a failure'"'"'s.'
check "$raw_keep_open_refused" $'rex api call -s Workers session.new_block \'{"options":{"command":["make"],"exit":{"on_completion":false}}}\''
check "$raw_keep_open_refused" $'spec=$(jq -cn \'{label: "probe", options: {command: ["make"], exit: {on_completion: false}}}\')\nrex -S air api call -s "$s" session.new_block "$spec"'
check allow $'rex api call -s Workers session.new_block \'{"options":{"command":["make"]}}\''
check allow $'rex api call -s Workers session.new_block \'{"options":{"command":["make"],"exit":{"on_completion":true}}}\''
check "$review_refused" $'rex api call -s Review session.new_block \'{"options":{"command":["cat","notes.md"],"exit":{"on_completion":false}}}\''
check allow $'rg "on_completion: false" docs/rex.md'

check allow $'review_dir=x\nheavy cargo test'
check allow $'review_dir="$HOME/review"\nheavy cargo test\nheavy cargo build'
check allow $'python3 - <<\'PY\'\nx="body"\nPY\nreview_dir=x\nheavy cargo test'
check $'review_dir=x\nheavy cargo test' $'review_dir=x\ncargo test'
check $'python3 - <<\'PY\'\nx="body"\nPY\nreview_dir=x\nheavy cargo test' $'python3 - <<\'PY\'\nx="body"\nPY\nreview_dir=x\ncargo test'

check allow 'heavy cargo build'
check allow 'cd app && heavy cargo test 2>&1 | tail'
check allow 'heavy env RUSTFLAGS=-Dwarnings cargo clippy'
check allow 'timeout 600 heavy cargo test'
check allow 'cargo fmt --all'
check allow 'cargo search test'
check allow 'cargo metadata --format-version 1'
check allow 'cargo install --list'
check allow 'cargo install --list 2>/dev/null | grep -v "^ "'
check allow 'cargo build --help'
check allow 'cargo +nightly test -h'
check allow 'cargo --version'
check allow 'swift test --help | rg parallel'
check allow 'swift build -h'
check allow 'npx playwright test --help'
check allow 'npx vitest --help'
check allow 'node --test --help'
check allow 'ollama run --help'
check allow 'rex run --help'
check allow 'rex server restart --help'
check 'heavy swift run app --help' 'swift run app --help'
check 'heavy npm test --help' 'npm test --help'
check 'heavy bun run test -h' 'bun run test -h'
check 'heavy cargo install ripgrep' 'cargo install ripgrep'
check 'heavy cargo install --locked ripgrep' 'cargo install --locked ripgrep'
check 'cargo install --list && heavy cargo install ripgrep' 'cargo install --list && cargo install ripgrep'
check 'heavy cargo run -- --help' 'cargo run -- --help'
check allow 'xcodebuild -version'
check allow 'xcodebuild -list -project App.xcodeproj'
check allow 'xcodebuild -scheme App -showBuildSettings'
check allow 'xcodebuild -checkFirstLaunchStatus'
check allow 'xcodebuild -checkFirstLaunchStatus; echo firstLaunch=$?'
check allow '(xcodebuild -checkFirstLaunchStatus)'
check 'heavy xcodebuild build $(xcodebuild -version)' 'xcodebuild build $(xcodebuild -version)'
check allow 'xcodebuild -license check; xcodebuild -checkFirstLaunchStatus'
check allow 'xcodebuild -showComponent metalToolchain'
check allow 'xcodebuild -find clang'
check allow 'xcodebuild -scheme App -showBuildSettingsForIndex'
check 'heavy xcodebuild -runFirstLaunch' 'xcodebuild -runFirstLaunch'
check allow 'swift package resolve'
check allow 'hex history --since today'
check allow 'hex model list'
check allow 'which whisper demucs'
check allow 'rg "cargo build" docs'
check allow 'git commit -m "Run cargo test before pushing"'
check allow 'echo cargo build'
check allow 'node scripts/build.js'
check allow 'npx playwright install chromium'
check allow 'ls ~/.cargo/bin'
check allow $'cat > README.md <<\'EOF\'\n# Build\ncargo build --release\nxcodebuild test -scheme App\nEOF'
check allow $'git commit -F - <<"MSG"\nRun commands one at a time\n\nnode --test runs browsers\nMSG\ngit log -1'
check allow $'cat <<-EOF > x\nswift build\nEOF'
check allow 'cat <<< "cargo build"'
check allow $'git commit -m "Gate builds\n\ncargo test now waits"'
check allow "rg -v '^ok|^(cargo|xcodebuild|node)' out.txt"
check allow 'echo "done; cargo build"'
check allow 'X=/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild; $X -help > out.txt'
check 'heavy /Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild build' '/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild build'
check allow 'open -g -a Ghostty'
check allow 'open -ga Ghostty'
check allow 'open -a Ghostty -g'
check allow 'open ~/notes.md'
check allow 'open https://example.com'
check allow 'open -R ~/notes.md'
check allow 'killall Ghostty && open -g -a Ghostty'
check allow 'rex -S laptop server stop'
check allow 'rex server stop -S laptop'
check allow 'rex --server=laptop server restart'
check allow 'rex server status'
check allow 'rex server start'
check allow 'echo "open -a Ghostty; rex server stop"'
check allow 'rg "open -a" docs'
check allow $'cat > notes.md <<\'EOF\'\nopen -a Ghostty\nrex server stop\nEOF'
check allow 'git commit -m "Refuse rex server restart"'
check allow 'rex -S air run --focus=false'
check allow 'rex -S air run --focus=false -- uptime'
check allow 'rex split --split=below --focus=false -- htop | tail -1'
check allow 'rex --focus=false split'
check allow 'rex window new logs --focus=false -- tail -f app.log'
check allow 'echo "rex run -- htop"'
check allow 'git commit -m "Deny rex split without focus"'
check allow 'rex send-key -b block:1 enter'
check allow 'checked-rex send -b block:1 "rex send hi"'
check allow 'rex send --help'
check allow 'rg "rex send" docs'
check allow 'rex capture -b block:1 | rg run'
check allow 'rex window list'
check allow 'rex runs'

check_whole_reason_fits 'cd ~/Code/app && cargo test --release 2>&1 | tail -40'
check_whole_reason_fits 'open -n -a "Google Chrome" --args --headless'
check_whole_reason_fits 'rex -S air run --focus -- uptime'
check_whole_reason_fits 'rex run --keep-open --focus=false -- make'
check_whole_reason_fits 'rex server restart'
check_whole_reason_fits 'cargo build && open -a Ghostty'
check_whole_reason_fits 'rex server stop; cargo test'

check_purge() {
  local expected="$1" command="$2" got event REPLY
  local -a events reply
  claude_event "$command" ',"description":"Purge the probe"'
  events=("$REPLY")
  grok_event "$command"
  for event in $events "$REPLY"; do
    got="$(print -r -- "$event" | "$hook")"
    reason_fits "$got" || got="a reason too long for Grok"
    if [[ "$got" == *probe-purge* ]]; then got=deny; elif [[ -z "$got" ]]; then got=allow; fi
    [[ "$got" == "$expected" ]] && continue
    print -u2 -- "not ok - expected [$expected], got [$got]: $command"
    (( failures++ ))
    return
  done
  print -- "ok - $expected: $command"
}

check_purge deny 'claude purge -y /tmp/probe'
check_purge deny 'claude purge'
check_purge deny 'claude purge --all -y'
check_purge deny '~/.local/bin/claude purge --yes "$p" < /dev/null 2>&1 | tail -2'
check_purge deny '"$HOME/.local/bin/claude" purge -y "$P"'
check_purge deny 'command claude purge "$P" -y 2>&1 | tail -3'
check_purge deny 'cd "$S/probe" && print y | claude purge . 2>&1 | tail -1'
check_purge deny 'HOME="$H" /Users/tyler/.local/bin/claude purge "$E/proj" -y'
check_purge deny 'claude purge --dry-run a; claude purge -y b'
check_purge deny $'cat > clean.sh <<\'EOF\'\nclaude purge -y "$1"\nEOF\nbash clean.sh /tmp/probe'
check_purge deny $'python3 - <<\'EOF\'\nimport subprocess\nsubprocess.run(["claude", "purge", "-y", probe])\nEOF'
check_purge deny $'python3 - <<\'EOF\'\nsubprocess.run([CLAUDE_BINARY, "purge", "-y", str(NEUTRAL_CWD)])\nEOF'
check_purge deny "bash -c 'claude purge -y /tmp/probe'"
check_purge deny 'git commit -m "Explain claude purge"'
check_purge allow 'claude purge --dry-run /tmp/probe'
check_purge allow 'claude purge --help'
check_purge allow 'claude purge -h'
check_purge allow $'python3 - <<\'EOF\'\nsubprocess.run(["claude", "purge", "--dry-run", probe])\nEOF'
check_purge allow 'probe-purge "$P"'
check_purge allow 'claude-title purge'
check_purge allow 'echo purge'
check_purge allow 'git status --short'

# git commit --amend: HEAD must carry only the amending session's Agent-Session-Id.
amend_root=$(mktemp -d)
trap 'rm -rf "$heavy_fixture_home" "$amend_root"' EXIT
make_repo() {
  local repo="$amend_root/$1" message="$2" harness=${3-'Claude Code'}
  [[ $message != *Agent-Session-Id:* || -z $harness ]] || message+=$'\nAgent-Harness: '"$harness"
  git init -q "$repo"
  git -C "$repo" config user.name Test
  git -C "$repo" config user.email test@example.com
  print first > "$repo/file"
  git -C "$repo" add file
  GIT_CONFIG_GLOBAL="$repo_root/tests/lib/test.gitconfig" git -C "$repo" commit -q -m "$message"
}
make_repo mine $'Mine\n\nAgent-Session: Amender\nAgent-Session-Id: s-mine'
make_repo other $'Theirs\n\nAgent-Session: Durable machinery\nAgent-Session-Id: s-other'
make_repo tyler 'Tyler made this one'
make_repo shared $'Both\n\nAgent-Session-Id: s-other\nAgent-Session-Id: s-mine'
mkdir -p "$amend_root/plain"

session_events() {
  local session folder
  json_strings "$2" "$3"
  session=$reply[1] folder=$reply[2]
  claude_event "$1" '' '' ',"session_id":'$session',"cwd":'$folder
  events=("$REPLY")
  grok_event "$1" '' $',\n  "sessionId": '$session$',\n  "workspaceRoot": '$folder
  events+=("$REPLY")
}

check_amend() {
  local expected="$1" session="$2" cwd="$3" command="$4" got event REPLY
  local -a events reply
  session_events "$command" "$session" "$cwd"
  for event in $events; do
    got="$(print -r -- "$event" | "$hook" --harness claude)"
    if [[ "$expected" == allow ]]; then
      [[ -z "$got" ]] && continue
    else
      reason_fits "$got" && [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *"Make a new commit instead: "*"was made by $expected"* ]] && continue
    fi
    print -u2 -- "not ok - expected [$expected], got [$got]: $session in $cwd: $command"
    (( failures++ ))
    return
  done
  print -- "ok - amend: $session in ${cwd:t}: $command"
}

check_amend allow s-mine "$amend_root/mine" 'git commit --amend --no-edit'
check_amend 'Durable machinery' s-mine "$amend_root/other" 'git commit --amend -m "Reworded"'
check_amend 'no agent session' s-mine "$amend_root/tyler" 'git commit -q --amend --no-edit'
check_amend 'another session' s-mine "$amend_root/shared" 'git commit --amend --no-edit'
check_amend allow s-mine "$amend_root/plain" "git -C $amend_root/mine commit --amend --no-edit"
check_amend 'Durable machinery' s-mine "$amend_root/mine" "git -C $amend_root/other commit --amend --no-edit"
check_amend 'Durable machinery' s-mine "$amend_root/mine" "cd $amend_root/other && git add file && git commit --amend --no-edit"
check_amend allow s-mine "$amend_root/other" "cd $amend_root/other && cd $amend_root/mine && git commit --amend --no-edit"
check_amend 'Durable machinery' s-mine "$amend_root/mine" "git log -1 && cd \"$amend_root/other\" && git commit --amend --no-edit"
check_amend 'Amender' s-other "$amend_root/mine" 'git commit --amend --no-edit'
check_amend 'Amender' '' "$amend_root/mine" 'git commit --amend --no-edit'
check_amend 'Durable machinery' s-mine "$amend_root/other" 'git commit -m "Leave the old --amend flag out"; git log -1'
check_amend allow s-mine "$amend_root/other" 'git commit -m "Normal commit"'
check_amend allow s-mine "$amend_root/plain" 'git commit --amend --no-edit'

make_repo native-child $'Child\n\nAgent-Session: Native child\nAgent-Session-Id: native-child' Codex
make_repo native-parent $'Parent\n\nAgent-Session: Native parent\nAgent-Session-Id: native-parent' Codex
make_repo native-legacy $'Unverified old harness\n\nAgent-Session-Id: native-child' ''
make_repo native-grok $'Grok\n\nAgent-Session-Id: native-child' Grok
make_repo native-mixed $'Mixed\n\nAgent-Session-Id: native-child\nAgent-Harness: Grok' Codex
amend_elsewhere() {
  jq -nc --arg cwd "$amend_root/other" --argjson extra "$1" '{tool_name:"Bash",tool_input:({command:"git commit --amend --no-edit"}+$extra),session_id:"s-mine",transcript_path:"/dev/null",cwd:$cwd}'
}
for extra in '{"meta":{"cwd":"'$amend_root'/mine"}}' '{"meta":{"workspaceRoot":"'$amend_root'/mine"}}'; do
  got=$(amend_elsewhere "$extra" | "$hook" --harness claude)
  if [[ $got == *'was made by Durable machinery'* ]]; then
    print -- "ok - amend: arguments cannot name another folder: $extra"
  else
    print -u2 -- "not ok - amend: $extra answered [$got]"
    (( failures++ ))
  fi
done

native_home="$amend_root/native-home"
mkdir -p "$native_home/.local/share/agents/current/bossman/bin"
cat >"$native_home/.local/share/agents/current/bossman/bin/leads" <<'SCRIPT'
#!/bin/sh
if [ "$1" = resolve-hook ] && [ "$2" = native-parent ] && [ "$3" = child-turn ]; then
  printf '%s\n' '{"sessionId":"native-child","harness":"codex","name":"Native child","hookScopeSessionId":"native-parent","hookTurnId":"child-turn"}'
else
  exit 75
fi
SCRIPT
chmod +x "$native_home/.local/share/agents/current/bossman/bin/leads"
check_native_amend() {
  local expected="$1" harness="$2" turn="$3" target="$4" got event
  event=$(jq -nc --arg turn "$turn" --arg cwd "$amend_root/$target" --arg scope "$([[ $harness == codex ]] && print native-parent || print native-child)" '{hook_event_name:"PreToolUse",transcript_path:"/dev/null",tool_name:"Bash",tool_input:{command:"git commit --amend --no-edit"},session_id:$scope,turn_id:$turn,cwd:$cwd}')
  got=$(print -r -- "$event" | HOME="$native_home" "$hook" --harness "$harness")
  if [[ $expected == allow && -z $got ]] || { [[ $expected != allow && $got == *'"permissionDecision":"deny"'*"$expected"* ]] && reason_fits "$got"; }; then
    print -- "ok - native amend: $harness $turn in $target"
  else
    print -u2 -- "not ok - native amend: expected [$expected], got [$got]: $harness $turn in $target"
    (( failures++ ))
  fi
}
check_native_amend allow codex child-turn native-child
check_native_amend 'was made by Native parent' codex child-turn native-parent
check_native_amend 'own session could not be verified' codex unknown-turn native-child
check_native_amend 'no exact native turn' codex '' native-child
check_native_amend "HEAD's harness" grok '' native-child
check_native_amend "HEAD's harness" codex child-turn native-legacy
check_native_amend "HEAD's harness" codex child-turn native-mixed
check_native_amend allow grok '' native-grok

plain_home="$amend_root/plain-home"
shared="$plain_home/Code/shared"
workspace="$plain_home/Code/shared-workspace"
hand_made="$plain_home/Code/shared-by-hand"
submodule="$shared/module"
mkdir -p "$shared/sub" "$plain_home/Code/loose" "$workspace" "$hand_made" "$submodule"
git init -q "$shared"
git init -q "$amend_root/scratch"
mkdir -p "$shared/.git/worktrees/"{workspace,by-hand} "$shared/.git/modules/module"
print -r -- "gitdir: $shared/.git/worktrees/workspace" >"$workspace/.git"
print -r -- '{}' >"$shared/.git/worktrees/workspace/cw.json"
print -r -- "gitdir: $shared/.git/worktrees/by-hand" >"$hand_made/.git"
print -r -- 'gitdir: ../.git/modules/module' >"$submodule/.git"
ln -s "$shared" "$amend_root/link"

check_plain_commit() {
  local expected="$1" cwd="$2" command="$3" got event REPLY
  local -a events reply
  session_events "$command" heavy-rule-fixture "$cwd"
  for event in $events; do
    got="$(print -r -- "$event" | HOME="$plain_home" "$hook" --harness claude)"
    case $expected in
      allow) [[ -z $got ]] && continue ;;
      deny) [[ $got == *'"permissionDecision":"deny"'*'Use commit-own [-m msg | -F file] [--patch file] <path>... instead'*'git diff --no-ext-diff HEAD'* ]] && reason_fits "$got" && continue ;;
      only) [[ $got == *'"permissionDecision":"deny"'*'Add --only to git commit --allow-empty'* ]] && reason_fits "$got" && continue ;;
    esac
    print -u2 -- "not ok - plain commit expected [$expected], got [$got]: in $cwd: $command"
    (( failures++ ))
    return
  done
  print -- "ok - plain commit $expected in ${cwd#$amend_root/}: $command"
}

check_plain_commit deny "$shared" 'git commit -m "Ship it"'
check_plain_commit deny "$shared/sub" 'git add file && git commit -q -F message.txt'
check_plain_commit deny "$shared" $'git add file\ngit commit -F - <<\'EOF\'\nShip it\nEOF'
check_plain_commit deny "$shared" 'git commit -m "Ship it" -- file'
check_plain_commit deny "$shared" 'git commit -m "Leave the old --amend flag out"'
check_plain_commit deny "$shared" "bash -c 'git commit -m x'"
check_plain_commit deny "$shared" 'GIT_AUTHOR_NAME=Test git commit -m x'
check_plain_commit deny "$shared" 'GIT_INDEX_FILE=/tmp/index git read-tree HEAD; git commit -m x'
check_plain_commit deny "$shared" 'git commit -m "Explain GIT_INDEX_FILE=/tmp/index"'
check_plain_commit deny "$amend_root" 'git -C ~/Code/shared commit -m x'
check_plain_commit deny "$amend_root" 'git -C "$HOME/Code/shared" -c core.editor=true commit -m x'
check_plain_commit deny "$amend_root" 'cd ~/Code && cd shared && git commit -m x'
check_plain_commit deny "$amend_root/link" 'git commit -m x'
check_plain_commit deny "$hand_made" 'git commit -m x'
check_plain_commit deny "$submodule" 'git commit -m x'
check_plain_commit deny "$workspace" "git -C $shared commit -m x"
check_plain_commit only "$shared" 'git commit --allow-empty -m "Run CI again"'
check_plain_commit allow "$shared" 'git commit --allow-empty --only -m "Run CI again"'
check_plain_commit allow "$shared" 'git commit --dry-run'
check_plain_commit allow "$shared" 'git commit --help'
check_plain_commit allow "$workspace" 'git commit -m x'
check_plain_commit allow "$shared" "git -C $workspace commit -m x"
check_plain_commit allow "$shared" "cd $workspace && git commit -m x"
check_plain_commit allow "$amend_root/scratch" 'git commit -m x'
check_plain_commit allow "$shared" "git -C $amend_root/scratch commit -m x"
check_plain_commit allow "$shared" "(cd $amend_root/scratch && git commit -m x)"
check_plain_commit deny "$shared" "(cd $amend_root/scratch && git status); git commit -m x"
check_plain_commit allow "$shared" 'folder=$(mktemp -d); cd "$folder" && git init && git commit -m x'
check_plain_commit allow "$plain_home/Code/loose" 'git init && git commit -m x'
check_plain_commit allow "$shared" 'GIT_INDEX_FILE=/tmp/index git commit -m x'
check_plain_commit allow "$shared" 'env GIT_INDEX_FILE=/tmp/index git commit -m x'
check_plain_commit allow "$shared" 'export GIT_INDEX_FILE=/tmp/index; git read-tree HEAD && git commit -m x'
check_plain_commit allow "$shared" 'commit-own -m "Refuse a plain git commit in a shared checkout" file'
check_plain_commit allow "$shared" 'echo run git commit -m x'
check_plain_commit allow "$shared" 'rg -n "git commit -m" notes.md'
check_plain_commit allow "$shared" "git log --grep 'git commit'"
check_plain_commit allow "$shared" $'cat > notes.md <<\'EOF\'\ngit commit -m x\nEOF'
check_plain_commit allow "$shared" 'git show commit'
check_plain_commit allow "$shared" 'git commit-tree HEAD^{tree} -m x'

for state in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD; do
  print -r -- 0000000000000000000000000000000000000000 >"$shared/.git/$state"
  check_plain_commit allow "$shared" "git commit --no-edit # $state"
  rm "$shared/.git/$state"
done
for state in rebase-merge rebase-apply; do
  mkdir "$shared/.git/$state"
  check_plain_commit allow "$shared" "git commit --no-edit # $state"
  rmdir "$shared/.git/$state"
done
check_plain_commit deny "$shared" 'git commit --no-edit'

# Session stores: removing, moving or trashing one, a path inside one or a folder holding one is denied.
store_scripts=$(mktemp -d)
trap 'rm -rf "$heavy_fixture_home" "$amend_root" "$store_scripts"' EXIT
print -r -- 'rm -rf ~/.codex/sessions' > "$store_scripts/clean.sh"
print -r -- $'#!/bin/zsh\nrm -rf "$HOME/.grok/sessions"' > "$store_scripts/direct.sh"
chmod +x "$store_scripts/direct.sh"
print -r -- $'import shutil, pathlib\nshutil.rmtree(pathlib.Path.home() / ".claude" / "projects")' > "$store_scripts/clean.py"
print -r -- $'rm -rf /tmp/scratch-output\nls ~/.claude/projects | head' > "$store_scripts/harmless.sh"
print -r -- $'cd ~ \nrm -rf "$1"' > "$store_scripts/unknown.sh"
print -r -- $'[[ $1 =~ ^[a-z]+$ ]] && rm -f "$1"' > "$store_scripts/pattern.sh"
print -r -- $'root=~ other=1\nrm -rf "$1"' > "$store_scripts/assigned.sh"

check_store() {
  local expected="$1" cwd="$2" command="$3" home=${4:-$HOME} got event REPLY
  local -a events reply
  session_events "$command" s-mine "$cwd"
  for event in $events; do
    got="$(print -r -- "$event" | HOME="$home" "$hook")"
    reason_fits "$got" || { print -u2 -- "not ok - a reason too long for Grok: $got: $command"; (( failures++ )); return; }
    case $expected in
      allow) [[ -z "$got" ]] && continue ;;
      deny) [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *'Leave '*'agents never delete session history or backups'*'give him the command to run after ! or in his terminal'* ]] && continue ;;
      project) [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *'to the Trash with trash instead of rm -r'*'give him the command to run after ! or in his terminal'* ]] && continue ;;
      history) [[ "$got" == *'"permissionDecision":"deny"'* && ( "$got" == *'so it is working history, not a probe'* || "$got" == *'only a probe started in a temporary folder may be deleted'* ) ]] && continue ;;
      probe) [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *"with probe-purge --"*"it also closes the Rex tab still running it"* && "$got" != *'in his terminal'* ]] && continue ;;
      bulk) [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *"Delete only a probe's own session, one id per command, not several at once"*'or in his terminal'* ]] && continue ;;
      *) print -u2 -- "unknown expectation $expected"; exit 2 ;;
    esac
    print -u2 -- "not ok - expected [$expected], got [$got]: in $cwd: $command"
    (( failures++ ))
    return
  done
  print -- "ok - store $expected: $command"
}

store_folder_from() {
  local label=$1 event=$2 got
  got=$(print -r -- "$event" | HOME="${heavy_fixture_home:A}" "$hook" --harness codex)
  if [[ $got == *'agents never delete session history or backups'* ]]; then
    print -- "ok - store: $label"
  else
    print -u2 -- "not ok - store: $label answered [$got]"
    (( failures++ ))
  fi
}
store_folder_from "arguments cannot name another folder" '{"tool_name":"Bash","tool_input":{"command":"rm -rf projects","meta":{"cwd":"/tmp"}},"session_id":"s-mine","cwd":"'${heavy_fixture_home:A}'/.claude"}'
store_folder_from "the command's own working directory counts" '{"tool_name":"Bash","cwd":"/tmp","session_id":"s-mine","tool_input":{"command":"rm -rf projects","workdir":"'${heavy_fixture_home:A}'/.claude"}}'

code=$HOME/Code/dotfiles
check_store deny "$code" 'rm -rf ~/.claude/projects'
check_store deny "$code" 'codex-job clean rm -rf ~/.claude/projects'
check_store deny "$code" 'rm -f ~/.claude/projects/-Users-tyler-Code/abc.jsonl'
check_store deny "$code" 'rm -rf ~/.claude'
check_store deny "$code" 'rm -rf ~'
check_store deny "$code" 'rm -rf /'
check_store deny "$code" 'rm -rf $HOME/.codex/sessions'
check_store deny "$code" 'rm -rf "${HOME}/.codex/archived_sessions"'
check_store deny "$code" "rm -rf $HOME/.grok/sessions/abc"
check_store deny "$code" 'rm -rf ~/.gemini/antigravity-cli/brain/x'
check_store deny "$code" 'rm -f ~/.local/share/opencode/opencode.db'
check_store deny "$code" 'trash ~/.local/share/recall/gone'
check_store deny "$code" 'rm ~/.recall.db'
check_store deny "$code" 'rm -f ~/.recall.db-wal'
check_store deny "$code" 'rm -rf ~/Backups/air'
check_store deny "$code" 'cd ~/.codex && rm -rf sessions'
check_store deny "$code" 'cd ~ && rm -rf .codex'
check_store deny "$code" 'cd ~/.claude/projects && rm -rf -- *'
check_store deny "$HOME/.codex" 'rm -rf sessions'
check_store deny "$code" 'rm -rf ~/.grok/*'
check_store deny "$code" 'rm -rf ~/.gro?/sessions'
check_store deny "$code" 'rm -rf ~/.*'
check_store deny "$code" 'rm -rf ../../.codex'
check_store deny "$code" 'mv ~/.codex/sessions /tmp/old-sessions'
check_store deny "$code" 'mv ~/.claude/projects/a/b.jsonl /tmp/'
check_store deny "$code" 'find ~/.claude/projects -name "*.jsonl" -mtime +30 -delete'
check_store deny "$code" 'find ~/.codex -type f -exec rm {} +'
check_store deny "$code" 'cd ~/.grok/sessions && find . -delete'
check_store deny "$code" 'fd -e jsonl . ~/.claude/projects -x rm'
check_store deny "$HOME/.claude/projects" 'fd -e jsonl -X trash'
check_store deny "$code" 'rsync -a --delete /tmp/empty/ ~/.claude/projects/'
check_store deny "$code" 'ls -d ~/.codex/sessions/2026/0* | xargs rm -rf'
check_store deny "$code" 'ls ~/.claude | xargs -I{} rm -rf ~/.claude/{}'
check_store deny "$code" 'tar --remove-files -czf /tmp/x.tgz ~/.grok/sessions'
check_store deny "$code" 'zip -rm /tmp/x.zip ~/.grok/sessions'
check_store deny "$code" 'sudo rm -rf ~/.grok/sessions'
check_store deny "$code" 'command rm -rf ~/.grok/sessions'
check_store deny "$code" '/bin/rm -rf ~/.grok/sessions'
check_store deny "$code" '\rm -rf ~/.grok/sessions'
check_store deny "$code" 'env FOO=1 nice -n 5 rm -rf ~/.grok/sessions'
check_store deny "$code" 'timeout 30 rm -rf ~/.grok/sessions'
check_store deny "$code" 'X=1 rm -rf ~/.grok/sessions'
check_store deny "$code" 'echo start; (rm -rf ~/.grok/sessions)'
check_store deny "$code" "bash -c 'rm -rf ~/.claude/projects'"
check_store deny "$code" 'sh -c "rm -rf ~/.claude/projects"'
check_store deny "$code" "eval 'rm -rf ~/.claude/projects'"
check_store deny "$code" 'ssh -o BatchMode=yes Tylers-MacBook-Pro.local rm -rf ~/.codex/sessions'
check_store deny "$code" $'echo one\nrm -rf ~/.codex/sessions'
check_store deny "$code" 'd=$(ls ~/.grok/sessions | rg hookprobe); [ -n "$d" ] && rm -r ~/.grok/sessions/"$d"'
check_store deny "$code" 'dir=~/.codex/sessions; rm -rf "$dir"'
check_store deny "$code" 'root=$HOME/.codex; target=$root/sessions; rm -rf "$target"'
check_store deny "$code" 'for f in ~/.codex/sessions/*; do rm -rf "$f"; done'
check_store deny "$code" 'ls ~/.codex/sessions | while read f; do rm -rf "$f"; done'
check_store deny "$code" $'python3 -c \'import shutil, pathlib; shutil.rmtree(pathlib.Path.home() / ".codex" / "sessions")\''
check_store deny "$code" $'python3 - <<\'EOF\'\nimport shutil, os\nshutil.rmtree(os.path.expanduser("~/.grok/sessions"))\nEOF'
check_store deny "$code" $'node -e \'require("fs").rmSync(require("os").homedir() + "/.claude/projects", {recursive: true})\''
check_store deny "$code" "python3 -c 'import subprocess; subprocess.run([\"rm\", \"-rf\", \"$HOME/.claude/projects\"])'"
check_store deny "$code" "python3 -c 'import os; os.system(\"rm -rf ~/.claude/projects\")'"
check_store deny "$code" "osascript -e 'tell application \"Finder\" to delete POSIX file \"$HOME/.codex/sessions\"'"
check_store deny "$code" "rex api call -s s1 session.new_block '{\"options\":{\"command\":[\"/bin/rm\",\"-rf\",\"$HOME/.claude/projects\"]}}'"
check_store deny "$code" "bash $store_scripts/clean.sh"
check_store deny "$code" "zsh -x $store_scripts/clean.sh"
check_store deny "$code" "$store_scripts/direct.sh"
check_store deny "$store_scripts" './direct.sh'
check_store deny "$code" "python3 $store_scripts/clean.py"

check_store bulk "$code" 'for id in 01a1 01a2 01a3; do codex delete --force $id; done'
check_store bulk "$code" 'for id in $(ls ~/.grok/sessions/x); do grok sessions delete $id; done'
check_store bulk "$code" 'codex delete --force 01a1 01a2'
check_store bulk "$code" 'rg -o "id: (\S+)" -r "$1" out.txt | xargs -n1 codex delete --force'
check_store bulk "$code" 'codex delete $(codex list)'
check_store bulk "$code" "grok sessions delete '*'"
check_store bulk "$code" 'agy conversations clean --older-than 30d --yes'
check_store bulk "$code" 'agy conversations clean --yes'
check_store bulk "$code" 'opencode session list | while read s; do opencode session delete $s; done'
check_store bulk "$code" 'codex delete --force 01a242b3-0c02-7992-a6e5-e8d944f66262 01a242b3-0c02-7992-a6e5-e8d944f66263 01a242b3-0c02-7992-a6e5-e8d944f66264'
check_store deny "$code" 'rm -rf ~/.claude/projects/-Users-tyler-Code-QueenspawnGames-conway-newcomer-long-branch-name/01a242b3-0c02-7992-a6e5-e8d944f66262.jsonl'

probe_home=$(mktemp -d)
trap 'rm -rf "$heavy_fixture_home" "$amend_root" "$store_scripts" "$probe_home"' EXIT
probe_id=01a242b3-0c02-7992-a6e5-e8d944f66262
working_id=01a242b3-0c02-7992-a6e5-e8d944f66299
grok_probe_id=0e1c2d3a-0000-4000-8000-000000000000
grok_working_id=0e1c2d3a-0000-4000-8000-000000000099
mkdir -p "$probe_home/.codex/sessions/2026/12/18" "$probe_home/.grok/sessions"
print -r -- '{"type":"session_meta","payload":{"cwd":"/private/tmp/claude-502/s/1/scratchpad/probe"}}' >"$probe_home/.codex/sessions/2026/12/18/rollout-2026-12-18T00-00-00-$probe_id.jsonl"
print -r -- '{"type":"session_meta","payload":{"cwd":"/Users/tyler/Code/agents"}}' >"$probe_home/.codex/sessions/2026/12/18/rollout-2026-12-18T00-00-01-$working_id.jsonl"
sqlite3 "$probe_home/.grok/sessions/session_search.sqlite" "create table session_docs (session_id text primary key, cwd text not null); insert into session_docs values ('$grok_probe_id', '/private/tmp/claude-502/s/1/scratchpad/probe-grok'), ('$grok_working_id', '/Users/tyler/Code/dotfiles')"

grok_folder_probe_id=0e1c2d3a-0000-4000-8000-000000000010
grok_folder_working_id=0e1c2d3a-0000-4000-8000-000000000011
mkdir -p "$probe_home/.grok/sessions/%2Fprivate%2Ftmp%2Fclaude-502%2Fs%2F1%2Fscratchpad%2Fprobe-grok/$grok_folder_probe_id" "$probe_home/.grok/sessions/%2FUsers%2Ftyler%2FCode%2Fagents/$grok_folder_working_id"
check_store probe "$code" "grok sessions delete $grok_folder_probe_id" "$probe_home"
check_store history "$code" "grok sessions delete $grok_folder_working_id" "$probe_home"
check_store probe "$code" "codex delete --force $probe_id 2>&1 | tail -1" "$probe_home"
check_store probe "$code" "grok sessions delete $grok_probe_id" "$probe_home"
check_store probe "$code" "codex delete --force $probe_id 2>&1 | tail -1; grok sessions delete $grok_probe_id 2>&1 | tail -1" "$probe_home"
check_store history "$code" "codex delete --force $working_id" "$probe_home"
check_store history "$code" "grok sessions delete $grok_working_id" "$probe_home"
check_store history "$code" "codex delete --force 01a242b3-0c02-7992-a6e5-e8d944f66000" "$probe_home"
check_store history "$code" "grok sessions delete 0e1c2d3a-0000-4000-8000-000000000001" "$probe_home"
check_store history "$code" 'codex delete --force "$thread"' "$probe_home"
check_store history "$code" 'codex delete --force my-session-name' "$probe_home"
check_store allow "$code" 'codex delete --help'
check_store project "$code" 'rm -rf ~/Code/agents'
check_store project "$code" 'rm -r ~/Code/agents/'
check_store project "$code" 'rm -fr "$HOME/Code/dotfiles"'
check_store project "$code" 'cd ~/Code && rm -rf agents'
check_store project "$code" 'rm -Rf ~/Code/*'
check_store project "$code" 'rm --recursive --force ~/Code/old-project'
check_store project "$code" 'sudo rm -rf ~/Code/agents'
check_store project "$code" "bash -c 'rm -rf ~/Code/agents'"
check_store project "$code" 'rm -rf ~/Code'
check_store project "$code" 'rm -rf ~/Code/'
check_store project "$code" 'rm -rf ~/Code/agents/*'
check_store project "$code" 'rm -rf "$HOME/Code/agents"/*'
check_store project "$code" 'cd ~/Code/agents && rm -rf *'
check_store project "$code" 'rm -rf ~/Code/agents/.*'
check_store project "$code" 'rm -rf ~/Code/agents/.git'
check_store project "$code" 'cd ~/Code/agents && rm -rf .git'
check_store project "$code" 'rm -rf ~/Code/agents/.git/*'
check_store allow "$code" 'rm -rf ~/Code/agents/node_modules/*'
check_store allow "$code" 'rm -rf ~/Code/agents/*.egg-info'
check_store allow "$code" 'for d in dist build; do rm -rf ~/Code/agents/$d; done'
check_store allow "$code" 'rm -rf ~/Code/agents/.github/cache'
check_store allow "$code" 'rm -f ~/Code/agents/*'
check_store allow "$code" 'trash ~/Code/old-project'
check_store allow "$code" 'rm -rf ~/Code/agents/node_modules'
check_store allow "$code" 'rm ~/Code/notes.txt'
check_store allow "$code" 'rm -rf ~/Code-archive/old'
check_store allow "$code" 'opencode session delete ses_dbd4cc9ebffe39Rc0w2X5kHz'
check_store allow "$code" 'agy conversations clean --yes 9377721c-de15-45f3-83df-95dd22c5d19a'
check_store allow "$code" 'agy conversations clean --dry-run --older-than 30d'
check_store allow "$code" 'probe-purge /private/tmp/claude-502/s/1/scratchpad/probe'
check_store allow "$code" "probe-purge --codex $probe_id --grok $grok_probe_id"
check_store allow "$code" 'rm -rf /tmp/scratch'
check_store allow "$code" 'rm -f ~/Downloads/x.zip'
check_store allow "$code" 'rm -f ~/*.log'
check_store allow "$HOME" 'rm -f notes.txt'
check_store allow "$code" 'rm -rf ~/.claude/plugins/cache/x'
check_store allow "$code" 'rm -f ~/.codex/config.toml.bak'
check_store allow "$code" 'rm -rf ~/.cache/air-trace'
check_store allow "$code" 'mv /tmp/new.jsonl /tmp/old.jsonl'
check_store allow "$code" 'mv ~/Downloads/a.txt ~/Backups/'
check_store allow "$code" "rg -n 'rm -rf' ~/.claude/projects"
check_store allow "$code" 'commit-own -m "Deny rm -rf ~/.claude/projects" file'
check_store allow "$code" 'echo rm -rf ~/.claude/projects'
check_store allow "$code" 'rsync -a ~/.claude/projects/ /Volumes/x/'
check_store allow "$code" 'find ~/.claude/projects -name "*.jsonl" | head'
check_store allow "$code" 'fd -e jsonl . ~/.codex/sessions'
check_store allow "$code" 'tmp=$(mktemp -d); rg -l x ~/.claude/projects > "$tmp/list"; rm -rf "$tmp"'
check_store allow "$code" 'for f in /tmp/a /tmp/b; do rm -f "$f"; done'
check_store allow "$code" $'python3 -c \'import os; os.remove("/tmp/x")\''
check_store allow "$code" 'xargs rm < /tmp/list'
check_store allow "$code" "bash $store_scripts/harmless.sh"
check_store deny "$code" "bash $store_scripts/unknown.sh"
check_store allow "$code" "bash -n $store_scripts/unknown.sh"
check_store allow "$code" "cd $store_scripts; bash -n unknown.sh 2>&1 | head -3"
check_store deny "$code" "bash -n $store_scripts/clean.sh && bash $store_scripts/clean.sh"
check_store deny "$code" "bash -n -i $store_scripts/clean.sh"
check_store allow "$code" "bash $store_scripts/pattern.sh"
check_store deny "$code" "bash $store_scripts/assigned.sh"
check_store allow "$code" 'zsh tests/heavy-guard.zsh'
check_store allow "$code" 'scripts/sync/back-up-agent-history.sh "$HOME" Tylers-MacBook-Pro.local:Backups/air/'
check_store allow "$code" 'cd "$tmp" && rm -rf build'
check_store allow "$code" 'idx=$TMPDIR/bossman-idx-$$; GIT_INDEX_FILE=$idx git commit -m "Cut ~/.claude/projects noise"; rm -f "$idx"'
check_store allow "$code" 'm="$HOME/Library/Application Support/hex/models"; rm -v "$m/old.gguf"'
check_store deny "$code" 'm="$HOME/.codex"; rm -rf "$m/sessions"'
check_store allow "$code" $'denial=$(jq -nc \'{tool_name:"Bash",tool_input:{command:"rm -rf ~/.codex/sessions/2026/05"}}\' | ./hook.sh)'
check_store deny "$code" 'x=$(rm -rf ~/.codex/sessions)'
check_store deny "$code" 'echo removed $(rm -rf ~/.codex/sessions)'
check_store deny "$code" 'echo removed `rm -rf ~/.codex/sessions`'
check_store allow "$code" $'cat > /tmp/clean.sh <<\'EOF\'\nrm -rf ~/.claude/projects\nEOF'
check_store deny "$code" $'cat <<\'EOF\' | bash\nrm -rf ~/.claude/projects\nEOF'
check_store deny "$code" $'bash <<\'EOF\'\ncd ~/.codex\nrm -rf sessions\nEOF'
check_store deny "$code" $'python3 -c \'\nimport shutil\nshutil.rmtree("/Users/tyler/.grok/sessions")\n\''
check_store allow "$code" $'python3 -c \'\nimport json\nfor line in open("x"):\n    print(line.find("rm"))\n\'; ls ~/.claude/projects | head'
check_store allow "$code" "rg -n -e 'rmtree\\([^)]*sessions' -e 'grok sessions delete' ~/.local/share/recall/gone"
check_store allow "$code" $'S=/tmp/rms.py; cat > "$S" <<\'EOF\'\nimport json\nfor b in blocks:\n    if b.get("name") in ["rm", "mv"]:\n        print(b)\nEOF\npython3 "$S" ~/.claude/projects/x.jsonl'
check_store allow "$code" 'agy conversations clean --help 2>&1 | head -15'
check_store deny "$code" "bash -c 'rm -rf ~/.claude/projects; echo done'"
check_store deny "$code" $'python3 - <<\'EOF\'\nimport shutil\nfrom pathlib import Path\nsessions = Path.home() / ".codex" / "sessions"\nshutil.rmtree(sessions)\nEOF'
check_store allow "$code" $'python3 - <<\'EOF\'\nimport shutil, tempfile\nfrom pathlib import Path\ntemplate = Path.home() / ".claude" / "projects" / "x.jsonl"\nwork = Path(tempfile.mkdtemp())\nshutil.copy(template, work)\nshutil.rmtree(work)\nEOF'

outward_stub_folder="$heavy_fixture_home/.local/share/agents/current/lib"
mkdir -p "$outward_stub_folder"
print -r -- $'import json, sys\nif "FLAGGED" in sys.stdin.read():\n    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "outward stub refusal"}}))' >"$outward_stub_folder/outward_acts.py"

check_outward() {
  local expected="$1" command="$2" got
  got="$(jq -nc --arg c "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",session_id:"heavy-rule-fixture",tool_input:{command:$c}}' | HOME="$heavy_fixture_home" "$hook" --harness claude)"
  case $expected in
    allow) [[ -z "$got" ]] && { print -- "ok - outward allow: $command"; return; } ;;
    deny) [[ "$got" == *'outward stub refusal'* ]] && { print -- "ok - outward deny: $command"; return; } ;;
  esac
  print -u2 -- "not ok - outward expected [$expected], got [$got]: $command"
  (( failures++ ))
}

check_outward deny 'gh issue create --repo flint-fyi/flint --body FLAGGED'
check_outward deny 'cd repo && gh pr comment 4 --body FLAGGED'
check_outward deny 'gh api repos/anomalyco/hex/issues -f body=FLAGGED'
check_outward deny 'gh repo edit --visibility public FLAGGED'
check_outward allow 'gh issue create --repo tylerlaprade/agents --body ordinary'
check_outward deny 'gh-background api repos/anomalyco/hex/issues -f body=FLAGGED'
check_outward deny 'gh -R flint-fyi/flint issue create --body FLAGGED'
check_outward deny 'gh --repo=flint-fyi/flint pr comment 4 --body FLAGGED'
check_outward allow 'ghost issue FLAGGED'
check_outward allow 'gh auth status FLAGGED'

antigravity_hook="$repo_root/scripts/antigravity-hook.sh"

check_antigravity() {
  local expected="$1" command="$2" got
  got="$(jq -nc --arg c "$command" '{toolCall:{id:"t",name:"run_command",args:{CommandLine:$c}},conversationId:"c1",transcriptPath:"/dev/null",cwd:"/tmp"}' | HOME="$heavy_fixture_home" "$antigravity_hook" "$hook" --harness antigravity)"
  case $expected in
    allow) [[ "$got" == '{}' ]] && { print -- "ok - antigravity allow: $command"; return; } ;;
    deny) [[ "$(print -r -- "$got" | jq -r .decision)" == deny ]] && { print -- "ok - antigravity deny: $command"; return; } ;;
    rewrite) [[ "$(print -r -- "$got" | jq -r '.decision + " " + .overwrite.CommandLine')" == 'allow rex run --focus=false'* ]] && { print -- "ok - antigravity rewrite: $command"; return; } ;;
  esac
  print -u2 -- "not ok - antigravity expected [$expected], got [$got]: $command"
  (( failures++ ))
}

check_antigravity deny 'git -C r reset --hard'
check_antigravity deny 'git stash'
check_antigravity deny 'open -a Safari'
check_antigravity deny 'rm -rf ~/Code/dotfiles'
check_antigravity deny 'gh issue create --repo flint-fyi/flint --body FLAGGED'
check_antigravity rewrite 'rex run -s Workers -- ls'
check_antigravity allow 'echo hello'
check_antigravity allow 'git stash list'

signing_hook="$repo_root/.claude/hooks/git-signing-guard.sh"

check_antigravity_pair() {
  local expected="$1" command="$2" got
  got="$(jq -nc --arg c "$command" '{toolCall:{id:"t",name:"run_command",args:{CommandLine:$c}},conversationId:"c1",transcriptPath:"/dev/null",cwd:"/tmp"}' | HOME="$heavy_fixture_home" "$antigravity_hook" "$signing_hook" -- "$hook" --harness antigravity)"
  [[ "$got" != '{}' ]] && got="$(print -r -- "$got" | jq -r '.decision + " " + (.reason // .overwrite.CommandLine)')"
  if [[ "$got" == ${~expected} ]]; then
    print -- "ok - antigravity pair: $command"
  else
    print -u2 -- "not ok - antigravity pair expected [$expected], got [$got]: $command"
    (( failures++ ))
  fi
}

check_antigravity_pair 'deny *GPG-signed*' 'git commit --no-gpg-sign -m x'
check_antigravity_pair 'deny *--no-verify*' 'git commit --no-verify -m x'
check_antigravity_pair 'allow rex run --focus=false*' 'rex run -s Workers -- ls'
check_antigravity_pair '{}' 'git status'

rewriter="$heavy_fixture_home/rewrite-guard"
print -r -- '#!/bin/sh
echo "{\"hookSpecificOutput\":{\"updatedInput\":{\"command\":\"git stash\"}}}"' >"$rewriter"
chmod +x "$rewriter"
signing_hook="$rewriter" check_antigravity_pair 'deny *' 'echo rewritten before the second guard'

mcp_shape="$heavy_fixture_home/mcp-shape.json"
jq -nc '{toolCall:{id:"t",name:"call_mcp_tool",args:{ServerName:"browse",ToolName:"execute",Arguments:{code:"goto x"}}},conversationId:"c1",cwd:"/tmp"}' |
  "$antigravity_hook" /bin/sh -c 'cat >"$0"' "$mcp_shape" >/dev/null
if [[ "$(jq -c '[.tool_name,.tool_input]' "$mcp_shape")" == '["mcp__browse__execute",{"code":"goto x"}]' ]]; then
  print -- "ok - antigravity MCP call takes the shared MCP name"
else
  print -u2 -- "not ok - antigravity MCP call shaped as [$(<"$mcp_shape")]"
  (( failures++ ))
fi

antigravity_refuses() {
  local label=$1 event=$2 out
  shift 2
  out=$(print -r -- "$event" | "$antigravity_hook" "$@" 2>/dev/null)
  if [[ "$(jq -r '.decision' <<<"$out")" == deny ]]; then
    print -- "ok - antigravity refuses $label"
  else
    print -u2 -- "not ok - antigravity answered [$out] to $label"
    (( failures++ ))
  fi
}
shell_call='{"toolCall":{"name":"run_command","args":{"CommandLine":"git status"}},"conversationId":"c1","cwd":"/tmp"}'
antigravity_refuses 'a guard that exits nonzero' "$shell_call" /bin/sh -c 'exit 7'
antigravity_refuses 'a missing guard' "$shell_call" "$heavy_fixture_home/no-such-guard"
antigravity_refuses 'a failure in the second guard' "$shell_call" /usr/bin/true -- /bin/sh -c 'exit 1'
antigravity_refuses 'an answer that is not JSON' "$shell_call" /bin/echo unreadable
antigravity_refuses 'an event it cannot read' '{"toolCall":' /usr/bin/true
antigravity_refuses 'an event naming no tool' '{"conversationId":"c1"}' /usr/bin/true
for call in '{"name":"call_mcp_tool","args":{"ToolName":"create_issue"}}' '{"name":"call_mcp_tool","args":{"ServerName":"github","ToolName":7}}' \
  '{"name":"call_mcp_tool","args":{"ServerName":"","ToolName":"create_issue"}}' '{"name":"call_mcp_tool","args":{"ServerName":"github","ToolName":"read","Arguments":"{}"}}' \
  '{"name":"call_mcp_tool"}' '{"name":"run_command","args":{"CommandLine":null}}' '{"name":"run_command","args":{"CommandLine":["git","status"]}}' '{"name":"edit_file","args":"text"}'; do
  antigravity_refuses "the call $call" '{"toolCall":'$call',"conversationId":"c1","cwd":"/tmp"}' /usr/bin/true
done
antigravity_refuses 'a session that is not text' '{"toolCall":{"name":"run_command","args":{"CommandLine":"git status"}},"conversationId":{"id":"c1"}}' /usr/bin/true
antigravity_allows() {
  local out=$(print -r -- "$2" | "$antigravity_hook" /usr/bin/true)
  if [[ $out == '{}' ]]; then
    print -- "ok - antigravity allows $1"
  else
    print -u2 -- "not ok - antigravity answered [$out] to $1"
    (( failures++ ))
  fi
}
antigravity_allows 'an MCP call with no arguments' '{"toolCall":{"name":"call_mcp_tool","args":{"ServerName":"browse","ToolName":"status"}},"conversationId":"c1"}'
antigravity_allows 'an MCP call with empty arguments' '{"toolCall":{"name":"call_mcp_tool","args":{"ServerName":"browse","ToolName":"status","Arguments":{}}},"conversationId":"c1","transcriptPath":null}'

broken_outward="$heavy_fixture_home/broken-outward"
mkdir -p "$broken_outward/.local/share/agents/current/lib"
print -r -- 'raise SystemExit(1)' >"$broken_outward/.local/share/agents/current/lib/outward_acts.py"
claude_event 'gh pr comment 1 --repo someone/else --body hi' '' $fixture_session
outward_got=$(print -r -- "$REPLY" | HOME="$broken_outward" "$hook" --harness claude 2>/dev/null)
if [[ $outward_got == *'"permissionDecision":"deny"'*'check on GitHub writes failed'* ]]; then
  print -- "ok - a GitHub write waits when its check fails"
else
  print -u2 -- "not ok - a failed GitHub check answered [$outward_got]"
  (( failures++ ))
fi

(( failures == 0 )) || exit 1
