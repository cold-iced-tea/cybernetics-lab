# Area 1 review: core runtime and executor (summonr @ f7779ab)

Scope: src/core.rs, src/exec.rs, src/io.rs, src/backend.rs, src/requests.rs, src/cassette.rs, src/drill.rs, src/touchstone.rs, src/jobs.rs, src/core/{job_service,sessions,assays,drills,experiments,petitions}.rs, src/records.rs, src/store.rs, src/outcome.rs, src/plan.rs, src/rpc.rs, src/util.rs.
Baseline: `cargo test --offline` passes (524 passed, 1 ignored); `cargo clippy --offline --all-targets` is clean.
Repro rituals and isolated homes are under `/tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area1/` (each with its own SUMMONR_HOME; every core was stopped afterwards).

---

## 1. CRITICAL (confirmed): simulate, replay, drill, assay and sweep perform real writes through configured MCP reagents

- Where: `src/io.rs:230-247` (`is_write` / `is_pure` / `effect` use `reagent::tool(r, t)`, which only knows built-in reagents), and `Simulate::simulates` / `Simulate::call` (`io.rs:102-127`).
- What is wrong: the executor gets a tool's effect from `reagent::tool_meta(Some(cfg), ..)` (`exec.rs:563`). That lookup knows the owner's `mcp_reagents`, which default to `effect: write`. `Io` gets it from the config-less `reagent::tool`, which returns `None` for an MCP reagent. The result is `Simulate::simulates(op) == false` and `Simulate::call` passes the call to `Live`.
- Evidence: home4 repro. `mcp_reagents.box.tools.poke: {effect: write}` points at a fake stdio server that appends to a marker file. `summonr run poke --simulate --wait` returned `{"done": true}`, and the marker file now holds `REAL WRITE`. The run also took a real effect fence. A held write would file a real petition, because `would_hold` is false (`exec.rs:602`).
- Blast radius:
  - `simulate_ritual`, which the MCP instructions tell agents is the safe dry run.
  - Replay: `invoke` wraps a replay in `Simulate`, so a recorded MCP write is looked up in the cassette instead of being simulated.
  - Drills: `run_drill_file` uses `Simulate(Scripted(Live))` when no cassette is given, so the write goes live.
  - Default assays (`assays.rs:89`), sweeps (`experiments.rs:67`) and touchstones.
- Fix: decide simulation from the same effect the executor computed. Pass `effect` into `Io::simulates`/`Io::call`, or give `Simulate`/`Recording`/`Replay` the `Config` and use `tool_meta`. Add a regression test with an MCP write tool under `--simulate`.

## 2. IMPORTANT (confirmed): non-idempotent writes inside child rituals are repeated on revive

- Where: `exec.rs:1032` (`child_id = new_id("s")`), fences keyed on `self.id` (`exec.rs:663-666`), and `core.rs:1376` (`copy_fences(&old_id, &id, None)` copies only rows whose `summon` is the old root).
- What is wrong: each child run gets a fresh summon id, and its fences are stored under that id. Revive copies only the root's fences and checkpoints. So when a run is cancelled, exhausted or interrupted inside a child ritual, the revived run re-executes the whole child with no fences. Every non-idempotent write the child already applied happens again. This breaks the at-most-once promise the fence exists for.
- Evidence: home2 repro.
  - `kid` appends `{"step":"first"}` and then `{"step":"second"}` (`file.append_jsonl`, effect `write`).
  - `dad` calls `kid` with `essence.tool_calls: 1`. The run ends `exhausted` after the first append.
  - `summonr revive <id>`: the log then holds `{"step":"first"}` twice.
- Fix: key child fences by a stable path (root id plus parent step path, for example `call > kid v1 / first`) rather than the child summon id. Alternatively, record each child's id under the parent's step and copy the whole subtree on revive and recast. Add a test.

## 3. IMPORTANT (confirmed): identical writes within one run are silently skipped as "cached"

- Where: `core.rs:1048-1135` (`compute_fence_key(summon, step, op, args_hash)`, where `applied` returns `Cached`) and `exec.rs:545` (`sid = s.id or op`).
- What is wrong: the fence is meant to make revive safe, but it also deduplicates inside a live run. Two cases hit it:
  - A write step in an `each` body whose rendered arguments do not depend on the item.
  - Two id-less steps with the same operation and arguments.
  
  In both cases the first call runs and every later one returns the first call's output with `op.fenced … cached (already applied)`. The batch records them as `Applied`.
- Evidence: home1 repro. `each: x in [1, 2, 3]` runs `file.append_jsonl {record: {tick: 1}}`. The run returns `returned`, the items look applied, and `log.jsonl` has 1 line instead of 3.
- Fix: include the iteration identity in the fence key (the `each` path plus item index or label, and the frame path for nested steps), or require ids on write steps. Only a revived or recast run, not the current one, should be allowed to hit `Cached`.

## 4. IMPORTANT (confirmed for model; code-confirmed for the rest): revive and recast rebuild the request wrongly

- Where: `core.rs:1363-1374` (revive) and `core.rs:1438-1466` (recast).
- What is wrong: both rebuild a `Spec` from the `summons` row.
  - The `model` column is the effective model (`spec.model.or(def.model)`, `core.rs:758`), and it is passed as `model_override`. Overrides reach child rituals (`exec.rs:1033, 1059`), so after revive a child whose own `model:` differs runs on the parent's model. Home5 repro: the original child attempted `mock/child-model`; the revived child attempted `mock/parent-model`.
  - `spec.limits` (the caller's tighter essence), `spec.settings` and `caller` (the familiar or pact attribution in `summons.familiar`) are dropped. A run started with `--limit tool_calls=2`, or by a familiar, is revived with the ritual's default ceilings and attributed to the owner. The narrowed essence is already stored in `summons.essence` but is never read back.
- Fix: persist the original request (model override, limits, settings, caller) on the root row, or in the `summon.start` event, and rebuild the `Spec` from it. Or pass `essence` from the stored column and `model_override = None` when the original had none.

## 5. IMPORTANT (code-confirmed): sessions use the wrong backend URL, race on usage, and skip token charges

- Where: `src/core/sessions.rs:277-417` (`session_bid`).
- Wrong URL (`sessions.rs:355`): it uses `self.cfg.ollama_url.as_deref().unwrap_or("http://127.0.0.1:11434")`. It should use `cfg.backend_url_for(&model)`, so `openai/…`, `anthropic/…` and custom-provider sessions post to the Ollama URL. It also bypasses `normalize_url` and `Config::ollama_url()` defaults.
- Lost update: the essence check and the usage counters use load-check-write with no lock across the backend call. Two concurrent `bid`s on one session both pass `used_requests < max`, both write `N+1`, and the second `UPDATE … turns=?` overwrites the first turn. Request essence can be exceeded and turns are lost.
- Tokens not charged: when the schema check fails (`sessions.rs:369-376`, an early `?`), the turn's tokens are never written to `used_tokens`. A failing schema prompt can be retried without spending token essence. There is also no post-response overrun check like `Meter::check_usage`.
- Fix: route through `backend_url_for`. Serialize bids per session (a per-session mutex, or a transactional `UPDATE … WHERE used_requests < ?`). Persist token usage before validating the output.

## 6. IMPORTANT (likely): a run leaves `active` before its end is durable, so a clean shutdown can lose it

- Where: `core.rs:964-1001` (`complete`).
- What is wrong: `active.remove(&run.id)` happens first. Then come `backend::unload` (an HTTP call with no timeout of its own, up to the 1800 s agent default), the release events, and only then `finish_summon`.
  - `shutdown` without `force` (`core.rs:2163-2172`) sees zero active runs, and `core_command` exits as soon as `serve` returns (`main.rs:861`). A run that completed all its effects is then sealed as `interrupted` on the next start, and its epitaph says so.
  - In the same window, `cancel` answers "not active in this core" for a summon whose row still says running.
- Fix: remove from `active` after `finish_summon`. Compute "others" before the removal, or count with the current run excluded.

## 7. MINOR (code-confirmed): an error during a petition batch strands petitions in `executing`

- Where: `src/core/petitions.rs:170-275`.
- After the transaction marks every chosen petition `executing`, the per-petition loop can return early with `?`:
  - `self.grants_for(&pet.ritual)?`
  - the legacy `authority` snapshot check, which returns `conflict("… reconcile or deny it")`
  
  The current petition and every later one stay `executing`. They can no longer be denied because they are not `pending`, and they become `unknown` only after a core restart.
- Pact `caller_decision`/`callee_decision` columns and relayed decisions (`relay_decision`, `decide_delivery`) are written before the "petition already claimed; nothing was decided" conflict check. That message is then false.
- Fix: turn per-petition errors into a `Failed` result instead of `?`. Do the claim before any side-effecting decision writes, or roll those writes back.

## 8. MINOR (code-confirmed): a false fence after cancel or a pre-dispatch failure

- Where: `exec.rs:663-708`.
- `fence_acquire` stores `dispatched` before `op.intent` and before a second `check_live()?`. A cancel, deadline or storage fault at that point returns early and leaves `dispatched` with nothing sent.
- Failures inside `reagent::perform` that happen before any I/O (argument validation, authorization, verify admission) call `fence_fail`. That blocks a non-idempotent write as "outcome unknown" or "failed".
- Cancel followed by revive is a supported path, and it then needs a manual `fence resolve`.
- Fix: acquire the fence immediately before dispatch, after the last `check_live`. Mark it `failed` only when the reagent reports that dispatch began. Clear it when the failure is known to be pre-dispatch.

## 9. MINOR (code-confirmed): error paths after `make_run` leak an active slot and a `running` row

- `make_run` inserts the row, the `active` entry and `summon.start` before the thread is spawned. Later `?` returns can then strand the run:
  - `invoke` (`core.rs:1618, 1625`: `storage_health()?`)
  - revive and recast (`core.rs:1375-1376, 1492`: `copy_checkpoints`/`copy_fences` `?`)
  - `job_work` (`job_service.rs:91`)
- The summon stays `running`, holds one of the `max_active_runs` slots, and makes a plain `core stop` refuse until restart. It is triggered only by storage faults, which already wedge the core.
- Fix: do every fallible step before `make_run`, or finish the summon as failed on those paths, as `job_work` already does for `attach`.

## 10. MINOR (code-confirmed): an assay that aborts leaves models loaded

- `assays.rs:96-100` runs trials with `complete(run, true)` ("held for the rest of the series") and unloads only at `assays.rs:142`.
- Any `?` in the loop skips the unload: `resolve`, `check_authority`, `admit()` returning busy, or `summon`. The models stay resident in Ollama.
- Fix: unload in a guard or `finally`-style block.

## 11. CLEANUP

- **`now_ms()` carries a test hook into production** (`util.rs:16-36`). Every call reads `SUMMONR_CLOCK_OFFSET_MS` and, when `SUMMONR_HOME` is set, opens `$SUMMONR_HOME/run/clock_offset_ms`. That is a filesystem read per event `emit`. The skewed clock feeds petition TTLs, familiar `expires_at`, nonce windows, pact deadlines and job leases. Gate it behind `cfg(test)` or one explicit startup read.
- **Effect lookup is spread over three helpers.** They are `reagent::tool` (no config), `reagent::tool_meta(cfg)` and `validate` vs `validate_with_cfg`. In this area `job_create` (`job_service.rs:13`), `pin_touchstone` (`drills.rs:169`) and `io.rs` use the config-less variant while `resolve` uses the config. This is the root cause of finding 1. One `Config`-aware effect function would remove the class of bug.
- **Stale `#[allow(dead_code)]`** on the `cwd` fields in `requests.rs:63,144,436,526,550,642`. At least `Invoke.cwd` and `Inscribe.cwd` are read by the core (`core.rs:683, 1760`).
- **`serve_subscribe` has an unused branch and silent truncation** (`core.rs:2208-2235`). The unfiltered (no `summon`) branch is unused: the only caller, `tui.rs:121`, always passes a summon. Its `seq > after` across summons is meaningless, and it would return the oldest 5000 events. The per-summon backlog also silently truncates at 5000 and then resumes with live events, leaving a gap. Drop the unfiltered branch and page the backlog.
- **`Client::call` never checks that the reply `id` matches** (`rpc.rs:174-195`).
- **Frame size limits are asymmetric** (`rpc.rs:12-35`). `write_frame` casts the length to `u32` with no cap, while `read_frame` caps at 64 MiB. A large `get`/`events` reply is written by the core and then rejected by the client as "frame too large".
- **`Recording::append` rewrites and fsyncs the whole cassette on every entry** (`io.rs:274-279`). That is O(n²) for long recorded runs.
- **`wait` holds the connection thread with no timeout.** `wait` (`core.rs:1660-1681`) polls `summon()` every 80 ms (two recursive CTEs plus `root_of`). With no `timeout_ms` it keeps the connection thread until the run ends, even after the client has gone.
- **Revive and recast test fixtures are synthetic.** `non_idempotent_write_is_fenced_on_retry_and_revive_while_recast_clears_fence` (`robustness_tests.rs:843`) hand-inserts a fence row for a synthetic summon. Nothing exercises cancel then revive on a real run, writes inside child rituals, or writes in loops, which is why findings 2, 3 and 8 got through.

## Cross-area notes (brief)

- `caller` is self-declared in socket params. MCP-only restrictions such as `pact_*` for `agent` (`core.rs:2068`) are advisory against any process that can reach the socket. Owner-only methods (`grant`, `fence_resolve`, `petition_decide`, `revive`) do not check `caller` at all. This is for the MCP/identity reviewer.
- `tests/fixtures/mailbox/` appeared untracked in the worktree during this review (created about 22:23 by `tests/fixtures/make_fixtures.py`, not by this reviewer). Fixture generation writes into the source tree and is not in `.gitignore`.

## Overall impression

The core is carefully layered.
- **Strengths:**
  - Admission, essence meters shared down the ancestor chain, epitaphs committed in the same transaction as the run's end, and crash recovery that seals lost runs as `interrupted` are all well thought out.
  - Tests are numerous and pass quickly.
  - Clippy is clean.
- **Biggest risk: the effect-safety layer.** Both the simulation seam (`Io`) and the effect fence identify a write by something other than the canonical facts:
  - `Io` uses a config-less tool table.
  - The fence is keyed by `(summon id, step id, args)`, which is too coarse within a run and too fine across child runs.
  
  These are exactly the places where a mistake turns into a duplicated or unintended external write, and the tests cover them only with synthetic rows.
- **Second risk: revive and recast re-derive the request** instead of replaying the stored one, so model, limits and attribution drift.
- **Structure:** `core.rs` (2.4k lines) still mixes the storage schema, migrations, the RPC dispatcher, run lifecycle and fences. Pulling the run lifecycle (`make_run`/`complete`/revive/recast/fences) into its own module, with one ordered "start run" helper that cannot leak on error, would make findings 2, 6, 8 and 9 easier to fix and test.
