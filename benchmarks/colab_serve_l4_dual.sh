#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing pinned vllm..."
  bash "$SCRIPT_DIR/colab_install_vllm.sh"
fi
pkill -f "vllm serve" || true
sleep 2

echo "[colab] Launching Qwen2.5-14B-Instruct-AWQ on :8000 (0.58 GPU, 4096 ctx, eager)..."
nohup vllm serve Qwen/Qwen2.5-14B-Instruct-AWQ \
  --host 127.0.0.1 --port 8000 \
  --quantization awq_marlin --dtype half \
  --max-model-len 4096 --enforce-eager \
  --gpu-memory-utilization 0.58 \
  --served-model-name qwen2.5-14b \
  > /content/vllm_14b.log 2>&1 &
echo $! > /content/vllm_14b.pid

for i in $(seq 1 90); do
  if curl -s http://127.0.0.1:8000/v1/models | grep -q qwen2.5-14b; then
    echo "[colab] 14B-AWQ READY!"
    break
  fi
  if ! kill -0 "$(cat /content/vllm_14b.pid)" 2>/dev/null; then
    echo "[colab] 14B-AWQ exited! Last 20 lines:"
    tail -n 20 /content/vllm_14b.log
    exit 1
  fi
  sleep 3
done

echo "[colab] Launching Qwen2.5-3B-Instruct on :8001 (0.35 GPU, 4096 ctx, eager)..."
nohup vllm serve Qwen/Qwen2.5-3B-Instruct \
  --host 127.0.0.1 --port 8001 \
  --dtype bfloat16 \
  --max-model-len 4096 --enforce-eager \
  --gpu-memory-utilization 0.35 \
  --served-model-name qwen2.5-3b \
  > /content/vllm_3b.log 2>&1 &
echo $! > /content/vllm_3b.pid

for i in $(seq 1 90); do
  if curl -s http://127.0.0.1:8001/v1/models | grep -q qwen2.5-3b; then
    echo "[colab] 3B READY! BOTH MODELS LIVE!"
    exit 0
  fi
  if ! kill -0 "$(cat /content/vllm_3b.pid)" 2>/dev/null; then
    echo "[colab] 3B exited! Last 20 lines:"
    tail -n 20 /content/vllm_3b.log
    exit 1
  fi
  sleep 3
done

echo "[colab] Timed out waiting for 3B."
tail -n 20 /content/vllm_3b.log
exit 1
