#!/bin/bash
# Lists the files of the settings syncs' own code that have uncommitted edits in REPO, one per line: the scripts that
# merge and write settings, the one that settles the two Macs' settings commits, the Swift tools they build, their
# configs and the role table, the role script, and commit-own, which commits what they wrote. The settings files those
# syncs write are data and are left out.
#   settings-code-edits.sh REPO
set -euo pipefail

git -C "$1" diff --name-only HEAD -- 'scripts/sync/sync-*' scripts/sync/threeway.py scripts/sync/settings_text.py \
  scripts/sync/settings_watch.py \
  scripts/sync/browser-settings.sh \
  scripts/sync/merge-settings.py \
  'scripts/setup/*.swift' 'scripts/setup/*.conf' scripts/bin/machine-role.sh scripts/commit-own.sh
