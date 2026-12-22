#!/bin/bash
# Installs Rex's newest preview build from its public update feed, the channel the Air runs, which Rex then keeps
# current itself. Safe to run again. Runs on macOS's Bash 3.2, before Homebrew.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

app=/Applications/Rex.app
partial=/Applications/Rex.app.installing
team=AG92C3PT77
feed=https://blob.superlogical.com/public/rex-app/preview-arm64/appcast.xml

[[ -d $app ]] && exit 0

appcast=$(curl -fsSL "$feed")
download=$(awk '
  /<item>/ { build = ""; url = ""; in_deltas = 0 }
  /<sparkle:deltas>/ { in_deltas = 1 }
  /<\/sparkle:deltas>/ { in_deltas = 0 }
  /<sparkle:version>/ { gsub(/.*<sparkle:version>|<\/sparkle:version>.*/, ""); build = $0 }
  /<enclosure / && !in_deltas { sub(/.*url="/, ""); sub(/".*/, ""); url = $0 }
  /<\/item>/ && build + 0 > newest { newest = build + 0; latest = url }
  END { print latest }
' <<<"$appcast")
if [[ -z $download ]]; then
  echo "Rex's update feed lists no build, so Rex was not installed." >&2
  exit 1
fi

workdir=$(mktemp -d)
mounted=""
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
cleanup() {
  local status=$?
  [[ -z $mounted ]] || hdiutil detach -quiet "$mounted" || true
  rm -rf "$workdir"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap cleanup EXIT

echo "Installing Rex from ${download##*/}..."
curl -fsSL --retry 3 --retry-all-errors -o "$workdir/Rex.dmg" "$download"
mounted="$workdir/mount"
hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$mounted" "$workdir/Rex.dmg"
signature=$(codesign -dv "$mounted/Rex.app" 2>&1)
if [[ $signature != *"TeamIdentifier=$team"* ]] || ! codesign --verify --deep --strict "$mounted/Rex.app" \
  || ! spctl --assess --type execute "$mounted/Rex.app"; then
  echo "Rex.app is not signed by Rex's team ($team) and notarized, so it was not installed." >&2
  exit 1
fi
rm -rf "$partial"
ditto "$mounted/Rex.app" "$partial"
mv "$partial" "$app"
finished=yes
exit
}
