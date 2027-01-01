#!/usr/bin/env bash
set -euo pipefail

unset REX_BLOCK REX_SESSION REX_CONFIG REX_CLIENT REX_SERVER
real_rex=${REAL_REX:-$(command -v rex)}
server=""

stop_server() {
  [[ -n $server ]] || return 0
  kill -TERM "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  server=""
}

start_server() {
  local folder=$1 home=$2 endpoint="unix://$1/rex.sock" status attempt
  local -a client=("$real_rex" -S "$endpoint" --autostart=false)
  HOME="$home" ZDOTDIR="$home" "$real_rex" --autostart=false server run --listen "$endpoint" --state-dir "$folder/server" \
    >>"$folder/server.log" 2>&1 &
  server=$!
  for ((attempt = 0; attempt < 100; attempt++)); do
    if status=$("${client[@]}" server status --json 2>/dev/null); then
      if ! jq -e --argjson pid "$server" '.pid == $pid' <<<"$status" >/dev/null; then
        echo 'Rex server PID differs from the test child' >&2
        return 1
      fi
      if ! "${client[@]}" client ls --json | jq -e '(.clients | type == "array") and all(.clients[]; .info.kind == "cli")' >/dev/null; then
        echo 'A client is attached or Rex could not list clients' >&2
        return 1
      fi
      return 0
    fi
    kill -0 "$server" 2>/dev/null || break
    sleep 0.03
  done
  cat "$folder/server.log" >&2
  return 1
}

[[ ${BASH_SOURCE[0]} == "$0" ]] || return 0

clean_up() {
  local status=$?
  stop_server
  rm -rf "$scratch"
  if [[ $status == 0 && $finished == no ]]; then exit 1; fi
}

scratch=$(mktemp -d /tmp/private-rex.XXXXXX)
finished=no
trap clean_up EXIT
start_server "$scratch" "$scratch"
"$real_rex" -S "unix://$scratch/rex.sock" --autostart=false "do" "$@"
finished=yes
