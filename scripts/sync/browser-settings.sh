#!/bin/bash
# Usage: browser-settings.sh [--check | --authorize]
# Runs the browser settings sync (sync-browser-local-state.py) inside Dotfiles Settings Sync.app, which
# scripts/setup/install-settings-sync.sh builds, so that macOS holds that app, not the shell or launchd job that
# started the sync, responsible for reading the browsers' Local State. macOS 27 never asks about that access: it lists
# the app in System Settings › Privacy & Security › Files & Folders, where Tyler turns on each browser once. --check
# only says whether the app may read each installed browser's settings, and --authorize keeps trying while he turns
# them on, for up to half an hour. Exits as the app does: 77 when macOS refuses it.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

app="$HOME/Applications/Dotfiles Settings Sync.app"
case ${1:-} in
  "") mode=run ;;
  --check) mode=check ;;
  --authorize) mode=authorize ;;
  *)
    echo "Usage: browser-settings.sh [--check | --authorize]" >&2
    exit 2
    ;;
esac
if [[ ! -x "$app/Contents/MacOS/DotfilesSettingsSync" ]]; then
  echo "Dotfiles Settings Sync.app is not in ~/Applications, so browser settings do not sync: run install.sh" >&2
  exit 1
fi
if [[ $mode == authorize ]]; then
  echo "In System Settings › Privacy & Security › Files & Folders, under Dotfiles Settings Sync, turn on Brave Browser"
  echo "and Google Chrome. This waits up to half an hour, and ends the moment the app may read both."
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# open -W complains in several wordings when the app quits before it starts waiting, a race that differs run to run,
# so open's own messages are shown only when the app left no status to say how it ended.
/usr/bin/open -W -n -g --stdout "$work/out" --stderr "$work/err" "$app" --args "$mode" "$work/status" 2>"$work/open-err"
cat "$work/out"
cat "$work/err" >&2
status=$(cat "$work/status" 2>/dev/null) || status=""
if [[ -z $status ]]; then
  cat "$work/open-err" >&2
  echo "Dotfiles Settings Sync ended without saying how" >&2
  exit 1
fi
exit "$status"
}
