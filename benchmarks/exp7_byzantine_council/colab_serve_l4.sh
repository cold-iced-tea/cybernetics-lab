#!/usr/bin/env bash
set -euo pipefail
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing vllm..."
  pip install -q vllm
fi
pkill -f "vllm serve" || true
sleep 2

echo "[colab] Launching Qwen2.5-14B-Instruct-AWQ on 127.0.0.1:8000 (0.85 GPU, 8192 ctx, eager)..."
nohup vllm serve Qwen/Qwen2.5-14B-Instruct-AWQ \
  --host 127.0.0.1 --port 8000 \
  --quantization awq_marlin --dtype half \
  --max-model-len 8192 --enforce-eager \
  --gpu-memory-utilization 0.85 \
  --served-model-name qwen2.5-14b \
  > /content/vllm_14b.log 2>&1 &
echo $! > /content/vllm_14b.pid

for i in $(seq 1 120); do
  if curl -s http://127.0.0.1:8000/v1/models | grep -q qwen2.5-14b; then
    echo "[colab] 14B-AWQ READY!"
    exit 0
  fi
  if ! kill -0 "$(cat /content/vllm_14b.pid)" 2>/dev/null; then
    echo "[colab] 14B-AWQ exited! Last 30 lines:"
    tail -n 30 /content/vllm_14b.log
    exit 1
  fi
  sleep 3
done

echo "[colab] Timed out waiting for 14B-AWQ. Last 30 lines:"
tail -n 30 /content/vllm_14b.log
exit 1
