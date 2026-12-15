#!/usr/bin/env bash
# One Colab L4 session for Exp 71b (7B + 32B across 3 GBNF-constrained arms).
# Hard cap <= 2.0 CU; automatic safety abort ceiling at 1.70 CU spent.
# Always stops this session on EXIT.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SESSION="exp71b-marain-072"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/agent-targets/exp71b-colab"
mkdir -p "$CACHE" "$ROOT/remote"
BUNDLE="$CACHE/exp71b-bundle.tar.gz"
LOG="$CACHE/exp71b-colab.log"
ABORT_CU="1.70"
export COLAB_CLI_REQUEST_TIMEOUT=180
COLAB="${COLAB_BIN:-colab}"
if [ -z "${COLAB_BIN:-}" ] && [ -x "${XDG_CACHE_HOME:-$HOME/.cache}/wave3-bins/colab4" ]; then
  COLAB="${XDG_CACHE_HOME:-$HOME/.cache}/wave3-bins/colab4"
fi

balance() {
  timeout 90 "$COLAB" usage | awk '/^Current balance:/ {print $3; exit}'
}

download_remote() {
  mkdir -p "$ROOT/remote"
  for f in rows.jsonl rows_7b.jsonl rows_32b.jsonl probe.json model_meta.json; do
    "$COLAB" download -s "$SESSION" "content/exp71b/out/$f" "$ROOT/remote/$f" >> "$LOG" 2>&1 || true
  done
}

cleanup() {
  echo "[runner] stopping session $SESSION" | tee -a "$LOG"
  "$COLAB" stop -s "$SESSION" || true
  # Also stop any orphaned [?] assignment left behind if colab new dropped mid-allocation
  for orphan in $("$COLAB" sessions 2>/dev/null | awk '/^\[\?\] / {print $2}'); do
    echo "[runner] stopping orphaned assignment $orphan" | tee -a "$LOG"
    "$COLAB" stop -s "$orphan" || true
  done
  echo "[runner] usage after stop" | tee -a "$LOG"
  timeout 90 "$COLAB" usage | tee -a "$LOG" || true
  timeout 90 "$COLAB" sessions | tee -a "$LOG" || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

tar -C "$ROOT" -czf "$BUNDLE" cases.jsonl grammars
echo "[runner] bundle $(wc -c < "$BUNDLE") bytes" | tee "$LOG"

echo "[runner] reading start balance" | tee -a "$LOG"
START="$(balance)"
echo "[runner] start_balance=$START" | tee -a "$LOG"
if [ -z "$START" ]; then
  echo "[runner] could not read start balance; aborting before VM start" | tee -a "$LOG"
  exit 1
fi
echo "$START" > "$CACHE/start_balance.txt"

for attempt in 1 2 3; do
  if "$COLAB" new -s "$SESSION" --gpu L4 | tee -a "$LOG"; then
    break
  fi
  echo "[runner] colab new attempt $attempt failed; retrying in 5s" | tee -a "$LOG"
  if [ "$attempt" -eq 3 ]; then
    exit 1
  fi
  sleep 5
done
printf 'import os; os.makedirs("/content/exp71b", exist_ok=True)\n' | "$COLAB" exec -s "$SESSION" --timeout 60 | tee -a "$LOG"
"$COLAB" upload -s "$SESSION" "$BUNDLE" content/exp71b/bundle.tar.gz | tee -a "$LOG"

set +e
"$COLAB" exec -s "$SESSION" --timeout 0 -f "$ROOT/colab_job.py" >> "$LOG" 2>&1 &
EXEC_PID=$!
set -e

ABORTED=0
while kill -0 "$EXEC_PID" 2>/dev/null; do
  sleep 60
  NOW="$(balance || true)"
  if [ -z "$NOW" ]; then
    echo "[runner] usage unread; still running" | tee -a "$LOG"
    continue
  fi
  DROP="$(python3 -c "print(round(float('$START') - float('$NOW'), 4))")"
  echo "[runner] balance=$NOW drop=$DROP (ceiling=$ABORT_CU)" | tee -a "$LOG"
  if python3 -c "import sys; sys.exit(0 if float('$DROP') >= float('$ABORT_CU') else 1)"; then
    echo "[runner] safety ceiling $ABORT_CU CU reached; downloading partial rows and stopping VM" | tee -a "$LOG"
    ABORTED=1
    download_remote
    "$COLAB" stop -s "$SESSION" || true
    kill "$EXEC_PID" 2>/dev/null || true
    break
  fi
done

set +e
wait "$EXEC_PID"
EXEC_CODE=$?
set -e
echo "[runner] exec_exit=$EXEC_CODE aborted=$ABORTED" | tee -a "$LOG"

download_remote
END="$(balance || true)"
echo "[runner] start_balance=$START end_balance=$END" | tee -a "$LOG"
printf "start_balance=%s\nend_balance=%s\n" "$START" "$END" > "$ROOT/remote/usage.txt"
exit "$EXEC_CODE"
