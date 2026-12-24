#!/bin/bash
# Sourced by the daily sync. Nobody reads that job's log, so a step that fails there goes to the agent ledger as
# feedback: reported_step runs a step and reports what it said, and report_once files any other finding.
# One step has at most one open report on each Mac. The same words are never filed twice. Other words go on the open
# report as a note, and only from a whole sync, because the settings watcher runs each minute and once filed one
# refused setting 152 times, each with its own timestamp. Once the report is closed, the next failure files a new one.
# A dropped connection to GitHub mends itself by the next run, so a step reports one only when it drops twice in a row.
# Reads DOTFILES and settings_only from the caller. A record holds the last words' fingerprint, blank while the step
# succeeds, and the report's URL.
reported="$HOME/.local/state/dotfiles-sync/reported"
report_once() {
  local name=$1 summary=$2 evidence=$3 ledger="${DOTFILES:?}/scripts/bin/agent-ledger" fingerprint known="" url="" state
  fingerprint=$(shasum -a 256 <<<"$evidence")
  [[ -f "$reported/$name" ]] && { IFS= read -r known; IFS= read -r url; } <"$reported/$name"
  [[ $known == "$fingerprint" ]] && return 0
  if [[ -n $url ]]; then
    state=$(gh issue view "$url" --json state --jq .state) || state=unknown
    if [[ $state != CLOSED ]]; then
      echo "$name fails with new words, and its report is still open: $url" >&2
      [[ $state == OPEN && ${settings_only:-0} -eq 0 ]] || return 0
      "$ledger" update --as "daily sync" "${url##*/}" "It now says:"$'\n'"$evidence" >&2 || return 0
      printf '%s\n%s\n' "$fingerprint" "$url" >"$reported/$name"
      return 0
    fi
  fi
  if url=$("$ledger" feedback --as "daily sync" --project dotfiles --fit-summary --evidence "$evidence" "$summary"); then
    mkdir -p "$reported"
    printf '%s\n%s\n' "$fingerprint" "$url" >"$reported/$name"
    echo "$url" >&2
  fi
}
report_cleared() {
  local url=""
  [[ -f "$reported/$1" ]] || return 0
  { IFS= read -r _; IFS= read -r url; } <"$reported/$1"
  if [[ -n $url ]]; then
    printf '\n%s\n' "$url" >"$reported/$1"
  else
    rm -f "$reported/$1"
  fi
}
dropped_connection='Connection (reset|closed|timed out)|Operation timed out|Broken pipe|unexpected disconnect|Could not resolve host'
reported_step() {
  local name=$1 errors status said host
  shift
  errors=$(mktemp)
  "$@" 2>"$errors"
  status=$?
  said=$(<"$errors")
  rm -f "$errors"
  [[ -n $said ]] && printf '%s\n' "$said" >&2
  if [[ $status -eq 0 ]]; then
    rm -f "$reported/$name.dropped"
    report_cleared "$name"
    return 0
  fi
  if [[ $said =~ $dropped_connection && ! -f "$reported/$name.dropped" ]]; then
    mkdir -p "$reported"
    touch "$reported/$name.dropped"
    echo "$name lost its connection, so it waits for the next run and is reported if that one drops too." >&2
    return 0
  fi
  host=$(scutil --get LocalHostName)
  report_once "$name" "The daily sync on $host: $name failed" "${said:-It printed nothing and exited $status.}"
}
