#!/bin/bash
# Usage: keep-shell-files.sh <name> <command> [argument...]
# Runs a command, such as a third-party installer or updater, and keeps the shell startup files in the home folder as
# they were. A file the command changed, added, removed or replaced with a copy is put back, and the script exits 1,
# naming the command and each file. Otherwise it exits as the command does. Runs on macOS's Bash 3.2.
# The body is one group that bash reads whole before running any of it, so an edit to this file while it runs cannot
# make the run read the wrong lines.
{
set -uo pipefail

name=$1
shift
files=(.zshenv .zprofile .zshrc .zlogin .zlogout .bash_profile .bashrc .profile)
kept=$(mktemp -d)
trap 'rm -rf "$kept"' EXIT

state() {
  local path="$HOME/$1" target
  if [[ -L $path ]]; then
    target=$(readlink "$path")
    printf 'link to %s, ' "$target"
  fi
  if [[ -f $path ]]; then
    shasum -a 256 <"$path"
  else
    echo absent
  fi
}

for file in "${files[@]}"; do
  state "$file" >"$kept/$file.state"
  [[ -f "$HOME/$file" ]] && cp "$HOME/$file" "$kept/$file"
done

status=0
"$@" || status=$?

changed=()
for file in "${files[@]}"; do
  now=$(state "$file")
  [[ $now == "$(<"$kept/$file.state")" ]] && continue
  changed+=("$file")
  path="$HOME/$file"
  link=$(sed -n 's/^link to \(.*\), .*/\1/p' "$kept/$file.state")
  if [[ -n $link ]]; then
    [[ -L $path ]] || rm -f "$path"
    ln -sfn "$link" "$path"
    [[ -f "$kept/$file" ]] && cat "$kept/$file" >"$path"
  else
    rm -f "$path"
    [[ -f "$kept/$file" ]] && cp -p "$kept/$file" "$path"
  fi
done

if [[ ${#changed[@]} -gt 0 ]]; then
  echo "$name changed ${changed[*]} in the home folder, so each is put back as it was." >&2
  [[ $status -eq 0 ]] && status=1
fi
exit "$status"
}
