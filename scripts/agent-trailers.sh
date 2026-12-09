#!/bin/sh
# Git's prepare-commit-msg hook for every repository (hook.agent-trailers in .gitconfig). A commit Tyler makes
# himself, with no agent harness's mark in its environment, ends here without starting Python. A failure to add the
# trailers is reported and never stops the commit.
[ -n "$CLAUDE_PID$CODEX_THREAD_ID$GROK_SESSION_ID$OPENCODE_PID$ANTIGRAVITY_CONVERSATION_ID$MUSE_SESSION_ID" ] || exit 0
"${0%/*}/agent-trailers.py" "$@" || echo "agent-trailers: could not add the agent trailers; committing without them" >&2
exit 0
