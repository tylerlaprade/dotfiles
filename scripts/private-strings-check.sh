#!/bin/sh
# Run by comment-check.sh, Git's commit-msg hook for every repository, so a snapshot that has this script has the hook that runs it. A commit that carries an agent
# trailer, which agent-trailers.sh added, goes to private_strings_check.py, which refuses it when the repository is
# public and the commit message or its staged diff holds a private string. A commit Tyler makes by hand has neither
# trailer and is never checked, and this script finds that out without starting Python.
grep -Eq '^Agent-(Session|Harness): ' "$1" || exit 0
exec "${0%/*}/private_strings_check.py" "$1"
