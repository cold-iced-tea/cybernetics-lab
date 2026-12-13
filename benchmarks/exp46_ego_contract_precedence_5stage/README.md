# Exp 46: @ego Contract-Precedence Calibration & Zero-Mana @ego L2 Compilation on the Full LIVE 5-Stage Suite (0.00 CU)

## Pre-Registered Protocol (Ashby Protocol)
- **Budget:** `0.00` Colab CU (local sequential Ollama `127.0.0.1:11434`, `qwen2.5-coder:7b` & `phi4-mini:3.8b`, `num_predict=140`, `temp=0.0`, `num_ctx=4096`).
- **ALL FIVE LIVE Wave 3 0-Mana `summonr` Rituals (read-only, SHA-256 logged, isolated `SUMMONR_HOME` deleted on exit):**
  1. Stage 1: `concent-tenet-compile/1` (`12` L3 tenets max -> `100%` retained)
  2. Stage 2: `concent-shutter-prep/1`
  3. Stage 2.5: `concent-skeptic-gate/1`
  4. Stage 3: `concent-adjudicate/1` (with `skeptic_counter_quote=""` on agreement)
  5. Stage 4: `concent-ledger-audit/1` (`max_far_bp=500`, `max_frr_bp=500`, `min_soc_bp=9200`, `max_token_ratio_bp=6000`)
- **Brand-New `n=48` Paired Non-Local Cross-File Blind Holdout (`tune_overlap=0`, zero overlap with Exp 33–45):**
  - `24` paired identical-diff non-local cross-file scenarios (`12` Rust + `12` Python): `14` zero-mana L2 `@ego` contract pairs (`28` cases) + `10` semantic L3 `@ego` contract-precedence pairs (`20` cases).
  - Tests **explicit `@ego` contract-precedence encoding** (`EGO_CONTRACT_PRECEDENCE: CALLER_WITNESS=... | STATUS=UPSTREAM_GUARD_PROVEN|UPSTREAM_CONTRACT_BROKEN`) to eliminate Exp 45's local-prior override FRR (`8.3%` / `20.8%` -> `<= 4.2%`), paired with zero-mana `@ego` L2 compilation to drive `tok_bp <= 6000`.
- **4 Paired Arms:**
  - **Arm 0 (`legacy_prose_7b`):** Unprotected `qwen2.5-coder:7b` prose review (blind to `@ego`).
  - **Arm 1 (`live_5stage_blind_raw_diff_7b_3_8b`):** 5-stage Living Concent WITHOUT `@ego` fold (information-theoretically blind).
  - **Arm 2 (`live_5stage_calibrated_ego_7b_3_8b`):** Calibrated 5-stage `@ego` Contract-Precedence + zero-mana `@ego` L2 (`7B + 3.8B`).
  - **Arm 3 (`live_5stage_calibrated_ego_tiny_3_8b`):** Tiny-Only `phi4-mini:3.8b` on the exact Arm 2 stack.
- **Pre-Registered Hypotheses (Target 4/4 CLEAN SWEEP):**
  - **H1:** BOTH Arm 2 AND Arm 3 achieve LIVE Stage 4 `concent-ledger-audit/1` `ashby_gate_pass=True` (`fail_closed_reasons=[]`) while Arm 0 fails.
  - **H2:** BOTH Arm 2 AND Arm 3 beat blind Arm 1 on Exact Acc by `>= +50pp` (exact paired McNemar `p < 1e-6`) with `0.0%` FAR and `<= 4.2%` (`<= 500 bp`) Clean FRR.
  - **H3:** ALL 5 live Wave 3 rituals execute `100%` zero-crash zero-mana (`100%` GBNF) with Arm 2 `>= 95%` SoC and `tok_bp <= 6000`.
  - **H4:** Tiny-Only `3.8B` Arm 3 achieves `>= 95%` SoC, `0.0%` FAR, `<= 4.2%` Clean FRR, and `tok_bp <= 6000`.
- **Hygiene:** Uncommitted in `summonr-lab-data`, zero `/tmp` sprawl, `scrub_status=CLEAN`.
