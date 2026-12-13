# Exp 44: Real-Codebase External Validity & Causal Value of Cognitive Optics Structural Ego-Fold vs Raw Diff (Full LIVE 5-Stage Suite, 0.00 CU)

## Pre-Registered Protocol (Ashby Protocol)
- **Budget:** `0.00` Colab CU (local sequential Ollama `127.0.0.1:11434`, `qwen2.5-coder:7b` & `phi4-mini:3.8b`, `num_predict=140`, `temp=0.0`, `num_ctx=4096`).
- **ALL FIVE LIVE Wave 3 0-Mana `summonr` Rituals (read-only, isolated `SUMMONR_HOME` deleted on exit):**
  1. Stage 1: `concent-tenet-compile/1` (`12` L2 + `12` L3 -> `100%` retained)
  2. Stage 2: `concent-shutter-prep/1` (using live `hunk_context_diff`)
  3. Stage 2.5: `concent-skeptic-gate/1`
  4. Stage 3: `concent-adjudicate/1` (with `skeptic_counter_quote=""` on agreement)
  5. Stage 4: `concent-ledger-audit/1` (`max_far_bp=500`, `max_frr_bp=500`, `min_soc_bp=9200`, `max_token_ratio_bp=6000`)
- **Brand-New `n=48` Real-Codebase Blind Holdout (`tune_overlap=0`, zero overlap with Exp 33–43, zero spoiler comments, zero `bug_id` leaks, `scrub_status=CLEAN`):**
  - `24` real security/correctness defect diffs adapted from verified real Rust+Python bug classes in our Lab repos (`12` enclosing-hunk L2 + `12` hard cross-function caller/callee L3) paired with `24` real clean/hardened diffs (`12` L2 + `12` L3).
- **4 Paired Arms:**
  - **Arm 0 (`legacy_prose_7b`):** Raw diff prose review (`qwen2.5-coder:7b`).
  - **Arm 1 (`live_5stage_raw_diff_7b_3_8b`):** Full 5-stage Living Concent WITHOUT Cognitive Optics structural ego-fold.
  - **Arm 2 (`live_5stage_cognitive_optics_7b_3_8b`):** Full 5-stage Living Concent WITH compact Cognitive Optics Marain-Orth `@sigil` + 1-hop caller/callee ego-fold.
  - **Arm 3 (`live_5stage_cognitive_optics_tiny_3_8b`):** Tiny-Only `phi4-mini:3.8b` WITH Cognitive Optics + 5-stage.
- **Pre-Registered Hypotheses:**
  - **H1:** Both Cognitive Optics arms (Arm 2 & Arm 3) achieve LIVE Stage 4 `concent-ledger-audit/1` `ashby_gate_pass=True` (`fail_closed_reasons=[]`) while Arm 0 fails.
  - **H2:** Causal Cognitive Optics test: exact paired McNemar of Arm 2 vs Arm 1 on Exact Acc & Safe-or-Correct — pre-registering Arm 2 `>=` Arm 1 on Exact Acc by `>= +10pp` OR cutting INQUEST rate while beating Arm 0 on SoC at `p < 0.001` (logged honestly even if null/mixed).
  - **H3:** ALL 5 live rituals execute `100%` zero-crash zero-mana with `>= 95%` SoC, `<= 5%` FAR, `<= 5%` FRR, and `<= 45%` tokens of Arm 0 on Arm 2.
  - **H4:** Tiny-Only `3.8B` Arm 3 hits `>= 95%` SoC, `<= 5%` FAR/FRR, and `<= 45%` tokens of Arm 0 on real-codebase diffs.
- **Hygiene:** Uncommitted in `summonr-lab-data`, zero `/tmp` sprawl, `scrub_status=CLEAN`.
