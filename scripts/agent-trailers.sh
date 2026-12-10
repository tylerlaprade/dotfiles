#!/bin/sh
# Git's prepare-commit-msg hook for every repository (hook.agent-trailers in .gitconfig). A commit Tyler makes
# gets its native actor from the shared identity reader, including exact process-bound native sessions.
# A failure to add the trailers is reported and never stops the commit.
"${0%/*}/agent-trailers.py" "$@" || echo "agent-trailers: could not add the agent trailers; committing without them" >&2
exit 0
