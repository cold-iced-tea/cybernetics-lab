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
python3 - "$SRC" "$LAB" "$BUNDLE" "$BUNDLE_SHA" <<'PY'
import hashlib, sys, tarfile
from pathlib import Path
src, lab, out, out_sha = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
with tarfile.open(out, "w:gz") as tf:
    for p in [src / "Cargo.toml", src / "Cargo.lock", src / "src"]:
        tf.add(p, arcname="summonr/" + p.name)
    for rel in [
        "cases/tatqa-dev.jsonl",
        "cases/tatqa-test.jsonl",
        "rituals/tatqa/summonr-v3.yaml",
        "external/tatqa-calc-v3.py",
        "external/tatqa/tatqa_dataset_dev.json",
        "external/tatqa/tatqa_dataset_test_gold.json",
        "external/tatqa/tatqa_metric.py",
        "external/tatqa/tatqa_utils.py",
        "generators/tatqa_score.py",
    ]:
        tf.add(lab / rel, arcname="lab/" + rel)
h = hashlib.sha256(out.read_bytes()).hexdigest()
out_sha.write_text(f"{h}  tatqa-v3-bundle.tar.gz\n", encoding="utf-8")
print(f"[runner] Bundle: {out} ({out.stat().st_size / 1024:.1f} KiB, sha256={h[:16]})")
PY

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
