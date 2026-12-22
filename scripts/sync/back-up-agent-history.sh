#!/bin/bash
# back-up-agent-history.sh SOURCE_HOME DESTINATION: copies the agent transcripts (Claude Code, Codex, Grok) under
# SOURCE_HOME, and recall's saved copies of the gone ones, to DESTINATION, keeping their paths under the home folder.
# Either side can be another Mac, as HOST: for its home or HOST:FOLDER. It adds and updates files and never deletes
# one, so a transcript gone at the source stays in the copy. The daily sync runs it on the personal Mac both ways,
# since only the agent Mac takes SSH: the personal Mac's history to the agent Mac, and the agent Mac's back. When the
# other Mac can't be reached, as when the personal Mac is away from home, it waits for a later run, and fails only once
# its last copy is more than a week old. A copy that breaks off while the other Mac still answers is tried once more,
# and rsync sends only what is left; one that breaks off because it no longer answers waits the same way. A copy into this Mac that would leave its disk with less than 10 GB free is
# refused before it starts.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

source_home=${1%/}
destination=$2
[[ $source_home == *: ]] || source_home+=/
state="$HOME/.local/state/agent-history-backup"
last_copied="$state/last-copied-${destination//[^[:alnum:]]/-}"
stale_after=$((7 * 24 * 60 * 60))
free_floor_kb=$((10 * 1024 * 1024))
mkdir -p "$state"

sources=()
for folder in .local/share/recall/gone .claude/projects .codex/sessions .codex/archived_sessions .grok/sessions; do
  sources+=("$source_home./$folder")
done

remote=
[[ $source_home == *:* ]] && remote=${source_home%%:*}
[[ $destination == *:* ]] && remote=${destination%%:*}
wait_if_unreachable() {
  if [[ -z $remote ]] || ssh -o BatchMode=yes -o ConnectTimeout=10 "$remote" true 2>/dev/null; then
    return 0
  fi
  local copied_at now copied_on
  copied_at=$(cat "$last_copied" 2>/dev/null || echo 0)
  now=$(date +%s)
  copied_on=$(date -r "$copied_at" '+%F %R')
  if ((now - copied_at > stale_after)); then
    echo "$remote has not been reachable over SSH for a week, so the copy at $destination is no newer than $copied_on." >&2
    exit 1
  fi
  echo "$remote is not reachable over SSH; the last copy at $destination is from $copied_on."
  exit 0
}

wait_if_unreachable

copy=(rsync --archive --relative --mkpath --ignore-missing-args --rsync-path=/opt/homebrew/bin/rsync "${sources[@]}" "$destination")

if [[ $destination != *:* ]]; then
  transfer_bytes=$("${copy[@]}" --dry-run --stats | awk -F': ' '/^Total transferred file size/ { gsub(/[^0-9]/, "", $2); print $2 }')
  existing=$destination
  until [[ -d $existing ]]; do existing=$(dirname "$existing"); done
  free_kb=$(df -k "$existing" | awk 'NR == 2 { print $4 }')
  if ((free_kb - transfer_bytes / 1024 < free_floor_kb)); then
    echo "Copying $((transfer_bytes / 1024 / 1024)) MB into $destination would leave $(((free_kb - transfer_bytes / 1024) / 1024 / 1024)) GB free here, under the 10 GB this copy keeps free, so nothing was copied." >&2
    exit 1
  fi
fi

if [[ -n $remote ]]; then
  "${copy[@]}" || {
    wait_if_unreachable
    "${copy[@]}"
  }
else
  "${copy[@]}"
fi
date +%s >"$last_copied"
exit
}
