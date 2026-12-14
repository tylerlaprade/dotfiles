#!/bin/bash
# Installs Hex from its dev channel, the build the Air runs, which then keeps itself current. The Homebrew
# cask tracks only the stable channel. Safe to run again.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

app=/Applications/Hex.app
team=5NZ4Q7NXJ4

if [[ ! -d $app ]]; then
  manifest=$(curl -fsSL https://anoma.ly/release/hex/desktop/dev.json)
  version=$(jq -r '.release.version' <<<"$manifest")
  download=$(jq -r '.release.targets["macos-arm64"].url' <<<"$manifest")
  checksum=$(jq -r '.release.targets["macos-arm64"].sha256' <<<"$manifest")
  workdir=$(mktemp -d)
  finished=no
  # macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
  clean_up() {
    local status=$?
    rm -rf "$workdir"
    [[ $status != 0 || $finished == yes ]] || exit 1
  }
  trap clean_up EXIT
  echo "Installing Hex $version..."
  curl -fsSL --retry 3 --retry-all-errors -o "$workdir/Hex.zip" "https://anoma.ly$download"
  downloaded=$(shasum -a 256 "$workdir/Hex.zip")
  if [[ ${downloaded%% *} != "$checksum" ]]; then
    echo "Hex.zip does not match the checksum Hex published, so it was not installed." >&2
    exit 1
  fi
  ditto -x -k "$workdir/Hex.zip" "$workdir"
  signature=$(codesign -dv "$workdir/Hex.app" 2>&1)
  if [[ $signature != *"TeamIdentifier=$team"* ]] || ! codesign --verify --deep --strict "$workdir/Hex.app" \
    || ! spctl --assess --type execute "$workdir/Hex.app"; then
    echo "Hex.app is not signed by Hex's team ($team) and notarized, so it was not installed." >&2
    exit 1
  fi
  ditto "$workdir/Hex.app" "$app"
fi
finished=yes
exit
}
