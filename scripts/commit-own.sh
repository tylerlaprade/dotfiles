#!/usr/bin/env bash
# commit-own [-m msg]... | [-F file|-] [--patch file] <path>... — commit exactly these paths from the working tree,
# and with --patch the hunks in that patch against HEAD (`git diff --no-ext-diff HEAD -- <path>`, cut down to your own),
# through a temporary index built from HEAD, so files another session staged stay staged and uncommitted.
# Then point the real index at what was committed for every path the commit changed, including files
# a pre-commit fixer added. A file the patch changes that also holds someone's staged work gets the patch's hunks added
# to what they staged. Message comes from -m, -F, or stdin.
# It waits for the checkout's commit turn (commit-turn.sh) before it reads HEAD and holds it until it exits, so it
# builds on any commit that lands first.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

usage() {
  echo "usage: commit-own [-m message]... [-F file|-] [--patch file] <path>..." >&2
  exit 2
}

message_args=()
message_files=()
paths=()
patch=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    -m) [[ $# -ge 2 ]] || usage; message_args+=(-m "$2"); shift 2 ;;
    -F) [[ $# -ge 2 ]] || usage; message_args+=(-F "$2"); [[ "$2" == - ]] || message_files+=("$2"); shift 2 ;;
    --patch) [[ $# -ge 2 && -z $patch && -f $2 ]] || usage; patch=$(realpath "$2"); shift 2 ;;
    --) shift; paths+=("$@"); break ;;
    -*) usage ;;
    *) paths+=("$1"); shift ;;
  esac
done
[[ ${#paths[@]} -gt 0 || -n $patch ]] || usage
[[ ${#message_args[@]} -gt 0 ]] || message_args=(-F -)

state_dir=${HOME}/.local/state/commit-own
message_logs=()
message_hashes=()
for message_file in ${message_files[@]+"${message_files[@]}"}; do
  [[ -f "$message_file" ]] || continue
  message_folder=$(dirname "$message_file")
  message_folder=$(cd "$message_folder" && pwd -P)
  message_path="$message_folder/${message_file##*/}"
  message_path_hash=$(printf '%s' "$message_path" | shasum -a 256)
  message_log="$state_dir/${message_path_hash%% *}"
  message_hash=$(shasum -a 256 <"$message_file")
  message_hash=${message_hash%% *}
  if [[ -f "$message_log" ]]; then
    while IFS=$'\t' read -r used_hash used_repo used_commit; do
      if [[ "$used_hash" == "$message_hash" ]]; then
        echo "commit-own: $message_path holds the same message that already made commit $used_commit in $used_repo; write a fresh message file" >&2
        exit 1
      fi
    done <"$message_log"
  fi
  message_logs+=("$message_log")
  message_hashes+=("$message_hash")
done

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
[[ ${#paths[@]} -eq 0 ]] || git add -A -- "${paths[@]}"

for path in ${paths[@]+"${paths[@]}"}; do
  if git diff --cached --quiet "$base_tree" -- "$path"; then
    echo "commit-own: no changes in $path" >&2
    exit 1
  fi
done

checkout=$(git rev-parse --show-toplevel)
whole_files=$(git write-tree)
[[ -z $patch ]] || git -C "$checkout" apply --cached "$patch"
with_patch=$(git write-tree)

head_now=''
if ! head_now=$(git rev-parse --verify --quiet HEAD); then
  git symbolic-ref --quiet HEAD >/dev/null
fi
if [[ "$head_now" != "$head_before" ]]; then
  echo "commit-own: HEAD moved before the commit; nothing committed" >&2
  exit 1
fi

git commit "${message_args[@]}"

if [[ ${#message_logs[@]} -gt 0 ]]; then
  mkdir -p "$state_dir"
  made=$(git rev-parse --short HEAD)
  for index in "${!message_logs[@]}"; do
    printf '%s\t%s\t%s\n' "${message_hashes[$index]}" "$checkout" "$made" >>"${message_logs[$index]}"
  done
fi

parents=$(git rev-list --parents -n 1 HEAD)
read -r _ new_parent _ <<<"$parents"
if [[ "$new_parent" != "$head_before" ]]; then
  echo "commit-own: HEAD moved during the commit; the new commit may not sit on $head_before" >&2
  exit 1
fi

unset GIT_INDEX_FILE
committed=$scratch/committed
staged_by_others=$scratch/staged-by-others
: >"$committed"
: >"$staged_by_others"
git diff-tree -r -z "$base_tree" HEAD >"$scratch/changes"
while IFS= read -r -d '' change && IFS= read -r -d '' path; do
  read -r _ mode _ object _ <<<"${change#:}"
  entries=$committed
  if ! git diff-tree -r --quiet "$whole_files" "$with_patch" -- ":(top,literal)$path" &&
    ! git diff-index --cached --quiet "$base_tree" -- ":(top,literal)$path"; then
    entries=$staged_by_others
  fi
  printf '%s %s\t%s\0' "$mode" "$object" "$path" >>"$entries"
done <"$scratch/changes"
if [[ -s $staged_by_others ]] && ! git -C "$checkout" apply --cached "$patch" 2>/dev/null; then
  cat "$staged_by_others" >>"$committed"
fi
git update-index -z --index-info <"$committed"
finished=yes
exit
}
