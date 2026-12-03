#!/bin/bash
# PreToolUse guard for the shell tool of Claude Code, Codex and Grok: commits
# stay GPG-signed, so a command that switches signing off is denied. It reads
# the raw event with builtins only, since it runs before every shell command.
# See the commit message for what it matches and what it cannot see.

IFS= read -r -d '' input

shopt -s nocasematch

deny() {
  local reason='Commits must stay GPG-signed, and this command turns signing off. If signing fails, report the exact gpg error; if gpg-agent needs a passphrase the tool cannot show, ask Tyler to unlock it (for example: echo test | gpg --clearsign) and retry.'
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason$1"
  exit 0
}

quotes=$'[\\\\"\']*'
falsy="${quotes}(false|no|off|0)([^[:alnum:]]|$)"
signing_off='--no-gpg-sign'
signing_off+="|commit\.gpgsign(=|[[:space:]]+)${falsy}"
signing_off+="|commit\.gpgsign=${quotes}([[:space:]]|$)"
signing_off+='|unset(-all)?([[:space:]]+--?[[:alnum:]-]+)*[[:space:]]+commit\.gpgsign'
signing_off+='|GIT_CONFIG_(KEY_[0-9]+|PARAMETERS)=[^[:space:]]*gpgsign'

[[ "$input" =~ $signing_off ]] && deny
[[ "$input" == *GIT_CONFIG_GLOBAL=* ]] || exit 0

command_field='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
[[ "$input" =~ $command_field ]] || deny
pending=${BASH_REMATCH[1]}

heredoc_line=$'^(([^<]|<[^<]|<<<)*<<-?[[:space:]]*(\\\\?[\'"])?([[:alnum:]_.-]+)([^\\\\]|\\\\[^n])*)(.*)$'
code=''
while [[ "$pending" =~ $heredoc_line ]]; do
  code+=${BASH_REMATCH[1]}'\n'
  word=${BASH_REMATCH[4]}
  pending=${BASH_REMATCH[6]}
  terminator='\\n'"${word//./[.]}"'(\\n|$)(.*)$'
  [[ "$pending" =~ $terminator ]] || break
  pending=${BASH_REMATCH[2]}
done
code+=$pending

unquoted='([^'"'"'\\]|\\[^"])*'
quoted="^($unquoted)('[^']*'|"'\\"([^\\]|\\[^"])*\\")'
unquoted_code=''
while [[ "$code" =~ $quoted ]]; do
  unquoted_code+=${BASH_REMATCH[1]}_
  code=${code:${#BASH_REMATCH[0]}}
done
unquoted_code+=$code

sets_global_config='(^|[[:space:];&|(`{]|\\[nt])GIT_CONFIG_GLOBAL='
[[ "$unquoted_code" =~ $sets_global_config ]] || exit 0
deny ' Setting GIT_CONFIG_GLOBAL for a command drops the global git config that turns signing on. Text that only mentions it passes inside quotes or a heredoc.'
