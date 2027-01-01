# shellcheck shell=bash
# Sourced by heavy-guard.sh for a command that may install, remove or add a tool or dependency, or break one of the
# command rules below, and by manifest-guard.sh for an edit of a dependency manifest, so a hook parses this only then.
# A worker, a session a lead started (spawn-session's record, or a Codex, Grok or claude -p session a lead or worker
# started), installs, removes or downloads a tool on the Mac, adds a project dependency or edits a Brewfile only with
# its lead's approval, which approve-install grants for an hour; another verified lead may approve a project dependency. Every session is denied git commit --no-verify,
# overriding the git identity, changing diff.external, killing gpg-agent, quitting Google Chrome, sfltool dumpbtm (an
# admin-password dialog in front of Tyler) and gh run list with a short commit SHA (an empty list that looks like no
# runs), git stash, reset --hard, checkout --, git diff piped into git apply -R and the like (they erase uncommitted edits another session may own), codex queue and a plain codex-send, which agent-send replaces, and rex moving a tab to the session Review or creating it, which review-tab does in order; a worker on the agent Mac is also denied turning sound output on. shfmt parses the command and
# command-rules.jq reads its syntax tree.

command_rules_folder=${BASH_SOURCE[0]%/*}
command_rules_state=$HOME/.local/state/agents

# Sets lead_names to the leads in leads.json, whose top-level keys are the only objects it holds at that depth.
read_leads() {
  local text='' key='"([^"]+)"[[:space:]]*:[[:space:]]*[{]'
  lead_names=()
  if [[ -r $HOME/.local/share/agents/current/leads.json ]]; then
    IFS= read -r -d '' text <"$HOME/.local/share/agents/current/leads.json" || :
  fi
  while [[ $text =~ $key ]]; do
    lead_names+=("${BASH_REMATCH[1]}")
    text=${text#*"${BASH_REMATCH[0]}"}
  done
}

is_lead() {
  local lead
  for lead in "${lead_names[@]}"; do
    [[ $1 == "$lead" ]] && return 0
  done
  return 1
}

# Mirrors lib/leads.py's lead_named in the agents repo: a lead's own name, with a restart number or a Mac's name after
# it, names that lead. Sets named_lead to that lead, or empty.
lead_named() {
  local name=$1 numbered='^(.+) [0-9]+$' on_mac='^(.+) (Air|Pro)$' base
  named_lead=''
  [[ $name =~ $numbered ]] && name=${BASH_REMATCH[1]}
  if is_lead "$name"; then
    named_lead=$name
  elif [[ $name =~ $on_mac ]]; then
    base=${BASH_REMATCH[1]}
    is_lead "$base" && named_lead=$base
  fi
  return 0
}

# Sets found_name and found_cwd to the name and folder of the live Claude session ID, or empty.
session_name() {
  local record line name_field='"name":"(([^"\\]|\\.)*)"' cwd_field='"cwd":"(([^"\\]|\\.)*)"'
  found_name='' found_cwd='' found_harness='' found_parent='' found_starter='' found_starter_harness='' found_owner='' found_role='' found_known='' found_worker='' found_session='' found_manager='' found_manager_session='' found_manager_harness='' found_management_only=''
  for record in "$HOME"/.claude/sessions/*.json; do
    [[ -z ${2:-} && ( -z ${3:-} || ${3:-} == claude ) ]] || break
    [[ -f $record ]] || continue
    IFS= read -r line <"$record" || [[ -n $line ]] || continue
    [[ $line == *"\"sessionId\":\"$1\""* ]] || continue
    found_known=1 found_harness=claude
    found_session=$1
    if [[ $line =~ $name_field ]]; then
      found_name=${BASH_REMATCH[1]}
    fi
    if [[ $line =~ $cwd_field ]]; then
      found_cwd=${BASH_REMATCH[1]}
    fi
    return 0
  done
  local resolver=$HOME/.local/share/agents/current/bossman/bin/leads native_fields field value resolver_args=(resolve "$1")
  [[ -x $resolver ]] || return 0
  [[ -z ${2:-} ]] || resolver_args=(resolve-hook "$1" "$2")
  if [[ -z ${2:-} && -n ${3:-} ]]; then
    resolver_args+=(--harness "$3")
  fi
  native_fields=$("$resolver" "${resolver_args[@]}" | jq -er --arg id "$1" --arg turn "${2:-}" --arg harness "${3:-}" '
    def supported_harness: IN("claude", "codex", "grok", "antigravity", "muse", "opencode");
    def manager_identity:
      .managingLead
      | if type != "object" then null
        elif (.sessionId | type == "string" and length > 0) and (.harness | supported_harness) and (.registeredLead | type == "string" and length > 0) then .
        else null end;
    select(type == "object" and (.harness | supported_harness) and (.sessionId | type == "string" and length > 0) and ($harness == "" or .harness == $harness) and ((.worker | type) == "boolean" or .worker == null) and ((.parentSessionId | type) == "string" or .parentSessionId == null) and (if $turn == "" then .sessionId == $id else .harness == "codex" and .hookScopeSessionId == $id and .hookTurnId == $turn end))
    | manager_identity as $manager
    | {session: .sessionId, name: .name, cwd: .cwd, harness: .harness, parent: .parentSessionId, starter: .starterSessionId, starterHarness: .starterHarness, owner: .owner, worker: (if .worker == true then true elif .worker == false then "" else "unknown" end), role: .registeredLead, manager: $manager.registeredLead, managerSession: $manager.sessionId, managerHarness: $manager.harness, managementOnly: (if .managementOnly == true then "true" else "" end)}
    | to_entries[] | [.key, (.value // "")] | @tsv') || return 0
  [[ -n $native_fields ]] || return 0
  found_known=1
  while IFS=$'\t' read -r field value; do
    case $field in
      session) found_session=$value ;;
      name) found_name=$value ;;
      cwd) found_cwd=$value ;;
      harness) found_harness=$value ;;
      parent) found_parent=$value ;;
      starter) found_starter=$value ;;
      starterHarness) found_starter_harness=$value ;;
      owner) found_owner=$value ;;
      worker) found_worker=$value ;;
      role) found_role=$value ;;
      manager) found_manager=$value ;;
      managerSession) found_manager_session=$value ;;
      managerHarness) found_manager_harness=$value ;;
      managementOnly) found_management_only=$value ;;
      *) deny_command "Native session resolution returned an unknown field: $field" ;;
    esac
  done <<<"$native_fields"
  if [[ -n $found_parent && $found_harness != claude ]]; then
    found_worker=true
  fi
}

# Sets found_spawner and found_spawner_cwd to the name and folder of the session that started ID with spawn-session,
# or empty.
spawner_of() {
  local spawns line fields field value session_field='"session"[[:space:]]*:[[:space:]]*"([^"\\]+)"'
  found_spawner='' found_spawner_cwd='' found_worker=''
  for spawns in "$command_rules_state/spawned-sessions.jsonl" "$command_rules_state"/bossman-deputies/*.spawns.jsonl; do
    [[ -f $spawns ]] || continue
    while IFS= read -r line || [[ -n $line ]]; do
      if [[ $line =~ $session_field && ${BASH_REMATCH[1]} == "$1" ]]; then
        fields=$(jq -r --arg id "$1" 'select(.session == $id) | {name:.spawner.name,cwd:.spawner.cwd,worker:.worker} | to_entries[] | [.key,(.value // "")] | @tsv' <<<"$line") || deny_command "The saved worker record for $1 cannot be read; restore it before installing."
        while IFS=$'\t' read -r field value; do
          case $field in
            name) found_spawner=$value ;;
            cwd) found_spawner_cwd=$value ;;
            worker) found_worker=$value ;;
            *) deny_command "Saved worker resolution returned an unknown field: $field" ;;
          esac
        done <<<"$fields"
      fi
    done <"$spawns"
  done
}

# Sets found_parent to the Claude session that started the Claude session ID as a child, such as a claude -p job, from
# the note Claude Code leaves in its parent's temporary folder, or empty.
parent_of() {
  local note
  found_parent=''
  [[ -n ${CLAUDE_CODE_CHILD_NOTES_DIR:-} ]] || return 0
  for note in "${CLAUDE_CODE_CHILD_NOTES_DIR%/*/*/*}"/*/*/started/"$1".*; do
    [[ -e $note ]] || continue
    note=${note%/started/*}
    found_parent=${note##*/}
    return
  done
}

# Sets worker_lead to the lead whose spawned worker is named NAME and works in CWD, started by SPAWNER from
# SPAWNER_CWD, as lib/leads.py's owner resolves it in the agents repo: the lead that claims the worker's name, else
# the spawner's lead by its own name or claim, else the lead that owns the nearest folder above the spawner's folder
# or the worker's, else the lead with no parent. Without leads.json it is the spawner.
lead_of_worker() {
  local leads=$HOME/.local/share/agents/current/leads.json
  worker_lead=$3
  [[ -f $leads ]] || return 0
  worker_lead=$(jq -r --arg name "$1" --arg cwd "$2" --arg spawner "$3" --arg spawner_cwd "$4" --arg home "$HOME" '
    . as $leads
    | def named($session):
        ($session | sub(" [0-9]+$"; "")) as $base
        | if $leads | has($base) then $base
          elif ($base | test(" (Air|Pro)$")) and ($leads | has($base | sub(" (Air|Pro)$"; ""))) then $base | sub(" (Air|Pro)$"; "")
          else null end;
      def claimed($session): first($leads | to_entries[] | select((.value.sessions // []) | index($session) != null) | .key) // null;
      def owner($folder):
        [$leads | to_entries[] | .key as $lead | (.value.owns // [])[] | sub("^~"; $home) as $owned
          | select($folder != "" and ($folder == $owned or ($folder | startswith($owned + "/")))) | {lead: $lead, size: ($owned | length)}]
        | if length == 0 then null else max_by(.size).lead end;
      claimed($name) // named($spawner) // claimed($spawner) // owner($spawner_cwd) // owner($cwd)
        // first($leads | to_entries[] | select(.value.parent == null) | .key) // $spawner' "$leads")
}

# Sets worker_lead to the lead the session ID works for, or empty when it is no worker; worker_target and
# worker_target_name to the worker that lead approves for (ID itself, or the worker that started ID); and
# worker_sessions to the sessions whose approvals count. STARTER is the Claude session whose shell started ID, read
# from the hook's environment.
find_worker() {
  local id=$1 starter=$2 depth parent saved_starter saved_starter_harness resolution_error native_owner='' native_worker='' native_manager_session='' native_manager_harness='' expected_harness=${4:-}
  worker_lead='' worker_target='' worker_target_name=''
  worker_sessions=() worker_harnesses=()
  if [[ -z $id ]]; then
    [[ ${5:-} != hook ]] || deny_command "The native hook has no exact session ID, so its install authority is unknown."
    return 0
  fi
  read_leads
  for ((depth = 0; depth < 6; depth++)); do
    if ((depth == 0)) && [[ ${5:-} == hook && ${4:-} == codex && -n ${3:-} ]]; then
      session_name "$id" "$3" codex
      [[ -n $found_session ]] || deny_command "The native hook's own session could not be verified from its exact turn; install authority is unknown."
      id=$found_session
      event_session=$id
    else
      session_name "$id" '' "$expected_harness"
      if ((depth == 0)) && [[ ${5:-} == hook && ${4:-} == codex ]]; then
        deny_command "This Codex hook has no exact native turn, so its own session and install authority are unknown."
      fi
    fi
    if ((depth == 0)) && [[ -n $expected_harness && $expected_harness != claude && -z $found_known ]]; then
      resolution_error="This $expected_harness agent session ($id) could not be resolved, so its install authority is unknown. Restore its own native session record before installing."
      [[ ${5:-} != hook ]] || deny_command "$resolution_error"
      printf '%s\n' "$resolution_error" >&2
      return 1
    fi
    if [[ -n $native_worker && -z $found_known ]]; then
      resolution_error="This native worker's ancestor ($id) could not be verified, so install authority is unknown. Restore its exact native record before inheriting approvals."
      [[ ${5:-} != hook ]] || deny_command "$resolution_error"
      printf '%s\n' "$resolution_error" >&2
      return 1
    fi
    parent=$found_parent
    saved_starter=$found_starter
    saved_starter_harness=$found_starter_harness
    if [[ -n $found_harness && $found_harness != claude ]]; then
      if [[ $found_worker == unknown ]]; then
        resolution_error="This native session ($id) has unverified worker classification, so install authority is unknown. Restore its native parent, starter or verified user-root record before installing."
        [[ ${5:-} != hook ]] || deny_command "$resolution_error"
        printf '%s\n' "$resolution_error" >&2
        return 1
      fi
      if [[ $found_worker == true || -n $parent ]]; then
        found_worker=true
        if [[ -z $found_manager || ( $found_manager_session == "$id" && $found_manager_harness == "$found_harness" ) ]] || ! is_lead "$found_manager"; then
          resolution_error="This native worker ($id) has no verified managing lead, so install authority is unknown. Restore its exact native parent or starter and current lead record before installing."
          [[ ${5:-} != hook ]] || deny_command "$resolution_error"
          printf '%s\n' "$resolution_error" >&2
          return 1
        fi
        if [[ -n $native_worker && ( $found_manager != "$native_owner" || $found_manager_session != "$native_manager_session" || $found_manager_harness != "$native_manager_harness" ) ]]; then
          resolution_error="This native worker ($id) has a conflicting managing lead, so install authority is unknown. Reconcile the exact child and parent manager records before inheriting approvals."
          [[ ${5:-} != hook ]] || deny_command "$resolution_error"
          printf '%s\n' "$resolution_error" >&2
          return 1
        fi
        if [[ -z $native_worker ]]; then
          native_owner=$found_manager
          native_manager_session=$found_manager_session
          native_manager_harness=$found_manager_harness
        fi
        native_worker=1
      fi
      [[ -n $native_owner ]] || native_owner=$found_owner
      found_spawner='' found_spawner_cwd=''
    else
      spawner_of "$id"
    fi
    named_lead=''
    if [[ $found_harness == claude && -z $found_worker ]]; then
      lead_named "$found_name"
    elif [[ -n $found_role && -z $found_worker ]]; then
      named_lead=$found_role
    fi
    if [[ -n $named_lead ]]; then
      if [[ -n $native_worker && ( $named_lead != "$native_owner" || ( -z $found_management_only && ( $id != "$native_manager_session" || $found_harness != "$native_manager_harness" ) ) ) ]]; then
        resolution_error="This native worker's resolved lead conflicts with its current manager, so install authority is unknown. Reconcile the exact manager record before approving installs."
        [[ ${5:-} != hook ]] || deny_command "$resolution_error"
        printf '%s\n' "$resolution_error" >&2
        return 1
      fi
      ((depth == 0)) || worker_lead=${native_owner:-$named_lead}
      return
    fi
    if ((depth == 0)) && [[ -n $found_harness && $found_harness != claude && -z $found_worker && -z $parent ]]; then
      return
    fi
    if [[ -z $found_known && -n $native_owner ]]; then
      worker_lead=$native_owner
      return
    fi
    if [[ -z $native_worker || $found_worker == true || -n $parent || -n $found_spawner ]]; then
      worker_sessions+=("$id")
      worker_harnesses+=("$found_harness")
      worker_target=$id
      worker_target_name=$found_name
    fi
    if [[ -n $found_spawner ]]; then
      lead_of_worker "$found_name" "$found_cwd" "$found_spawner" "$found_spawner_cwd"
      if [[ -n $native_worker && $worker_lead != "$native_owner" ]]; then
        resolution_error="This native worker's legacy parent has a conflicting managing lead, so install authority is unknown. Reconcile the current manager before inheriting approvals."
        [[ ${5:-} != hook ]] || deny_command "$resolution_error"
        printf '%s\n' "$resolution_error" >&2
        return 1
      fi
      [[ -z $native_owner ]] || worker_lead=$native_owner
      return
    fi
    if [[ -n $saved_starter ]]; then
      starter=$saved_starter
      expected_harness=$saved_starter_harness
      if [[ -z $expected_harness ]]; then
        resolution_error="The native worker's starter harness is unverified; restore that exact source before installing."
        [[ ${5:-} != hook ]] || deny_command "$resolution_error"
        printf '%s\n' "$resolution_error" >&2
        return 1
      fi
    elif [[ -n $parent ]]; then
      starter=$parent
      expected_harness=$found_harness
    else
      ((depth == 0)) && [[ $starter != "$id" ]] || starter=''
    fi
    if [[ -z $starter ]]; then
      starter=$parent
    fi
    if [[ -z $starter ]]; then
      parent_of "$id"
      starter=$found_parent
    fi
    if [[ -z $starter ]]; then
      if [[ -n $native_worker ]]; then
        worker_lead=$native_owner
        return
      fi
      if [[ -n $found_worker && -n $native_owner ]]; then
        worker_lead=$native_owner
        return
      fi
      [[ -n $found_known && -z $found_worker ]] || deny_command "This agent session ($id) could not be resolved, so its install authority is unknown. Restore its native session record before installing."
      worker_sessions=() worker_harnesses=()
      worker_target='' worker_target_name=''
      return
    fi
    id=$starter
  done
  deny_command "This agent session's install authority exceeds six ancestry steps or contains a cycle. Resolve its full native managing lead before installing; it cannot be treated as an unowned session."
}

session_of_event() {
  local identity
  identity=$(jq -r '(.session_id // .sessionId), .turn_id | strings // ""' <<<"$1") || deny_command "The native event could not be read, so which session is asking is unknown."
  { IFS= read -r event_session; IFS= read -r event_turn; } <<<"$identity"
}

native_hook_harness() {
  local helper rules_source
  event_harness=${hook_harness:-}
  if [[ -z $event_harness ]]; then
    rules_source=$(readlink -f "${BASH_SOURCE[0]}" 2>&1) || deny_command "The native hook source path could not be resolved, so install and commit authority are unknown.${rules_source:+ Helper diagnostic: $rules_source}"
    helper=${rules_source%/*}
    helper=${helper%/.claude/hooks}/scripts/agent_session.py
    event_harness=$(/opt/homebrew/bin/python3 "$helper" --hook-harness 2>&1) || deny_command "The native hook emitter could not be verified, so install and commit authority are unknown.${event_harness:+ Helper diagnostic: $event_harness}"
  fi
  case $event_harness in
    claude|codex|grok|antigravity|muse|opencode) ;;
    *) deny_command "The native hook emitter supplied an unknown harness: $event_harness" ;;
  esac
}

starter_of_event() {
  event_starter=''
  local candidate='' record line session_field='"sessionId"[[:space:]]*:[[:space:]]*"([^"\\]+)"'
  if [[ ${CLAUDE_PID:-} =~ ^[0-9]+$ ]]; then
    record=$HOME/.claude/sessions/$CLAUDE_PID.json
    if [[ -f $record ]]; then
      IFS= read -r line <"$record" || [[ -n $line ]] || line=''
      [[ $line =~ $session_field ]] && candidate=${BASH_REMATCH[1]}
    fi
  fi
  for candidate in "$candidate" "${CODEX_THREAD_ID:-}" "${GROK_SESSION_ID:-}" "${OPENCODE_SESSION_ID:-}" "${MUSE_SESSION_ID:-}"; do
    if [[ -n $candidate && $candidate != "$event_session" ]]; then
      event_starter=$candidate
      return
    fi
  done
}

cwd_of_event() {
  local fields mode base workdir harness=${event_harness:-${hook_harness:-}}
  fields=$(jq -jr --arg fallback "$PWD" '
    def directory:
      if type == "string" and length > 0 and (test("[\u0000-\u001f]") | not)
      then . else error("working directory is empty, malformed, or contains control characters") end;
    (.cwd // .workspaceRoot // $fallback | directory) as $base
    | (.tool_input // .toolInput // {}) as $tool
    | if ($tool | type) != "object" then error("tool input is not an object")
      elif ($tool | has("workdir")) then "workdir\n", $base, "\n", ($tool.workdir | directory)
      else "default\n", $base end
  ' <<<"$1") || deny_command "The native tool working directory cannot be decoded; use a nonempty directory path without control characters."
  mode=${fields%%$'\n'*}
  fields=${fields#*$'\n'}
  base=${fields%%$'\n'*}
  [[ $base == /* ]] || deny_command "The native workspace directory is not absolute, so the tool working directory is unknown."
  event_cwd=$base
  [[ $mode == workdir ]] || return 0
  workdir=${fields#*$'\n'}
  case $workdir in
    /workspace)
      [[ $harness != muse ]] || workdir=$base
      ;;
    /workspace/*)
      [[ $harness != muse ]] || deny_command "A path beneath the /workspace alias has unverified native resolution; use the actual directory path instead."
      ;;
    /*) ;;
    *) workdir=$base/$workdir ;;
  esac
  event_cwd=$(cd -P -- "$workdir" && pwd -P) || deny_command "The native tool working directory does not resolve to an existing readable directory; restore it or use an existing path."
}

# Sets normal to ITEM without quotes or a version: pkg@1.2, @scope/pkg@^1, crate@1, name==1.0 or name[extra]. A URL
# stays whole.
normalized() {
  local item=${1//[\"\'\\]/} requirement='^([^]=<>!~;[:space:]]+)' versioned='^(@?[^@]+)@'
  if [[ $item != *://* ]]; then
    item=${item%%\[*}
    [[ $item =~ $requirement ]] && item=${BASH_REMATCH[1]}
    [[ $item =~ $versioned ]] && item=${BASH_REMATCH[1]}
  fi
  normal=$item
}

# Sets approvals to what the worker's sessions may still install, from approve-install's grants.
read_approvals() {
  local line now session harness index until_field='"until":([0-9]+)' session_field='"session":"([^"]*)"' harness_field='"harness":"([^"]*)"' what_field='"what":"(([^"\\]|\\.)*)"' scope_field='"scope":"([^"]*)"' scope
  local location_field='"manifest":"([^"]+)"' package
  approvals=() dependency_approvals=()
  [[ -f $command_rules_state/install-approvals.jsonl ]] || return 0
  now=$(date +%s)
  while IFS= read -r line || [[ -n $line ]]; do
    [[ $line =~ $until_field ]] || continue
    ((BASH_REMATCH[1] > now)) || continue
    [[ $line =~ $session_field ]] || continue
    session=${BASH_REMATCH[1]}
    [[ $line =~ $harness_field ]] || continue
    harness=${BASH_REMATCH[1]}
    scope=''
    [[ $line =~ $scope_field ]] && scope=${BASH_REMATCH[1]}
    for ((index = 0; index < ${#worker_sessions[@]}; index++)); do
      [[ -n $harness && $session == "${worker_sessions[index]}" && $harness == "${worker_harnesses[index]}" && $line =~ $what_field ]] || continue
      case $scope in
        '') approvals+=("${BASH_REMATCH[1]}") ;;
        dependency)
          package=${BASH_REMATCH[1]}
          if [[ $line == *'"comparison":{'* && $line =~ $location_field ]]; then
            dependency_approvals+=("${BASH_REMATCH[1]}"$'\t'"$package")
          fi
          ;;
        *) printf 'command-rules.sh: an approval has an unknown scope: %s\n' "$scope" >&2 ;;
      esac
    done
  done <"$command_rules_state/install-approvals.jsonl"
}

# Whether an approval covers ITEM: the same name, ignoring case and version; for a tap (user/repo), an approved
# formula in it; for a URL, an approved URL that ends in / and starts it.
is_covered() {
  local item approved candidates tap='^[^/:]+/[^/]+$' covered=1
  if [[ ${2:-tool} == tool ]]; then
    candidates=("${approvals[@]}")
  else
    candidates=()
    for approved in "${dependency_approvals[@]}"; do
      [[ ${approved%$'\t'*} != "$2" ]] || candidates+=("${approved##*$'\t'}")
    done
  fi
  normalized "$1"
  item=$normal
  shopt -s nocasematch
  for approved in "${candidates[@]}"; do
    if [[ ${2:-tool} == */Package.swift ]]; then approved=${approved%@*}; fi
    normalized "$approved"
    if [[ $item == "$normal" || ($item =~ $tap && $normal == "$item"/*) || ($normal == *://*/ && $item == "$normal"*) ]]; then
      covered=0
      break
    fi
  done
  shopt -u nocasematch
  return "$covered"
}

# Whether RUNNER would run ITEM without downloading it: it is on PATH, in a node_modules/.bin above the folder, or in the
# runner's own store of installed packages.
runs_installed() {
  local runner=$1 package folder cached
  normalized "$2"
  package=$normal
  [[ $package == */* ]] || ! type -P "$package" >/dev/null || return 0
  folder=$event_cwd
  while [[ -n $folder ]]; do
    [[ -x $folder/node_modules/.bin/${package##*/} ]] && return 0
    folder=${folder%/*}
  done
  case $runner in
    npx | 'npm exec')
      for cached in "$HOME"/.npm/_npx/*/node_modules/"$package"/package.json; do
        [[ -f $cached ]] && return 0
      done
      ;;
    uvx | 'uv tool run') [[ -d $HOME/.local/share/uv/tools/$package ]] && return 0 ;;
    'pipx run') [[ -d $HOME/.local/pipx/venvs/$package ]] && return 0 ;;
    bunx | 'bun x') [[ -d $HOME/.bun/install/global/node_modules/$package ]] && return 0 ;;
    'pnpm dlx' | 'yarn dlx') ;;
    *) printf 'command-rules.sh: no store of installed packages known for %s\n' "$runner" >&2 ;;
  esac
  return 1
}

already_listed() {
  local how=$1 folder pattern file in_project=''
  local -a manifests
  project_file=MANIFEST
  run_folder "$3" || return 1
  folder=$resolved_folder
  case $how in
    *' from another source') return 1 ;;
    'cargo add') manifests=(Cargo.toml) ;;
    'npm install' | 'pnpm add' | 'bun add' | 'yarn add')
      npm_registry_name "$2" || return 1
      manifests=(package.json)
      ;;
    'uv add') manifests=(pyproject.toml) ;;
    'pip install' | 'uv pip install') manifests=(pyproject.toml 'requirements*.txt') ;;
    'swift package add-dependency') manifests=(Package.swift) ;;
    *)
      printf 'command-rules.sh: no manifest known for %s\n' "$how" >&2
      return 1
      ;;
  esac
  normalized "$2"
  while [[ -n $folder ]]; do
    for pattern in "${manifests[@]}"; do
      for file in "$folder"/$pattern; do
        [[ -f $file ]] || continue
        [[ -n $in_project ]] || project_file=$file
        in_project=1
        manifest_lists "$file" "$normal" && return 0
      done
    done
    folder=${folder%/*}
  done
  [[ -z $in_project && ${manifests[0]} == package.json ]] && npm_package_installed "$normal"
}

run_folder() {
  local folder=$1 part
  local -a parts kept=()
  [[ $folder != \$* ]] || return 1
  [[ $folder != \~* ]] || folder=$HOME${folder:1}
  [[ $folder == /* ]] || folder=$event_cwd/$folder
  IFS=/ read -r -a parts <<<"$folder"
  for part in "${parts[@]}"; do
    case $part in
      '' | .) ;;
      ..) ((${#kept[@]} == 0)) || unset 'kept[${#kept[@]}-1]' ;;
      *) kept+=("$part") ;;
    esac
  done
  printf -v resolved_folder '/%s' "${kept[@]}"
}

manifest_lists() {
  local file=$1 kind wanted name listed found=1
  case ${file##*/} in
    Cargo.toml) kind=cargo ;;
    package.json) kind=npm ;;
    pyproject.toml) kind=pyproject ;;
    requirements*.txt) kind=requirements ;;
    Package.swift) kind=swift ;;
    *)
      printf 'command-rules.sh: no dependency reader for %s\n' "$file" >&2
      return 1
      ;;
  esac
  dependency_key "$kind" "$2"
  wanted=$key
  listed=$(jq -Rrs -L "$command_rules_folder" --arg kind "$kind" 'include "dependencies"; dependencies($kind) // [] | .[]' "$file" 2>/dev/null)
  [[ $kind != pyproject && $kind != requirements ]] || shopt -s nocasematch
  while IFS= read -r name; do
    dependency_key "$kind" "$name"
    if [[ -n $key && $key == "$wanted" ]]; then
      found=0
      break
    fi
  done <<<"$listed"
  shopt -u nocasematch
  return "$found"
}

dependency_key() {
  key=$2
  case $1 in
    cargo | npm) ;;
    pyproject | requirements)
      key=${key//[_.]/-}
      while [[ $key == *--* ]]; do key=${key//--/-}; done
      ;;
    swift)
      key=${key%/}
      key=${key%.git}
      ;;
    *) printf 'command-rules.sh: no dependency key known for %s\n' "$1" >&2 ;;
  esac
}

npm_registry_name() {
  local registry_name='^(@[[:alnum:]][[:alnum:]._~-]*/)?[[:alnum:]][[:alnum:]._~-]*(@[^:/]*)?$'
  [[ $1 =~ $registry_name ]]
}

npm_package_installed() {
  local manifest text asked
  [[ -d ${npm_config_prefix:-${HOMEBREW_PREFIX:-/opt/homebrew}}/lib/node_modules/$1 ]] && return 0
  for manifest in "$HOME"/.npm/_npx/*/package.json; do
    [[ -f $manifest ]] || continue
    IFS= read -r -d '' text <"$manifest" || :
    asked=${text#*\"dependencies\"*\{}
    [[ $asked != "$text" ]] || continue
    asked=${asked%%\}*}
    [[ $asked == *\""$1"\":* ]] && return 0
  done
  return 1
}

brew_installed_from_tap() {
  local name=$1 tap=$2 receipt text tap_field='"tap"[[:space:]]*:[[:space:]]*"([^"]*)"'
  for receipt in "$brew_prefix"/Cellar/"$name"/*/INSTALL_RECEIPT.json "$brew_prefix"/Caskroom/"$name"/.metadata/INSTALL_RECEIPT.json; do
    [[ -f $receipt ]] || continue
    IFS= read -r -d '' text <"$receipt" || :
    [[ $text =~ $tap_field && ${BASH_REMATCH[1]} == "$tap" ]] && return 0
  done
  return 1
}

already_installed() {
  local how=$1 package brew_prefix crates_file crates='' crate_entry tool_home folder found go_binary go_info
  normalized "$2"
  package=$normal
  [[ $package != *://* ]] || return 1
  brew_prefix=${HOMEBREW_PREFIX:-/opt/homebrew}
  case $how in
    *' from another source') return 1 ;;
    'brew install' | 'brew reinstall')
      [[ -d $brew_prefix/Cellar/${package##*/} || -d $brew_prefix/Caskroom/${package##*/} ]] || return 1
      case $package in
        */*/*) brew_installed_from_tap "${package##*/}" "${package%/*}" ;;
        */*) return 1 ;;
        *) return 0 ;;
      esac
      ;;
    'npm install -g') npm_registry_name "$2" && [[ -d ${npm_config_prefix:-$brew_prefix}/lib/node_modules/$package ]] ;;
    'pnpm add -g')
      npm_registry_name "$2" || return 1
      for folder in "${PNPM_HOME:-$HOME/Library/pnpm}"/global/*/node_modules/"$package"; do
        [[ -d $folder ]] && return 0
      done
      return 1
      ;;
    'bun add -g') npm_registry_name "$2" && [[ -d ${BUN_INSTALL:-$HOME/.bun}/install/global/node_modules/$package ]] ;;
    'yarn global add') npm_registry_name "$2" && [[ -d $HOME/.config/yarn/global/node_modules/$package ]] ;;
    'cargo install' | 'cargo binstall')
      crates_file=${CARGO_HOME:-$HOME/.cargo}/.crates.toml
      [[ -f $crates_file ]] || return 1
      IFS= read -r -d '' crates <"$crates_file" || :
      crate_entry=$'\n"'"$package"' [^ ]+ [(]registry[+]'
      [[ $crates =~ $crate_entry ]]
      ;;
    'uv tool install') [[ -d ${UV_TOOL_DIR:-$HOME/.local/share/uv/tools}/$package ]] ;;
    'pipx install')
      for tool_home in ${PIPX_HOME:+"$PIPX_HOME"} "$HOME/.local/pipx" "$HOME/Library/Application Support/pipx"; do
        [[ -d $tool_home/venvs/$package ]] && return 0
      done
      return 1
      ;;
    'gem install' | 'gem i')
      for tool_home in ${GEM_HOME:+"$GEM_HOME"} "$brew_prefix"/lib/ruby/gems/* "$HOME"/.gem/ruby/* "$HOME"/.local/share/gem/ruby/*; do
        for found in "$tool_home"/gems/"$package"-[0-9]*; do
          [[ -d $found ]] && return 0
        done
      done
      return 1
      ;;
    'go install')
      go_binary=${package##*/}
      if [[ $go_binary =~ ^v[0-9]+$ ]]; then
        go_binary=${package%/*}
        go_binary=${go_binary##*/}
      fi
      folder=${GOPATH:-$HOME/go}
      go_binary=${GOBIN:-${folder%%:*}/bin}/$go_binary
      [[ -x $go_binary ]] || return 1
      go_info=$(go version -m "$go_binary" 2>/dev/null) || return 1
      [[ $go_info == *$'\tpath\t'"$package"$'\n'* ]]
      ;;
    'brew uninstall' | 'brew remove' | 'brew rm' | 'brew untap' | 'brew tap' | 'brew autoremove' | 'brew bundle cleanup --force' | \
      'npm uninstall -g' | 'pnpm remove -g' | 'bun remove -g' | 'yarn global remove' | 'cargo uninstall' | 'uv tool uninstall' | \
      'pipx uninstall' | 'pipx uninstall-all' | 'pipx inject' | 'gem uninstall' | 'pip install' | 'pip uninstall' | \
      'uv pip install --system' | 'mas install' | 'mas purchase' | 'mas lucky' | 'mas get' | 'mas uninstall' | 'installer' | \
      *' into Applications' | *' from Applications' | 'mv out of Applications' | 'a download '*)
      return 1
      ;;
    *)
      printf 'command-rules.sh: no installed-tool check known for %s\n' "$how" >&2
      return 1
      ;;
  esac
}

deny_command() {
  local reason=${1//[\"\\]/}
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "${reason//[[:cntrl:]]/ }"
  exit 0
}

deny_unapproved() {
  local item index uncovered=() quoted_items='' asker any_lead=". If $worker_lead is busy, any other lead may run it, since it only adds a project dependency."
  local comparison='' location
  read_approvals
  for ((index = 0; index < ${#wanted[@]}; index++)); do
    is_covered "${wanted[index]}" "${wanted_scopes[index]}" && continue
    uncovered+=("${wanted[index]}")
    location=${wanted_scopes[index]}
    if [[ $location == tool ]]; then
      any_lead=''
    elif [[ -z $comparison ]]; then
      normalized "${wanted[index]}"
      comparison="compare-packages '${worker_target_name:-$worker_target}' $normal --compare '$location' OTHER 'job both do' 'stdlib or no package'"
    fi
  done
  ((${#uncovered[@]})) || return 0
  for item in "${uncovered[@]}"; do
    normalized "$item"
    quoted_items+=" $normal"
  done
  asker="Ask $worker_lead"
  [[ $worker_target == "$event_session" ]] || asker="Ask ${worker_target_name:-$worker_target}, which started you, to ask $worker_lead"
  if [[ -n $comparison ]]; then
    deny_command "$comparison. $asker to approve it with the printed comparison of packages, lines, scripts, native code, unsafe, licenses and releases$any_lead"
  fi
  deny_command "$asker to approve it, saying what you need, from where and why, then retry. A lead OKs every install, removal, download or new dependency; don't route around it. The lead runs: approve-install '${worker_target_name:-$worker_target}'$quoted_items$any_lead"
}

# Sets agent_mac when machines.conf gives this Mac the agent role.
read_role() {
  local conf host role
  agent_mac=''
  for conf in "$command_rules_folder/../../scripts/setup/machines.conf" "$HOME/.local/share/dotfiles/current/scripts/setup/machines.conf"; do
    [[ -f $conf ]] || continue
    while read -r host role _ || [[ -n $host ]]; do
      if [[ $host == "$HOSTNAME" && $role == agent ]]; then
        agent_mac=1
      fi
    done <"$conf"
    return
  done
}

# Parses CODE and the code it runs from strings, setting findings to command-rules.jq's lines, or parse_failed.
parse_command() {
  local -a queue=("$1")
  local code out line rounds=0
  findings=()
  parse_failed=''
  while ((${#queue[@]} && rounds < 8)); do
    code=${queue[0]}
    queue=("${queue[@]:1}")
    if ! out=$(
      set -o pipefail
      printf '%s' "$code" | shfmt -ln zsh --to-json 2>/dev/null | jq -r -L "$command_rules_folder" --arg raw "$code" -f "$command_rules_folder/command-rules.jq"
    ); then
      ((rounds)) || parse_failed=1
      ((rounds++))
      continue
    fi
    while IFS= read -r line; do
      [[ -n $line ]] || continue
      ((rounds)) && [[ $line == approval$'\t'search* ]] && continue
      if [[ $line == shell$'\t'* ]]; then
        queue+=("$(base64 --decode <<<"${line##*$'\t'}")")
      else
        findings+=("$line")
      fi
    done <<<"$out"
    ((rounds++))
  done
}

lead_of_event() {
  session_of_event "$1"
  native_hook_harness
  if [[ $event_harness == codex && -n $event_turn ]]; then
    session_name "$event_session" "$event_turn" codex
  else
    session_name "$event_session" '' "$event_harness"
  fi
  read_leads
  named_lead=''
  if [[ $found_harness == claude && -z $found_worker ]]; then
    lead_named "$found_name"
  elif [[ -n $found_role && -z $found_worker ]]; then
    named_lead=$found_role
  fi
}

lead_of_caller() {
  local subagent='"agent_id"[[:space:]]*:[[:space:]]*"[^"]+"'
  named_lead=''
  [[ $1 =~ $subagent ]] || lead_of_event "$1"
}

deny_ruleset_change() {
  lead_of_caller "$1"
  [[ $named_lead != Bossman* ]] || return 0
  deny_command "This changes a GitHub ruleset or branch protection, which keeps unchecked changes off master. Fix what the check found, or ask a Bossman if the rule itself is wrong."
}

deny_worker_run_watch() {
  lead_of_caller "$1"
  [[ -z $named_lead ]] || return 0
  deny_command "Run ci-wait <commit> instead of gh run watch: a push starts several runs, and watching one, such as dotfiles' push run Checks, can report green though a check failed. ci-wait waits for every run and exits 0 only if each succeeded."
}

deny_lead_ci_watch() {
  local input=$1 kind=$2 background='"run_in_background"[[:space:]]*:[[:space:]]*true' monitor='"tool_name"[[:space:]]*:[[:space:]]*"Monitor"'
  if [[ $input =~ $monitor ]]; then
    :
  elif [[ $kind == watch && $input =~ $background ]]; then
    :
  else
    return 0
  fi
  local subagent='"agent_id"[[:space:]]*:[[:space:]]*"[^"]+"'
  if [[ $kind == watch && $input =~ $background && $input =~ $subagent ]]; then
    deny_command "A subagent's background CI watch wakes its parent with an interim report each time it ends. Run the wait in the foreground, up to 10 minutes per call, and report once when CI is done."
  fi
  lead_of_event "$input"
  [[ -n $named_lead ]] || return 0
  deny_command "A lead does not watch CI: the stuck scan reports push failures, and the worker that pushed watches its own CI in the foreground. Each wake-up of a lead re-reads its whole context."
}

deny_monitor_stream() {
  local monitor='"tool_name"[[:space:]]*:[[:space:]]*"Monitor"'
  [[ $1 =~ $monitor ]] || return 0
  deny_command "Each line a Monitor streams wakes this session and re-reads its whole context. Wait on one condition instead: a background Bash command, until <check>; do sleep N; done, ends with one notification, and anything under ten minutes runs in the foreground."
}

deny_discard() {
  deny_command "This could erase another session's uncommitted edits in a shared working tree. Undo your own change by editing it back or git revert. git stash list, restore --staged and clean -n still run; Tyler runs the rest after !."
}

absolute_folder() {
  folder=$1
  [[ $folder != \~* ]] || folder=$HOME${folder:1}
  folder=${folder/#\$HOME/$HOME}
  [[ $folder == /* ]] || folder=$event_cwd/$folder
}

in_shared_checkout() {
  local folder root ancestor git_folder state
  absolute_folder "$1"
  root=$(cd -P -- "$folder" 2>/dev/null && pwd -P) || return 1
  until [[ -e $root/.git ]]; do
    [[ -n $root ]] || return 1
    root=${root%/*}
  done
  ancestor=${root%/*}
  until [[ $ancestor -ef $HOME/Code ]]; do
    [[ -n $ancestor ]] || return 1
    ancestor=${ancestor%/*}
  done
  git_folder=$root/.git
  if [[ -f $git_folder ]]; then
    IFS= read -r git_folder <"$git_folder"
    git_folder=${git_folder#gitdir: }
    [[ $git_folder == /* ]] || git_folder=$root/$git_folder
  fi
  for state in cw.json MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply; do
    [[ ! -e $git_folder/$state ]] || return 1
  done
}

names_tracked_files() {
  local folder name=$2
  absolute_folder "$1"
  ! git -C "$folder" rev-parse --verify --quiet "$name^{object}" >/dev/null 2>&1 &&
    git -C "$folder" ls-files --error-unmatch -- "$name" >/dev/null 2>&1
}

# check_command_rules COMMAND INPUT: the hook's command, still JSON-escaped, and raw event. A command that may break a
# rule every session keeps is parsed for any session; one that may only install, remove or download something, only
# for a worker's.
check_command_rules() {
  local command=$1 input=$2 audience='' raw line kind how item folder worker_required=''
  local -a unsettled=()
  wanted=() wanted_scopes=()
  shopt -s nocasematch
  if [[ $command =~ $rules_for_everyone ]]; then
    audience=everyone
  elif [[ $command =~ $rules_for_workers ]]; then
    audience=workers
  elif [[ $command =~ $rules_for_leads ]]; then
    audience=leads
  elif [[ $command =~ $may_commit ]]; then
    audience=committers
  fi
  shopt -u nocasematch
  [[ -n $audience ]] || return 0
  session_of_event "$input"
  starter_of_event
  local starter=$event_starter
  raw=$command
  [[ $command != *\\* ]] || raw=$(jq -j . <<<"\"$command\"")
  parse_command "$raw"
  for line in "${findings[@]}"; do
    [[ $line == rule$'\t'* ]] || continue
    case ${line#rule$'\t'} in
      no-verify*) deny_command "Report the hook's exact failure and leave the changes staged. Never commit with --no-verify unless Tyler asks: --no-verify, -n and core.hooksPath skip the hooks, and if he wants that, he runs it himself after ! or in his own terminal." ;;
      identity*) deny_command "git -c user.name or -c user.email overrides the repository's git identity, which agents never do. Commit with the identity the repository has configured." ;;
      diff-external*) deny_command "This changes diff.external, which stays as Tyler set it, with difft. For a raw unified diff, run git diff --no-ext-diff." ;;
      gpg-agent*) deny_command "Run gpgconf --reload gpg-agent to load changed settings: this kills gpg-agent, which signs every session's commits. If signing needs a passphrase the tool can't show, ask Tyler to unlock it (echo test | gpg --clearsign), then retry." ;;
      chrome*) deny_command "This quits Google Chrome, which Tyler's cloud chats still use, so agents never quit it. To stop a headless browser you started, end it by its own process id or by a pattern only it matches, such as chrome-headless-shell." ;;
      sfltool*) deny_command "sfltool dumpbtm puts an admin-password dialog in front of Tyler. log show --last 7d --process backgroundtaskmanagementd lists the same background item records with no prompt." ;;
      short-sha*) deny_command "gh run list --commit matches only a full 40-character SHA, so a short one lists nothing and exits 0, as if the commit had no runs. Pass the full SHA, such as --commit \$(git rev-parse <sha>)." ;;
      ci-run-watch*) deny_worker_run_watch "$input" ;;
      ci-watch*) deny_lead_ci_watch "$input" watch ;;
      ci-call*) deny_lead_ci_watch "$input" call ;;
      stream*) deny_monitor_stream "$input" ;;
      discard*) deny_discard ;;
      reverse-diff*) deny_command "git diff piped into git apply -R reverses the file's whole difference, other sessions' unsaved edits too. Save your own change as a patch before making it and git apply -R that file, or undo only your edit with your editing tool." ;;
      codex-queue*) deny_command "Run ~/.local/share/agents/current/bossman/bin/agent-send --harness codex <name or id> '<text>' instead: it joins the thread's running turn, on either Mac, and names you. codex queue names no sender and waits for the turn to end, often too late." ;;
      codex-send*) deny_command "Run ~/.local/share/agents/current/bossman/bin/agent-send --harness codex <name or id> '<text>', or codex-send --event with a key: both join the running turn. A plain codex-send waits for it to end, so decisions come late or out of order." ;;
      ruleset*) deny_ruleset_change "$input" ;;
      review-tab*) deny_command "Run ~/Code/agents/bossman/bin/review-open for a Review tab with the thing itself, the question and an answer box. To move a tab that has them, run review-tab [-S host] <window>, which refuses one where Tyler has nowhere to answer." ;;
      *) deny_command "command-rules.jq reported a rule this hook has no reason for: ${line#rule$'\t'}" ;;
    esac
  done
  for line in "${findings[@]}"; do
    [[ $line == checkout$'\t'* ]] || continue
    line=${line#checkout$'\t'}
    cwd_of_event "$input"
    ! names_tracked_files "${line%%$'\t'*}" "${line#*$'\t'}" || deny_discard
  done
  for line in "${findings[@]}"; do
    [[ $line == commit$'\t'* ]] || continue
    line=${line#commit$'\t'}
    cwd_of_event "$input"
    in_shared_checkout "${line%%$'\t'*}" || continue
    case ${line#*$'\t'} in
      plain) deny_command "Use commit-own [-m msg | -F file] [--patch file] <path>... instead: a plain git commit takes in files another session staged here. --patch takes chosen hunks cut from git diff --no-ext-diff HEAD." ;;
      empty) deny_command "Add --only to git commit --allow-empty: without it, the commit takes in files another session staged here." ;;
      *) deny_command "command-rules.jq reported a commit this hook can't read: $line" ;;
    esac
  done
  [[ $audience != committers ]] || return 0
  for line in "${findings[@]}"; do
    case $line in
      install$'\t'*|dependency$'\t'*|run$'\t'*|manifest$'\t'*|approval$'\t'*|sound$'\t'*) worker_required=1 ;;
      rule$'\t'* | checkout$'\t'* | commit$'\t'*) ;;
      *) deny_command "command-rules.jq reported an unknown worker-policy finding: $line" ;;
    esac
  done
  [[ -n $worker_required || $command == *install-approvals* || ( -n $parse_failed && $command =~ $installer_words ) ]] || return 0
  native_hook_harness
  cwd_of_event "$input"
  for line in "${findings[@]}"; do
    IFS=$'\t' read -r kind how item folder <<<"$line"
    case $kind in
      install) already_installed "$how" "$item" || unsettled+=("$line") ;;
      dependency)
        if ! already_listed "$how" "$item" "$folder"; then
          unsettled+=("$kind"$'\t'"$how"$'\t'"$item"$'\t'"$project_file")
        fi
        ;;
      run) runs_installed "$how" "$item" || unsettled+=("$line") ;;
      manifest | approval | sound) unsettled+=("$line") ;;
      rule | checkout | commit) ;;
      *) deny_command "command-rules.jq reported a finding this hook can't read: $kind" ;;
    esac
  done
  ((${#unsettled[@]})) || [[ $command == *install-approvals* || ( -n $parse_failed && $command =~ $installer_words ) ]] || return 0
  find_worker "$event_session" "$starter" "$event_turn" "$event_harness" hook
  [[ -n $worker_lead ]] || return 0
  if [[ $command == *install-approvals* ]]; then
    [[ " ${findings[*]} " != *$'approval\tsearch'* ]] || deny_command "A search tripped this: its text holds the approval file's name, which a worker's shell command can't, whatever it does. To find that name in source, use the Grep tool, or your harness's own file search. If you have neither, ask $worker_lead to look."
    deny_command "Approvals are a lead's to grant, so a worker doesn't read or write the approval file. Message $worker_lead with what you need, where it comes from and why; $worker_lead runs approve-install if it agrees."
  fi
  if ((parse_failed)) && [[ $command =~ $installer_words ]]; then
    deny_command "This command may install or download a tool, and shfmt could not parse it to tell. Fix its syntax, or split it into simpler commands."
  fi
  for line in "${unsettled[@]}"; do
    IFS=$'\t' read -r kind how item folder <<<"$line"
    case $kind in
      install | manifest | run) wanted+=("$item") wanted_scopes+=(tool) ;;
      dependency)
        wanted+=("$item")
        if [[ $how == *' --with' ]]; then
          wanted_scopes+=(tool)
        else
          wanted_scopes+=("$folder")
        fi
        ;;
      approval)
        [[ $how != lookup || " ${findings[*]} " == *$'approval\t\t'* ]] || deny_command "A lookup tripped this: command -v approve-install reads here as running it. Use which approve-install to find it. Only a lead runs it, so to get an approval, message $worker_lead."
        deny_command "Ask $worker_lead to run approve-install, saying what you need, where it comes from and why: it grants a lead's approval, so a worker can't run it, not even for itself (session $event_session)." ;;
      sound)
        read_role
        [[ -n $agent_mac ]] && deny_command "The MacBook Pro stays muted: it makes no sound unless Tyler asks, and then $worker_lead turns the sound on, not a worker. Muting it stays allowed. To check audio, write it to a file and tell $worker_lead."
        ;;
      *) deny_command "This hook can't settle a finding of the kind $kind" ;;
    esac
  done
  ((${#wanted[@]})) || return 0
  deny_unapproved
}

# check_manifest_edit INPUT: an edit tool's raw event. Denies a worker an edit that adds a third-party dependency to a
# Cargo.toml, package.json or Package.swift, or an entry to a Brewfile, unless its lead approved each one, and any edit
# of approve-install's grants.
check_manifest_edit() {
  local input=$1 manifests path kind source absolute before original names name scope unresolved='' grants=''
  wanted=() wanted_scopes=()
  manifests=$(jq -r -L "$command_rules_folder" 'include "dependencies"; edited_manifests' <<<"$input") || unresolved='a dependency file'
  [[ -n $manifests$unresolved ]] || return 0
  cwd_of_event "$input"
  while IFS=$'\t' read -r path kind source; do
    [[ -n $path ]] || continue
    [[ $kind != approvals ]] || { grants=1; continue; }
    run_folder "$path" || { unresolved=$path; continue; }
    absolute=$resolved_folder
    scope=$absolute
    [[ $kind != brewfile ]] || scope=tool
    before=''
    [[ -f $absolute ]] && IFS= read -r -d '' before <"$absolute"
    original=$before
    if [[ $source != "$path" ]]; then
      original=''
      run_folder "$source" && [[ -f $resolved_folder ]] && IFS= read -r -d '' original <"$resolved_folder"
    fi
    names=$(jq -r -L "$command_rules_folder" --arg path "$path" --arg before "$before" --arg kind "$kind" --arg source "$source" --arg original "$original" \
      'include "dependencies"; added_by_edit($path; $before; $kind; $source; $original)' <<<"$input") || { unresolved=$path; continue; }
    while IFS= read -r name; do
      [[ -n $name ]] || continue
      wanted+=("$name") wanted_scopes+=("$scope")
    done <<<"$names"
  done <<<"$manifests"
  session_of_event "$input"
  [[ -z $event_session || -n $grants$unresolved ]] || ((${#wanted[@]})) || return 0
  starter_of_event
  native_hook_harness
  find_worker "$event_session" "$event_starter" "$event_turn" "$event_harness" hook
  [[ -n $worker_lead ]] || return 0
  [[ -z $grants ]] || deny_command "Approvals are a lead's to grant, so a worker doesn't edit the approval file. Message $worker_lead with what you need, where it comes from and why; $worker_lead runs approve-install if it agrees."
  [[ -z $unresolved ]] || deny_command "This check cannot tell which dependencies the edit adds to $unresolved. Reread the file, then change it with your ordinary edit or write tool and text that matches it."
  deny_unapproved
}

installer_words='brew|npm|npx|pnpm|yarn|bun|cargo|pip|uv|gem|go|mas|curl|wget|installer|approve-install|Applications|Brewfile'
rules_for_everyone='--no-veri|hookspath|user\.(name|email)|diff\.external|gpg-agent|killagent|volume|outputmuted|output[[:space:]]+muted|commit[^;&|]*[[:space:]]-[[:alpha:]]*n|chrome[^;&|]*(quit|kill)|(quit|kill)[^;&|]*chrome'
rules_for_everyone+='|tail[^;&|]*[[:space:]]-[[:alnum:]-]*[fF]|line-buffered'
rules_for_everyone+='|rex[^;&|]*Review|codex[^;&|]*[[:space:]]queue|codex-send[^[:alnum:]]*[[:space:]][^-]'
rules_for_everyone+='|git[^;&|]*[[:space:]](stash|reset|checkout|switch|restore|clean)([^[:alnum:]_.-]|$)'
rules_for_everyone+='|git[^;&]*[[:space:]]diff[^;&]*[|][^;&]*git[^;&|]*[[:space:]]apply([^[:alnum:]_.-]|$)'
rules_for_everyone+='|sfltool|run[[:space:]]+(list|ls)[^;&|]*([[:space:]]-c|--commit)'
rules_for_everyone+='|ruleset|protection'
may_commit='git([[:space:]]+-[^;&|]*)?[[:space:]]+commit([^[:alnum:]_.-]|$)'
rules_for_leads='(^|[^[:alnum:]_.-]|\\n)gh[[:space:]]'
rules_for_workers='(^|[^[:alnum:]_.-]|\\n)(brew[^;&|]*[[:space:]](install|reinstall|uninstall|remove|rm|tap|untap|autoremove|bundle)'
rules_for_workers+='|(npm|pnpm|bun|yarn)[^;&|]*[[:space:]](i|in|ins|inst|insta|instal|install|isnt|isnta|isntal|isntall|add|a|exec|x|dlx|un|uninstall|unlink|remove|rm|r|global)'
rules_for_workers+='|npx|bunx|uvx|pipx|cargo[^;&|]*[[:space:]](install|binstall|uninstall|add)|pip[0-9.]*[^;&|]*[[:space:]](install|uninstall)|uv[^;&|]*[[:space:]](tool|add|pip|--with|--with-editable|--with-requirements)'
rules_for_workers+='|gem[^;&|]*[[:space:]](install|i|uninstall)|go[[:space:]]+install|mas|add-dependency|installer|curl|wget|approve-install)([^[:alnum:]_.-]|$)|Applications/|Brewfile|install-approvals'
