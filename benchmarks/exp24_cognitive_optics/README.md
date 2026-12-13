# EXP-24: Cognitive Optics (`gaze`, `fold`, `shutter`, `imprint`) Cross-Family Handoff Relay (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Cross-Family Relay:** Agent A (`qwen2.5-coder:7b`) -> Agent B (`phi4-mini:3.8b`)
- **Architecture Target:** Cognitive Optics Foveated Semantic Field (`gaze`, `fold`, `shutter`, `imprint`) vs. monotonic append-only scroll + English prose handoff (`scroll_and_prose`).

## 1. Pre-Registered Hypotheses

1. **H1 (Token Compression):** `cognitive_optics_field` (**Arm 1**) reduces total relay prompt+completion tokens (Agent A + Agent B) by `>= 40%` (`>= 1.67x` compression) relative to `scroll_and_prose` (**Arm 0**).
2. **H2 (Elimination of Forgotten Dead Ends & Duplicate Reads):** Pinning dead ends with `shutter` (`!shutter <sym>#<hash6>`) inside the `imprint` plate significantly lowers forgotten dead ends and duplicate re-reads by Agent B (`phi4-mini:3.8b`) compared to English prose handoff (exact two-sided paired McNemar `p < 0.05`).
3. **H3 (Cross-Family Handoff Fidelity & `exact_match`):** **Arm 1 (`cognitive_optics_field`)** significantly improves cross-family handoff fidelity (preserving exact `file:symbol`, line span `L<start>-<end>`, and dead-end seal from `qwen2.5-coder:7b` to `phi4-mini:3.8b`) and `exact_match` over **Arm 0 (`scroll_and_prose`)** (exact paired McNemar `p < 0.05`).
4. **H4 (`acc@5` Target Localization Parity or Gain):** **Arm 1** matches or exceeds **Arm 0** on `acc@5` target symbol localization across all `n=24` grounded Rust tasks (`6` each from `marain`, `scry`, `leyline`, `summonr`).

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Read-Only Grounding:** All `24` tasks are extracted deterministically and read-only from real `.rs` files in `marain`, `scry`, `leyline`, and `summonr` (`6` per repo).
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner personal names, emails, or local home-directory paths anywhere in `benchmarks/exp24_cognitive_optics/`, `benchmarks/results/exp24_cognitive_optics.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Matrix (`n = 24` Grounded Rust Tasks × `2` Arms × `2` Agents = `96` Live Calls)

- **Arm 0 (`scroll_and_prose`):** Monotonic append-only context scroll (full Hop 1 dead-end + Hop 2 bridge + Hop 3 focal target) -> Agent A (`qwen2.5-coder:7b`) emits English prose summary -> Agent B (`phi4-mini:3.8b`) localizes target, exact span, ruled-out dead end, and decides `next_read`.
- **Arm 1 (`cognitive_optics_field`):** Fixed-budget foveated field (`gaze` full focal target + `fold` hash-pinned structural crease of Hop 2 + `shutter` pinned dead-end seal of Hop 1) -> Agent A (`qwen2.5-coder:7b`) emits zero-prose Marain `imprint` plate -> Agent B (`phi4-mini:3.8b`) answers the exact same schema.

## 4. Outputs

- Runner: `benchmarks/exp24_cognitive_optics/run_exp24.py`
- Final receipt JSON: `benchmarks/results/exp24_cognitive_optics.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
