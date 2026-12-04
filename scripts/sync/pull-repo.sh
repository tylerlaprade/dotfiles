#!/bin/bash
# Fast-forwards a checkout to its upstream for the daily sync. Sessions edit these checkouts while it runs, and an
# uncommitted edit to a file the upstream changed stops a fast-forward, so the pull then waits: it prints those files
# and leaves the checkout, and that session's work, as they are. Nothing here stashes, resets or overwrites a file.
#   pull-repo.sh REPO   prints nothing when it pulled or had nothing to pull, and the files it waits on otherwise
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
git -C "$repo" merge --ff-only --quiet '@{upstream}'
