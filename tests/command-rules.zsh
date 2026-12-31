#!/usr/bin/env zsh
# Tests the command rules every session keeps, manifest-guard.sh's edits of a dependency manifest, and how the hooks
# tell which harness runs them.
# Run by hand: tests/command-rules.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
source "$repo_root/tests/lib/guard-sessions.zsh"

mkdir -p $project/sub
print -r -- notes >$project/notes.txt
print -r -- deep >$project/sub/deep.txt
GIT_CONFIG_GLOBAL=/dev/null git init -q $project
GIT_CONFIG_GLOBAL=/dev/null git -C $project add notes.txt sub

# Every session's rules.
for session in s-boss s-tyler s-worker; do
  check "Never commit with --no-verify" $session 'git commit --no-verify -m "x"'
  check "Never commit with --no-verify" $session 'git commit -nm "x"'
  check "Never commit with --no-verify" $session 'git commit -a -n'
  check "Never commit with --no-verify" $session 'git commit --no-veri -m x'
  check "Never commit with --no-verify" $session 'git -c core.hooksPath=/dev/null commit -m x'
  check "Never commit with --no-verify" $session 'git push --no-verify origin main'
  check "Never commit with --no-verify" $session 'codex-job push git push --no-verify origin main'
  check "Never commit with --no-verify" $session 'git -c core.hooksPath=/dev/null push'
  check "Never commit with --no-verify" $session 'cd repo && git add . && git commit -n -m "quick"'
  check "overrides the repository's git identity" $session 'git -c user.email=bot@example.com commit -m x'
  check "overrides the repository's git identity" $session 'git -c user.name="Bot" -C repo commit -m x'
  check "changes diff.external" $session 'git config --global diff.external difft'
  check "changes diff.external" $session 'git config --unset diff.external'
  check "changes diff.external" $session 'git -c diff.external= diff'
  check "kills gpg-agent" $session 'gpgconf --kill gpg-agent'
  check "kills gpg-agent" $session 'killall gpg-agent'
  check "kills gpg-agent" $session 'pkill -f gpg-agent'
  check "kills gpg-agent" $session 'gpg-connect-agent killagent /bye'
  check "kills gpg-agent" $session 'kill $(pgrep gpg-agent)'
  check "quits Google Chrome" $session "osascript -e 'quit app \"Google Chrome\"'"
  check "quits Google Chrome" $session 'osascript -e "tell application \"Google Chrome\" to quit"'
  check "quits Google Chrome" $session 'killall "Google Chrome"'
  check "quits Google Chrome" $session 'killall Google\ Chrome'
  check "quits Google Chrome" $session 'pkill -x Chrome'
  check "for a Review tab with" $session 'rex window move window:7 --to Review'
  check "for a Review tab with" $session 'rex -S studio window move --to Review --focus'
  check "for a Review tab with" $session 'rex new Review'
  check "for a Review tab with" $session 'rex --autostart=false session new Review'
  check "for a Review tab with" $session 'rex -S air window new -s Review "Website: four designs" --focus=false -- /bin/bash show.sh'
  check "for a Review tab with" $session 'rex run --session=Review -- /bin/bash show.sh'
  check "for a Review tab with" $session 'rex api call -s Review session.new_block "$spec"'
  check "agent-send --harness codex" $session 'codex queue --thread "Go2Rust partner" --message "Hold test.sh"'
  check "agent-send --harness codex" $session 'cd r && codex --enable steer queue --thread x --message y'
  check allow $session 'codex queue --help'
  check "codex-send --event" $session 'codex-send 01a2 film/dad "Use the new casting"'
  check "codex-send --event" $session '~/.local/share/agents/current/bossman/bin/codex-send "$id" key "$(cat brief.md)"'
  check "codex-send --event" $session 'on-host studio codex-send 01a2 film/dad "Use the new casting"'
  check allow $session 'codex-send --event 01a2 film/dad "Use the new casting"'
  check allow $session 'on-host studio codex-send --describe 01a2'
  check allow $session 'codex-send --help'
  check allow $session 'codex exec "drain the queue"'
  check "erase another session's uncommitted edits" $session 'git stash'
  check "erase another session's uncommitted edits" $session 'git stash push -u'
  check "erase another session's uncommitted edits" $session 'git stash pop'
  check "erase another session's uncommitted edits" $session 'git -C r stash'
  check "erase another session's uncommitted edits" $session 'git -C r reset --hard'
  check "erase another session's uncommitted edits" $session 'git reset --hard HEAD~1'
  check "erase another session's uncommitted edits" $session 'git checkout -- a.txt'
  check "erase another session's uncommitted edits" $session 'git checkout .'
  check "erase another session's uncommitted edits" $session 'git checkout main -- a.txt'
  check "erase another session's uncommitted edits" $session 'git -C r clean -fd'
  check "erase another session's uncommitted edits" $session 'git clean -fdx'
  check "erase another session's uncommitted edits" $session 'git restore a.txt'
  check "erase another session's uncommitted edits" $session 'git restore --staged --worktree a.txt'
  check "erase another session's uncommitted edits" $session 'git switch -f main'
  check "erase another session's uncommitted edits" $session 'cd r && git restore a.txt'
  check "erase another session's uncommitted edits" $session 'git -C r checkout -f'
  check "erase another session's uncommitted edits" $session 'git checkout HEAD a.txt'
  check "erase another session's uncommitted edits" $session 'git checkout main a.txt b.txt'
  check "erase another session's uncommitted edits" $session 'git -C r checkout HEAD~1 src/a.txt'
  check "erase another session's uncommitted edits" $session 'git diff --name-only | xargs git checkout --'
  check "erase another session's uncommitted edits" $session 'git diff --name-only | xargs git checkout'
  check "erase another session's uncommitted edits" $session 'git checkout notes.txt'
  check "erase another session's uncommitted edits" $session 'git checkout HEAD~0 2>/dev/null; git checkout ./sub/deep.txt'
  check "erase another session's uncommitted edits" $session 'cd sub && git checkout deep.txt'
  check "erase another session's uncommitted edits" $session 'git -C sub checkout deep.txt'
  check "erase another session's uncommitted edits" $session 'git checkout sub'
  check "git diff piped into git apply -R" $session 'git diff --no-ext-diff -- a.txt | git apply -R'
  check "git diff piped into git apply -R" $session 'git -C r diff | git -C r apply --reverse'
  check "git diff piped into git apply -R" $session 'cd r && git diff HEAD -- a.txt b.txt | git apply -Rv -'
  check "git diff piped into git apply -R" $session 'git diff | cat | git apply -R'
  check "admin-password dialog" $session 'sfltool dumpbtm'
  check "admin-password dialog" $session 'sudo sfltool dumpbtm > items.txt'
  check "matches only a full 40-character SHA" $session 'gh run list --commit 2e9631d'
  check "matches only a full 40-character SHA" $session 'gh run list --repo tylerlaprade/dotfiles -c 2e9631d --json status'
  check "matches only a full 40-character SHA" $session 'cd repo && gh run ls --commit=2e9631dbf007'
  for command in 'git stash list' 'git stash show -p' 'git -C r restore --staged a.txt' 'git clean -n' 'git clean -nd' 'git reset --soft HEAD~1' 'git reset a.txt' 'git status' 'git -C r diff' 'git checkout main' 'git checkout main --' 'git checkout -b notes.txt' 'git checkout -b topic main' 'git checkout -B topic origin/main' 'git checkout --orphan fresh main' 'git checkout -t origin/topic' 'git checkout main 2>/dev/null' 'git checkout "$branch"' 'cd sub && git checkout notes.txt' 'git checkout -' 'git diff | git apply --check -R' 'git log --oneline -- a.txt' 'git apply -R saved.patch' 'git apply --reverse saved.patch' 'git diff > saved.patch' 'git diff | git apply --check' 'git diff | git apply' 'git show HEAD | git apply -R' 'cat saved.patch | git apply -R'; do
    check allow $session $command
  done
  for command in 'gh run list --commit 2e9631dbf00784dd106e2c4bf0b108b65ac92e5b' 'gh run list --commit "$sha"' \
    'gh run list --commit $(git rev-parse 2e9631d)' 'echo sfltool dumpbtm' \
    'log show --last 7d --process backgroundtaskmanagementd'; do
    check allow $session $command
  done
  for command in 'git commit -m "Never skip -n or --no-verify"' 'git commit -F msg.txt' 'git push -n origin main' \
    'git push origin main' 'git config diff.external' 'git config --get diff.external' 'git diff --no-ext-diff' \
    'git -C repo commit -m x' 'gpgconf --reload gpg-agent' 'gpg --clearsign' 'pkill -f chrome-headless-shell' \
    'killall "Google Chrome for Testing"' "osascript -e 'tell application \"Google Chrome\" to get URL of active tab of window 1'" \
    'npx playwright screenshot --channel chrome https://example.com a.png' 'review-tab window:7' 'review-tab -S studio' \
    'rex window move window:7 --to Workers' 'rex new Workers --window Review' 'rex capture -s Review' 'rex api call -s Review session.inspect "{}"' 'rex run -s Workers --focus=false -- show -s Review' 'git log --format=%n' 'head -n 5 commit.txt'; do
    check allow $session $command
  done
done

ruleset_changes=(
  'gh api -X POST repos/o/r/rulesets --input rules.json'
  'gh api repos/o/r/rulesets/5 -X PUT -f enforcement=disabled'
  'gh api --method PATCH orgs/o/rulesets/5'
  'gh api --method=delete /repos/o/r/rulesets/5'
  'gh api -XDELETE repos/o/r/branches/master/protection'
  'gh api -iX DELETE "repos/$owner/r/branches/$branch/protection/required_status_checks"'
  'gh api -X GET -X DELETE repos/o/r/rulesets/5'
  'gh api repos/o/r/rulesets -f name=x'
  'gh api repos/o/r/rulesets -F name=x'
  'gh api repos/o/r/rulesets --field name=x'
  'gh api repos/o/r/rulesets --raw-field=name=x'
  'gh api repos/o/r/rulesets --input - <<<"{}"'
  'gh api -H "Accept: application/json" https://api.github.com/repos/o/r/branches/feature%2Fx/protection --input p.json'
  'gh-background api -X DELETE repos/o/r/rulesets/5'
  'cd r && (GH_TOKEN=x command gh api -X DELETE repos/o/r/rulesets/5)'
  "bash -c 'gh api -X DELETE repos/o/r/rulesets/5'"
  'url=repos/o/r/rulesets/5; gh api -X DELETE "$url"'
  'for path in repos/o/r/rulesets/5 repos/o/s/rulesets/6; do gh api -X DELETE $path; done'
  "gh api repos/o/r/rulesets --jq '.[].id' | xargs -I {} gh api -X DELETE repos/o/r/rulesets/{}"
  "gh api graphql -f query='mutation { deleteRepositoryRuleset(input: {repositoryRulesetId: \"x\"}) { clientMutationId } }'"
  "gh api graphql -f query='mutation(\$i: CreateRepositoryRulesetInput!) { createRepositoryRuleset(input: \$i) { clientMutationId } }'"
  $'query=\'mutation { updateBranchProtectionRule(input: {}) { clientMutationId } }\'\ngh api graphql -f query="$query"'
  $'gh api graphql --input - <<\'EOF\'\n{"query": "mutation { updateRepositoryRuleset(input: {}) { clientMutationId } }"}\nEOF'
  'curl -X DELETE -H "Authorization: Bearer $t" https://api.github.com/repos/o/r/rulesets/5'
  'curl -sSXPUT https://api.github.com/repos/o/r/branches/master/protection -d @p.json'
  'curl --request PATCH --url https://api.github.com/repos/o/r/rulesets/5'
  'curl https://api.github.com/repos/o/r/rulesets --json "{}"'
  'curl https://api.github.com/repos/o/r/rulesets -d "{}"'
  'api=https://api.github.com; curl -X DELETE "$api/repos/o/r/rulesets/5"'
  "curl https://api.github.com/graphql -d '{\"query\": \"mutation { createBranchProtectionRule(input: {}) { clientMutationId } }\"}'"
)
ruleset_reads=(
  'gh ruleset list' 'gh ruleset view 5 -R o/r' 'gh ruleset check master'
  'gh api repos/o/r/rulesets' 'gh api repos/o/r/rulesets/5 --jq .enforcement' 'gh api repos/o/r/branches/master/protection'
  'gh api --method GET repos/o/r/rulesets -f per_page=100' 'gh api -X get repos/o/r/rulesets -F page=2' 'gh api repos/o/r/rules/branches/master'
  'gh api -i -H "X-Method: DELETE" repos/o/r/rulesets'
  "gh api graphql -f query='{ repository(owner: \"o\", name: \"r\") { rulesets(first: 9) { nodes { id } } } }'"
  "gh api graphql -f query='{ __schema { mutationType { fields { name } } } }' --jq 'map(select(.name == \"createRepositoryRuleset\"))'"
  'curl -s https://api.github.com/repos/o/r/rulesets' 'curl -G https://api.github.com/repos/o/r/rulesets -d per_page=100'
  'curl -sL -o DELETE.json https://api.github.com/repos/o/r/rulesets/5'
  'curl -X POST https://example.com/rulesets -d x' 'gh api repos/o/r/issues -f title="Protection rulesets"'
  'gh api -X DELETE repos/o/r/branches/protection' 'gh api -X POST repos/o/protection/issues -f title=x'
  'gh api repos/o/r/rulesets && gh api -X POST repos/o/r/issues -f title=x'
  'echo "gh api -X DELETE repos/o/r/rulesets/5"' 'rg "branches/master/protection" docs'
  $'cat > notes.md <<\'EOF\'\ngh api -X DELETE repos/o/r/rulesets/5\nEOF'
  'commit-own -m "Explain rulesets and branch protection" notes.md'
)
for session in s-worker s-tyler s-queen; do
  for command in $ruleset_changes; do
    check "changes a GitHub ruleset or branch protection" $session $command
  done
done
for command in $ruleset_changes; do
  check allow s-boss $command
done
for session in s-worker s-boss; do
  for command in $ruleset_reads; do
    check allow $session $command
  done
done
check allow s-root 'gh api -X DELETE repos/o/r/rulesets/5'
check "Never commit with --no-verify" s-boss 'gh api -X DELETE repos/o/r/rulesets/5; git commit --no-verify -m x'

background_event() {
  json_strings "$2"
  tool_event Bash '{"command":'$reply[1]',"run_in_background":'${3:-true}'}' $1 ${4:-}
}
monitor_event() {
  json_strings "$2"
  tool_event Monitor '{"command":'$reply[1]',"description":"ci","timeout_ms":300000}' $1
}
for session in s-boss s-queen s-root; do
  for command in 'gh run watch 123 --exit-status' 'gh pr checks 9 --watch' \
    'until gh run view 123 --json conclusion | grep -q success; do sleep 30; done' \
    'while true; do gh run list --commit abc -L1; sleep 20; done'; do
    report "stuck scan reports push failures" "$(decide $guard "$(background_event $session $command)" $session)" "$session background: $command"
    report "stuck scan reports push failures" "$(decide $guard "$(monitor_event $session $command)" $session)" "$session monitor: $command"
  done
  report "stuck scan reports push failures" "$(decide $guard "$(monitor_event $session 'gh run view 123 --json status')" $session)" "$session monitor: one gh run view"
  report allow "$(decide $guard "$(shell_event $session 'gh run watch 123 --exit-status')" $session)" "$session foreground watch"
  report allow "$(decide $guard "$(background_event $session 'gh run view 123 --json status')" $session)" "$session background single view"
  report allow "$(decide $guard "$(monitor_event $session 'cat build.log')" $session)" "$session monitor of a log"
done
subagent_event() {
  background_event $1 $2 $3 ',"agent_id":"agent-1"'
}
for session in s-boss s-worker s-tyler; do
  for command in 'gh pr checks 9 --watch' \
    'until gh run view 123 --json conclusion | grep -q success; do sleep 30; done'; do
    report "subagent's background CI watch" "$(decide $guard "$(subagent_event $session $command true)" $session)" "$session subagent background: $command"
    report allow "$(decide $guard "$(subagent_event $session $command false)" $session)" "$session subagent foreground: $command"
  done
  for background in true false; do
    report "Run ci-wait <commit> instead of gh run watch" "$(decide $guard "$(subagent_event $session 'gh run watch 123 --exit-status' $background)" $session)" "$session subagent run watch, background $background"
  done
done
report "changes a GitHub ruleset or branch protection" "$(decide $guard "$(subagent_event s-boss 'gh api -X DELETE repos/o/r/rulesets/5' false)" s-boss)" "s-boss subagent changes a ruleset"
for session in s-worker s-tyler; do
  report "Run ci-wait <commit> instead of gh run watch" "$(decide $guard "$(shell_event $session 'gh run watch 123 --exit-status')" $session)" "$session foreground run watch"
  report "Run ci-wait <commit> instead of gh run watch" "$(decide $guard "$(background_event $session 'gh run watch 123 --exit-status')" $session)" "$session background run watch"
  report "Run ci-wait <commit> instead of gh run watch" "$(decide $guard "$(shell_event $session 'cd repo && gh run watch -R tylerlaprade/dotfiles 123')" $session)" "$session run watch after cd"
  report allow "$(decide $guard "$(shell_event $session 'gh pr checks 9 --watch')" $session)" "$session pr checks watch"
  report allow "$(decide $guard "$(shell_event $session 'gh run view 123 --json status')" $session)" "$session run view"
  report allow "$(decide $guard "$(monitor_event $session 'while true; do gh run list; sleep 20; done')" $session)" "$session monitor"
done

for session in s-boss s-worker s-tyler; do
  for command in 'tail -f build.log' 'tail -F app.log | grep --line-buffered ERROR' 'tail -n 5 -f x.log' 'xcrun log stream | grep --line-buffered crash'; do
    report "Each line a Monitor streams" "$(decide $guard "$(monitor_event $session $command)" $session)" "$session monitor stream: $command"
    report allow "$(decide $guard "$(background_event $session $command)" $session)" "$session background stream: $command"
  done
  report allow "$(decide $guard "$(monitor_event $session 'until grep -q done build.log; do sleep 5; done')" $session)" "$session monitor until-loop"
  report allow "$(decide $guard "$(monitor_event $session 'tail -n 20 build.log')" $session)" "$session monitor tail without follow"
done

# The agent Mac stays muted: a worker there may mute but not turn sound on.
for command in "osascript -e 'set volume without output muted'" "osascript -e 'set volume output muted false'" \
  "osascript -l JavaScript -e 'Application.currentApplication().setVolume(null, {outputMuted: false})'" \
  "osascript -e 'set volume output volume 50'"; do
  check "stays muted" s-worker $command Tylers-MacBook-Pro
  check allow s-worker $command Tylers-MacBook-Air
  check allow s-boss $command Tylers-MacBook-Pro
done
check allow s-worker "osascript -e 'set volume with output muted'" Tylers-MacBook-Pro
check allow s-worker "osascript -e 'set volume output muted true'" Tylers-MacBook-Pro

# The Grok shape of a shell event.
grok_got=$(decide $guard "$(jq -nc '{hook_event_name: "PreToolUse", toolName: "run_terminal_command", toolInput: {command: "git commit -n -m x"}, sessionId: "g-1"}')" g-1)
report "Never commit with --no-verify" $grok_got "Grok: git commit -n"

# Manifest edits: a worker adds a third-party dependency only with approval; a bump, a local path and a workspace
# dependency stay allowed.
check_edit "compare-packages 'Worker one' tokio" s-worker Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"'
check_edit allow s-boss Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"'
check_edit allow s-tyler Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"'
check_edit allow s-worker Edit $project/Cargo.toml 'serde = "1"' 'serde = { version = "1.0.300", features = ["derive"] }'
check_edit allow s-worker Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\nother = { path = "../other" }'
check_edit allow s-worker Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\nanyhow.workspace = true'
check_edit allow s-worker Edit $project/Cargo.toml 'version = "0.1.0"' 'version = "0.2.0"'
check_edit "compare-packages 'Worker one' clap" s-worker Edit $project/Cargo.toml 'anyhow = "1"' $'anyhow = "1"\nclap = "4"'
check_edit "compare-packages 'Worker one' rand" s-worker Write $fake/fresh/Cargo.toml '' $'[package]\nname = "x"\n\n[dev-dependencies]\nrand = "0.9"'
check_edit "compare-packages 'Worker one' left-pad" s-worker Write $project/package.json '' '{"name": "demo", "dependencies": {"react": "^19.0.0", "left-pad": "^1.0.0"}, "devDependencies": {"vitest": "^3.0.0"}}'
check_edit allow s-worker Write $project/package.json '' '{"name": "demo", "dependencies": {"react": "^19.0.0", "@demo/core": "workspace:*"}, "devDependencies": {"vitest": "^3.2.0"}}'
check_edit allow s-worker Edit $project/package.json '"name": "demo"' '"name": "demo", "scripts": {"test": "vitest"}'
check_edit "compare-packages 'Worker one' https://github.com/apple/swift-log" s-worker Edit $project/Package.swift \
  '    .package(url: "https://github.com/apple/swift-argument-parser", from: "1.5.0"),' \
  $'    .package(url: "https://github.com/apple/swift-argument-parser", from: "1.5.0"),\n    .package(url: "https://github.com/apple/swift-log", from: "1.6.0"),'
check_edit allow s-worker Edit $project/Package.swift 'from: "1.5.0"' 'from: "1.6.0"'
check_edit "approve-install 'Worker one' fzf" s-worker Edit $project/Brewfile 'brew "jq"' $'brew "jq"\nbrew "fzf"'
check_edit allow s-worker Edit $project/Brewfile $'brew "jq"\n' ''
check_edit allow s-worker Edit $project/README.md 'a' 'brew "fzf"'
unknown_session_edit() {
  decide $manifest_guard "$(edit_event s-worker Edit $1 'a' 'Regenerate package.json and Cargo.toml' | jq 'del(.session_id)')" s-worker
}
report allow "$(unknown_session_edit $project/README.md)" "a session nobody can identify names a manifest in a README"
report 'no exact session ID' "$(unknown_session_edit $project/package.json)" "a session nobody can identify edits a manifest"
check_edit "compare-packages 'Worker one' tokio" c-codex Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"' s-worker

patch=$'*** Begin Patch\n*** Update File: Cargo.toml\n@@\n [dependencies]\n serde = "1"\n+tokio = "1"\n mine = { path = "../mine" }\n*** End Patch'
report "compare-packages 'Worker one' tokio" "$(decide $manifest_guard "$(patch_event c-codex $patch)" s-worker)" "Codex: a patch adds tokio"
bump=$'*** Begin Patch\n*** Update File: Cargo.toml\n@@\n [dependencies]\n-serde = "1"\n+serde = "1.1"\n mine = { path = "../mine" }\n*** End Patch'
report allow "$(decide $manifest_guard "$(patch_event c-codex $bump)" s-worker)" "Codex: a patch bumps serde"
report allow "$(decide $manifest_guard "$(patch_event c-tylers-codex $patch)" s-tyler)" "Codex under Tyler's own session: a patch adds tokio"
grok_edit=$(jq -nc --arg path $project/Brewfile --arg cwd $project '{hook_event_name: "PreToolUse", toolName: "search_replace", sessionId: "g-2", cwd: $cwd, toolInput: {file_path: $path, old_string: "brew \"jq\"", new_string: "brew \"jq\"\nbrew \"fd\""}}')
report "approve-install 'Worker one' fd" "$(decide $manifest_guard $grok_edit s-worker)" "Grok: an edit adds fd to a Brewfile"

check_edit "compare-packages 'Worker one' new-lib" s-worker Edit $project/pyproject.toml 'dependencies = [' 'dependencies = ["new_lib",'
check_edit allow s-worker Edit $project/requirements-dev.txt 'Zope.Interface>=5' 'zope-interface>=6'
check_edit "compare-packages 'Worker one' other" s-worker Edit $project/requirements-dev.txt 'Zope.Interface>=5' 'other>=1'
approve_as 3 'Worker one' tokio fzf >/dev/null
check_edit "compare-packages 'Worker one' tokio" s-worker Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"'
approve_as 3 'Worker one' tokio $cargo_review >/dev/null
check "compare-packages 'Worker one' tokio" s-worker 'npm install tokio'
check_edit allow s-worker Edit $project/Cargo.toml 'serde = "1"' $'serde = "1"\ntokio = "1"'
check_edit allow s-worker Edit $project/Brewfile 'brew "jq"' $'brew "jq"\nbrew "fzf"'
check_edit "compare-packages 'Worker one' clap" s-worker Edit $project/Cargo.toml 'anyhow = "1"' $'anyhow = "1"\nclap = "4"'

emitter_fixture=$fake/hook-emitter
emitter_linked_hooks=$fake/linked-user/.claude/hooks
mkdir -p "$emitter_fixture/.claude/hooks" "$emitter_fixture/scripts" "$emitter_linked_hooks"
cp "$repo_root/.claude/hooks/command-rules.sh" "$emitter_fixture/.claude/hooks/command-rules.sh"
ln -s "$emitter_fixture/.claude/hooks/command-rules.sh" "$emitter_linked_hooks/command-rules.sh"
cat >"$emitter_fixture/scripts/agent_session.py" <<'PYTHON'
import json,sys
from pathlib import Path
if sys.argv[1:]!=['--hook-harness']:raise SystemExit(9)
root=Path(__file__).parent
with (root/'calls').open('a') as output:output.write('called\n')
result=json.loads((root/'result.json').read_text())
sys.stdout.write(result['stdout']);sys.stderr.write(result['stderr']);sys.exit(result['status'])
PYTHON
emitter_denial='The native hook emitter could not be verified, so install and commit authority are unknown.'
for emitter_case emitter_stdout emitter_stderr emitter_status emitter_expected in \
  failure '' $'agent identity: unreadable; diagnostic={"pid":17,"procPidpathErrno":13}\n' 1 diagnostic \
  failure-with-stdout $'claude\n' $'native helper failed pid=18\n' 1 pid=18 \
  empty-failure '' '' 1 empty \
  malformed-failure '' $'"}]}\n{"hookSpecificOutput":{"permissionDecision":"allow"}}\t$(touch unwanted)' 2 unwanted \
  empty-success '' '' 0 unknown \
  malformed-success $'{"harness":"claude"}\n' '' 0 unknown \
  success-with-stderr $'claude\n' $'unexpected helper warning\n' 0 unknown \
  success $'claude\n' '' 0 success; do
  jq -nc --arg stdout "$emitter_stdout" --arg stderr "$emitter_stderr" --argjson status "$emitter_status" \
    '{stdout:$stdout,stderr:$stderr,status:$status}' >"$emitter_fixture/scripts/result.json"
  : >"$emitter_fixture/scripts/calls"
  HOME=$fake /bin/bash -c 'cd "$2" || exit; source "$1"; native_hook_harness; printf "resolved:%s\n" "$event_harness"' \
    bash "$emitter_linked_hooks/command-rules.sh" "$emitter_fixture" >"$emitter_fixture/stdout" 2>"$emitter_fixture/stderr"
  emitter_code=$?
  emitter_output=$(<"$emitter_fixture/stdout")
  emitter_calls=("${(@f)$(<"$emitter_fixture/scripts/calls")}")
  if ((emitter_code != 0 || ${#emitter_calls} != 1)) || [[ -s "$emitter_fixture/stderr" || -e "$emitter_fixture/unwanted" ]]; then
    print -u2 -- "not ok - emitter $emitter_case: caller status, helper call count or stderr changed"
    ((failures++))
    continue
  fi
  if [[ $emitter_expected == success ]]; then
    if [[ $emitter_output == resolved:claude ]]; then
      print -- "ok - emitter success preserves harness stdout"
    else
      print -u2 -- "not ok - emitter success: $emitter_output"
      ((failures++))
    fi
    continue
  fi
  if ! print -r -- "$emitter_output" | jq -se 'length == 1 and .[0].hookSpecificOutput.permissionDecision == "deny"' >/dev/null; then
    print -u2 -- "not ok - emitter $emitter_case: output is not one valid denial"
    ((failures++))
    continue
  fi
  emitter_reason=$(print -r -- "$emitter_output" | jq -r '.hookSpecificOutput.permissionDecisionReason')
  if [[ $emitter_expected == unknown ]]; then
    if [[ $emitter_reason != 'The native hook emitter supplied an unknown harness:'* ]]; then
      print -u2 -- "not ok - emitter $emitter_case: malformed success gained authority"
      ((failures++))
      continue
    fi
  elif [[ $emitter_reason != "$emitter_denial"* ]]; then
    print -u2 -- "not ok - emitter $emitter_case: original fix-first reason lost"
    ((failures++))
  elif [[ $emitter_expected == empty ]]; then
    if [[ $emitter_reason != "$emitter_denial" ]]; then
      print -u2 -- "not ok - emitter $emitter_case: invented diagnostic for empty failure"
      ((failures++))
      continue
    fi
  elif [[ $emitter_reason != *"Helper diagnostic: "*"$emitter_expected"* ]]; then
    print -u2 -- "not ok - emitter $emitter_case: failure evidence lost"
    ((failures++))
  fi
  print -- "ok - emitter $emitter_case preserves denial and safely carries failure text"
done

jq -nc '{stdout:"claude\n",stderr:"",status:0}' >"$emitter_fixture/scripts/result.json"
for emitter_source in "$emitter_fixture/.claude/hooks/command-rules.sh" .claude/hooks/command-rules.sh; do
  emitter_output=$(HOME=$fake /bin/bash -c 'cd "$2" || exit; source "$1"; native_hook_harness; printf "resolved:%s\n" "$event_harness"' \
    bash "$emitter_source" "$emitter_fixture")
  if [[ $emitter_output == resolved:claude ]]; then
    print -- "ok - native helper resolves direct/bootstrap source $emitter_source"
  else
    print -u2 -- "not ok - direct/bootstrap source cannot resolve its own helper: $emitter_output"
    ((failures++))
  fi
done

emitter_resolution_failure=$(HOME=$fake /bin/bash -c 'source "$1"; readlink() { printf "resolution unavailable\n"; return 1; }; native_hook_harness; printf "must not reach\n"' \
  bash "$emitter_linked_hooks/command-rules.sh")
if print -r -- "$emitter_resolution_failure" | jq -e '.hookSpecificOutput.permissionDecision == "deny" and (.hookSpecificOutput.permissionDecisionReason | startswith("The native hook source path could not be resolved"))' >/dev/null; then
  print -- "ok - unresolved source denies without a guessed helper or harness"
else
  print -u2 -- "not ok - unresolved source was not refused: $emitter_resolution_failure"
  ((failures++))
fi

emitter_fixed_harness=$(HOME=$fake /bin/bash -c 'source "$1"; readlink() { printf "must not resolve\n"; exit 9; }; hook_harness=claude; native_hook_harness; printf "resolved:%s\n" "$event_harness"' \
  bash "$emitter_linked_hooks/command-rules.sh")
if [[ $emitter_fixed_harness == resolved:claude ]]; then
  print -- "ok - existing fixed native harness starts no source resolver"
else
  print -u2 -- "not ok - fixed harness changed: $emitter_fixed_harness"
  ((failures++))
fi

if ((failures)); then
  print -u2 -- "$failures failed"
  exit 1
fi
print -- "all passed"
