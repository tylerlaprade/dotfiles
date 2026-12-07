#!/usr/bin/env bash
# commit-own [-m msg]... | [-F file|-] <path>... — commit exactly these paths from the working tree,
# through a temporary index built from HEAD, so files another session staged stay staged and uncommitted.
# Then point the real index at what was committed for every path the commit changed, including files
# a pre-commit fixer added. Message comes from -m, -F, or stdin.
# Every commit in a checkout writes its message to the same COMMIT_EDITMSG, which the agent trailer hook stamps,
# so commit-owns in one checkout take turns under a lock beside that file, each from reading HEAD to landing.
set -euo pipefail

usage() {
  echo "usage: commit-own [-m message]... [-F file|-] <path>..." >&2
  exit 2
}

arguments=("$@")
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

commit_message_file=$(git rev-parse --path-format=absolute --git-path COMMIT_EDITMSG)
commit_lock="${commit_message_file%/*}/commit-own.lock"
if [[ ${COMMIT_OWN_LOCK:-} != "$commit_lock" ]]; then
  /usr/bin/lockf -k -t 0 "$commit_lock" true 2>/dev/null ||
    echo "commit-own: waiting for another commit-own in this checkout to land its commit..." >&2
  COMMIT_OWN_LOCK=$commit_lock exec /usr/bin/lockf -k "$commit_lock" "$0" "${arguments[@]}"
fi
unset COMMIT_OWN_LOCK

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export GIT_INDEX_FILE="$scratch/index"

head_before=$(git rev-parse --verify HEAD)
git read-tree "$head_before"
git add -A -- "${paths[@]}"

for path in "${paths[@]}"; do
  if git diff --cached --quiet "$head_before" -- "$path"; then
    echo "commit-own: no changes in $path" >&2
    exit 1
  fi
done

head_now=$(git rev-parse --verify HEAD)
if [[ "$head_now" != "$head_before" ]]; then
  echo "commit-own: HEAD moved before the commit; nothing committed" >&2
  exit 1
fi

git commit "${message_args[@]}"

new_parent=$(git rev-parse --verify HEAD^)
if [[ "$new_parent" != "$head_before" ]]; then
  echo "commit-own: HEAD moved during the commit; the new commit may not sit on $head_before" >&2
  exit 1
fi

unset GIT_INDEX_FILE
git diff-tree -r -z "$head_before" HEAD |
  while IFS= read -r -d '' change && IFS= read -r -d '' path; do
    read -r _ mode _ object _ <<<"${change#:}"
    printf '%s %s\t%s\0' "$mode" "$object" "$path"
  done |
  git update-index -z --index-info
