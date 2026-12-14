#!/bin/bash
{
set -euo pipefail

source_file="${BASH_SOURCE[0]%/*}/spotlight-privacy.m"
state="${XDG_STATE_HOME:-$HOME/.local/state}/dotfiles-sync"
helper="$state/spotlight-privacy"
if [[ ! -x $helper || $source_file -nt $helper ]]; then
  mkdir -p "$state"
  staging=$(mktemp -d "$state/spotlight.XXXXXX")
  finished=no
  # macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
  clean_up() {
    local status=$?
    rm -rf -- "$staging"
    [[ $status != 0 || $finished == yes ]] || exit 1
  }
  trap clean_up EXIT
  /usr/bin/clang -fobjc-arc -Wall -Wextra -Werror -framework Foundation -framework CoreServices \
    "$source_file" -o "$staging/spotlight-privacy"
  mv -f "$staging/spotlight-privacy" "$helper"
fi

if [[ ${1:-} == --list ]]; then
  "$helper"
else
  "$helper" \
    "$HOME/Code" \
    "$HOME/Library/Developer/Xcode/DerivedData" \
    "$HOME/Library/Caches/qg-release-target" \
    "$HOME/Library/Caches/ms-playwright"
fi
finished=yes
exit
}
