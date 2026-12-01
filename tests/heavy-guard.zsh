#!/usr/bin/env zsh
# Tests for .claude/hooks/heavy-guard.sh: pipes shell-tool PreToolUse events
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

check allow 'heavy cargo build'
check allow 'cd app && heavy cargo test 2>&1 | tail'
check allow 'heavy env RUSTFLAGS=-Dwarnings cargo clippy'
check allow 'timeout 600 heavy cargo test'
check allow 'cargo fmt --all'
check allow 'cargo search test'
check allow 'cargo metadata --format-version 1'
check allow 'xcodebuild -version'
check allow 'xcodebuild -list -project App.xcodeproj'
check allow 'xcodebuild -scheme App -showBuildSettings'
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

(( failures == 0 )) || exit 1
