#!/bin/bash
# Usage: trust-brew-taps.sh [BREWFILE...]
# Homebrew loads a formula, cask or command from a tap outside its own only once it is trusted. This trusts Tyler's own
# taps whole, and from any other tap each formula and cask by itself, as Homebrew advises: those the Brewfiles given
# name as user/tap/name, and those installed, so their upgrades go on. It adds only what is not trusted yet and says
# each one, so a second run adds nothing. It runs on macOS's Bash 3.2, since a new Mac runs it before Homebrew's
# own Bash and Python are installed.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

own_taps=" tylerlaprade/tap tyler/pins "
trusted=$(brew trust --json=v1)
tapped=" $(brew tap | tr '\n' ' ') "

trust() {
  local kind=$1 name=$2
  grep -qF "\"$name\"" <<<"$trusted" && return 0
  brew trust "--$kind" "$name"
  echo "Trusted $kind $name"
  trusted+=$'\n'"\"$name\""
}

for tap in $own_taps; do
  [[ $tapped == *" $tap "* ]] && trust tap "$tap"
done

trust_item() {
  local kind=$1 name=$2 tap
  [[ $name == */*/* ]] || return 0
  tap=${name%/*}
  [[ $tap == homebrew/* || $own_taps == *" $tap "* ]] && return 0
  grep -qF "\"$tap\"" <<<"$trusted" && return 0
  trust "$kind" "$name"
}

named=""
for brewfile in "$@"; do
  named+=$(sed -nE 's/^brew "([^"]+)".*/formula \1/p; s/^cask "([^"]+)".*/cask \1/p' "$brewfile")$'\n'
done
formulae=$(brew list --formula --full-name)
casks=$(brew list --cask --full-name)
while read -r kind name; do
  trust_item "$kind" "$name"
done <<<"$named"
while read -r name; do
  trust_item formula "$name"
done <<<"$formulae"
while read -r name; do
  trust_item cask "$name"
done <<<"$casks"
exit
}
