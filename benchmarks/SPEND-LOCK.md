# Spend lock

Only one run may spend on a paid resource at a time. Before a bot or worker starts anything that costs Colab compute units or Gemini API dollars, it claims the lock for that resource. When the run ends, it releases the claim. This includes pilots, smoke tests, and "just one request".

## The rule

1. **Claim before spending.** A claim records the holder (a bot or a worker), the run id, the resource (`colab`, `gemini` or `both`), the caps (CU for Colab, USD for Gemini; `both` needs both), the start time and the expected end.
2. **One holder per resource.** A claim is refused while another unexpired claim holds the same resource. `both` conflicts with either one.
3. **A stale claim is reported, never taken over.** A claim past its expected end is stale. It still blocks new claims, and `claim` exits 3 and names the holder. Clearing it takes a deliberate `release --stale --reason "..."` by someone who has checked that the run is really gone (for example the Colab VM is down, or the API key shows no traffic). The history records who released it and why.
4. **Only the holder releases a live claim.** Another holder cannot release an unexpired claim. Ask the holder or the coordinator.
5. **Caps are recorded, never changed.** The lock stores the caps the run was approved for. No command raises a cap. A run that needs more must be approved again, then make a new claim after releasing the old one. The run's own guards (for example `SpendGuard`, `--max-usd`, `--max-requests`) enforce the cap; the lock records it so everyone can see what is approved.
6. **Release when done.** Release the claim when the run ends, fails or is killed. A claim left behind blocks everyone else until someone clears it by hand.

## Helper

```bash
# claim (exit 0 claimed, 1 held by an active claim, 3 held by a stale claim, 2 bad arguments)
python3 bin/spend_lock.py claim --holder tycho --kind bot --run-id exp62-pilot \
    --resource gemini --usd-cap 12 --duration 2h
python3 bin/spend_lock.py claim --holder worker-7 --kind worker --run-id exp62-qwen \
    --resource colab --cu-cap 5 --expected-end 2026-12-14T20:00:00Z

python3 bin/spend_lock.py status            # exit 3 if any claim is stale
python3 bin/spend_lock.py status --resource colab --json

python3 bin/spend_lock.py release --run-id exp62-pilot --holder tycho
python3 bin/spend_lock.py release --run-id exp62-pilot --holder erasmus --stale --reason "VM gone, no traffic since 18:10Z"

python3 -m unittest tests.test_spend_lock
```

The lock file is `$LAB_SPEND_LOCK` if that is set, otherwise `$HOME/.cache/cybernetics-lab/spend-lock.json`. That path is machine-local and outside every worktree, so all bots and workers on this machine share one lock. It is never committed. Every change happens under an exclusive `flock` on `<lock file>.flock` and is written atomically (temp file, fsync, rename). A lock file that is corrupt or has an unknown schema fails closed: the helper refuses to touch it instead of treating it as empty. The file keeps the last 200 claim and release events in `history`.

A run script can call the helper the same way, or import it:

```python
from spend_lock import SpendLock          # with bin/ on sys.path
code, res = SpendLock().claim(holder=..., kind="bot", run_id=..., resource="gemini",
                              cu_cap=None, usd_cap=12.0, expected_end=end)
if code != 0:
    raise SystemExit(f"spend lock refused: {res['held_by']}")
```
