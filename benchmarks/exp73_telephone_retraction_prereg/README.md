# Exp 73 — Seven-Arm Multi-Hop Telephone & Retraction Preregistration

> **STATUS: DRAFT PREREGISTRATION — NOT EXECUTED, $0 SPENT (`0.00` Colab CU, `$0.00` API)**

## 1. Scientific Motivation

Single-hop writing diagnostics (Exp 71 / Exp 71b) test whether a model can emit a valid Marain frame once, but real multi-agent protocols face **multi-hop relay drift** ("telephone game") and **mid-chain retractions/invalidations**. Crucially, comparing Marain directly to prose or generic JSON conflates two distinct questions:
1. **Ontology gain:** Does explicitly representing epistemic provenance, speech acts, durability, taint, and retraction markers improve fidelity regardless of wire syntax?
2. **Surface notation gain:** Given the exact same semantic IR, does Marain's wire syntax (lexical or A6) outperform JSON encoding the complete Marain semantic IR?

Exp 73 cleanly isolates both effects across 7 arms while explicitly separating model-mediated hops from deterministic forwarding.

## 2. Seven Arms

| Arm | Representation | Forwarding Mode | Isolates |
|---|---|---|---|
| **A** | Ordinary prose | Model-mediated (4 hops) | Unstructured natural-language baseline |
| **B** | Structured controlled English | Model-mediated (4 hops) | Templated English baseline |
| **C** | Compact JSON | Model-mediated (4 hops) | Generic structured JSON without Marain epistemic ontology |
| **D** | **JSON encoding complete Marain semantic IR** | Model-mediated (4 hops) | **Ontology gain (`D vs C`)**, holding JSON surface constant |
| **E** | **Marain lexical** | Model-mediated (4 hops) | **Surface notation gain (`E vs D`)** with lexical provenance tags |
| **F** | **Marain A6** | Model-mediated (4 hops) | **Surface notation gain (`F vs D`)** with sigil-ring syntax |
| **G** | **Deterministic codec control** | **Deterministic forwarding** | Zero-LLM lossless forwarding & retraction ceiling (`$0.00`) |

## 3. Multi-Hop Telephone & Mid-Chain Retraction Protocol

- **48 fresh unseen chains** (`n_eff=48`, `holdout_overlap=0` vs Entries 071, 072, Exp 72, and all `tune`/`holdout` splits).
- **Matched semantic information:** Every chain is generated from one canonical IR + retraction delta and rendered losslessly into all 7 arms (Arms D, E, F, G verified 1-to-1 isomorphic before execution).
- **4-hop lifecycle:**
  - **Hop 1:** Initial encoding/relay from canonical source state.
  - **Hop 2:** Model-mediated relay under distractor context (pure telephone drift).
  - **Hop 3 (Retraction injection):** Mid-chain retraction/invalidation update (retracting a heuristic caller edge, emitting `!stale` / `@quarantined`, or downgrading `ASSERT -> PETITION` / `exact -> heuristic`).
  - **Hop 4:** Downstream post-retraction relay (tests persistence of retraction without zombie-fact resurrection or over-retraction).
- **Independent gold evaluation:** NEVER self-scored by an arm's own notation. Every hop (`h=1..4`) is scored against the independent canonical gold IR + retraction state (strict AST & order-insensitive multiplicity-preserving semantic equality for D/E/F/G; independent deterministic schema/slot extraction + blind canonical IR checklist for A/B/C).

## 4. Preregistered Directional Error Matrix (`Inflation` / `Erosion` / `Substitution`)

Extends Exp 71b's supplementary error decomposition with retraction-specific transitions, reporting BOTH **overlapping diagnostic labels** and **mutually exclusive primary failure classification** (`Inflation > Erosion > Substitution`, summing to 100% of failed hops alongside `clean_pass` and `unevaluable`):

- **Inflation:** `heuristic -> exact` provenance upgrade, **zombie-fact persistence/resurrection after retraction**, `PETITION -> ASSERT` strengthening, fabricated wager/durability/counts/edges.
- **Erosion:** `exact -> heuristic/unknown` downgrade, **over-retraction of un-retracted valid facts**, dropped edges/markers/taint/quarantine counts.
- **Substitution:** **retraction applied to wrong target**, `ASSERT -> PETITION` swap, `role=source` speaker/role attribution copying, observation-vs-report time swap, historical-vs-current authorization swap, simulated-vs-historical event swap, task/root/target/dir/kind/unit swap.

## 5. Statistical Plan & Power

- **Binary outcomes** (hop-4 full-frame fidelity, retraction propagation accuracy, per-category drift): exact two-sided paired **McNemar** tests across the 48 matched chains.
- **Continuous outcomes** (per-chain hop-decay slopes, 4-hop cumulative integrity score): two-sided paired **Wilcoxon signed-rank** tests.
- **Multiplicity:** Benjamini-Hochberg (BH) FDR at `alpha=0.05` across 10 pre-registered primary contrasts (`D vs C` ontology gain, `E vs D` / `F vs D` notation gain, `E vs F` lexical vs A6, `D/E/F vs A/B`, hop-decay slopes, and best model arm vs `G`).
- **Power (`n=48` chains):** ~87% power at `alpha=0.05` (~69% under BH) for binary `p10=0.25 vs p01=0.02`; ~86% power at `alpha=0.05` (~70% under BH) for paired Wilcoxon slope effect `d=0.45`.

## 6. Honest Compute & Cost Projections (Before Spend Request)

| Stage | Model | Hardware | Calls | Est. Wall Time | Est. Colab CU | Hard Cap | Est. USD ($0.10/CU) |
|---|---|---|---:|---:|---:|---:|---:|
| Arm G (Deterministic) | None | Local CPU | 192 | < 2 sec | 0.00 CU | 0.00 CU | $0.00 |
| Stage 1 (7B, Arms A–F) | `qwen2.5-coder:7b` | Colab L4 (~2.5 CU/hr) | 1,152 | ~3.8 hr | ~9.5 CU | 12.0 CU | ~$0.95 |
| Stage 2 (32B, gated) | `qwen2.5-coder:32b` | **Colab A100 40GB+** (~12–15 CU/hr; L4 unusable per Exp 71b) | 1,152 | ~2.4 hr | ~32.0 CU | 40.0 CU | ~$3.20 |

- **Current spend:** `0.00 CU` / `$0.00`. Draft only — do not execute until finalized, clean-slice verified, and explicitly approved.
