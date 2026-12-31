#!/bin/bash
# Pushes a checkout's branch to its upstream for the daily sync. Sessions push the same checkouts while a push runs its
# tests, and commit to them, so a refused push only fails when the upstream still lacks a commit this one set out to
# push and has nothing new to merge first.
#   push-repo.sh REPO   exits 0 when the upstream has every commit the checkout had at the start, or has newer ones the
#                       next run merges before it pushes
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

repo=$1
transport="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/git-transport.gitconfig"
git_remote=(git -C "$repo" -c "include.path=$transport")
pushing=$(git -C "$repo" rev-parse HEAD)
upstream=$(git -C "$repo" rev-parse '@{upstream}')
"${git_remote[@]}" push --quiet && exit 0
"${git_remote[@]}" fetch --quiet
counts=$(git -C "$repo" rev-list --left-right --count "@{upstream}...$pushing")
read -r newer unpushed <<<"$counts"
fetched=$(git -C "$repo" rev-parse '@{upstream}')
if ((unpushed == 0)); then
  echo "Another push already took ${repo##*/}'s commits to its upstream."
elif ((newer > 0)); then
  echo "Another push of ${repo##*/} landed first, so the next run merges it and pushes this Mac's commits."
elif [[ $fetched != "$upstream" ]]; then
  "${git_remote[@]}" push --quiet
else
  exit 1
fi
exit
}
