#!/bin/bash
# Usage: needs-you "<what Tyler does>" <command> [argument...]
#        needs-you --where
# Runs one step that waits on Tyler, such as a sudo with Touch ID, a browser sign-in or a "Press Return when it is
# on", and exits with the step's status. --where prints where a step would run:
#   tab      Called where Tyler isn't looking, while a Rex app is connected to this Mac's Rex: from a tab in the
#            Rex session Workers or Named, which he keeps minimized, from a Rex terminal in no tab, or from no terminal
#            at all, such as launchd or an agent's shell. The step gets its own tab in the Rex session "Needs you", created when missing. The tab is named for what
#            Tyler does, Rex marks it blocked with those words, and the step runs in the caller's folder with the
#            caller's PATH. The session goes first in Rex's list, with "Review" right after it. The tab closes the moment the step ends, and its screen is printed here; the session
#            goes too once it holds no tab at all, so it shows only while something waits on Tyler.
#   here     Called from any other terminal: a Rex tab outside Workers and Named, such as one in Bosses, a
#            terminal outside Rex, such as Terminal during a first setup or an SSH login, or a Needs you tab. The step
#            runs right here.
#   nowhere  Neither: the step does not run.
# A step that doesn't run, because nothing can show it or because Tyler closed its tab to mean "not now", waits for
# later: needs-you exits 75, and the caller lists it as a next step it skipped rather than as a failure.
# Runs on macOS's Bash 3.2, before Homebrew.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

session_label="Needs you"
review_label="Review"
later=75
script=$(readlink -f "${BASH_SOURCE[0]}")
rex=""

find_place() {
  local terminal=0 location sessions
  { : </dev/tty; } 2>/dev/null && terminal=1
  place=nowhere
  if [[ -n ${NEEDS_YOU_STEP:-} || ($terminal -eq 1 && -z ${REX_BLOCK:-}) ]]; then
    place=here
    return 0
  fi
  rex=$("${script%/*}/rex-path.sh") || return 0
  if [[ $terminal -eq 1 ]] && location=$("$rex" --autostart=false whoami --json 2>/dev/null) &&
    sessions=$("$rex" --autostart=false ls --json 2>/dev/null) &&
    jq -e --argjson location "$location" '$location.window_id != null and $location.window_id != ""
      and any(.sessions[]; .session_id == $location.session_id and .label != "Workers" and .label != "Named")' \
      <<<"$sessions" >/dev/null; then
    place=here
  elif "$rex" --autostart=false client ls --json 2>/dev/null |
    jq -e 'any(.clients[]; .info.kind == "app" and .connection_state == "connected")' >/dev/null; then
    place=tab
  fi
}

find_place
if [[ ${1:-} == --where ]]; then
  echo "$place"
  exit 0
fi
what=${1:?what Tyler does}
shift
[[ $# -gt 0 ]] || { echo "needs-you: no command to run for \"$what\"" >&2; exit 2; }

case $place in
  here)
    if [[ -n ${NEEDS_YOU_STEP:-} ]]; then
      message=$(printf '%s' "$what" | base64)
      printf '\033]7501;state=blocked:app=needs-you:msg=%s\007' "$message"
    fi
    exec "$@"
    ;;
  nowhere)
    echo "needs-you: nothing here can show Tyler \"$what\": no terminal, and no Rex app is connected." >&2
    exit "$later"
    ;;
  tab)
    ;;
  *)
    echo "needs-you: no handling for the place $place" >&2
    exit 1
    ;;
esac

# Inside a Rex terminal, REX_SESSION or REX_BLOCK names its own session, and Rex finds no block in any other.
unset REX_SESSION REX_BLOCK
# Rex puts its own PATH ahead of one passed with --env, so the step sets the caller's PATH itself.
step=(/usr/bin/env "PATH=$PATH" NEEDS_YOU_STEP=1 "$script" "$what" "$@")
tab_options=(-c "$PWD" --shell=none --keep-open --json)
# Rex refuses a tab label over 128 characters; the step's own screen shows the full text.
tab_label=$what
((${#tab_label} <= 128)) || tab_label="${tab_label:0:127}…"
sessions=$("$rex" ls --json)
session=$(jq -r --arg label "$session_label" 'first(.sessions[] | select(.label == $label) | .session_id) // empty' <<<"$sessions")
if [[ -n $session ]]; then
  created=$("$rex" window new -s "$session" "$tab_label" --focus=false "${tab_options[@]}" -- "${step[@]}")
  block=$(jq -er '.block_ids[0]' <<<"$created")
  window=$(jq -er '.window_id' <<<"$created")
else
  created=$("$rex" new "$session_label" --window "$tab_label" "${tab_options[@]}" -- "${step[@]}")
  session=$(jq -er '.session_id' <<<"$created")
  block=$(jq -er '.initial_windows[0].block_ids[0]' <<<"$created")
  window=$(jq -er '.initial_windows[0].window_id' <<<"$created")
fi
put_first() {
  local review
  "$rex" session move "$session" --index 1 >/dev/null || echo "needs-you: could not move \"$session_label\" to the top of Rex's list" >&2
  review=$("$rex" ls --json | jq -r --arg label "$review_label" 'first(.sessions[] | select(.label == $label) | .session_id) // empty') || review=
  [[ -z $review ]] || "$rex" session move "$review" --after "$session" >/dev/null ||
    echo "needs-you: could not move \"$review_label\" below \"$session_label\"" >&2
}
put_first
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
close_tab() {
  local status=$? view
  "$rex" window close "$window" >/dev/null 2>&1 || true
  if view=$("$rex" session inspect "$session" --json 2>/dev/null); then
    [[ $(jq '.windows | length' <<<"$view") -ne 0 ]] || "$rex" kill "$session" >/dev/null 2>&1 || true
  fi
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap close_tab EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

waited=$(mktemp)
"$rex" wait "$block" --json >"$waited" 2>/dev/null &
waiter=$!
wait "$waiter" || true
ended=$(<"$waited")
rm -f "$waited"
if exit_code=$(jq -er '.exit_code' <<<"$ended" 2>/dev/null); then
  "$rex" capture -b "$block" --trim 2>/dev/null || true
  finished=yes
  exit "$exit_code"
elif jq -e 'has("block_id")' <<<"$ended" >/dev/null 2>&1; then
  echo "needs-you: Tyler closed the tab for \"$what\", so it waits for a later run." >&2
  finished=yes
  exit "$later"
fi
echo "needs-you: Rex stopped reporting on the tab for \"$what\": ${ended:-it said nothing}" >&2
exit 1
}
