#!/bin/bash
# Usage: run-on-host <host> [-c <folder>] <command> [argument...]
# Runs a command on another Mac, a label from `rex hosts` or an address, and
# prints its output, stderr included, once it ends. It exits with the command's
# status and opens no tab there. The command starts in <folder>, the home folder
# by default, with the PATH a login shell has. For pipes or several commands,
# run a shell: run-on-host air zsh -c 'cd ~/Code && ls | head'.
# The output passes through a terminal there, which keeps about 30,000 lines.
# When the start of a longer one is gone, this says so and exits 125.
set -euo pipefail

host=${1:?host}
shift
folder=
if [[ "${1:-}" == -c ]]; then
  folder=${2:?folder}
  shift 2
fi
: "${1:?command}"
rex=$(rex-path) || { echo "run-on-host: Rex is not installed" >&2; exit 125; }
unset REX_SESSION REX_BLOCK
session=$("$rex" -S "$host" ls --json | jq -er '.sessions[0].session_id') || {
  echo "run-on-host: found no Rex session on $host to run in" >&2
  exit 125
}
arguments=$(jq -cn --arg folder "$folder" '{folder: $folder, command: $ARGS.positional}' --args -- "$@")
exec "$rex" -S "$host" "do" -s "$session" --args "$arguments" -e '
  local first_line = "run-on-host-output"
  local command = { "/bin/sh", "-c", "echo " .. first_line .. "; exec \"$@\"", "sh" }
  for _, word in ipairs(rex.args.command) do table.insert(command, word) end
  local result, err = rex.exec.session(command, {
    cwd = rex.args.folder ~= "" and rex.args.folder or nil,
    timeout = 86400,
  })
  if not result then
    io.stderr:write("run-on-host: the command never ran: " .. tostring(err) .. "\n")
    rex.stop(125)
  end
  local start = first_line .. "\n"
  local whole = result.output:sub(1, #start) == start or result.output == first_line
  local output = whole and result.output:sub(#start + 1) or result.output
  io.write(output)
  if output ~= "" and output:sub(-1) ~= "\n" then io.write("\n") end
  if not whole then
    io.stderr:write("run-on-host: the start of the output was lost; write it to a file there and use rex cp\n")
    rex.stop(125)
  end
  rex.stop(result.code)
'
