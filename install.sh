#!/bin/bash
set -euo pipefail

DOTFILES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Dotfiles Setup ==="

sudo -v
while true; do sudo -n true; sleep 50; kill -0 "$$" || exit; done 2>/dev/null &

sudo sh -c 'echo "Defaults !tty_tickets" > /etc/sudoers.d/dotfiles-install'

failed=0
freeze_shell=0
freeze_shell_configs() {
  [[ $freeze_shell -eq 1 ]] && return 0
  local f
  for f in "$HOME/.zshrc" "$HOME/.zshenv" "$HOME/.zprofile"; do
    [[ -e "$f" ]] && chmod a-w "$f" 2>/dev/null || true
  done
  freeze_shell=1
}
thaw_shell_configs() {
  [[ $freeze_shell -eq 0 ]] && return 0
  local f
  for f in "$HOME/.zshrc" "$HOME/.zshenv" "$HOME/.zprofile"; do
    [[ -e "$f" ]] && chmod u+w "$f" 2>/dev/null || true
  done
}
cleanup() {
  thaw_shell_configs
  sudo rm -f /etc/sudoers.d/dotfiles-install
}
trap cleanup EXIT

# A hostname that flips breaks GPG's stale-lock reclamation (a dead-process lock
# is only auto-broken when its recorded hostname matches the current one).
if ! scutil --get HostName &>/dev/null; then
  local_host_name=$(scutil --get LocalHostName)
  sudo scutil --set HostName "$local_host_name"
fi

role=$("$DOTFILES/scripts/bin/machine-role.sh")
echo "Setting up this Mac for the $role role."

if ! command -v brew >/dev/null 2>&1; then
  echo "Installing Homebrew..."
  homebrew_installer=$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)
  /bin/bash -c "$homebrew_installer"
  homebrew_env=$(/opt/homebrew/bin/brew shellenv)
  eval "$homebrew_env"
fi

export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# One-time on a new Mac. A later install of one of these on one machine should stay.
for app in GarageBand iMovie Keynote Numbers Pages; do
  [[ -d "/Applications/$app.app" ]] && sudo rm -rf "/Applications/$app.app"
done

"$DOTFILES/scripts/sync/apply-brewfile.sh" || failed=1

if ! command -v rustup >/dev/null 2>&1; then
  echo "Installing Rust..."
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal
fi
if command -v rustup >/dev/null 2>&1; then
  rustup set profile minimal >/dev/null
  installed_components=$(rustup component list --installed 2>/dev/null || true)
  missing_components=()
  for component in rust-analyzer rustfmt clippy; do
    grep -q "^${component}" <<<"$installed_components" || missing_components+=("$component")
  done
  if [[ ${#missing_components[@]} -gt 0 ]]; then
    echo "Adding Rust components: ${missing_components[*]}"
    rustup component add "${missing_components[@]}" || failed=1
  fi
  mkdir -p "$HOME/.local/share/zsh/site-functions"
  rustup completions zsh cargo >"$HOME/.local/share/zsh/site-functions/_cargo"
fi

binstall_crates=(
  cargo-insta
  cargo-update
  commit-fix
)
if command -v cargo >/dev/null 2>&1; then
  installed_crates=$(cargo install --list 2>/dev/null | awk '{print $1}')
  if ! grep -qxF cargo-binstall <<<"$installed_crates"; then
    echo "Installing cargo-binstall..."
    cargo install cargo-binstall || failed=1
    installed_crates+=$'\ncargo-binstall'
  fi
  missing_binstall=()
  for crate in "${binstall_crates[@]}"; do
    grep -qxF "$crate" <<<"$installed_crates" || missing_binstall+=("$crate")
  done
  if [[ ${#missing_binstall[@]} -gt 0 ]] && command -v cargo-binstall >/dev/null 2>&1; then
    echo "Installing cargo crates: ${missing_binstall[*]}"
    cargo binstall -y "${missing_binstall[@]}" || failed=1
  fi
  if ! grep -qxF session-guard <<<"$installed_crates"; then
    echo "Installing session-guard..."
    if cargo install --git https://github.com/tylerlaprade/session-guard; then
      session-guard install --terminal rex || failed=1
    else
      failed=1
    fi
  fi
fi

if ! command -v hx >/dev/null 2>&1; then
  echo "Installing Helix..."
  "$DOTFILES/scripts/sync/update-helix.sh" || failed=1
fi

theme_link="$HOME/.config/helix/themes/quiet_light.toml"
if [[ ! -e "$theme_link" ]]; then
  theme_repo="$HOME/Code/helix-quiet-light-theme"
  if [[ ! -f "$theme_repo/quiet_light.toml" ]]; then
    echo "Installing Quiet Light theme..."
    mkdir -p "$(dirname "$theme_repo")"
    git clone git@github.com:tylerlaprade/helix-quiet-light-theme.git "$theme_repo" \
      || git clone https://github.com/tylerlaprade/helix-quiet-light-theme.git "$theme_repo" \
      || failed=1
  fi
  if [[ -f "$theme_repo/quiet_light.toml" ]]; then
    mkdir -p "$(dirname "$theme_link")"
    ln -sf "$theme_repo/quiet_light.toml" "$theme_link"
  fi
fi

if ! command -v bun >/dev/null 2>&1; then
  echo "Installing Bun..."
  freeze_shell_configs
  curl -fsSL https://bun.sh/install | bash || failed=1
fi

if ! command -v sourcery >/dev/null 2>&1 && command -v uv >/dev/null 2>&1; then
  echo "Installing Sourcery..."
  uv tool install sourcery || failed=1
fi

if ! command -v claude >/dev/null 2>&1; then
  echo "Installing Claude Code..."
  freeze_shell_configs
  curl -fsSL https://claude.ai/install.sh | bash || failed=1
fi

if ! command -v grok >/dev/null 2>&1; then
  echo "Installing Grok..."
  freeze_shell_configs
  curl -fsSL https://x.ai/cli/install.sh | bash || failed=1
fi

if ! command -v codex >/dev/null 2>&1; then
  echo "Installing Codex CLI..."
  freeze_shell_configs
  curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh || failed=1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "GitHub CLI auth required..."
  gh auth login --hostname github.com --git-protocol ssh --skip-ssh-key --web --clipboard
fi

while IFS= read -r entry || [[ -n "$entry" ]]; do
  [[ -z "$entry" ]] && continue
  grep -qxF "$entry" /etc/hosts || echo "$entry" | sudo tee -a /etc/hosts >/dev/null
done < "$DOTFILES/scripts/setup/hosts"

if [[ -f "$HOME/.npmrc" && ! -L "$HOME/.npmrc" ]]; then
  rm "$HOME/.npmrc"
fi
for f in gpg.conf gpg-agent.conf dirmngr.conf; do
  [[ -f "$HOME/.gnupg/$f" && ! -L "$HOME/.gnupg/$f" ]] && rm "$HOME/.gnupg/$f"
done

echo "Syncing dotfiles..."
SKIP_DEFAULTS_SYNC=1 "$DOTFILES/scripts/sync/sync-dotfiles.sh"

echo ""
echo "Applying macOS defaults..."
"$DOTFILES/scripts/setup/apply-macos-defaults.py"

# resume_schedule.py and kanata-setup sign with this identity, which only restore.sh brings to a new Mac.
can_sign=0
signing_identities=$(security find-identity -v -p codesigning)
grep -qF '"Developer ID Application' <<<"$signing_identities" && can_sign=1

case "$role" in
  agent)
    next_steps=(
      "Xcode:              Install the version in Fondly's DISTRIBUTION.md, open it once, then run xcodebuild -downloadPlatform iOS"
      "By hand:            Install Rex Beta from its invite, agy, and coderabbit; the sync adds Rex's login item"
      "Chrome:             Install the Claude and ChatGPT extensions"
      "ChatGPT:            Sign in, then pair the phone for Codex in Settings > Connections > Control this Mac or PC, and keep the Mac awake there"
      "Ghostty:            Not installed, so Queenspawn's game theater pane will not open (brew install --cask ghostty)"
    )
    ;;
  personal)
    if [[ $can_sign -eq 1 ]]; then
      "$DOTFILES/scripts/bin/kanata-setup.sh" || failed=1
    fi
    if [[ ! -x "$HOME/.opencode/bin/opencode" ]]; then
      echo "Installing OpenCode..."
      freeze_shell_configs
      curl -fsSL https://opencode.ai/install | bash || failed=1
    fi
    next_steps=(
      "Kanata:             Allow ~/.local/bin/kanata in Input Monitoring and Accessibility, and the Karabiner driver in Login Items & Extensions → Driver Extensions"
      "Kid trackpad lock:  Allow python3 (/usr/bin/python3) in Accessibility"
      "By hand:            Install Rex Beta from its invite, Avec, and Hex; the sync adds their login items"
      "OpenCode:           Sign in to Claude Agent, OpenAI and xAI (SuperGrok) with opencode auth login; Hex's rewrite runs through them"
    )
    ;;
  *)
    echo "install.sh has no steps for the role $role." >&2
    exit 1
    ;;
esac
if [[ $can_sign -eq 1 ]]; then
  /opt/homebrew/bin/python3 "$DOTFILES/scripts/resume_schedule.py" install || failed=1
else
  next_steps+=("Signing:            The Developer ID identity is not in the keychain, so nothing was signed. Run scripts/setup/restore.sh, then the step it names")
fi

launch_domain="gui/$(id -u)"
for plist in "$HOME/Library/LaunchAgents"/com.tylerlaprade.*.plist; do
  [[ -e "$plist" ]] || continue
  launchctl bootstrap "$launch_domain" "$plist" 2>/dev/null || true
done

echo ""
echo "=== Next steps ==="
printf '  - %s\n' "Sourcery auth:      sourcery login" "${next_steps[@]}"
echo ""
if [[ $failed -ne 0 ]]; then
  echo "Some install steps failed."
  exit 1
fi
echo "Done! Restart your shell."
