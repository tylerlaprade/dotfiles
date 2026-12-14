#!/usr/bin/env bash
# commit-own [-m msg]... | [-F file|-] <path>... — commit exactly these paths from the working tree,
# through a temporary index built from HEAD, so files another session staged stay staged and uncommitted.
# Then point the real index at what was committed for every path the commit changed, including files
# a pre-commit fixer added. Message comes from -m, -F, or stdin.
# It waits for the checkout's commit turn (commit-turn.sh) before it reads HEAD and holds it until it exits, so it
# builds on any commit that lands first.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

usage() {
  echo "usage: commit-own [-m message]... [-F file|-] <path>..." >&2
  exit 2
}

message_args=()
paths=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -m) [[ $# -ge 2 ]] || usage; message_args+=(-m "$2"); shift 2 ;;
    -F) [[ $# -ge 2 ]] || usage; message_args+=(-F "$2"); shift 2 ;;
    --) shift; paths+=("$@"); break ;;
    -*) usage ;;
    *) paths+=("$1"); shift ;;
  esac
done
[[ ${#paths[@]} -gt 0 ]] || usage
[[ ${#message_args[@]} -gt 0 ]] || message_args=(-F -)

commit_own=$(realpath "$0")
"${commit_own%/*}/commit-turn.sh" "$$" commit-own
export COMMIT_TURN_HOLDER=$$

scratch=$(mktemp -d)
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
clean_up() {
  local status=$?
  rm -rf "$scratch"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap clean_up EXIT
export GIT_INDEX_FILE="$scratch/index"

head_before=''
if head_before=$(git rev-parse --verify --quiet HEAD); then
  base_tree=$head_before
  git read-tree "$head_before"
else
  git symbolic-ref --quiet HEAD >/dev/null
  base_tree=$(git mktree </dev/null)
  git read-tree --empty
fi
git add -A -- "${paths[@]}"

for path in "${paths[@]}"; do
  if git diff --cached --quiet "$base_tree" -- "$path"; then
    echo "commit-own: no changes in $path" >&2
    exit 1
  fi
done

head_now=''
if ! head_now=$(git rev-parse --verify --quiet HEAD); then
  git symbolic-ref --quiet HEAD >/dev/null
fi
if [[ "$head_now" != "$head_before" ]]; then
  echo "commit-own: HEAD moved before the commit; nothing committed" >&2
  exit 1
fi

git commit "${message_args[@]}"

parents=$(git rev-list --parents -n 1 HEAD)
read -r _ new_parent _ <<<"$parents"
if [[ "$new_parent" != "$head_before" ]]; then
  echo "commit-own: HEAD moved during the commit; the new commit may not sit on $head_before" >&2
  exit 1
fi

unset GIT_INDEX_FILE
git diff-tree -r -z "$base_tree" HEAD |
  while IFS= read -r -d '' change && IFS= read -r -d '' path; do
    read -r _ mode _ object _ <<<"${change#:}"
    printf '%s %s\t%s\0' "$mode" "$object" "$path"
  done |
  git update-index -z --index-info
finished=yes
exit
}
