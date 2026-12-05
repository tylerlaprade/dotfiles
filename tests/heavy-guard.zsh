#!/usr/bin/env zsh
# Tests for .claude/hooks/heavy-guard.sh (heavy commands, open -a without -g,
# rex server stop or restart without -S, claude purge): pipes shell-tool PreToolUse events
# in the Claude/Codex and Grok shapes into the hook and checks the decision
# and the wrapped command it offers. Run by hand: tests/heavy-guard.zsh —
# exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/heavy-guard.sh"

failures=0

offered() {
  local out
  out="$(print -r -- "$1" | "$hook")"
  [[ -z "$out" ]] && { print allow; return; }
  print -r -- "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason | sub("^.*: "; "")'
}

check() {
  local expected="$1" command="$2" got event
  for event in \
    "$(jq -nc --arg c "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$c,description:"cargo build"}}')" \
    "$(jq -n --arg c "$command" '{hook_event_name:"PreToolUse",toolName:"run_terminal_command",toolInput:{command:$c}}')"; do
    got="$(offered "$event")"
    [[ "$got" == "$expected" ]] && continue
    print -u2 -- "not ok - expected [$expected], got [$got]: $command"
    (( failures++ ))
    return
  done
  print -- "ok - $command"
}

check 'heavy cargo build' 'cargo build'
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
check 'rex -S HOST server stop' 'rex server stop'
check 'rex -S HOST server restart' 'rex server restart'
check 'rex -S HOST -v server stop' 'rex -v server stop'
check 'rex -S HOST --timeout 5s server restart' 'rex --timeout 5s server restart'
check 'echo hi && rex -S HOST server stop && open -g -a Rex' 'echo hi && rex server stop && open -a Rex'
check $'git status\nrex -S HOST server restart' $'git status\nrex server restart'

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
check 'heavy cargo install ripgrep' 'cargo install ripgrep'
check 'heavy cargo install --locked ripgrep' 'cargo install --locked ripgrep'
check 'cargo install --list && heavy cargo install ripgrep' 'cargo install --list && cargo install ripgrep'
check 'heavy cargo run -- --help' 'cargo run -- --help'
check allow 'xcodebuild -version'
check allow 'xcodebuild -list -project App.xcodeproj'
check allow 'xcodebuild -scheme App -showBuildSettings'
check allow 'xcodebuild -checkFirstLaunchStatus'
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
check allow 'rex send -b block:1 "server stop"'
check allow 'echo "open -a Ghostty; rex server stop"'
check allow 'rg "open -a" docs'
check allow $'cat > notes.md <<\'EOF\'\nopen -a Ghostty\nrex server stop\nEOF'
check allow 'git commit -m "Refuse rex server restart"'

check_purge() {
  local expected="$1" command="$2" got event
  for event in \
    "$(jq -nc --arg c "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$c,description:"Purge the probe"}}')" \
    "$(jq -n --arg c "$command" '{hook_event_name:"PreToolUse",toolName:"run_terminal_command",toolInput:{command:$c}}')"; do
    got="$(print -r -- "$event" | "$hook")"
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
trap 'rm -rf "$amend_root"' EXIT
make_repo() {
  local repo="$amend_root/$1" message="$2"
  git init -q "$repo"
  git -C "$repo" config user.name Test
  git -C "$repo" config user.email test@example.com
  print first > "$repo/file"
  git -C "$repo" add file
  git -C "$repo" -c hook.agent-trailers.enabled=false commit -q -m "$message"
}
make_repo mine $'Mine\n\nAgent-Session: Amender\nAgent-Session-Id: s-mine'
make_repo other $'Theirs\n\nAgent-Session: Durable machinery\nAgent-Session-Id: s-other'
make_repo tyler 'Tyler made this one'
make_repo shared $'Both\n\nAgent-Session-Id: s-other\nAgent-Session-Id: s-mine'
mkdir -p "$amend_root/plain"

check_amend() {
  local expected="$1" session="$2" cwd="$3" command="$4" got event
  for event in \
    "$(jq -nc --arg c "$command" --arg s "$session" --arg d "$cwd" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$c},session_id:$s,cwd:$d}')" \
    "$(jq -n --arg c "$command" --arg s "$session" --arg d "$cwd" '{hook_event_name:"PreToolUse",toolName:"run_terminal_command",toolInput:{command:$c},sessionId:$s,workspaceRoot:$d}')"; do
    got="$(print -r -- "$event" | "$hook")"
    if [[ "$expected" == allow ]]; then
      [[ -z "$got" ]] && continue
    else
      [[ "$got" == *'"permissionDecision":"deny"'* && "$got" == *"was made by $expected"*"Make a new commit instead."* ]] && continue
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

(( failures == 0 )) || exit 1
