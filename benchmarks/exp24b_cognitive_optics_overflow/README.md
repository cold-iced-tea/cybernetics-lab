# EXP-24b: Long-Horizon Context-Overflow Cognitive Optics (`gaze`, `fold`, `shutter`, `imprint`, 10–15 Hops) (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution; queued after Priority 2 `bug_corpus` v1)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Cross-Family Relay:** Agent A (`qwen2.5-coder:7b`) -> Agent B (`phi4-mini:3.8b`)
- **Motivation:** Exp 24 showed that 3-hop tasks (~1,357 tokens) fit comfortably inside `num_ctx=4096`, creating a ceiling effect (`24/24` on Arm 0). Exp 24b tests the true **long-horizon 10–15 hop overflow regime** (`> 4,500–6,000` raw scroll tokens), where an append-only scroll exceeds `num_ctx=4096` and must apply realistic sliding-window tail truncation (evicting early dead ends and hops), whereas Cognitive Optics keeps all 12 hops bounded well inside `4K` via `shutter` (~10B dead-end seals) + `fold` (1-line hash-pinned creases) + single active `gaze` + compact `imprint` plate.

## 1. Pre-Registered Hypotheses

1. **H1 (Token Compression >= 60%):** Under 12-hop context-overflow pressure, **Arm 1 (`cognitive_optics_field`)** reduces total relay tokens by `>= 60%` (`>= 2.5x` compression) relative to **Arm 0 (`scroll_and_prose_overflow`)**.
2. **H2 (Dead-End Retention Under Overflow):** **Arm 1** significantly outperforms **Arm 0** on remembering early-hop ruled-out dead ends (`Hop 1` & `Hop 2` sealed via `!shutter`) and avoiding duplicate re-reads (exact two-sided paired McNemar `p < 0.05`).
3. **H3 (Cross-Family Handoff Fidelity & `exact_match`):** **Arm 1** significantly outperforms **Arm 0** on cross-family handoff fidelity (`qwen2.5-coder:7b` -> `phi4-mini:3.8b`) and `exact_match` across `n=24` grounded 12-hop Rust tasks (exact paired McNemar `p < 0.05`).
4. **H4 (`acc@5` Target Localization Gain or Parity):** **Arm 1** matches or exceeds **Arm 0** on `acc@5` target symbol localization across all `n=24` tasks (`6` each from `marain`, `scry`, `leyline`, `summonr`).

## 2. Pre-Registered Kill Criteria & Discipline

- **Read-Only Grounding:** All `24` 12-hop tasks are extracted read-only from real `.rs` files in `marain`, `scry`, `leyline`, and `summonr`.
- **Realistic Overflow Mechanics:** Arm 0's raw 12-hop monotonic scroll exceeds `4096` tokens (~`16,000+` chars) and undergoes standard tail-window truncation (`last 12,000 chars` kept before Ollama `num_ctx=4096`, mimicking real context-window eviction of early hops). Arm 1 fits all 12 hops losslessly in `< 1,200` tokens with zero eviction.
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home paths anywhere in `benchmarks/exp24b_cognitive_optics_overflow/`, `benchmarks/results/exp24b_cognitive_optics_overflow.json`, or `MANIFEST.jsonl`.

## 3. Outputs

- Runner: `benchmarks/exp24b_cognitive_optics_overflow/run_exp24b.py`
- Final receipt JSON: `benchmarks/results/exp24b_cognitive_optics_overflow.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 014
