#!/bin/bash
# PreToolUse guard for the shell tool of Claude Code, Codex and Grok: commits
# stay GPG-signed, so a command that switches signing off is denied. It reads
# the raw event with builtins only, since it runs before every shell command;
# only a command that mentions GIT_CONFIG_GLOBAL= is parsed, with shfmt, to
# tell setting it from mentioning it. Setting it for one git clone, fetch or
# ls-remote, which make no commit, is allowed. See the commit messages for
# what it matches and what it cannot see.
# Before any check it lets through the exact command that points a repo's
# snapshot back at its working tree, ln -sfh ~/Code/dotfiles
# ~/.local/share/dotfiles/current or its agents twin, so if a committed guard
# ever denies every command, an agent can still undo it and fix the guard in
# the working tree.

IFS= read -r -d '' input
reversal='"command"[[:space:]]*:[[:space:]]*"ln -sfh ~/Code/(dotfiles ~/\.local/share/dotfiles|agents ~/\.local/share/agents)/current"'
[[ "$input" =~ $reversal ]] && exit 0

shopt -s nocasematch

signing_off_reason='Commits must stay GPG-signed, and this command turns signing off. If signing fails, report the exact gpg error; if gpg-agent needs a passphrase the tool cannot show, ask Tyler to unlock it (for example: echo test | gpg --clearsign) and retry.'

deny() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$1"
  exit 0
}

quotes=$'[\\\\"\']*'
falsy="${quotes}(false|no|off|0)([^[:alnum:]]|$)"
signing_off='--no-gpg-sign'
signing_off+="|commit\.gpgsign(=|[[:space:]]+)${falsy}"
signing_off+="|commit\.gpgsign=${quotes}([[:space:]]|$)"
signing_off+='|unset(-all)?([[:space:]]+--?[[:alnum:]-]+)*[[:space:]]+commit\.gpgsign'
signing_off+='|GIT_CONFIG_(KEY_[0-9]+|PARAMETERS)=[^[:space:]]*gpgsign'

[[ "$input" =~ $signing_off ]] && deny "$signing_off_reason"
[[ "$input" == *GIT_CONFIG_GLOBAL=* ]] || exit 0

global_config_reason="$signing_off_reason Setting GIT_CONFIG_GLOBAL drops the global git config that turns signing on. Text that only mentions it can go in a quoted argument or in a heredoc that no shell runs."
unparsed_reason='Commits must stay GPG-signed. This command mentions GIT_CONFIG_GLOBAL, which drops the global git config that turns signing on, and shfmt could not parse it to tell whether it sets it. Fix the syntax, or put the text that mentions it in a file.'

command_field='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
[[ "$input" =~ $command_field ]] || deny "$signing_off_reason"
code_to_check=("\"${BASH_REMATCH[1]}\"")

set -o pipefail
while (( ${#code_to_check[@]} )); do
  findings=$(jq -j . <<<"${code_to_check[0]}" | shfmt -ln zsh --to-json | jq -c '
    def literal_text:
      [.Parts[]? | if .Type == "DblQuoted" then (.Parts[]? | .Value? // empty) else (.Value? // empty) end]
      | join("");
    def command_name: literal_text | sub(".*/"; "");
    def is_call: .Type? == "CallExpr";
    def is_shell: command_name | IN("sh", "bash", "zsh", "dash", "ksh");
    def runs_string_flag: literal_text | test("^-[a-z]*c[a-z]*$");
    def reads_stdin_as_shell: is_call and any(.Args[]?; is_shell or command_name == "ssh");
    def is_global_assign: .Name?.Value? == "GIT_CONFIG_GLOBAL" and (.Naked? | not);
    def git_reads_from_remote:
      map(literal_text) as $words
      | ($words[0] // "" | sub(".*/"; "")) == "git"
      and (reduce $words[1:][] as $word ({skip: false, subcommand: null};
          if .subcommand != null then .
          elif .skip then .skip = false
          elif ($word | IN("-c", "-C")) then .skip = true
          elif ($word | startswith("-")) then .
          else .subcommand = $word end)
        | .subcommand | IN("clone", "fetch", "ls-remote"));
    def command_words:
      . as $words
      | ([$words[] | literal_text | startswith("-") or test("^[A-Za-z_][A-Za-z0-9_]*=")] | index(false)) as $first
      | if $first == null then [] else $words[$first:] end;
    def assign_reaches_more_than_git_reads:
      . as $root
      | any(paths(objects | is_global_assign); . as $path
          | ($path[-2] == "Assigns" and ($root | getpath($path[:-2]) | (.Args // []) | git_reads_from_remote)) | not);
    def env_sets_global_config:
      is_call and (.Args as $args | any(range($args | length);
        ($args[.] | literal_text | startswith("GIT_CONFIG_GLOBAL="))
        and any($args[:.][]; command_name | IN("env", "sudo"))
        and ($args[. + 1:] | command_words | git_reads_from_remote | not)));
    def strings_run_as_shell:
      select(is_call) | .Args as $args | range($args | length) as $i
      | select(($args[$i] | command_name | IN("eval", "ssh"))
          or (($args[$i] | is_shell) and any($args[$i + 1:][]; runs_string_flag)))
      | $args[$i + 1:][] | literal_text;
    def stdin_run_as_shell:
      (select(.Cmd? | reads_stdin_as_shell)
        | .Redirs[]? | select(.Op | IN("<<", "<<-", "<<<")) | .Hdoc // .Word | literal_text),
      (select(.Type? == "BinaryCmd" and (.Op | IN("|", "|&")) and any(.Y | .. | objects; reads_stdin_as_shell))
        | .X | .. | objects | select(has("Parts") and (has("Type") | not)) | literal_text);
    if assign_reaches_more_than_git_reads or any(.. | objects; env_sets_global_config) then true
    else .. | objects | strings_run_as_shell, stdin_run_as_shell | select(contains("GIT_CONFIG_GLOBAL="))
    end
  ') || deny "$unparsed_reason"
  code_to_check=("${code_to_check[@]:1}")
  while IFS= read -r finding; do
    case "$finding" in
      '') ;;
      true) deny "$global_config_reason" ;;
      \"*) code_to_check+=("$finding") ;;
      *) deny "$unparsed_reason" ;;
    esac
  done <<<"$findings"
done
