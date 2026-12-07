#!/bin/bash
# Installs what the Brewfile and this Mac's role Brewfile list and this Mac lacks. Upgrades are upgrade-tools.sh's,
# which install.sh runs first.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{

set -euo pipefail

_source="${BASH_SOURCE[0]}"
while [[ -L "$_source" ]]; do
  _source="$(readlink "$_source")"
done
DOTFILES="$(cd "$(dirname "$_source")/../.." && pwd)"

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export NONINTERACTIVE=1
export HOMEBREW_NO_AUTO_UPDATE=1

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is not installed. Run install.sh once on this machine." >&2
  exit 1
fi

role=$("$DOTFILES/scripts/bin/machine-role.sh")
brewfiles=("$DOTFILES/Brewfile")
[[ -f "$DOTFILES/Brewfile.$role" ]] && brewfiles+=("$DOTFILES/Brewfile.$role")
brewfile=$(cat "${brewfiles[@]}")

echo "Applying ${brewfiles[*]##*/}..."
# Bare `tap "user/repo"` lines are remote taps. What Homebrew loads from them is refused until trusted, and that
# trust is per machine.
while IFS= read -r tap; do
  [[ -z "$tap" ]] && continue
  brew tap "$tap"
done < <(grep -E '^tap "[^"]+"$' <<<"$brewfile" | sed -E 's/^tap "([^"]+)"$/\1/' || true)
DOTFILES_DIR="$DOTFILES" "$DOTFILES/scripts/sync/trust-brew-taps.sh"

brew bundle --no-upgrade --file=- <<<"$brewfile"
exit
}
