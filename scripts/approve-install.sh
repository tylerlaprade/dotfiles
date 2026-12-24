#!/bin/bash
# approve-install <session> <what>... — lets a worker session install, remove or download each named tool, or add each
# named project dependency, for an hour, which heavy-guard and manifest-guard check before letting a worker do it.
# <session> is the worker's name or session id. <what> is the name the worker's command or edit uses: a formula, cask
# or tap, a crate or package, an App Store id, or a download's URL, where one ending in / covers every URL under it.
# The worker's verified native lead, or a lead above it in leads.json, may approve any of these. Any other verified
# lead may approve only named project dependencies, and a Claude one only while its lead's watchers run, since its name
# alone proves nothing; that grant never covers a tool on the Mac, a one-off run, a download or a Brewfile. Approve what
# the project truly needs, never a library it could do without. Each grant
# is a line in ~/.local/state/agents/install-approvals.jsonl, which only grows.
set -euo pipefail

usage() {
  echo "usage: approve-install [--harness HARNESS] <session name or id> <what>..." >&2
  exit 2
}

target_harness=''
if [[ ${1:-} == --harness ]]; then
  (($# >= 4)) || usage
  target_harness=$2
  case $target_harness in claude|codex|grok|antigravity|muse|opencode) ;; *) usage ;; esac
  shift 2
fi
(($# >= 2)) || usage
target=$1
shift

script=$(readlink -f "${BASH_SOURCE[0]}")
# shellcheck source-path=SCRIPTDIR source=../.claude/hooks/command-rules.sh
source "${script%/scripts/*}/.claude/hooks/command-rules.sh"

shopt -s nullglob
matches=()
resolver=$HOME/.local/share/agents/current/bossman/bin/leads
native_matches=''
native_records='{}'
if [[ -x $resolver ]]; then
  native_records=$("$resolver" sessions)
  # The resolver lists each live Claude session from its own ~/.claude/sessions record, which has no harness field.
  native_matches=$(jq -r --arg target "$target" --arg harness "$target_harness" '.[] | (.harness // "claude") as $own | select((.name == $target or .sessionId == $target) and ($harness == "" or $own == $harness)) | [.sessionId, .name // "", $own] | @tsv' <<<"$native_records")
  [[ -z $native_matches ]] || matches+=("$native_matches")
fi
claude_records=("$HOME"/.claude/sessions/*.json)
if ((${#claude_records[@]})) && [[ -z $target_harness || $target_harness == claude ]]; then
  claude_matches=$(jq -r --arg target "$target" 'select(.name == $target or .sessionId == $target) | [.sessionId, .name // "", "claude"] | @tsv' "${claude_records[@]}")
  [[ -z $claude_matches ]] || matches+=("$claude_matches")
fi
if [[ -z $native_matches && ( -z $target_harness || $target_harness == codex ) && -f $HOME/.codex/session_index.jsonl ]]; then
  codex_matches=$(jq -sr --arg target "$target" 'reduce .[] as $row ({}; .[$row.id] = $row) | .[] | select(.thread_name == $target or .id == $target) | [.id, .thread_name // "", "codex"] | @tsv' "$HOME/.codex/session_index.jsonl" | sort -u)
  [[ -z $codex_matches ]] || matches+=("$codex_matches")
fi
found=$(printf '%s\n' ${matches[@]+"${matches[@]}"} | sed '/^$/d' | sort -u)
uuid='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
refuse_elsewhere() {
  local sought=$1 harness=$2 label=$3 id=$1 host='' listing='' there='' command what
  shift 3
  [[ ! -x $resolver ]] || listing=$("$resolver" sessions --hosts) || listing=''
  there=$(jq -r --arg target "$sought" --arg harness "$harness" '[.nodes[]? | select(.host != "local") | .host as $host | .records[]? | (.harness // "claude") as $own | select((.name == $target or .sessionId == $target) and ($harness == "" or $own == $harness)) | [$host, .sessionId, $own]] | if length == 1 then .[0] | @tsv else empty end' <<<"$listing") || there=''
  if [[ -n $there ]]; then
    IFS=$'\t' read -r host id harness <<<"$there"
  elif [[ ! $sought =~ $uuid ]]; then
    echo "approve-install: no session is named $sought. Pass its full session ID instead." >&2
    exit 1
  fi
  printf -v command 'approve-install --harness %s %s' "${harness:-HARNESS}" "$id"
  for what in "$@"; do
    printf -v command '%s %q' "$command" "$what"
  done
  echo "approve-install: recorded no grant, since ${label:-$sought} isn't live on this Mac, and its own Mac reads only its own approvals. A lead runs this on ${host:-that Mac}: $command" >&2
  exit 1
}
if [[ -z $found ]]; then
  [[ $target =~ $uuid && -n $target_harness ]] || refuse_elsewhere "$target" "$target_harness" '' "$@"
  found=$target$'\t\t'$target_harness
fi
if [[ $found == *$'\n'* ]]; then
  echo "approve-install: recorded no grant, since several sessions match $target; pass its full session id and --harness:" >&2
  printf '%s\n' "$found" >&2
  exit 1
fi
session=${found%%$'\t'*}
remaining=${found#*$'\t'}
name=${remaining%$'\t'*}
discovered_harness=${remaining##*$'\t'}
[[ -n $target_harness ]] || target_harness=$discovered_harness
[[ -n $target_harness ]] || { echo "approve-install: the target's actual harness is required; use --harness with its full native session id." >&2; exit 1; }
if ! jq -e --arg id "$session" 'has($id)' <<<"$native_records" >/dev/null && ! "$resolver" resolve "$session" --harness "$target_harness" >/dev/null 2>&1; then
  refuse_elsewhere "$session" "$target_harness" "$name" "$@"
fi

find_worker "$session" '' '' "$target_harness"
if [[ -z $worker_lead ]]; then
  echo "approve-install: ${name:-$session} is no worker, since no lead started it, so it needs no approval." >&2
  exit 1
fi

read_leads
lead_chain=()
lead_named "$worker_lead"
if [[ -n $named_lead ]]; then
  lead_chain=("$named_lead")
  leads_above=$(jq -r --arg lead "$named_lead" '. as $leads | def above($lead): ($leads[$lead].parent // empty) | ., above(.); above($lead)' "$HOME/.local/share/agents/current/leads.json")
  while IFS= read -r above; do
    [[ -n $above ]] && lead_chain+=("$above")
  done <<<"$leads_above"
else
  lead_chain=("$worker_lead")
  root=$(jq -r 'to_entries[] | select(.value.parent == null) | .key' "$HOME/.local/share/agents/current/leads.json" 2>/dev/null || true)
  [[ -z $root ]] || lead_chain+=("$root")
fi

approver=''
approver_id=''
approver_harness=''
identity=$(/opt/homebrew/bin/python3 "${script%/*}/agent_session.py")
approver_id=$(jq -r '.id // ""' <<<"$identity")
approver_harness=$(jq -r '.harness // ""' <<<"$identity")
approver_wire=$(jq -r '.harnessWire // ""' <<<"$identity")
[[ -n $approver_harness ]] || { echo "approve-install: the approving caller has no verified native session identity; a running lead must issue this grant." >&2; exit 1; }
approver_emitter=$(/opt/homebrew/bin/python3 "${script%/*}/agent_session.py" --hook-harness)
[[ $approver_emitter == "$approver_wire" ]] || { echo "approve-install: the caller's native harness does not match its selected identity; grant authority is unverified." >&2; exit 1; }
[[ -n $approver_id ]] || { echo "approve-install: this agent has no verified session identity" >&2; exit 1; }
[[ -n $approver_wire ]] || { echo "approve-install: this agent's actual harness is unverified" >&2; exit 1; }
session_name "$approver_id" '' "$approver_wire"
if [[ $found_harness == claude || -z $found_harness ]]; then
  spawner_of "$approver_id"
fi
approver=${found_name:-$approver_id}
approver_role=''
if [[ $found_harness == claude && -z $found_worker ]]; then
  lead_named "$found_name"
  approver_role=$named_lead
elif [[ -n $found_role && -z $found_worker ]]; then
  approver_role=$found_role
fi
allowed=''
for lead in "${lead_chain[@]}"; do
  [[ $approver_role == "$lead" ]] && allowed=1
done
scope=''
dependency_name='^(@[A-Za-z0-9._-]+/)?[A-Za-z0-9_][A-Za-z0-9._-]*(@[^/]+)?$'
dependency_url='^https://[^/]+/.*[^/]$'
if [[ -z $allowed && -n $approver_role ]] && "$resolver" resolve "$approver_id" --harness "$approver_wire" | jq -e --arg id "$approver_id" --arg harness "$approver_wire" --arg role "$approver_role" '.sessionId == $id and .harness == $harness and .registeredLead == $role and .worker != true and ($harness != "claude" or .onDuty == true)' >/dev/null; then
  for what in "$@"; do
    if [[ ! $what =~ $dependency_name && ! $what =~ $dependency_url || $what =~ \.(txt|in|toml|cfg|json|py)$ ]]; then
      echo "approve-install: ${name:-$session} works for $worker_lead, so ${approver:-this session} can approve only a named project dependency for it, not $what." >&2
      exit 1
    fi
  done
  allowed=1
  scope=dependency
fi
if [[ -z $allowed ]]; then
  approvers=$(printf '%s, ' "${lead_chain[@]}")
  echo "approve-install: ${name:-$session} works for $worker_lead, so only ${approvers%, } can approve its installs, not ${approver:-this session}." >&2
  exit 1
fi

until=$(($(date +%s) + 3600))
for what in "$@"; do
  jq -cn --arg session "$session" --arg harness "$target_harness" --arg name "$name" --arg lead "$worker_lead" --arg what "$what" --argjson until "$until" --arg by "$approver" --arg by_session "$approver_id" --arg by_harness "$approver_harness" --arg scope "$scope" \
    '{session: $session, harness: $harness, name: $name, lead: $lead, what: $what, until: $until, by: $by} + (if $by_session == "" then {} else {bySession: $by_session, byHarness: $by_harness} end) + (if $scope == "" then {} else {scope: $scope} end)' >>"$command_rules_state/install-approvals.jsonl"
done
ends=$(date -r "$until" +%H:%M)
if [[ $scope == dependency ]]; then
  echo "Approved ${name:-$session}, which works for $worker_lead, to add $* as project dependencies until $ends. Tell it to try again."
else
  echo "Approved ${name:-$session}, which works for $worker_lead, to install, remove or add $* until $ends. Tell it to try again."
fi
