#!/bin/bash
{
set -euo pipefail

source_file="${BASH_SOURCE[0]%/*}/spotlight-privacy.m"
state="${XDG_STATE_HOME:-$HOME/.local/state}/dotfiles-sync"
helper="$state/spotlight-privacy"
if [[ ! -x $helper || $source_file -nt $helper ]]; then
  mkdir -p "$state"
  staging=$(mktemp -d "$state/spotlight.XXXXXX")
  trap 'rm -rf -- "$staging"' EXIT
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
exit
}
