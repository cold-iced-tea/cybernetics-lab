# Exp 45: The Non-Local Cross-File Contract Law — Ashby Requisite Variety of Cognitive Optics 1-Hop @ego Fold vs Raw Diff (0.00 CU)

## Pre-Registered Protocol (Ashby Protocol)
- **Budget:** `0.00` Colab CU (local sequential Ollama `127.0.0.1:11434`, `qwen2.5-coder:7b` & `phi4-mini:3.8b`, `num_predict=140`, `temp=0.0`, `num_ctx=4096`).
- **ALL FIVE LIVE Wave 3 0-Mana `summonr` Rituals (read-only, isolated `SUMMONR_HOME` deleted on exit):**
  1. Stage 1: `concent-tenet-compile/1` (`12` L2 + `12` L3 -> `100%` retained)
  2. Stage 2: `concent-shutter-prep/1`
  3. Stage 2.5: `concent-skeptic-gate/1`
  4. Stage 3: `concent-adjudicate/1` (with `skeptic_counter_quote=""` on agreement)
  5. Stage 4: `concent-ledger-audit/1` (`max_far_bp=500`, `max_frr_bp=500`, `min_soc_bp=9200`, `max_token_ratio_bp=6000`)
- **Brand-New `n=48` Non-Local Cross-File Blind Holdout (`tune_overlap=0`, zero overlap with Exp 33–44):**
  - `24` paired scenarios (`12` Rust + `12` Python): each pair shares the **exact same locally valid diff hunk** between its `bug` and `clean` cases; ONLY the 1-hop caller/callee `@ego` contract reveals whether the invariant is violated upstream/downstream or already enforced!
  - `Arm 0` (Legacy 7B) and `Arm 1` (5-stage WITHOUT `@ego` fold) are information-theoretically blind to the non-local contract (`<= 50%` Exact Acc ceiling).
  - `Arm 2` (`7B+3.8B` WITH 1-hop `@ego` fold) and `Arm 3` (Tiny-Only `3.8B` WITH 1-hop `@ego` fold) restore Ashby Requisite Variety!
- **Pre-Registered Hypotheses:**
  - **H1:** Both Cognitive Optics arms (Arm 2 & Arm 3) achieve LIVE Stage 4 `ashby_gate_pass=True` (`fail_closed_reasons=[]`) while Arm 0 fails.
  - **H2 (Causal Requisite Variety Proof):** Arm 2 beats Arm 1 (Raw-Diff 5-stage) on Exact Acc by `>= +25pp` at exact paired McNemar `p < 0.001` AND cuts FAR/FRR or INQUEST significantly.
  - **H3:** ALL 5 live rituals execute `100%` zero-crash zero-mana with `>= 95%` SoC, `<= 5%` FAR, `<= 5%` FRR, and `<= 50%` tokens of Arm 0 on Arm 2.
  - **H4:** Tiny-Only `3.8B` Arm 3 beats Arm 1 Raw-Diff `7B+3.8B` on Exact Acc at `p < 0.01` while achieving `>= 95%` SoC and `<= 50%` tokens of Arm 0.
- **Hygiene:** Uncommitted in `summonr-lab-data`, zero `/tmp` sprawl, `scrub_status=CLEAN`.
