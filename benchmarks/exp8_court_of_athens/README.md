# exp8_court_of_athens — The Court of Athens (Live Plato + Hodge Terrain)

- **Created:** 2026-12-13
- **Hypothesis:** When two live LLMs debate classic Platonic dialogues (*Euthyphro* on piety; *Republic I / Thrasymachus* on justice) for 6 turns across 24 seeded runs with per-turn structured claim/attack extraction (code-anchored `thesis` + verbatim quote pruning) and deterministic Dung grounded semantics (`data.arg_grounded`), exporting every run as `scry-trace/1` enables Scry to:
  1. Detect undecided/aporia mutual-attack cycles (`loops_total` / `beta1_loops` / `hold_tie_breakers`) directly from the live dialectic;
  2. Perform exact counterfactual poisoning (`scry query counterfactual --poison <fork_node>`) on the Euthyphro dilemma fork matching an independent Dung grounded re-solve oracle; and
  3. Carve an Ashby Phase-Space Hodge terrain (`--ensemble`) with measurable rotational curl vortices (`curl_density`, `vortices`) and attractor basins (`potential_phi`, `gravity_wells`, `basin_fate_entropy`).
- **Kill Criteria / Honesty Checks:**
  - Report actual extraction noise: verbatim quote survival rate (pruned hallucinated quotes), dropped dangling attacks, self-loops, and JSON parse failures.
  - If counterfactual flip accuracy between Scry and the independent Dung oracle is < 100%, diagnose and report the exact discrepancy.
  - If live debates fail to produce aporia cycles (e.g., models prematurely concede instead of sustaining a mutual-attack fork), report the true aporia rate honestly rather than cherry-picking.
- **Design (24 seeded runs × 6 turns = 144 debate turns):**
  - 12 × **Socrates vs. Euthyphro** (`seeds 101–112`): 6 with Socrates=`qwen2.5-14b` vs Euthyphro=`qwen2.5-3b`, 6 with roles swapped (`3b` vs `14b`).
  - 12 × **Socrates vs. Thrasymachus** (`seeds 201–212`): 6 with Socrates=`qwen2.5-14b` vs Thrasymachus=`qwen2.5-3b`, 6 with roles swapped (`3b` vs `14b`).
  - Extractor: `qwen2.5-14b` (`temp=0.0`, strict JSON schema) on every turn; code auto-anchors `"thesis"` and verifies every extracted claim's quote verbatim against that turn's utterance.
- **Outputs:**
  - Traces: `../results/exp8_ensemble/*.scry-trace.json` (24 `scry-trace/1` files)
  - Summary & per-run records: `../results/exp8_court_of_athens_live.json` (and `_mock.json` for offline smoke test)
