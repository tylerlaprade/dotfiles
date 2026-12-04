#!/bin/bash
# Brings every installed tool to its latest release: Homebrew and what it installed, Rust, the crates cargo installed,
# uv's tools, Bun, and the agent CLIs through their own updaters. It installs nothing new; install.sh does that. Each
# updater runs under keep-shell-files.sh. Run by install.sh and by the daily sync. Ends with each updater that failed
# on stderr, and exits 1 if any did.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

_source="${BASH_SOURCE[0]}"
while [[ -L "$_source" ]]; do
  _source="$(readlink "$_source")"
done
DOTFILES="$(cd "$(dirname "$_source")/../.." && pwd)"
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.opencode/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Homebrew asks nothing; a cask that needs sudo fails here and is listed.
export NONINTERACTIVE=1

failed=()
upgrade() {
  local name=$1
  shift
  command -v "$1" >/dev/null 2>&1 || return 0
  echo "--- $name: $*"
  "$DOTFILES/scripts/setup/keep-shell-files.sh" "$name" "$@" 2>&1 || failed+=("$name: $*")
}

if command -v brew >/dev/null 2>&1; then
  # Homebrew and its taps are public, and come over HTTPS without the global git config's SSH rule, which a Mac whose
  # SSH key is not on GitHub yet cannot use.
  upgrade "Homebrew" env GIT_CONFIG_GLOBAL=/dev/null brew update --quiet
fi
# Casks marked auto_updates update themselves, so Homebrew leaves them alone here.
upgrade "Homebrew packages" brew upgrade
upgrade "Rust" rustup update
if command -v cargo-install-update >/dev/null 2>&1; then
  # The crates cargo installed from git are public, and come over HTTPS without the global git config's SSH rule.
  upgrade "Cargo crates" env GIT_CONFIG_GLOBAL=/dev/null "$DOTFILES/scripts/bin/heavy" cargo install-update --all --git
fi
upgrade "uv tools" uv tool upgrade --all
upgrade "Bun" bun upgrade
upgrade "Claude Code" claude update
upgrade "Codex" codex update
upgrade "Grok" grok update
upgrade "Antigravity" agy update
upgrade "OpenCode" opencode upgrade

if [[ ${#failed[@]} -gt 0 ]]; then
  echo "These upgrades failed; their output is above:" >&2
  printf '  %s\n' "${failed[@]}" >&2
  exit 1
fi
exit
}
