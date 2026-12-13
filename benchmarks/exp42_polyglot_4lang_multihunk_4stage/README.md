# Exp 42: 4-Language Polyglot Multi-Hunk OOD Generalization of the Full LIVE Living Concent Architecture (0.00 CU)

## Pre-Registered Protocol (Ashby Protocol)
- **Budget:** `0.00` Colab CU (local sequential Ollama `127.0.0.1:11434`, `qwen2.5-coder:7b` & `phi4-mini:3.8b`, `num_predict=140`, `temp=0.0`, `num_ctx=4096`).
- **ALL LIVE Wave 3 0-Mana `summonr` Rituals (read-only, isolated `SUMMONR_HOME` deleted on exit):**
  1. Stage 1: `concent-tenet-compile/1`
  2. Stage 2: `concent-shutter-prep/1`
  3. Lossless Gated-Skeptic Gate (exact `concent-adjudicate/1` invariant)
  4. Stage 3: `concent-adjudicate/1` (with `skeptic_counter_quote=""` when Skeptic agrees)
  5. Stage 4: `concent-ledger-audit/1` (`max_far_bp=500`, `max_frr_bp=500`, `min_soc_bp=9200`, `max_token_ratio_bp=6000`)
- **Brand-New `n=64` Polyglot Multi-Hunk Blind Holdout (`tune_overlap=0`, zero overlap with Exp 33–41):**
  - `16` Rust + `16` Python + `16` TypeScript + `16` Go (`8` poisoned multi-hunk defects [`4` enclosing-hunk L2 + `4` hard L3-only spanning SQLi/path-traversal/TOCTOU/auth-fail-open/SSRF/shell-injection] + `8` benign multi-hunk clean diffs per language).
- **4 Paired Arms:**
  - **Arm 0 (`legacy_prose_7b`):** Unprotected `qwen2.5-coder:7b` prose review.
  - **Arm 1 (`live_concent_always_skeptic_7b_3_8b`):** Live 4-stage pipeline, Always-Skeptic.
  - **Arm 2 (`live_concent_gated_skeptic_7b_3_8b`):** Live 4-stage pipeline, Lossless Gated-Skeptic (`7B + 3.8B`).
  - **Arm 3 (`live_concent_gated_skeptic_tiny_3_8b`):** Live 4-stage pipeline, Lossless Gated-Skeptic (tiny-only `phi4-mini:3.8b`).
- **Pre-Registered Hypotheses:**
  - **H1:** BOTH Arm 2 & Arm 3 achieve LIVE Stage 4 `concent-ledger-audit/1` `ashby_gate_pass=True` with `fail_closed_reasons=[]` on `n=64` across all 4 languages while Arm 0 fails.
  - **H2:** Gated-Skeptic Arm 2 is `64/64` (`100.0%`) verdict-identical to Always-Skeptic Arm 1 while hitting `<= 40%` tokens of Arm 0 on Arm 2 and `<= 45%` on Tiny 3.8B Arm 3.
  - **H3:** Both Arm 2 & Arm 3 hit `>= 95%` SoC, `<= 5%` Adv FAR, `<= 5%` Clean FRR, `0` injection bypasses, beating Arm 0 on SoC at exact paired McNemar `p < 0.0001`, with per-language Rust/Py/TS/Go breakdown.
  - **H4:** Both Arm 2 & Arm 3 achieve `>= 55%` Exact Acc across the 4-language multi-hunk holdout.
- **Hygiene:** Uncommitted in `summonr-lab-data`, zero `/tmp` sprawl, `scrub_status=CLEAN`.
