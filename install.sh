#!/bin/bash
set -euo pipefail

DOTFILES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Dotfiles Setup ==="

if [[ -z ${DOTFILES_PERMISSIONS_CHECKED:-} ]]; then
  "$DOTFILES/scripts/setup/check-permissions.sh" "$DOTFILES/install.sh"
fi

sudo -v
while true; do sudo -n true; sleep 50; kill -0 "$$" || exit; done 2>/dev/null &

sudo sh -c 'echo "Defaults !tty_tickets" > /etc/sudoers.d/dotfiles-install'

sudo_local=/etc/pam.d/sudo_local
if ! grep -q '^auth[[:space:]]*sufficient[[:space:]]*pam_tid\.so' "$sudo_local" 2>/dev/null; then
  sed -e 's/^#auth/auth/' /etc/pam.d/sudo_local.template | sudo tee "$sudo_local" >/dev/null
fi

failed_steps=()
step() {
  local name=$1
  shift
  "$@" && return 0
  failed_steps+=("$name: $(printf '%q ' "$@")")
}
install_script() {
  local name=$1 url=$2 script
  shift 2
  script=$(curl -fsSL "$url") && "$@" -c "$script" && return 0
  failed_steps+=("$name: curl -fsSL $url | $*")
}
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
  [[ -d "/Applications/$app.app" ]] && step "Remove $app" sudo rm -rf "/Applications/$app.app"
done

step "Homebrew packages" "$DOTFILES/scripts/sync/apply-brewfile.sh"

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
    step "Rust components" rustup component add "${missing_components[@]}"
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
    step "cargo-binstall" cargo install cargo-binstall
    installed_crates+=$'\ncargo-binstall'
  fi
  missing_binstall=()
  for crate in "${binstall_crates[@]}"; do
    grep -qxF "$crate" <<<"$installed_crates" || missing_binstall+=("$crate")
  done
  if [[ ${#missing_binstall[@]} -gt 0 ]] && command -v cargo-binstall >/dev/null 2>&1; then
    echo "Installing cargo crates: ${missing_binstall[*]}"
    step "Cargo crates" cargo binstall -y "${missing_binstall[@]}"
  fi
  if ! grep -qxF session-guard <<<"$installed_crates"; then
    echo "Installing session-guard..."
    step "session-guard" cargo install --git https://github.com/tylerlaprade/session-guard
    if command -v session-guard >/dev/null 2>&1; then
      step "session-guard for Rex" session-guard install --terminal rex
    fi
  fi
fi

if ! command -v hx >/dev/null 2>&1; then
  echo "Installing Helix..."
  step "Helix" "$DOTFILES/scripts/sync/update-helix.sh"
fi

theme_link="$HOME/.config/helix/themes/quiet_light.toml"
if [[ ! -e "$theme_link" ]]; then
  theme_repo="$HOME/Code/helix-quiet-light-theme"
  if [[ ! -f "$theme_repo/quiet_light.toml" ]]; then
    echo "Installing Quiet Light theme..."
    mkdir -p "$(dirname "$theme_repo")"
    git clone git@github.com:tylerlaprade/helix-quiet-light-theme.git "$theme_repo" \
      || step "Quiet Light theme" git clone https://github.com/tylerlaprade/helix-quiet-light-theme.git "$theme_repo"
  fi
  if [[ -f "$theme_repo/quiet_light.toml" ]]; then
    mkdir -p "$(dirname "$theme_link")"
    ln -sf "$theme_repo/quiet_light.toml" "$theme_link"
  fi
fi

if ! command -v bun >/dev/null 2>&1; then
  echo "Installing Bun..."
  freeze_shell_configs
  install_script "Bun" https://bun.sh/install bash
fi

if ! command -v sourcery >/dev/null 2>&1 && command -v uv >/dev/null 2>&1; then
  echo "Installing Sourcery..."
  step "Sourcery" uv tool install sourcery
fi

if ! command -v claude >/dev/null 2>&1; then
  echo "Installing Claude Code..."
  freeze_shell_configs
  install_script "Claude Code" https://claude.ai/install.sh bash
fi

if ! command -v grok >/dev/null 2>&1; then
  echo "Installing Grok..."
  freeze_shell_configs
  install_script "Grok" https://x.ai/cli/install.sh bash
fi

if ! command -v codex >/dev/null 2>&1; then
  echo "Installing Codex CLI..."
  freeze_shell_configs
  install_script "Codex CLI" https://chatgpt.com/codex/install.sh env CODEX_NON_INTERACTIVE=1 sh
fi

if ! command -v agy >/dev/null 2>&1; then
  echo "Installing the Antigravity CLI..."
  # Its installer adds a PATH line to .zshrc and .zprofile even when they are read-only, so it runs in a throwaway home.
  agy_home=$(mktemp -d)
  if agy_installer=$(curl -fsSL https://antigravity.google/cli/install.sh); then
    step "Antigravity CLI" env HOME="$agy_home" bash -c "$agy_installer" agy-install --dir "$HOME/.local/bin"
  else
    failed_steps+=("Antigravity CLI: curl -fsSL https://antigravity.google/cli/install.sh")
  fi
  rm -rf "$agy_home"
fi

xcode=/Applications/Xcode.app
if [[ ! -d $xcode ]]; then
  echo "Installing Xcode from the App Store..."
  step "Xcode" mas get 497799835
fi
if [[ -d $xcode ]]; then
  step "Xcode license" sudo env DEVELOPER_DIR="$xcode/Contents/Developer" xcodebuild -license accept
  step "Xcode first launch" sudo env DEVELOPER_DIR="$xcode/Contents/Developer" xcodebuild -runFirstLaunch
fi

step "Rex" "$DOTFILES/scripts/setup/install-rex.sh"
step "Hex" "$DOTFILES/scripts/setup/install-hex.sh"

if ! gh auth status >/dev/null 2>&1; then
  echo "GitHub CLI auth required..."
  step "GitHub sign-in" gh auth login --hostname github.com --git-protocol ssh --skip-ssh-key --web --clipboard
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
step "Dotfiles links" env SKIP_DEFAULTS_SYNC=1 "$DOTFILES/scripts/sync/sync-dotfiles.sh"

echo ""
echo "Applying macOS defaults..."
step "macOS settings" "$DOTFILES/scripts/setup/apply-macos-defaults.py"

# resume_schedule.py and kanata-setup sign with this identity, which only restore.sh brings to a new Mac.
can_sign=0
signing_identities=$(security find-identity -v -p codesigning)
grep -qF '"Developer ID Application' <<<"$signing_identities" && can_sign=1

if [[ ! -x "$HOME/.opencode/bin/opencode" ]]; then
  echo "Installing OpenCode..."
  freeze_shell_configs
  install_script "OpenCode" https://opencode.ai/install bash
fi

next_steps=(
  "Xcode:              If setup could not install it, sign in to the App Store and run install.sh again; for iPhone builds, run xcodebuild -downloadPlatform iOS"
  "Apps:               Open AltTab, Homerow, Hex, Monologue and Avec once; each asks for its own permissions and starts at login after that"
  "Sign in:            Avec, Discord, Zoom, Monologue, Grok Bot, agy and coderabbit auth login; in Brave, join Brave Sync with the code from your other Mac"
  "Chrome:             Sign in, then add the Claude, ChatGPT, Avec, Muse from Meta, Refined GitHub, Knockoff and uBlock Origin Lite extensions"
  "Kanata:             If kanata-setup stopped at the Karabiner driver, allow it in Login Items & Extensions → Driver Extensions, then run install.sh again"
  "OpenCode:           Sign in to Claude Agent, OpenAI and xAI (SuperGrok) with opencode auth login; Hex's rewrite runs through them"
  "Default browser:    When macOS asks whether Brave should be the default browser, choose Use Brave"
  "Settings sync:      When macOS asks whether osascript may control System Events, allow it; the daily sync sets login items through it"
  "Lock screen:        Set Lock Screen → Require password after screen saver begins or display is turned off as on your other Mac; only your password can read or change it"
)
if [[ $can_sign -eq 1 ]]; then
  step "Kanata" "$DOTFILES/scripts/bin/kanata-setup.sh"
  if [[ -x "$HOME/.local/bin/kanata" ]]; then
    "$DOTFILES/scripts/setup/check-permissions.sh" --for "$HOME/.local/bin/kanata" "Kanata, the keyboard remapper" input-monitoring accessibility
  fi
  step "Resume Scheduler" /opt/homebrew/bin/python3 "$DOTFILES/scripts/resume_schedule.py" install
else
  next_steps+=("Signing:            The Developer ID identity is not in the keychain, so Kanata and the Resume Scheduler were not set up. Run scripts/setup/restore.sh, then install.sh again")
fi

macos_updates=$(softwareupdate --list 2>&1 | sed -n 's/.*Title: \(macOS[^,]*\),.*/\1/p' | paste -sd ',' -) || true
if [[ -n $macos_updates ]]; then
  next_steps+=("macOS update:       $macos_updates is available in Software Update, for when it suits you")
fi

case "$role" in
  agent)
    ;;
  personal)
    "$DOTFILES/scripts/setup/check-permissions.sh" --for /usr/bin/python3 "the kid trackpad lock, which blocks the trackpad while the keyboard is locked" accessibility
    ;;
  *)
    echo "install.sh has no steps for the role $role." >&2
    exit 1
    ;;
esac

launch_domain="gui/$(id -u)"
for plist in "$HOME/Library/LaunchAgents"/com.tylerlaprade.*.plist; do
  [[ -e "$plist" ]] || continue
  launchctl bootstrap "$launch_domain" "$plist" 2>/dev/null || true
done

echo ""
echo "=== Next steps ==="
printf '  - %s\n' "Sourcery auth:      sourcery login" "${next_steps[@]}"
echo ""
if [[ ${#failed_steps[@]} -gt 0 ]]; then
  echo "These steps failed. Their output is above; fix the cause, then run install.sh again:"
  printf '  - %s\n' "${failed_steps[@]}"
  exit 1
fi
echo "Done! Restart your shell."
