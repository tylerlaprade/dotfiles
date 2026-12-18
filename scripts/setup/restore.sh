#!/bin/bash
set -e

DOTFILES="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
role=$("$DOTFILES/scripts/bin/machine-role.sh")

backup="${1:-}"
for default in "$HOME/machine-backup" "$HOME/Desktop/machine-backup.zip"; do
  [[ -z "$backup" && -e "$default" ]] && backup="$default"
done

echo "=== Restore from backup ==="

if [[ -d "$backup" ]]; then
  RESTORE_DIR="$(cd "$backup" && pwd)"
elif [[ -f "$backup" ]]; then
  echo "Decrypting archive..."
  archive_dir="$(cd "$(dirname "$backup")" && pwd)"
  unzip -o "$backup" -d "$archive_dir"
  RESTORE_DIR="$archive_dir/machine-backup"
else
  echo "Usage: restore.sh [path to the machine-backup folder or machine-backup.zip]"
  echo "Default: ~/machine-backup, where carry-keys-and-settings.sh copies over the network, then ~/Desktop/machine-backup.zip"
  exit 1
fi
echo "Restoring from $RESTORE_DIR"

login_keychain="$HOME/Library/Keychains/login.keychain-db"
placed=()

put_back() {
  local name="$1" destination="$2"
  echo "  ~/${destination#"$HOME"/}/"
  if [[ -d "$RESTORE_DIR/$name" ]]; then
    mkdir -p "$destination"
    cp -a "$RESTORE_DIR/$name/." "$destination/"
    placed+=("$name|$destination")
  else
    echo "    (not in the backup, skipping)"
  fi
}

put_back_file() {
  local name="$1" destination="$2"
  echo "  ~/${destination#"$HOME"/}"
  if [[ ! -f "$RESTORE_DIR/$name" ]]; then
    echo "    (not in the backup, skipping)"
    return
  fi
  placed+=("$name|$destination")
  cmp -s "$RESTORE_DIR/$name" "$destination" && return
  if [[ -e "$destination" ]]; then
    local kept
    kept="$destination.pre-restore-$(date +%Y%m%d%H%M%S)"
    mv "$destination" "$kept"
    echo "    Kept the one already here as ${kept##*/}"
  fi
  mkdir -p "$(dirname "$destination")"
  cp -a "$RESTORE_DIR/$name" "$destination"
}

echo ""
echo "--- Restoring app signing and Fondly ---"
echo "  Signing identities"
if [[ -f "$RESTORE_DIR/signing/identities.p12" ]]; then
  signing_passphrase=$(<"$RESTORE_DIR/signing/passphrase")
  for bundle in authorities identities; do
    [[ -f "$RESTORE_DIR/signing/$bundle.p12" ]] || continue
    security import "$RESTORE_DIR/signing/$bundle.p12" -k "$login_keychain" -P "$signing_passphrase" -T /usr/bin/codesign -T /usr/bin/security
  done
  # Without this, codesign's first use of each key opens a dialog, which a build run over SSH cannot show.
  echo "    Type this Mac's password so codesign can use them without asking."
  if ! security set-key-partition-list -S apple-tool:,apple: -s "$login_keychain" >/dev/null; then
    echo "    ✗ Not allowed yet, so signing over SSH will fail. Run this again later:"
    echo "      security set-key-partition-list -S apple-tool:,apple: -s $login_keychain"
  fi
else
  echo "    (not in the backup, skipping)"
fi
put_back Keys "$HOME/Keys"
put_back appstoreconnect "$HOME/.appstoreconnect"
put_back "Provisioning Profiles" "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles"
put_back Fondly "$HOME/Pictures/Fondly"

# Secrets
echo ""
echo "--- Restoring secrets ---"

put_back_file ssh/config "$HOME/.ssh/config"
if [[ -f "$RESTORE_DIR/ssh/config" ]] && grep -qF ssh.github.com "$RESTORE_DIR/ssh/config"; then
  echo "  GitHub's published SSH host keys for ssh.github.com:443"
  github_meta=$(curl -fsSL https://api.github.com/meta)
  github_host_keys=$(jq -r '.ssh_keys[]' <<<"$github_meta")
  known_hosts="$HOME/.ssh/known_hosts"
  touch "$known_hosts"
  while IFS= read -r host_key; do
    entry="[ssh.github.com]:443 $host_key"
    grep -qxF "$entry" "$known_hosts" || printf '%s\n' "$entry" >>"$known_hosts"
  done <<<"$github_host_keys"
fi

if [[ -d "$RESTORE_DIR/gnupg" ]]; then
  find "$HOME/.gnupg" -maxdepth 1 -type l -delete 2>/dev/null || true
  chmod -R u+w "$HOME/.gnupg" 2>/dev/null || true
fi
put_back gnupg "$HOME/.gnupg"
[[ -d "$RESTORE_DIR/gnupg" ]] && chmod 700 "$HOME/.gnupg"

put_back aws "$HOME/.aws"

put_back AWSVPNClient "$HOME/.config/AWSVPNClient"

put_back_file zshrc.local "$HOME/.zshrc.local"
put_back_file gh/hosts.yml "$HOME/.config/gh/hosts.yml"
put_back_file graphite/user_config "$HOME/.config/graphite/user_config"

put_back acli "$HOME/.config/acli"

put_back_file sourcery/auth.yaml "$HOME/.config/sourcery/auth.yaml"
put_back_file netrc "$HOME/.netrc"
[[ -f "$RESTORE_DIR/netrc" ]] && chmod 600 "$HOME/.netrc"
put_back_file zshenv.local "$HOME/.zshenv.local"
put_back screenbuddy "$HOME/.config/screenbuddy"
put_back qg "$HOME/.config/qg"

old_home=""
if [[ -f "$RESTORE_DIR/home" ]]; then
  old_home=$(<"$RESTORE_DIR/home")
fi

# Codex's settings name folders by their full path, so a new home directory
# replaces the old one in them.
echo ""
echo "--- Restoring agent settings ---"
old_folder="$old_home/"
new_folder="$HOME/"
for settings in .codex/keybindings.json .codex/rules/default.rules .grok/pager.toml; do
  carried="$RESTORE_DIR/agent-settings/$settings"
  if [[ -n "$old_home" && "$old_home" != "$HOME" && -f "$carried" ]] && grep -qF "$old_folder" "$carried"; then
    contents=$(<"$carried")
    printf '%s\n' "${contents//"$old_folder"/$new_folder}" >"$carried"
  fi
  put_back_file "agent-settings/$settings" "$HOME/$settings"
done

# ~/.claude.json also holds this Mac's own sign-in and IDs, so the carried
# /config choices join it instead of replacing it. Claude Code fills in a file
# that holds only them.
echo "  ~/.claude.json: /config choices"
config_choices="$RESTORE_DIR/agent-settings/claude-config-choices.json"
if [[ -f "$config_choices" ]]; then
  claude_config="$HOME/.claude.json"
  current_config='{}'
  [[ -f "$claude_config" ]] && current_config=$(<"$claude_config")
  merged_config=$(jq --slurpfile choices "$config_choices" '. + $choices[0]' <<<"$current_config")
  staged_config=$(mktemp "$claude_config.XXXXXX")
  printf '%s\n' "$merged_config" >"$staged_config"
  mv "$staged_config" "$claude_config"
else
  echo "    (not in the backup, skipping)"
fi

echo ""
echo "--- Restoring Hex and OpenCode settings ---"
put_back_file hex/settings.json "$HOME/Library/Application Support/hex/settings.json"
put_back_file hex/personal-commands.json "$HOME/Library/Application Support/hex/personal-commands.json"
put_back_file opencode/opencode.jsonc "$HOME/.config/opencode/opencode.jsonc"
put_back_file opencode/service.json "$HOME/.config/opencode/service.json"

# History files
echo ""
echo "--- Restoring histories ---"
if [[ -d "$RESTORE_DIR/histories" ]]; then
  for f in "$RESTORE_DIR/histories"/.*; do
    name=$(basename "$f")
    [[ "$name" == "." || "$name" == ".." ]] && continue
    cp "$f" "$HOME/$name"
    placed+=("histories/$name|$HOME/$name")
    echo "  $name"
  done
else
  echo "    (not in the backup, skipping)"
fi

# Fonts
echo ""
echo "--- Restoring fonts ---"
put_back Fonts "$HOME/Library/Fonts"

echo ""
echo "--- Checking the restore ---"
problems=()
for placement in "${placed[@]}"; do
  name=${placement%%|*}
  destination=${placement#*|}
  carried_files=$(find "$RESTORE_DIR/$name" -type f)
  [[ -z "$carried_files" ]] && continue
  while IFS= read -r carried; do
    relative=${carried#"$RESTORE_DIR/$name"}
    cmp -s "$carried" "$destination$relative" || problems+=("$destination$relative does not match the copy")
  done <<<"$carried_files"
done
if [[ -f "$RESTORE_DIR/signing/names" ]]; then
  valid_identities=$(security find-identity -v -p codesigning "$login_keychain")
  while IFS= read -r identity; do
    grep -qF "\"$identity\"" <<<"$valid_identities" || problems+=("The signing identity $identity is not valid in the login keychain")
  done <"$RESTORE_DIR/signing/names"
fi
if [[ -f "$RESTORE_DIR/gnupg-secret-keys" ]]; then
  if secret_keys=$(gpg --list-secret-keys --with-colons); then
    while IFS= read -r fingerprint; do
      grep -qF ":$fingerprint:" <<<"$secret_keys" || problems+=("GPG has no secret key $fingerprint")
    done <"$RESTORE_DIR/gnupg-secret-keys"
  else
    problems+=("gpg could not list the secret keys")
  fi
fi
if [[ -f "$config_choices" ]] && ! jq -e --slurpfile choices "$config_choices" '. as $config | $choices[0] | to_entries | all(.value == $config[.key])' "$HOME/.claude.json" >/dev/null; then
  problems+=("$HOME/.claude.json lacks the carried /config choices")
fi
if [[ ${#problems[@]} -gt 0 ]]; then
  echo "  ✗ The copy stays in $RESTORE_DIR, because:"
  printf '    %s\n' "${problems[@]}"
  exit 1
fi
identity_names=""
[[ -f "$RESTORE_DIR/signing/names" ]] && identity_names=$(<"$RESTORE_DIR/signing/names")
carried_gpg_keys=0
[[ -s "$RESTORE_DIR/gnupg-secret-keys" ]] && carried_gpg_keys=1
carried_gh=0
[[ -f "$RESTORE_DIR/gh/hosts.yml" ]] && carried_gh=1
chmod -RN "$RESTORE_DIR" 2>/dev/null; rm -rf "$RESTORE_DIR"
echo "  Everything is in place. The copy held private keys in plain files, so it is removed."

# A carried file proves nothing until what it serves works on this Mac.
echo ""
echo "--- Proving each carried thing works ---"
unproven=()
prove() {
  local what=$1 output
  shift
  if output=$("$@" 2>&1); then
    echo "  ✓ $what"
  else
    echo "  ✗ $what"
    printf '%s\n' "$output" | sed 's/^/      /'
    unproven+=("$what")
  fi
}
proof_dir=$(mktemp -d)
while IFS= read -r identity; do
  [[ -z $identity ]] && continue
  cp /usr/bin/true "$proof_dir/signed"
  prove "codesign signs with $identity" codesign --force --timestamp=none --sign "$identity" "$proof_dir/signed"
done <<<"$identity_names"
prove "GitHub over SSH, through ~/.ssh/config and known_hosts" \
  env GIT_SSH_COMMAND="ssh -o BatchMode=yes" git ls-remote git@github.com:tylerlaprade/dotfiles.git HEAD
if [[ $carried_gpg_keys -eq 1 ]]; then
  git init -q "$proof_dir/repo"
  prove "A GPG-signed commit, which git verifies" \
    sh -c 'git -C "$1" -c commit.gpgsign=true commit -q --allow-empty -m "restore check" && git -C "$1" verify-commit HEAD' sh "$proof_dir/repo"
fi
if [[ $carried_gh -eq 1 ]]; then
  prove "The GitHub CLI's sign-in" gh auth status
fi
rm -rf "$proof_dir"

echo ""
echo "=== Restore complete ==="
echo ""
steps=(
  "Run: $DOTFILES/scripts/setup/apply-macos-defaults.py"
  "/etc/hosts entries are applied by install.sh from scripts/setup/hosts"
)
case "$role" in
  agent)
    steps+=(
      "If install.sh ran before this restore, build the Resume Scheduler it could not sign: /opt/homebrew/bin/python3 $DOTFILES/scripts/resume_schedule.py install"
      "Fondly: install Xcode as its DISTRIBUTION.md says, then run Distribution/check-testflight-signing.sh there"
    )
    ;;
  personal)
    steps+=(
      "If install.sh ran before this restore, run it again: it signs Kanata and the Resume Scheduler with the Developer ID identity"
      "Verify Brave Sync pulled everything down"
      "Grant Input Monitoring and Accessibility for $HOME/.local/bin/kanata (do NOT install Karabiner-Elements: kanata-setup installs only the Karabiner driver release that Kanata supports)"
      "Re-add login items if needed: Discord, Google Calendar (do NOT add Monologue: it opens itself at login, so a login item here makes it open twice)"
      "Reinstall Google Calendar PWA in Brave (three dots > Install page as app): https://calendar.google.com/calendar/r"
    )
    ;;
  *)
    echo "restore.sh has no steps for the role $role." >&2
    exit 1
    ;;
esac
echo "Remaining manual steps:"
printf '  - %s\n' "${steps[@]}"
if [[ ${#unproven[@]} -gt 0 ]]; then
  echo ""
  echo "These carried things do not work yet; each one's output is above:"
  printf '  - %s\n' "${unproven[@]}"
  exit 1
fi
