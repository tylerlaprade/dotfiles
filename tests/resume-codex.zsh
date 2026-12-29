#!/usr/bin/env zsh
set -e
source "${0:A:h:h}/scripts/bin/resume.sh"
test_home=$(mktemp -d)
trap 'rm -rf "$test_home"' EXIT
export HOME="$test_home" PATH="$test_home:$PATH"
unset CODEX_HOME
id=11111111-1111-4111-8111-111111111111
profile="worker-$id"
cutoff="$HOME/.local/share/dotfiles/current/scripts/setup/codex-worker-until"
mkdir -p "${cutoff:h}" "$HOME/.codex"
print -r -- '#!/bin/zsh -f
print -rl -- "$@" > "$HOME/argv"
print -r -- "${SESSION_GUARD_SHELL_PID:-}" > "$HOME/shell-pid"
exit ${fake_exit:-0}' > "$HOME/codex"
chmod +x "$HOME/codex"
expect() {
  local actual="$(< "$HOME/argv")"
  [[ "$actual" == "${(F)@}" ]] || { print -u2 -r -- "expected $*, got $actual"; exit 1; }
  : > "$HOME/argv"
}
expect_worker() {
  expect --remote unix:// -p "$profile" --approve-for-me resume "$id" "$@"
}
reject() {
  if codex resume "$id" 2>"$HOME/error"; then
    print -u2 "unexpected launch for $1"
    exit 1
  fi
  [[ ! -s "$HOME/argv" && "$(< "$HOME/error")" == *"$1"* ]]
}
_resume_scheduler() {
  scheduled=("${@:13}")
}
date() {
  case "$1" in
    +%s) print 1000 ;;
    -r) print noon ;;
    *) return 1 ;;
  esac
}
prompt=$'continue "this"\n$(false)'
codex resume "$id"
expect resume "$id"
resume codex 0s -s "$id"
"${scheduled[@]}"
expect resume --dangerously-bypass-approvals-and-sandbox "$id" continue
link="$HOME/.codex/$profile.config.toml"
: > "$link"
codex resume "$id"
expect resume "$id"
mv "$link" "$HOME/settings"
ln -s "$HOME/settings" "$link"
print 4102444800 > "$cutoff"
codex resume "$id"
expect_worker
codex resume "$id" --model example
expect_worker --model example
codex resume "$id" "$prompt"
expect_worker "$prompt"
codex resume "$id" --model example "$prompt"
expect_worker --model example "$prompt"
if fake_exit=13 codex resume "$id"; then
  exit 1
else
  [[ $? == 13 ]]
fi
expect_worker
codex -p chosen resume "$id"
expect -p chosen resume "$id"
for option in --profile=chosen --sandbox=read-only -anever --dangerously-bypass-approvals-and-sandbox; do
  codex resume "$id" "$option"
  expect resume "$id" "$option"
done
codex resume "$id" --model example -c approval_policy=never
expect resume "$id" --model example -c approval_policy=never
codex exec resume "$id"
expect exec resume "$id"
resume codex 0s -s "$id" "$prompt"
"${scheduled[@]}"
expect_worker "$prompt"
resume --wait codex 0s -s "$id" "$prompt" >/dev/null
expect_worker "$prompt"
[[ "$(< "$HOME/shell-pid")" == "$$" ]]
print 1 > "$cutoff"
"${scheduled[@]}"
expect resume "$id" "$prompt"
resume --wait codex 0s -s "$id" >/dev/null
expect resume "$id" continue
for invalid in '1+2' 0 9007199254740992; do
  print -r -- "$invalid" > "$cutoff"
  reject codex-worker-until
done
rm "$cutoff"
reject codex-worker-until
print 4102444800 > "$cutoff"
ln -s "$HOME/settings" "$HOME/.codex/worker-named.config.toml"
codex resume named
expect resume named
export CODEX_HOME="$HOME/other"
codex resume "$id"
expect resume "$id"
mkdir "$CODEX_HOME"
mv "$link" "$CODEX_HOME/"
codex resume "$id"
expect_worker
rm "$HOME/settings"
reject "$profile"
print 'ok - Codex worker interactive, scheduled and foreground resumes'
