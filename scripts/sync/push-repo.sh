#!/bin/bash
# Pushes a checkout's branch to its upstream for the daily sync. Sessions push the same checkouts while a push runs its
# tests, so a refused push only fails when this Mac still has commits its upstream lacks and nothing new to merge first.
#   push-repo.sh REPO   exits 0 when the upstream has every commit, or has newer ones the next run merges before it pushes
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

repo=$1
git -C "$repo" push --quiet && exit 0
git -C "$repo" fetch --quiet
counts=$(git -C "$repo" rev-list --left-right --count '@{upstream}...HEAD')
read -r newer unpushed <<<"$counts"
if ((unpushed == 0)); then
  echo "Another push already took ${repo##*/}'s commits to its upstream."
elif ((newer > 0)); then
  echo "Another push of ${repo##*/} landed first, so the next run merges it and pushes this Mac's commits."
else
  exit 1
fi
exit
}
