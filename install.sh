#!/bin/bash
# Sets up this Mac, or brings it up to date, and is safe to run again on any Mac at any time: it installs what is
# missing, upgrades everything to its latest release, keeps the settings already live, and ends with what needs Tyler.
# Each step that waits on Tyler goes through needs-you, which shows it to him in its own tab in Rex's "Needs you"
# session only while it waits; with nowhere to show it, the run asks nothing and lists those steps instead. macOS
# updates are Tyler's to start.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -euo pipefail

DOTFILES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# A step that does what the daily sync does runs through this, so the two take turns for that step alone, and a wait
# on Tyler elsewhere in the run holds up no sync.
take_turns="$DOTFILES/scripts/sync/one-run-at-a-time.sh"

echo "=== Dotfiles Setup ==="

needs_you="$DOTFILES/scripts/bin/needs-you.sh"
# needs-you's status for a step Tyler left for later, such as by closing its tab.
later=75
asks_tyler=$("$needs_you" --where)
case $asks_tyler in
  here)
    ;;
  tab)
    echo "Each step that waits on you opens its own tab in Rex's \"Needs you\" session, which closes when the step is done."
    ;;
  nowhere)
    echo "No terminal or Rex app here can show you a step, so install.sh asks nothing: what needs you is listed at the end."
    ;;
  *)
    echo "install.sh has no handling for the place $asks_tyler that needs-you named." >&2
    exit 1
    ;;
esac
touch_id_sudo=0
grep -q '^auth[[:space:]]*sufficient[[:space:]]*pam_tid\.so' /etc/pam.d/sudo_local 2>/dev/null && touch_id_sudo=1
if [[ $asks_tyler == nowhere ]] && ! sudo -n true 2>/dev/null && [[ $touch_id_sudo -eq 0 || -n ${SSH_CONNECTION:-} ]]; then
  echo "sudo cannot ask here: there is no terminal for a password, and no Touch ID for sudo in this session."
  echo "Each step that needs it, such as a cask that installs a package, fails and is listed at the end."
  echo "Run install.sh once in a terminal on this Mac; it sets up Touch ID for sudo."
fi

# A Mac this setup has never run on has no sync state yet.
first_setup=0
[[ -d "$HOME/.local/state/dotfiles-sync" ]] || first_setup=1
# The settings files this run's syncs write are listed where the daily sync finds them, so its next run commits them.
export DOTFILES_SYNC_WRITTEN="$HOME/.local/state/dotfiles-sync/written"

next_steps=()
next_steps_file=$(mktemp)
export DOTFILES_NEXT_STEPS="$next_steps_file"
finished=no
# macOS's Bash 3.2 exits 0 when an unset variable stops a script with an EXIT trap, so the trap fails an unfinished run.
clean_up() {
  local status=$?
  rm -f "$next_steps_file"
  [[ $status != 0 || $finished == yes ]] || exit 1
}
trap clean_up EXIT

if [[ -z ${DOTFILES_PERMISSIONS_CHECKED:-} ]]; then
  "$DOTFILES/scripts/setup/check-permissions.sh" "$DOTFILES/install.sh"
fi

failed_steps=()
step() {
  local name=$1 status=0 skipped
  shift
  "$DOTFILES/scripts/setup/keep-shell-files.sh" "$name" "$@" || status=$?
  case $status in
    0)
      ;;
    "$later")
      printf -v skipped '%-20s%s' "$name:" "Skipped when you closed its tab in Needs you; run install.sh again to do it"
      next_steps+=("$skipped")
      ;;
    *)
      echo "$name failed with exit status $status."
      failed_steps+=("$name: $(printf '%q ' "$@")")
      ;;
  esac
}
# A step that needs sudo runs right here while sudo needs no one, and otherwise waits on Tyler through needs-you.
as_root() {
  local name=$1
  shift
  if [[ $asks_tyler == nowhere ]] || sudo -n true 2>/dev/null; then
    step "$name" sudo "$@"
  else
    step "$name" "$needs_you" "Approve sudo: $name" sudo "$@"
  fi
}
install_script() {
  local name=$1 url=$2 script
  shift 2
  if script=$(curl -fsSL "$url"); then
    step "$name" "$@" -c "$script"
  else
    echo "$name failed: its installer did not download from $url."
    failed_steps+=("$name: curl -fsSL $url")
  fi
}

if [[ $touch_id_sudo -eq 0 ]]; then
  as_root "Touch ID for sudo" sh -c "sed -e 's/^#auth/auth/' /etc/pam.d/sudo_local.template >/etc/pam.d/sudo_local"
fi

# A hostname that flips breaks GPG's stale-lock reclamation (a dead-process lock
# is only auto-broken when its recorded hostname matches the current one).
if ! scutil --get HostName &>/dev/null; then
  local_host_name=$(scutil --get LocalHostName)
  as_root "Host name" scutil --set HostName "$local_host_name"
fi

role=$("$DOTFILES/scripts/bin/machine-role.sh")
echo "Setting up this Mac for the $role role."

if ! command -v brew >/dev/null 2>&1; then
  echo "Installing Homebrew..."
  homebrew_installer=$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)
  "$DOTFILES/scripts/setup/keep-shell-files.sh" Homebrew /bin/bash -c "$homebrew_installer"
  homebrew_env=$(/opt/homebrew/bin/brew shellenv)
  eval "$homebrew_env"
fi

export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Apple's bundled apps go only on a new Mac; one installed later stays.
if [[ $first_setup -eq 1 ]]; then
  bundled_apps=()
  for app in GarageBand iMovie Keynote Numbers Pages; do
    [[ -d "/Applications/$app.app" ]] && bundled_apps+=("/Applications/$app.app")
  done
  [[ ${#bundled_apps[@]} -eq 0 ]] || as_root "Remove Apple's bundled apps" rm -rf "${bundled_apps[@]}"
fi

# Software Update lists the macOS updates, which wait for Tyler, and the Command Line Tools made for this macOS, which
# Homebrew needs after each macOS update.
software_updates=$(softwareupdate --list 2>&1) || true
tools_update=$(sed -n 's/^\* Label: \(Command Line Tools for Xcode.*\)$/\1/p' <<<"$software_updates" | sort -V | tail -1)
if [[ -n $tools_update ]]; then
  echo "Installing $tools_update..."
  as_root "Command Line Tools" softwareupdate --install "$tools_update"
fi

# Upgrades come after the Brewfile, which installs Homebrew's Python, so heavy, which runs on it, can run the upgrade
# on a new Mac.
step "Homebrew packages" "$take_turns" "$DOTFILES/scripts/sync/apply-brewfile.sh"
echo "Upgrading what is installed..."
step "Upgrades" "$take_turns" "$DOTFILES/scripts/sync/upgrade-tools.sh"

# admin:public_key lets setup add this Mac's own SSH key to GitHub below, without the sign-in asking about keys.
github_sign_in=(gh auth login --hostname github.com --git-protocol ssh --skip-ssh-key --scopes admin:public_key --web)
github_ready=0
github_status=$(gh auth status 2>&1) && github_ready=1
session_kind=$(launchctl managername)
# Outside the logged-in desktop, as over SSH, gh cannot read its token from the login keychain and reports it invalid.
if [[ $github_ready -eq 0 && $github_status == *"Failed to log in"* && $session_kind != Aqua ]]; then
  next_steps+=("GitHub:             gh cannot read its sign-in from the login keychain outside the desktop session, as over SSH. Run install.sh in Rex on this Mac")
elif [[ $github_ready -eq 0 && $asks_tyler != nowhere ]]; then
  echo "GitHub CLI auth required..."
  step "GitHub sign-in" "$needs_you" "Sign in to GitHub in the browser" "${github_sign_in[@]}" --clipboard
  gh auth status >/dev/null 2>&1 && github_ready=1
elif [[ $github_ready -eq 0 ]]; then
  next_steps+=("GitHub:             Sign in with ${github_sign_in[*]}, then run install.sh again")
fi
if [[ $github_ready -eq 1 ]]; then
  ssh_key="$HOME/.ssh/id_ed25519"
  host=$(scutil --get LocalHostName)
  [[ -f "$ssh_key.pub" ]] || step "SSH key" ssh-keygen -q -t ed25519 -N "" -C "$host" -f "$ssh_key"
  if [[ -f "$ssh_key.pub" ]]; then
    read -r _ public_key _ <"$ssh_key.pub"
    if github_keys=$(gh ssh-key list 2>&1); then
      grep -qF "$public_key" <<<"$github_keys" || step "SSH key on GitHub" gh ssh-key add "$ssh_key.pub" --title "$host"
    else
      next_steps+=("SSH key:            GitHub did not list this Mac's SSH keys (${github_keys%%$'\n'*}). Run gh auth refresh -h github.com -s admin:public_key, then install.sh again")
    fi
  fi
fi

# The private repos come over HTTPS with the GitHub CLI's sign-in until GitHub accepts this Mac's SSH key.
if [[ $github_ready -eq 1 ]]; then
  for private_repo in dotfiles-private tylerbench; do
    [[ -d "$HOME/Code/$private_repo" ]] || step "Clone $private_repo" \
      git -c credential.helper= -c "credential.helper=!gh auth git-credential" \
      clone "https://github.com/tylerlaprade/$private_repo.git" "$HOME/Code/$private_repo"
  done
else
  next_steps+=("Private repos:      Once the GitHub step above is done, run install.sh again; it clones dotfiles-private and tylerbench into ~/Code")
fi

if ! command -v rustup >/dev/null 2>&1; then
  echo "Installing Rust..."
  if rustup_installer=$(curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs); then
    step "Rust" "$take_turns" sh -c "$rustup_installer" rustup-init -y --no-modify-path --profile minimal
  else
    failed_steps+=("Rust: curl https://sh.rustup.rs")
  fi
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
    step "Rust components" "$take_turns" rustup component add "${missing_components[@]}"
  fi
  mkdir -p "$HOME/.local/share/zsh/site-functions"
  rustup completions zsh cargo >"$HOME/.local/share/zsh/site-functions/_cargo"
fi

# Claude Code's first start, which its installer makes, removes skipAutoPermissionPrompt from the user settings once
# per Mac, and the settings sync would carry that removal to every Mac. Installed before the link step, it starts
# while there are no settings yet. Its installer touches no shell file.
if ! command -v claude >/dev/null 2>&1; then
  echo "Installing Claude Code..."
  install_script "Claude Code" https://claude.ai/install.sh bash
fi

# Bun's installer adds no shell PATH line when SHELL is sh; hook trust uses its native WebSocket client.
if ! command -v bun >/dev/null 2>&1; then
  echo "Installing Bun..."
  install_script "Bun" https://bun.sh/install env SHELL=/bin/sh bash
fi

step "Headless Chromium" "$DOTFILES/scripts/bin/playwright-headless" --install

# Linked after Rust, whose installs and updates put rustup's own proxy where the cargo-clippy link goes, and before
# the installers below, so each sees the shell files it would otherwise add to.
echo "Linking dotfiles..."
RUN_BY_INSTALL=1 "$DOTFILES/scripts/sync/sync-dotfiles.sh" \
  || failed_steps+=("Dotfiles links: RUN_BY_INSTALL=1 $DOTFILES/scripts/sync/sync-dotfiles.sh")

binstall_crates=(
  cargo-insta
  cargo-update
  commit-fix
)
if command -v cargo >/dev/null 2>&1; then
  installed_crates=$(cargo install --list 2>/dev/null | awk '{print $1}')
  if ! grep -qxF cargo-binstall <<<"$installed_crates"; then
    echo "Installing cargo-binstall..."
    step "cargo-binstall" "$DOTFILES/scripts/bin/heavy" cargo install cargo-binstall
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
    step "session-guard" "$DOTFILES/scripts/bin/heavy" "$DOTFILES/scripts/bin/install-session-guard"
  fi
  if ! grep -qxF cw <<<"$installed_crates"; then
    echo "Installing cw..."
    step "cw" "$DOTFILES/scripts/bin/heavy" cargo install --git https://github.com/tylerlaprade/cw
  fi
fi

step "Helix" "$DOTFILES/scripts/sync/update-helix.sh"

theme_link="$HOME/.config/helix/themes/quiet_light.toml"
if [[ ! -e "$theme_link" ]]; then
  theme_repo="$HOME/Code/helix-quiet-light-theme"
  if [[ ! -f "$theme_repo/quiet_light.toml" ]]; then
    echo "Installing Quiet Light theme..."
    mkdir -p "$(dirname "$theme_repo")"
    step "Quiet Light theme" git clone https://github.com/tylerlaprade/helix-quiet-light-theme.git "$theme_repo"
  fi
  if [[ -f "$theme_repo/quiet_light.toml" ]]; then
    mkdir -p "$(dirname "$theme_link")"
    ln -sf "$theme_repo/quiet_light.toml" "$theme_link"
  fi
fi

if ! command -v sourcery >/dev/null 2>&1 && command -v uv >/dev/null 2>&1; then
  echo "Installing Sourcery..."
  step "Sourcery" uv tool install sourcery
fi

if ! command -v grok >/dev/null 2>&1; then
  # Grok's installer also leaves shell files alone when SHELL is sh.
  echo "Installing Grok..."
  install_script "Grok" https://x.ai/cli/install.sh env SHELL=/bin/sh bash
fi

if ! command -v codex >/dev/null 2>&1; then
  echo "Installing Codex CLI..."
  install_script "Codex CLI" https://chatgpt.com/codex/install.sh env CODEX_NON_INTERACTIVE=1 sh
fi
if ! command -v muse >/dev/null 2>&1; then
  echo "Installing Muse Code..."
  install_script "Muse Code" https://dev.meta.ai/install.sh env MUSE_NO_MODIFY_PATH=1 MUSE_LOGIN=0 bash
fi
if command -v codex >/dev/null 2>&1; then
  step "Codex settings" "$take_turns" "$DOTFILES/scripts/sync/sync-codex-settings.py"
  step "Codex hook trust" "$take_turns" "$DOTFILES/scripts/sync/trust-codex-hooks.py"
fi

if ! command -v agy >/dev/null 2>&1; then
  echo "Installing the Antigravity CLI..."
  # Its installer adds a PATH line to .zshrc and .zprofile, so it runs in a throwaway home.
  agy_home=$(mktemp -d)
  if agy_installer=$(curl -fsSL https://antigravity.google/cli/install.sh); then
    step "Antigravity CLI" env HOME="$agy_home" bash -c "$agy_installer" agy-install --dir "$HOME/.local/bin"
  else
    failed_steps+=("Antigravity CLI: curl -fsSL https://antigravity.google/cli/install.sh")
  fi
  rm -rf "$agy_home"
fi

if [[ ! -x "$HOME/.opencode/bin/opencode" ]]; then
  echo "Installing OpenCode..."
  if opencode_installer=$(curl -fsSL https://opencode.ai/install); then
    step "OpenCode" bash -c "$opencode_installer" opencode-install --no-modify-path
  else
    failed_steps+=("OpenCode: curl -fsSL https://opencode.ai/install")
  fi
fi

if [[ ! -x "$HOME/.local/bin/browse" ]]; then
  if browse_installer=$(curl -fsSL https://opencode.ai/browse/install); then
    step "Browse" sh -c "$browse_installer" browse-install --no-setup
  else
    failed_steps+=("Browse: curl -fsSL https://opencode.ai/browse/install")
  fi
fi
if [[ -x "$HOME/.local/bin/browse" ]]; then
  step "Browse agents" "$take_turns" "$HOME/.local/bin/browse" install --agent claude codex grok opencode antigravity --no-open --no-wait --no-modify-path
fi

if command -v session-guard >/dev/null 2>&1; then
  if [[ -f "$HOME/.config/session-guard/terminal" ]]; then
    step "Agent recovery hooks" session-guard install-hooks
  else
    step "session-guard for Rex" session-guard install --terminal rex
  fi
fi

step "Rex" "$DOTFILES/scripts/setup/install-rex.sh"
step "Hex" "$DOTFILES/scripts/setup/install-hex.sh"

missing_hosts=()
while IFS= read -r entry || [[ -n "$entry" ]]; do
  [[ -z "$entry" ]] && continue
  grep -qxF "$entry" /etc/hosts || missing_hosts+=("$entry")
done < "$DOTFILES/scripts/setup/hosts"
[[ ${#missing_hosts[@]} -eq 0 ]] || as_root "Hosts entries" sh -c "printf '%s\n' \"\$@\" >>/etc/hosts" sh "${missing_hosts[@]}"

remote_login_keys_only=/etc/ssh/sshd_config.d/050-key-only.conf
if launchctl print system/com.openssh.sshd >/dev/null 2>&1 \
  && ! cmp -s "$DOTFILES/scripts/setup/sshd-key-only.conf" "$remote_login_keys_only"; then
  as_root "Remote Login keys only" install -m 644 -o root -g wheel "$DOTFILES/scripts/setup/sshd-key-only.conf" \
    "$remote_login_keys_only"
fi

echo ""
echo "Applying macOS settings..."
step "macOS settings" "$DOTFILES/scripts/setup/apply-macos-defaults.py"

# resume_schedule.py and kanata-setup sign with this identity, which only restore.sh brings to a new Mac.
can_sign=0
signing_identities=$(security find-identity -v -p codesigning)
grep -qF '"Developer ID Application' <<<"$signing_identities" && can_sign=1

if [[ $first_setup -eq 1 ]]; then
  next_steps+=(
    "Sourcery auth:      sourcery login"
    "Apps:               Open AltTab, Homerow, Hex, Monologue and Avec once; each asks for its own permissions and starts at login after that"
    "Sign in:            Avec, Discord, Zoom, Monologue, Grok Bot, agy and coderabbit auth login; in Brave, join Brave Sync with the code from your other Mac"
    "Brave:              Add Browse (browse extension), run browse pair and enter the code in the extension"
    "OpenCode:           Sign in to Claude Agent, OpenAI and xAI (SuperGrok) with opencode auth login; Hex's rewrite runs through them"
    "Settings sync:      When macOS asks whether osascript may control System Events, allow it; the daily sync sets login items through it"
    "Lock screen:        Set Lock Screen → Require password after screen saver begins or display is turned off as on your other Mac; only your password can read or change it"
  )
fi
if [[ $can_sign -eq 1 ]]; then
  failures_before_kanata=${#failed_steps[@]}
  step "Kanata" "$DOTFILES/scripts/bin/kanata-setup.sh"
  if [[ ${#failed_steps[@]} -gt $failures_before_kanata ]]; then
    next_steps+=("Kanata:             If kanata-setup stopped at the Karabiner driver, allow it in Login Items & Extensions → Driver Extensions, then run install.sh again")
  fi
  if [[ -x "$HOME/.local/bin/kanata" ]]; then
    "$DOTFILES/scripts/setup/check-permissions.sh" --for "$HOME/.local/bin/kanata" "Kanata, the keyboard remapper" input-monitoring accessibility
  fi
  step "Resume Scheduler" /opt/homebrew/bin/python3 "$DOTFILES/scripts/resume_schedule.py" install
  full_screen="$DOTFILES/scripts/setup/full_screen.py"
  before_full_screen=${#failed_steps[@]}
  step "Full Screen" "$DOTFILES/scripts/bin/heavy" "$full_screen" stage
  if [[ ${#failed_steps[@]} -eq $before_full_screen ]]; then
    "$DOTFILES/scripts/setup/check-permissions.sh" --for "$HOME/Applications/Full Screen.app" "opening new foreground windows in full screen" accessibility
    full_screen_access=0
    "$full_screen" activate || full_screen_access=$?
    case $full_screen_access in
      0 | 77) ;;
      *) failed_steps+=("Full Screen failed to start with status $full_screen_access") ;;
    esac
  fi
  step "Dotfiles Settings Sync" "$DOTFILES/scripts/setup/install-settings-sync.sh"
  browser_access=0
  "$DOTFILES/scripts/sync/browser-settings.sh" --check >/dev/null 2>&1 || browser_access=$?
  if [[ $browser_access -eq 77 ]]; then
    browser_switches="Files & Folders: under Dotfiles Settings Sync, turn on Brave Browser and Google Chrome"
    if [[ $asks_tyler == nowhere ]]; then
      next_steps+=("Browser settings:   In Privacy & Security › $browser_switches, so the settings sync can read their settings")
    else
      step "Browser settings access" "$needs_you" "$browser_switches" "$DOTFILES/scripts/sync/browser-settings.sh" --authorize
    fi
  fi
else
  next_steps+=("Signing:            The Developer ID identity is not in the keychain, so Kanata, Resume Scheduler, Full Screen and Dotfiles Settings Sync were not set up. Run scripts/setup/restore.sh, then install.sh again")
fi

macos_updates=$(sed -n 's/.*Title: \(macOS[^,]*\),.*/\1/p' <<<"$software_updates" | paste -sd ',' -)
if [[ -n $macos_updates ]]; then
  next_steps+=("macOS update:       $macos_updates is available in Software Update, for when it suits you")
fi

"$DOTFILES/scripts/setup/check-permissions.sh" --for /usr/bin/python3 "the kid trackpad lock, which blocks the trackpad while the keyboard is locked" accessibility

case "$role" in
  agent)
    # The App Store offers only its current Xcode, and to a Mac too old for it, only on a fresh install, the newest that
    # Mac can run. So the gate reads the current Xcode's minimum macOS before it installs or upgrades anything.
    xcode=/Applications/Xcode.app
    # The App Store upgrades only the copy it installed, which carries its receipt.
    from_app_store=0
    [[ -f "$xcode/Contents/_MASReceipt/receipt" ]] && from_app_store=1
    macos=$(sw_vers -productVersion)
    installed_xcode=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$xcode/Contents/Info.plist" 2>/dev/null) || installed_xcode=""
    if app_store=$(curl -fsSL "https://itunes.apple.com/lookup?id=497799835&country=us"); then
      current_xcode=$(jq -r '.results[0].version' <<<"$app_store")
      xcode_needs=$(jq -r '.results[0].minimumOsVersion' <<<"$app_store")
      macos_runs_current=0
      printf '%s\n%s\n' "$xcode_needs" "$macos" | sort -V -C && macos_runs_current=1
      if [[ -z $installed_xcode ]]; then
        echo "Installing Xcode from the App Store..."
        "$DOTFILES/scripts/setup/keep-shell-files.sh" Xcode mas get 497799835 || true
      elif [[ $installed_xcode != "$current_xcode" && $macos_runs_current -eq 1 && $from_app_store -eq 1 ]]; then
        echo "Upgrading Xcode $installed_xcode to $current_xcode..."
        "$DOTFILES/scripts/setup/keep-shell-files.sh" Xcode mas upgrade 497799835 || true
      fi
      installed_xcode=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$xcode/Contents/Info.plist" 2>/dev/null) || installed_xcode=""
      if [[ -z $installed_xcode ]]; then
        next_steps+=("Xcode:              The App Store did not install it (mas says why above). Sign in to the App Store, then run install.sh again")
      elif [[ $installed_xcode == "$current_xcode" ]]; then
        echo "Xcode $installed_xcode is the current release."
      elif [[ $macos_runs_current -eq 1 && $from_app_store -eq 0 ]]; then
        next_steps+=("Xcode:              Xcode $installed_xcode here did not come from the App Store, which upgrades only its own copy. For Xcode $current_xcode, move this one to the Trash and run install.sh again")
      elif [[ $macos_runs_current -eq 1 ]]; then
        next_steps+=("Xcode:              The App Store did not upgrade Xcode $installed_xcode to $current_xcode (mas says why above). Sign in to the App Store, then run install.sh again")
      else
        newest=$(curl -fsSL https://xcodereleases.com/data.json | jq -r --arg macos "$macos" '
          def v: split(".") | map(tonumber);
          [.[] | select(.version.release.release == true and .requires != null and (.requires | v) <= ($macos | v))]
          | max_by(.version.number | v) | "\(.version.number) \(.links.download.url)"') || newest=""
        newest_xcode=${newest%% *}
        newer_runs_here=0
        if [[ -n $newest_xcode && $newest_xcode != "$installed_xcode" ]]; then
          printf '%s\n%s\n' "$installed_xcode" "$newest_xcode" | sort -V -C && newer_runs_here=1
        fi
        if [[ $newer_runs_here -eq 1 ]]; then
          next_steps+=("Xcode:              This Mac has Xcode $installed_xcode, and macOS $macos runs up to Xcode $newest_xcode, which the App Store does not offer as an update. Download it from ${newest#* } with your Apple ID, or update macOS to $xcode_needs or later for Xcode $current_xcode")
        else
          echo "Xcode $installed_xcode is the newest that runs on macOS $macos."
          next_steps+=("Xcode:              Xcode $current_xcode needs macOS $xcode_needs or later; this Mac runs $macos, so it keeps Xcode $installed_xcode, the newest that runs here")
        fi
      fi
    else
      failed_steps+=("Xcode: curl https://itunes.apple.com/lookup?id=497799835")
    fi
    if [[ -n $installed_xcode ]]; then
      developer="$xcode/Contents/Developer"
      if ! DEVELOPER_DIR="$developer" xcodebuild -license check >/dev/null 2>&1; then
        as_root "Xcode license" env DEVELOPER_DIR="$developer" xcodebuild -license accept
      fi
      if ! DEVELOPER_DIR="$developer" xcodebuild -checkFirstLaunchStatus >/dev/null 2>&1; then
        as_root "Xcode first launch" env DEVELOPER_DIR="$developer" xcodebuild -runFirstLaunch
      fi
    fi
    step "Sound muted" osascript -e 'set volume output muted true'
    ;;
  personal)
    ;;
  *)
    echo "install.sh has no steps for the role $role." >&2
    exit 1
    ;;
esac

step "Settings watch" "$DOTFILES/scripts/sync/sync-settings-watch.py"
# Every job the sync links, shared and this role's, whatever its label. One already loaded keeps running, and one
# turned off with launchctl disable stays off.
launch_domain="gui/$(id -u)"
disabled_jobs=$(launchctl print-disabled "$launch_domain" 2>/dev/null) || disabled_jobs=""
for plist in "$DOTFILES"/LaunchAgents/*.plist "$DOTFILES/LaunchAgents/$role"/*.plist; do
  [[ -f "$plist" ]] || continue
  label=$(/usr/libexec/PlistBuddy -c 'Print :Label' "$plist")
  grep -qE "^[[:space:]]*\"${label//./\\.}\" => (disabled|true)$" <<<"$disabled_jobs" && continue
  launchctl print "$launch_domain/$label" >/dev/null 2>&1 && continue
  step "Launch agent $label" launchctl bootstrap "$launch_domain" "$HOME/Library/LaunchAgents/${plist##*/}"
done

while IFS= read -r line; do
  next_steps+=("$line")
done <"$next_steps_file"

if [[ ${#next_steps[@]} -gt 0 ]]; then
  echo ""
  echo "=== Next steps ==="
  printf '  - %s\n' "${next_steps[@]}"
fi
echo ""
if [[ ${#failed_steps[@]} -gt 0 ]]; then
  echo "These steps failed. Their output is above; fix the cause, then run install.sh again:"
  printf '  - %s\n' "${failed_steps[@]}"
  exit 1
fi
echo "Done! Restart your shell."
finished=yes
exit
}
