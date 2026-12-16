#!/usr/bin/env bash
# Hardened Colab L4 CUDA0 runner for Exp 73 Stage 1 (qwen2.5-coder:7b ONLY; 32B strictly on HOLD 0 CU).
# Hard ceiling <= 12.00 CU; automatic internal safety stop at 11.00 CU cumulative spent
# (tracked from CUMULATIVE_START_CU=2540.29).
# Hardened against hung sockets/websockets:
#   - Every colab4 invocation is wrapped in OS-level `timeout --kill-after=10 <N>s`.
#   - Pre-allocation CU watchdog starts BEFORE `colab new` / `exec` and kills/stops the VM
#     immediately if cumulative drop reaches 11.00 CU.
#   - colab_job.py runs DETACHED via nohup on the VM and is monitored via short timeout-bounded
#     downloads of status.json / job.log / rows.jsonl / checkpoint8.json.
#   - Unconditional EXIT trap downloads rows, stops VM + any orphans, verifies Active assignments: 0.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SESSION="exp73-stage1-7b"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/agent-targets/exp73-colab"
if [ -n "${RESUME_ROWS:-}" ] && [ ! -s "$RESUME_ROWS" ]; then
  echo "[runner] resume rows file is missing or empty: $RESUME_ROWS" >&2
  exit 1
fi
rm -rf "$ROOT/remote"
mkdir -p "$CACHE" "$ROOT/remote"
BUNDLE="$CACHE/exp73-bundle.tar.gz"
LOG="$CACHE/exp73-colab.log"
ABORT_FLAG="$CACHE/aborted.flag"
rm -f "$ABORT_FLAG"
ABORT_CU="${INTERNAL_STOP_CU:-11.00}"
HARD_CAP_CU="12.00"
CUMULATIVE_START_CU="${CUMULATIVE_START_CU:-2540.29}"
export COLAB_CLI_REQUEST_TIMEOUT=180

# Build IPv4-reconciling colab wrapper in XDG cache dir (never /tmp)
COLAB_WRAPPER="$CACHE/colab4"
COLAB_PY="${HOME}/.local/share/uv/tools/google-colab-cli/bin/python"
if [ ! -x "$COLAB_PY" ]; then
  COLAB_PY="$(head -n 1 "$(command -v colab)" | sed 's/^#!//')"
fi
cat > "$COLAB_WRAPPER" <<PYEOF
#!${COLAB_PY}
import os
import socket
import sys
import time
import urllib3.util.connection as ucn

ucn.allowed_gai_family = lambda: socket.AF_INET

import requests
from colab_cli.client import (
    Assignment,
    COLAB_XSRF_TOKEN_HEADER,
    Client,
    ColabRequestError,
    PostAssignmentResponse,
    TooManyAssignmentsError,
)
from colab_cli.utils import get_status_code
from colab_cli.cli import main

def _reconciling_assign(self, notebook_hash, variant=None, accelerator=None, shape=None):
    assignment = self._get_assignment(notebook_hash, variant, accelerator, shape)
    if isinstance(assignment, Assignment):
        return assignment

    delays = (15, 30, 45, 60, 90)
    retries = len(delays)
    for attempt in range(retries + 1):
        try:
            return self._post_assignment(
                notebook_hash, assignment.token, variant, accelerator, shape
            )
        except (
            ColabRequestError,
            requests.exceptions.ReadTimeout,
            requests.exceptions.ConnectionError,
        ) as e:
            status = get_status_code(e) if isinstance(e, ColabRequestError) else None
            if status == 412:
                raise TooManyAssignmentsError(str(e))
            retryable = isinstance(
                e, (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError)
            ) or status in (500, 502, 503, 504)
            delay = delays[attempt] if retryable and attempt < retries else 0
            print(
                f"[colab4] assign attempt {attempt+1} error ({type(e).__name__}: {e}); "
                f"reconciling in {delay}s...",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(delay)
            reconciled = False
            try:
                rec = self._get_assignment(notebook_hash, variant, accelerator, shape)
                if isinstance(rec, Assignment):
                    print("[colab4] reconciled via _get_assignment!", file=sys.stderr, flush=True)
                    return rec
                assignment = rec
                reconciled = True
            except Exception as rec_err:
                print(f"[colab4] _get_assignment reconcile err: {rec_err}", file=sys.stderr, flush=True)
            try:
                for item in self.list_assignments():
                    if accelerator is None or item.accelerator == accelerator:
                        if getattr(item, "runtime_proxy_info", None) and item.runtime_proxy_info.url:
                            print(
                                f"[colab4] reconciled via list_assignments ({item.endpoint})!",
                                file=sys.stderr,
                                flush=True,
                            )
                            return item
            except Exception as list_err:
                print(f"[colab4] list_assignments reconcile err: {list_err}", file=sys.stderr, flush=True)
            if not reconciled or not retryable or attempt >= retries:
                raise

Client.assign = _reconciling_assign

if __name__ == "__main__":
    sys.exit(main())
PYEOF
chmod +x "$COLAB_WRAPPER"
COLAB="${COLAB_BIN:-$COLAB_WRAPPER}"

colab_to() {
  local secs="$1"
  shift
  timeout --kill-after=10 "$secs" "$COLAB" "$@"
}

balance() {
  colab_to 45 usage | awk '/^Current balance:/ {print $3; exit}'
}

safe_download() {
  local remote_path="$1"
  local local_path="$2"
  local secs="${3:-60}"
  local tmp="${local_path}.new"
  rm -f "$tmp"
  if colab_to "$secs" download -s "$SESSION" "$remote_path" "$tmp" >> "$LOG" 2>&1 && [ -s "$tmp" ]; then
    # Never overwrite an existing jsonl with fewer lines
    if [[ "$local_path" == *.jsonl ]] && [ -f "$local_path" ]; then
      local old_n new_n
      old_n="$(wc -l < "$local_path" 2>/dev/null || echo 0)"
      new_n="$(wc -l < "$tmp" 2>/dev/null || echo 0)"
      if [ "$new_n" -lt "$old_n" ]; then
        rm -f "$tmp"
        return 1
      fi
    fi
    mv "$tmp" "$local_path"
    return 0
  fi
  rm -f "$tmp"
  return 1
}

download_remote() {
  mkdir -p "$ROOT/remote"
  safe_download "content/exp73/out/rows.jsonl" "$ROOT/remote/rows.jsonl" 45 || true
  for f in status.json job.log checkpoint8.json probe.json model_meta.json run_meta.json; do
    [ ! -f "$ABORT_FLAG" ] || break
    safe_download "content/exp73/out/$f" "$ROOT/remote/$f" 8 || true
  done
}

WATCHDOG_PID=""
ALLOCATING=0
SESSION_READY=0
cleanup() {
  if [ "$ALLOCATING" -eq 0 ]; then
    return
  fi
  if [ "$SESSION_READY" -eq 1 ] && [ ! -f "$ABORT_FLAG" ]; then
    echo "[runner] downloading completed rows before VM stop" | tee -a "$LOG"
    # Fetch the checkpointed rows first and bound optional metadata collection.
    download_remote
  fi
  echo "[runner] stopping session $SESSION" | tee -a "$LOG"
  colab_to 60 stop -s "$SESSION" || true
  for orphan in $(colab_to 45 sessions 2>/dev/null | awk '/^\[\?\] / {print $2}'); do
    echo "[runner] stopping orphaned assignment $orphan" | tee -a "$LOG"
    colab_to 60 stop -s "$orphan" || true
  done
  echo "[runner] usage after stop" | tee -a "$LOG"
  colab_to 45 usage | tee -a "$LOG" || true
  colab_to 45 sessions | tee -a "$LOG" || true
  if [ -n "$WATCHDOG_PID" ]; then
    kill "$WATCHDOG_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

BUNDLE_ITEMS=(frozen_chains.jsonl rubric.txt prompts.py codec colab_job.py)
if [ -n "${RESUME_ROWS:-}" ]; then
  cp "$RESUME_ROWS" "$ROOT/resume_rows.jsonl"
  BUNDLE_ITEMS+=(resume_rows.jsonl)
fi
tar -C "$ROOT" -czf "$BUNDLE" "${BUNDLE_ITEMS[@]}"
rm -f "$ROOT/resume_rows.jsonl"
echo "[runner] bundle $(wc -c < "$BUNDLE") bytes" | tee "$LOG"

echo "[runner] verifying 0 active assignments and reading start balance" | tee -a "$LOG"
USAGE_PRE="$(colab_to 45 usage)"
echo "$USAGE_PRE" | tee -a "$LOG"
START="$(printf '%s\n' "$USAGE_PRE" | awk '/^Current balance:/ {print $3; exit}')"
ACTIVE="$(printf '%s\n' "$USAGE_PRE" | awk '/^Active assignments:/ {print $3; exit}')"
if [[ ! "$START" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
  echo "[runner] could not read start balance; aborting before VM start" | tee -a "$LOG"
  exit 1
fi
if [ "$ACTIVE" != "0" ]; then
  echo "[runner] Active assignments is $ACTIVE (expected 0); aborting before VM start" | tee -a "$LOG"
  exit 1
fi
echo "$START" > "$CACHE/start_balance.txt"
REF_START="${CUMULATIVE_START_CU:-$START}"
if ! python3 -c 'import sys; start, now, cap = map(float, sys.argv[1:]); sys.exit(not 0 <= start - now < cap)' "$REF_START" "$START" "$ABORT_CU"; then
  echo "[runner] start balance is outside the available cumulative budget" | tee -a "$LOG"
  exit 1
fi
echo "[runner] session_start_balance=$START cumulative_ref_start=$REF_START internal_stop=$ABORT_CU hard_cap=$HARD_CAP_CU" | tee -a "$LOG"

# Pre-allocation CU watchdog starts BEFORE colab new / exec
MAIN_PID="$$"
ALLOCATING=1
(
  WTICK=0
  UNREAD=0
  while kill -0 "$MAIN_PID" 2>/dev/null; do
    sleep 45
    WTICK=$((WTICK + 1))
    NOW="$(timeout --kill-after=10 45 "$COLAB" usage 2>/dev/null | awk '/^Current balance:/ {print $3; exit}' || true)"
    if [[ ! "$NOW" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
      UNREAD=$((UNREAD + 1))
      echo "[watchdog] tick=$WTICK usage unread" >> "$LOG"
      if [ "$UNREAD" -lt 2 ]; then
        continue
      fi
      echo "[watchdog] repeated unread usage; triggering stop" >> "$LOG"
    else
      UNREAD=0
      DROP="$(python3 -c 'import sys; print(round(float(sys.argv[1]) - float(sys.argv[2]), 4))' "$REF_START" "$NOW")"
      echo "[watchdog] tick=$WTICK balance=$NOW cumulative_drop=$DROP (internal_stop=$ABORT_CU hard_cap=$HARD_CAP_CU)" >> "$LOG"
      if python3 -c 'import sys; sys.exit(float(sys.argv[1]) < float(sys.argv[2]))' "$DROP" "$ABORT_CU"; then
        echo "[watchdog] internal abort threshold $ABORT_CU CU reached; triggering stop" >> "$LOG"
      else
        continue
      fi
    fi
    touch "$ABORT_FLAG"
    # Stop directly, since a foreground Colab call can delay Bash's TERM trap.
    colab_to 35 stop -s "$SESSION" >> "$LOG" 2>&1 || true
    kill -TERM "$MAIN_PID" 2>/dev/null || true
    exit 0
  done
) &
WATCHDOG_PID=$!

# Keep the same notebook identifier across all six L4 allocation attempts.
if COLAB_CLI_REQUEST_TIMEOUT=55 colab_to 1500 new -s "$SESSION" --gpu L4 2>&1 | tee -a "$LOG"; then
  SESSION_READY=1
else
  echo "[runner] Colab L4 allocation failed" | tee -a "$LOG"
  exit 1
fi

# Create remote directories
for attempt in 1 2 3; do
  if printf 'import os; os.makedirs("/content/exp73/out", exist_ok=True); print("MKDIR_OK")\n' \
      | colab_to 45 exec -s "$SESSION" --timeout 30 | tee -a "$LOG"; then
    break
  fi
  echo "[runner] mkdir exec attempt $attempt failed; retrying in 5s" | tee -a "$LOG"
  if [ "$attempt" -eq 3 ]; then
    exit 1
  fi
  sleep 5
done

# Upload bundle
for attempt in 1 2 3; do
  if colab_to 120 upload -s "$SESSION" "$BUNDLE" content/exp73/bundle.tar.gz | tee -a "$LOG"; then
    break
  fi
  echo "[runner] upload attempt $attempt failed; retrying in 5s" | tee -a "$LOG"
  if [ "$attempt" -eq 3 ]; then
    exit 1
  fi
  sleep 5
done

# Launch colab_job.py DETACHED via start_new_session inside a short exec
LAUNCH_PY='
import os, subprocess, tarfile
os.makedirs("/content/exp73/out", exist_ok=True)
with tarfile.open("/content/exp73/bundle.tar.gz") as tf:
    tf.extractall("/content/exp73")
logf = open("/content/exp73/out/job.log", "wb")
proc = subprocess.Popen(
    ["python3", "-u", "/content/exp73/colab_job.py"],
    stdout=logf,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
with open("/content/exp73/out/job.pid", "w") as f:
    f.write(str(proc.pid) + "\n")
print("LAUNCHED_PID", proc.pid)
'
for attempt in 1 2 3; do
  if printf '%s\n' "$LAUNCH_PY" | colab_to 60 exec -s "$SESSION" --timeout 40 | tee -a "$LOG"; then
    break
  fi
  echo "[runner] detached launch attempt $attempt failed; retrying in 5s" | tee -a "$LOG"
  if [ "$attempt" -eq 3 ]; then
    exit 1
  fi
  sleep 5
done

# Poll detached remote job via short timeout-bounded downloads
POLL=0
EXEC_CODE=0
STALE_TICKS=0
STATUS_FAILS=0
LAST_LOG_SIZE=0
while true; do
  if [ -f "$ABORT_FLAG" ]; then
    echo "[runner] abort flag set by CU watchdog; stopping" | tee -a "$LOG"
    EXEC_CODE=124
    break
  fi
  sleep 30
  POLL=$((POLL + 1))

  if safe_download "content/exp73/out/status.json" "$ROOT/remote/status.json" 45; then
    STATUS_FAILS=0
  else
    STATUS_FAILS=$((STATUS_FAILS + 1))
    echo "[runner] WARNING: poll=$POLL status.json download failed ($STATUS_FAILS/3)" | tee -a "$LOG"
    if [ "$STATUS_FAILS" -ge 3 ]; then
      echo "[runner] 3 consecutive status.json download failures (VM reset/wiped); aborting immediately" | tee -a "$LOG"
      EXEC_CODE=1
      break
    fi
    continue
  fi

  safe_download "content/exp73/out/job.log" "$ROOT/remote/job.log" 45 || true
  safe_download "content/exp73/out/rows.jsonl" "$ROOT/remote/rows.jsonl" 60 || true
  if [ $((POLL % 2)) -eq 0 ]; then
    safe_download "content/exp73/out/checkpoint8.json" "$ROOT/remote/checkpoint8.json" 45 || true
    safe_download "content/exp73/out/rows_checkpoint8.jsonl" "$ROOT/remote/rows_checkpoint8.jsonl" 45 || true
  fi
  # Send a lightweight Jupyter kernel keepalive every 6 polls (~3 min) so Colab's
  # idle-kernel reaper does not reclaim the VM while detached colab_job.py runs.
  if [ $((POLL % 6)) -eq 0 ]; then
    printf 'print("KEEPALIVE")\n' | colab_to 30 exec -s "$SESSION" --timeout 15 >> "$LOG" 2>&1 || true
  fi

  STATE="$(python3 -c "import json,pathlib; p=pathlib.Path('$ROOT/remote/status.json'); print(json.loads(p.read_text()).get('state','') if p.is_file() else '')" 2>/dev/null || true)"
  STAGE="$(python3 -c "import json,pathlib; p=pathlib.Path('$ROOT/remote/status.json'); print(json.loads(p.read_text()).get('stage','') if p.is_file() else '')" 2>/dev/null || true)"
  NROWS="$(wc -l < "$ROOT/remote/rows.jsonl" 2>/dev/null || echo 0)"
  LOG_SIZE="$(wc -c < "$ROOT/remote/job.log" 2>/dev/null || echo 0)"
  echo "[runner] poll=$POLL state=${STATE:-unknown} stage=${STAGE:-?} rows=$NROWS job_log_bytes=$LOG_SIZE" | tee -a "$LOG"

  if [ "$STATE" = "complete" ]; then
    echo "[runner] remote job reported state=complete" | tee -a "$LOG"
    EXEC_CODE=0
    break
  elif [ "$STATE" = "failed" ]; then
    echo "[runner] remote job reported state=failed:" | tee -a "$LOG"
    cat "$ROOT/remote/status.json" | tee -a "$LOG" || true
    tail -n 30 "$ROOT/remote/job.log" | tee -a "$LOG" || true
    EXEC_CODE=1
    break
  fi

  if [ "$LOG_SIZE" -gt "$LAST_LOG_SIZE" ]; then
    LAST_LOG_SIZE="$LOG_SIZE"
    STALE_TICKS=0
  else
    STALE_TICKS=$((STALE_TICKS + 1))
    if [ "$STALE_TICKS" -ge 10 ]; then
      ALIVE="$(printf 'import os; pid=int(open("/content/exp73/out/job.pid").read().strip()); os.kill(pid, 0); print("ALIVE")\n' \
        | colab_to 45 exec -s "$SESSION" --timeout 30 2>/dev/null || true)"
      if ! printf '%s' "$ALIVE" | grep -q "ALIVE"; then
        echo "[runner] remote PID is no longer alive (state=$STATE); aborting" | tee -a "$LOG"
        tail -n 40 "$ROOT/remote/job.log" | tee -a "$LOG" || true
        EXEC_CODE=1
        break
      fi
      STALE_TICKS=0
    fi
  fi
done

END="$(balance || true)"
echo "[runner] session_start=$START cumulative_ref=$REF_START end_balance=$END exec_exit=$EXEC_CODE" | tee -a "$LOG"
printf "cumulative_ref_start=%s\nsession_start_balance=%s\nend_balance=%s\nexec_exit=%s\n" \
  "$REF_START" "$START" "$END" "$EXEC_CODE" > "$ROOT/remote/usage.txt"
exit "$EXEC_CODE"
