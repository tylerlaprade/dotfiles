#!/bin/bash
# Print this Mac's role, agent or personal, from scripts/setup/machines.conf. With --ci, print nothing and exit 0
# when this Mac's line ends with ci, which marks a CI runner, and 1 otherwise.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

export PATH="$PATH:/usr/sbin"

_source="${BASH_SOURCE[0]}"
while [[ -L "$_source" ]]; do
  _source="$(readlink "$_source")"
done
MACHINES="$(cd "$(dirname "$_source")/../setup" && pwd)/machines.conf"

if ! host_name=$(scutil --get HostName 2>/dev/null); then
  echo "This Mac has no HostName, which names its role in $MACHINES. Run install.sh, which sets it." >&2
  exit 1
fi

role=$(awk -v host="$host_name" '$1 == host { print $2 }' "$MACHINES")
marker=$(awk -v host="$host_name" '$1 == host { print $3 }' "$MACHINES")
case "$marker" in
  "" | ci) ;;
  *)
    echo "$MACHINES ends $host_name's line with \"$marker\". After the role, only ci may follow, for a CI runner." >&2
    exit 1
    ;;
esac
case "$role" in
  agent | personal)
    if [[ ${1:-} == --ci ]]; then
      [[ $marker == ci ]] && exit 0
      exit 1
    fi
    printf '%s\n' "$role"
    ;;
  "")
    echo "This Mac, $host_name, has no role. Add the line that fits it to $MACHINES:" >&2
    printf '  %s   %s\n' "$host_name" agent "$host_name" personal >&2
    exit 1
    ;;
  *)
    echo "$MACHINES gives $host_name the role \"${role//$'\n'/, }\". It needs exactly one: agent or personal." >&2
    exit 1
    ;;
esac
exit
}
