#!/usr/bin/env bash
# Run the self-contained TAT-QA v3 dev + gated-test job on a Colab L4 VM.
# Uploads ONLY public TAT-QA datasets, v3 ritual/calc/scorer, and Summonr source (no secrets).
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/bin:/usr/bin:/bin"

LAB="$HOME/Work/summonr-lab-data"
SRC="$HOME/Work/summonr"
BUNDLE="$(mktemp /tmp/tatqa-v3-bundle-XXXXXX.tar.gz)"
BUNDLE_SHA="${BUNDLE}.sha256"
SESSION="tatqa-v3"

cleanup() {
  rm -f "$BUNDLE" "$BUNDLE_SHA"
  echo "[runner] Stopping Colab session '$SESSION'..."
  colab stop -s "$SESSION" || true
  echo "[runner] Balance after:"
  colab usage || true
  echo "[runner] Active sessions (must be empty):"
  colab sessions || true
}
trap cleanup EXIT

echo "[runner] Balance before:"
colab usage
echo "[runner] Building clean bundle (no secrets, no .git, no target)..."
python3 "$LAB/colab/build-tatqa-v3-bundle.py" \
  --bundle-only \
  --src "$SRC" \
  --lab "$LAB" \
  --out "$BUNDLE" \
  --out-sha "$BUNDLE_SHA"

echo "[runner] Allocating Colab L4 session '$SESSION'..."
colab new -s "$SESSION" --gpu L4

echo "[runner] Uploading bundle and SHA-256 digest..."
colab upload -s "$SESSION" "$BUNDLE" content/tatqa-v3-bundle.tar.gz
colab upload -s "$SESSION" "$BUNDLE_SHA" content/tatqa-v3-bundle.tar.gz.sha256

echo "[runner] Executing tatqa-v3-job.py (no idle timeout)..."
colab exec -s "$SESSION" --timeout 0 -f "$LAB/colab/tatqa-v3-job.py"

echo "[runner] Downloading results to $LAB/runs/tatqa/..."
colab download -s "$SESSION" content/out/tatqa-v3-colab-summary.json "$LAB/runs/tatqa/tatqa-v3-colab-summary.json"
colab download -s "$SESSION" content/out/tatqa-summonr-v3-dev.jsonl "$LAB/runs/tatqa/tatqa-summonr-v3-dev.jsonl"
colab download -s "$SESSION" content/out/tatqa-summonr-v3-test.jsonl "$LAB/runs/tatqa/tatqa-summonr-v3-test.jsonl" || echo "[runner] Note: test jsonl not produced (dev gate did not pass)"

echo "[runner] Done."
