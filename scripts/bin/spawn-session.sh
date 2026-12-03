#!/bin/bash
# Usage: spawn-session <folder> [brief-file] [--rex-session <label>] [--lead <name>] [--host <host>] [claude options...]
# Starts a peer Claude session in <folder>, typed into a shell, and prints the id
# of the terminal it runs in. Without a brief file (no second argument, or one
# starting with "-"), the session starts idle, ready for a cross-session message.
# A brief file wakes it through a SessionStart hook that delivers the brief
# once, passed as spawn-session's own --settings, so a caller with a brief
# cannot pass another. Either way the transcript never records a brief as
# Tyler's own words. Claude is the shell's own command there: run from a
# wrapper, it would keep no transcript. Before a session starts on this Mac,
# claude-offers-seen marks Claude Code's unasked setting offers as answered, so
# no Enter typed into the session can accept one.
# With Rex installed, the terminal is a new tab from rex-tab, labeled with the
# session's --name or else its folder's name, and the id is its block. The tab
# opens in the Rex session that --rex-session names, Workers by default, created
# when missing. A tab in Workers carries its lead's name in front, as in
# "Queen › Conway trailer": the name --lead gives, or else the name of the
# Claude session running this, unless that is Bossman, whose workers need no
# prefix. Only the tab's label changes; the session's --name stays plain,
# because sessions message each other by name. A fresh session started by a
# lead, Bossman included, gets a --session-id, recorded with that lead's name
# and folder in spawned-sessions.jsonl in the user cache folder. --host opens
# the tab on another Rex host, a label from `rex hosts` or an address, where
# <folder> is a path on that host; the id is then `block:...@host`, and a brief
# goes there first. These options may come anywhere among Claude's options, and
# Claude never sees them.
# Otherwise it is a new tab from ghostty-tab, and the id is the tab's. While
# Screen Time has Ghostty locked out, or that is not yet known, the session
# starts with `claude --bg` instead, this prints "background <id>", and
# session-guard opens its tab once the lockout lifts.
set -euo pipefail

folder=${1:?folder}
shift
brief=
if (( $# > 0 )) && [[ "$1" != -* ]]; then
  brief=$1
  shift
  [[ -r "$brief" ]] || { echo "spawn-session: cannot read $brief" >&2; exit 1; }
fi

rex_session=Workers
named_rex_session=
lead=
named_lead=
host=
claude_options=()
while (( $# > 0 )); do
  option=$1
  case $option in
    --rex-session=* | --lead=* | --host=*) value=${option#*=}; option=${option%%=*}; shift ;;
    --rex-session | --lead | --host) value=${2:-}; shift "$(( $# > 1 ? 2 : 1 ))" ;;
    *) claude_options+=("$option"); shift; continue ;;
  esac
  if [[ -z "$value" || "$value" == -* ]]; then
    echo "spawn-session: $option takes a name" >&2
    exit 1
  fi
  case $option in
    --rex-session) rex_session=$value; named_rex_session=1 ;;
    --lead) lead=$value; named_lead=1 ;;
    --host) host=$value ;;
    *) echo "spawn-session: $option has no handling" >&2; exit 1 ;;
  esac
done
if [[ -z "$host" && ! -d "$folder" ]]; then
  echo "spawn-session: no folder $folder" >&2
  exit 1
fi
caller_name=
caller_cwd=
caller_record="$HOME/.claude/sessions/${CLAUDE_PID:-}.json"
if [[ -n "${CLAUDE_PID:-}" && -r "$caller_record" ]]; then
  caller_name=$(jq -r '.name // ""' "$caller_record")
  caller_cwd=$(jq -r '.cwd // ""' "$caller_record")
fi
spawner=${lead:-$caller_name}
if [[ -z "$named_lead" && -z "$named_rex_session" && "$caller_name" != Bossman* ]]; then
  lead=$caller_name
fi
# Bash 3.2 calls an empty array unbound under set -u.
set -- ${claude_options[@]+"${claude_options[@]}"}

user_cache_folder() {
  local system
  system=$(uname -s)
  case $system in
    Darwin) getconf DARWIN_USER_CACHE_DIR ;;
    Linux) printf '%s/\n' "${XDG_CACHE_HOME:-$HOME/.cache}" ;;
    *) echo "spawn-session: no user cache folder is known on $system" >&2; return 1 ;;
  esac
}

fresh=1
session_id=
previous=
for option in "$@"; do
  case $option in
    --resume | --resume=* | -r | --continue | -c | --fork-session) fresh= ;;
    --session-id=*) session_id=${option#--session-id=} ;;
    *) [[ "$previous" != --session-id ]] || session_id=$option ;;
  esac
  previous=$option
done
# ~/Code/agents/lib/leads.py gives a session to the lead that spawned it when no lead claims it by name or folder.
if [[ -n "$fresh" && -n "$spawner" ]]; then
  if [[ -z "$session_id" ]]; then
    session_id=$(uuidgen | tr '[:upper:]' '[:lower:]')
    set -- "$@" --session-id "$session_id"
  fi
  spawns="$(set -e; user_cache_folder)spawned-sessions.jsonl"
  jq -cn --arg session "$session_id" --arg name "$spawner" --arg cwd "$caller_cwd" \
    '{session: $session, spawner: ({name: $name} + (if $cwd == "" then {} else {cwd: $cwd} end))}' >>"$spawns"
fi

if [[ -n "$brief" ]]; then
  for option in "$@"; do
    if [[ "$option" == --settings || "$option" == --settings=* ]]; then
      echo "spawn-session: a brief is delivered through spawn-session's own --settings, and Claude honors only one; pass the brief or --settings, not both" >&2
      exit 1
    fi
  done
  # SessionStart fires again on /clear and on compaction, so the hook delivers a copy and deletes it.
  delivery=$(mktemp "${TMPDIR:-/tmp}/spawn-brief.XXXXXX")
  cp "$brief" "$delivery"
  printf -v quoted %q "$delivery"
  if [[ -n "$host" ]]; then
    rex=$(rex-path) || { rm "$delivery"; echo "spawn-session: --host needs Rex" >&2; exit 1; }
    # Inside a Rex terminal, REX_SESSION or REX_BLOCK names its own session, and Rex finds no block in any other.
    (unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp "$delivery" ":${delivery##*/}")
    rm "$delivery"
    quoted="\"\$HOME\"/${delivery##*/}"
  fi
  hook="[ -f $quoted ] || exit 0; cat $quoted >&2; rm $quoted; exit 2"
  settings=$(jq -cn --arg command "$hook" \
    '{hooks: {SessionStart: [{hooks: [{type: "command", command: $command, asyncRewake: true}]}]}}')
  set -- "$@" --settings "$settings"
fi

[[ -n "$host" ]] || claude-offers-seen || true

command_line=claude
for option in "$@"; do
  printf -v command_line '%s %q' "$command_line" "$option"
done

if rex-path >/dev/null 2>&1; then
  label=
  while (( $# > 0 )); do
    case $1 in
      --name | -n) label=${2:-}; break ;;
      --name=*) label=${1#--name=}; break ;;
      *) shift ;;
    esac
  done
  if [[ -n "$lead" ]]; then
    folder_path=${folder%/}
    [[ -n "$host" ]] || folder_path=$(cd "$folder" && pwd)
    label="$lead › ${label:-${folder_path##*/}}"
  fi
  exec rex-tab ${host:+-S "$host"} "$folder" "$command_line" "$label" "$rex_session"
fi
if [[ -n "$host" ]]; then
  echo "spawn-session: --host needs Rex" >&2
  exit 1
fi

guard="$HOME/.cargo/bin/session-guard"
if ! "$guard" lockout >/dev/null 2>&1; then
  started=$(cd "$folder" && claude --bg "$@")
  backgrounded='backgrounded · ([0-9a-f]+)'
  if [[ ! "$started" =~ $backgrounded ]]; then
    printf 'spawn-session: claude --bg printed no id:\n%s\n' "$started" >&2
    exit 1
  fi
  session=${BASH_REMATCH[1]}
  "$guard" attach-after-lockout "$session"
  echo "background $session"
  exit 0
fi

exec ghostty-tab "$folder" "$command_line"
