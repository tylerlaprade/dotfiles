#!/bin/bash
# Usage: brief.sh start|end, as Claude Code's SessionStart and SessionEnd hook, with the hook's JSON on stdin.
# spawn-session keeps a session's brief in ~/.local/state/agents/briefs/<session id>.md. At every start of that
# session, whether new, resumed (as session-guard reopens one after a crash), compacted or cleared, the brief wakes
# it again, since a summary keeps only its own version of the brief; the session's end deletes it. /clear ends the
# session and starts one with a new id in the same Claude process, so the brief waits under that process's pid in
# between. Every Claude session runs this at each start and end, so its common path uses only bash builtins.
briefs=$HOME/.local/state/agents/briefs
IFS= read -r -d '' input || :
session_field='"session_id":[[:space:]]*"([^"]+)"'
[[ $input =~ $session_field ]] || exit 0
brief=$briefs/${BASH_REMATCH[1]}.md
cleared=$briefs/cleared-${CLAUDE_PID:-unknown}.md
case ${1:-} in
  start)
    if [[ $input =~ \"source\":[[:space:]]*\"clear\" && -f $cleared ]]; then
      mv "$cleared" "$brief"
    fi
    [[ -f $brief ]] || exit 0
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
  *)
    echo "brief.sh: start or end" >&2
    exit 1
    ;;
esac
