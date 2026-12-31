#!/usr/bin/env bash
# commit-own [-m msg]... | [-F file|-] [--patch file] <path>... — commit exactly these paths from the working tree,
# and with --patch the hunks in that patch against HEAD (`git diff --no-ext-diff HEAD -- <path>`, cut down to your own),
# through a temporary index built from HEAD, so files another session staged stay staged and uncommitted.
# Then point the real index at what was committed for every path the commit changed, including files
# a pre-commit fixer added. A file the patch changes that also holds someone's staged work gets the patch's hunks added
# to what they staged. Message comes from -m, -F, or stdin.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

usage() {
  echo "usage: commit-own [-m message]... [-F file|-] [--patch file] <path>..." >&2
  echo "For a file another session is also editing, use --patch with only your hunks: a path takes every change in it." >&2
  exit 2
}

message_args=()
message_files=()
paths=()
patch=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    -m) [[ $# -ge 2 ]] || usage; message_args+=(-m "$2"); shift 2 ;;
    -F) [[ $# -ge 2 ]] || usage; message_args+=(-F "$2"); [[ "$2" == - ]] || message_files+=("$((${#message_args[@]} - 1))"); shift 2 ;;
    --patch) [[ $# -ge 2 && -z $patch && -f $2 ]] || usage; patch=$(realpath "$2"); shift 2 ;;
    --) shift; paths+=("$@"); break ;;
    -*) usage ;;
    *) paths+=("$1"); shift ;;
  esac
done
[[ ${#paths[@]} -gt 0 || -n $patch ]] || usage
[[ ${#message_args[@]} -gt 0 ]] || message_args=(-F -)

scratch=$(mktemp -d)
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
clean_up() {
  local status=$?
  rm -rf "$scratch"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap clean_up EXIT

state_dir=${HOME}/.local/state/commit-own
message_logs=()
message_hashes=()
for position in ${message_files[@]+"${message_files[@]}"}; do
  message_file=${message_args[$position]}
  [[ -f "$message_file" ]] || continue
  message_args[position]=$scratch/message-$position
  cp "$message_file" "$scratch/message-$position"
  message_folder=$(dirname "$message_file")
  message_folder=$(cd "$message_folder" && pwd -P)
  message_path="$message_folder/${message_file##*/}"
  message_path_hash=$(printf '%s' "$message_path" | shasum -a 256)
  message_log="$state_dir/${message_path_hash%% *}"
  message_hash=$(shasum -a 256 <"$scratch/message-$position")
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

locations=$(git rev-parse --path-format=absolute --show-toplevel --git-path index)
{ read -r checkout && read -r real_index; } <<<"$locations"
index_when_called=$scratch/index-when-called
[[ ! -f $real_index ]] || cp "$real_index" "$index_when_called"
export GIT_INDEX_FILE="$scratch/index"

read_head() {
  head_now=''
  if ! head_now=$(git rev-parse --verify --quiet HEAD); then
    git symbolic-ref --quiet HEAD >/dev/null
  fi
}

read_base() {
  if [[ -n $1 ]]; then
    base_tree=$1
    git read-tree "$1"
  else
    base_tree=$(git mktree </dev/null)
    git read-tree --empty
  fi
}

read_head
head_when_called=$head_now
read_base "$head_when_called"
tree_when_called=$base_tree
[[ ${#paths[@]} -eq 0 ]] || git add -A -- "${paths[@]}"

for path in ${paths[@]+"${paths[@]}"}; do
  if git diff --cached --quiet "$base_tree" -- "$path"; then
    echo "commit-own: no changes in $path" >&2
    exit 1
  fi
done

whole_files=$(git write-tree)
with_patch=$whole_files
if [[ -n $patch ]]; then
  cp "$patch" "$scratch/patch"
  patch=$scratch/patch
  git -C "$checkout" apply --cached "$patch"
  with_patch=$(git write-tree)
fi

stop_for_landed() {
  echo "commit-own: nothing committed, because a commit that landed while this one waited changed:" >&2
  sed -E -e 's/~[0-9a-f]{40,64}("?)$/\1/' -e 's/^/  /' <<<"$1" >&2
  echo "Read it with git diff --no-ext-diff $tree_when_called HEAD -- <path>, then commit again." >&2
  exit 1
}

commit_own=$(realpath "$0")
"${commit_own%/*}/commit-turn.sh" "$$" commit-own
export COMMIT_TURN_HOLDER=$$

read_head
head_before=$head_now
if [[ "$head_before" != "$head_when_called" ]]; then
  whole_files_when_called=$whole_files
  read_base "$head_before"
  git diff-tree -r "$tree_when_called" "$whole_files" >"$scratch/own-changes"
  awk -F '\t' '{ split($1, field, " "); print field[2] " " field[4] "\t" $2 }' "$scratch/own-changes" |
    git update-index --index-info
  whole_files=$(git write-tree)
  git diff-tree -r "$base_tree" "$whole_files" >"$scratch/changes-after-landing"
  if ! cmp -s "$scratch/own-changes" "$scratch/changes-after-landing"; then
    landed=$(LC_ALL=C sort "$scratch/own-changes" "$scratch/changes-after-landing" | LC_ALL=C uniq -u |
      awk -F '\t' '{ print $2 }' | LC_ALL=C sort -u)
    stop_for_landed "$landed"
  fi
  if [[ -z $patch ]]; then
    with_patch=$whole_files
  else
    merged=''
    if ! merged=$(git -c merge.renames=false merge-tree --write-tree --name-only --no-messages \
      --merge-base="$whole_files_when_called" "$whole_files" "$with_patch"); then
      [[ $merged == *$'\n'* ]] || exit 1
      stop_for_landed "${merged#*$'\n'}"
    fi
    with_patch=$merged
    git read-tree "$with_patch"
  fi
fi

read_head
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
index_moved=unchecked

merge_staged() {
  local staged_object=''
  merged_object=''
  staged_object=$(git rev-parse --verify --quiet ":0:$path") || return 0
  [[ $old_mode == 100* && $mode == 100* && $staged_now == 100* ]] || return 0
  merged_object=$(git merge-file --object-id "$staged_object" "$old_object" "$object" 2>/dev/null) || merged_object=''
}

find_replaced_folder() {
  local folder=$path entry_now entry_when_called
  [[ $path == */* ]] || return 0
  if [[ $index_moved == unchecked ]]; then
    index_moved=yes
    ! cmp -s "$index_when_called" "$real_index" || index_moved=no
  fi
  [[ $index_moved == yes ]] || return 0
  while [[ $folder == */* ]]; do
    folder=${folder%/*}
    entry_now=$(git rev-parse --verify --quiet ":0:$folder") || continue
    entry_when_called=$(GIT_INDEX_FILE=$index_when_called git rev-parse --verify --quiet ":0:$folder") || entry_when_called=''
    [[ "$entry_now" == "$entry_when_called" ]] || replaced_folder=$folder
  done
}

keep_staged() {
  echo "commit-own: the commit landed, but another session staged $1 while this one waited, and it clashes with the commit." >&2
  echo "The shared index keeps theirs, so a plain commit would undo $path from this commit." >&2
}

git diff-tree -r -z "$base_tree" HEAD >"$scratch/changes"
while IFS= read -r -d '' change && IFS= read -r -d '' path; do
  read -r old_mode mode old_object object _ <<<"${change#:}"
  entries=$committed
  replaced_folder=''
  if git diff-index --cached --quiet "$base_tree" -- ":(top,literal)$path"; then
    [[ $old_mode != 000000 ]] || find_replaced_folder
  else
    staged_when_called=$(GIT_INDEX_FILE=$index_when_called git ls-files --stage -- ":(top,literal)$path")
    staged_now=$(git ls-files --stage -- ":(top,literal)$path")
    if [[ "$staged_now" != "$staged_when_called" ]]; then
      ! git diff-index --cached --quiet HEAD -- ":(top,literal)$path" || continue
      merge_staged
      if [[ -z $merged_object ]]; then
        keep_staged "$path"
        continue
      fi
      object=$merged_object
      [[ ${staged_now%% *} == "$old_mode" ]] || mode=${staged_now%% *}
    elif [[ -z $staged_now && $mode != 000000 ]]; then
      find_replaced_folder
    elif ! git diff-tree -r --quiet "$whole_files" "$with_patch" -- ":(top,literal)$path"; then
      entries=$staged_by_others
    fi
  fi
  if [[ -n $replaced_folder ]]; then
    keep_staged "$replaced_folder"
    continue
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
