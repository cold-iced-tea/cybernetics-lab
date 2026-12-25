#!/usr/bin/env bash
# Install a pinned, SHA-256-verified vLLM wheel and enforce PyTorch >= 2.6.0
# (mitigating CVE-2025-32434) before serving models on Colab.
set -euo pipefail

VLLM_VERSION="0.35.0"
MIN_TORCH_VERSION="2.6.0"

# Official PyPI manylinux wheel SHA-256 digests for vllm==0.35.0.
VLLM_WHEEL_SHA256_X86_64="${VLLM_WHEEL_SHA256_X86_64:-c1d271311e83a8272ef2b596f28f1145599dde26acdcc38046bb306fc762475b}"
VLLM_WHEEL_SHA256_AARCH64="${VLLM_WHEEL_SHA256_AARCH64:-c83a6cbd23f42e80015d7952c68addc8c4d5605fe13f8374c48d927024ddfe4c}"

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64)
    EXPECTED_SHA="$VLLM_WHEEL_SHA256_X86_64"
    WHEEL_GLOB="vllm-${VLLM_VERSION}-*x86_64*.whl"
    ;;
  aarch64|arm64)
    EXPECTED_SHA="$VLLM_WHEEL_SHA256_AARCH64"
    WHEEL_GLOB="vllm-${VLLM_VERSION}-*aarch64*.whl"
    ;;
  *)
    echo "[colab] Unsupported architecture for pinned vLLM wheel: $ARCH" >&2
    exit 1
    ;;
esac

if [ -n "${VLLM_DOWNLOAD_DIR:-}" ]; then
  DL_DIR="$VLLM_DOWNLOAD_DIR"
  mkdir -p "$DL_DIR"
  CLEANUP_DL=0
else
  DL_DIR="$(mktemp -d "${TMPDIR:-/tmp}/vllm-wheel-XXXXXX")"
  CLEANUP_DL=1
fi
CONSTRAINTS_FILE="$DL_DIR/constraints.txt"

cleanup() {
  if [ "$CLEANUP_DL" -eq 1 ]; then
    rm -rf "$DL_DIR"
  fi
}
trap cleanup EXIT

echo "[colab] Downloading pinned vllm==${VLLM_VERSION} wheel..."
rm -f "$DL_DIR"/vllm-*.whl
pip download --quiet --no-deps --only-binary=:all: -d "$DL_DIR" "vllm==${VLLM_VERSION}"

shopt -s nullglob
WHEELS=("$DL_DIR"/$WHEEL_GLOB)
shopt -u nullglob
if [ "${#WHEELS[@]}" -ne 1 ]; then
  echo "[colab] Expected exactly one pinned wheel matching ${WHEEL_GLOB}, found ${#WHEELS[@]}" >&2
  exit 1
fi
WHEEL_PATH="${WHEELS[0]}"

echo "[colab] Verifying SHA-256 of $(basename "$WHEEL_PATH")..."
printf '%s  %s\n' "$EXPECTED_SHA" "$WHEEL_PATH" | sha256sum -c -

printf 'torch>=%s\n' "$MIN_TORCH_VERSION" > "$CONSTRAINTS_FILE"
echo "[colab] Installing verified vllm==${VLLM_VERSION} (with torch>=${MIN_TORCH_VERSION})..."
pip install --quiet --only-binary=:all: -c "$CONSTRAINTS_FILE" "$WHEEL_PATH"

MIN_TORCH_VERSION="$MIN_TORCH_VERSION" python3 - <<'PY'
import os, re, sys
import torch

def _ver_tuple(raw: str) -> tuple[int, int, int]:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", raw.strip())
    if not m:
        raise RuntimeError(f"unparseable torch version: {raw!r}")
    return tuple(int(g) for g in m.groups())

req = _ver_tuple(os.environ["MIN_TORCH_VERSION"])
got = _ver_tuple(torch.__version__)
if got < req:
    sys.exit(f"installed torch {torch.__version__} is below required minimum {os.environ['MIN_TORCH_VERSION']}")
PY
