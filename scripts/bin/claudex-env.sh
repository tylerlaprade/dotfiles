#!/bin/sh
set -eu

models_cache=$HOME/.codex/models_cache.json
[ -r "$models_cache" ] || models_cache=/dev/null
assignments=$(
  jq -nr --slurpfile table "${0%/*}/claudex-routes.json" '
    def common_context_window($cache; $configured_models):
      [
        $configured_models[] as $model
        | [$cache.models[]? | select(.slug == $model) | (.max_context_window // .context_window)]
        | select(length == 1)
        | .[0]
      ] as $windows
      | select(($windows | length) == ($configured_models | length))
      | select(all($windows[]; type == "number" and floor == . and . >= 100000 and . <= 1000000))
      | $windows
      | min;
    $table[0] as {$models, $routes}
    | (first($models[] | select(.model == $routes.ANTHROPIC_MODEL)) // error("ANTHROPIC_MODEL is not one of the models")) as $default
    | first((try common_context_window(input; [$models[].model]) catch empty), 272000) as $context_window
    | $routes + {
        ANTHROPIC_CUSTOM_MODEL_OPTION: $default.model,
        ANTHROPIC_CUSTOM_MODEL_OPTION_NAME: $default.label,
        CLAUDE_CODE_MAX_CONTEXT_TOKENS: $context_window,
        CLAUDE_CODE_AUTO_COMPACT_WINDOW: ($context_window * 95 / 100 | floor)
      }
    | to_entries[]
    | "\(.key)=\(.value | tostring | @sh)"
  ' < "$models_cache"
)

unset ANTHROPIC_API_KEY
export ANTHROPIC_BASE_URL=http://127.0.0.1:8317
export ANTHROPIC_AUTH_TOKEN=claudex-local
export ANTHROPIC_CUSTOM_HEADERS="Originator: codex_cli_rs"
set -a
eval "$assignments"
set +a

exec "$@"
