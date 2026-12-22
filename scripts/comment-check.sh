#!/bin/sh
# Git's commit-msg hook for every repository (hook.comment-check in .gitconfig). A commit that carries an agent trailer,
# which agent-trailers.sh added, has its staged diff checked for added comments by comment_check.py, then private-strings-check.sh checks it for private strings. A commit Tyler
# makes by hand has neither trailer and is never checked, and this script finds that out without starting Python.
by_agent=no
while IFS= read -r line; do
  case $line in
    "Agent-Session: "* | "Agent-Harness: "*)
      by_agent=yes
      break
      ;;
    *) ;;
  esac
done <"$1"
[ "$by_agent" = yes ] || exit 0
"${0%/*}/comment_check.py" || exit 1
exec "${0%/*}/private-strings-check.sh" "$1"
