# shellcheck shell=bash
# resume — delay-launch a claude, codex, or grok session
# Source from .zshrc:  source ~/.local/share/dotfiles/current/scripts/bin/resume.sh
# macOS-only: uses BSD `date -j -f`. --wake uses `sudo pmset schedule wake`.
#
# No prompt arg → resumes this terminal tab's last session with prompt "continue".
# Prompt arg   → resumes this terminal tab's last session with that prompt.
# -s/--session → overrides tab-local selection with an explicit session.
# -n/--new     → starts a fresh session instead of resuming.
# -w/--wake    → schedule a one-shot power wake at the target time (needs admin).
#
# Tool and time/duration may be passed in either order.
# Bare numbers are rejected as ambiguous — durations need a unit suffix.
#
# No time/duration → defaults to next rate-limit reset.
#   claude: runs claude-usage.sh (claude.ai subscription login, not an API key).
#           Waits on the Fable weekly cap if that is at 100%, else the all-models
#           7d window if that is at 100%, else the next 5h reset. A plan without
#           a five-hour limit has none to wait for, so that last case errors.
#   codex:  reads the latest token_count event from the most recent
#           ~/.codex/sessions/**/rollout-*.jsonl.
#   grok:   reads the latest "billing: fetched credits config" event from
#           ~/.grok/logs/unified.jsonl (creditUsagePercent + billingPeriodEnd).
# Codex: if 7d limit is exceeded, waits for 7d reset; otherwise waits for next
# 5h reset. Errors if no snapshot exists, or if 7d is not exceeded and there
# is no active 5h window.
# Grok: weekly/monthly credit allotment (not a rolling 5h window). If usage
# is at 100%, waits for period end; if under, starts immediately (delay 0).
#
# Time/duration formats:
#   7p, 7pm, 730p, 1220a, 5am     clock time (next occurrence)
#   3000s, 45m, 2h, 3d            duration in seconds/minutes/hours/days
#
# Options:
#   -s, --session ID_OR_NAME            resume a specific claude/codex/grok session
#   -n, --new                           start a new session
#   -w, --wake                          schedule a Mac wake at the target time
#   -h, --help                          show help
#
# Usage:
#   resume claude                # resume this tab's last claude session at next reset
#   resume claude 3d             # wait three days
#   resume --wake claude 3d      # same, and schedule a Mac wake (needs admin)
#   resume grok                  # if over credits, wait for period end; else now
#   resume codex 7p              # resume this tab's last codex session at 7:00 PM
#   resume grok 7p               # resume this tab's last grok session at 7:00 PM
#   resume 1220a claude          # resume this tab's last claude session at 12:20 AM
#   resume codex 3000s           # resume this tab's last codex session in 3000 seconds
#   resume codex -s 019... 7p    # resume a specific codex session at 7:00 PM
#   resume 730p claude "do X"    # resume this tab's claude session with prompt "do X"
#   resume -n 730p claude "do X" # start new claude session at 7:30 PM with prompt "do X"

# --- Harness registry -------------------------------------------------------
# Everything resume knows about one agent CLI lives in this block. To add a
# harness: append its id to _RESUME_TOOLS, define `_resume_launch_<id>`, and
# optionally define `_resume_wait_<id>`. Nothing below this block names a
# specific tool.
#
#   _resume_launch_<id> "$session_id"   # "" for a new session
#       Sets _resume_cmd to the argv that starts it.
#   _resume_wait_<id>                   # optional
#       Sets _resume_delay to the seconds to wait for the next rate-limit
#       reset, or fails with a message. Without it, `resume <id>` needs an
#       explicit time.
_RESUME_TOOLS="claude codex grok opencode"

_resume_launch_claude() {
  _resume_cmd=(claude)
  _resume_is_worker "$1" || _resume_cmd+=(--dangerously-skip-permissions)
  [[ -n "$1" ]] && _resume_cmd+=(--resume "$1")
}

_resume_is_worker() {
  local state="$HOME/.local/state/agents"
  [[ -n "$1" ]] && command grep -rqsF "{\"session\":\"$1\",\"worker\":true," "$state/spawned-sessions.jsonl" "$state/bossman-deputies"
}

_codex_resume() {
  local origin="$1" name="worker-$2" cutoff
  shift
  local profile="${CODEX_HOME:-$HOME/.codex}/$name.config.toml"
  local uuid='^[[:xdigit:]]{8}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{12}$'
  if [[ $1 =~ $uuid && -L "$profile" ]]; then
    local deadline="$HOME/.local/share/dotfiles/current/scripts/setup/codex-worker-until"
    if [[ ! -f "$profile" || ! -r "$profile" ]]; then
      echo "codex: cannot read worker profile $profile" >&2
      return 1
    fi
    if [[ ! -f "$deadline" ]] || ! cutoff=$(< "$deadline") ||
       [[ ! $cutoff =~ ^[0-9]{1,16}$ ]] || (( 10#$cutoff < 1 || 10#$cutoff > 9007199254740991 )); then
      echo "codex: expected positive epoch seconds in $deadline" >&2
      return 1
    fi
    zmodload zsh/datetime || return 1
    if (( EPOCHSECONDS < 10#$cutoff )); then
      command codex --remote unix:// -p "$name" --approve-for-me resume "$@"
      return $?
    fi
  elif [[ $origin == delayed ]]; then
    set -- --dangerously-bypass-approvals-and-sandbox "$@"
  fi
  command codex resume "$@"
}

_codex_bare_resume() {
  [[ ${1:-} == resume && -n ${2:-} && $2 != -* ]] || return 1
  shift 2
  while (( $# )); do
    case "$1" in
      --model|-m) (( $# >= 2 )) || return 1; shift 2 ;;
      --model=*|-m?*) shift ;;
      --) break ;;
      -*) return 1 ;;
      *) shift ;;
    esac
  done
}

codex() {
  if _codex_bare_resume "$@"; then
    shift
    _codex_resume interactive "$@"
  else
    command codex "$@"
  fi
}

_resume_launch_codex() {
  if [[ -n "$1" ]]; then
    _resume_cmd=(_codex_resume delayed "$1")
  else
    _resume_cmd=(codex --dangerously-bypass-approvals-and-sandbox)
  fi
}

_resume_launch_grok() {
  # Config may already set permission_mode=always-approve; pass it explicitly
  # so delayed launches stay yolo even if config differs on another machine.
  _resume_cmd=(grok --always-approve)
  [[ -n "$1" ]] && _resume_cmd+=(--resume "$1")
}

_resume_launch_opencode() {
  _resume_cmd=(opencode)
  [[ -n "$1" ]] && _resume_cmd+=(--session "$1")
}

# Claude publishes 5h, 7d, and Fable windows through claude-usage.
_resume_wait_claude() {
  local now usage seven_day resets_5h resets_7d fable resets_fable
  now=$(date +%s)
  usage=$(_resume_claude_usage)
  [[ -n "$usage" ]] || return 1
  IFS=$'\t' read -r seven_day resets_5h resets_7d fable resets_fable <<<"$usage"

  local weekly_hit=0 target=0
  if [[ "${fable:-0}" -ge 100 ]]; then
    [[ "$resets_fable" -le "$now" ]] && { echo "resume: over Fable limit (${fable}%) but resets_fable=$resets_fable is not in the future — snapshot stale" >&2; return 1; }
    weekly_hit=1
    target=$resets_fable
  fi
  _resume_weekly_delay "$now" "$seven_day" "$resets_7d" "$resets_5h" "$weekly_hit" "$target"
}

# Codex records rate limits in the newest session rollout.
_resume_wait_codex() {
  local now rollouts rollout latest rate_limit_rows seven_day resets_5h resets_7d
  now=$(date +%s)
  rollouts=$(command ls ~/.codex/sessions/**/rollout-*.jsonl 2>/dev/null)
  latest=""
  while IFS= read -r rollout; do
    if [[ "${rollout##*/}" > "${latest##*/}" ]]; then latest=$rollout; fi
  done <<<"$rollouts"
  [[ -n "$latest" ]] || { echo "resume: no codex session rollouts in ~/.codex/sessions — run codex at least once first" >&2; return 1; }
  rate_limit_rows=$(jq -rc 'select(.payload.rate_limits != null) | .payload.rate_limits | [(.secondary.used_percent // 0 | floor), (.primary.resets_at // 0), (.secondary.resets_at // 0)] | @tsv' "$latest" 2>/dev/null)
  IFS=$'\t' read -r seven_day resets_5h resets_7d <<<"${rate_limit_rows##*$'\n'}"
  [[ -n "$resets_5h" ]] || { echo "resume: no rate_limits data in latest codex rollout — session too short" >&2; return 1; }
  _resume_weekly_delay "$now" "$seven_day" "$resets_7d" "$resets_5h" 0 0
}

# Grok logs billing snapshots (creditUsagePercent + period end) into its
# unified log whenever a session fetches credits. No separate 5h window.
_resume_wait_grok() {
  local now log_file billing_rows used_pct period_end
  now=$(date +%s)
  log_file="${HOME}/.grok/logs/unified.jsonl"
  [[ -f "$log_file" ]] || { echo "resume: no grok log at $log_file — run grok at least once first" >&2; return 1; }
  billing_rows=$(jq -rc '
    select(.msg == "billing: fetched credits config")
    | .ctx.config as $c
    | [
        ($c.creditUsagePercent // 0 | floor),
        (
          ($c.billingPeriodEnd // $c.currentPeriod.end // empty)
          | sub("\\.[0-9]+"; "")
          | sub("\\+00:00$"; "Z")
          | fromdateiso8601
        )
      ]
    | @tsv
  ' "$log_file" 2>/dev/null)
  IFS=$'\t' read -r used_pct period_end <<<"${billing_rows##*$'\n'}"
  [[ -n "$period_end" ]] || { echo "resume: no billing credits data in $log_file — run grok at least once first" >&2; return 1; }
  if [[ "$used_pct" -ge 100 ]]; then
    [[ "$period_end" -le "$now" ]] && { echo "resume: over credit limit (${used_pct}%) but period_end=$period_end is not in the future — snapshot stale" >&2; return 1; }
    _resume_delay=$(( period_end - now ))
  else
    _resume_delay=0
  fi
}

# Shared by the harnesses that expose a weekly cap plus a rolling 5h window:
# wait out the weekly reset when it is hit, else the 5h one.
# Args: now seven_day resets_7d resets_5h weekly_hit target
_resume_weekly_delay() {
  local now="$1" seven_day="$2" resets_7d="$3" resets_5h="$4" weekly_hit="$5" target="$6"
  if [[ "$seven_day" -ge 100 ]]; then
    [[ "$resets_7d" -le "$now" ]] && { echo "resume: over 7d limit (${seven_day}%) but resets_7d=$resets_7d is not in the future — snapshot stale" >&2; return 1; }
    weekly_hit=1
    [[ "$resets_7d" -gt "$target" ]] && target=$resets_7d
  fi
  if [[ "$weekly_hit" -eq 1 ]]; then
    [[ "$resets_5h" -gt "$target" ]] && target=$resets_5h
    _resume_delay=$(( target - now ))
  elif [[ "$resets_5h" -le "$now" ]]; then
    echo "resume: no active 5h window (resets_5h=$resets_5h, now=$now)" >&2
    return 1
  else
    _resume_delay=$(( resets_5h - now ))
  fi
}

_resume_is_tool() {
  case " $_RESUME_TOOLS " in *" $1 "*) return 0 ;; *) return 1 ;; esac
}

resume() {
  case "$1" in
    list|cancel|authorize)
      _resume_scheduler "$@"
      return $? ;;
    *) ;;
  esac
  local session=""
  local new_session=0
  local wake=0
  local wait_here=0
  local -a args=()
  while [[ "$#" -gt 0 ]]; do
    case "$1" in
      -s|--session)
        shift
        [[ -n "$1" ]] || { echo "resume: --session requires a session id or name" >&2; return 1; }
        session="$1" ;;
      --session=*)
        session="${1#--session=}"
        [[ -n "$session" ]] || { echo "resume: --session requires a session id or name" >&2; return 1; } ;;
      -n|--new)
        new_session=1 ;;
      -w|--wake)
        wake=1 ;;
      --wait)
        wait_here=1 ;;
      -h|--help)
        _resume_help
        return 0 ;;
      --)
        shift
        args+=("$@")
        break ;;
      -*)
        echo "resume: unknown option '$1'" >&2
        return 1 ;;
      *)
        args+=("$1") ;;
    esac
    shift
  done
  set -- "${args[@]}"
  if [[ -n "$session" ]] && (( new_session )); then
    echo "resume: --session and --new cannot be used together" >&2
    return 1
  fi

  local a1="$1" a2="$2"

  local tool time_str
  if _resume_is_tool "$a1"; then
    tool="$a1"
    if _resume_is_tool "$a2"; then
      echo "resume: got two tool names; expected <${_RESUME_TOOLS// /|}> [time|duration] [--session ID] [--new] [prompt]" >&2
      return 1
    fi
    time_str="$a2"
    if [[ -n "$time_str" ]]; then shift 2; else shift 1; fi
  elif _resume_is_tool "$a2"; then
    tool="$a2"; time_str="$a1"
    shift 2
  else
    _resume_help >&2
    return 1
  fi

  local selected_session="$session"
  if (( ! new_session )) && [[ -z "$selected_session" ]]; then
    selected_session=$(_resume_last_session "$tool" "$$")
    [[ -n "$selected_session" ]] || return 1
  fi

  local delay
  if [[ -z "$time_str" ]]; then
    if ! command -v "_resume_wait_$tool" >/dev/null 2>&1; then
      echo "resume: $tool exposes no rate-limit source — pass a time or duration" >&2
      return 1
    fi
    _resume_delay=""
    "_resume_wait_$tool" || return 1
    delay=$_resume_delay
  else
    local num rest
    num="${time_str%%[!0-9]*}"
    rest="${time_str#"$num"}"
    if [[ -z "$num" ]] || [[ -z "$rest" ]]; then
      if [[ $time_str =~ ^[0-9]+$ ]]; then
        echo "resume: bare number '$time_str' is ambiguous — use 3000s, 45m, 2h, 3d, or a clock time like 7p" >&2
      else
        echo "resume: unrecognized time/duration '$time_str' — use 3000s, 45m, 2h, 3d, or a clock time like 7p" >&2
      fi
      return 1
    fi
    case "$rest" in
      [sS])                 delay="$num" ;;
      [mM])                 delay=$(( num * 60 )) ;;
      [hH])                 delay=$(( num * 3600 )) ;;
      [dD])                 delay=$(( num * 86400 )) ;;
      [aApP]|[aApP][mM])    delay=$(_resume_clock_delay "$num" "${rest:0:1}"); [[ -n "$delay" ]] || return 1 ;;
      *)
        echo "resume: unrecognized time/duration '$time_str' — use 3000s, 45m, 2h, 3d, or a clock time like 7p" >&2
        return 1 ;;
    esac
  fi

  local action new=0
  local -a prompt_args=()
  if [[ -n "$1" ]]; then
    prompt_args=("$1")
  elif (( ! new_session )); then
    prompt_args=("continue")
  fi
  if (( new_session )); then
    action="Starting new"; new=1
  else
    action="Resuming"
  fi

  local -a cmd
  _resume_cmd=()
  if (( new )); then
    "_resume_launch_$tool" ""
  else
    "_resume_launch_$tool" "$selected_session"
  fi
  cmd=("${_resume_cmd[@]}")

  local now target_clock
  now=$(date +%s)
  target_clock=$(date -r $(( now + delay )) '+%I:%M %p')

  local label="$action $tool"
  local wake_when=""
  _resume_wake_stamp=""
  if (( wake )) && [[ "$delay" -gt 0 ]]; then
    _resume_schedule_wake $(( now + delay )) || true
    wake_when=$_resume_wake_stamp
  fi
  if (( wait_here )); then
    _resume_sleep_until "$label" "$target_clock" "$delay" "$$" "$wake_when" "${cmd[@]}" "${prompt_args[@]}"
  else
    _resume_scheduler add --tool "$tool" --session "$selected_session" \
      --at "$(( now + delay ))" --directory "$PWD" --wake "$wake_when" \
      -- "${cmd[@]}" "${prompt_args[@]}"
  fi
}

_resume_scheduler() {
  /opt/homebrew/bin/python3 "$HOME/.local/share/dotfiles/current/scripts/resume_schedule.py" "$@"
}

_resume_help() {
  cat <<EOF
Usage: resume <tool> [time|duration] [options] [prompt]

Schedule an agent session in a new tab and return to the shell.
Tool, time/duration, and options may be passed in any order.

No prompt arg resumes this terminal tab's last session with prompt "continue".
Prompt arg resumes this terminal tab's last session with that prompt.
Use -n/--new to start a fresh session instead of resuming.
Use -s/--session to override tab-local selection.
Use -w/--wake to schedule a Mac wake at the target time (needs admin).
Use --wait to keep the countdown and resume in this tab instead.
Schedules survive closing the terminal and run after sleep or login.

Manage schedules:
  resume list                   show pending and failed schedules
  resume list --all             include finished schedules
  resume cancel ID              cancel a schedule
  resume authorize              grant the named launcher Automation access

Time/duration:
  7p, 7pm, 730p, 1220a, 5am     clock time (next occurrence)
  3000s, 45m, 2h, 3d            duration in seconds/minutes/hours/days
  omitted                       next rate-limit reset (tools that report one)

Options:
  -s, --session ID_OR_NAME       resume a specific session
  -n, --new                      start a new session
  -w, --wake                     schedule a Mac wake at the target time
  --wait                         wait and resume in the current tab
  -h, --help                     show this help

Tools: ${_RESUME_TOOLS// /, }

Examples:
  resume claude
  resume grok
  resume claude 3d
  resume --wake claude 3d
  resume codex 7p
  resume grok 7p
  resume 1220a claude
  resume codex 3000s
  resume codex -s 019... 7p
  resume 730p claude "do X"
  resume -n 730p claude "do X"
EOF
}

_resume_claude_usage() {
  local helper
  helper=$(command -v claude-usage.sh 2>/dev/null) || helper=$(command -v claude-usage 2>/dev/null) || true
  if [[ -z "$helper" ]]; then
    echo "resume: claude-usage.sh is not on PATH — install it or pass a time" >&2
    return 1
  fi
  local json ok
  json=$("$helper" --fresh) || true
  ok=$(jq -r '.ok // empty' <<<"$json" 2>/dev/null)
  if [[ "$ok" != true ]]; then
    echo "resume: claude usage fetch failed — not waiting on stale limits" >&2
    return 1
  fi
  jq -r '[.seven_day // 0, .resets_5h // 0, .resets_7d // 0, .fable // 0, .resets_fable // 0] | @tsv' <<<"$json"
}

_resume_schedule_wake() {
  local end="$1" when
  _resume_wake_stamp=""
  when=$(date -r "$end" '+%m/%d/%y %H:%M:%S')
  if sudo pmset schedule wake "$when"; then
    echo "resume: scheduled wake at $when" >&2
    _resume_wake_stamp=$when
    return 0
  fi
  echo "resume: --wake could not schedule a power event (pmset needs admin). The waiter will still fire when the Mac is awake." >&2
  return 1
}

# Overridden in tests. Waiter compares date +%s to an absolute end, so sleep
# does not miss the target; the session starts on wake if the Mac slept past it.
_resume_sleep_until() {
  local label="$1" clock="$2" delay="$3" shell_pid="$4" wake_when="$5"
  shift 5
  sh -c '
    label=$1; clock=$2; delay=$3; wake_when=$4
    end=$(( $(date +%s) + delay ))
    cancel_wake() {
      [ -n "$wake_when" ] || return 0
      sudo -n pmset schedule cancel wake "$wake_when" 2>/dev/null || true
    }
    (
      i=0
      while :; do
        now=$(date +%s)
        rem=$(( end - now ))
        [ "$rem" -le 0 ] && break
        h=$(( rem / 3600 )); m=$(( (rem % 3600) / 60 )); s=$(( rem % 60 ))
        if [ "$h" -gt 0 ]; then t=$(printf "%dh%02dm" "$h" "$m")
        elif [ "$m" -gt 0 ]; then t=$(printf "%dm%02ds" "$m" "$s")
        else t=$(printf "%ds" "$s"); fi
        case $(( i % 10 )) in
          0) f="⠋" ;; 1) f="⠙" ;; 2) f="⠹" ;; 3) f="⠸" ;; 4) f="⠼" ;;
          5) f="⠴" ;; 6) f="⠦" ;; 7) f="⠧" ;; 8) f="⠇" ;; 9) f="⠏" ;;
        esac
        printf "\033]2;%s %s in %s\007" "$f" "$label" "$t"
        printf "\r\033[K%s %s in %s (%s)" "$f" "$label" "$t" "$clock"
        if [ "$rem" -gt 60 ]; then sleep 1
        else sleep 0.1
        fi
        i=$(( i + 1 ))
      done
    ) &
    spin_pid=$!
    trap "kill $spin_pid 2>/dev/null; cancel_wake; printf \"\n\"; exit 130" INT TERM
    trap "kill $spin_pid 2>/dev/null" EXIT
    wait "$spin_pid" 2>/dev/null
    printf "\r\033[K\033]2;\007"
  ' _ "$label" "$clock" "$delay" "$wake_when" || return $?
  local -x SESSION_GUARD_SHELL_PID="$shell_pid"
  if [[ $1 == _codex_resume ]]; then
    "$@"
  else
    command "$@"
  fi
}

_resume_last_session() {
  local tool="$1" shell_pid="$2" session_id
  if ! command -v session-guard >/dev/null 2>&1; then
    echo "resume: session-guard is required for tab-local session selection" >&2
    return 1
  fi
  session_id=$(session-guard last-session --tool "$tool" --shell-pid "$shell_pid" 2>/dev/null)
  if [[ -z "$session_id" ]]; then
    echo "resume: no $tool session recorded for this terminal tab; use --session ID to choose one" >&2
    return 1
  fi
  printf '%s\n' "$session_id"
}

_resume_clock_delay() {
  local time_num="$1" ampm="$2" hour min
  if [[ ${#time_num} -le 2 ]]; then
    hour=$time_num min=0
  else
    min=${time_num: -2}
    hour=${time_num%??}
  fi
  case $ampm in
    p|P) [[ "$hour" -ne 12 ]] && hour=$((hour + 12)) ;;
    a|A) [[ "$hour" -eq 12 ]] && hour=0 ;;
    *) echo "resume: unrecognized meridiem '$ampm'" >&2; return 1 ;;
  esac
  local target_ts now_ts delay
  target_ts=$(date -j -f "%H:%M:%S" "$(printf '%02d:%02d:00' "$hour" "$min")" +%s)
  now_ts=$(date +%s)
  delay=$((target_ts - now_ts))
  [[ "$delay" -le 0 ]] && delay=$((delay + 86400))
  printf '%s\n' "$delay"
}
