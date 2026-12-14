#!/bin/bash
# Builds Dotfiles Settings Sync.app from scripts/DotfilesSettingsSync.swift into ~/Applications, signed with the Developer
# ID, unless the app there was already built from the same source. The browser settings sync runs inside it, so macOS
# asks about and remembers access to the browsers' data for this app alone (scripts/sync/browser-settings.sh).
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

dotfiles="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source="$dotfiles/scripts/DotfilesSettingsSync.swift"
app="$HOME/Applications/Dotfiles Settings Sync.app"
digest=$(shasum -a 256 "$source" | cut -d ' ' -f 1)
script="$HOME/Code/dotfiles/scripts/sync/sync-browser-local-state.py"
built=$(/usr/libexec/PlistBuddy -c 'Print :SettingsSyncSource' "$app/Contents/Info.plist" 2>/dev/null || true)
[[ $built == "$digest" && -x "$app/Contents/MacOS/DotfilesSettingsSync" ]] && exit 0

staging=$(mktemp -d)
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
clean_up() {
  local status=$?
  rm -rf "$staging"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap clean_up EXIT
bundle="$staging/Dotfiles Settings Sync.app"
mkdir -p "$bundle/Contents/MacOS"
plutil -create xml1 "$bundle/Contents/Info.plist"
for entry in \
  "CFBundleIdentifier string com.tylerlaprade.dotfiles-settings-sync" \
  "CFBundleName string Dotfiles Settings Sync" \
  "CFBundleDisplayName string Dotfiles Settings Sync" \
  "CFBundleExecutable string DotfilesSettingsSync" \
  "CFBundlePackageType string APPL" \
  "CFBundleVersion string 1" \
  "LSUIElement bool YES" \
  "SettingsSyncSource string $digest" \
  "SettingsSyncScript string $script"; do
  read -r key kind value <<<"$entry"
  plutil -insert "$key" "-$kind" "$value" "$bundle/Contents/Info.plist"
done
/usr/bin/swiftc -j 2 -warnings-as-errors -O -parse-as-library "$source" -o "$bundle/Contents/MacOS/DotfilesSettingsSync"
/usr/bin/codesign --force --sign "Developer ID Application" "$bundle"
mkdir -p "${app%/*}"
rm -rf "$app"
cp -R "$bundle" "$app"
echo "Built $app"
finished=yes
exit
}
