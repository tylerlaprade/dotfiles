#!/bin/bash
# Prints what install.sh controls on this Mac, one fact per line, so two snapshots can be compared: a second run of
# install.sh must leave every line as it was. Tools and apps are listed without versions, because install.sh upgrades
# each to its latest release and one can land between two runs. The last section is what the settings sync would still
# write, which is nothing once a run has converged.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

DOTFILES="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.opencode/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
source "$DOTFILES/scripts/sync/one-run-at-a-time.sh"

section() {
  echo "== $1"
}

section "Homebrew"
brew tap
brew list --formula
brew list --cask

section "Rust and cargo"
rustup toolchain list
rustup component list --installed
cargo install --list | sed -E 's/^([^ ]+) v[0-9].*$/\1/'

section "uv tools"
uv tool list | sed -E 's/^([^ ]+) v[0-9].*$/\1/'

section "Commands"
for command in claude codex grok agy opencode browse muse bun hx session-guard sourcery; do
  path=$(command -v "$command") || path="missing"
  if [[ -L $path ]]; then
    target=$(readlink "$path")
    [[ $target =~ ^(.*/)[0-9][0-9.]*$ ]] && target="${BASH_REMATCH[1]}<version>"
    path="$path -> $target"
  fi
  echo "$command: $path"
done

section "Apps"
for app in /Applications/*.app; do
  echo "${app##*/}"
done

section "Shell files"
for file in .zshenv .zprofile .zshrc .zlogin .zlogout .bash_profile .bashrc .profile; do
  path="$HOME/$file"
  link=""
  [[ -L $path ]] && link=" -> $(readlink "$path")"
  content="absent"
  [[ -f $path ]] && content=$(shasum -a 256 <"$path")
  echo "$file$link $content"
done

section "Links into dotfiles"
find "$HOME" -maxdepth 5 \( -path "$HOME/Library" -o -path "$HOME/Code" -o -path "$HOME/.Trash" -o -path "$HOME/.cache" \
  -o -path "$HOME/.rustup" -o -path "$HOME/.cargo/registry" -o -path "$HOME/Desktop" -o -path "$HOME/Documents" \
  -o -path "$HOME/Downloads" -o -path "$HOME/Movies" -o -path "$HOME/Music" -o -path "$HOME/Pictures" -o -path "$HOME/Public" \) -prune \
  -o -type l -lname "$DOTFILES/*" -print 2>/dev/null | sort
find "$HOME/Library/LaunchAgents" "$HOME/Library/KeyBindings" -maxdepth 1 -type l -lname "$DOTFILES/*" 2>/dev/null | sort

section "Dotfiles working tree"
git -C "$DOTFILES" status --porcelain

section "Launch agents"
role=$("$DOTFILES/scripts/bin/machine-role.sh")
launch_domain="gui/$(id -u)"
disabled_jobs=$(launchctl print-disabled "$launch_domain" 2>/dev/null) || disabled_jobs=""
for plist in "$DOTFILES"/LaunchAgents/*.plist "$DOTFILES/LaunchAgents/$role"/*.plist; do
  [[ -f $plist ]] || continue
  label=$(/usr/libexec/PlistBuddy -c 'Print :Label' "$plist")
  loaded="not loaded"
  launchctl print "$launch_domain/$label" >/dev/null 2>&1 && loaded="loaded"
  grep -qE "^[[:space:]]*\"${label//./\\.}\" => (disabled|true)$" <<<"$disabled_jobs" && loaded="$loaded, disabled"
  echo "$label $loaded"
done

section "System"
scutil --get HostName
shasum -a 256 /etc/hosts /etc/pam.d/sudo_local /etc/ssh/sshd_config.d/050-key-only.conf 2>&1
osascript -e 'output muted of (get volume settings)' 2>&1
ls /etc/sudoers.d
pmset -g custom
pmset -g | grep SleepDisabled

section "Accessibility motion preference"
defaults read-type com.apple.Accessibility ReduceMotionEnabled 2>&1 || echo "read-type exited $?"
defaults read com.apple.Accessibility ReduceMotionEnabled 2>&1 || echo "read exited $?"
defaults read com.apple.universalaccess reduceMotion 2>&1 || echo "universalaccess read exited $?"

section "Settings the sync would still write"
/usr/bin/python3 "$DOTFILES/scripts/sync/sync-macos-defaults.py" --dry-run 2>&1
"$DOTFILES/scripts/sync/sync-power.py" --dry-run 2>&1
exit
}
