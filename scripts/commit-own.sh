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
  echo "       commit-own --finish <folder>, when a commit that landed couldn't update the shared index" >&2
  exit 2
}

message_args=()
message_files=()
paths=()
patch=''
unfinished=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    -m) [[ $# -ge 2 ]] || usage; message_args+=(-m "$2"); shift 2 ;;
    -F) [[ $# -ge 2 ]] || usage; message_args+=(-F "$2"); [[ "$2" == - ]] || message_files+=("$((${#message_args[@]} - 1))"); shift 2 ;;
    --patch) [[ $# -ge 2 && -z $patch && -f $2 ]] || usage; patch=$(realpath "$2"); shift 2 ;;
    --finish) [[ $# -eq 2 ]] || usage; unfinished=$2; shift 2 ;;
    --) shift; paths+=("$@"); break ;;
    -*) usage ;;
    *) paths+=("$1"); shift ;;
  esac
done
[[ ${#paths[@]} -gt 0 || -n $patch || -n $unfinished ]] || usage
[[ ${#message_args[@]} -gt 0 ]] || message_args=(-F -)

scratch=$(mktemp -d)
finished=no
committing=no
landed_commit=''
index_updated=no
messages_recorded=yes
stopped=no
owns_index_lock=no
state_dir=${HOME}/.local/state/commit-own
explain_unfinished() {
  local commit=${landed_commit:0:12} repair
  if [[ -z $unfinished ]]; then
    unfinished=$state_dir/unfinished-$landed_commit
    repair=$unfinished
    if ! mkdir -p "$repair" ||
      ! printf '%s\n' "$checkout" "$base_tree" "$landed_commit" "$whole_files" "$with_patch" >"$repair/state" ||
      { [[ -f $index_when_called ]] && ! cp "$index_when_called" "$repair/index-when-called"; } ||
      { [[ -n $patch ]] && ! cp "$patch" "$repair/patch"; }; then
      echo "commit-own: couldn't save what the repair needs in $repair" >&2
    fi
  fi
  {
    echo "commit-own: commit $commit landed, so don't run it again. But the shared index still holds the old versions of"
    echo "its files, so a plain commit would undo it. Once nothing holds $index_lock, run:"
    printf '  %q --finish %q\n' "$0" "$unfinished"
  } >&2
}

record_messages() {
  local made index
  messages_recorded=yes
  mkdir -p "$state_dir"
  made=$(git rev-parse --short "$landed_commit")
  for index in "${!message_logs[@]}"; do
    printf '%s\t%s\t%s\n' "${message_hashes[$index]}" "$checkout" "$made" >>"${message_logs[$index]}"
  done
}

find_landed_commit() {
  local parents commit parent
  parents=$(git rev-list --parents -n 1 HEAD 2>/dev/null) || return 0
  read -r commit parent _ <<<"$parents"
  if [[ "$commit" != "$head_before" && "$parent" == "$head_before" ]]; then
    landed_commit=$commit
  fi
}

find_interrupted_commit() {
  local head_moved_by
  head_moved_by=$(git reflog -1 --format=%gs HEAD 2>/dev/null) || return 0
  [[ $head_moved_by != commit* ]] || find_landed_commit
}

# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
clean_up() {
  local status=$?
  [[ $owns_index_lock == no ]] || rm -f "$index_lock"
  [[ $committing == no || -n $landed_commit ]] || find_interrupted_commit
  [[ -z $landed_commit || $index_updated == yes ]] || explain_unfinished
  [[ -z $landed_commit || $messages_recorded == yes ]] || record_messages
  rm -rf "$scratch"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap clean_up EXIT

index_when_called=$scratch/index-when-called
shared_before=$scratch/shared-before
committed=$scratch/committed
staged_by_others=$scratch/staged-by-others
clashes=$scratch/clashes

read_head() {
  head_now=''
  if ! head_now=$(git rev-parse --verify --quiet HEAD); then
    git symbolic-ref --quiet HEAD >/dev/null
  fi
}

read_head_file() {
  head_now=''
  [[ -f $head_file ]] || return 0
  read -r head_now <"$head_file" || return 0
  if [[ $head_now == "ref: "* ]]; then
    local ref_file=$common_dir/${head_now#ref: }
    head_now=''
    [[ ! -f $ref_file ]] || read -r head_now <"$ref_file" || return 0
  fi
}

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
    ! cmp -s "$index_when_called" "$GIT_INDEX_FILE" || index_moved=no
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
  {
    echo "commit-own: the commit landed, but another session staged $1 while this one waited, and it clashes with the commit."
    echo "The shared index keeps theirs, so a plain commit would undo $path from this commit."
  } >>"$clashes"
}

choose_entries() {
  local change path old_mode old_object mode object entries entry_in_head staged_when_called staged_now patched
  export GIT_INDEX_FILE=$1
  : >"$committed"
  : >"$staged_by_others"
  : >"$clashes"
  index_moved=unchecked
  git diff-tree -r -z "$base_tree" "$landed_commit" >"$scratch/changes"
  while IFS= read -r -d '' change && IFS= read -r -d '' path; do
    read -r old_mode mode old_object object _ <<<"${change#:}"
    entries=$committed
    replaced_folder=''
    if [[ "$head_now" != "$landed_commit" ]]; then
      ! git diff-index --cached --quiet "$head_now" -- ":(top,literal)$path" || continue
      entry_in_head=$(git ls-tree "$head_now" -- ":(top,literal)$path")
      mode=000000
      object=${landed_commit//?/0}
      [[ $entry_in_head != 1* ]] || read -r mode _ object _ <<<"$entry_in_head"
    fi
    if git diff-index --cached --quiet "$base_tree" -- ":(top,literal)$path"; then
      [[ $old_mode != 000000 ]] || find_replaced_folder
    else
      staged_when_called=$(GIT_INDEX_FILE=$index_when_called git ls-files --stage -- ":(top,literal)$path")
      staged_now=$(git ls-files --stage -- ":(top,literal)$path")
      patched=no
      git diff-tree -r --quiet "$whole_files" "$with_patch" -- ":(top,literal)$path" || patched=yes
      if [[ "$staged_now" != "$staged_when_called" || ($patched == yes && "$head_now" != "$landed_commit") ]]; then
        ! git diff-index --cached --quiet "$head_now" -- ":(top,literal)$path" || continue
        merge_staged
        if [[ -z $merged_object ]]; then
          keep_staged "$path"
          continue
        fi
        object=$merged_object
        [[ ${staged_now%% *} == "$old_mode" ]] || mode=${staged_now%% *}
      elif [[ -z $staged_now && $mode != 000000 ]]; then
        find_replaced_folder
      elif [[ $patched == yes ]]; then
        entries=$staged_by_others
      fi
    fi
    if [[ -n $replaced_folder ]]; then
      keep_staged "$replaced_folder"
      continue
    fi
    printf '%s %s\t%s\0' "$mode" "$object" "$path" >>"$entries"
  done <"$scratch/changes"
}

take_index_lock() {
  local tries=0
  trap 'stopped=yes' HUP INT TERM
  while [[ $owns_index_lock == no ]]; do
    [[ $stopped == no ]] || exit 1
    if [[ -f $real_index ]] && ln "$real_index" "$index_lock" 2>/dev/null; then
      owns_index_lock=yes
    elif [[ ! -e $index_lock ]] && (set -o noclobber && : >"$index_lock") 2>/dev/null; then
      owns_index_lock=yes
      if [[ -f $real_index ]]; then
        cp -p "$real_index" "$index_lock"
      else
        GIT_INDEX_FILE=$scratch/empty-index git read-tree --empty
        cp "$scratch/empty-index" "$index_lock"
      fi
    elif [[ ! -w ${index_lock%/*} ]]; then
      echo "commit-own: can't write in ${index_lock%/*}" >&2
      exit 1
    elif [[ $tries -ge 300 ]]; then
      echo "commit-own: couldn't take $index_lock in 30 seconds" >&2
      exit 1
    else
      tries=$((tries + 1))
      sleep 0.1
    fi
  done
  [[ $stopped == no ]] || exit 1
}

update_shared_index() {
  local chosen_from=$index_when_called
  if [[ -f $real_index && ! $real_index -ef $index_when_called ]]; then
    chosen_from=$shared_before
    ln "$real_index" "$shared_before" 2>/dev/null || cp -p "$real_index" "$shared_before"
  fi
  head_now=$landed_commit
  choose_entries "$chosen_from"
  take_index_lock
  read_head_file
  if [[ "$head_now" != "$landed_commit" ]]; then
    read_head
    [[ -n $head_now ]] || head_now=$(git mktree </dev/null)
  fi
  if [[ "$head_now" != "$landed_commit" ]] ||
    { [[ ! $index_lock -ef $chosen_from ]] && ! cmp -s "$index_lock" "$chosen_from"; }; then
    choose_entries "$index_lock"
  fi
  export GIT_INDEX_FILE=$index_lock
  if [[ -s $staged_by_others ]] && ! git -C "$checkout" apply --cached "$patch" 2>/dev/null; then
    cat "$staged_by_others" >>"$committed"
  fi
  git update-index -z --index-info <"$committed"
  if [[ $index_lock -ef $real_index ]]; then
    rm -f "$index_lock"
  else
    mv -f "$index_lock" "$real_index"
  fi
  owns_index_lock=no
  index_updated=yes
  [[ ! -s $clashes ]] || cat "$clashes" >&2
  [[ $stopped == no ]] || exit 1
}

if [[ -n $unfinished ]]; then
  if [[ ! -f $unfinished/state ]]; then
    echo "commit-own: nothing is left to finish in $unfinished" >&2
    exit 2
  fi
  {
    read -r checkout
    read -r base_tree
    read -r unfinished_commit
    read -r whole_files
    read -r with_patch
  } <"$unfinished/state"
  unfinished=$(cd "$unfinished" && pwd -P)
  [[ ! -f $unfinished/index-when-called ]] || cp "$unfinished/index-when-called" "$index_when_called"
  patch=$unfinished/patch
  cd "$checkout"
  locations=$(git rev-parse --path-format=absolute --git-path index --git-path HEAD --git-common-dir)
  { read -r real_index && read -r head_file && read -r common_dir; } <<<"$locations"
  index_lock=$real_index.lock
  landed_commit=$unfinished_commit
  update_shared_index
  rm -f "$unfinished/state" "$unfinished/index-when-called" "$unfinished/patch"
  rmdir "$unfinished"
  finished=yes
  exit
fi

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

locations=$(git rev-parse --path-format=absolute --show-toplevel --git-path index --git-path HEAD --git-common-dir)
{ read -r checkout && read -r real_index && read -r head_file && read -r common_dir; } <<<"$locations"
index_lock=$real_index.lock
if [[ -f $real_index ]]; then
  ln "$real_index" "$index_when_called" 2>/dev/null || cp -p "$real_index" "$index_when_called"
fi
export GIT_INDEX_FILE="$scratch/index"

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
  read_head
fi

if [[ "$head_now" != "$head_before" ]]; then
  echo "commit-own: HEAD moved before the commit; nothing committed" >&2
  exit 1
fi

[[ ${#message_logs[@]} -eq 0 ]] || messages_recorded=no
committing=yes
git commit "${message_args[@]}"
find_landed_commit
if [[ -z $landed_commit ]]; then
  echo "commit-own: HEAD moved during the commit; the new commit may not sit on $head_before" >&2
  exit 1
fi
update_shared_index

[[ $messages_recorded == yes ]] || record_messages
finished=yes
exit
}
