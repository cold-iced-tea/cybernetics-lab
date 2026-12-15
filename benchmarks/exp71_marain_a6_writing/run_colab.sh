#!/usr/bin/env bash
# One Colab L4 session for the frozen Marain A6 writing run.
# Usage: run_colab.sh [/path/to/pinned-model.gguf]
# Stops this session on every exit. Does not stop any other session.
set -euo pipefail

MODEL="${1:-}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
SESSION="marain-a6-071"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/agent-targets/marain-a6-25a087d1"
mkdir -p "$CACHE"
BUNDLE="$CACHE/marain-a6-bundle.tar.gz"
LOG="$CACHE/marain-a6-colab.log"
WEIGHT="$(printf %s 60e05f21 00071479 f596b964 f89f510f 057ce397 ea22f283 3a0cfe02 9bfc2463)"

balance() {
  timeout 90 colab usage | awk '/^Current balance:/ {print $3; exit}'
}

download_remote() {
  mkdir -p "$ROOT/remote"
  colab download -s "$SESSION" content/marain-a6/out/rows.jsonl "$ROOT/remote/rows.jsonl" | tee -a "$LOG" || true
  colab download -s "$SESSION" content/marain-a6/out/probe.json "$ROOT/remote/probe.json" | tee -a "$LOG" || true
  colab download -s "$SESSION" content/marain-a6/out/backend.json "$ROOT/remote/backend.json" | tee -a "$LOG" || true
}

cleanup() {
  echo "[runner] stopping session $SESSION" | tee -a "$LOG"
  colab stop -s "$SESSION" || true
  echo "[runner] usage after stop" | tee -a "$LOG"
  timeout 90 colab usage | tee -a "$LOG" || true
  timeout 90 colab sessions | tee -a "$LOG" || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ -n "$MODEL" ]; then
  echo "$WEIGHT  $MODEL" | sha256sum -c -
fi
tar -C "$ROOT" -czf "$BUNDLE" cases.jsonl grammars
echo "[runner] bundle $(wc -c < "$BUNDLE") bytes" | tee "$LOG"

echo "[runner] balance before" | tee -a "$LOG"
START="$(balance)"
echo "[runner] start_balance=$START" | tee -a "$LOG"
if [ -z "$START" ]; then
  echo "[runner] could not read the balance; not starting a VM" | tee -a "$LOG"
  exit 1
fi

colab new -s "$SESSION" --gpu L4 | tee -a "$LOG"
printf 'import os; os.makedirs("/content/marain-a6", exist_ok=True)\n' | colab exec -s "$SESSION" --timeout 60 | tee -a "$LOG"
colab upload -s "$SESSION" "$BUNDLE" content/marain-a6/bundle.tar.gz | tee -a "$LOG"

set +e
colab exec -s "$SESSION" --timeout 0 -f "$ROOT/colab_job.py" >> "$LOG" 2>&1 &
EXEC_PID=$!
set -e
while kill -0 "$EXEC_PID" 2>/dev/null; do
  sleep 60
  NOW="$(balance || true)"
  if [ -z "$NOW" ]; then
    echo "[runner] usage unread; still running" | tee -a "$LOG"
    continue
  fi
  DROP="$(python3 -c "print(float('$START') - float('$NOW'))")"
  echo "[runner] balance=$NOW drop=$DROP" | tee -a "$LOG"
  python3 -c "import sys; sys.exit(0 if float('$DROP') >= 20 else 1)" || continue
  echo "[runner] 20 CU ceiling reached; downloading then stopping" | tee -a "$LOG"
  download_remote
  colab stop -s "$SESSION" || true
  break
done
set +e
wait "$EXEC_PID"
EXEC_CODE=$?
set -e
echo "[runner] exec_exit=$EXEC_CODE" | tee -a "$LOG"

download_remote
echo "[runner] start_balance=$START" > "$ROOT/remote/usage.txt"
echo "$START" > "$CACHE/start_balance.txt"
exit "$EXEC_CODE"
