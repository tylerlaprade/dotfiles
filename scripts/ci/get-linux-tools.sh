#!/bin/bash
# Usage: get-linux-tools.sh
# Gets the latest of each tool the checks call onto GitHub's Linux machine, and links each where the scripts name it on
# a Mac, and the shared lint policy where the project configs extend it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
brew=/home/linuxbrew/.linuxbrew/bin/brew

from_apt() {
  sudo apt-get update -q
  sudo apt-get install -y -q zsh ripgrep shfmt
}

python3 -m pip install ruff pyrefly &
getting=("$!")
npm install --global bun &
getting+=("$!")
from_apt &
getting+=("$!")
"$brew" install shellcheck &
getting+=("$!")
for each in "${getting[@]}"; do wait "$each"; done

sudo mkdir -p /opt/homebrew/bin
for tool in python3 ruff pyrefly bun zsh rg shfmt; do
  path=$(command -v "$tool")
  sudo ln -s "$path" "/opt/homebrew/bin/$tool"
done
sudo ln -sf "${brew%/*}/shellcheck" /usr/local/bin/shellcheck
ln -s "$PWD/.config" ../../.config
