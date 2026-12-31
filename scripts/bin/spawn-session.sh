#!/bin/bash
# Usage: spawn-session <folder> [brief-file] [--harness claude|codex] [--rex-session <label>] [--lead <name>] [--host <host>] [--workspace] [agent options...]
# Starts a peer session in <folder>, typed into a shell, and prints the id
# of the terminal it runs in. Without a brief file (no second argument, or one
# starting with "-"), the session starts idle, ready for a cross-session message.
# A Claude brief is kept in ~/.local/state/agents/briefs/<session id>.md on the
# host the session runs on, where .claude/hooks/brief.sh, a SessionStart and
# SessionEnd hook every Claude session runs, wakes the session with it at each
# start, resume, compaction and /clear, and deletes it when the session ends.
# So a session with a brief needs an id: a new one gets a --session-id, and a
# resumed one needs --resume <session id>. Either way the transcript never
# records a brief as Tyler's own words. A lead's spawn record says
# "worker": true when the session it starts is a worker, one whose --name is
# not Big Boss, a Bossman's or a lead's in ~/Code/agents/leads.json as
# `leads is-lead` reads it, and the claude function in .zshrc gives a session
# started or resumed under that id a 300,000-token compaction window instead
# of the shared autoCompactWindow, since every request re-reads the whole
# context, or 550,000 when leads.json lists its name under "phone". A session
# leads.json names as a lead keeps the shared window. A new worker so recorded also gets --permission-mode auto, unless its
# options already set a permission mode, so a classifier reviews its risky
# actions, and Claude Code brings it back in auto mode when it is resumed.
# Claude is the shell's own command there: run from a wrapper, it
# would keep no transcript. A session under such a lead's name, or one the lead
# registry binds to a lead, has that lead's powers, such as approving installs,
# so spawn-session starts or resumes one only for Tyler, a lead, or a session
# Tyler started himself, as `leads actor` reports the caller; a worker, or a
# caller it cannot identify, is refused before anything starts. That covers a
# lead's name given with --name, in either harness, and a session resumed by
# id, whose own name and binding `leads identity` reads on the host it runs on,
# even when it isn't running. A --continue, or a --resume without an id, names
# no session to check, so it counts as a lead's. Before a session starts on this Mac,
# claude-offers-seen marks Claude Code's unasked setting offers as answered, so
# no Enter typed into the session can accept one.
# Before anything starts, it refuses a folder where Claude Code would stop at
# its trust prompt ("Is this a project you created or one you trust?"), since
# nobody watches a spawned tab: a session waiting there writes no transcript and
# takes no messages. Claude Code asks unless ~/.claude.json, on the host the
# session runs on, records projects["<folder>"].hasTrustDialogAccepted for the
# folder or a folder above it. Inside a git repository only folders up to the
# repository's root count, so trusting ~/Code doesn't cover a repository in it;
# for a worktree the main checkout's root counts too. It always asks in the
# home folder, whose answer holds for one session only. With --workspace the
# folder checked is the main checkout's root, since the workspace cw makes is a
# worktree of it. On another host Rex copies that host's ~/.claude.json here to
# read and finds the repository's root there, and <folder> must be a full path.
# The refusal says on stderr what to do instead. spawn-session never writes
# trust or answers the prompt: whether to trust a folder is Tyler's decision.
# A new session needs a --name for its role or task, and is refused without one.
# A resumed session keeps the name it has, so it needs none.
# With Rex installed, the terminal is a new tab from rex-tab, labeled with the
# session's --name, or a resumed one's folder when it is given none, and the id is its block. The tab
# opens in the Rex session that --rex-session names, Workers by default.
# Only Workers is created when missing. A tab in Workers carries its lead's name in front, as in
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
# A new Claude worker needs --model, since without one it runs on Sonnet, which is only for steps already decided. A
# Claude session that is already running on its host is not resumed, since both copies would write one transcript;
# --fork-session still copies it.
# --effort LEVEL sets a session's reasoning effort. Claude takes low, medium,
# high, xhigh or max and gets its own --effort. Codex also takes ultra: once the
# tab has attached, codex-send --effort moves the thread to that level, new or
# resumed with its context kept, before any brief is sent, since attaching resets
# an earlier setting. Any other level is refused before anything starts.
# Otherwise it is a new tab from ghostty-tab, and the id is the tab's. While
# Screen Time has Ghostty locked out, or that is not yet known, the session
# starts with `claude --bg` instead, this prints "background <id>", and
# session-guard opens its tab once the lockout lifts.
# Codex creates an idle native thread, attaches its TUI, waits until the thread reports that frontend, applies its effort, and receives a tool-originated brief; its saved brief returns
# as SessionStart context on resume and compaction, without another model wake. Every Codex brief ends with a line on how a
# background job that outlasts the turn can wake the session. A new Codex session's spawn record
# names the session that started it by id and harness, as `leads actor` finds it from any harness, because the lead
# registry trusts a Codex session's starter only within its own harness. A --name given with --resume renames the thread,
# since a session moved here from Claude has none. Like a Claude one, it says whether the
# session is a worker, and a person who starts one without --lead leaves no record. A person's --lead names the lead
# the way the registry matches lead names, as a Claude session's name, so that starter has the harness claude and no id.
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
harness=claude
claude_options=()
while (( $# > 0 )); do
  option=$1
  case $option in
    --rex-session=* | --lead=* | --host=* | --harness=*) value=${option#*=}; option=${option%%=*}; shift ;;
    --rex-session | --lead | --host | --harness) value=${2:-}; shift "$(( $# > 1 ? 2 : 1 ))" ;;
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
    --harness) harness=$value ;;
    *) echo "spawn-session: $option has no handling" >&2; exit 1 ;;
  esac
done

require_name() {
  [[ -z "$1" ]] || return 0
  echo 'spawn-session: a new session needs --name, named for its role or task, such as --name "Conway trailer"' >&2
  return 1
}

classify_worker() {
  local lead_check=0
  case $1 in
    "Big Boss" | Bossman*) ;;
    *) "$HOME/.local/share/agents/current/bossman/bin/leads" is-lead "$1" || lead_check=$? ;;
  esac
  case $lead_check in
    0) worker=false ;;
    1) worker=true ;;
    *) echo "spawn-session: leads is-lead exited $lead_check, so whether this session is a lead or a worker is unknown" >&2; return 1 ;;
  esac
}

keep_off_phone() {
  local phone_check=0 settings='{}' option
  phone_options=()
  while (( $# > 0 )); do
    option=$1
    shift
    case $option in
      --settings=*) settings=${option#--settings=} ;;
      --settings) settings=${1:?--settings takes a file or JSON}; shift ;;
      *) phone_options+=("$option") ;;
    esac
  done
  "$HOME/.local/share/agents/current/bossman/bin/leads" on-phone "$session_name" || phone_check=$?
  case $phone_check in
    0) [[ "$settings" == '{}' ]] || phone_options+=(--settings "$settings"); return ;;
    1) ;;
    *) echo "spawn-session: leads on-phone exited $phone_check, so whether Tyler's phone should list this session is unknown" >&2; return 1 ;;
  esac
  [[ "$settings" == \{* ]] || settings=$(<"$settings")
  settings=$(jq -c '{remoteControlAtStartup: false} + .' <<<"$settings")
  phone_options+=(--settings "$settings")
}

host_leads=("$HOME/.local/share/agents/current/bossman/bin/leads")
[[ -z "$host" ]] || host_leads=("$HOME/.local/share/agents/current/bossman/bin/on-host" "$host" leads)

refuse_ended() {
  local ended="$HOME/.local/share/agents/current/ended/$1"
  [[ -f "$ended" ]] || return 0
  echo "spawn-session: not resumed. $(<"$ended")" >&2
  exit 1
}

read_identity() {
  identity=$("${host_leads[@]}" identity "$1" --harness "$2") || identity=
}

refuse_running() {
  [[ -n "$identity" ]] && jq -e '.running == true' <<<"$identity" >/dev/null || return 0
  echo "spawn-session: not resumed. Session $1 is already running $where, and two copies would write one transcript. Send it a message instead, or end it first." >&2
  exit 1
}

classify_resumed() {
  local name=""
  if [[ -z "$identity" ]]; then
    lead_reason="leads could not read session $1, so it may be a lead's"
    return
  fi
  if jq -e '.registeredLead != null' <<<"$identity" >/dev/null; then
    lead_reason="session $1 is a lead's"
    return
  fi
  name=$(jq -r '.name' <<<"$identity")
  classify_worker "$name"
  [[ "$worker" == true ]] || lead_reason="session $1 is a lead's"
}

require_lead_starter() {
  jq -e '.actorKind == "human" or (.actorKind == "agent" and ((.registeredLead // "") != "" or .worker != true))' <<<"$2" >/dev/null && return
  echo "spawn-session: $1, and a lead's session carries that lead's powers, such as approving installs, so only Tyler, a lead or a session Tyler started may start or resume one; this caller is a worker or could not be identified" >&2
  return 1
}

check_effort() {
  local level=$1 allowed
  shift
  for allowed in "$@"; do
    [[ "$level" != "$allowed" ]] || return 0
  done
  echo "spawn-session: --effort takes one of $*, not $level" >&2
  return 1
}

background_job_line="For a noninteractive job expected to outlast this turn, use \`codex-job check heavy ./check\`. Replace check with a short label and heavy ./check with the command, keeping heavy where required. Run ci-wait on its own. Continue independent work. Once only the notice remains, end the turn with the log path instead of polling. On wake, verify the attempt, the exit file beside output.log, the log and the actual result. After verification, discard only reproducible successful output you no longer need. Retry only a missing notice with \`codex-job --notify ATTEMPT\`. For jobs without a reliable notice, keep one waiter."

open_rex_tab() {
  local spawned=$1 option=$2 error result=0 retry="Retry the original command in Workers"
  local limit="limit reached: the session already has its maximum of 64 windows; close one before opening another (status=409 code=conflict)"
  error=$(rex-tab ${host:+-S "$host"} ${spawned:+--spawned "$spawned"} "$folder" "$command_line" "$label" "$rex_session" 2>&1 >&3) || result=$?
  [[ -z "$error" ]] || printf '%s\n' "$error" >&2
  if [[ "$result" != 0 && "$rex_session" == Workers && "$error" == *"$limit" ]]; then
    [[ -z "$option" ]] || retry+=" with $option $spawned"
    echo "spawn-session: Workers on ${host:-this Mac} is full. Keep Projects for conversations Tyler needs to open." >&2
    echo "Review your own finished workers. If none can close, ask Bossman to coordinate with the other owners. $retry once a slot opens." >&2
  fi
  return "$result"
} 3>&1

spawn_codex() {
  local name="" new_name="" resumed="" model="" effort="" option="" value="" created="" session_id="" block="" label="" caller="" spawner="" worker="" lead_reason=""
  local retry_option=""
  local runtime="$HOME/.local/share/agents/current/bossman/bin/codex-send"
  local on_host="$HOME/.local/share/agents/current/bossman/bin/on-host"
  local -a provider=("$runtime")
  [[ -z "$host" ]] || provider=("$on_host" "$host" codex-send)
  if [[ -n "$host" && "$folder" != /* ]]; then
    echo "spawn-session: --host needs the folder's full path on $host" >&2
    return 1
  fi
  if [[ -n "$workspace" ]]; then
    echo "spawn-session: Codex uses the requested folder; --workspace is not supported for this harness" >&2
    return 1
  fi
  set -- ${claude_options[@]+"${claude_options[@]}"}
  while (( $# > 0 )); do
    option=$1
    case $option in
      --name=* | --resume=* | --model=* | --effort=*) value=${option#*=}; option=${option%%=*}; shift ;;
      --name | -n | --resume | -r | --model | -m | --effort) value=${2:-}; shift "$(( $# > 1 ? 2 : 1 ))" ;;
      *) echo "spawn-session: unsupported Codex option $option" >&2; return 1 ;;
    esac
    [[ -n "$value" && "$value" != -* ]] || { echo "spawn-session: $option needs a value" >&2; return 1; }
    case $option in
      --name | -n) name=$value ;;
      --resume | -r) resumed=$value ;;
      --model | -m) model=$value ;;
      --effort) effort=$value ;;
      *) echo "spawn-session: unhandled Codex option $option" >&2; return 1 ;;
    esac
  done
  if [[ -n "$effort" ]]; then
    check_effort "$effort" low medium high xhigh ultra max
  fi
  [[ -n "$resumed" ]] || require_name "$name"
  new_name=$name
  name=${name:-${folder##*/}}
  if [[ -z "$resumed" ]]; then
    caller=$("$HOME/.local/share/agents/current/bossman/bin/leads" actor) || return
    classify_worker "$name"
    if [[ "$worker" == false ]]; then
      require_lead_starter "$name is a lead's name" "$caller"
    fi
    spawner=$(jq -c --arg lead "$lead" '
      if .actorKind == "agent" then {sessionId, harness, name: (if $lead == "" then .name // "" else $lead end), cwd: (.cwd // "")}
      elif $lead == "" then null
      else {name: $lead, harness: "claude"} end' <<<"$caller") || return
    local create=--create
    if [[ "$worker" == true ]] && jq -e '.actorKind == "agent"' <<<"$caller" >/dev/null; then
      create=--create-worker
    fi
    created=$("${provider[@]}" "$create" "$folder" "$name" ${model:+"$model"}) || return
    retry_option=--resume
    session_id=$(jq -er '.threadId' <<<"$created") || return
    if [[ "$spawner" != null ]]; then
      mkdir -p "$HOME/.local/state/agents"
      jq -cn --arg session "$session_id" --argjson worker "$worker" --argjson spawner "$spawner" \
        '{session: $session, worker: $worker, spawner: $spawner}' >>"$HOME/.local/state/agents/spawned-sessions.jsonl"
    fi
  else
    refuse_ended "$resumed"
    read_identity "$resumed" codex
    classify_resumed "$resumed"
    if [[ -n "$new_name" ]]; then
      classify_worker "$new_name"
      [[ "$worker" == true ]] || lead_reason="$new_name is a lead's name"
    fi
    if [[ -n "$lead_reason" ]]; then
      caller=$("$HOME/.local/share/agents/current/bossman/bin/leads" actor) || return
      require_lead_starter "$lead_reason" "$caller"
    fi
    session_id=$resumed
    [[ -z "$new_name" ]] || "${provider[@]}" --name "$session_id" "$new_name" >&2 || return
  fi
  printf -v command_line 'codex resume %q' "$session_id"
  [[ -z "$model" ]] || printf -v command_line '%s --model %q' "$command_line" "$model"
  label=$name
  if [[ -n "$lead" && "$lead" != Bossman* ]]; then
    label="$lead › $name"
  fi
  block=$(set -e; open_rex_tab "$session_id" "$retry_option")
  echo "spawn-session: Codex session $session_id" >&2
  echo "$block"
  if [[ -n "$brief" || -n "$effort" ]]; then
    local attempts=0
    until "${provider[@]}" --client "$session_id" >/dev/null 2>&1; do
      (( ++attempts < 60 )) || { echo "spawn-session: the Codex tab never attached to thread $session_id, so its effort and brief were not sent" >&2; return 1; }
      sleep 1
    done
  fi
  [[ -z "$effort" ]] || "${provider[@]}" --effort "$session_id" "$effort" >&2 || return
  if [[ -n "$brief" ]]; then
    local saved="$HOME/.local/state/agents/briefs/$session_id.md"
    mkdir -p "${saved%/*}"
    printf '%s\n\n%s\n' "$(<"$brief")" "$background_job_line" >"$saved"
    if [[ -n "$host" ]]; then
      local rex
      rex=$(rex-path) || return
      (unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp "$saved" ":.local/state/agents/briefs/$session_id.md") || return
      printf -v saved '%s/.local/state/agents/briefs/%s.md' '~' "$session_id"
    fi
    local delivery
    delivery=$(uuidgen) || return
    "${provider[@]}" --event-file "$session_id" "spawn-brief/$session_id/$delivery" "$saved" >&2
  fi
}

case $harness in
  codex) spawn_codex; exit ;;
  claude) ;;
  *) echo "spawn-session: unsupported harness $harness" >&2; exit 1 ;;
esac

if [[ -z "$host" && ! -d "$folder" ]]; then
  echo "spawn-session: no folder $folder" >&2
  exit 1
fi

if [[ -n "$host" ]]; then
  rex=$(rex-path) || { echo "spawn-session: --host needs Rex" >&2; exit 1; }
  if [[ "$folder" != /* ]]; then
    echo "spawn-session: --host needs the folder's full path on $host, such as /Users/tyler/Code/cw, not $folder" >&2
    exit 1
  fi
  where="on $host"
  start_folder=${folder%/}
  account=$(unset REX_SESSION REX_BLOCK; "$rex" -S "$host" whoami --json | jq -er .account) ||
    { echo "spawn-session: Rex could not tell who runs $host, so whether Claude Code there trusts $folder is unknown" >&2; exit 1; }
  # Rex tells a host's account but not its home folder, which a Mac keeps in /Users.
  home_folder=/Users/$account
else
  where="on this Mac"
  start_folder=$(cd "$folder" && pwd -P)
  home_folder=$(cd "$HOME" && pwd -P)
fi
if [[ -z "$workspace" && "$start_folder" == "$home_folder" ]]; then
  echo "spawn-session: $folder is the home folder $where, where Claude Code asks whether to trust the folder at every start, since its answer there holds for one session only. The new session would wait on that prompt unseen, writing no transcript and taking no messages. Start it in a project folder instead, such as one in ~/Code." >&2
  exit 1
fi
read_git_entry() {
  local copy said
  entry=
  if [[ -z "$host" ]]; then
    if [[ -d "$1/.git" ]]; then
      entry=folder
    elif [[ -f "$1/.git" ]]; then
      entry=$(<"$1/.git")
    fi
    return
  fi
  copy=$(mktemp)
  if said=$(unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp ":${1%/}/.git" "$copy" 2>&1); then
    entry=$(<"$copy")
  elif [[ "$said" == *"is a directory"* ]]; then
    entry=folder
  fi
  rm -f "$copy"
  if [[ -z "$entry" && "$said" != *"not found"* ]]; then
    echo "spawn-session: Rex could not tell whether $1 $where is a git repository, so whether Claude Code there trusts $folder is unknown: $said" >&2
    exit 1
  fi
}
trusting_folders=()
main_checkout=
checkout=$start_folder
while :; do
  trusting_folders+=("$checkout")
  read_git_entry "$checkout"
  if [[ "$entry" == "gitdir: "*/.git/worktrees/* ]]; then
    main_checkout=${entry#gitdir: }
    main_checkout=${main_checkout%/.git/worktrees/*}
    trusting_folders+=("$main_checkout")
  fi
  [[ -z "$entry" && "$checkout" != / ]] || break
  checkout=${checkout%/*}
  checkout=${checkout:-/}
done
if [[ -n "$workspace" ]]; then
  [[ -n "$entry" ]] || checkout=$start_folder
  trusting_folders=("${main_checkout:-$checkout}")
  described_folder="${trusting_folders[0]}, the repository cw makes the session's workspace from"
elif [[ -n "$main_checkout" ]]; then
  described_folder="$start_folder or its main checkout, $main_checkout"
elif [[ -z "$entry" ]]; then
  described_folder="$start_folder or any folder above it"
elif [[ "$checkout" == "$start_folder" ]]; then
  described_folder=$start_folder
else
  described_folder="$start_folder or any folder above it in its git repository, $checkout"
fi
claude_config=${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json
config_name=$claude_config
if [[ -n "$host" ]]; then
  config_name="$host's ~/.claude.json"
  claude_config=$(mktemp)
  if ! (unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp :.claude.json "$claude_config"); then
    rm -f "$claude_config"
    echo "spawn-session: Rex could not copy $config_name here, so whether Claude Code there trusts $folder is unknown" >&2
    exit 1
  fi
fi
trust_check=0
jq -e '.projects as $projects | any($ARGS.positional[]; $projects[.].hasTrustDialogAccepted == true)' \
  "$claude_config" --args "${trusting_folders[@]}" >/dev/null || trust_check=$?
[[ -z "$host" ]] || rm -f "$claude_config"
case $trust_check in
  0) ;;
  1)
    echo "spawn-session: Claude Code $where has not trusted $described_folder, so the new session would wait on its prompt asking whether to trust the folder, unseen, writing no transcript and taking no messages. Trust in a folder above a git repository, such as ~/Code, doesn't reach into it. Start it in a folder Claude Code trusts, or ask Tyler to start Claude Code there once and answer the prompt: whether to trust a folder is Tyler's decision." >&2
    exit 1
    ;;
  *)
    echo "spawn-session: jq could not read $config_name (exit $trust_check), so whether Claude Code $where trusts $folder is unknown" >&2
    exit 1
    ;;
esac
caller_name=
caller_cwd=
caller_id=
caller_record="$HOME/.claude/sessions/${CLAUDE_PID:-}.json"
if [[ -n "${CLAUDE_PID:-}" && -r "$caller_record" ]]; then
  caller_name=$(jq -r '.name // ""' "$caller_record")
  caller_cwd=$(jq -r '.cwd // ""' "$caller_record")
  caller_id=$(jq -r '.sessionId // ""' "$caller_record")
fi
spawner=${lead:-$caller_name}
[[ "$spawner" == "$caller_name" ]] || caller_id=
if [[ -z "$named_lead" && -z "$named_rex_session" && "$caller_name" != Bossman* ]]; then
  lead=$caller_name
fi
# Bash 3.2 calls an empty array unbound under set -u.
set -- ${claude_options[@]+"${claude_options[@]}"}

fresh=1
retry_option=
session_id=
session_name=
resumed=
unnamed_resume=
model=
permission_mode=
previous=
for option in "$@"; do
  case $option in
    --resume=*) fresh=; resumed=${option#--resume=} ;;
    --resume | -r) fresh= ;;
    --continue | -c | --fork-session) fresh=; unnamed_resume=$option ;;
    --session-id=*) session_id=${option#--session-id=} ;;
    --name=*) session_name=${option#--name=} ;;
    --effort=*) check_effort "${option#--effort=}" low medium high xhigh max ;;
    --model=*) model=${option#--model=} ;;
    --permission-mode | --permission-mode=* | --dangerously-skip-permissions) permission_mode=$option ;;
    *)
      case $previous in
        --session-id) session_id=$option ;;
        --name | -n) [[ "$option" == -* ]] || session_name=$option ;;
        --effort) check_effort "$option" low medium high xhigh max ;;
        --model) [[ "$option" == -* ]] || model=$option ;;
        --resume | -r) [[ "$option" == -* ]] || resumed=$option ;;
        *) ;;
      esac
      ;;
  esac
  previous=$option
done
if [[ -n "$brief" && ( -n "$unnamed_resume" || ( -z "$fresh" && -z "$resumed" ) ) ]]; then
  echo "spawn-session: a brief is kept under its session's id, so it needs a new session or --resume <session id>, not ${unnamed_resume:---resume alone}" >&2
  exit 1
fi
[[ -z "$fresh" ]] || require_name "$session_name"
worker=true
if [[ -n "$session_name" ]]; then
  classify_worker "$session_name"
fi
if [[ -n "$fresh" && "$worker" == true && -z "$model" ]]; then
  echo "spawn-session: a new Claude worker needs --model, such as --model opus. Without one it runs on Sonnet, which is only for steps already decided." >&2
  exit 1
fi
[[ -z "$resumed" ]] || refuse_ended "$resumed"
lead_reason=
if [[ -n "$resumed" ]]; then
  read_identity "$resumed" claude
  [[ -n "$unnamed_resume" ]] || refuse_running "$resumed"
fi
if [[ "$worker" == false ]]; then
  lead_reason="$session_name is a lead's name"
elif [[ -n "$resumed" ]]; then
  classify_resumed "$resumed"
elif [[ -z "$fresh" ]]; then
  lead_reason="${unnamed_resume:---resume alone} names no session, so it may be a lead's"
fi
if [[ -n "$lead_reason" ]]; then
  caller=$("$HOME/.local/share/agents/current/bossman/bin/leads" actor) || exit 1
  require_lead_starter "$lead_reason" "$caller"
fi
if [[ -n "$fresh" && -z "$session_id" && ( -n "$spawner" || -n "$workspace" || -n "$brief" ) ]]; then
  retry_option=--session-id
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
  if [[ "$worker" == true ]]; then
    keep_off_phone "$@"
    set -- "${phone_options[@]}"
  fi
  spawns="$HOME/.local/state/agents/spawned-sessions.jsonl"
  jq -cn --arg session "$session_id" --argjson worker "$worker" --arg name "$spawner" --arg cwd "$caller_cwd" --arg id "$caller_id" \
    '{session: $session} + (if $worker then {worker: true} else {} end)
      + {spawner: ((if $id == "" then {} else {sessionId: $id, harness: "claude"} end) + {name: $name} + (if $cwd == "" then {} else {cwd: $cwd} end))}' >>"$spawns"
  if [[ "$worker" == true && -z "$permission_mode" ]]; then
    set -- "$@" --permission-mode auto
  fi
fi

host_brief=
if [[ -n "$brief" ]]; then
  brief_name=$session_id
  [[ -n "$fresh" ]] || brief_name=$resumed
  if [[ -n "$host" ]]; then
    # Inside a Rex terminal, REX_SESSION or REX_BLOCK names its own session, and Rex finds no block in any other.
    (unset REX_SESSION REX_BLOCK; "$rex" -S "$host" cp "$brief" ":$brief_name.md")
    # rex cp makes no folders, so the command typed there moves the brief into place.
    host_brief="mkdir -p ~/.local/state/agents/briefs && mv ~/$brief_name.md ~/.local/state/agents/briefs/ && "
  else
    mkdir -p "$HOME/.local/state/agents/briefs"
    cp "$brief" "$HOME/.local/state/agents/briefs/$brief_name.md"
  fi
fi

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
  if [[ -n "$lead" && "$lead" != Bossman* ]]; then
    folder_path=${folder%/}
    [[ -n "$host" ]] || folder_path=$(cd "$folder" && pwd)
    label="$lead › ${label:-${folder_path##*/}}"
  fi
  spawned=${session_id:-$resumed}
  [[ -z "$unnamed_resume" ]] || spawned=
  open_rex_tab "$spawned" "$retry_option"
  exit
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
