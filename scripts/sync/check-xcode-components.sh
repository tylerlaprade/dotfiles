#!/bin/bash
# Usage: check-xcode-components [XCODE_APP]
# Exits 1 when Xcode still has to install its own components, which needs Tyler's password. The App Store updates
# Xcode by itself and leaves that step undone, and then the first simctl command any agent runs opens a macOS password
# dialog on this Mac that nobody may see. install.sh does the step after an upgrade of its own. Run by the daily sync,
# which files what this says to the agent ledger.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail
xcodebuild="${1:-/Applications/Xcode.app}/Contents/Developer/usr/bin/xcodebuild"
[[ -x $xcodebuild ]] || exit 0
"$xcodebuild" -checkFirstLaunchStatus >/dev/null 2>&1 && exit 0
echo "Xcode was updated and its components were not, so the next simulator command on this Mac opens a macOS password dialog that nobody may see. Ask Tyler first, then run: needs-you \"Approve sudo: Xcode components\" sudo xcodebuild -runFirstLaunch" >&2
exit 1
}
