#!/bin/bash
# Usage: run-in-settings-sync-app.sh run|check|authorize
#        run-in-settings-sync-app.sh exec COMMAND [ARGUMENT...]
# Opens Dotfiles Settings Sync.app, which scripts/setup/install-settings-sync.sh builds, with the given mode, so that
# macOS holds that app, not the shell or launchd job that started the work, responsible for it. exec runs the command
# inside the app, with the environment the app was launched with, so a command that needs more says so through env.
# Prints what the app printed and exits as it does: 77 when macOS refuses it, 1 when it left no status.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

app="$HOME/Applications/Dotfiles Settings Sync.app"
if [[ $# -eq 0 ]]; then
  echo "Usage: run-in-settings-sync-app.sh run|check|authorize | exec COMMAND [ARGUMENT...]" >&2
  exit 2
fi
mode=$1
shift
if [[ ! -x "$app/Contents/MacOS/DotfilesSettingsSync" ]]; then
  echo "Dotfiles Settings Sync.app is not in ~/Applications: run install.sh" >&2
  exit 1
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# open -W complains in several wordings when the app quits before it starts waiting, a race that differs run to run,
# so open's own messages are shown only when the app left no status to say how it ended.
/usr/bin/open -W -n -g --stdout "$work/out" --stderr "$work/err" "$app" --args "$mode" "$work/status" "$@" 2>"$work/open-err"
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
