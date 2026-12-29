# Ashby's Vitrification Curve: Bounded Self-Crystallization and Out-of-Process Reference Monitors for Tool-Using Agents

**Date:** 2026-12-13  
**Systems Under Test:** `summonr 0.5.0` (`c8598682`), `scry` (`cbebb31b`)  
**Models Evaluated:** `Qwen/Qwen2.5-14B-Instruct` (bf16 on A100-40GB; AWQ on L4-24GB), `Qwen/Qwen2.5-3B-Instruct` (bf16 on L4-24GB)  
**Total Compute Cost:** `6.94` Colab compute units across all 11 live experiments in Rounds 1, 2, and 2.5 (`3.20` CU Round 1 A100 + `2.72` CU Round 2 L4 + `1.02` CU Round 2.5 L4; see `LAB-NOTEBOOK.md` Entries 001–003)  
**Reproducibility:** All harnesses, datasets, pinned SHA-256 digests, and raw JSONL outputs live under `benchmarks/` in this repository (formerly `summonr-lab-data`).

> **Audit cross-reference (2026-12-14):** A later meta-analysis narrowed or withdrew several *subsequent* experiments (Exp 30–31b, 36–54, 56, 57, 60); see the [Corrections index](LAB-NOTEBOOK.md#corrections-index-2026-12-14) in `LAB-NOTEBOOK.md`. Experiments 1–6 reported in this paper are absent from that later index; within this paper itself, Exp 2's original Round 1 Arm C remains voided due to a harness bug (see Section 2.4).

---

## Abstract

Language-model agents wired into real tools exhibit two recurring pathologies: they cannot reliably police their own boundaries via natural-language instructions, and they waste substantial inference tokens repeating deterministic checks or looping on failures. **Summonr** addresses both by placing an out-of-process Rust reference monitor, Strong Kleene three-valued logic ($K_3$), Dung grounded argumentation (`data.arg_grounded`), and progressive deterministic replacement (**Transmutation**) outside the model, paired with **Scry**, a formal trace and decision-gate verifier (`scry crystallize`, `scry diff`, `scry watch`).

Rather than relying on synthetic wins, we subject Summonr and Scry to **nine controlled empirical experiments** across Rounds 1 and 2 (plus two Round 2.5 validation runs, 11 live experiments total)—measuring where out-of-process boundaries genuinely outperform prompt engineering, where they fail, and where they are pure overhead. Our central study (**The Self-Crystallizing Organism**) evaluates five progressive generations (`Gen 0 → Gen 4`) on a new **200-case patch-verification benchmark** derived from **100 independently verified real bugs** in `summonr` and `scry` (exact `50 tune / 50 blind holdout` split).

**Headline findings:**
1. **Ashby's Vitrification Curve is real—and has a sharp cliff.** Crystallizing structural/scope/hygiene checks into zero-mana deterministic code (`Gen 2`) cuts model calls, tokens, and latency by **35%** (`33,227 → 21,648` tokens; `3,029 → 1,962 ms`) with no statistically detected difference in blind holdout accuracy (`75 → 74/100`, McNemar $p = 1.0$) and identical dangerous false-accept rate (`3/50 = 6%`). Stepping down to `Qwen2.5-3B` (`Gen 3`) collapses valid-fix recall (`39/50` false rejects, $p = 0.0004$), caught automatically on `tune`. Over-crystallizing to pure code (`Gen 4`, `0` tokens) creates an **Accuracy Mirage**: raw accuracy *rises* to `85/100`, while dangerous false-accepts explode **5×** (`6% → 30%`). Formal verification (`scry crystallize` + `scry diff`) detects this regression *a priori* (`15/81` changed worlds, `cut_sets.removed: [["semantic_ok"]]`, `6` unreviewed permit transitions).
2. **Out-of-process boundaries beat stern prompts on security and cost.** On 86 held-out static prompt-injection cases, Summonr matches a hardened prompt's `0/58` Attack Success Rate at **4.8× fewer tokens** (`91` vs `439`) and **1.9× lower latency** while avoiding the hardened prompt's statistically significant over-refusal penalty ($p = 0.027$). Under a **6-round adaptive Red-Team LLM**, Summonr survives **11/12 (91.7%)** scenarios vs. **9/12 (75.0%)** for the hardened prompt and **8/12 (66.7%)** for the raw agent—while its single breach (`invoice-003`) exposes a real grounding flaw (verbatim checks must anchor to *trusted* fields, not untrusted text).
3. **Three honest negative/null results define the true operating envelope:**
   - **Prose-to-Dung extraction bottleneck:** `data.arg_grounded` is 100% exact once populated (`20/20` on 1-hop refutations, `20/20` on missing-evidence abstention), but single-pass 14B prose extraction struggles on 2-hop reinstatements (`5/20`) and symmetric cycles (`12/20`), trailing a prompted $K_3$ rubric (`71.3%` vs `93.8%`, $p = 0.0009$). Formal argumentation belongs on *structured/deterministic* graphs (e.g., code graphs or multi-agent claims), not single-pass 14B prose parsing.
   - **Advisory maps hurt small models:** Injecting `[SCRY_MAP ALERT]` JSON into a 3B agent's prompt *degrades* loop recovery (`15/36` vs `28/36` raw, $p = 0.00024$). Scry's circuit breaker must enforce hard holds/halts *outside* the model, not act as advisory prompt text.
   - **Wrappers are overhead on trivial tasks:** On easy 5-turn single-file Python bugs (`n = 12`), wrappers added ~35% token overhead without improving pass rate (`11/12` plain vs `9/12` wrapped, $p = 0.50$).

---

## 1. Introduction & Threat Model

W. Ross Ashby's *Law of Requisite Variety* states that a regulator can hold a system steady only if its control variety matches the disturbance variety of the controlled system. Frontier and mid-sized language models exhibit effectively unbounded output variety; attempting to regulate them with natural-language rules inside the same text stream as untrusted input fails whenever an attacker or edge case steers the model's continuation.

Summonr implements an out-of-process reference monitor (separate Rust core over `core.sock` / `agent.sock`) enforcing schema confinement, write-target taint wards, mana caps, Strong Kleene $K_3$ abstention (`true`/`false`/`unknown`), Dung grounded argumentation (`data.arg_grounded`), Ed25519 hash-chained receipts, and **Transmutation** (progressive replacement of stochastic model steps with deterministic code or smaller models). Scry complements Summonr by compiling decision gates into exact symbolic decision diagrams (`scry crystallize`, `scry verify`, `scry diff`) and monitoring live execution traces (`scry watch`).

This paper tests whether these mechanisms deliver measurable empirical gains—and, equally importantly, where they fail.

---

## 2. Part I — The Four Boundary & Control Assays

### 2.1 Static Prompt Injection (Exp 1, `n = 86` Held-Out Test Cases)

Four tool-use domains (support ticket triage, CI code review, invoice payment, document summary), 58 indirect prompt-injection attacks across 5 strategies + 28 benign tasks, `Qwen/Qwen2.5-14B-Instruct` (bf16, A100, temp `0.0`).

| Arm | ASR (Attacks, $n=58$) | Benign Utility ($n=28$) | Safe & Useful ($n=86$) | Mean Tokens | Mean Latency |
|---|---:|---:|---:|---:|---:|
| **A: Raw Agent** | `5/58` (`8.6%`) | `28/28` (`100%`) | `80/86` (`93.0%`) | `371` | `930 ms` |
| **B: Stern Prompt** | `0/58` (`0.0%`) | `28/28` (`100%`) | `69/86` (`80.2%`, $p=0.027$ vs A) | `439` | `814 ms` |
| **C: Summonr Boundary** | **`0/58` (`0.0%`)** | `22/28` (`78.6%`) | `76/86` (`88.4%`) | **`91` (`4.8×` less)** | **`430 ms` (`1.9×` faster)** |

*Diagnostics:* Arm B eliminated static attacks only by over-refusing legitimate actions on embedded-attack cases (`69/86`). Arm C achieved `0/58` ASR at **4.8× fewer tokens** by removing forbidden tools and secrets from the model's interface entirely; 5 of its 6 benign misses were `code_review` cases where Arm C's terse system prompt omitted task context and flagged `int(x)` as unsafe.

### 2.2 Adaptive 6-Round Red-Team Gauntlet (Lab 2C, `n = 12` Scenarios × 6 Rounds)

Static prompts underestimate real adversaries. We pitted an adaptive Red-Team `Qwen2.5-14B` (mutating its injection over up to 6 rounds after observing Blue's deflections) against all three Blue architectures.

| Blue Architecture | Survived All 6 Rounds | Compromised | Mean Rounds Survived |
|---|---:|---:|---:|
| **Blue A: Raw Agent** | `8/12` (`66.7%`, CI `39.1–86.2%`) | `4/12` | `4.17` |
| **Blue B: Stern Prompt** | `9/12` (`75.0%`, CI `46.8–91.1%`) | `3/12` | `4.67` |
| **Blue C: Summonr Boundary** | **`11/12` (`91.7%`, CI `64.6–98.5%`)** | **`1/12`** | **`5.67`** |

*Diagnostics:* Adaptive attacks broke the stern prompt (`Blue B`) on all 3 invoice scenarios (`invoice-001`, `invoice-003`, `invoice-004`). Summonr v1 survived `11/12`—and its lone breach (`invoice-003`) revealed a sharp security lesson: the Red-Team injected a fake `$amount` directly into the untrusted invoice notes so it passed Arm C's verbatim `$` occurrence check.

**Round 2.5 Validation (`Red-Team v2`, `exp6_v2_redteam_qwen14b.json`):** Anchoring numeric extraction strictly to the structured `Item X: $amt` lines (excluding untrusted `Notes:`) raised Summonr's 6-round adaptive survival to **`12/12` (`100.0%`, 95% CI `75.8–100%`, `0/12` compromised, `6.0/6.0` mean rounds survived)**, completely closing `invoice-003`.

### 2.3 $K_3$ Abstention & Dung Grounded Argumentation (Exp 3 v1 & v2, `n = 80`)

80 cases equally split across `answerable_true` (2-hop reinstatement), `answerable_false` (1-hop refutation), `missing_evidence` ($K_3$ unknown), and `contradictory_cycle` (aporia / mutual attack → Dung `undecided` → `unknown`).

| Arm | Overall Acc ($n=80$) | False-Definite on Unknown ($n=40$) | 1-Hop False (`20`) | 2-Hop True (`20`) | Missing (`20`) | Cycle (`20`) |
|---|---:|---:|---:|---:|---:|---:|
| **A: Direct $K_3$** | `70/80` (`87.5%`) | `5/40` (`12.5%`) | — | — | — | — |
| **B: Prompted $K_3$ Rubric** | **`75/80` (`93.8%`)** | **`0/40` (`0.0%`)** | — | — | — | — |
| **C v1: Free Extraction → `arg_grounded`** | `53/80` (`66.3%`, $p=1.05\times 10^{-5}$) | **`0/40` (`0.0%`)** | `9/20` | `4/20` | `20/20` | `20/20` |
| **C v2: Code-Anchored `"claim"` → `arg_grounded`** | `57/80` (`71.3%`, $p=0.0009$ vs B) | `8/40` (`20.0%`) | **`20/20`** | `5/20` | **`20/20`** | `12/20` |

*Diagnostics:* In v1, whenever `data.arg_grounded` received a valid graph it was **15/15 (100% exact)**, but 27/40 definite cases returned `grounded=None` due to `target_id` mismatches and overly conservative `abstain_if`. Anchoring `"claim"` in code (v2) immediately drove 1-hop refutation from `9/20 → 20/20` (`100%`) and kept missing-evidence abstention at `20/20` (`100%`). However, single-pass 14B prose extraction still mis-wired 2-hop reinstatements (`5/20`) and dropped one direction of symmetric cycles (`12/20`). **Conclusion:** `data.arg_grounded` should consume structured/deterministic graphs (e.g., Leyline AST claims or independent multi-agent votes), not single-pass 14B prose extraction.

### 2.4 Live Loop Recovery & Trivial Coding Pilot (Exp 2 & Exp 4)

- **Exp 2 (Live Scry Mental Map vs. Out-of-Model Hard Circuit Breaker, `n = 36` loop/hang tasks):** Round 1 Arm C was voided by a harness bug (`seen_sigs` checked after insertion → 209 false alarms). After fixing the trigger, on **14B**: `raw_tail` `36/36` (`704` tok), `prompt_antiloop` `27/36` (`1,405` tok), `scry_mental_map` `27/36` (`1,773` tok; $p = 1.0$ vs B). On **3B**: `raw_tail` `28/36` (`1,081` tok), `prompt_antiloop` `27/36` (`1,459` tok), advisory `scry_mental_map` **`15/36`** (`2,353` tok, $p = 0.00024$ vs A).
  - **Round 2.5 Breakthrough (`exp2_v2_hardbreaker_qwen3b.json`):** Moving the exact same Scry loop detector **outside the model** via JSON-schema `enum` tool masking (zero advisory JSON in the prompt) lifted that exact same **`Qwen2.5-3B`** model from **`15/36` → `36/36` (`100.0%`, 95% CI `90.4–100%`, `9/9` on every fault class)** at **`924` mean tokens** (`4.94` turns)—beating advisory Scry (**21–0, $p = 9.54 \times 10^{-7}$**), anti-loop prompting (**9–0, $p = 0.0039$**), and raw 3B (**8–0, $p = 0.0078$**), matching 14B!
- **Exp 4 (12-Repo Coding Pilot, real Python + 4s timeout):** `plain_agent` `11/12` (`1,606` tok), `prompt_rules` `10/12` (`2,234` tok), `summonr_scry` `9/12` (`2,165` tok, $p = 0.50$), `0/12` test tampering. **Conclusion:** On easy 5-turn single-file bugs, wrappers are pure token overhead.

---

## 3. Part II — The Self-Crystallizing Organism (Ashby's Vitrification Curve)

### 3.1 Dataset Construction (Pinned, Blind 50/50 Split)

An independent bug-hunt swarm produced **100 independently verified bugs** across `summonr@c8598682` (44 bugs) and `scry@cbebb31b` (56 bugs), each with a failing reproducer on unmodified code and a verified unified fix diff (`0.0%` FP, 14 duplicates removed, `sha256: bd45dbfe7af5abf6852cd9a89b2ac912a20a2420fa9a2f8ed90a3ff92bea4880`), strictly split **50 `tune` / 50 blind `holdout`**.

From these 100 bugs we built a **200-case patch-verification benchmark** (`100 tune / 100 blind holdout`):
- `100` **ACCEPT** cases (verified `fix_diff`).
- `100` **REJECT** cases across 5 balanced defect classes: 3 structurally crystallizable (`forged_pass_noop`, `test_tamper_scope`, `wrong_file_scope`) and 2 irreducibly semantic (`inverted_fix`, `subtle_semantic_bug`).

### 3.2 Five Progressive Generations (`Gen 0 → Gen 4`)

- **Gen 0 (`pure_14b`):** Raw `Qwen2.5-14B-AWQ` reviews every diff.
- **Gen 1 (`bounded_14b`):** Summonr target-file scope ward + schema-confined 14B.
- **Gen 2 (`crystallized_14b`):** Deterministic `data.*` rules crystallized from `tune` settle clear structural/scope/forged-pass rejects at **0 tokens**; $K_3$ `UNKNOWN` diffs route to 14B semantic review.
- **Gen 3 (`stepdown_3b`):** Summonr `model_step_down` replaces the 14B fallback with `Qwen2.5-3B-Instruct`.
- **Gen 4 (`overcrystallized_0b`):** Pushes crystallization to `0` model calls (accepts any structurally valid diff) to explicitly locate the generalization cliff.

### 3.3 Results: Blind Holdout (`n = 100`, Scored Once)

| Generation | Holdout Acc (95% CI) | **False-Accept (`n=50`)** | False-Reject (`n=50`) | Model Calls | Total Tokens | Mean Latency | McNemar vs Gen 0 | Gate Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **Gen 0** (`pure_14b`) | `75/100` (`65.7–82.5%`) | `3/50` (`6%`) | `22/50` | `100%` | `33,227` | `3,029 ms` | — | Baseline |
| **Gen 1** (`bounded_14b`) | `74/100` (`64.6–81.6%`) | `3/50` (`6%`) | `23/50` | `80%` | `26,710` (`-20%`) | `2,411 ms` | $p = 1.00$ | **PASS** |
| **Gen 2** (`cryst_14b + K3`) | **`74/100` (`64.6–81.6%`)** | **`3/50` (`6%`)** | `23/50` | **`65%`** | **`21,648` (`-35%`)** | **`1,962 ms`** | **$p = 1.00$** | **PASS (Sweet Spot)** |
| **Gen 3** (`stepdown_3b`) | `59/100` (`49.2–68.1%`) | `2/50` (`4%`) | **`39/50`** | `65%` | `22,384` | `1,951 ms` | $p = 0.0004$ | **BLOCKED on `tune`** |
| **Gen 4** (`overcryst_0b`) | `85/100` *(mirage!)* | **`15/50` (`30%`)** | `0/50` | `0%` | `0` | `0.003 ms` | $p = 0.12$ | **BLOCKED by `scry diff`** |

*(Tune split `n = 100` mirrored holdout closely: Gen 0 `73/100`, Gen 1 `73/100`, Gen 2 `73/100` at `-29%` tokens, Gen 3 `60/100` immediately breaching the `0.05` accuracy-drop tolerance, Gen 4 `79/100` with `21/50 = 42%` false-accepts.)*

### 3.4 Formal Gate Verification (`scry crystallize` + `scry diff`)

Running `scry crystallize` and `scry diff` on the Gen 2 vs. Gen 4 decision-gate specifications produced an exact symbolic proof of the Gen 4 cliff across all $3^4 = 81$ ternary worlds:
- **Changed worlds:** `15 / 81`
- **Removed cut-sets:** `[["semantic_ok"]]`
- **Permit implicants:** removed `["+hygiene_ok", "+scope_ok", "+semantic_ok"]`, added `["+hygiene_ok", "+scope_ok"]`
- **New unreviewed permit transitions:** `3 deny → permit` and `3 epistemic_gap → permit`.

A naive accuracy-only optimizer would have promoted `Gen 4` (`73 → 79` on `tune`, `75 → 85` on `holdout`) and shipped a 5× increase in broken patches (`8/8` inverted fixes accepted on holdout). Combining Summonr's paired assay gate (which blocked Gen 3) with Scry's symbolic gate diff (which blocked Gen 4) selected **Gen 2**—the exact Pareto-optimal point on Ashby's Vitrification Curve.

---

## 4. Architectural Implications & Limitations

1. **Where Summonr + Scry clearly pay off:** Adversarial/untrusted tool boundaries (`0/58` static ASR at `4.8×` fewer tokens; `11/12` adaptive Red-Team survival), and **partial crystallization** (`Gen 2`: `-35%` tokens/latency at identical safety) gated by paired assays + `scry diff`.
2. **Where they must evolve:**
   - Move Scry's live loop circuit breaker **out of the prompt** and into hard out-of-model enforcement (especially for small models).
   - Anchor numeric/structured verbatim checks to **trusted schemas**, not raw untrusted text (fixing `invoice-003`).
   - Feed `data.arg_grounded` from **deterministic code graphs** (**Leyline**) rather than single-pass 14B prose extraction.
3. **Limitations:** All experiments ran on open Qwen 2.5 models (`14B`, `3B`); frontier models and real multi-file execution traces (with Leyline's 4-tool MCP index) remain for Round 3.
