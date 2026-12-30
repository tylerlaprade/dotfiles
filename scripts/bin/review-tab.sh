#!/bin/bash
# Usage: review-tab [-S host] [window]
# Moves a tab (a Rex window) that waits on Tyler to look at or play something into the Rex session "Review". It makes
# that session when missing, right after "Needs you" in Rex's list or first when there is none, and otherwise leaves it
# where Tyler put it. Without a window it moves the tab holding the terminal it runs in. With -S, it acts on that Rex
# host, a label from `rex hosts` or an address. Move the tab back to Workers, or close it, once Tyler has looked
# (`rex window move <id> --to Workers`).
set -euo pipefail

host=
if [[ "${1:-}" == -S ]]; then
  host=${2:?host}
  shift 2
fi
rex=$(rex-path) || { echo "review-tab: Rex is not installed" >&2; exit 1; }
rex_on_host=("$rex")
[[ -z "$host" ]] || rex_on_host+=(-S "$host")
window_arguments=()
[[ -z "${1:-}" ]] || window_arguments=("$1")
session_id="first(.sessions[] | select(.label == \$label) | .session_id) // empty"

sessions=$("${rex_on_host[@]}" ls --json)
review=$(jq -r --arg label Review "$session_id" <<<"$sessions")
empty_window=
if [[ -z "$review" ]]; then
  created=$("${rex_on_host[@]}" new Review --json)
  review=$(jq -er '.session_id' <<<"$created")
  empty_window=$(jq -er '.initial_windows[0].window_id' <<<"$created")
fi
if ! "${rex_on_host[@]}" window move ${window_arguments[@]+"${window_arguments[@]}"} --to "$review" >/dev/null; then
  if [[ -n "$empty_window" ]]; then
    "${rex_on_host[@]}" window close "$empty_window" >/dev/null
    windows=$("${rex_on_host[@]}" session inspect "$review" --json | jq '.windows | length')
    [[ "$windows" != 0 ]] || "${rex_on_host[@]}" kill "$review" >/dev/null
  fi
  exit 1
fi
if [[ -n "$empty_window" ]]; then
  "${rex_on_host[@]}" window close "$empty_window" >/dev/null
  needs_you=$(jq -r --arg label "Needs you" "$session_id" <<<"$sessions")
  if [[ -n "$needs_you" ]]; then
    "${rex_on_host[@]}" session move "$review" --after "$needs_you" >/dev/null
  else
    "${rex_on_host[@]}" session move "$review" --index 1 >/dev/null
  fi
fi
