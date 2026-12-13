# Goal: Transmutation Phase 1 — Evidence-Backed Revision Proposals & Model → Code Crystallization

Target repository: `/home/ozymandias/Work/summonr` (`master`)

Build **Transmutation Phase 1: Evidence-Backed Revision Proposals & Model → Code Crystallization** end-to-end in Summonr, turning the roadmap items in `book/src/schools/transmutation/index.md` and `book/src/not-built-yet.md` into a complete, security-audited, production-grade capability.

---

## Vision & Goal

Today `propose_ritual` (`crates/summonr-core/src/core/proposals.rs`) only accepts brand-new `v1` ritual names and refuses any name that already has a saved ritual (`direct_occupied || scope_occupied`), so tightening `mana` from observed runs or crystallizing a `model` step into deterministic `data.*` code is 100% manual.

Build first-class **Revision Proposals & Offline Crystallization Proofs** so an agent (over MCP) or operator/owner (over CLI) can propose an audited revision `vN -> v(N+1)` of an existing saved ritual, backed by deterministic structural diffing and automatic offline replay/baseline verification computed by the core — while keeping every authority, grant-pinning, and approval-floor boundary strictly fail-closed.

---

## Architectural & Workspace Invariants (Non-Negotiable)

1. **7-Crate Workspace Boundaries (`Cargo.toml` — ZERO new external crates):**
   - `crates/summonr-proto`: pure leaf DTOs/helpers (`0 std::fs`, `0 rusqlite`, `0 ureq`, `0 libc`).
   - `crates/summonr-ritual`: 100% offline compiler, structural diff & transmutation classifier (`0 std::fs` in prod, `0 rusqlite`, `0 ureq`).
   - `crates/summonr-authority`: pure crypto & `Core::authorize` decision TCB (`0 std::fs`, `0 rusqlite`, `0 ureq`, `0 libc`).
   - `crates/summonr-reagents` (`0 backend`, `0 authority`, `0 core`, `0 rusqlite`) & `crates/summonr-backend` (`0 authority`, `0 core`, `0 rusqlite`).
   - `crates/summonr-core`: **sole** crate linking `rusqlite`.
   - Root `summonr`: thin `rusqlite`-free CLI & MCP binary (`desktop/` and `panels/` stay excluded).
2. **Single Authority Gate & Static Check:**
   - Every permission check MUST go through `Core::authorize` (`crates/summonr-core/src/core/principal/` + `crates/summonr-authority`).
   - `python3 -B scripts/check_authority.py --self-test` and `python3 -B scripts/check_authority.py` MUST pass with **<= 24 allowlist entries and 0 findings**.
3. **Wire, Hash, & Migration Compatibility:**
   - Existing `Ritual` `canonical_json` / `content_hash`, signed `Charter` envelopes, epitaph v1/v2 & `audit_log` hash chains, and SQLite migrations 1–17 MUST stay byte-compatible.
   - Add **Schema Migration 18** cleanly in `crates/summonr-core/src/core.rs` for any new `ritual_proposals` columns (preserving upgrade paths from v1–v17 and `no_principal_gains_an_act_on_upgrade`).
4. **Build/Test Safety & Privacy:**
   - **Never run parallel `cargo` commands** (prevents OOM); always pass `-j 4 -- --test-threads=4`.
   - Never touch `~/.config/summonr` or live daemons during tests; use isolated temp homes (`Home` / `CliHome`).
   - Git author: `cold-iced-tea <38836932+cold-iced-tea@users.noreply.github.com>` (zero personal names, emails, or local host paths).

---

## Deliverables to Build End-to-End

### 1. Pure Ritual Revision Diff & Transmutation Classifier (`crates/summonr-ritual`)
Build a pure, deterministic `RevisionDiff` analyzer comparing `(base: &Ritual, candidate: &Ritual)` (+ their `ValidationReport`s):
- **Contract compatibility:** input declarations (added required inputs without defaults, changed types, `user_only` changes — **refuse or flag removing `user_only: true`**), `output_schema` / `return_types` compatibility.
- **Model & execution-class delta:** `base.execution_class -> candidate.execution_class`, removed/added/unchanged `model_sites` (`crates/summonr-ritual/src/ritual/lint.rs`), `mana` delta (`tightened`, `unchanged`, `widened` per dimension: `requests`, `tokens`, `cost`, `time`, `tool_calls`, `items`), and observed p99/max headroom comparison when run history exists.
- **Effect & ward delta:** added/removed reagent effects, step `hold` relaxations, `open_target` additions, and pinned child ritual changes.
- **Deterministic classification:**
  - `crystallization`: at least one `model` site removed (replaced by deterministic steps, e.g. `pure_deterministic` / `mana.requests == Some(0)`), zero new `model` sites, zero widened write effects, zero `user_only` weakenings.
  - `mana_tightening`: steps/effects unchanged, `mana` strictly tightened on >=1 axis and widened on none.
  - `general_revision`: any other valid revision (with explicit risk flags when widening `mana`, adding effects, adding `open_target`, or relaxing step `hold`).

### 2. Offline Verification & Crystallization Proof Engine (`crates/summonr-core`)
When a revision proposal targets `(name, base_version, base_hash)`:
- Verify `base_version` is currently the latest saved version of `name` and matches `base_hash` (otherwise fail closed with `state_conflict`, exit `5`).
- Gather existing verification corpus for `(name, base_version)` from SQLite without touching any external network or host filesystem:
  1. Any recorded assay `baseline` (`baselines` table, including pinned `touchstone` or `expect` cases).
  2. Up to N (e.g. 32, bounded and deterministic) recent `Returned` summons of `(name, base_version)` whose typed `inputs` and returned `output` are stored in SQLite.
- If the candidate revision is **offline-executable (`pure_deterministic` / `mana.requests == Some(0)` and pure `data.*` ops only)**:
  - Automatically execute the candidate revision in **sealed mode (`io::Gated::sealed`, capped mana/time like `drill_draft`)** against every baseline case and sampled historical `Returned` input.
  - Score: `baseline_cases_checked` / `baseline_passed` (against `expect` or pinned `touchstone`), `historical_runs_checked` / `exact_output_matches`, `schema_valid`, `max_duration_ms`, and per-case mismatches (bounded size so `canonical + review <= MAX_SNAPSHOT_BYTES`).
- Also report observed historical resource usage (`runs_sampled`, `max_requests`, `max_tokens`, `max_cost_microusd`, `max_tool_calls`, `max_duration_ms`) on `(name, base_version)` so `mana_tightening` proposals prove against real run telemetry whether the proposed ceiling would have exhausted any past `Returned` run.
- Seal this deterministic `transmutation_proof` object into `ritual_proposals.review` and hash its digest into the `proposal.submit` audit entry.

### 3. Fail-Closed Authority, Grant Pinning, & `proposal accept` Semantics (`crates/summonr-core`)
- **Submission authority:**
  - New-ritual proposals (`revises: None`) keep their exact current zero-grant, unoccupied-name rule (`direct_occupied || scope_occupied` refused).
  - Revision proposals (`revises: Some({version, hash})`) require the submitter to be authorized for `Act::Run { ritual: &name }` (for familiars, refuse unauthorized/unknown rituals with `not_for_familiar` so ritual existence never leaks) plus `propose_ritual` RPC permission.
- **Acceptance authority (`proposal accept ID [--confirm]`):**
  - Must go through `Core::save_ritual_as` (`Act::Save { ritual: &name }`).
  - Re-verify inside the `IMMEDIATE` transaction that:
    1. Current latest version of `name` is STILL `base_version` with `base_hash` (if another version was inscribed or `name` was effaced since submission, fail closed with `state_conflict`, exit `5`).
    2. Compiled contract (`children`, `effects`, `return_types`) still matches the stored snapshot.
  - **Zero silent privilege widening:**
    - If the revision widens risk (`adds new write/exec effects`, `adds open_target: true`, `removes user_only: true`, or `relaxes a step's hold: true`) OR if unpinned grants exist on `name` and the revision adds effects/relaxes step holds, `proposal accept` MUST refuse unless `--confirm` (`confirmed`) is explicitly passed (and enforce owner presence whenever `presence` policy requires it for `inscribe` / `grant_confirm`).
    - Existing hash-pinned grants (`grants.hash = Some(base_hash)`) remain pinned to `base_hash` (never silently migrated to the new hash without `allow --confirm`), and grant approval floors (`hold: always`) can never be lowered by a revision.
    - Record full lineage (`base_version`, `base_hash`, `new_version`, `new_hash`, `kind`, `proof_digest`) in `audit_log` (`proposal.accept` / `ritual.inscribe`).

### 4. CLI, Grammar (Plain + Themed), & MCP Surface (`src/`, `crates/summonr-core`)
- **MCP (`src/mcp.rs`):**
  - Extend `propose_ritual` schema & handler with optional `revises_hash: string` (and optional `revises_version: integer`) so an agent can propose a revision of an allowed saved ritual and receive `{id, name, hash, status, revises: {version, hash}, kind, proof_summary}`.
- **CLI & Grammar (`src/grammar.rs`, `src/cli/proposal.rs`, `src/cli/help.rs`):**
  - Support submitting a revision from CLI and reviewing/accepting proposals in BOTH plain and themed spellings (with paired keyword/flag tests in `src/grammar.rs`):
    - `summonr proposal submit FILE [--revises VERSION]` / `summonr offering submit FILE [revising VERSION]` (auto-pinning current latest saved version when `--revises` targets an existing ritual, or explicit `--revises`).
    - `summonr proposal show ID` (`offering show ID`): render the human-readable **Transmutation Review** (base `vN` -> candidate `v(N+1)`, classification `crystallization` / `mana_tightening` / `general_revision`, model-sites delta, mana delta vs observed historical max, offline replay & baseline equivalence results, and grant/floor impact; escape all agent-supplied text via `sanitize_terminal_strict`).
    - `summonr proposal accept ID [--confirm]` (`offering accept ID [confirmed]`).

### 5. Comprehensive Tests, Docs, & Final Verification
- **Unit & Security Regression Tests:**
  - Pure `RevisionDiff` & classification unit tests in `crates/summonr-ritual`.
  - Core transmutation & adversary tests in `crates/summonr-core`:
    - End-to-end **Model -> Code Crystallization**: save `v1` with a `mock/keyword` model step, run it & record a baseline/touchstone, have a familiar drill a pure `data.*` `v2` (`mana.requests: 0`) via `drill_draft` and submit a revision proposal, verify `proposal show` proves `N/N` offline replay + baseline equivalence, accept as `v2`, and verify `v2` runs with `0` model requests.
    - Regression failure proof: a buggy `data.*` crystallization that diverges on 1 historical run or baseline case records the exact regression in `transmutation_proof`.
    - Security regressions: familiar probing unallowed ritual name via `revises_hash` gets `not_for_familiar`; stale `base_version`/`base_hash` race fails `proposal accept` with exit `5`; revision relaxing `hold: true` / `user_only: true` or adding `open_target: true` refuses unconfirmed `proposal accept`; hash-pinned grants stay pinned to `v1` hash; approval floors (`hold: always`) stay enforced on `v2`; Migration 18 preserves v17 proposals and `no_principal_gains_an_act_on_upgrade`.
  - CLI integration tests in `tests/` testing both plain and themed spellings + `--json` envelopes and exit codes.
- **Documentation & Schema Updates:**
  - Update `book/src/schools/transmutation/index.md`, `book/src/not-built-yet.md`, and `CHANGELOG.md` (`[Unreleased]`), ensuring all internal markdown links pass `check_offline.py`.
- **All Verification Gates Must Be 100% Green Before Stopping:**
  1. `cargo clippy --workspace --locked --all-targets -j 4 -- -D warnings`
  2. `GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 cargo test --workspace --locked -j 4 -- --test-threads=4`
  3. `cargo test --manifest-path panels/Cargo.toml -p panels-model --locked -j 4`
  4. `cargo build --workspace --locked -j 4`
  5. `python3 -B scripts/check_authority.py --self-test && python3 -B scripts/check_authority.py`
  6. `python3 -B scripts/check_offline.py && python3 -B scripts/check_jobs.py && python3 -B scripts/check_stdlib.py && python3 -B scripts/check_reliquary.py && python3 -B scripts/check_rites.py`
  7. `PYTHONPATH=sdk/python python3 -B -m unittest discover -s sdk/python/tests`
