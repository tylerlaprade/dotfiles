#!/bin/bash
# Homebrew loads a formula, cask or command from a tap outside its own only once it is trusted, and trust is meant
# to follow a review, so this trusts only what a commit put in place: Tyler's own taps whole, and from any other tap
# each formula and cask the committed Brewfiles name as user/tap/name, by itself, as Homebrew advises. Something
# installed from another tap that no Brewfile names stays untrusted, so Homebrew skips it, and the agent ledger hears
# of it once, for a lead to add it to the Brewfile or remove it. It adds only what is not trusted yet and says each
# one, so a second run adds and files nothing. It runs on macOS's Bash 3.2, since a new Mac runs it before Homebrew's
# own Bash and Python are installed.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

dotfiles=${DOTFILES_DIR:-$HOME/Code/dotfiles}
reported_file=$HOME/.local/state/dotfiles-sync/brew-unreviewed-reported
own_taps=" tylerlaprade/tap tyler/pins "
trusted=$(brew trust --json=v1)
tapped=" $(brew tap | tr '\n' ' ') "
role=$("$dotfiles/scripts/bin/machine-role.sh")
named=$(git -C "$dotfiles" show HEAD:Brewfile)
if git -C "$dotfiles" cat-file -e "HEAD:Brewfile.$role" 2>/dev/null; then
  named+=$'\n'$(git -C "$dotfiles" show "HEAD:Brewfile.$role")
fi
named=$(sed -nE 's/^brew "([^"]+\/[^"]+\/[^"]+)".*/formula \1/p; s/^cask "([^"]+\/[^"]+\/[^"]+)".*/cask \1/p' <<<"$named")
formulae=$(brew list --formula --full-name)
casks=$(brew list --cask --full-name)

trust() {
  local kind=$1 name=$2
  grep -qF "\"$name\"" <<<"$trusted" && return 0
  brew trust "--$kind" "$name"
  echo "Trusted $kind $name"
  trusted+=$'\n'"\"$name\""
}

is_outside() {
  local name=$1 tap
  outside=0
  [[ $name == */*/* ]] || return 0
  tap=${name%/*}
  [[ $tap == homebrew/* || $own_taps == *" $tap "* ]] && return 0
  grep -qF "\"$tap\"" <<<"$trusted" && return 0
  outside=1
}

for tap in $own_taps; do
  if [[ $tapped == *" $tap "* ]]; then
    trust tap "$tap"
  fi
done
while read -r kind name; do
  [[ -z $name ]] && continue
  is_outside "$name"
  if [[ $outside -eq 1 ]]; then
    trust "$kind" "$name"
  fi
done <<<"$named"

installed=""
while read -r name; do
  [[ -n $name ]] && installed+="formula $name"$'\n'
done <<<"$formulae"
while read -r name; do
  [[ -n $name ]] && installed+="cask $name"$'\n'
done <<<"$casks"
unreviewed=""
while read -r kind name; do
  [[ -z $name ]] && continue
  is_outside "$name"
  if [[ $outside -eq 1 ]] && ! grep -qF "\"$name\"" <<<"$trusted"; then
    unreviewed+="$kind $name"$'\n'
  fi
done <<<"$installed"

reported=$(cat "$reported_file" 2>/dev/null || true)
new=""
while read -r line; do
  [[ -z $line ]] && continue
  echo "Not trusted, since no committed Brewfile names it: $line"
  grep -qxF "$line" <<<"$reported" || new+="$line"$'\n'
done <<<"$unreviewed"
if [[ -n $new ]]; then
  host=$(scutil --get LocalHostName)
  evidence="Installed from taps outside Homebrew's own and Tyler's, and named in no committed Brewfile, so Homebrew does not load or upgrade them:"$'\n'"$new"$'\n'"Add each one Tyler uses to dotfiles' Brewfile by its full name, which trusts it on the next sync, or uninstall it on $host."
  if "$dotfiles/scripts/bin/agent-ledger" feedback --as "brew trust" --project dotfiles --fit-summary \
    --evidence "$evidence" "Homebrew on $host has installs no Brewfile names, left untrusted"; then
    mkdir -p "${reported_file%/*}"
    printf '%s' "$new" >>"$reported_file"
  fi
fi
exit
}
