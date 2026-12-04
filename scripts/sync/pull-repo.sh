#!/bin/bash
# Fast-forwards a checkout to its upstream for the daily sync. Sessions edit these checkouts while it runs, and an
# uncommitted edit to a file the upstream changed stops a fast-forward, so the pull then waits: it prints those files
# and leaves the checkout, and that session's work, as they are. Nothing here stashes, resets or overwrites a file.
# A checkout with commits of its own that are not pushed yet, such as the daily sync's commit when its push waited,
# merges the upstream in, as a session's git pull does; a merge that conflicts is undone and fails.
#   pull-repo.sh REPO   prints nothing when it pulled or had nothing to pull, and the files it waits on otherwise
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

repo=$1
git -C "$repo" fetch --quiet
incoming=$(git -C "$repo" diff --name-only 'HEAD...@{upstream}')
[[ -z $incoming ]] && exit 0
changed=$(git -C "$repo" diff --name-only HEAD)
untracked=$(git -C "$repo" ls-files --others --exclude-standard)
waiting=''
while IFS= read -r path; do
  if grep -qFx -- "$path" <<<"$changed"$'\n'"$untracked"; then
    waiting+="$path"$'\n'
  fi
done <<<"$incoming"
if [[ -n $waiting ]]; then
  printf '%s' "$waiting"
  exit 0
fi
if git -C "$repo" merge-base --is-ancestor HEAD '@{upstream}'; then
  git -C "$repo" merge --ff-only --quiet '@{upstream}'
elif ! git -C "$repo" merge --no-edit --quiet '@{upstream}'; then
  git -C "$repo" merge --abort
  echo "$repo has commits of its own that conflict with the newer commits, so it was left as it was" >&2
  exit 1
fi
exit
}
