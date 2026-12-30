# shellcheck shell=bash
# Sourced by heavy-guard.sh for a command that may delete something, so the hook parses this only then: denies
# removing, moving or trashing a session store (the Claude, Codex, Grok, Antigravity and OpenCode transcripts,
# recall's index and saved copies, ~/Backups), a path inside one or a folder holding one, by rm, mv, trash, find, fd,
# rsync --delete, tar or zip moves, xargs, a shell string or path list in code, a deletion in code of a path named as a
# store, or a temporary script the command runs; and deleting several sessions at once with a harness's own delete
# command. A probe's session is deleted by probe-purge, which also closes the Rex tab running it, and its Claude folder is purged by probe-purge too. It reads a
# command line by line and never cuts or rewrites the whole text, since bash 3.2's pattern substitutions take
# seconds on a long command.

# check_session_stores COMMAND INPUT REMOVAL_WORD CODE_REMOVAL SCRIPT_FILE: the hook's command and raw event, and the
# gate's own patterns, which the checks reuse.
check_session_stores() {
  local command=$1 input=$2 removal_word=$3 code_removal=$4 script_file=$5
  local -a session_stores=(
    "$HOME/.claude/projects" "$HOME/.codex/sessions" "$HOME/.codex/archived_sessions" "$HOME/.grok/sessions"
    "$HOME/.gemini/antigravity-cli/brain" "$HOME/.gemini/antigravity-cli/conversations" "$HOME/.local/share/opencode"
    "$HOME/.local/share/recall/gone" "$HOME/.recall.db" "$HOME/Backups"
  )
  local home_prefix='(~|[$]HOME|[$][{]HOME[}]|'"$HOME"')'
  local store_named='\.claude[^[:alnum:]]{1,8}projects|\.codex[^[:alnum:]]{1,8}(archived_)?sessions|\.grok[^[:alnum:]]{1,8}sessions|antigravity-cli[^[:alnum:]]{1,8}(brain|conversations)|share[^[:alnum:]]{1,8}opencode|recall[^[:alnum:]]{1,8}gone|\.recall\.db|'"$home_prefix"'/Backups'
  local parent_named='((^|[^=]|[^[:space:]]=)~|[$]HOME|[$][{]HOME[}]|'"$HOME"')(/[.](claude|codex|grok|gemini(/antigravity-cli)?|local(/share(/recall)?)?))?/?([^[:alnum:]_./-]|$)'
  local code_concern="$code_removal"$'|os[.]system|os[.]popen|subprocess|execSync|spawnSync|system[(]|["\'](/bin/|/usr/bin/)?(rm|rmdir|unlink|trash|mv)["\']'
  local embedded_shell=$'(os[.]system|os[.]popen|subprocess[.][[:alpha:]_]+|execSync|spawnSync|system)[(][[:space:]]*["\']([^"\']*)(.*)$'
  local array_removal=$'["\']([^]["\'[:space:],]*/)?(rm|rmdir|unlink|trash|mv)["\'][[:space:]]*,([^]]*)(.*)$'
  local quoted_element=$'^[[:space:]]*["\']([^"\']*)["\'][[:space:]]*$'
  local heredoc_start=$'^((.*[^<])?)<<-?[[:space:]]*["\']?([[:alnum:]_.-]+)'
  local single_quote_close=$'^([^\']*)\'(.*)$'
  local double_quote_close='^([^"]*)"(.*)$'
  local first_quote=$'^[^"\']*(["\'])'
  local code_feeder='(^|[;&|(`{[:space:]])(python[0-9.]*|node|bun|deno|perl|ruby|osascript)([[:space:]][^;&|]*)?$'
  local inline_code='(^|[;&|(`{[:space:]])(python[0-9.]*|node|bun|deno|perl|ruby|osascript)[^;&|]*[[:space:]]-(c|e|-eval|[[:alnum:]]*e)([[:space:]]|$)'
  local code_script='^#!.*(python|node|bun|deno|perl|ruby|osascript)'
  local deletion_receiver='([[:alpha:]_][[:alnum:]_]*)[.](unlink|rmdir|rename)[(]'
  local deletion_call='(rmtree|remove_tree|removedirs|remove|rmdir|unlink|rename|replace|move|rmSync|unlinkSync|rmdirSync|renameSync|rm|send2trash|trashItem|rimraf)[(]([^)]*)'
  local identifier_token='^[^[:alpha:]_]*([[:alpha:]_][[:alnum:]_]*)(.*)$'
  local piped_to_shell='[|][[:space:]]*(bash|sh|zsh|dash)([[:space:]]|$)'
  local piped_to_code='[|][[:space:]]*(python[0-9.]*|node|bun|deno|perl|ruby|osascript)([[:space:]]|$)'
  local code_interpreter='^(python[0-9.]*|node|bun|deno|perl|ruby|osascript)$'
  local code_extension='[.](py|js|mjs|cjs|ts|rb|pl)$'
  local line_quoted=$'^([^"\']*)("[^"]*"|\'[^\']*\')'
  local shell_line="$removal_word|$script_file"'|(^|[^[:alnum:]_])(cd|pushd|for|read)[[:space:]]|[[:alpha:]_][[:alnum:]_]*='
  local first_wildcard=$'^([^*?[{$`]*/)([^/]*[*?[{$`][^/]*)'
  local variable_or_brace=$'[$`{]'
  local substitution=$'^[$][(]([^)]*)|^`([^`]*)'
  local home_variable='^([$]HOME|[$][{]HOME[}])(/|$)'
  local leading_variable='^[$][{]?([[:alpha:]_][[:alnum:]_]*)[}]?(.*)$'
  local bulk_filter='^--(older-than|min-size|keep-recent|all)'
  local loop_start='(^|[^[:alnum:]_])(for|while|until)[[:space:]]'
  local loop_end='(^|[^[:alnum:]_])done([^[:alnum:]_]|$)'
  local find_removal='-delete|-exec(dir)?[[:space:]]+[^[:space:]]*(rm|trash|mv|unlink|srm)([[:space:]]|$)'
  local fd_removal='(-x|-X|--exec|--exec-batch)[[:space:]]+[^[:space:]]*(rm|trash|mv|unlink|srm)([[:space:]]|$)'
  local zip_move='[[:space:]](-[[:alnum:]]*m|--move)'
  local shell_name='^(bash|sh|zsh|dash)$'
  local shell_feeder='(^|[;&|(`{[:space:]])(bash|sh|zsh|dash|ssh)([[:space:]][^;&|]*)?$'
  local interpreter='^(bash|sh|zsh|dash|python[0-9.]*|node|bun|deno|perl|ruby|osascript)$'
  local assignment_word='^([[:alpha:]_][[:alnum:]_]*)='
  local duration='^[0-9.]+[smhd]?$'
  local redirection='^[0-9]*(>>?|<<?|[<>]&)'
  local bare_redirection='^[0-9]*(>>?|<<?|[<>]&)$'
  local leading_space='^[[:space:]]*(.*)$'
  local wrapper='^(sudo|doas|command|builtin|exec|nohup|time|env|nice|caffeinate|timeout|gtimeout|heavy|then|do|else|if|elif|while|until|export|local|declare|readonly|typeset|!)$'
  local option_value='^(-[BbcDEeFIiJLlmOoPpQRSWw]|--(remote|enable|disable|remote-auth-token-env|config|debug-file|leader-socket|log-level|profile))$'
  local temporary_folder="^(/private)?(/tmp/|/var/folders/)|^$HOME/\\.cache/"
  local relevant_piece="$removal_word|$script_file"'|(^|[^[:alnum:]_])(cd|pushd|for|read|codex|grok|opencode|agy|ssh|eval|bash|sh|zsh|dash)([[:space:]]|$)|^[[:space:]]*((export|local|readonly|declare)[[:space:]]+)?[[:alpha:]_][[:alnum:]_]*='
  local command_name=$'^[\'"`({$\\\\]*(.*/)?([^/]*)$'
  local inner_command=$'[$][(]([^)]*)(.*)$|`([^`]*)(.*)$'
  local cwd_field='"(cwd|workspaceRoot)"[[:space:]]*:[[:space:]]*"([^"]*)"'
  local session_id_shape='^[0-9a-fA-F-]{36}$'
  local meta_folder='"cwd":"([^"]*)"'
  local recursive_option='^(-[[:alnum:]]*[rR][[:alnum:]]*|--recursive)$'
  local base=$PWD
  [[ $input =~ $cwd_field ]] && base=${BASH_REMATCH[2]}
  local -a assigned_names=()
  local -a assigned_values=()
  local checked_scripts=' '
  local whole_text=$command

  # Sets fields to TEXT split at the characters SEPARATORS.
  split_on() {
    IFS=$1 read -r -d '' -a fields <<<"$2"
    local last=$((${#fields[@]} - 1))
    ((last >= 0)) && fields[last]=${fields[last]%$'\n'}
  }

  # Denies the command with the FIX that leads it, then gives the route for a deletion Tyler wants.
  deny_deletion() {
    deny_with "$1 If Tyler wants it gone, give him the command to run after ! or in his terminal, saying what and how much it deletes."
  }

  deny_with() {
    local reason=${1//[\"\\]/}
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "${reason//[[:cntrl:]]/}"
    exit 0
  }

  check_project_folder() {
    local target=${1//[\"\']/}
    [[ -z $target || $target == -* ]] && return
    locate "$target" "$base"
    if [[ $folder == "$HOME/Code" || $folder == "$HOME"/Code/*/.git ]] ||
      [[ $folder == "$HOME"/Code/* && ${folder#"$HOME"/Code/} != */* && (-z $pattern || ${target##*/} == '*' || ${target##*/} == '.*') ]]; then
      shorten "${folder/#"$HOME"/\~}${pattern:+/$pattern}" 50
      deny_deletion "Move $shown to the Trash with trash instead of rm -r: a project folder deleted with rm can't be undone."
    fi
  }

  session_started_in() {
    local file first_line=''
    session_folder=
    case $1 in
      codex)
        for file in "$HOME"/.codex/sessions/*/*/*/rollout-*-"$2".jsonl "$HOME"/.codex/archived_sessions/rollout-*-"$2".jsonl; do
          [[ -f $file ]] || continue
          IFS= read -r first_line <"$file"
          [[ $first_line =~ $meta_folder ]] && session_folder=${BASH_REMATCH[1]}
          return
        done
        ;;
      grok)
        for file in "$HOME"/.grok/sessions/*/"$2"; do
          [[ -d $file ]] || continue
          file=${file%/*}
          file=${file##*/}
          printf -v session_folder '%b' "${file//%/\\x}"
          return
        done
        session_folder=$(sqlite3 -readonly "$HOME/.grok/sessions/session_search.sqlite" "select cwd from session_docs where session_id = '$2'" 2>/dev/null)
        ;;
      *) deny_with "session-store-guard.sh has no way to look up where a $1 session started." ;;
    esac
  }

  check_probe_session() {
    local id=${2//[\"\']/}
    session_folder=
    [[ $id =~ $session_id_shape ]] && session_started_in "$1" "$id"
    if [[ $session_folder =~ $temporary_folder ]]; then
      deny_with "Delete a probe's $1 session with probe-purge --$1 $id, not $1 itself: it also closes the Rex tab still running it."
    fi
    if [[ -n $session_folder ]]; then
      shorten "${session_folder/#"$HOME"/\~}" 30
      deny_deletion "Leave $1 ${id:0:8} alone: it started in $shown, so it is working history, not a probe."
    fi
    deny_deletion "Leave $1 ${id:0:8} alone: only a probe started in a temporary folder may be deleted, with probe-purge --$1 and its literal id."
  }

  shorten() {
    shown=$1
    ((${#shown} <= $2)) || shown="${shown:0:$2-1}…"
  }

  deny_removal() {
    local path=${1/#"$HOME"/\~}
    shorten "$path" 50
    deny_deletion "Leave $shown alone: agents never delete session history or backups, even with Tyler's OK."
  }

  # Denies when TEXT names a session store, a path inside one or a folder holding one.
  deny_if_naming_a_store() {
    if [[ $1 =~ $store_named || $1 =~ $parent_named ]]; then
      deny_removal "${BASH_REMATCH[0]//[^[:alnum:]_.\/~\$\{\}-]/}"
    fi
  }

  # Sets folder to PATH made absolute in the folder BASE, and pattern to its first part that holds a wildcard or a
  # variable, which then stands for any name; folder is the part before it.
  locate() {
    local path=$1 part
    if [[ $path == \~ || $path == \~/* ]]; then
      path=$HOME${path:1}
    elif [[ $path =~ $home_variable ]]; then
      path=$HOME${path:${#BASH_REMATCH[1]}}
    fi
    [[ $path == /* ]] || path=$2/$path
    pattern=
    if [[ $path =~ $first_wildcard ]]; then
      path=${BASH_REMATCH[1]}
      pattern=${BASH_REMATCH[2]}
      [[ $pattern =~ $variable_or_brace ]] && pattern='*'
    fi
    folder=
    split_on / "$path"
    for part in "${fields[@]}"; do
      case $part in
        '' | .) ;;
        ..) folder=${folder%/*} ;;
        *) folder+=/$part ;;
      esac
    done
    [[ -n $folder ]] || folder=/
  }

  # Whether something under folder whose next name matches pattern (anything under folder, when pattern is empty) is
  # a session store, is inside one, or holds one.
  reaches_store() {
    local store under=$folder/
    [[ $folder == / ]] && under=/
    for store in "${session_stores[@]}"; do
      [[ $folder == "$store" || $folder == "$store"/* || $folder == "$store"-* ]] && return 0
      [[ $store == "$under"* ]] || continue
      local next=${store#"$under"}
      next=${next%%/*}
      [[ -z $pattern ]] && return 0
      local before_wildcard=${pattern%%[*?[]*} after_wildcard=${pattern##*[]*?[]}
      [[ $next == "$before_wildcard"* && $next == *"$after_wildcard" ]] && return 0
    done
    return 1
  }

  # Sets values to what the command so far assigned the variable NAME; one that read or a loop over input set has
  # no known value, so values is left empty.
  values_of() {
    local k
    values=()
    for ((k = 0; k < ${#assigned_names[@]}; k++)); do
      [[ ${assigned_names[k]} == "$1" ]] || continue
      if [[ ${assigned_values[k]} == '?' ]]; then
        values=()
        return
      fi
      values+=("${assigned_values[k]}")
    done
  }

  # Denies when the word TARGET could be a session store, inside one or a folder holding one. A variable it starts
  # with stands for each value the command gave it, or, when it has no known value, the command must name no store.
  check_target() {
    local target=$1 depth=${2:-0} name tail value
    local -a found
    target=${target//[\"\']/}
    while [[ $target == *')' ]]; do target=${target%)}; done
    [[ -z $target || $target == -* ]] && return
    if [[ $target =~ $substitution ]]; then
      deny_if_naming_a_store "${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
      return
    fi
    if [[ $target =~ $leading_variable && ${BASH_REMATCH[1]} != HOME ]]; then
      name=${BASH_REMATCH[1]}
      tail=${BASH_REMATCH[2]}
      values_of "$name"
      found=("${values[@]}")
      [[ ${#found[@]} == 0 && $name == TMPDIR && -n ${TMPDIR:-} ]] && found=("$TMPDIR")
      if ((${#found[@]} == 0 || depth > 2)); then
        deny_if_naming_a_store "$whole_text"
        return
      fi
      for value in "${found[@]}"; do
        check_target "$value$tail" $((depth + 1))
      done
      return
    fi
    if [[ ($target == [\$\`]* && ! $target =~ $home_variable) || ($target != /* && $target != \~* && $target != [\$]* && -z $base) ]]; then
      deny_if_naming_a_store "$whole_text"
      return
    fi
    locate "$target" "$base"
    reaches_store && deny_removal "$folder${pattern:+/$pattern}"
  }

  # Denies when the deletion command at WORDS[FIRST] removes several sessions at once: more than one id, a filter,
  # a wildcard, or a loop or xargs around it.
  check_session_deletion() {
    local first=$1 fed=$2 ids=0 filtered='' word k last_id=''
    local -a deletion_arguments=("${words[@]:first}")
    [[ " ${deletion_arguments[*]} " == *" --dry-run "* || " ${deletion_arguments[*]} " == *" --help "* || " ${deletion_arguments[*]} " == *" -h "* ]] && return
    for ((k = 0; k < ${#deletion_arguments[@]}; k++)); do
      word=${deletion_arguments[k]}
      if [[ $word =~ $bare_redirection || $word =~ $option_value ]]; then
        ((k++))
      elif [[ $word =~ $redirection ]]; then
        continue
      elif [[ $word =~ $bulk_filter ]]; then
        filtered=1
      elif [[ $word != -* ]]; then
        ((ids++))
        last_id=$word
        [[ $word == *[*?]* || $word =~ $substitution ]] && filtered=1
      fi
    done
    [[ $name == agy && $ids == 0 ]] && filtered=1
    if [[ -n $fed || -n $filtered || $ids -gt 1 || ($whole_text =~ $loop_start && $whole_text =~ $loop_end) ]]; then
      shorten "$name ${deletion_arguments[*]}" 40
      deny_deletion "Delete only a probe's own session, one id per command, not several at once ($shown)."
    fi
    [[ $name == codex || $name == grok ]] && ((ids == 1)) && check_probe_session "$name" "$last_id"
  }

  # Checks a line of code for shell commands it runs (os.system("…"), ["rm", "-rf", …]).
  check_code_line() {
    local unchecked=$1 element
    local -a elements
    while [[ $unchecked =~ $embedded_shell ]]; do
      unchecked=${BASH_REMATCH[3]}
      check_line "${BASH_REMATCH[2]}" 1
    done
    unchecked=$1
    while [[ $unchecked =~ $array_removal ]]; do
      unchecked=${BASH_REMATCH[4]}
      split_on , "${BASH_REMATCH[3]}"
      elements=("${fields[@]}")
      for element in "${elements[@]}"; do
        if [[ $element =~ $quoted_element ]]; then
          check_target "${BASH_REMATCH[1]}"
        else
          deny_if_naming_a_store "$whole_text"
        fi
      done
    done
  }

  # Splits LINE into its commands at ; & | outside quotes, into pieces.
  split_commands() {
    local rest=$1 current='' chunk k
    pieces=()
    while :; do
      if [[ $rest =~ $line_quoted ]]; then
        chunk=${BASH_REMATCH[1]}
      else
        chunk=$rest
      fi
      if [[ $chunk == *[\;\&\|]* ]]; then
        split_on ';&|' "$chunk."
        fields[${#fields[@]} - 1]=${fields[${#fields[@]} - 1]%.}
      else
        fields=("$chunk")
      fi
      current+=${fields[0]}
      for ((k = 1; k < ${#fields[@]}; k++)); do
        pieces+=("$current")
        current=${fields[k]}
      done
      [[ $rest =~ $line_quoted ]] || break
      current+=${BASH_REMATCH[2]}
      rest=${rest:${#BASH_REMATCH[0]}}
    done
    pieces+=("$current")
  }

  # Checks one shell line: each command in it that deletes, changes folder, assigns, or runs a temporary script.
  check_line() {
    local depth=$2 piece word name i targets fed file mover assigned tail skip_next span quoted_rest assignment_value
    local after_wrapper inner recursive
    local -a words arguments looped
    split_commands "$1"
    for piece in "${pieces[@]}"; do
      [[ $piece =~ $relevant_piece ]] || continue
      inner=$piece
      while [[ $inner =~ $inner_command ]]; do
        inner=${BASH_REMATCH[2]}${BASH_REMATCH[4]}
        check_line "${BASH_REMATCH[1]}${BASH_REMATCH[3]}" "$depth"
      done
      split_on $' \t' "$piece"
      words=("${fields[@]}")
      i=0
      fed=
      after_wrapper=
      while ((i < ${#words[@]})); do
        word=${words[i]}
        [[ $word =~ $command_name ]]
        name=${BASH_REMATCH[2]}
        if [[ $word =~ $assignment_word ]]; then
          assigned=${BASH_REMATCH[1]}
          assignment_value="(^|[[:space:]])$assigned=(.*)$"
          [[ $piece =~ $assignment_value ]]
          assigned_names+=("$assigned")
          assigned_values+=("${BASH_REMATCH[2]}")
          ((i++))
        elif [[ $name == codex-job ]]; then
          ((i += 2))
        elif [[ $name =~ $wrapper ]]; then
          after_wrapper=1
          ((i++))
        elif [[ -n $after_wrapper && ($word == -* || $word =~ $duration) ]]; then
          ((i++))
        elif [[ ($name =~ $shell_name && ${words[i + 1]} == -*c) || $name == eval || $name == ssh ]] && [[ $piece =~ $line_quoted ]]; then
          quoted_rest=$piece
          while [[ $quoted_rest =~ $line_quoted ]]; do
            span=${BASH_REMATCH[2]}
            quoted_rest=${quoted_rest:${#BASH_REMATCH[0]}}
            check_line "${span:1:${#span}-2}" "$depth"
          done
          i=${#words[@]}
        elif [[ $name =~ $shell_name && ${words[i + 1]} == -*c ]]; then
          ((i += 2))
        elif [[ $name == eval ]]; then
          ((i++))
        elif [[ $name == xargs ]]; then
          fed=1
          ((i++))
          while ((i < ${#words[@]})) && [[ ${words[i]} == -* ]]; do ((i++)); done
        elif [[ $name == ssh ]]; then
          ((i++))
          while ((i < ${#words[@]})) && [[ ${words[i]} == -* ]]; do
            [[ ${words[i]} =~ $option_value ]] && ((i++))
            ((i++))
          done
          ((i++))
        else
          break
        fi
      done
      ((i < ${#words[@]})) || continue
      targets=
      mover=
      case $name in
        rm | rmdir | unlink | trash | srm | rmtrash) targets=1 ;;
        mv) targets=1 mover=1 ;;
        rsync) [[ $piece =~ --delete|--remove-source-files ]] && targets=1 ;;
        tar) [[ $piece =~ --remove-files ]] && targets=1 ;;
        zip) [[ $piece =~ $zip_move ]] && targets=1 ;;
        find)
          if [[ $piece =~ $find_removal ]]; then
            check_target .
            targets=1
          fi
          ;;
        fd)
          if [[ $piece =~ $fd_removal ]]; then
            check_target .
            targets=1
          fi
          ;;
        for)
          looped=("${words[@]:i+3}")
          for word in "${looped[@]}"; do
            assigned_names+=("${words[i + 1]}")
            assigned_values+=("$word")
          done
          ;;
        read)
          assigned_names+=("${words[${#words[@]} - 1]}")
          assigned_values+=('?')
          ;;
        cd | pushd)
          word=${words[i + 1]:-$HOME}
          word=${word//[\"\']/}
          if [[ $word =~ $leading_variable && ${BASH_REMATCH[1]} != HOME ]]; then
            tail=${BASH_REMATCH[2]}
            values_of "${BASH_REMATCH[1]}"
            word=''
            ((${#values[@]} == 1)) && word=${values[0]}$tail
            word=${word//[\"\']/}
          fi
          if [[ -z $word ]]; then
            base=''
          elif [[ $word =~ $home_variable ]]; then
            locate "$word" /
            base=$folder
          elif [[ $word =~ $variable_or_brace ]]; then
            base=''
          elif [[ -n $base || $word == /* || $word == \~* ]]; then
            locate "$word" "$base"
            base=$folder
          fi
          ;;
        codex) [[ ${words[i + 1]} == delete ]] && check_session_deletion $((i + 2)) "$fed" ;;
        grok) [[ ${words[i + 1]} == sessions && ${words[i + 2]} == delete ]] && check_session_deletion $((i + 3)) "$fed" ;;
        opencode) [[ ${words[i + 1]} == session && ${words[i + 2]} == delete ]] && check_session_deletion $((i + 3)) "$fed" ;;
        agy) [[ ${words[i + 1]} == conversations && ${words[i + 2]} == clean ]] && check_session_deletion $((i + 3)) "$fed" ;;
        *)
          file=
          if [[ $name =~ $shell_name && ${words[i + 1]} == -n && ${words[i + 2]} != [-+]* ]]; then
            continue
          elif [[ $name =~ $interpreter ]]; then
            for word in "${words[@]:i+1}"; do
              [[ $word == -* ]] && continue
              file=$word
              break
            done
          elif [[ ${words[i]} == */* ]]; then
            file=${words[i]}
          fi
          file=${file//[\"\']/}
          if [[ -n $file && $depth == 0 && $file != *probe-purge* ]]; then
            [[ $file == \~/* ]] && file=$HOME${file:1}
            [[ $file == /* ]] || file=$base/$file
            if [[ $file =~ $temporary_folder && -f $file ]]; then
              if [[ $name =~ $code_interpreter || $file =~ $code_extension ]]; then
                check_script "$file" code
              else
                check_script "$file" shell
              fi
            fi
          fi
          ;;
      esac
      [[ -n $targets ]] || continue
      arguments=("${words[@]:i+1}")
      [[ -n $mover && ${#arguments[@]} -gt 1 && " ${arguments[*]} " != *" -t "* ]] && unset "arguments[${#arguments[@]}-1]"
      if [[ $name == find ]]; then
        for word in "${arguments[@]}"; do
          [[ $word == -* || $word == '(' || $word == '!' ]] && break
          check_target "$word"
        done
        continue
      fi
      [[ -n $fed ]] && deny_if_naming_a_store "$whole_text"
      recursive=
      if [[ $name == rm ]]; then
        for word in "${arguments[@]}"; do
          [[ $word =~ $recursive_option ]] && recursive=1
        done
      fi
      skip_next=''
      for word in "${arguments[@]}"; do
        if [[ -n $skip_next ]]; then
          skip_next=''
          continue
        fi
        [[ $word =~ $bare_redirection ]] && skip_next=1
        [[ $word =~ $redirection ]] && continue
        [[ $word == '{}' || $word == '{}'* ]] && word=.
        check_target "$word"
        [[ -n $recursive ]] && check_project_folder "$word"
      done
    done
  }

  # Checks one line of code, from a heredoc, a -c or -e argument or a script in another language: the shell commands
  # it runs now, and its deletions once the whole code is read.
  check_code() {
    code_lines+=("$1")
    [[ $1 =~ $code_concern ]] || return
    check_code_line "$1"
    [[ $1 =~ $code_removal ]] && deletion_lines+=("$1")
  }

  # Denies a deletion in code whose line names a session store, or whose path was assigned one in the same code.
  check_code_deletions() {
    local code deletion rest identifier assignment_line
    local -a identifiers
    ((${#deletion_lines[@]})) || return
    printf -v code '%s\n' "${code_lines[@]}"
    for deletion in "${deletion_lines[@]}"; do
      deny_if_naming_a_store "$deletion"
      identifiers=()
      [[ $deletion =~ $deletion_receiver ]] && identifiers+=("${BASH_REMATCH[1]}")
      if [[ $deletion =~ $deletion_call ]]; then
        rest=${BASH_REMATCH[2]}
        while [[ $rest =~ $identifier_token ]]; do
          identifiers+=("${BASH_REMATCH[1]}")
          rest=${BASH_REMATCH[2]}
        done
      fi
      for identifier in "${identifiers[@]}"; do
        assignment_line="(^|"$'\n'")[[:space:]]*((const|let|var)[[:space:]]+)?${identifier}[[:space:]]*=[[:space:]]*([^"$'\n'"]*)"
        [[ $code =~ $assignment_line ]] && deny_if_naming_a_store "${BASH_REMATCH[4]}"
      done
    done
  }

  # Checks LINES, a command line or a script (MODE code for one in another language than the shell): shell lines
  # command by command, and code, in a heredoc or quoted string fed to an interpreter, line by line.
  check_lines() {
    local depth=$1 mode=$2 line heredoc_end='' heredoc_tabs='' heredoc_mode='' heredoc_body='' open_quote='' quote_mode=''
    local before rest body_line
    local -a heredoc_lines code_lines deletion_lines
    for line in "${lines[@]}"; do
      if [[ $mode == code ]]; then
        check_code "$line"
        continue
      fi
      if [[ -n $heredoc_end ]]; then
        if [[ $line == "$heredoc_end" || (-n $heredoc_tabs && $line =~ $leading_space && ${BASH_REMATCH[1]} == "$heredoc_end") ]]; then
          [[ $heredoc_mode == code ]] && printf -v heredoc_body '%s\n' "${heredoc_lines[@]}"
          if [[ $heredoc_mode == code && $heredoc_body =~ $code_concern ]]; then
            for body_line in "${heredoc_lines[@]}"; do check_code "$body_line"; done
          fi
          heredoc_end=''
          continue
        fi
        if [[ $heredoc_mode != shell ]]; then
          [[ $heredoc_mode == code ]] && heredoc_lines+=("$line")
          continue
        fi
      fi
      if [[ -n $open_quote ]]; then
        if [[ $open_quote == "'" && $line =~ $single_quote_close || $open_quote == '"' && $line =~ $double_quote_close ]]; then
          [[ $quote_mode == code ]] && check_code "${BASH_REMATCH[1]}"
          line=${BASH_REMATCH[2]}
          open_quote=''
        else
          [[ $quote_mode == code ]] && check_code "$line"
          continue
        fi
      fi
      if [[ $line =~ $heredoc_start ]]; then
        before=${BASH_REMATCH[1]}
        heredoc_end=${BASH_REMATCH[3]}
        heredoc_tabs=''
        [[ $line == *'<<-'* ]] && heredoc_tabs=1
        heredoc_mode=''
        heredoc_lines=()
        if [[ $before =~ $shell_feeder || $line =~ $piped_to_shell ]]; then
          heredoc_mode=shell
        elif [[ $before =~ $code_feeder || $line =~ $piped_to_code ]]; then
          heredoc_mode=code
        fi
      fi
      if [[ $line =~ $inline_code ]]; then
        check_code "$line"
      elif [[ $line =~ $code_concern ]]; then
        check_code_line "$line"
      fi
      [[ $line =~ $shell_line ]] && check_line "$line" "$depth"
      rest=$line
      while [[ $rest =~ $line_quoted ]]; do rest=${rest:${#BASH_REMATCH[0]}}; done
      if [[ $rest =~ $first_quote ]]; then
        open_quote=${BASH_REMATCH[1]}
        quote_mode=''
        [[ $line =~ $inline_code ]] && quote_mode=code
      fi
    done
    check_code_deletions
  }

  # Checks a temporary script FILE the command runs, in MODE shell, or code for another language.
  check_script() {
    local script saved_base=$base saved_text=$whole_text mode=$2
    [[ $checked_scripts == *" $1 "* ]] && return
    checked_scripts+="$1 "
    IFS= read -r -d '' -n 65536 script <"$1"
    whole_text=$script
    split_on $'\n' "$script"
    lines=("${fields[@]}")
    [[ $mode == shell && ${lines[0]} =~ $code_script ]] && mode=code
    [[ $mode == shell || $script =~ $code_concern ]] && check_lines 1 "$mode"
    base=$saved_base
    whole_text=$saved_text
  }

  split_on $'\\' "$command"
  local -a escaped=("${fields[@]}")
  local -a lines=()
  local line=${escaped[0]} part e
  for ((e = 1; e < ${#escaped[@]}; e++)); do
    part=${escaped[e]}
    if [[ -z $part ]]; then
      line+=$'\\'
      ((e++))
      line+=${escaped[e]}
    elif [[ $part == n* ]]; then
      lines+=("$line")
      line=${part:1}
    elif [[ $part == t* ]]; then
      line+=" "${part:1}
    else
      line+=$part
    fi
  done
  lines+=("$line")
  check_lines 0 shell
}
