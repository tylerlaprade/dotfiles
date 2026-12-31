#!/bin/bash
# Usage: check-permissions.sh "<how to run the setup again>"
#        check-permissions.sh --for <program> "<what it is for>" <accessibility|input-monitoring>...
# Walks Tyler through each macOS permission that nothing else asks him for, one at a time: first the app
# running the setup, before its long work starts, because turning on Full Disk Access or App Management makes
# macOS offer to quit that app; then, with --for, a program that has no onboarding of its own. Apps that ask
# for their own permissions on first launch are left to do so. Full Disk Access is read from a file only it
# opens, and the rest from the permission lists it unlocks, so the check itself shows no prompt. It asks where
# needs-you says a step waits on Tyler: right here, or, when that is a tab in Rex's "Needs you" session, by running
# this whole check again in that tab once it finds something to ask. With nowhere to ask, it lists each missing
# permission, and adds it to the file DOTFILES_NEXT_STEPS names, which install.sh prints at the end. Runs on macOS's
# Bash 3.2, before Homebrew.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

arguments=("$@")
script=${BASH_SOURCE[0]:-}
needs_you="${script%/*}/../bin/needs-you.sh"
# bootstrap.sh runs this text alone, without the checkout that holds needs-you, in the terminal Tyler pasted it into.
if [[ -n $script ]]; then
  where=$("$needs_you" --where)
elif { : </dev/tty; } 2>/dev/null; then
  where=here
else
  where=nowhere
fi

# The tab runs this whole check again and asks there. When Tyler closes it to mean "not now", needs-you exits 75, and
# this check goes on with nowhere to ask, so each permission still missing is listed for a later run.
ask_in_its_tab() {
  local status=0
  "$needs_you" "$1" /bin/bash "$script" ${arguments[@]+"${arguments[@]}"} || status=$?
  [[ $status -eq 75 ]] || exit "$status"
  echo "  Skipped: you closed the tab for \"$1\", so what it asks waits for a later run."
  where=nowhere
}

system_permissions="/Library/Application Support/com.apple.TCC/TCC.db"
user_permissions="$HOME/Library/Application Support/com.apple.TCC/TCC.db"
settings_pane="x-apple.systempreferences:com.apple.preference.security"

grant_count() {
  local database=$1 service=$2 client=$3 client_type=$4 target=${5:-}
  local query="select count(*) from access where service = '$service' and client = '$client' and client_type = $client_type and auth_value = 2"
  [[ -z $target ]] || query+=" and indirect_object_identifier = '$target'"
  count=0
  [[ -f $database ]] || return 0
  count=$(sqlite3 -readonly "$database" "$query")
}

needs_you() {
  echo "  Needs you: $1"
  if [[ -n ${DOTFILES_NEXT_STEPS:-} ]]; then
    printf '%-20s%s\n' "Permissions:" "${1%.}, then run install.sh again" >>"$DOTFILES_NEXT_STEPS"
  fi
}

ask() {
  local pane=$1 permission=$2 instruction=$3
  [[ $where != tab ]] || ask_in_its_tab "Turn on ${instruction%%:*} for $name"
  if [[ $where == nowhere ]]; then
    needs_you "$instruction"
    return 0
  fi
  open "$settings_pane?$pane"
  open -R "$reveal"
  echo ""
  echo "$instruction"
  echo "  If $name is not in the list, drag it in from the Finder window beside System Settings."
  if [[ $permission == full_disk_access || $permission == app_management ]]; then
    echo "  If macOS offers Quit & Reopen, choose Later; setup asks for one reopen at the end."
  fi
  while true; do
    read -r -p "  Press Return when it is on. " _ </dev/tty
    refresh
    if [[ ${!permission} -gt 0 ]]; then
      echo "  Done."
      return 0
    fi
    if [[ $full_disk_access -eq 0 ]]; then
      echo "  macOS applies it once $name reopens."
      return 0
    fi
    echo "  It is still off for $name."
  done
}

if [[ ${1:-} == --for ]]; then
  reveal=$2
  purpose=$3
  name=$(basename "$reveal")
  client=$reveal
  client_type=1
  if [[ $reveal == *.app ]]; then
    client=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$reveal/Contents/Info.plist")
    client_type=0
  fi
  shift 3
  refresh() {
    full_disk_access=0
    accessibility=0
    input_monitoring=0
    head -c 1 "$system_permissions" >/dev/null 2>&1 && full_disk_access=1
    [[ $full_disk_access -eq 1 ]] || return 0
    grant_count "$system_permissions" kTCCServiceAccessibility "$client" "$client_type"
    accessibility=$count
    grant_count "$system_permissions" kTCCServiceListenEvent "$client" "$client_type"
    input_monitoring=$count
  }
  refresh
  if [[ $full_disk_access -eq 0 ]]; then
    echo "The app running setup has no Full Disk Access, so $reveal's permissions are not checked."
    exit 0
  fi
  for permission in "$@"; do
    case "$permission" in
      accessibility)
        [[ $accessibility -gt 0 ]] || ask Privacy_Accessibility accessibility \
          "Accessibility: turn on $name ($reveal), for $purpose."
        ;;
      input-monitoring)
        [[ $input_monitoring -gt 0 ]] || ask Privacy_ListenEvent input_monitoring \
          "Input Monitoring: turn on $name ($reveal), for $purpose."
        ;;
      *)
        echo "check-permissions.sh does not know the permission $permission." >&2
        exit 1
        ;;
    esac
  done
  exit 0
fi

rerun=${1:-"the setup"}
reveal=""
pid=$$
while [[ $pid -gt 1 ]]; do
  command=$(ps -o comm= -p "$pid")
  if [[ $command == *.app/Contents/MacOS/* ]]; then
    reveal="${command%%.app/Contents/MacOS/*}.app"
    break
  fi
  pid=$(ps -o ppid= -p "$pid" | tr -d ' ')
done
if [[ -z $reveal ]]; then
  echo "No app runs this shell (macOS charges a login over SSH to sshd), so the setup's permissions are not checked."
  exit 0
fi
name=$(basename "$reveal" .app)
bundle_id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$reveal/Contents/Info.plist")

refresh() {
  full_disk_access=0
  app_management=0
  system_events=0
  head -c 1 "$system_permissions" >/dev/null 2>&1 && full_disk_access=1
  [[ $full_disk_access -eq 1 ]] || return 0
  if [[ ! -f $user_permissions ]]; then
    # macOS 27 keeps App Management and Automation outside this database, where setup can't read them, so it can't tell whether they are on and doesn't ask.
    app_management=1
    system_events=1
    return 0
  fi
  grant_count "$user_permissions" kTCCServiceSystemPolicyAppBundles "$bundle_id" 0
  app_management=$count
  grant_count "$user_permissions" kTCCServiceAppleEvents "$bundle_id" 0 com.apple.systemevents
  system_events=$count
}

refresh
if [[ $bundle_id == com.apple.Terminal && $((full_disk_access * app_management * system_events)) -eq 0 ]]; then
  echo "These permissions go to the app running setup, so granting them to Terminal means granting them again to Rex,"
  echo "the terminal you'll use. To grant them once, press Control-C, open Rex from Applications, and run the one-liner"
  echo "there."
  [[ $where != here ]] || read -r -p "Press Return to grant them to Terminal anyway. " _ </dev/tty
fi

reopen=0
if [[ $full_disk_access -eq 0 ]]; then
  ask Privacy_AllFiles full_disk_access \
    "Full Disk Access: turn on $name, so setup reaches your folders and app settings without asking for each one."
  reopen=1
fi
if [[ $app_management -eq 0 ]]; then
  ask Privacy_AppBundles app_management \
    "App Management: turn on $name, so Homebrew can install and update apps."
  reopen=1
fi
if [[ $reopen -eq 1 && $where == here ]]; then
  echo ""
  echo "Quit and reopen $name, then run $rerun again."
  exit 1
fi

if [[ $system_events -eq 0 && $where == tab ]]; then
  ask_in_its_tab "Allow $name to control System Events"
fi
if [[ $system_events -eq 0 && $where == nowhere ]]; then
  [[ $full_disk_access -eq 0 ]] || needs_you "Automation: under $name, turn on System Events, so the settings sync can set login items"
elif [[ $system_events -eq 0 ]]; then
  echo "Allow $name to control System Events in the dialog that opens: the settings sync sets login items through it."
  if ! osascript -e 'tell application "System Events" to count login items' >/dev/null 2>&1; then
    ask Privacy_Automation system_events \
      "Automation: under $name, turn on System Events, so the settings sync can set login items."
  fi
fi
exit
}
