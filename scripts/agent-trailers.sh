#!/bin/sh
# Git's prepare-commit-msg hook for every repository (hook.agent-trailers in .gitconfig). A commit Tyler makes
# without a supported native shell marker ends here without starting Python. A failure to add the
# trailers is reported and never stops the commit.
[ -n "$CLAUDE_PID$CODEX_THREAD_ID$GROK_SESSION_ID$OPENCODE_PID$MUSE_SESSION_ID" ] || exit 0
"${0%/*}/agent-trailers.py" "$@" || echo "agent-trailers: could not add the agent trailers; committing without them" >&2
exit 0
