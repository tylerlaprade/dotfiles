#!/bin/bash
# PreToolUse guard for the shell tool of Claude Code, Codex and Grok: a
# memory-heavy command (a build, a test suite, a browser test run, a model)
# runs only through the heavy gate, which runs one such job per 8 GB of memory
# machine-wide and waits for free memory. An unwrapped one is denied with the wrapped
# command to run. Other commands that disturb the Mac share its parsing, so
# they are denied the same way with the corrected command: open -a without -g
# (the app would jump in front of Tyler) and rex server stop or restart without
# -S (an unannounced restart cuts off every session running in Rex). It reads
# the raw event with builtins only, since it runs before every shell command.
# It also denies claude purge, because purging a folder deletes the project
# entry of the git repo around it; probe-purge is the checked route. It denies
# git commit --amend when HEAD's Agent-Session-Id trailers name any session but
# the one amending, or none, since the amend would replace another session's or
# Tyler's commit. A command that names a package manager, a download tool or one
# of Tyler's command rules goes on to command-rules.sh, sourced only then, which
# denies a worker an install, removal, download or new dependency its lead hasn't
# approved, and any session git commit --no-verify, a git identity override and
# the like. A command that may delete something goes on to
# session-store-guard.sh, sourced only then, which denies removing, moving or
# trashing a session store and deleting several sessions at once. A command that
# may run git commit, git push or commit-own goes on to failed-command-guard.sh,
# sourced only then, which holds it while the session's latest shell command
# failed. Those checks
# live here rather than in hooks of their own so no extra process starts before
# every shell command, and they cut text with regex captures, since bash's
# pattern cuts take seconds on a long command.
# Before any check it lets through the exact command that points a repo's
# snapshot back at its working tree, ln -sfh ~/Code/dotfiles
# ~/.local/share/dotfiles/current or its agents twin, so if a committed guard
# ever denies every command, an agent can still undo it and fix the guard in
# the working tree.

IFS= read -r -d '' input
reversal='"command"[[:space:]]*:[[:space:]]*"ln -sfh ~/Code/(dotfiles ~/\.local/share/dotfiles|agents ~/\.local/share/agents)/current"'
[[ "$input" =~ $reversal ]] && exit 0
hook_harness=''
[[ ${1:-} != --harness ]] || hook_harness=${2:-}

command_field='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
[[ "$input" =~ $command_field ]] || exit 0
command=${BASH_REMATCH[1]}

if [[ "$command" == *purge* ]]; then
  quote=$'(\\\\?[\'"])?'
  purge_call="((^|[^[:alnum:]_.-]|\\\\[nt])claude${quote}([[:space:]]+-[^[:space:]]+)*[[:space:]]+purge"
  purge_call+="|[Cc][Ll][Aa][Uu][Dd][Ee][[:alnum:]_]*${quote}[[:space:]]*,[[:space:]]*${quote}purge)(.*)$"
  arguments_field=$'^(([^];&|)`\\\\\n]|\\\\[^n])*)'
  read_only=$'(^|[[:space:],"\'\\\\])(--dry-run|--help|-h)([[:space:],"\'\\\\]|$)'
  unchecked=$command
  while [[ "$unchecked" =~ $purge_call ]]; do
    unchecked=${BASH_REMATCH[${#BASH_REMATCH[@]}-1]}
    [[ "$unchecked" =~ ^[[:alnum:]_-] ]] && continue
    [[ "$unchecked" =~ $arguments_field ]]
    [[ "${BASH_REMATCH[1]}" =~ $read_only ]] && continue
    reason='Purge a probe with probe-purge <folder> instead: claude purge also deletes the project entry of the git repo around it and every transcript under it. --dry-run and --help still run; to only mention it, read that text from a file.'
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason"
    exit 0
  done
fi


command_rules_words='brew|npm|npx|pnpm|yarn|bun|cargo|pip|uv|gem|go |mas |add-dependency|installer|curl|wget|approve-install|Applications/|Brewfile|install-approvals'
command_rules_words+='|no-veri|[Hh][Oo][Oo][Kk][Ss][Pp][Aa][Tt][Hh]|[Uu][Ss][Ee][Rr]\.|[Dd][Ii][Ff][Ff]\.[Ee][Xx][Tt][Ee][Rr][Nn][Aa][Ll]|gpg|[Kk][Ii][Ll][Ll][Aa][Gg][Ee][Nn][Tt]'
command_rules_words+='|[Vv][Oo][Ll][Uu][Mm][Ee]|[Mm][Uu][Tt][Ee][Dd]|commit|[Cc][Hh][Rr][Oo][Mm][Ee]|sfltool|run[[:space:]]+(list|ls)[^;&|]*[[:space:]]-c|gh[[:space:]]+(run|pr)|tail[[:space:]]+[^;&|]*-[[:alnum:]-]*[fF]|line-buffered|rex[^;&|]*Review|codex[^;&|]*[[:space:]]queue|codex-send[^[:alnum:]]*[[:space:]][^-]'
command_rules_words+='|[Rr][Uu][Ll][Ee][Ss][Ee][Tt]|[Pp][Rr][Oo][Tt][Ee][Cc][Tt][Ii][Oo][Nn]'
command_rules_words+='|git[^;&|]*[[:space:]](stash|reset|checkout|switch|restore|clean)'
command_rules_words+='|git[^;&]*[[:space:]]diff[^;&]*[|][^;&]*git[^;&|]*[[:space:]]apply'
load_command_rules() {
  local hooks_folder=${BASH_SOURCE[0]%/*} command_rules_file
  ! declare -F check_command_rules >/dev/null || return 0
  for command_rules_file in "$hooks_folder/command-rules.sh" "$hooks_folder/../../.claude/hooks/command-rules.sh" "$HOME/.local/share/dotfiles/current/.claude/hooks/command-rules.sh"; do
    [[ -f $command_rules_file ]] && break
  done
  # shellcheck source-path=SCRIPTDIR source=command-rules.sh
  source "$command_rules_file"
}
if [[ "$command" =~ $command_rules_words ]]; then
  load_command_rules
  check_command_rules "$command" "$input"
fi

outward_call='(^|[^[:alnum:]_.-]|\\n)gh(-background)?([[:space:]]+(-R|--repo)[[:space:]=]*[^[:space:]]+)?[[:space:]]+(issue|pr|api|repo|release|discussion)'
if [[ "$command" =~ $outward_call ]]; then
  outward_acts=$HOME/.local/share/agents/current/lib/outward_acts.py
  if [[ -r $outward_acts ]]; then
    outward_verdict=$(printf '%s' "$input" | /opt/homebrew/bin/python3 -I "$outward_acts") ||
      outward_verdict='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"The check on GitHub writes failed, so whether this one is allowed is unknown. Report the broken check instead of working around it."}}'
    if [[ -n $outward_verdict ]]; then
      printf '%s\n' "$outward_verdict"
      exit 0
    fi
  fi
fi

if [[ "$command" == *--amend* ]]; then
  amend_call='^((.*[^[:alnum:]_.-])?)git(([[:space:]]+[^;&|[:space:]]+)*)[[:space:]]+commit([[:space:]]+[^;&|[:space:]]+)*[[:space:]]+--amend([^[:alnum:]-]|$)'
  if [[ "$command" =~ $amend_call ]]; then
    before=${BASH_REMATCH[1]}
    git_options=${BASH_REMATCH[3]}
    folder_option='-C[[:space:]]+(\\"([^\\]*)\\"|([^[:space:]\\]+))'
    last_change_folder='^((.*[;&|(`{[:space:]]|.*\\n)?)cd[[:space:]]+(\\"([^\\]*)\\"|([^[:space:];&|\\]+))'
    repo=
    if [[ "$git_options" =~ $folder_option ]]; then
      repo=${BASH_REMATCH[2]}${BASH_REMATCH[3]}
    elif [[ "$before" =~ $last_change_folder ]]; then
      repo=${BASH_REMATCH[4]}${BASH_REMATCH[5]}
    fi
    session_of_event "$input"
    native_hook_harness
    cwd_of_event "$input"
    if [[ $event_harness == codex && -n $event_turn ]]; then
      session_name "$event_session" "$event_turn" codex
      [[ -n $found_session ]] || deny_command "Make a new commit instead: this native hook's own session could not be verified from its exact turn."
      session=$found_session
    else
      [[ $event_harness != codex ]] || deny_command "Make a new commit instead: this Codex hook has no exact native turn to verify its session."
      session_name "$event_session" '' "$event_harness"
      session=$event_session
    fi
    repo=${repo/#\~/$HOME}
    repo=${repo/#\$HOME/$HOME}
    [[ -z "$repo" ]] && repo=$event_cwd
    [[ "$repo" == /* ]] || repo="$event_cwd/$repo"
    if head_sessions=$(git -C "$repo" log -1 --format='%(trailers:key=Agent-Session-Id,valueonly)' 2>/dev/null); then
      others=$(grep -vxF -e "$session" -e '' <<<"$head_sessions")
      if [[ -z "$session" || -z "${head_sessions//[[:space:]]/}" || -n "$others" ]]; then
        maker=$(git -C "$repo" log -1 --format='%(trailers:key=Agent-Session,valueonly,separator=%x2C )' 2>/dev/null)
        [[ -z "${head_sessions//[[:space:]]/}" ]] && maker="no agent session, so Tyler or an old commit"
        [[ -z "$maker" ]] && maker="another session"
        shown_repo=${repo/#"$HOME"/\~}
        ((${#shown_repo} <= 40)) || shown_repo="…${shown_repo: -39}"
        reason="Make a new commit instead: HEAD in ${shown_repo//[\"\\]/} was made by ${maker//[\"\\]/}, not this session, and --amend would replace it. If --amend is only text, pass that text with -F."
        printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason"
        exit 0
      fi
      head_harnesses=$(git -C "$repo" log -1 --format='%(trailers:key=Agent-Harness,valueonly)' 2>/dev/null)
      harness_matches=1
      [[ -n $head_harnesses ]] || harness_matches=''
      while IFS= read -r head_harness; do
        case $head_harness in
          'Claude Code'|claude) head_harness=claude ;;
          Codex|codex) head_harness=codex ;;
          Grok|grok) head_harness=grok ;;
          Antigravity|antigravity) head_harness=antigravity ;;
          'Muse Code'|muse) head_harness=muse ;;
          OpenCode|opencode) head_harness=opencode ;;
          *) harness_matches='' ;;
        esac
        [[ $head_harness == "$event_harness" ]] || harness_matches=''
      done <<<"$head_harnesses"
      [[ -n $harness_matches ]] || deny_command "Make a new commit instead: --amend needs HEAD's harness, its Agent-Harness trailer, to match this session's ($event_harness), and it is different or unknown."
    fi
  fi
fi

removal_word='(^|[^[:alnum:]_.-]|\\n)(rm|rmdir|unlink|trash|srm|mv|rsync|find|fd|xargs|tar|zip|delete|clean)([^[:alnum:]_.-]|$)'
code_removal='rmtree|remove_tree|removedirs|\.unlink|unlink\(|\.rmdir|rmdir\(|os\.remove|os\.rename|os\.replace|shutil\.move|\.rename\(|rimraf|rmSync|unlinkSync|rmdirSync|renameSync|fs\.rm|fs\.rename|send2trash|trashItem|delete POSIX file'
script_file='\.(sh|zsh|bash|py|js|mjs|cjs|ts|rb|pl)([^[:alnum:]_]|$)'
session_gate="$removal_word|$code_removal|$script_file"
if [[ "$command" =~ $session_gate ]]; then
  hooks_folder=${BASH_SOURCE[0]%/*}
  for session_store_guard in "$hooks_folder/session-store-guard.sh" "$hooks_folder/../../.claude/hooks/session-store-guard.sh" "$HOME/.local/share/dotfiles/current/.claude/hooks/session-store-guard.sh"; do
    [[ -f $session_store_guard ]] && break
  done
  # shellcheck source-path=SCRIPTDIR source=session-store-guard.sh
  source "$session_store_guard"
  load_command_rules
  cwd_of_event "$input"
  check_session_stores "$command" "$event_cwd" "$removal_word" "$code_removal" "$script_file"
fi

commit_or_push='(^|[;&|({]|\\n|[[:space:]])(git([[:space:]]+-[Cc][[:space:]]+[^;&|[:space:]]+|[[:space:]]+--?[[:alnum:]-]+(=[^;&|[:space:]]*)?)*[[:space:]]+(commit|push)|([^;&|[:space:]]*/)?commit-own)([[:space:];&|)]|\\n|$)'
searched_for=$'(^|[;&|({[:space:]]|\\\\n)(rg|grep)([[:space:]][^;&|\\\\\'"]*)?(\'[^\\\\\']*\'|\\\\"[^\\\\"$`]*\\\\")'
run_command=$command
if [[ "$run_command" =~ $commit_or_push ]]; then
  while [[ "$run_command" =~ $searched_for ]]; do
    run_command=${run_command/"${BASH_REMATCH[0]}"/${BASH_REMATCH[1]}rg }
  done
fi
if [[ "$run_command" =~ $commit_or_push ]]; then
  outward_step=${BASH_REMATCH[2]}
  [[ $outward_step == *commit-own ]] && outward_step=commit-own || outward_step="git ${BASH_REMATCH[5]}"
  hooks_folder=${BASH_SOURCE[0]%/*}
  for failed_command_guard in "$hooks_folder/failed-command-guard.sh" "$hooks_folder/../../.claude/hooks/failed-command-guard.sh" "$HOME/.local/share/dotfiles/current/.claude/hooks/failed-command-guard.sh"; do
    [[ -f $failed_command_guard ]] && break
  done
  # shellcheck source-path=SCRIPTDIR source=failed-command-guard.sh
  source "$failed_command_guard"
  check_failed_command "$input" "$outward_step"
fi

mentions='open|rex|cargo|xcodebuild|swift|hex|playwright|--test|vitest|jest|(npm|pnpm|yarn|bun)[[:space:]]+(run[[:space:]]+)?test|demucs|whisper|mlx_|ollama|llama-|decision-queue|queue_calls|native-operator|queue-runtime/|queue-client.mjs|--native-context'
[[ "$command" =~ $mentions ]] || exit 0
rex_waits_on_tyler='[[:space:]](-s|--session)([[:space:]]+|=)([\\"]|'"'"')*Needs you'
if [[ "$command" == *on_completion* ]]; then
  raw_keep_open='on_completion([\\"]|'"'"')*[[:space:]]*:[[:space:]]*false'
  if [[ "$command" =~ api[[:space:]]+call && "$command" == *new_block* && "$command" =~ $raw_keep_open && ! "$command" =~ $rex_waits_on_tyler ]]; then
    printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Leave out on_completion false, or the tab never closes. Use rex run --focus=false --wait instead, which returns the exit status, and send the output to a file, which keeps even a failure'"'"'s."}}'
    exit 0
  fi
fi

starts=$'[;&|(`{]|\\\\n'
lead='[[:space:]]*(([[:alpha:]_][[:alnum:]_]*=([^[:space:];&|\\]|\\[^n])*|time|nohup|exec|command|env|nice|codex-job[[:space:]]+[^[:space:];&|]+|caffeinate( -[[:alpha:]]+)*|timeout( -[^[:space:]]+)* [0-9.]+[smhd]?|if|then|else|elif|do|while|until)[[:space:]]+)*'
runner='((npx|bunx|pnpx|pnpm exec|pnpm dlx|npm exec|yarn|uv run|uvx)[[:space:]]+)?'
folder='([^[:space:];&|()`\\=]*/)?'
cargo='cargo([[:space:]]+[-+][^[:space:];&|]*)*[[:space:]]+(build|b|test|t|run|r|check|c|clippy|nextest|bench|install|rustc|doc|llvm-cov|miri)'
tools="($cargo|xcodebuild|swift[[:space:]]+(build|test|run)"
tools+='|hex[[:space:]]+(transcribe|listen|model[[:space:]]+(use|install|switch|check|transcribe))'
tools+='|playwright[[:space:]]+test|node([[:space:]]+-[^[:space:];&|]*)*[[:space:]]+--test|vitest|jest'
tools+='|(npm|pnpm|yarn|bun)[[:space:]]+(run[[:space:]]+)?test(:[^[:space:];&|]*)?'
tools+='|demucs|whisper|whisper-cli|mlx_whisper|mlx_lm\.[[:alpha:]_]+|ollama[[:space:]]+(run|serve)|llama-(cli|server)'
tools+='|python[0-9.]*([[:space:]]+-[[:alpha:]]+)*[[:space:]]+-m[[:space:]]+(demucs|whisper|mlx_whisper|mlx_lm(\.[[:alpha:]_]+)?)'
rex_option='[[:space:]]+(-v+|--autostart(=[^[:space:];&|]*)?|--[[:alpha:]]+=[^[:space:];&|]*|(-S|-C|--server|--client|--timeout|--color)[[:space:]]+[^[:space:];&|]+|-[SC][^[:space:];&|]+)'
tools+="|open|rex(${rex_option})*[[:space:]]+(server[[:space:]]+(stop|restart)|run|split|window[[:space:]]+new|(block[[:space:]]+)?send))"
ends=$'[[:space:];&|)`\'\\\\]'
heavy="($starts)$lead$runner$folder$tools$ends"
tool_at_end="$runner$folder$tools$ends\$"
open_tool='(^|/)open$'
open_foreground='[[:space:]]-[[:alpha:]]*a'
open_background='[[:space:]]-[[:alpha:]]*g'
rex_tool='[[:space:]]server[[:space:]]+(stop|restart)$'
rex_through_prefix='^([^[:space:]]*/)?rex'
rex_names_server='[[:space:]](-S|--server)'
run_on_host_advice=" For a command's output from another Mac, use run-on-host HOST COMMAND, which opens no tab."
rex_send='(^|[[:space:]/])rex([[:space:]].*)?[[:space:]]send$'
rex_new_block='(^|[[:space:]/])rex([[:space:]].*)?[[:space:]](run|split|window[[:space:]]+new)$'
rex_last_focus='^(.*[[:space:]]--focus(=([^[:space:]]*))?)([[:space:]]|$)'
rex_keep_open='^(.*)([[:space:]]--keep-open(=true)?)([[:space:]]|$)'
rex_command_separator='^[[:space:]]--[[:space:]]+'
logs_its_output='zsh -c '"'"'\"$@\" >LOG 2>&1'"'"' - '
xcodebuild_query='^[^;&|()]*[[:space:]]-(version|showsdks|list|showBuildSettings|showBuildSettingsForIndex|showdestinations|showTestPlans|showComponent|checkFirstLaunchStatus|find|help|usage|license)([[:space:];&|)]|$)'

cargo_listing='^[[:space:]]+--list([[:space:]]|$|[;&|)])'
tool_help='^[[:space:]]+(--help|-h)([[:space:]]|$|[;&|)])'
passes_options_on='(^|/)(open|(npm|pnpm|yarn|bun)[[:space:]].*)$'

heredoc=$'<<-?[[:space:]]*(\\\\?[\'"])?([[:alnum:]_.-]+)'
newline='\n'

plain='([^'"'"'\\]|\\[^"])*'
quoted="^($plain)('[^']*'|"'\\"([^\\]|\\[^"])*\\")'

simple_substitution='\$\([^]()'"'"'"\\`]*\)'
simple_double_quoted='\\"([^\\$`]|\\\\([^\\"]|\\[^"])|\\[^\\"]|'"$simple_substitution"'|\$[^(\\`])*\$?\\"'
surely_parsed="^([[:space:];&|()]|\\\\[nt]|([^][:space:];&|()'\\\`#\$]|\\]|\\\$([^'\\\`]|\\{#)|'[^']*'|$simple_double_quoted)#*)*\$"

wrap_code() {
  local original=";$1 " rest=";$1 " masked='' filler out='' copied=0 offset=0 tail match before core tool start
  while [[ "$rest" =~ $quoted ]]; do
    filler=_
    while ((${#filler} < ${#BASH_REMATCH[3]})); do filler+=$filler; done
    masked+=${BASH_REMATCH[1]}${filler:0:${#BASH_REMATCH[3]}}
    rest=${rest:${#BASH_REMATCH[0]}}
  done
  masked+=$rest
  tail=$masked
  while [[ "$tail" =~ $heavy ]]; do
    match=${BASH_REMATCH[0]}
    before=${tail%%"$match"*}
    core=${match%?}
    [[ "$match" =~ $tool_at_end ]]
    tool=${BASH_REMATCH[0]%?}
    start=$((offset + ${#before} + ${#core} - ${#tool}))
    offset=$((offset + ${#before} + ${#core}))
    tail=${masked:offset}
    if [[ "$tool" == *xcodebuild* && "$tail" =~ $xcodebuild_query ]]; then
      continue
    fi
    [[ "$tool" == *cargo*install && "$tail" =~ $cargo_listing ]] && continue
    [[ "$tail" =~ $tool_help && ! "$tool" =~ $passes_options_on ]] && continue
    if [[ "$tool" =~ $open_tool ]]; then
      segment=${tail%%[;&|)\`]*}
      segment=${segment%%"$newline"*}
      [[ "$segment" =~ $open_foreground && ! "$segment" =~ $open_background ]] || continue
      out+=${original:copied:offset-copied}" -g"
      copied=$offset
      foregrounds_apps=1
    elif [[ "$tool" =~ $rex_tool ]]; then
      segment=${tail%%[;&|)\`]*}
      segment=${segment%%"$newline"*}
      [[ " $tool$segment" =~ $rex_names_server ]] && continue
      [[ "$tool" =~ $rex_through_prefix ]]
      out+=${original:copied:start+${#BASH_REMATCH[0]}-copied}" -S HOST"
      copied=$((start + ${#BASH_REMATCH[0]}))
      stops_local_server=1
    elif [[ "$tool" =~ $rex_send ]]; then
      [[ "$tool" =~ $rex_through_prefix ]]
      out+=${original:copied:start-copied}"checked-rex"
      copied=$((start + ${#BASH_REMATCH[0]}))
      sends_to_pane=1
    elif [[ "$tool" =~ $rex_new_block ]]; then
      segment=${tail%%[;&|)\`]*}
      segment=${segment%%"$newline"*}
      rex_arguments=${segment%%[[:space:]]--[[:space:]]*}
      focus_flag_at=$offset
      [[ "$tool" == *run && " $tool" =~ $rex_names_server ]] && remote_run_advice=$run_on_host_advice
      if [[ " $tool$rex_arguments" =~ $rex_last_focus ]]; then
        # rex parses flags with pflag, where the last --focus wins, so --focus=false goes after an explicit one.
        focus_flag_at=$((start + ${#BASH_REMATCH[1]} - 1))
        if [[ ${BASH_REMATCH[3]} == false ]]; then focus_flag_at=''; else asks_for_focus=1; fi
      fi
      keep_open_at=''
      if [[ ! "${original:start:${#tool}+${#rex_arguments}}" =~ $rex_waits_on_tyler && " $tool$rex_arguments" =~ $rex_keep_open ]]; then
        keep_open_at=$((start + ${#BASH_REMATCH[1]} - 1))
        keep_open_ends=$((keep_open_at + ${#BASH_REMATCH[2]}))
        keeps_tab_open=1
      fi
      if [[ -n "$focus_flag_at" && ( -z "$keep_open_at" || focus_flag_at -le keep_open_at ) ]]; then
        out+=${original:copied:focus_flag_at-copied}" --focus=false"
        copied=$focus_flag_at
        takes_focus=1
        focus_flag_at=''
      fi
      if [[ -n "$keep_open_at" ]]; then
        out+=${original:copied:keep_open_at-copied}
        copied=$keep_open_ends
      fi
      if [[ -n "$focus_flag_at" ]]; then
        out+=${original:copied:focus_flag_at-copied}" --focus=false"
        copied=$focus_flag_at
        takes_focus=1
      fi
      if [[ -n "$keep_open_at" && "${segment:${#rex_arguments}}" =~ $rex_command_separator ]]; then
        command_at=$((offset + ${#rex_arguments} + ${#BASH_REMATCH[0]}))
        out+=${original:copied:command_at-copied}$logs_its_output
        copied=$command_at
      fi
    else
      out+=${original:copied:start-copied}"heavy "
      copied=$start
      runs_heavy=1
    fi
  done
  out+=${original:copied}
  out=${out#;}
  wrapped+=${out% }
}

pending=$command
wrapped=''
runs_heavy=''
foregrounds_apps=''
stops_local_server=''
takes_focus=''
sends_to_pane=''
asks_for_focus=''
remote_run_advice=''
keeps_tab_open=''
while [[ "$pending" =~ $heredoc ]]; do
  marker=${BASH_REMATCH[0]}
  word=${BASH_REMATCH[2]}
  rest=${pending#*"$marker"}
  [[ "$rest" == *"$newline"* ]] || break
  body=$newline${rest#*"$newline"}
  if [[ "$body" == *"$newline$word$newline"* ]]; then
    text=${body%%"$newline$word$newline"*}$newline$word
    after=$newline${body#*"$newline$word$newline"}
  elif [[ "$body" == *"$newline$word" ]]; then
    text=$body
    after=''
  else
    break
  fi
  wrap_code "${pending%%"$marker"*}$marker${rest%%"$newline"*}"
  wrapped+=$text
  pending=$after
done
wrap_code "$pending"
if [[ -z "$runs_heavy$foregrounds_apps$stops_local_server$takes_focus$sends_to_pane$keeps_tab_open" ]]; then
  case "$command" in
    *decision-queue*|*queue_calls*|*native-operator*|*queue-runtime/*|*queue-client.mjs*|*--native-context*)
      queue_calls=$HOME/.local/share/agents/current/lib/queue_calls.py
      if [[ ! -r $queue_calls ]]; then
        printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"The native queue context provider is not installed; no queue command ran"}}'
        exit 0
      fi
      printf '%s' "$input" | /opt/homebrew/bin/python3 -I "$queue_calls" --rewrite
      exit $?
      ;;
    *) exit 0 ;;
  esac
fi

if [[ -z "$runs_heavy$foregrounds_apps$stops_local_server$asks_for_focus$keeps_tab_open" && "$command" != *'<<'* && "$command" =~ $surely_parsed ]] &&
  changed=$(jq -c --argjson command "\"$wrapped\"" 'if .toolInput then .toolInput.command = $command else .tool_input.command = $command end' <<<"$input"); then
  refusal=$("${BASH_SOURCE[0]}" --harness "$hook_harness" <<<"$changed")
  if [[ -n "$refusal" ]]; then
    printf '%s\n' "$refusal"
    exit 0
  fi
  rewrote=''
  [[ -z "$takes_focus" ]] || rewrote+="Added --focus=false to this command's rex run, split or window new, so the new block doesn't take Tyler's focus. Write it yourself next time.$remote_run_advice"
  [[ -z "$sends_to_pane" ]] || rewrote+="${rewrote:+ }Ran rex send through checked-rex, which refuses words aimed at an agent's chat, where they would pass for Tyler's. Message a session with agent-send."
  jq -c --arg rewrote "$rewrote" '{hookSpecificOutput: ({hookEventName: "PreToolUse", updatedInput: (.toolInput // .tool_input), additionalContext: $rewrote} + if .turn_id then {permissionDecision: "allow"} else {} end)}' <<<"$changed"
  exit 0
fi

reason=''
[[ -z "$runs_heavy" ]] || reason+='Put heavy before each build, test or model run: it waits for free memory, so background it if long. '
[[ -z "$foregrounds_apps" ]] || reason+='Add -g to open -a, or the app jumps in front of whatever Tyler is doing. '
[[ -z "$takes_focus" ]] || reason+="Add --focus=false to rex run, split or window new, or the new block takes Tyler's focus. "
[[ -z "$sends_to_pane" ]] || reason+="Put checked-rex in place of rex before send: it refuses words aimed at an agent's chat, where they would pass for Tyler's. "
[[ -z "$keeps_tab_open" ]] || reason+='Drop --keep-open, or the tab never closes. Name a file as LOG to keep the output, even of a failure, and add --wait for the exit status. '
[[ -z "$stops_local_server" ]] || reason+='Add -S HOST (its label) to rex server stop or restart, or every local Rex session is cut off. '
reason+="Corrected command: $wrapped"
printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason"
