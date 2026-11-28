#!/usr/bin/env bash
set -euo pipefail

: "${MURF_API_KEY:?Set MURF_API_KEY in the Render service environment for voice}"

echo "Preparing the Gemma checkpoint"
model_path="$(python - <<'PY'
from huggingface_hub import hf_hub_download

print(hf_hub_download(
    repo_id="bartowski/google_gemma-3-1b-it-GGUF",
    filename="google_gemma-3-1b-it-Q4_K_M.gguf",
    revision="116f76234503685a98f572982177b11d44ec8ff1",
    token=False,
))
PY
)"

app_pid=""
/opt/llama/llama-server \
    -m "$model_path" \
    --alias "${LLM_MODEL:-gemma-3-1b-it}" \
    --host 127.0.0.1 --port 8091 \
    -c 8192 --threads 2 --parallel 1 &
model_pid=$!

cleanup() {
    if [ -n "$app_pid" ]; then
        kill "$app_pid" 2>/dev/null || true
    fi
    kill "$model_pid" 2>/dev/null || true
    if [ -n "$app_pid" ]; then
        wait "$app_pid" 2>/dev/null || true
    fi
    wait "$model_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

deadline=$((SECONDS + 120))
until curl -fsS --max-time 2 http://127.0.0.1:8091/health >/dev/null 2>&1; do
    if ! kill -0 "$model_pid" 2>/dev/null; then
        echo "Gemma's server exited before it was ready." >&2
        exit 1
    fi
    if (( SECONDS >= deadline )); then
        echo "Timed out waiting for Gemma on port 8091." >&2
        exit 1
    fi
    sleep 1
done

python -m uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-8001}" --proxy-headers &
app_pid=$!
wait -n "$app_pid" "$model_pid"
