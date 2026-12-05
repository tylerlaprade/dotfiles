#!/bin/bash
# back-up-agent-history.sh DESTINATION: copies this Mac's agent transcripts (Claude Code, Codex, Grok) and recall's
# saved copies of the gone ones to DESTINATION, an rsync target such as host:Backups/air/, keeping their paths under
# the home folder. It adds and updates files and never deletes one, so a transcript gone here stays there. The daily
# sync runs it on the personal Mac, whose disk holds most of Tyler's agent history and has no backup. When the host
# can't be reached, as when the Mac is away from home, it waits for a later run, and fails only once its last copy is
# more than a week old.
{
set -euo pipefail

destination=$1
state="$HOME/.local/state/agent-history-backup"
last_copied="$state/last-copied"
stale_after=$((7 * 24 * 60 * 60))
mkdir -p "$state"

sources=()
for folder in .local/share/recall/gone .claude/projects .codex/sessions .codex/archived_sessions .grok/sessions; do
  [[ -d "$HOME/$folder" ]] && sources+=("$HOME/./$folder")
done

if [[ $destination == *:* ]]; then
  host=${destination%%:*}
  if ! ssh -o BatchMode=yes -o ConnectTimeout=10 "$host" true 2>/dev/null; then
    copied_at=$(cat "$last_copied" 2>/dev/null || echo 0)
    now=$(date +%s)
    copied_on=$(date -r "$copied_at" '+%F %R')
    if ((now - copied_at > stale_after)); then
      echo "$host has not been reachable over SSH for a week, so the agent history here has no second copy newer than $copied_on." >&2
      exit 1
    fi
    echo "$host is not reachable over SSH; the last copy there is from $copied_on."
    exit 0
  fi
fi

rsync --archive --relative --mkpath --rsync-path=/opt/homebrew/bin/rsync "${sources[@]}" "$destination"
date +%s >"$last_copied"
}
