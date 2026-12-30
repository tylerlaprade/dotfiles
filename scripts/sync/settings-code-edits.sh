#!/bin/bash
# Lists the files of the settings syncs' own code that have uncommitted edits in REPO, one per line: the scripts that
# merge and write settings, the one that settles the two Macs' settings commits, the Swift tools they build, their
# configs and the role table, the role script, and commit-own, which commits what they wrote. The settings files those
# syncs write are data and are left out.
#   settings-code-edits.sh REPO
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

git -C "$1" diff --name-only HEAD -- 'scripts/sync/sync-*' scripts/sync/threeway.py scripts/sync/settings_text.py \
  scripts/sync/antigravity_rules.py scripts/sync/global_hooks.py scripts/sync/private_settings.py scripts/sync/settings_watch.py scripts/sync/codex_app_server.py \
  scripts/sync/browser-settings.sh scripts/sync/run-in-settings-sync-app.sh \
  scripts/sync/format-claude-settings.py scripts/sync/merge-settings.py \
  'scripts/setup/*.swift' 'scripts/setup/*.conf' scripts/bin/machine-role.sh scripts/commit-own.sh
exit
}
