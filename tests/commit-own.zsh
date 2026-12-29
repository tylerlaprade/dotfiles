#!/usr/bin/env zsh
# Tests for scripts/bin/commit-own in a scratch repo.
# Run by hand: tests/commit-own.zsh — exit 0 for pass, 1 for fail.

commit_own="${0:A:h:h}/scripts/bin/commit-own"
agent_trailers="${0:A:h:h}/scripts/agent-trailers.sh"
commit_turn="${0:A:h:h}/scripts/commit-turn.sh"
failures=0

expect() {
  local description="$1"; shift
  if "$@"; then print -- "ok - $description"; else print -u2 -- "not ok - $description"; (( failures++ )); fi
}

export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=maintenance.auto GIT_CONFIG_VALUE_0=false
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

(
  hunks=$scratch/hunks
  git init -q "$hunks" && cd "$hunks" || exit 1
  git config user.name Test && git config user.email test@example.com
  mkdir sub
  seq 1 40 > shared.txt; print base > whole.txt; print base > theirs.txt
  git add . && git commit -qm base
  sed -i '' -e 's/^3$/mine/' -e 's/^20$/theirs/' -e 's/^37$/unstaged/' shared.txt
  sed 's/^3$/mine/' <(git show HEAD:shared.txt) > only-mine.txt
  git show HEAD:shared.txt > base.txt
  git diff --no-ext-diff --no-index base.txt only-mine.txt | sed -e 's#a/base.txt#a/shared.txt#' -e 's#b/only-mine.txt#b/shared.txt#' > mine.patch
  sed -e 's/^20$/theirs/' base.txt > staged-version.txt
  git update-index --cacheinfo "100644,$(git hash-object -w staged-version.txt),shared.txt"
  print theirs-edited > theirs.txt && git add theirs.txt
  print edited > whole.txt
  worktree_before=$(cat shared.txt)

  (cd sub && "$commit_own" -m "my hunks" --patch ../mine.patch ../whole.txt)
  expect "a patch and a whole path commit together from a subfolder" test $? -eq 0
  expect "the commit holds the patched file and the whole one" test "$(git show --name-only --format= HEAD | sort | tr '\n' ' ')" = "shared.txt whole.txt "
  expect "the commit holds only the patch's hunk" test "$(git show HEAD:shared.txt)" = "$(cat only-mine.txt)"
  expect "the working tree keeps every edit" test "$(cat shared.txt)" = "$worktree_before"
  expect "the other session's hunk in the same file stays staged, on top of mine" \
    test "$(git show :shared.txt)" = "$(sed -e 's/^20$/theirs/' only-mine.txt)"
  expect "the other session's file stays staged past a patch" test "$(git diff --cached --name-only | tr '\n' ' ')" = "shared.txt theirs.txt "

  before=$(git rev-parse HEAD)
  "$commit_own" -m "stale" --patch mine.patch 2> /dev/null
  expect "a patch that doesn't apply to HEAD fails" test $? -ne 0
  expect "a patch that doesn't apply commits nothing" test "$(git rev-parse HEAD)" = "$before"
  expect "a failed patch leaves what others staged" test "$(git diff --cached --name-only | tr '\n' ' ')" = "shared.txt theirs.txt "

  "$commit_own" -m "no such patch" --patch missing.patch 2> /dev/null
  expect "a missing patch file is refused" test $? -eq 2
  exit $failures
) || ((failures++))

(
  unborn=$scratch/unborn
  git init -q "$unborn" && cd "$unborn" || exit 1
  git config user.name Test && git config user.email test@example.com
  print own > mine.txt
  print foreign > theirs.txt
  git add theirs.txt
  foreign_index=$(git ls-files --stage -- theirs.txt)
  "$commit_own" -m "first owned commit" mine.txt
  expect "an unborn branch accepts its first owned commit" test $? -eq 0
  expect "the root commit contains only the requested file" test "$(git ls-tree --name-only HEAD)" = mine.txt
  expect "the first commit preserves the foreign index entry exactly" test "$(git ls-files --stage -- theirs.txt)" = "$foreign_index"
  expect "the foreign file stays staged after the first commit" test "$(git diff --cached --name-only)" = theirs.txt
  expect "the first owned file is clean in the real index" test -z "$(git status --porcelain -- mine.txt)"
  expect "the first owned commit has no invented parent" test "$(git rev-list --count HEAD)" -eq 1
  exit $failures
) || ((failures++))

wait_until() {
  local tries=0
  until "$@"; do
    (( ++tries > 600 )) && return 1
    sleep 0.05
  done
}

flags="$scratch/race-flags"
race_home="$scratch/race-home"
mkdir -p "$race_home/.claude/sessions"
print '{"sessionId": "session-a", "name": "Session A"}' > "$race_home/.claude/sessions/4101.json"
print '{"sessionId": "session-b", "name": "Session B"}' > "$race_home/.claude/sessions/4102.json"
cat > "$scratch/actor-trailers.py" <<'PYTHON'
import importlib.util,json,os,sys
from pathlib import Path
source=Path(os.environ['AGENT_TRAILERS']).with_suffix('.py')
sys.path.insert(0,str(source.parent))
from agent_session import Session
spec=importlib.util.spec_from_file_location('commit_actor_trailers_fixture',source)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
record=json.loads((Path.home()/'.claude/sessions'/f"{os.environ['CLAUDE_PID']}.json").read_text())
actor=Session('Claude Code',record['sessionId'],record['name'],str(Path.cwd()))
module.current_session=lambda:actor
module.add_trailers(sys.argv[1])
PYTHON
git init -q "$scratch/race" && cd "$scratch/race" || exit 1
git config user.name Test && git config user.email test@example.com
git config hook.commit-turn.event pre-commit && git config hook.commit-turn.command "$commit_turn"
print base > a.txt; print base > b.txt
git add . && git commit -qm base
base=$(git rev-parse HEAD)
cat > .git/hooks/prepare-commit-msg <<'HOOK'
#!/bin/sh
touch "$RACE_FLAGS/$CLAUDE_PID"
while [ ! -e "$RACE_FLAGS/release" ]; do sleep 0.05; done
exec /opt/homebrew/bin/python3 "$ACTOR_TRAILERS_FIXTURE" "$@"
HOOK
chmod +x .git/hooks/prepare-commit-msg

new_race() {
  rm -rf "$flags" && mkdir -p "$flags"
  print "$1" > a.txt; print "$1" > b.txt
}
as_session() {
  unset CODEX_THREAD_ID GROK_SESSION_ID OPENCODE_PID OPENCODE_SESSION_ID MUSE_SESSION_ID
  export HOME="$race_home" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 CLAUDE_PID="$1"
  export RACE_FLAGS="$flags" AGENT_TRAILERS="$agent_trailers"
  export ACTOR_TRAILERS_FIXTURE="$scratch/actor-trailers.py"
}
start_as() {
  local session=$1 name=$2
  shift 2
  (
    as_session $session
    sh -c 'echo $$ > "$0"; exec "$@"' "$flags/$name.pid" "$@" 2> "$flags/$name.err"
    print $? > "$flags/$name.ending"
    mv "$flags/$name.ending" "$flags/$name.status"
  ) &
}
ended() { test -e "$flags/$1.status" }
session_of() { git log -1 --format="%(trailers:key=$2,valueonly,separator=%x2C)" --grep="^$1\$" }
expect_own_trailers() {
  local subject="$1" id="$2" name="$3"
  expect "'$subject' carries only its own session id" test "$(session_of "$subject" Agent-Session-Id)" = "$id"
  expect "'$subject' carries only its own session name" test "$(session_of "$subject" Agent-Session)" = "$name"
}

new_race "two commit-owns"
start_as 4101 first "$commit_own" -m "work of session A" a.txt
expect "first commit-own reaches its message hook" wait_until test -e "$flags/4101"
start_as 4102 second "$commit_own" -m "work of session B" b.txt
second_waits_or_races() { grep -q "waiting for" "$flags/second.err" || test -e "$flags/4102" }
expect "second commit-own either waits or reaches its hook" wait_until second_waits_or_races
expect "second commit-own has not reached its hook while the first is in it" test ! -e "$flags/4102"
touch "$flags/release"
expect "first commit ends" wait_until ended first
expect "second commit ends" wait_until ended second
expect "first commit-own exits 0" test "$(<"$flags/first.status")" -eq 0
expect "second commit-own exits 0" test "$(<"$flags/second.status")" -eq 0
expect "both commits land, one on the other" test "$(git rev-list --count "$base"..HEAD)" -eq 2
expect_own_trailers "work of session A" session-a "Session A"
expect_own_trailers "work of session B" session-b "Session B"
expect "second commit-own says once that it waits for the first" \
  test "$(grep -c "^commit-own: waiting for commit-own (process $(<"$flags/first.pid")), which is committing in this checkout" "$flags/second.err")" -eq 1

new_race "a plain commit during a commit-own"
git add b.txt
start_as 4101 own "$commit_own" -m "commit-own while a plain commit tries" a.txt
expect "commit-own reaches its message hook" wait_until test -e "$flags/4101"
start_as 4102 plain git commit -qm "plain commit refused"
plain_ends_or_races() { ended plain || test -e "$flags/4102" }
expect "plain commit either ends or reaches its hook" wait_until plain_ends_or_races
expect "refused commit never reaches its message hook" test ! -e "$flags/4102"
expect "refusal names the commit-own holding the turn" \
  grep -q "^commit-turn: commit-own (process $(<"$flags/own.pid")) is committing in this checkout" "$flags/plain.err"
touch "$flags/release"
expect "plain commit ends" wait_until ended plain
expect "commit-own ends" wait_until ended own
expect "plain commit is refused while commit-own holds the turn" test "$(<"$flags/plain.status")" -ne 0
expect "commit-own lands after the refusal" test "$(<"$flags/own.status")" -eq 0
expect_own_trailers "commit-own while a plain commit tries" session-a "Session A"
expect "plain commit's staged file stays staged" test "$(git diff --cached --name-only)" = b.txt
( as_session 4102; exec git commit -qm "plain commit after its turn" 2> "$flags/plain.err" )
expect "plain commit lands once the turn is free" test $? -eq 0
expect_own_trailers "plain commit after its turn" session-b "Session B"

new_race "a commit-own during a plain commit"
git add b.txt
start_as 4102 plain git commit -qm "plain commit holding the turn"
expect "plain commit reaches its message hook" wait_until test -e "$flags/4102"
start_as 4101 own "$commit_own" -m "commit-own after a plain commit" a.txt
expect "commit-own says it waits for the plain commit's git process" \
  wait_until grep -q "^commit-own: waiting for git commit (process $(<"$flags/plain.pid")), which is committing in this checkout" "$flags/own.err"
expect "commit-own has not reached its hook while the plain commit holds the turn" test ! -e "$flags/4101"
touch "$flags/release"
expect "plain commit ends" wait_until ended plain
expect "commit-own ends" wait_until ended own
expect "plain commit lands" test "$(<"$flags/plain.status")" -eq 0
expect "waiting commit-own lands on it" test "$(<"$flags/own.status")" -eq 0
expect "commit-own builds on the plain commit" test "$(git log -2 --format=%s | tr '\n' '|')" = "commit-own after a plain commit|plain commit holding the turn|"
expect_own_trailers "plain commit holding the turn" session-b "Session B"
expect_own_trailers "commit-own after a plain commit" session-a "Session A"
expect "commit-own says once what it waits on" test "$(grep -c "waiting for" "$flags/own.err")" -eq 1

git init -q "$scratch/reuse" && cd "$scratch/reuse" || exit 1
git config user.name Test && git config user.email test@example.com
print base > a.txt && git add . && git commit -qm base
export HOME="$scratch/reuse-home"
mkdir -p "$HOME"
msg="$scratch/reuse-msg.txt"

print "first message" > "$msg"
print one > a.txt
"$commit_own" -F "$msg" a.txt
expect "a message file's first use commits" test $? -eq 0
first_commit=$(git rev-parse --short HEAD)

print two > a.txt
"$commit_own" -F "$msg" a.txt 2> reuse-err.txt
expect "an unchanged message file is refused" test $? -ne 0
expect "the refusal names the earlier commit" grep -q "commit $first_commit in $(git rev-parse --show-toplevel)" reuse-err.txt
expect "the refusal says to write a fresh message file" grep -q "write a fresh message file" reuse-err.txt
expect "the refused commit adds nothing" test "$(git rev-list --count HEAD)" -eq 2

print "second message" > "$msg"
"$commit_own" -F "$msg" a.txt
expect "the same path with new content commits" test $? -eq 0
expect "the new content is the message" test "$(git log -1 --format=%s)" = "second message"

print three > a.txt
"$commit_own" -m "inline message" a.txt
expect "-m is unaffected" test $? -eq 0

print "hook message" > "$msg"
print four > a.txt
print '#!/bin/sh\nexit 1' > .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
"$commit_own" -F "$msg" a.txt 2> /dev/null
expect "a failing hook fails the command" test $? -ne 0
rm .git/hooks/pre-commit
"$commit_own" -F "$msg" a.txt
expect "a failed commit leaves the message file usable" test $? -eq 0

git init -q "$scratch/reuse-other" && cd "$scratch/reuse-other" || exit 1
git config user.name Test && git config user.email test@example.com
print base > b.txt && git add . && git commit -qm base
print five > b.txt
"$commit_own" -F "$msg" b.txt 2> reuse-other-err.txt
expect "a reused message file is refused in another repo" test $? -ne 0
expect "the cross-repo refusal names the first repo" grep -q "$scratch/reuse" reuse-other-err.txt

(( failures == 0 ))
