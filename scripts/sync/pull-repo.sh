#!/bin/bash
# Fast-forwards a checkout to its upstream for the daily sync. Sessions edit these checkouts while it runs, and an
# uncommitted edit to a file the upstream changed stops a fast-forward, so the pull then waits: it prints those files
# and leaves the checkout, and that session's work, as they are. Nothing here stashes, resets or overwrites a file.
# A checkout with commits of its own that are not pushed yet, such as the daily sync's commit before its push, merges
# the upstream in, as a session's git pull does. A conflict only in the settings files the syncs write is settled per
# key by merge-settings.py, since both Macs commit those; any other conflict undoes the merge and fails.
#   pull-repo.sh REPO   prints nothing when it pulled or had nothing to pull, and the files it waits on otherwise
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail
# A caller with a bare PATH, such as rex run --shell=none, would get Apple's git, which ignores the config-based hooks
# (.config/git/*.gitconfig), so a pull of agents or dotfiles would leave its snapshot on the old commit.
export PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

repo=$1
transport="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/git-transport.gitconfig"
git_remote=(git -C "$repo" -c "include.path=$transport")
"${git_remote[@]}" fetch --quiet
git -C "$repo" merge-base --is-ancestor '@{upstream}' HEAD && exit 0
# Upstream commits can change no file at all, as a merge that settled both Macs' change to one setting back to the
# value the two sides last shared does; the checkout still takes them, or its own commits could never be pushed.
incoming=$(git -C "$repo" diff --name-only 'HEAD...@{upstream}')
changed=$(git -C "$repo" diff --name-only HEAD)
untracked=$(git -C "$repo" ls-files --others --exclude-standard)
waiting=''
while IFS= read -r path; do
  if [[ -n $path ]] && grep -qFx -- "$path" <<<"$changed"$'\n'"$untracked"; then
    waiting+="$path"$'\n'
  fi
done <<<"$incoming"
if [[ -n $waiting ]]; then
  printf '%s' "$waiting"
  exit 0
fi
if [[ "$repo" == "$HOME/Code/dotfiles" ]]; then
  "$(dirname "$0")/merge-settings.py" "$repo" --protect-links
fi
# What git says while it merges, such as "Auto-merging", goes to stderr: stdout lists only the files the pull waits on.
if git -C "$repo" merge-base --is-ancestor HEAD '@{upstream}'; then
  git -C "$repo" merge --ff-only --quiet '@{upstream}' >&2
elif ! git -C "$repo" merge --no-edit --quiet '@{upstream}' >&2; then
  git -C "$repo" rev-parse --quiet --verify MERGE_HEAD >/dev/null || exit 1
  if ! "$(dirname "$0")/merge-settings.py" "$repo"; then
    git -C "$repo" merge --abort
    echo "$repo has commits of its own that conflict with the newer commits, so it was left as it was" >&2
    exit 1
  fi
  git -C "$repo" commit --no-edit --quiet >&2
fi
exit
}
