#!/usr/bin/env bash
# Colab L4 runner for Exp 72 Stage 1 (qwen2.5-coder:7b ONLY; 32B & Exp 73 strictly on HOLD).
# Hard ceiling <= 7.00 CU; automatic internal abort threshold at 6.40 CU spent.
# Uses an IPv4-reconciling colab wrapper in ~/.cache/agent-targets/exp72-colab/
# and enforces an EXIT trap that downloads completed rows, stops/deletes the VM,
# and verifies Active assignments: 0 (0.00/hr).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SESSION="exp72-stage1-7b"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/agent-targets/exp72-colab"
rm -rf "$ROOT/remote"
mkdir -p "$CACHE" "$ROOT/remote"
BUNDLE="$CACHE/exp72-bundle.tar.gz"
LOG="$CACHE/exp72-colab.log"
ABORT_CU="6.40"
CUMULATIVE_START_CU="${CUMULATIVE_START_CU:-}"
export COLAB_CLI_REQUEST_TIMEOUT=180

# Build IPv4-reconciling colab wrapper in ~/.cache/agent-targets/exp72-colab/
COLAB_WRAPPER="$CACHE/colab4"
COLAB_PY="/home/ozymandias/.local/share/uv/tools/google-colab-cli/bin/python"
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

def _post_fresh(self, notebook_hash, xsrf_token, variant=None, accelerator=None, shape=None):
    url = self._build_assign_url(notebook_hash, variant, accelerator, shape)
    headers = {
        COLAB_XSRF_TOKEN_HEADER["key"]: xsrf_token,
        "Connection": "close",
    }
    return self._issue_request(
        url, method="POST", headers=headers, schema=PostAssignmentResponse
    )

def _reconciling_assign(self, notebook_hash, variant=None, accelerator=None, shape=None):
    assignment = self._get_assignment(notebook_hash, variant, accelerator, shape)
    if isinstance(assignment, Assignment):
        return assignment

    retries = max(0, int(os.getenv("COLAB_CLI_ASSIGN_RETRIES", "5")))
    backoff = max(1.0, float(os.getenv("COLAB_CLI_RETRY_BACKOFF", "6")))
    for attempt in range(retries + 1):
        try:
            return _post_fresh(
                self, notebook_hash, assignment.token, variant, accelerator, shape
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
            # Always reconcile before retrying or giving up, in case Google allocated mid-drop
            delay = min(30.0, backoff * (attempt + 1))
            print(
                f"[colab4] assign attempt {attempt+1} error ({type(e).__name__}: {e}); "
                f"reconciling in {delay:.0f}s...",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(delay)
            try:
                rec = self._get_assignment(notebook_hash, variant, accelerator, shape)
                if isinstance(rec, Assignment):
                    print("[colab4] reconciled via _get_assignment!", file=sys.stderr, flush=True)
                    return rec
                assignment = rec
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
            if not retryable or attempt >= retries:
                raise

Client.assign = _reconciling_assign

if __name__ == "__main__":
    sys.exit(main())
PYEOF
chmod +x "$COLAB_WRAPPER"
COLAB="${COLAB_BIN:-$COLAB_WRAPPER}"

balance() {
  timeout 90 "$COLAB" usage | awk '/^Current balance:/ {print $3; exit}'
}

download_remote() {
  mkdir -p "$ROOT/remote"
  for f in rows.jsonl rows_checkpoint16.jsonl checkpoint16.json probe.json model_meta.json run_meta.json; do
    "$COLAB" download -s "$SESSION" "content/exp72/out/$f" "$ROOT/remote/$f" >> "$LOG" 2>&1 || true
  done
}

cleanup() {
  echo "[runner] downloading completed rows before VM stop" | tee -a "$LOG"
  download_remote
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

tar -C "$ROOT" -czf "$BUNDLE" cases.jsonl grammars codec
echo "[runner] bundle $(wc -c < "$BUNDLE") bytes" | tee "$LOG"

echo "[runner] verifying 0 active assignments and reading start balance" | tee -a "$LOG"
USAGE_PRE="$(timeout 90 "$COLAB" usage)"
echo "$USAGE_PRE" | tee -a "$LOG"
START="$(printf '%s\n' "$USAGE_PRE" | awk '/^Current balance:/ {print $3; exit}')"
ACTIVE="$(printf '%s\n' "$USAGE_PRE" | awk '/^Active assignments:/ {print $3; exit}')"
if [ -z "$START" ]; then
  echo "[runner] could not read start balance; aborting before VM start" | tee -a "$LOG"
  exit 1
fi
if [ "${ACTIVE:-0}" != "0" ]; then
  echo "[runner] Active assignments is $ACTIVE (expected 0); aborting before VM start" | tee -a "$LOG"
  exit 1
fi
echo "$START" > "$CACHE/start_balance.txt"
REF_START="${CUMULATIVE_START_CU:-$START}"
echo "[runner] session_start_balance=$START cumulative_ref_start=$REF_START" | tee -a "$LOG"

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

# Create remote directories BEFORE colab upload
printf 'import os; os.makedirs("/content/exp72/out", exist_ok=True)\n' | "$COLAB" exec -s "$SESSION" --timeout 60 | tee -a "$LOG"
"$COLAB" upload -s "$SESSION" "$BUNDLE" content/exp72/bundle.tar.gz | tee -a "$LOG"

set +e
"$COLAB" exec -s "$SESSION" --timeout 0 -f "$ROOT/colab_job.py" >> "$LOG" 2>&1 &
EXEC_PID=$!
set -e

ABORTED=0
TICK=0
while kill -0 "$EXEC_PID" 2>/dev/null; do
  sleep 60
  TICK=$((TICK + 1))
  NOW="$(balance || true)"
  if [ -z "$NOW" ]; then
    echo "[runner] tick=$TICK usage unread; still running" | tee -a "$LOG"
    continue
  fi
  DROP="$(python3 -c "print(round(float('$REF_START') - float('$NOW'), 4))")"
  echo "[runner] tick=$TICK balance=$NOW cumulative_drop=$DROP (internal_stop=$ABORT_CU hard_cap=7.00)" | tee -a "$LOG"
  # Periodically checkpoint remote rows every 5 minutes
  if [ $((TICK % 5)) -eq 0 ]; then
    download_remote
  fi
  if python3 -c "import sys; sys.exit(0 if float('$DROP') >= float('$ABORT_CU') else 1)"; then
    echo "[runner] internal abort threshold $ABORT_CU CU reached; downloading rows and stopping VM" | tee -a "$LOG"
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
printf "start_balance=%s\nend_balance=%s\naborted=%s\n" "$START" "$END" "$ABORTED" > "$ROOT/remote/usage.txt"
exit "$EXEC_CODE"
