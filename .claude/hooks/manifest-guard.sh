#!/bin/bash
names_manifest() {
  local LC_ALL=C manifest
  IFS= read -r -d '' input
  manifest='pyproject\.toml|requirements[^/]*\.txt|Cargo\.toml|package\.json|Package\.swift|Brewfile|install-approvals'
  [[ $input =~ $manifest ]]
}
names_manifest || exit 0
hook_harness=''
[[ ${1:-} != --harness ]] || hook_harness=${2:-}

hooks_folder=${BASH_SOURCE[0]%/*}
for command_rules_file in "$hooks_folder/command-rules.sh" "$hooks_folder/../../.claude/hooks/command-rules.sh" "$HOME/.local/share/dotfiles/current/.claude/hooks/command-rules.sh"; do
  [[ -f $command_rules_file ]] && break
done
# shellcheck source-path=SCRIPTDIR source=command-rules.sh
source "$command_rules_file"
check_manifest_edit "$input"
