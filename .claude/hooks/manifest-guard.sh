#!/bin/bash
# PreToolUse guard for the edit tools of Claude Code (Edit and Write, whose hook entries run it only for a manifest's
# path), Codex (apply_patch) and Grok (search_replace): a worker adds a third-party dependency to a Cargo.toml,
# package.json or Package.swift, or an entry to a Brewfile, only with its lead's approval (command-rules.sh), and never
# edits approve-install's grants. It reads the event with builtins and goes on to command-rules.sh only when the edit
# names a manifest or the grants.

IFS= read -r -d '' input
hook_harness=''
[[ ${1:-} != --harness ]] || hook_harness=${2:-}
manifest='Cargo\.toml|package\.json|Package\.swift|Brewfile|install-approvals'
[[ $input =~ $manifest ]] || exit 0

hooks_folder=${BASH_SOURCE[0]%/*}
for command_rules_file in "$hooks_folder/command-rules.sh" "$hooks_folder/../../.claude/hooks/command-rules.sh" "$HOME/.local/share/dotfiles/current/.claude/hooks/command-rules.sh"; do
  [[ -f $command_rules_file ]] && break
done
# shellcheck source-path=SCRIPTDIR source=command-rules.sh
source "$command_rules_file"
check_manifest_edit "$input"
