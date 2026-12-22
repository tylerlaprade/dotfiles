#!/bin/bash
# Usage: shell-lint.sh
# Runs ShellCheck under the shared policy in .shellcheckrc on every tracked script it can read: those whose first line
# names sh or bash, as a shebang or as the "shellcheck shell=" line of a sourced file. It cannot read zsh.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit
git ls-files -z | while IFS= read -r -d '' file; do
  [[ -f $file && ! -L $file ]] || continue
  first_line=
  IFS= read -r first_line 2>/dev/null <"$file"
  if [[ $first_line =~ ^\#\!.*(/|[[:space:]])(ba)?sh([[:space:]]|$) || $first_line =~ ^\#\ shellcheck\ shell=(ba)?sh$ ]]; then
    printf '%s\0' "$file"
  fi
done | xargs -0 -P 4 -n 8 shellcheck
