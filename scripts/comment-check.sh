#!/bin/sh
# Git's commit-msg hook for every repository (hook.comment-check in .gitconfig). A commit that carries an agent trailer,
# which agent-trailers.sh added, has its staged diff checked for added comments by comment_check.py, then private-strings-check.sh checks it for private strings, and approve-code.py checks that code Sonnet or Haiku wrote was reviewed. A commit Tyler
# makes by hand has neither trailer and is never checked, and this script finds that out without starting Python.
by_agent=no
author=unsigned
while IFS= read -r line; do
  case $line in
    "Agent-Session: "* | "Agent-Harness: "*)
      by_agent=yes
      [ "$line$author" != "Agent-Harness: Claude Codeunsigned" ] || author=unsigned-claude
      ;;
    [Cc]o-[Aa]uthored-[Bb]y:*[Ss]onnet* | [Cc]o-[Aa]uthored-[Bb]y:*[Hh]aiku*) author=weak ;;
    [Cc]o-[Aa]uthored-[Bb]y:*[Cc]laude*) [ "$author" = weak ] || author=strong ;;
    *) ;;
  esac
done <"$1"
[ "$by_agent" = yes ] || exit 0
"${0%/*}/comment_check.py" || exit 1
case $author in
  strong | unsigned) exec "${0%/*}/private-strings-check.sh" "$1" ;;
  weak) check=--check ;;
  unsigned-claude) check=--check-unsigned ;;
  *) echo "comment-check: $author has no handling" >&2; exit 1 ;;
esac
"${0%/*}/private-strings-check.sh" "$1" || exit 1
exec "${0%/*}/approve-code.py" "$check" "$1"
