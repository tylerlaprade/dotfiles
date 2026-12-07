#!/bin/bash
# Usage: spawn-session <folder> [brief-file] [--rex-session <label>] [--lead <name>] [--host <host>] [--workspace] [claude options...]
# Starts a peer Claude session in <folder>, typed into a shell, and prints the id
# of the terminal it runs in. Without a brief file (no second argument, or one
# starting with "-"), the session starts idle, ready for a cross-session message.
# A brief file wakes it through a SessionStart hook passed as spawn-session's
# own --settings, so a caller with a brief cannot pass another. The brief is
# kept in ~/.local/state/agents/briefs/<session id>.md on the host the session
# runs on, and the hook delivers it again after each compaction and /clear,
# since a summary keeps only its own version of the brief; a SessionEnd hook
# deletes it, except at /clear. A session with a brief always gets a
# --session-id to name its brief by, unless it resumes one this cannot name
# (--continue, --fork-session, --resume alone), whose brief is spawn-<uuid>.md.
# Either way the transcript never records a brief as Tyler's own words. A
# worker compacts at a 300,000-token window instead of the shared
# autoCompactWindow in .claude/settings.json, since every request re-reads the
# whole context; a lead keeps the shared one. A lead is a session whose --name
# is Big Boss, starts with Bossman, or names a lead in ~/Code/agents/leads.json
# as `leads is-lead` reads it. The window rides in spawn-session's --settings
# as CLAUDE_CODE_AUTO_COMPACT_WINDOW in its env, because the status line reads
# that variable and never sees --settings itself. A caller's own --settings
# without a brief replaces it, leaving the shared one. Claude is the shell's
# own command there: run from a wrapper, it would keep no transcript. Before a session starts on this Mac,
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
# and folder in ~/.local/state/agents/spawned-sessions.jsonl. --host opens
# the tab on another Rex host, a label from `rex hosts` or an address, where
# <folder> is a path on that host; the id is then `block:...@host`, and a brief
# goes there first. --workspace starts the session in its own cw workspace of
# the repo at <folder>, named after the session's --name, which it needs. A new
# session always gets a workspace of its own, which `cw new --session` records
# as its owner, in a numbered folder when an earlier session's workspace has that
# name, so it never inherits another session's unlanded work. A --resume <id>
# gets that session's workspace back, made again in the same folder if it was
# removed, so the session finds its transcript there; --continue and a --resume
# without an id name no session, so --workspace refuses them. On another host the
# command typed there asks cw for the folder first. These options may come anywhere among Claude's
# options, and Claude never sees them.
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
workspace=
claude_options=()
while (( $# > 0 )); do
  option=$1
  case $option in
    --rex-session=* | --lead=* | --host=*) value=${option#*=}; option=${option%%=*}; shift ;;
    --rex-session | --lead | --host) value=${2:-}; shift "$(( $# > 1 ? 2 : 1 ))" ;;
    --workspace) workspace=1; shift; continue ;;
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

fresh=1
session_id=
session_name=
resumed=
unnamed_resume=
caller_settings=
previous=
for option in "$@"; do
  case $option in
    --resume=*) fresh=; resumed=${option#--resume=} ;;
    --resume | -r) fresh= ;;
    --continue | -c | --fork-session) fresh=; unnamed_resume=$option ;;
    --session-id=*) session_id=${option#--session-id=} ;;
    --name=*) session_name=${option#--name=} ;;
    --settings | --settings=*) caller_settings=1 ;;
    *)
      case $previous in
        --session-id) session_id=$option ;;
        --name | -n) session_name=$option ;;
        --resume | -r) [[ "$option" == -* ]] || resumed=$option ;;
        *) ;;
      esac
      ;;
  esac
  previous=$option
done
if [[ -n "$brief" && -n "$caller_settings" ]]; then
  echo "spawn-session: a brief is delivered through spawn-session's own --settings, and Claude honors only one; pass the brief or --settings, not both" >&2
  exit 1
fi
settings='{}'
if [[ -z "$caller_settings" ]]; then
  lead_check=0
  case $session_name in
    "Big Boss" | Bossman*) ;;
    *) "$HOME/.local/share/agents/current/bossman/bin/leads" is-lead "$session_name" || lead_check=$? ;;
  esac
  case $lead_check in
    0) ;;
    1) settings='{"env":{"CLAUDE_CODE_AUTO_COMPACT_WINDOW":"300000"}}' ;;
    *) echo "spawn-session: leads is-lead exited $lead_check, so whether this session is a lead or a worker is unknown" >&2; exit 1 ;;
  esac
fi
if [[ -n "$fresh" && -z "$session_id" && ( -n "$spawner" || -n "$workspace" || -n "$brief" ) ]]; then
  session_id=$(uuidgen | tr '[:upper:]' '[:lower:]')
  set -- "$@" --session-id "$session_id"
fi
if [[ -n "$workspace" ]]; then
  if [[ -z "$session_name" ]]; then
    echo "spawn-session: --workspace names the workspace after the session, so it needs --name" >&2
    exit 1
  fi
  if [[ -n "$unnamed_resume" || ( -z "$fresh" && -z "$resumed" ) ]]; then
    echo "spawn-session: --workspace finds a resumed session's workspace by its id, so it needs --resume <session id>, not ${unnamed_resume:---resume alone}" >&2
    exit 1
  fi
  owner=$resumed
  [[ -z "$fresh" ]] || owner=$session_id
  [[ -n "$host" ]] || folder=$(cw -C "$folder" new "$session_name" --session "$owner")
fi
# ~/Code/agents/lib/leads.py gives a session to the lead that spawned it when no lead claims it by name or folder.
if [[ -n "$fresh" && -n "$spawner" ]]; then
  spawns="$HOME/.local/state/agents/spawned-sessions.jsonl"
  jq -cn --arg session "$session_id" --arg name "$spawner" --arg cwd "$caller_cwd" \
    '{session: $session, spawner: ({name: $name} + (if $cwd == "" then {} else {cwd: $cwd} end))}' >>"$spawns"
fi

host_brief=
if [[ -n "$brief" ]]; then
  brief_name=$session_id
  [[ -n "$fresh" ]] || brief_name=$resumed
  [[ -z "$unnamed_resume" && -n "$brief_name" ]] || brief_name=spawn-$(uuidgen | tr '[:upper:]' '[:lower:]')
  if [[ -n "$host" ]]; then
    rex=$(rex-path) || { echo "spawn-session: --host needs Rex" >&2; exit 1; }
    # Inside a Rex terminal, REX_SESSION or REX_BLOCK names its own session, and Rex finds no block in any other.
    (unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp "$brief" ":$brief_name.md")
    # rex cp makes no folders, so the command typed there moves the brief into place.
    host_brief="mkdir -p ~/.local/state/agents/briefs && mv ~/$brief_name.md ~/.local/state/agents/briefs/ && "
  else
    mkdir -p "$HOME/.local/state/agents/briefs"
    cp "$brief" "$HOME/.local/state/agents/briefs/$brief_name.md"
  fi
  kept="\"\$HOME\"/.local/state/agents/briefs/$brief_name.md"
  first_start="resume|fork"
  [[ -z "$fresh" ]] || first_start=startup
  settings=$(jq -c --arg matcher "$first_start|compact|clear" \
    --arg deliver "[ -f $kept ] || exit 0; cat $kept >&2; exit 2" \
    --arg forget "jq -e '.reason == \"clear\"' >/dev/null || rm -f $kept" \
    '. + {hooks: {
      SessionStart: [{matcher: $matcher, hooks: [{type: "command", command: $deliver, asyncRewake: true}]}],
      SessionEnd: [{hooks: [{type: "command", command: $forget}]}]
    }}' <<<"$settings")
fi
[[ "$settings" == '{}' ]] || set -- "$@" --settings "$settings"

[[ -n "$host" ]] || claude-offers-seen || true

command_line=claude
for option in "$@"; do
  printf -v command_line '%s %q' "$command_line" "$option"
done
if [[ -n "$workspace" && -n "$host" ]]; then
  printf -v command_line "workspace=\$(cw -C %q new %q --session %q) && cd -- \"\$workspace\" && %s" "$folder" "$session_name" "$owner" "$command_line"
fi
command_line=$host_brief$command_line

if rex-path >/dev/null 2>&1; then
  label=$session_name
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
