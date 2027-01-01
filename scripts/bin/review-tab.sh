#!/bin/bash
# Usage: review-tab [-S host] [window]
#        review-tab [-S host] --check <tab label>
# --check says whether Review holds a tab with that label and a pane labeled "Decide", where Tyler answers, and exits 1
# when it doesn't, 4 when Rex can't reach the host, or 2 when it can't tell for another reason. A tab without that pane is refused.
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
check=
if [[ "${1:-}" == --check ]]; then
  if [[ $# != 2 || -z "$2" ]]; then
    echo "Usage: review-tab [-S host] --check <tab label>" >&2
    exit 2
  fi
  check=$2
  shift 2
fi
failed() {
  local status=$1
  [[ -z "$check" || $status == 4 ]] || status=2
  [[ -z "${2:-}" ]] || echo "review-tab: $2" >&2
  exit "$status"
}
rex=$(rex-path) || failed 1 "Rex is not installed"
rex_on_host=("$rex")
[[ -z "$host" ]] || rex_on_host+=(-S "$host")
window_arguments=()
[[ -z "${1:-}" ]] || window_arguments=("$1")
session_id="first(.sessions[] | select(.label == \$label) | .session_id) // empty"

sessions=$("${rex_on_host[@]}" ls --json) || failed $?
review=$(jq -r --arg label Review "$session_id" <<<"$sessions")
decides='any(.layers[].blocks[]; .label == "Decide")'
where="Review on ${host:-this Mac}"
if [[ -n "$check" ]]; then
  windows='{"windows": []}'
  [[ -z "$review" ]] || windows=$("${rex_on_host[@]}" session inspect "$review" --json) || failed $?
  delivered=$(jq -r --arg label "$check" "[.windows[]? | select(.label == \$label) | $decides] | if length == 0 then \"missing\" else any end" <<<"$windows") || failed $?
  case "$delivered" in
    true) echo "delivered: \"$check\" is in $where with a place to answer" ;;
    false) echo "not delivered: \"$check\" is in $where with no Decide pane, so Tyler has nowhere to answer"; exit 1 ;;
    missing) echo "not delivered: no tab named \"$check\" is in $where"; exit 1 ;;
    *) failed 2 "could not read the tabs in $where" ;;
  esac
  exit 0
fi
window=$("${rex_on_host[@]}" window inspect ${window_arguments[@]+"${window_arguments[@]}"} --json)
answerable=$(jq -r "$decides" <<<"$window")
if [[ "$answerable" != true ]]; then
  label=$(jq -r .label <<<"$window")
  echo "review-tab: \"$label\" has no Decide pane, so Tyler would have nowhere to answer. Open it with ~/Code/agents/bossman/bin/review-open, which adds the question and the answer box, or add them to this tab with its --beside. A step only his hands can do goes through needs-you." >&2
  exit 1
fi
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
