#!/usr/bin/env bash
set -euo pipefail
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
install_pinned_vllm() {
  local VLLM_VERSION="0.35.0"
  local MIN_TORCH_VERSION="2.6.0"
  local VLLM_WHEEL_SHA256_X86_64="${VLLM_WHEEL_SHA256_X86_64:-c1d271311e83a8272ef2b596f28f1145599dde26acdcc38046bb306fc762475b}"
  local VLLM_WHEEL_SHA256_AARCH64="${VLLM_WHEEL_SHA256_AARCH64:-c83a6cbd23f42e80015d7952c68addc8c4d5605fe13f8374c48d927024ddfe4c}"
  local arch expected_sha wheel_glob dl_dir cleanup_dl=0
  arch="$(uname -m)"
  case "$arch" in
    x86_64|amd64) expected_sha="$VLLM_WHEEL_SHA256_X86_64"; wheel_glob="vllm-${VLLM_VERSION}-*x86_64*.whl" ;;
    aarch64|arm64) expected_sha="$VLLM_WHEEL_SHA256_AARCH64"; wheel_glob="vllm-${VLLM_VERSION}-*aarch64*.whl" ;;
    *) echo "[colab] Unsupported architecture for pinned vLLM wheel: $arch" >&2; return 1 ;;
  esac
  if [ -n "${VLLM_DOWNLOAD_DIR:-}" ]; then
    dl_dir="$VLLM_DOWNLOAD_DIR"; mkdir -p "$dl_dir"
  else
    dl_dir="$(mktemp -d "${TMPDIR:-/tmp}/vllm-wheel-XXXXXX")"; cleanup_dl=1
  fi
  rm -f "$dl_dir"/vllm-*.whl
  echo "[colab] Downloading pinned vllm==${VLLM_VERSION} wheel..."
  if ! pip download --quiet --no-deps --only-binary=:all: -d "$dl_dir" "vllm==${VLLM_VERSION}"; then
    [ "$cleanup_dl" -eq 1 ] && rm -rf "$dl_dir"; return 1
  fi
  shopt -s nullglob
  local wheels=("$dl_dir"/$wheel_glob)
  shopt -u nullglob
  if [ "${#wheels[@]}" -ne 1 ]; then
    echo "[colab] Expected 1 wheel matching ${wheel_glob}, found ${#wheels[@]}" >&2
    [ "$cleanup_dl" -eq 1 ] && rm -rf "$dl_dir"; return 1
  fi
  if ! printf '%s  %s\n' "$expected_sha" "${wheels[0]}" | sha256sum -c -; then
    [ "$cleanup_dl" -eq 1 ] && rm -rf "$dl_dir"; return 1
  fi
  printf 'torch>=%s\n' "$MIN_TORCH_VERSION" > "$dl_dir/constraints.txt"
  if ! pip install --quiet --only-binary=:all: -c "$dl_dir/constraints.txt" "${wheels[0]}"; then
    [ "$cleanup_dl" -eq 1 ] && rm -rf "$dl_dir"; return 1
  fi
  [ "$cleanup_dl" -eq 1 ] && rm -rf "$dl_dir"
  return 0
}
verify_torch_floor() {
  MIN_TORCH_VERSION="2.6.0" python3 - <<'PY'
import os, re, sys
import torch
def _ver_tuple(raw):
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", raw.strip())
    if not m:
        raise RuntimeError(f"unparseable torch version: {raw!r}")
    return tuple(int(g) for g in m.groups())
req = _ver_tuple(os.environ["MIN_TORCH_VERSION"])
got = _ver_tuple(torch.__version__)
if got < req:
    sys.exit(f"installed torch {torch.__version__} is below required minimum {os.environ['MIN_TORCH_VERSION']}")
print(f"[colab] Verified torch {torch.__version__} >= {os.environ['MIN_TORCH_VERSION']}")
PY
}
if ! command -v vllm >/dev/null 2>&1; then
  echo "[colab] Installing pinned vllm..."
  install_pinned_vllm
fi
verify_torch_floor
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
