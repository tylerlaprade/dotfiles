#!/usr/bin/env zsh
# Tests for .claude/hooks/git-signing-guard.sh: pipes shell-tool PreToolUse
# events in the Claude/Codex and Grok shapes into the hook and checks the
# decision. Run by hand: tests/git-signing-guard.zsh — exit 0 for pass, 1 for fail.

repo_root="${0:A:h:h}"
hook="$repo_root/.claude/hooks/git-signing-guard.sh"

failures=0

decision() {
  local out reason
  out="$(print -r -- "$1" | "$hook")"
  [[ -z "$out" ]] && { print allow; return; }
  reason=$(print -r -- "$out" | jq -r .hookSpecificOutput.permissionDecisionReason)
  # Grok cuts a hook's reason at 256 characters.
  (( ${#reason} < 256 )) || { print "a reason of ${#reason} characters, past the 256 Grok shows"; return; }
  print -r -- "$out" | jq -r .hookSpecificOutput.permissionDecision
}

check() {
  local expected="$1" command="$2" got event
  for event in \
    "$(jq -nc --arg c "$command" '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$c}}')" \
    "$(jq -nc --arg c "$command" '{hook_event_name:"PreToolUse",toolName:"run_terminal_command",toolInput:{command:$c}}')"; do
    got="$(decision "$event")"
    [[ "$expected" == allow && "$got" == allow ]] && continue
    [[ "$expected" == deny && "$got" == deny ]] && continue
    print -u2 -- "not ok - expected $expected, got $got: $command"
    (( failures++ ))
    return
  done
  print -- "ok - $expected: $command"
}

check deny  'git -c commit.gpgsign=false commit -m x'
check deny  'git -c commit.gpgSign=FALSE commit -m x'
check deny  'git -c "commit.gpgsign=false" commit -m x'
check deny  'git -c commit.gpgsign=0 commit -m x'
check deny  'git -c commit.gpgsign= commit -m x'
check deny  'git -c commit.gpgsign="" commit -m x'
check deny  'git commit --no-gpg-sign -m x'
check deny  'git rebase --no-gpg-sign main'
check deny  'cd repo && git config commit.gpgsign false'
check deny  'git config --local commit.gpgsign no'
check deny  'git config set commit.gpgsign off'
check deny  'git config --global --unset commit.gpgsign'
check deny  'git config --unset --local commit.gpgsign'
check deny  'git config unset commit.gpgsign'
check deny  'GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=commit.gpgsign GIT_CONFIG_VALUE_0=false git commit -m x'
check deny  "GIT_CONFIG_PARAMETERS=\"'commit.gpgsign'='false'\" git commit -m x"
check deny  'GIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  'GIT_CONFIG_GLOBAL=/dev/null git commit -m "unclosed'
check deny  'env GIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  'export GIT_CONFIG_GLOBAL=/dev/null && git commit -m x'
check deny  'cd repo && GIT_CONFIG_GLOBAL="$HOME/plain.gitconfig" git commit -m "Fix the feed"'
check deny  'echo "$(git log -1)"; GIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  $'git add a\nGIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  $'python3 - <<\'EOF\'\nprint("staged")\nEOF\nGIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  $'cat > a.txt <<EOF\na\nEOF\ncat > b.txt <<EOF\nb\nEOF\nGIT_CONFIG_GLOBAL=/dev/null git commit -m x'
check deny  "env 'GIT_CONFIG_GLOBAL=/dev/null' git commit -m x"
check deny  "bash -c 'GIT_CONFIG_GLOBAL=/dev/null git commit -m x'"
check deny  'sh -c "GIT_CONFIG_GLOBAL=/dev/null git commit -m x"'
check deny  "zsh -lc 'cd repo && GIT_CONFIG_GLOBAL=/dev/null git commit -m x'"
check deny  "find . -name .git -execdir sh -c 'GIT_CONFIG_GLOBAL=/dev/null git commit -m x' \\;"
check deny  "bash -c \"sh -c 'GIT_CONFIG_GLOBAL=/dev/null git commit -m x'\""
check deny  "eval 'GIT_CONFIG_GLOBAL=/dev/null git commit -m x'"
check deny  'echo "$(GIT_CONFIG_GLOBAL=/dev/null git commit -m x)"'
check deny  'echo "`GIT_CONFIG_GLOBAL=/dev/null git commit -m x`"'
check deny  $'bash <<\'EOF\'\nGIT_CONFIG_GLOBAL=/dev/null git commit -m x\nEOF'
check deny  $'cat > log.txt <<EOF\n$(GIT_CONFIG_GLOBAL=/dev/null git commit -m x)\nEOF'
check deny  "echo 'GIT_CONFIG_GLOBAL=/dev/null git commit -m x' | sh"
check deny  "ssh agent-mac 'cd ~/Code/dotfiles && GIT_CONFIG_GLOBAL=/dev/null git commit -m x'"
check deny  'echo "unterminated GIT_CONFIG_GLOBAL=/dev/null'
check deny  $'git add a\ngit -c commit.gpgsign=false commit -m x'
check deny  $'GIT_CONFIG_GLOBAL=/dev/null\ngit clone https://github.com/tylerlaprade/session-guard'
check deny  'export GIT_CONFIG_GLOBAL=/dev/null && git clone https://github.com/tylerlaprade/session-guard'
check deny  'GIT_CONFIG_GLOBAL=/dev/null git pull'
check deny  'GIT_CONFIG_GLOBAL=/dev/null git -c alias.x=clone commit -m x'
check deny  'env GIT_CONFIG_GLOBAL=/dev/null sh -c "git clone https://github.com/tylerlaprade/session-guard"'
check deny  'GIT_CONFIG_GLOBAL=/dev/null brew update'
check deny  'GIT_CONFIG_GLOBAL=/dev/null git clone x && GIT_CONFIG_GLOBAL=/dev/null git -C x commit -m y'

check allow 'git commit -m "Fix the feed"'
check allow 'git commit --amend --no-edit -S'
check allow 'git -c commit.gpgsign=true commit -m x'
check allow 'git -c "commit.gpgsign=true" commit -m x'
check allow 'git config --get commit.gpgsign'
check allow 'git config commit.gpgsign && echo set'
check allow 'git config commit.gpgsign'
check allow 'git log --format=%G? -5'
check allow 'git config --unset user.name'
check allow 'git -c core.pager=cat log'
check allow 'agent-ledger feedback --project dotfiles "git-signing-guard denied a command whose text contained GIT_CONFIG_GLOBAL=/dev/null"'
check allow $'python3 - <<\'EOF\'\nfrom pathlib import Path\ninstall = Path("install.sh")\ninstall.write_text(install.read_text().replace(\'step "Quiet Light theme" git clone\', \'step "Quiet Light theme" env GIT_CONFIG_GLOBAL=/dev/null git clone\'))\nEOF'
check allow $'cat > clone-theme.sh <<EOF\nGIT_CONFIG_GLOBAL=/dev/null git clone https://github.com/tylerlaprade/helix-quiet-light-theme.git\nEOF'
check allow $'grep -c clone <<< "$steps"\ncat > clone-theme.sh <<END.SH\nGIT_CONFIG_GLOBAL=/dev/null git clone https://github.com/tylerlaprade/helix-quiet-light-theme.git\nEND.SH'
check allow "rg -n 'GIT_CONFIG_GLOBAL=' install.sh"
check allow 'git commit -m "Clone the theme with GIT_CONFIG_GLOBAL=/dev/null"'
check allow 'unset GIT_CONFIG_GLOBAL && git commit -m x'
check allow 'rg -n GIT_CONFIG_GLOBAL= install.sh'
check allow "sd 'git clone' 'env GIT_CONFIG_GLOBAL=/dev/null git clone' install.sh"
check allow $'agent-ledger feedback --project dotfiles <<\'EOF\'\nGIT_CONFIG_GLOBAL=/dev/null git clone was refused\nEOF'
check allow "bash -c 'echo \"GIT_CONFIG_GLOBAL=/dev/null drops the global config\"'"
check allow "ssh agent-mac 'rg -n \"GIT_CONFIG_GLOBAL=\" ~/Code/dotfiles/install.sh'"
check allow "env GIT_CONFIG_GLOBAL=/dev/null git -c credential.helper= -c 'credential.helper=!gh auth git-credential' clone https://github.com/tylerlaprade/dotfiles-private.git ~/Code/dotfiles-private"
check allow 'GIT_CONFIG_GLOBAL=/dev/null git clone https://github.com/tylerlaprade/session-guard'
check allow 'GIT_CONFIG_GLOBAL=/dev/null /usr/bin/git -C repo fetch origin'
check allow 'GIT_CONFIG_GLOBAL=/dev/null git ls-remote https://github.com/tylerlaprade/dotfiles HEAD'
check allow 'GIT_CONFIG_GLOBAL=/dev/null git clone https://github.com/tylerlaprade/session-guard && cd session-guard && git commit -m x'
check allow "bash -c 'GIT_CONFIG_GLOBAL=/dev/null git fetch origin'"

(( failures == 0 )) || exit 1
