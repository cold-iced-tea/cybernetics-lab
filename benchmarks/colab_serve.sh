#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing pinned vllm..."
  bash "$SCRIPT_DIR/colab_install_vllm.sh"
fi
echo "[colab] Launching vllm serve Qwen/Qwen2.5-14B-Instruct on 127.0.0.1:8000..."
nohup vllm serve Qwen/Qwen2.5-14B-Instruct \
  --host 127.0.0.1 \
  --port 8000 \
  --dtype bfloat16 \
  --max-model-len 8192 \
  --gpu-memory-utilization 0.90 \
  --served-model-name qwen2.5-14b \
  > /content/vllm.log 2>&1 &
echo $! > /content/vllm.pid
for i in $(seq 1 120); do
  if curl -s http://127.0.0.1:8000/v1/models | grep -q qwen2.5-14b; then
    echo "[colab] vLLM READY!"
    exit 0
  fi
  if ! kill -0 "$(cat /content/vllm.pid)" 2>/dev/null; then
    echo "[colab] vLLM exited unexpectedly! Last 40 lines:"
    tail -n 40 /content/vllm.log
    exit 1
  fi
  sleep 5
done
echo "[colab] Timed out waiting for vLLM. Last 40 lines:"
tail -n 40 /content/vllm.log
exit 1
