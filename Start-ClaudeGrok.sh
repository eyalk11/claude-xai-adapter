#!/usr/bin/env bash

set -euo pipefail

model="${CLAUDE_GROK_MODEL:-grok-4.5}"
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
adapter_path="$script_dir/xai_claude_adapter.py"
adapter_pid=""
port_file=""

cleanup() {
    if [[ -n "$adapter_pid" ]] && kill -0 "$adapter_pid" 2>/dev/null; then
        kill "$adapter_pid" 2>/dev/null || true
        wait "$adapter_pid" 2>/dev/null || true
    fi
    if [[ -n "$port_file" ]]; then
        rm -f -- "$port_file"
    fi
}
trap cleanup EXIT INT TERM

command -v claude >/dev/null 2>&1 || {
    echo "Claude Code is not installed or claude is not available on PATH." >&2
    exit 1
}
command -v python3 >/dev/null 2>&1 || {
    echo "python3 is not available on PATH." >&2
    exit 1
}
[[ -f "$adapter_path" ]] || {
    echo "xAI compatibility adapter is missing: $adapter_path" >&2
    exit 1
}

api_key="${XAICONTROL_API_KEY:-${XAI_API_KEY:-}}"
if [[ -z "$api_key" ]]; then
    read -r -s -p "Enter your XAI Control key (sk-Xvs...) or rotated xAI key (xai-...): " api_key
    echo
fi
[[ -n "$api_key" ]] || {
    echo "An xAI API key is required." >&2
    exit 1
}

export ANTHROPIC_MODEL="$model"
export CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1
export DISABLE_AUTOUPDATER=1
unset ANTHROPIC_API_KEY

if [[ "$api_key" == sk-Xvs* ]]; then
    export ANTHROPIC_AUTH_TOKEN="$api_key"
    export ANTHROPIC_BASE_URL="https://api.xaicontrol.com"
else
    export XAI_API_KEY="$api_key"
    export ANTHROPIC_AUTH_TOKEN="local-xai-adapter"

    port_file="$(mktemp "${TMPDIR:-/tmp}/claude-xai-adapter.XXXXXX")"
    rm -f -- "$port_file"

    adapter_args=("$adapter_path" --port-file "$port_file")
    if [[ -n "${XAI_ADAPTER_TRACE_FILE:-}" ]]; then
        adapter_args+=(--trace-file "$XAI_ADAPTER_TRACE_FILE")
    fi
    python3 "${adapter_args[@]}" &
    adapter_pid=$!

    for _ in {1..100}; do
        [[ -s "$port_file" ]] && break
        if ! kill -0 "$adapter_pid" 2>/dev/null; then
            echo "xAI compatibility adapter exited during startup." >&2
            exit 1
        fi
        sleep 0.1
    done
    [[ -s "$port_file" ]] || {
        echo "Timed out starting the xAI compatibility adapter." >&2
        exit 1
    }

    adapter_port="$(<"$port_file")"
    export ANTHROPIC_BASE_URL="http://127.0.0.1:$adapter_port"
    export NO_PROXY="${NO_PROXY:+$NO_PROXY,}127.0.0.1,localhost"

    # The adapter inherited the original proxy environment; Claude only uses localhost.
    unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy
fi

claude --model "$model" "$@"
