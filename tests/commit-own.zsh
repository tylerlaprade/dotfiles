#!/usr/bin/env zsh
# Tests for scripts/bin/commit-own in a scratch repo.
# Run by hand: tests/commit-own.zsh — exit 0 for pass, 1 for fail.

commit_own="${0:A:h:h}/scripts/bin/commit-own"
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

(( failures == 0 ))
