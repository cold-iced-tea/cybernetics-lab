#!/usr/bin/env bash
set -euo pipefail
GPU_INFO=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader)
echo "[colab] GPU: $GPU_INFO"
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n 1 | tr -d ' ')

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing pinned vllm..."
  bash "$SCRIPT_DIR/colab_install_vllm.sh"
fi

if [ "$VRAM_MB" -ge 38000 ]; then
  M14="Qwen/Qwen2.5-14B-Instruct"
  EXTRA14="--dtype bfloat16 --gpu-memory-utilization 0.72"
  UTIL3="0.22"
else
  M14="Qwen/Qwen2.5-14B-Instruct-AWQ"
  EXTRA14="--quantization awq_marlin --dtype half --gpu-memory-utilization 0.52"
  UTIL3="0.36"
fi

echo "[colab] Launching $M14 on :8000..."
nohup vllm serve "$M14" \
  --host 127.0.0.1 --port 8000 \
  --max-model-len 8192 \
  $EXTRA14 \
  --served-model-name qwen2.5-14b \
  > /content/vllm_14b.log 2>&1 &
echo $! > /content/vllm_14b.pid

for i in $(seq 1 120); do
  if curl -s http://127.0.0.1:8000/v1/models | grep -q qwen2.5-14b; then
    echo "[colab] 14B READY!"
    break
  fi
  if ! kill -0 "$(cat /content/vllm_14b.pid)" 2>/dev/null; then
    echo "[colab] 14B exited! Last 30 lines:"
    tail -n 30 /content/vllm_14b.log
    exit 1
  fi
  sleep 5
done

echo "[colab] Launching Qwen/Qwen2.5-3B-Instruct on :8001 (util=$UTIL3)..."
nohup vllm serve Qwen/Qwen2.5-3B-Instruct \
  --host 127.0.0.1 --port 8001 \
  --dtype half --max-model-len 8192 \
  --gpu-memory-utilization "$UTIL3" \
  --served-model-name qwen2.5-3b \
  > /content/vllm_3b.log 2>&1 &
echo $! > /content/vllm_3b.pid

for i in $(seq 1 120); do
  if curl -s http://127.0.0.1:8001/v1/models | grep -q qwen2.5-3b; then
    echo "[colab] 3B READY! BOTH MODELS LIVE!"
    exit 0
  fi
  if ! kill -0 "$(cat /content/vllm_3b.pid)" 2>/dev/null; then
    echo "[colab] 3B exited! Last 30 lines:"
    tail -n 30 /content/vllm_3b.log
    exit 1
  fi
  sleep 5
done

echo "[colab] Timed out waiting for 3B."
tail -n 30 /content/vllm_3b.log
exit 1
