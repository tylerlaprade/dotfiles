#!/bin/bash
# Usage: browser-settings.sh [--check | --authorize]
# Runs the browser settings sync (sync-browser-local-state.py) inside Dotfiles Settings Sync.app, which
# scripts/setup/install-settings-sync.sh builds and run-in-settings-sync-app.sh opens, so that macOS holds that app,
# not the shell or launchd job that started the sync, responsible for reading the browsers' Local State. macOS 27 never asks about that access: it lists
# the app in System Settings › Privacy & Security › Files & Folders, where Tyler turns on each browser once. --check
# only says whether the app may read each installed browser's settings, and --authorize keeps trying while he turns
# them on, for up to half an hour. Exits as the app does: 77 when macOS refuses it.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

case ${1:-} in
  "") mode=run ;;
  --check) mode=check ;;
  --authorize) mode=authorize ;;
  *)
    echo "Usage: browser-settings.sh [--check | --authorize]" >&2
    exit 2
    ;;
esac
if [[ $mode == authorize ]]; then
  echo "In System Settings › Privacy & Security › Files & Folders, under Dotfiles Settings Sync, turn on Brave Browser"
  echo "and Google Chrome. This waits up to half an hour, and ends the moment the app may read both."
fi
"$(dirname "${BASH_SOURCE[0]}")/run-in-settings-sync-app.sh" "$mode"
exit
}
