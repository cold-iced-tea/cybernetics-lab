#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing pinned vllm..."
  bash "$SCRIPT_DIR/colab_install_vllm.sh"
fi
echo "[colab] Launching Qwen2.5-14B-Instruct on :8000 (0.72 VRAM)..."
nohup vllm serve Qwen/Qwen2.5-14B-Instruct \
  --host 127.0.0.1 --port 8000 --dtype bfloat16 \
  --max-model-len 8192 --gpu-memory-utilization 0.72 \
  --served-model-name qwen2.5-14b \
  > /content/vllm14.log 2>&1 &
echo $! > /content/vllm14.pid

for i in $(seq 1 120); do
  if curl -s http://127.0.0.1:8000/v1/models | grep -q qwen2.5-14b; then
    echo "[colab] 14B READY!"
    break
  fi
  if ! kill -0 "$(cat /content/vllm14.pid)" 2>/dev/null; then
    echo "[colab] 14B exited! Tail:"
    tail -n 30 /content/vllm14.log
    exit 1
  fi
  sleep 5
done

echo "[colab] Launching Qwen2.5-3B-Instruct on :8001 (0.20 VRAM)..."
nohup vllm serve Qwen/Qwen2.5-3B-Instruct \
  --host 127.0.0.1 --port 8001 --dtype bfloat16 \
  --max-model-len 8192 --gpu-memory-utilization 0.20 \
  --served-model-name qwen2.5-3b \
  > /content/vllm3.log 2>&1 &
echo $! > /content/vllm3.pid

for i in $(seq 1 90); do
  if curl -s http://127.0.0.1:8001/v1/models | grep -q qwen2.5-3b; then
    echo "[colab] 3B READY! BOTH MODELS LIVE!"
    exit 0
  fi
  if ! kill -0 "$(cat /content/vllm3.pid)" 2>/dev/null; then
    echo "[colab] 3B exited! Tail:"
    tail -n 30 /content/vllm3.log
    exit 1
  fi
  sleep 5
done
echo "[colab] Timed out waiting for 3B."
tail -n 30 /content/vllm3.log
exit 1
