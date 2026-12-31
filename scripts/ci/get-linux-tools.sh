#!/bin/bash
# Usage: get-linux-tools.sh
# Gets the latest of each tool the checks call onto GitHub's Linux machine, and links each where the scripts name it on
# a Mac, and the shared lint policy where the project configs extend it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
brew=/home/linuxbrew/.linuxbrew/bin/brew

from_apt() {
  sudo apt-get update -q
  sudo apt-get install -y -q zsh ripgrep
}

python3 -m pip install ruff pyrefly &
getting=("$!")
npm install --global bun &
getting+=("$!")
from_apt &
getting+=("$!")
"$brew" install shellcheck shfmt biome &
getting+=("$!")
for each in "${getting[@]}"; do wait "$each"; done

sudo mkdir -p /opt/homebrew/bin
for tool in shellcheck shfmt biome; do
  sudo ln -sf "${brew%/*}/$tool" "/usr/local/bin/$tool"
done
for tool in python3 ruff pyrefly bun zsh rg shfmt; do
  path=$(command -v "$tool")
  sudo ln -s "$path" "/opt/homebrew/bin/$tool"
done
ln -s "$PWD/.config" ../../.config
