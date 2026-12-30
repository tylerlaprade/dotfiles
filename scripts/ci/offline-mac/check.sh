#!/bin/bash
# Usage: check.sh ROLE
#
# Sets up this runner as a new Mac of ROLE with no network: hides what the runner image installed, gives each program
# that would download something a stand-in (standin.py), commits the runner's line to machines.conf in a local copy of
# the repo that stands in for GitHub, and runs bootstrap.sh from there. It then runs install.sh again from a login shell,
# as Tyler would from a new terminal, and fails if either run failed, if the second run changed anything setup-state.sh
# sees, or if the setup made any call the stand-ins have no answer for.
# What it keeps for the artifact goes to $RUNNER_TEMP/offline-mac/ROLE.
{
set -euo pipefail
shopt -s nullglob

role=${1:?Usage: check.sh ROLE}
repo=$(cd "${0%/*}/../../.." && pwd -P)
state=/Users/Shared/offline-mac
fixtures=$state/fixtures
artifacts=${RUNNER_TEMP:?}/offline-mac/$role
image_home=$RUNNER_TEMP/image-home
bot=(env GIT_AUTHOR_NAME="github-actions[bot]" GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
  GIT_COMMITTER_NAME="github-actions[bot]" GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com")

# macOS's Bash 3.2 exits 0 when set -eu stops a script on an unset variable and an EXIT trap runs, and the trap sees $?
# as 0 too, so only finished tells a passed check from one that stopped.
finished=no
finish() {
  local status=$? kept unanswered
  for kept in "$state"/*.log "$state"/*.json; do cp "$kept" "$artifacts/"; done
  if [[ -s $state/unanswered.log ]]; then
    unanswered=$(paste -sd ';' "$state/unanswered.log")
    echo "::error title=Offline Mac ($role)::The setup made calls the offline stand-ins have no answer for: $unanswered"
    exit 1
  fi
  if [[ $status -eq 0 && $finished == no ]]; then
    echo "::error title=Offline Mac ($role)::check.sh stopped before its end; its last lines above say where."
    exit 1
  fi
}

hide_the_image() {
  local entry
  sudo chown "$USER" /opt/homebrew
  mv /opt/homebrew/bin /opt/homebrew/bin.image
  if [[ -d /opt/homebrew/sbin ]]; then mv /opt/homebrew/sbin /opt/homebrew/sbin.image; fi
  if [[ -d /usr/local/bin ]]; then sudo mv /usr/local/bin /usr/local/bin.image; fi
  sudo mkdir -p /usr/local/bin
  sudo chown "$USER" /usr/local/bin
  mkdir -p "$image_home"
  for entry in .bash_profile .bashrc .profile .zshenv .zprofile .zshrc .zlogin .zlogout .gitconfig .ssh .config .local \
    .cargo .rustup .bun .claude .claude.json .codex .grok .opencode; do
    if [[ -e $HOME/$entry || -L $HOME/$entry ]]; then mv "$HOME/$entry" "$image_home/"; fi
  done
}

make_app() {
  local app=$1 bundle_id=$2 team=$3 program=$4
  mkdir -p "$app/Contents/${program%/*}"
  ln -s "$state/standin.py" "$app/Contents/$program"
  printf '%s\n' "$team" >"$app/Contents/offline-mac-team"
  plutil -create xml1 "$app/Contents/Info.plist"
  plutil -insert CFBundleIdentifier -string "$bundle_id" "$app/Contents/Info.plist"
  plutil -insert CFBundlePackageType -string APPL "$app/Contents/Info.plist"
}

serve() {
  printf '%s\t%s\t%s\n' "$1" "$2" "$3" >>"$state/urls.tsv"
}

make_fixtures() {
  local tool rex_feed=https://blob.superlogical.com/public/rex-app/preview-arm64 hex_release=https://anoma.ly/release/hex/desktop
  local helix=https://github.com/gj1118/helix/releases helix_name=helix-0.0.0-aarch64-macos hex_sum xcode_version
  serve tree https://raw.githubusercontent.com/tylerlaprade/dotfiles/master/ "$repo/"

  for tool in homebrew rustup claude bun grok codex muse agy opencode browse; do
    ln -s "$state/standin.py" "$state/bin/install-$tool"
    printf '#!/bin/sh\nexec %s "$@"\n' "$state/bin/install-$tool" >"$fixtures/install-$tool.sh"
  done
  serve file https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh "$fixtures/install-homebrew.sh"
  serve file https://sh.rustup.rs "$fixtures/install-rustup.sh"
  serve file https://claude.ai/install.sh "$fixtures/install-claude.sh"
  serve file https://bun.sh/install "$fixtures/install-bun.sh"
  serve file https://x.ai/cli/install.sh "$fixtures/install-grok.sh"
  serve file https://chatgpt.com/codex/install.sh "$fixtures/install-codex.sh"
  serve file https://dev.meta.ai/install.sh "$fixtures/install-muse.sh"
  serve file https://antigravity.google/cli/install.sh "$fixtures/install-agy.sh"
  serve file https://opencode.ai/browse/install "$fixtures/install-browse.sh"
  serve file https://opencode.ai/install "$fixtures/install-opencode.sh"

  make_app "$fixtures/rex-image/Rex.app" com.superlogical.rex AG92C3PT77 "Helpers/Rex CLI.app/Contents/MacOS/rex"
  hdiutil create -quiet -srcfolder "$fixtures/rex-image" -volname Rex "$fixtures/Rex.dmg"
  printf '<rss><channel>\n<item>\n<sparkle:version>1</sparkle:version>\n<enclosure url="%s" type="application/octet-stream"/>\n<sparkle:deltas>\n<enclosure url="%s" sparkle:deltaFrom="0"/>\n</sparkle:deltas>\n</item>\n</channel></rss>\n' \
    "$rex_feed/Rex-1.dmg" "$rex_feed/Rex1-0.delta" >"$fixtures/appcast.xml"
  serve file "$rex_feed/appcast.xml" "$fixtures/appcast.xml"
  serve file "$rex_feed/Rex-1.dmg" "$fixtures/Rex.dmg"

  make_app "$fixtures/hex-image/Hex.app" offline-mac.hex 5NZ4Q7NXJ4 MacOS/hex
  ditto -c -k --keepParent "$fixtures/hex-image/Hex.app" "$fixtures/Hex.zip"
  hex_sum=$(shasum -a 256 "$fixtures/Hex.zip")
  printf '{"release": {"version": "0.0.0", "targets": {"macos-arm64": {"url": "/release/hex/desktop/Hex-0.0.0.zip", "sha256": "%s"}}}}\n' \
    "${hex_sum%% *}" >"$fixtures/hex.json"
  serve file "$hex_release/dev.json" "$fixtures/hex.json"
  serve file "$hex_release/Hex-0.0.0.zip" "$fixtures/Hex.zip"

  xcode_version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' /Applications/Xcode.app/Contents/Info.plist)
  printf '{"results": [{"version": "%s", "minimumOsVersion": "15.0"}]}\n' "$xcode_version" >"$fixtures/itunes.json"
  serve file "https://itunes.apple.com/lookup?id=497799835&country=us" "$fixtures/itunes.json"

  mkdir -p "$fixtures/helix/$helix_name/contrib/completion"
  ln -s "$state/standin.py" "$fixtures/helix/$helix_name/hx"
  printf '#compdef hx\n' >"$fixtures/helix/$helix_name/contrib/completion/hx.zsh"
  tar -cJf "$fixtures/$helix_name.tar.xz" -C "$fixtures/helix" "$helix_name"
  printf '<html></html>\n' >"$fixtures/helix-release.html"
  serve redirect "$helix/latest" "$helix/tag/0.0.0"
  serve file "$helix/tag/0.0.0" "$fixtures/helix-release.html"
  serve file "$helix/download/0.0.0/$helix_name.tar.xz" "$fixtures/$helix_name.tar.xz"
}

make_github() {
  local theme=$state/git/helix-quiet-light-theme dotfiles=$state/git/dotfiles host
  git init --quiet "$theme"
  printf '"ui.background" = "#f5f5f5"\n' >"$theme/quiet_light.toml"
  git -C "$theme" add quiet_light.toml
  "${bot[@]}" git -C "$theme" commit --quiet -m "Quiet Light"

  # A new Mac's line in machines.conf is committed before its setup, as NEW-MAC.md says. Its ci marks the runner as
  # no Mac of Tyler's: the settings syncs give it the repo's settings and carry none of its own into the repo.
  git clone --quiet "$repo" "$dotfiles"
  host=$(scutil --get LocalHostName)
  sudo scutil --set HostName "$host"
  printf '%s   %s   ci\n' "$host" "$role" >>"$dotfiles/scripts/setup/machines.conf"
  "${bot[@]}" git -C "$dotfiles" commit --quiet -m "Give this runner the $role role" scripts/setup/machines.conf
  "$repo/scripts/ci/offline-mac/setup_files.py" "$dotfiles"
  "${bot[@]}" git -C "$dotfiles" commit --quiet --all -m "Break each file the setup never uses"

  git config --file "$state/gitconfig" "url.$dotfiles.insteadOf" https://github.com/tylerlaprade/dotfiles.git
  git config --file "$state/gitconfig" "url.$theme.insteadOf" https://github.com/tylerlaprade/helix-quiet-light-theme.git
  for remote in https:// http:// ssh:// git@; do
    git config --file "$state/gitconfig" --add url.offline-mac-has-no-network:.insteadOf "$remote"
  done
}

# The proxy, a port nothing listens on, makes any download the stand-ins don't answer fail instead of reaching the
# network.
nowhere=http://127.0.0.1:9
fresh_mac=(env -i HOME="$HOME" USER="$USER" LOGNAME="$USER" SHELL=/bin/zsh TMPDIR="${TMPDIR:-/tmp/}" LANG=en_US.UTF-8
  CI=true GIT_CONFIG_SYSTEM="$state/gitconfig" PATH=/usr/local/bin:/System/Cryptexes/App/usr/bin:/usr/bin:/bin:/usr/sbin:/sbin
  http_proxy="$nowhere" https_proxy="$nowhere" HTTP_PROXY="$nowhere" HTTPS_PROXY="$nowhere" ALL_PROXY="$nowhere"
  all_proxy="$nowhere")

run_on_the_fresh_mac() {
  local log=$artifacts/$1.log description=$2 failed
  shift 2
  echo "::group::$description"
  if "${fresh_mac[@]}" "$@" 2>&1 | tee "$log"; then
    echo "::endgroup::"
    return
  fi
  echo "::endgroup::"
  failed=$(awk '/^These steps failed/ { listing = 1; next } listing && /^  - / { sub(/^  - /, ""); print }' "$log" | paste -sd ';' -)
  if [[ -z $failed ]]; then failed=$(tail -n 3 "$log" | paste -sd ';' -); fi
  echo "::error title=Offline Mac ($role)::$description failed on a fresh $role Mac: ${failed//%/%25}"
  exit 1
}

restart_universalaccessd_and_let_it_settle() {
  local shown='' chosen=''
  killall universalaccessd
  for _ in {1..30}; do
    shown=$(defaults read com.apple.Accessibility ReduceMotionEnabled) || shown=''
    chosen=$(defaults read com.apple.universalaccess reduceMotion) || chosen=''
    [[ "$shown" == "$chosen" ]] && return
    sleep 1
  done
}

sudo mkdir -p "$state/bin" "$fixtures"
sudo chown -R "$USER" "$state"
mkdir -p "$artifacts"
: >"$state/calls.log"
: >"$state/unanswered.log"
: >"$state/urls.tsv"
cp "$repo/scripts/ci/offline-mac/standin.py" "$state/standin.py"
trap finish EXIT

hide_the_image
for tool in curl ssh softwareupdate launchctl codesign spctl not-part-of-the-setup; do ln -s "$state/standin.py" "/usr/local/bin/$tool"; done
make_fixtures
make_github

run_on_the_fresh_mac first-run "The first run, from bootstrap.sh," "$repo/bootstrap.sh"
restart_universalaccessd_and_let_it_settle
"${fresh_mac[@]}" "$HOME/Code/dotfiles/scripts/setup/setup-state.sh" >"$artifacts/before.txt"
run_on_the_fresh_mac second-run "The second run of install.sh, from a login shell as in a new terminal," \
  /bin/zsh -l -c "$HOME/Code/dotfiles/install.sh"
"${fresh_mac[@]}" "$HOME/Code/dotfiles/scripts/setup/setup-state.sh" >"$artifacts/after.txt"

if ! diff -u "$artifacts/before.txt" "$artifacts/after.txt" >"$artifacts/second-run.diff"; then
  changed=$(awk '/^[-+][^-+]/ && shown < 5 { print; shown++ }' "$artifacts/second-run.diff" | paste -sd ';' -)
  echo "::error title=Offline Mac ($role)::The second install.sh run changed the setup, so a run of install.sh is not idempotent: $changed"
  cat "$artifacts/second-run.diff"
  exit 1
fi
echo "A second install.sh run on a fresh $role Mac changed nothing, and every call the setup made had an offline answer."
finished=yes
exit
}
