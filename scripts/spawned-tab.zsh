zmodload zsh/datetime
autoload -Uz add-zsh-hook

typeset -g _spawned_tab_session=$SPAWNED_SESSION _spawned_tab_line=$SPAWNED_LINE
typeset -g _spawned_tab_record=~/.local/state/agents/spawned-tabs/${REX_BLOCK#block:}
typeset -g _spawned_tab_started= _spawned_tab_phase=new-shell _spawned_tab_typed=
typeset -gi _spawned_tab_answer=0
unset SPAWNED_SESSION SPAWNED_LINE
[[ -d ${_spawned_tab_record:h} ]] || mkdir -p ${_spawned_tab_record:h}

_spawned_tab_ask() {
  exec {_spawned_tab_answer}< <(
    exec ~/.local/share/agents/current/bossman/bin/tab-may-close \
      $REX_BLOCK $_spawned_tab_session $_spawned_tab_started "$@" 2>&1
  )
  zle -F $_spawned_tab_answer _spawned_tab_answered
}

_spawned_tab_stop_asking() {
  (( _spawned_tab_answer )) || return 0
  zle -F $_spawned_tab_answer
  exec {_spawned_tab_answer}<&-
  _spawned_tab_answer=0
}

_spawned_tab_used() {
  print -r -- used >| $_spawned_tab_record
  add-zsh-hook -d preexec _spawned_tab_preexec
  add-zsh-hook -d precmd _spawned_tab_precmd
}

_spawned_tab_read_typed() {
  _spawned_tab_typed=$PREBUFFER$BUFFER
}
zle -N _spawned_tab_read_typed

_spawned_tab_answered() {
  local answer
  IFS= read -r -d '' -u $1 answer
  answer=${answer%$'\n'}
  _spawned_tab_stop_asking
  zle _spawned_tab_read_typed
  if [[ $answer != close ]]; then
    print -rl -- "ran $_spawned_tab_started" "stays open: $answer" >| $_spawned_tab_record
  elif [[ -n $_spawned_tab_typed ]]; then
    _spawned_tab_used
  else
    command rm -f -- $_spawned_tab_record
    exit 0
  fi
}

_spawned_tab_preexec() {
  _spawned_tab_stop_asking
  local resumed="cd '*' && (|CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1 )(claude --resume|codex resume) '*'"
  if [[ ! -e $_spawned_tab_record && $1 == "$_spawned_tab_line" || $1 == ${~resumed} ]]; then
    _spawned_tab_started=$EPOCHSECONDS
    _spawned_tab_phase=running
    print -r -- "ran $_spawned_tab_started" >| $_spawned_tab_record
  else
    _spawned_tab_used
  fi
}

_spawned_tab_precmd() {
  local result=$? phase=$_spawned_tab_phase state
  _spawned_tab_phase=idle
  case $phase in
    running)
      [[ -t 0 ]] || return 0
      if (( result == 0 )); then
        _spawned_tab_ask
      else
        print -r -- "failed $result" >| $_spawned_tab_record
      fi
      ;;
    new-shell)
      [[ -e $_spawned_tab_record ]] || return 0
      read -r state _spawned_tab_started < $_spawned_tab_record
      case $state in
        ran) _spawned_tab_ask --restarted ;;
        used) _spawned_tab_used ;;
        failed) ;;
        *) print -ru2 -- "spawned-tab: $_spawned_tab_record holds the unknown state $state" ;;
      esac
      ;;
    idle) ;;
    *) print -ru2 -- "spawned-tab: unknown phase $phase" ;;
  esac
}

add-zsh-hook preexec _spawned_tab_preexec
add-zsh-hook precmd _spawned_tab_precmd
