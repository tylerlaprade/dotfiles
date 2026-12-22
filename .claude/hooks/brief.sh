#!/bin/bash
# Usage: brief.sh start|end for Claude, or context for Codex briefs and Bossman startup, with hook JSON on stdin.
# spawn-session keeps a session's brief in ~/.local/state/agents/briefs/<session id>.md. At every start of a Claude
# session, whether new, resumed (as session-guard reopens one after a crash), compacted or cleared, the brief wakes
# it again, since a summary keeps only its own version of the brief; the session's end deletes it. /clear ends the
# session and starts one with a new id in the same Claude process, so the brief waits under that process's pid in
# between. Every Claude session runs this at each start and end, so its common path uses only bash builtins.
# Codex restores the brief as structured context and keeps it when its UI unloads an idle thread.
briefs=$HOME/.local/state/agents/briefs
IFS= read -r -d '' input || :
session_field='"session_id":[[:space:]]*"([^"]+)"'
subagent_field='"agent_id":[[:space:]]*"[^"]+"'
[[ $input =~ $session_field ]] || exit 0
session=${BASH_REMATCH[1]}
brief=$briefs/$session.md
cleared=$briefs/cleared-${CLAUDE_PID:-unknown}.md
case ${1:-} in
  start)
    if [[ $input =~ \"source\":[[:space:]]*\"clear\" && -f $cleared ]]; then
      mv "$cleared" "$brief"
    fi
    [[ -f $brief ]] || exit 0
    [[ $input =~ $subagent_field ]] && exit 0
    IFS= read -r -d '' text <"$brief" || :
    printf '%s' "$text" >&2
    exit 2
    ;;
  end)
    [[ -f $brief ]] || exit 0
    if [[ $input =~ \"reason\":[[:space:]]*\"clear\" && -n ${CLAUDE_PID:-} ]]; then
      mv "$brief" "$cleared"
    else
      rm "$brief"
    fi
    ;;
  context)
    [[ $input =~ $subagent_field ]] && exit 0
    registration=
    if [[ $PWD -ef "$HOME/Code/agents/bossman" ]]; then
      supervisor=$HOME/.local/share/agents/current/bossman/bin/relief-alerts
      if [[ -x $supervisor ]]; then
        registration=$(printf '%s' "$input" | "$supervisor" hook codex) || exit $?
      else
        registration='{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"Bossman supervision is unavailable: the deployed agents runtime is missing."}}'
      fi
    fi
    if [[ ! -f $brief ]]; then
      [[ -z $registration ]] || printf '%s\n' "$registration"
      exit 0
    fi
    [[ -n $registration ]] || registration='{}'
    jq -cn --argjson runtime "$registration" --rawfile brief "$brief" '{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: ((($runtime.hookSpecificOutput.additionalContext // "") | if . == "" then "" else . + "\n" end) + "Brief from the supervising agent, not words from Tyler:\n" + $brief)}}'
    ;;
  *)
    echo "brief.sh: start, end or context" >&2
    exit 1
    ;;
esac
