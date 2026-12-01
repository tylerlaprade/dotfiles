#!/bin/bash
# PreToolUse guard for the shell tool of Claude Code, Codex and Grok: a
# memory-heavy command (a build, a test suite, a browser test run, a model)
# runs only through the heavy gate, which runs one such job per 8 GB of memory
# machine-wide and waits for free memory. An unwrapped one is denied with the wrapped
# command to run. It reads the raw event with builtins only, since it runs
# before every shell command.

IFS= read -r -d '' input

command_field='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
[[ "$input" =~ $command_field ]] || exit 0
command=${BASH_REMATCH[1]}
mentions='cargo|xcodebuild|swift|hex|playwright|--test|vitest|jest|(npm|pnpm|yarn|bun)[[:space:]]+(run[[:space:]]+)?test|demucs|whisper|mlx_|ollama|llama-'
[[ "$command" =~ $mentions ]] || exit 0

starts=$'[;&|(`{]|\\\\n'
lead='[[:space:]]*(([[:alpha:]_][[:alnum:]_]*=[^[:space:];&|]*|time|nohup|exec|command|env|nice|caffeinate( -[[:alpha:]]+)*|timeout( -[^[:space:]]+)* [0-9.]+[smhd]?|if|then|else|elif|do|while|until)[[:space:]]+)*'
runner='((npx|bunx|pnpx|pnpm exec|pnpm dlx|npm exec|yarn|uv run|uvx)[[:space:]]+)?'
folder='([^[:space:];&|()`\\]*/)?'
cargo='cargo([[:space:]]+[-+][^[:space:];&|]*)*[[:space:]]+(build|b|test|t|run|r|check|c|clippy|nextest|bench|install|rustc|doc|llvm-cov|miri)'
tools="($cargo|xcodebuild|swift[[:space:]]+(build|test|run)"
tools+='|hex[[:space:]]+(transcribe|listen|model[[:space:]]+(use|install|switch|check|transcribe))'
tools+='|playwright[[:space:]]+test|node([[:space:]]+-[^[:space:];&|]*)*[[:space:]]+--test|vitest|jest'
tools+='|(npm|pnpm|yarn|bun)[[:space:]]+(run[[:space:]]+)?test(:[^[:space:];&|]*)?'
tools+='|demucs|whisper|whisper-cli|mlx_whisper|mlx_lm\.[[:alpha:]_]+|ollama[[:space:]]+(run|serve)|llama-(cli|server)'
tools+='|python[0-9.]*([[:space:]]+-[[:alpha:]]+)*[[:space:]]+-m[[:space:]]+(demucs|whisper|mlx_whisper|mlx_lm(\.[[:alpha:]_]+)?))'
ends=$'[[:space:];&|)`\'\\\\]'
heavy="($starts)$lead$runner$folder$tools$ends"
tool_at_end="$runner$folder$tools$ends\$"
xcodebuild_query='^[^;&|]*[[:space:]]-(version|showsdks|list|showBuildSettings|showdestinations|showTestPlans|help|usage|license)([[:space:]]|$)'

heredoc=$'<<-?[[:space:]]*(\\\\?[\'"])?([[:alnum:]_.-]+)'
newline='\n'

plain='([^'"'"'\\]|\\[^"])*'
quoted="^($plain)('[^']*'|"'\\"([^\\]|\\[^"])*\\")'

wrap_code() {
  local original=";$1 " rest=";$1 " masked='' filler out='' copied=0 offset=0 tail match before core tool start
  while [[ "$rest" =~ $quoted ]]; do
    printf -v filler '%*s' "${#BASH_REMATCH[3]}" ''
    masked+=${BASH_REMATCH[1]}${filler// /_}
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
    out+=${original:copied:start-copied}"heavy "
    copied=$start
    found=1
  done
  out+=${original:copied}
  out=${out#;}
  wrapped+=${out% }
}

pending=$command
wrapped=''
found=''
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
[[ -n "$found" ]] || exit 0

reason="This runs a memory-heavy command outside the heavy gate, which runs one such job per 8 GB of memory and waits for free memory first. Run it through the gate instead (in the background if it may wait): $wrapped"
printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason"
