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

  "$commit_own" -m "no such patch" --patch missing.patch 2> usage.txt
  expect "a missing patch file is refused" test $? -eq 2
  expect "the usage says when to use --patch" grep -q "another session is also editing, use --patch" usage.txt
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

git init -q "$scratch/shared" && cd "$scratch/shared" || exit 1
git config user.name Test && git config user.email test@example.com
seq 1 40 > shared.txt; print base > unrelated.txt; print base > staged.txt; print base > doomed.txt
print base > moved.txt; print base > script.sh; print base > whole.txt; print base > fixed.txt
git add . && git commit -qm base

hold_turn() {
  sleep 600 &
  blocker=$!
  "$commit_turn" $blocker "another session's commit"
}
free_turn() {
  kill $blocker
  wait $blocker 2>/dev/null
}
call_and_wait() {
  local name=$1
  shift
  : > "$scratch/$name.err"
  ( "$commit_own" "$@" > "$scratch/$name.out" 2> "$scratch/$name.err" ) &
  caller=$!
  expect "$name waits for its turn" wait_until grep -q "waiting for" "$scratch/$name.err"
}
land_meanwhile() {
  local index="$scratch/landing-index" tree
  rm -f "$index"
  GIT_INDEX_FILE=$index git read-tree HEAD
  print -r -- "$2" > "$scratch/landing-content"
  GIT_INDEX_FILE=$index git update-index --add --cacheinfo "100644,$(git hash-object -w "$scratch/landing-content"),$1"
  tree=$(GIT_INDEX_FILE=$index git write-tree)
  git update-ref HEAD "$(git commit-tree "$tree" -p HEAD -m "landed meanwhile")"
  git update-index --add --cacheinfo "100644,$(git hash-object "$scratch/landing-content"),$1"
}
changed_lines() { git diff --no-ext-diff "$@" | grep '^[+-][^+-]' | tr '\n' ' ' }

print theirs-staged > staged.txt && git add staged.txt
staged_entry=$(git ls-files --stage -- staged.txt)

hold_turn
sed -i '' 's/^3$/mine/' shared.txt
rm doomed.txt
mv moved.txt renamed.txt
chmod +x script.sh
print fresh > new.txt
call_and_wait "a call with an edit, a deletion, a rename, a mode and a new file" \
  -m "as called" shared.txt doomed.txt moved.txt renamed.txt script.sh new.txt
sed -i '' 's/^30$/theirs/' shared.txt
print back > doomed.txt
print later > renamed.txt
chmod -x script.sh
print later > new.txt
free_turn
wait $caller
expect "it commits after the wait" test $? -eq 0
expect "an edit made during the wait stays out" test "$(changed_lines HEAD~1 HEAD -- shared.txt)" = "-3 +mine "
expect "that edit stays in the working tree, uncommitted" test "$(changed_lines -- shared.txt)" = "-30 +theirs "
expect "a file deleted before the call is deleted" test -z "$(git ls-tree HEAD doomed.txt)"
expect "its later copy stays in the working tree" test "$(<doomed.txt)" = back
expect "a rename lands whole" test "$(git ls-tree --name-only HEAD moved.txt renamed.txt)" = renamed.txt
expect "the renamed file keeps its content from the call" test "$(git show HEAD:renamed.txt)" = base
expect "a mode set before the call is committed" test "$(git ls-tree --format='%(objectmode)' HEAD script.sh)" = 100755
expect "a new file keeps its content from the call" test "$(git show HEAD:new.txt)" = fresh
expect "a new file keeps its later edit in the working tree" test "$(<new.txt)" = later
expect "an unrelated staged file is unchanged" test "$(git ls-files --stage -- staged.txt)" = "$staged_entry"

git checkout-index -f shared.txt renamed.txt script.sh new.txt && rm doomed.txt
hold_turn
print mine > whole.txt
rm renamed.txt
chmod -x script.sh
print another > another.txt
call_and_wait "a call another commit lands ahead of" -m "after another" whole.txt renamed.txt script.sh another.txt
land_meanwhile unrelated.txt landed
free_turn
wait $caller
expect "it lands on a commit that changed other paths" test $? -eq 0
expect "its parent is the commit that landed" test "$(git log -2 --format=%s | tr '\n' '|')" = "after another|landed meanwhile|"
expect "it commits only its own paths" \
  test "$(git show --name-only --no-renames --format= HEAD | sort | tr '\n' ' ')" = "another.txt renamed.txt script.sh whole.txt "
expect "the landed commit's file keeps its content" test "$(git show HEAD:unrelated.txt)" = landed
expect "the mode is right on the new base" test "$(git ls-tree --format='%(objectmode)' HEAD script.sh)" = 100644
expect "the staged file is still unchanged" test "$(git ls-files --stage -- staged.txt)" = "$staged_entry"

hold_turn
print mine-again > whole.txt
sed -i '' 's/^10$/mine too/' shared.txt
call_and_wait "a call whose path another commit changes" -m "stale" whole.txt shared.txt
land_meanwhile whole.txt landed
free_turn
landed=$(git rev-parse HEAD)
wait $caller
expect "it stops" test $? -eq 1
expect "it commits nothing" test "$(git rev-parse HEAD)" = "$landed"
expect "it names the path" grep -qx "  whole.txt" "$scratch/a call whose path another commit changes.err"
expect "it names no other path" test "$(grep -c '^  ' "$scratch/a call whose path another commit changes.err")" -eq 1
expect "the caller's edits stay" test "$(<whole.txt) $(changed_lines -- shared.txt)" = "mine-again -10 +mine too "
expect "the staged file is unchanged past a stop" test "$(git ls-files --stage -- staged.txt)" = "$staged_entry"
git checkout-index -f whole.txt shared.txt

hold_turn
sed -i '' -e 's/^5$/patched/' -e 's/^35$/theirs/' shared.txt
git show HEAD:shared.txt | sed 's/^5$/patched/' > "$scratch/patched.txt"
git show HEAD:shared.txt > "$scratch/unpatched.txt"
git diff --no-ext-diff --no-index "$scratch/unpatched.txt" "$scratch/patched.txt" |
  sed -e "s#a$scratch/unpatched.txt#a/shared.txt#" -e "s#b$scratch/patched.txt#b/shared.txt#" > "$scratch/own.patch"
print whole-with-patch > whole.txt
call_and_wait "a patch with a whole path" -m "patch and path" --patch "$scratch/own.patch" whole.txt
print rewritten > "$scratch/own.patch"
print later > whole.txt
land_meanwhile unrelated.txt landed-again
free_turn
wait $caller
expect "a patch and a path commit as called" test $? -eq 0
expect "only the patch's hunk is committed" test "$(changed_lines HEAD~1 HEAD -- shared.txt)" = "-5 +patched "
expect "the whole path is committed as called" test "$(git show HEAD:whole.txt)" = whole-with-patch
expect "both later edits stay uncommitted" test "$(changed_lines -- shared.txt whole.txt)" = "-35 +theirs -whole-with-patch +later "
git checkout-index -f shared.txt whole.txt

cat > .git/hooks/pre-commit <<'HOOK'
#!/bin/sh
sed -i '' 's/^31$/theirs during the hook/' shared.txt
git update-index --cacheinfo "100644,$(git show :fixed.txt | tr a-z A-Z | git hash-object -w --stdin),fixed.txt"
HOOK
chmod +x .git/hooks/pre-commit
sed -i '' 's/^12$/mine before the hook/' shared.txt
print tidy > fixed.txt
"$commit_own" -m "fixer" shared.txt fixed.txt > /dev/null
expect "a commit with a fixer lands" test $? -eq 0
expect "a fixer's rewrite of a committed file is committed" test "$(git show HEAD:fixed.txt)" = TIDY
expect "the real index holds the fixer's rewrite" test "$(git show :fixed.txt)" = TIDY
expect "an edit made while the fixers run stays out" test "$(changed_lines HEAD~1 HEAD -- shared.txt)" = "-12 +mine before the hook "
expect "that edit stays in the working tree too" test "$(changed_lines -- shared.txt)" = "-31 +theirs during the hook "
expect "the staged file is unchanged past a fixer" test "$(git ls-files --stage -- staged.txt)" = "$staged_entry"

rm .git/hooks/pre-commit
git checkout-index -f shared.txt fixed.txt
land_change() {
  local index="$scratch/landing-index" tree
  rm -f "$index"
  GIT_INDEX_FILE=$index git read-tree HEAD
  GIT_INDEX_FILE=$index git "$@"
  tree=$(GIT_INDEX_FILE=$index git write-tree)
  git update-ref HEAD "$(git commit-tree "$tree" -p HEAD -m "landed meanwhile")"
}
patch_from() {
  git show "HEAD:$1" > "$scratch/before.txt"
  sed "$2" "$scratch/before.txt" > "$scratch/after.txt"
  git diff --no-ext-diff --no-index "$scratch/before.txt" "$scratch/after.txt" |
    sed -e "s#a$scratch/before.txt#a/$1#" -e "s#b$scratch/after.txt#b/$1#" > "$scratch/own.patch"
}

hold_turn
patch_from shared.txt 's/^2$/my hunk/'
call_and_wait "a patch to a file another commit changes elsewhere" -m "beside a landed hunk" --patch "$scratch/own.patch"
land_meanwhile shared.txt "$(git show HEAD:shared.txt | sed 's/^25$/landed hunk/')"
free_turn
wait $caller
expect "a patch lands beside another commit's hunk" test $? -eq 0
expect "it changes only its own hunk" test "$(changed_lines HEAD~1 HEAD)" = "-2 +my hunk "
expect "the landed hunk stays" git grep -q "landed hunk" HEAD -- shared.txt
expect "the real index matches the commit" test -z "$(git diff --cached --name-only -- shared.txt)"

print -l start 'value = 1' end pad1 pad2 pad3 pad4 pad5 pad6 pad7 start 'value = 1' end > twice.txt
"$commit_own" -m "repeated block" twice.txt > /dev/null
hold_turn
patch_from twice.txt '2s/1/2/'
call_and_wait "a patch to a repeated block" -m "wrong block" --patch "$scratch/own.patch"
land_meanwhile twice.txt "$(git show HEAD:twice.txt | sed '2s/1/9/')"
free_turn
landed=$(git rev-parse HEAD)
wait $caller
expect "a patch whose lines another commit changed stops" test $? -eq 1
expect "it changes no lookalike block" test "$(git rev-parse HEAD)" = "$landed"
expect "it names the patched file" grep -qx "  twice.txt" "$scratch/a patch to a repeated block.err"

mkdir folder && print old > folder/old.txt
"$commit_own" -m "folder" folder > /dev/null
mkdir folder/sub
print mine > "folder/sub/odd * name.txt"
hold_turn
( cd folder/sub && call_and_wait "a call from a subfolder" -m "subfolder" "odd * name.txt"; print $caller > "$scratch/caller"; wait $caller; print $? > "$scratch/status" ) &
waiting=$!
expect "the subfolder call waits" wait_until grep -q "waiting for" "$scratch/a call from a subfolder.err"
land_meanwhile "folder/sub/odd other name.txt" landed
free_turn
wait $waiting
expect "a call from a subfolder lands past a lookalike name" test "$(<"$scratch/status")" -eq 0
expect "it commits only its own path" test "$(git show --name-only --format= HEAD)" = "folder/sub/odd * name.txt"

print mine > folder/new.txt
hold_turn
call_and_wait "a call whose folder another commit replaces" -m "replaced folder" folder/new.txt
print -n elsewhere > "$scratch/link-target"
link=$(git hash-object -w "$scratch/link-target")
cat > "$scratch/replace-folder" <<LANDING
0 0000000000000000000000000000000000000000	folder/old.txt
0 0000000000000000000000000000000000000000	folder/sub/odd * name.txt
0 0000000000000000000000000000000000000000	folder/sub/odd other name.txt
120000 $link	folder
LANDING
land_change update-index --index-info < "$scratch/replace-folder"
free_turn
landed=$(git rev-parse HEAD)
wait $caller
expect "a call stops when its folder became a link" test $? -eq 1
expect "the landed link stays" test "$(git rev-parse HEAD) $(git ls-tree --format='%(objectmode)' HEAD folder)" = "$landed 120000"
expect "it names the replaced folder" grep -qx "  folder" "$scratch/a call whose folder another commit replaces.err"

print mine > whole.txt
hold_turn
call_and_wait "a call whose path is staged meanwhile" -m "staged meanwhile" whole.txt
print theirs > whole.txt && git add whole.txt
meanwhile_entry=$(git ls-files --stage -- whole.txt)
print newer > whole.txt
free_turn
wait $caller
expect "it commits its own content" test "$(git show HEAD:whole.txt)" = mine
expect "what another session staged meanwhile stays staged" test "$(git ls-files --stage -- whole.txt)" = "$meanwhile_entry"
expect "the newer edit stays in the working tree" test "$(<whole.txt)" = newer

print "my message" > "$scratch/message.txt"
print message-test > another.txt
hold_turn
( HOME="$scratch/message-home" call_and_wait "a message file rewritten meanwhile" -F "$scratch/message.txt" another.txt; wait $caller ) &
waiting=$!
expect "the message call waits" wait_until grep -q "waiting for" "$scratch/a message file rewritten meanwhile.err"
print "another message" > "$scratch/message.txt"
free_turn
wait $waiting
expect "the message is the one from the call" test "$(git log -1 --format=%s)" = "my message"

git update-index --cacheinfo "100644,$(git rev-parse HEAD:shared.txt),shared.txt" && git checkout-index -f shared.txt whole.txt
sed -i '' 's/^8$/mine/' shared.txt
hold_turn
call_and_wait "a call whose file is partly staged meanwhile" -m "partly staged" shared.txt
git show HEAD:shared.txt | sed 's/^33$/theirs/' > "$scratch/partly-staged"
sed -i '' 's/^33$/theirs/' shared.txt
git update-index --cacheinfo "100644,$(git hash-object -w "$scratch/partly-staged"),shared.txt"
free_turn
wait $caller
expect "a partly staged file doesn't fail the call" test $? -eq 0
expect "only the caller's hunk is committed" test "$(changed_lines HEAD~1 HEAD -- shared.txt)" = "-8 +mine "
expect "only the other session's hunk is staged, so a plain commit keeps the caller's" \
  test "$(changed_lines --cached -- shared.txt)" = "-33 +theirs "

print mine-to-clash > whole.txt
hold_turn
call_and_wait "a call whose path is staged differently meanwhile" -m "clash" whole.txt
print theirs-to-clash > whole.txt && git add whole.txt
free_turn
wait $caller
expect "a clash with a staged version is reported" \
  grep -q "another session staged whole.txt while this one waited" "$scratch/a call whose path is staged differently meanwhile.err"
git update-index --cacheinfo "100644,$(git rev-parse HEAD:whole.txt),whole.txt"

mkdir -p parent && print old > parent/old.txt
"$commit_own" -m "parent" parent > /dev/null
print mine > parent/new.txt
hold_turn
call_and_wait "a call whose folder is replaced in the index" -m "parent replaced" parent/new.txt
print link-target > "$scratch/parent-file"
parent_object=$(git hash-object -w "$scratch/parent-file")
git update-index --force-remove parent/old.txt && git update-index --add --cacheinfo "100644,$parent_object,parent"
free_turn
wait $caller
expect "a file staged in place of the folder stays staged" test "$(git rev-parse :0:parent)" = "$parent_object"
expect "that clash names the folder" \
  grep -q "another session staged parent while this one waited" "$scratch/a call whose folder is replaced in the index.err"

print base > whole.txt && "$commit_own" -m "whole again" whole.txt > /dev/null
patch_from shared.txt 's/^15$/my patch/'
print mine > whole.txt && print mine > same.txt
hold_turn
call_and_wait "a patch whose file is staged meanwhile" -m "patch and staged" --patch "$scratch/own.patch" whole.txt same.txt
git show HEAD:shared.txt | sed -e 's/^15$/my patch/' -e 's/^38$/theirs/' > shared.txt && git add shared.txt whole.txt same.txt
free_turn
wait $caller
expect "the patch lands without their staged hunk" test "$(changed_lines HEAD~1 HEAD -- shared.txt)" = "-15 +my patch "
expect "their hunk stays staged on top of the patch" test "$(changed_lines --cached -- shared.txt)" = "-38 +theirs "
expect "staging exactly what is committed warns of nothing" \
  test -z "$(grep "another session staged" "$scratch/a patch whose file is staged meanwhile.err")"

patch_from shared.txt 's/^16$/my clash/'
hold_turn
call_and_wait "a patch that clashes with a staged version" -m "patch clash" --patch "$scratch/own.patch"
git show HEAD:shared.txt | sed 's/^16$/their clash/' > shared.txt && git add shared.txt
staged_object=$(git rev-parse :0:shared.txt)
free_turn
wait $caller
expect "a staged version that clashes with a patch stays staged" test "$(git rev-parse :0:shared.txt)" = "$staged_object"
expect "the patch's clash is reported" \
  grep -q "another session staged shared.txt while this one waited" "$scratch/a patch that clashes with a staged version.err"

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
