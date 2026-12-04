#!/bin/bash
# The body is one group that bash reads whole before running any of it, so the git pull below, which can change this
# file, cannot make the run read the wrong lines.
{
set -e

# One-liner: /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/tylerlaprade/dotfiles/master/bootstrap.sh)"

DOTFILES_DIR="$HOME/Code/dotfiles"
REPO="https://github.com/tylerlaprade/dotfiles.git"

for check in install-rex check-permissions; do
  check_script=$(curl -fsSL "https://raw.githubusercontent.com/tylerlaprade/dotfiles/master/scripts/setup/$check.sh")
  /bin/bash -c "$check_script" "$check" "the one-liner"
done
export DOTFILES_PERMISSIONS_CHECKED=1

# Homebrew's installer clears a password it asked for itself when it exits, and the Command Line Tools download
# can outlast sudo's five minutes, so the password is asked once here and kept alive through install.sh, which this
# script becomes with exec.
sudo -v
while true; do sudo -n true; sleep 50; kill -0 "$$" || exit; done 2>/dev/null &

# Homebrew (also installs Xcode CLT, which provides git)
if ! command -v brew &>/dev/null; then
  homebrew_installer=$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)
  /bin/bash -c "$homebrew_installer"
  homebrew_env=$(/opt/homebrew/bin/brew shellenv)
  eval "$homebrew_env"
fi

# Clone dotfiles
if [[ ! -d "$DOTFILES_DIR" ]]; then
  echo "Cloning dotfiles..."
  mkdir -p "$(dirname "$DOTFILES_DIR")"
  git clone "$REPO" "$DOTFILES_DIR"
else
  echo "Dotfiles already cloned at $DOTFILES_DIR; updating it..."
  git -C "$DOTFILES_DIR" pull --ff-only || echo "Could not update $DOTFILES_DIR, so this runs the install.sh already there."
fi

# Run install
exec "$DOTFILES_DIR/install.sh"
exit
}
