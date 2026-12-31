#!/bin/bash
# Usage: rex-tab [-S host] [--spawned <session id>] <folder> <command line> [label] [session label]
# Types <command line> into a new shell tab (a Rex window) of the Rex session
# labeled <session label>, Workers by default, and prints
# the id of the tab's block, `block:...`. The tab is labeled <label>, or the
# folder's name, and opens without becoming the active one. Rex's server has no
# window, so this opens none, and neither a Screen Time lockout nor a locked
# screen holds it.
# With -S, the tab opens on that Rex host, a label from `rex hosts` or an
# address, and the id is `block:...@host`. The folder is then a path on that
# host, which this machine can't check, so the tab changes into it before the
# command runs, and a missing folder stops the command there.
set -euo pipefail

host=
if [[ "${1:-}" == -S ]]; then
  host=${2:?host}
  shift 2
fi
spawned=
if [[ "${1:-}" == --spawned ]]; then
  spawned=${2:?session id}
  shift 2
fi
folder=${1:?folder}
command_line=${2:?command line}
rex=$(rex-path) || { echo "rex-tab: Rex is not installed" >&2; exit 1; }
rex_on_host=("$rex")
if [[ -n "$host" ]]; then
  rex_on_host+=(-S "$host")
  printf -v command_line 'cd -- %q && %s' "$folder" "$command_line"
else
  folder=$(cd "$folder" && pwd)
fi
tag=()
[[ -z "$spawned" ]] || tag=(--env "SPAWNED_SESSION=$spawned" --env "SPAWNED_LINE=$command_line")
folder_name=${folder%/}
label=${3:-${folder_name##*/}}
# Rex takes a leading dash for a flag, and names a window itself given no label.
while [[ "$label" == -* ]]; do label=${label#-}; done
# Inside a Rex terminal, REX_SESSION or REX_BLOCK names its own session, and Rex finds no block in any other.
unset REX_SESSION REX_BLOCK
session_label=${4:-Workers}
session=$("${rex_on_host[@]}" ls --json | jq -r --arg label "$session_label" \
  'first(.sessions[] | select(.label == $label) | .session_id) // empty')
if [[ -z "$session" && "$session_label" != Workers ]]; then
  echo "rex-tab: no Rex group is named \"$session_label\", and only Workers is made when missing. Workers go in Workers; a group of its own is Tyler's to make." >&2
  exit 1
fi
if [[ -n "$session" ]]; then
  created=$("${rex_on_host[@]}" window new -s "$session" ${label:+"$label"} -c "$folder" --focus=false --json ${tag[@]+"${tag[@]}"})
  block=$(jq -er '.block_ids[0]' <<<"$created")
else
  created=$("${rex_on_host[@]}" new "$session_label" ${label:+--window "$label"} -c "$folder" --json ${tag[@]+"${tag[@]}"})
  block=$(jq -er '.initial_windows[0].block_ids[0]' <<<"$created")
fi
"${rex_on_host[@]}" send -b "$block" "$command_line"$'\n'
echo "$block${host:+@$host}"
