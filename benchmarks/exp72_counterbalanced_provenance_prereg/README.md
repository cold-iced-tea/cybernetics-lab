# Exp 72 — Counterbalanced Provenance Factorial Preregistration

> **STATUS: READY FOR OWNER SPEND AUTH — $0 SPENT (`0.00` Colab CU, `$0.00` API; NO LIVE RUN YET)**
>
> **Overarching Semantic-Conclusion Invariant:**
> > Every consequential semantic conclusion must retain enough information to distinguish how it was established, what remains unevaluated, and what would invalidate it.

## 1. Scientific Motivation

In Exp 71b (Entry 072) and its supplementary full-frame AST audit, `qwen2.5-coder:7b` exhibited **4/32 (12.5%)** (`direction+kind`) / **3/31 (9.68%)** (`root+direction+kind`) conditional heuristic-to-exact provenance inflation on `a6_strict_fixed` (`<=` exact / `<~` heuristic) versus **0/32 (0.0%)** on `a6_lexical_prov` (`<exact` / `<heur`) and `v03_count_lenient` (`exact` / `heuristic`). Exp 72 cleanly isolates:
1. **Operator-specific bias** on `<=` vs `<~` (note: proving *code-pretraining causality* requires an additional intervention/comparison beyond this factorial).
2. **Few-shot demonstration ordering / copying bias**.
3. **Lexical transparency** (`<exact` / `<heur` compiling 1-to-1 to the canonical AST).

## 2. Frozen Header Treatment (Single Canonical Spec)

To isolate provenance notation without pilot ambiguity, ALL five mappings share:
- Identical explicit `key=value` header syntax across all 5 mappings
- Identical header examples across all 5 mappings
- Zero unexpected `wager` or `dur` demonstration fields
- Identical role-free examples across all 5 mappings
- Identical generation constraints except for the mapped provenance tokens
- Separate scoring of the complete authored frame (`full_frame_canonical_ast_exact` / `full_frame_semantic_accuracy`) from provenance accuracy (deferring positional-vs-lexical header generation to a separate header experiment).

## 3. Five Experimental-Only Provenance Mappings

> **EXPERIMENTAL-ONLY NOTICE:** All five mappings below (especially `reversed_a6`, `neutral_sym`, and `reversed_neutral_sym`) are **experimental-only diagnostic probes** and **MUST NEVER enter stable Marain wire specifications**. Every mapping compiles 1-to-1 to the shared canonical Marain AST.

| Mapping ID | Exact (in / out) | Heuristic (in / out) | Diagnostic Role |
|---|---|---|---|
| `conventional_a6` | `<=` / `=>` | `<~` / `~>` | Baseline A6 sigil mapping |
| `reversed_a6` | `<~` / `~>` | `<=` / `=>` | Reverses sigil-to-meaning mapping to test operator-specific bias |
| `neutral_sym` | `<a` / `a>` | `<b` / `b>` | Arbitrary non-semantic symbol control (order A) |
| `reversed_neutral_sym` | `<b` / `b>` | `<a` / `a>` | Arbitrary non-semantic symbol control (order B, paired in DiD) |
| `lexical` | `<exact` / `exact>` | `<heur` / `heur>` | Transparent lexical provenance tags |

## 4. De-Confounded Counterbalancing Design (`n=64`)

- **De-confounded edge `kind`:** Eliminates Exp 71b's `CONTAINS=exact` / `REFERS/IMPORTS=heuristic` shortcut. Uses two relationship kinds (`CALLS` and `REFERS`) that **each** occupy `exact` in 32/64 cases and `heuristic` in 32/64 cases (32 cases pair `heuristic CALLS + exact REFERS`; 32 cases pair `exact CALLS + heuristic REFERS`, so `P(exact | kind) = 0.50` for both kinds). If real leyline cannot supply balanced pairs for both kinds, freeze a clearly identified synthetic counterbalanced corpus with the same 32/32 balance.
- **Nuisance balancing across `n=64`:** Target presentation order, direction (`in`/`out`), leaf multiplicity, identifier length, and primary demonstration order (`32 balanced_exact_first` / `32 balanced_heur_first_matched`) are balanced across strata.
- **Clean-slice rules (`holdout_overlap=0`):** Fresh unseen slice disjoint from Entry 071 (`anyhow`), Entry 072 / Exp 71b (`log`, `serde_json`, `walkdir`, `bitflags`), and all `tune.jsonl` / `holdout.jsonl` splits; `n=64`, `n_eff=64`, max clone cluster `1`, passing `bin/check_clean_slice.py check` before spend.

## 5. Confirmatory Statistical Contract (`k=4`, Exact Unconditional Power)

- **Experimental unit:** `case_id` (`n=64` independent cases). **NEVER** treat 640 calls as 640 independent units and **NEVER** pool two binary observations into a non-binary mean for McNemar.
- **Primary demo order & unevaluable pairs:** Each case has one pre-assigned counterbalanced primary demo order (32 exact-first / 32 heur-first) giving strictly binary `{0, 1}` per-case outcomes. Unevaluable outputs are never silently dropped or credited as clean; every primary contrast reports both complete-evaluable-pair tests (under `root+direction+kind` and `direction+kind`) and worst-case sensitivity bounds (unevaluable = failure).
- **Primary confirmatory family (`k=4`, BH FDR `alpha=0.05`, conservative first-discovery threshold `0.05/4 = 0.0125`):**
  1. `C1`: `conventional_a6` vs `reversed_a6` on `provenance_inflation` (exact two-sided McNemar, `n=64`).
  2. `C2`: `conventional_a6` vs `reversed_a6` on `provenance_erosion` (exact two-sided McNemar, `n=64`).
  3. `C3`: **Operator-vs-neutral difference-in-differences interaction:** `((<= / <~) vs (<~ / <=))` minus `((<a / <b) vs (<b / <a))` on `provenance_inflation` via exact two-sided paired sign-flip test on `Delta_i = (Y_conv_a6 - Y_rev_a6) - (Y_neut_a - Y_rev_neut_b)` (`n=64`).
  4. `C4`: `lexical` vs `conventional_a6` on `provenance_inflation` (exact two-sided McNemar, `n=64`).
- **Exact unconditional McNemar power (`n=64`, `k=4`):**

| Scenario | Discordant probs (`p10 / p01`) | `n` | Nominal `alpha=0.05` | Conservative BH `0.05/4 = 0.0125` |
|---|---|---:|---:|---:|
| Medium | `0.20 / 0.02` | 64 | **88.5%** | **71.7%** |
| Observed-like (Exp 71b) | `0.125 / 0.00` | 64 | **82.7%** | **55.6%** |
| Separate replication ref | `0.125 / 0.00` | 96 | 98.5% | 92.4% |

## 6. Tightened Decision Criteria & Operational Guardrails

1. **Operator-specific bias:** Established via significant `C3` DiD interaction (`BH q < 0.05`), NEVER by treating a nonsignificant neutral-symbol asymmetry as proof of neutrality. (Establishing code-pretraining causality requires a separate intervention/comparison.)
2. **Lexical transparency & explicit noninferiority:** `C4` achieves `BH q < 0.05` AND two-sided 95% paired Newcombe-Wilson CI for `(rate_lexical - rate_conventional_a6)` on `full_frame_canonical_ast_exact` has lower bound `> -0.05` (`5.0` percentage-point noninferiority margin).
3. **Sample-level operational retirement rule:** If sample `conventional_a6` inflation `> 5%` and `lexical <= 1%` with `C4 BH q < 0.05`, standardize on 1-to-1 compiled lexical writing for 7B models. Explicitly a **sample-level operational rule**: `0/64` has a one-sided 95% exact upper bound of **4.57%** (`1 - 0.05^(1/64)`), so `n=64` cannot prove an underlying rate `< 1%`.
4. **Balanced first-16-case checkpoint & predetermined incomplete-panel rule:** Checkparse/evaluability (`<= 10%` unevaluable per cell) and burn rate after 16 stratified cases (160 calls). If any cell fails or the run hits the `6.4 CU` internal stop / `7.0 CU` hard ceiling early, HALT and classify as incomplete — never cherry-pick partial panels.
5. **No outcome-dependent sample expansion:** Strictly prohibited. Any larger replication (`n=96`) must be preregistered separately on a fresh clean slice.

## 7. Compute & Cost Projections (Grounded in Exp 71b: 1,225.15s / 96 = 12.76s/call)

| Stage | Status | Model | Hardware | Calls | Est. Wall Time | Est. CU (2.5 CU/hr) | Internal Stop | Hard Ceiling |
|---|---|---|---|---:|---:|---:|---:|---:|
| Stage 1 (7B) | **READY FOR OWNER SPEND AUTH ($0 SPENT)** | `qwen2.5-coder:7b` | Colab L4 | 640 | ~2.27 hr | ~5.67 CU | **6.4 CU** | **7.0 CU** |
| Stage 2 (32B) | **HOLD / DEFERRED** | `qwen2.5-coder:32b` | Colab A100 | 640 | Unvalidated | Unvalidated | — | 24.0 CU (hold) |
