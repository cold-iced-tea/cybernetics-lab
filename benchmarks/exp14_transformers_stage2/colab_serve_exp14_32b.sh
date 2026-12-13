#!/usr/bin/env bash
set -euo pipefail

echo "=== GPU Inventory ==="
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

if ! command -v vllm >/dev/null 2>&1; then
  echo "=== Installing vllm ==="
  pip install --quiet --upgrade vllm
fi

echo "=== Stopping any prior vllm serve processes ==="
pkill -f "vllm serve" || true
sleep 2

LOG_FILE="/content/vllm_32b.log"
rm -f "${LOG_FILE}"

mkdir -p /content/tmp /content/hf_cache
export TMPDIR=/content/tmp
export HF_HOME=/content/hf_cache

echo "=== Launching vllm serve Qwen/Qwen2.5-32B-Instruct-AWQ (auto AWQ kernel selection) ==="
nohup vllm serve Qwen/Qwen2.5-32B-Instruct-AWQ \
  --host 127.0.0.1 \
  --port 8000 \
  --max-model-len 16384 \
  --gpu-memory-utilization 0.90 \
  --enable-auto-tool-choice \
  --tool-call-parser hermes \
  --served-model-name qwen2.5-32b \
  > "${LOG_FILE}" 2>&1 &
VLLM_PID=$!

echo "Started vllm (PID=${VLLM_PID}); polling http://127.0.0.1:8000/v1/models ..."
MAX_WAIT_SECS=600
ELAPSED=0
while [ "${ELAPSED}" -lt "${MAX_WAIT_SECS}" ]; do
  if ! kill -0 "${VLLM_PID}" 2>/dev/null; then
    echo "ERROR: vllm process (PID=${VLLM_PID}) exited prematurely!" >&2
    tail -n 80 "${LOG_FILE}" >&2 || true
    exit 1
  fi
  if curl -sf http://127.0.0.1:8000/v1/models | grep -q '"qwen2.5-32b"'; then
    echo "READY: qwen2.5-32b is serving on http://127.0.0.1:8000/v1 (${ELAPSED}s)"
    exit 0
  fi
  sleep 5
  ELAPSED=$((ELAPSED + 5))
done

echo "ERROR: Timed out after ${MAX_WAIT_SECS}s waiting for qwen2.5-32b." >&2
tail -n 80 "${LOG_FILE}" >&2 || true
exit 1
