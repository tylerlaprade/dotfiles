#!/usr/bin/env zsh
# Tests for scripts/bin/commit-own in a scratch repo.
# Run by hand: tests/commit-own.zsh — exit 0 for pass, 1 for fail.

commit_own="${0:A:h:h}/scripts/bin/commit-own"
agent_trailers="${0:A:h:h}/scripts/agent-trailers.sh"
failures=0

expect() {
  local description="$1"; shift
  if "$@"; then print -- "ok - $description"; else print -u2 -- "not ok - $description"; (( failures++ )); fi
}

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
cd "$scratch" || exit 1
git init -q . && git config user.name Test && git config user.email test@example.com
print base > mine.txt; print base > doomed.txt; print base > theirs.txt; print base > 'ride along.txt'
git add . && git commit -qm base

print edited > mine.txt
print fresh > new.txt
rm doomed.txt
print theirs-edited > theirs.txt
git add theirs.txt

"$commit_own" -m "own work" mine.txt new.txt doomed.txt
expect "exits 0" test $? -eq 0
expect "commit holds exactly the named paths" test "$(git show --name-only --format= HEAD | sort | tr '\n' ' ')" = "doomed.txt mine.txt new.txt "
expect "other session's staged file stays staged" test "$(git diff --cached --name-only)" = "theirs.txt"
expect "other session's file is not in HEAD" test "$(git show HEAD:theirs.txt)" = base
expect "named paths are clean in the real index" test -z "$(git status --porcelain -- mine.txt new.txt doomed.txt)"
expect "deletion committed" test -z "$(git ls-tree HEAD doomed.txt)"
expect "message kept" test "$(git log -1 --format=%s)" = "own work"

print more > mine.txt
print "from stdin\n\nTrailer: yes" | "$commit_own" mine.txt
expect "stdin message with trailer" test "$(git log -1 --format='%(trailers:key=Trailer,valueonly)')" = "yes"

"$commit_own" -m nothing mine.txt 2> err.txt
expect "unchanged path fails" test $? -eq 1
expect "failure names the path" grep -q "no changes in mine.txt" err.txt

print '#!/bin/sh\nexit 1' > .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
print hooked > mine.txt
"$commit_own" -m blocked mine.txt 2> /dev/null
expect "failing hook fails the command" test $? -ne 0
expect "hook failure commits nothing" test "$(git log -1 --format=%s)" = "from stdin"

cat > .git/hooks/pre-commit <<'EOF'
#!/bin/sh
printf 'fixed\n' > 'ride along.txt'
git add 'ride along.txt'
git update-index --cacheinfo "100644,$(printf 'formatted\n' | git hash-object -w --stdin),mine.txt"
EOF
print unformatted > mine.txt
"$commit_own" -m "fixer at work" mine.txt
expect "fixer's extra file is committed" test "$(git show 'HEAD:ride along.txt')" = fixed
expect "real index matches the commit for every path it changed" test -z "$(git diff --cached --name-only HEAD -- mine.txt 'ride along.txt')"
expect "real index holds the committed fix, not the working copy" test "$(git show :mine.txt)" = formatted
expect "other session's staged file stays staged past a fixer" test "$(git diff --cached --name-only)" = "theirs.txt"

wait_until() {
  local tries=0
  until "$@"; do
    (( ++tries > 600 )) && return 1
    sleep 0.05
  done
}

flags="$scratch/race-flags"
home="$scratch/race-home"
mkdir -p "$flags" "$home/.claude/sessions"
print '{"sessionId": "session-a", "name": "Session A"}' > "$home/.claude/sessions/4101.json"
print '{"sessionId": "session-b", "name": "Session B"}' > "$home/.claude/sessions/4102.json"
git init -q "$scratch/race" && cd "$scratch/race" || exit 1
git config user.name Test && git config user.email test@example.com
print base > a.txt; print base > b.txt
git add . && git commit -qm base
base=$(git rev-parse HEAD)
cat > .git/hooks/prepare-commit-msg <<'EOF'
#!/bin/sh
touch "$RACE_FLAGS/$CLAUDE_PID"
while [ ! -e "$RACE_FLAGS/release" ]; do sleep 0.05; done
exec "$AGENT_TRAILERS" "$@"
EOF
chmod +x .git/hooks/prepare-commit-msg
print edited > a.txt; print edited > b.txt

commit_as() {
  local session_pid="$1"; shift
  (
    unset CODEX_THREAD_ID GROK_SESSION_ID OPENCODE_PID ANTIGRAVITY_CONVERSATION_ID
    export HOME="$home" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 CLAUDE_PID="$session_pid"
    export RACE_FLAGS="$flags" AGENT_TRAILERS="$agent_trailers"
    "$commit_own" "$@" 2> "$flags/$session_pid.err"
  )
}
second_waits_or_races() { grep -q "waiting for another commit-own" "$flags/4102.err" || test -e "$flags/4102" }

commit_as 4101 -m "work of session A" a.txt &
first=$!
expect "first commit reaches its message hook" wait_until test -e "$flags/4101"
commit_as 4102 -m "work of session B" b.txt &
second=$!
expect "second commit either waits or reaches its hook" wait_until second_waits_or_races
expect "second commit has not reached its hook while the first is in it" test ! -e "$flags/4102"
touch "$flags/release"
wait $first; first_status=$?
wait $second; second_status=$?

session_of() { git log -1 --format="%(trailers:key=$2,valueonly,separator=%x2C)" --grep="^$1\$" }
expect "first commit-own exits 0" test $first_status -eq 0
expect "second commit-own exits 0" test $second_status -eq 0
expect "both commits land, one on the other" test "$(git rev-list --count "$base"..HEAD)" -eq 2
expect "first commit carries only its own session id" test "$(session_of 'work of session A' Agent-Session-Id)" = session-a
expect "first commit carries only its own session name" test "$(session_of 'work of session A' Agent-Session)" = "Session A"
expect "second commit carries only its own session id" test "$(session_of 'work of session B' Agent-Session-Id)" = session-b
expect "second commit carries only its own session name" test "$(session_of 'work of session B' Agent-Session)" = "Session B"
expect "second commit-own says once what it waits on" test "$(grep -c "waiting for another commit-own in this checkout" "$flags/4102.err")" -eq 1

(( failures == 0 ))
