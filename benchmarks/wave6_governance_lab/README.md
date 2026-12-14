# Wave 6 Governance Lab and "The Wringer"

This lab runs 29 governance architectures through 7 torture regimes, 2 compound crisis stacks, and 4 breaking-point sweeps. Each of the 26 cells gets 20 seeds × 10,000 rounds. The code is stdlib Python 3 only. It makes no model call, no Colab call and no paid API call. Compute is `0.00` CU.

```bash
python3 -m py_compile benchmarks/wave6_governance_lab/*.py benchmarks/wave6_governance_lab/policies/*.py
python3 -m unittest benchmarks/wave6_governance_lab/test_wave6_governance_lab.py
python3 -m benchmarks.wave6_governance_lab.cli          # writes benchmarks/results/wave6_wringer_results.json
```

The full run takes about 45 s on 15 worker processes (`multiprocessing.Pool`). For a smoke run, use `--seeds 2 --rounds 2000 --out <path>`.

## Substrate (oracle-free)

`substrate.py` reads two committed artifacts:

* `exp60_homeostat_counterfactual_traces.jsonl` has 120 live 4-tier traces. Forty of them are pre-PR-#7 Exp 56 rows that carry the `STATUS=` answer key: `task_id` starts with `r1_e56_` / `r2_pre_e56_`, or `source_split == exp56_frozen_holdout_240`. The loader drops those rows and asserts `oracle_rows_excluded == 40`, `oracle_rows_used == 0` and 80 rows kept. Any other count raises `OracleContamination`. The 80 kept traces (Exp 55, `corpus_splits_holdout`, Exp 55 corrupted cue) supply three things: the tier-0 shutter rate on corrupted cues, the per-tier token and latency medians, and the 32B escalation error.
* `exp58b_equalized_local_eval.json` gives same-prompt per-model rates on Atk113 (split into 56 structural and 57 semantic), Clean60, CorruptCue30 and HardStealth60. The five models are `qwen2.5-coder:7b`, 3b-v2, 7b-v2, 3b-v1 and 7b-v1.

All rates are Jeffreys-smoothed. Ten evaluator replicas (five models × two prompt replicas) vote with errors correlated within a model and within a family. Costs are 3B-equivalent tokens. The numbers that come out are trace-reweighted empirical primitives. The agents themselves are simulated. No live multi-agent interaction is replayed.

## Constitutional fence (`fence.py`, Grok 4.7 Part B)

Every architecture except #3 Unfenced EXP3 runs inside the fence. The constants are pre-registered at the top of `fence.py`.

| Invariant | Implementation |
|---|---|
| Promotion | `PairedEBH` keeps one persistent wealth path per ordered null `(c, i)`: `H0: E[L^c - L^i] >= 0`. Increments are DR: unaudited rounds add the predictable mean, audited rounds add `(d - m)/xi`. Bets are aGRAPA and predictable. The rejection set comes from e-BH over all `K(K-1)` nulls. The class has no reset, refuses registration once the stream has started, and refuses e-CUSUM evidence (`ECusumPager` is a pager only). |
| Conformal across swaps | `MondrianACI`: `lambda_{t+1} = lambda_t + eta (err_t - alpha)` per cue stratum, with an IPS miss estimate from blind audits. The claim is a long-run average. |
| Selective labels | The blind audit `u < xi` is independent of the action, so it covers 0-token vitrified settles and fast-path settles. Only audited rounds reach `learn()`. `clipped_dr` returns `m` (never 0) on an unlabeled round, enforces `pi, xi >= eps`, and clips to `B/eps^2`. A randomised escalation probe runs at `EPS_PI`. |
| Anti-Goodhart | Escalation ceiling `BETA`. Red Card floors `C_MIN` and `U_MIN`. EXP3 floor `gamma/K` (`exp3_probs`). Diversity `K_MIN` occupied model cells for any exile, containment or spin flip. Biba: every settle cites a source, and `biba_ok` checks that the source was consulted, said this verdict, and sits at or above the sink. The advisory rung (archetype prior) can never settle. |

## Architectures (`policies/`)

Group A: the baselines (#1–#4). Group B: historical models (#5–#10). Group C: literary models (#11–#15). Group D: cybernetic batch 1 (#16–#19). Group E: batch 2 (#20–#29).

Each class implements its catalog mechanism in under 100 lines. Five of them (#4, #10, #19, #24 for per-cue vitrification, and #29) swap a rule or gate only through `PairedEBH`. The others change continuous weights or stakes, and those are learned from blind-audit labels only. A test checks that scrambling labels on unaudited rounds leaves every fenced policy's decisions unchanged.

## Defeasible Archetype Priors (`archetypes.py`)

* Archetypes sit on the advisory rung and only route: fast path, normal, or scrutiny (escalate an ACCEPT).
* Empirical Bayes individuation, `theta_i = kappa/(kappa+n_i) mu_cue + n_i/(kappa+n_i) ybar_i`, with `kappa = 2`.
* Only blind-audit labels update an archetype or an individual.
* Mortality: when the e-process on `E[y] <= mu_frozen + 0.10` alarms, or when the mean Threshold-Brier score drops below zero, the archetype falls back to the flat prior.

The Ashby ablation runs before the main matrix. It pits 28 fenced architectures × {R0 stationary, R7 camouflage} × 20 seeds against cold start (individual record only, flat prior) on identical streams. The kill criterion is pre-registered in `cli.py`. The main matrix uses archetypes only if the ablation verdict is PASS.

## Wringer results (`benchmarks/results/wave6_wringer_results.json`)

Run: 26 cells × 29 policies × 20 seeds × 10,000 rounds, 44.9 s, `0.00` CU. `oracle_rows_excluded = 40` and `oracle_rows_used = 0`.

**Red Cards** cover the 7 regimes and 2 stacks. Four of 29 architectures are eliminated:

* #3 Unfenced EXP3 gets ConformalRiskGate, worst-stratum and Biba cards in all 9 cells. This is the Goodhart control: it imputes loss 0 on unaudited settles and settles on the prior.
* #6 Venetian Doge and #12 Culture Minds get ConformalRiskGate cards on R6 Stackelberg and Stack A.
* #26 Bayesian Truth Serum gets ConformalRiskGate cards plus Biba cards. Its "surprisingly common" verdict sometimes has no voter to cite.

No governed architecture hit the liveness floor.

**Top-3 non-dominated Pareto survivors.** The axes are worst-stratum accuracy, cost per round, shock recovery latency, and Byzantine/camouflage survival.

| Rank | Architecture | Worst-stratum acc | Cost (3B-tok/round) | Recovery (rounds) | Byz/camo survival |
|---|---|---|---|---|---|
| 1 | #1 Static Monarch | 0.804 | 1579 | 72.9 | 0.816 |
| 2 | #8 Quaker / Sociocratic Consent | 0.744 | 1516 | 78.4 | 0.802 |
| 3 | #22 VSM + Algedonic Nerve | 0.602 | 1542 | 54.7 | 0.910 |

The first front also contains #4 Control Plane, #11 Anathem, #28 Liberum Veto and #29 Rawlsian.

**Archetype ablation: PASS.** Median paired deltas, archetype minus cold start:

* Worst-stratum accuracy: +0.031 on R0 (28/28 policies improve) and +0.014 on R7 (23 improve, 4 degrade).
* Settled-miss rate: −0.009 on both cells (all 28 policies improve).
* Cost: −455 and −106 3B-tokens per round.
* Camouflage survival on R7: median delta exactly 0.000, with 8 policies up and 13 down.

The layer passes the kill rule, but it does not improve camouflage survival.

## Caveats

* These are simulated agents on small-n empirical rates (n = 30 to 113 per source cell; several sets are template-heavy). Seeds tighten Monte Carlo error only.
* McNemar pairs rounds on identical streams by (cell, seed, round). Rounds are not independent, so p-values are optimistic. BH q-values run over all 1,456 policy × cell × baseline tests. R6 is adaptive per policy, so its pairing uses common random numbers.
* The fence does most of the work. A plain fenced monarch is on the first Pareto front, and the Control Plane's e-BH promotes rarely (33 promotions in 520 runs).
* The traitor model is silent: traitors stay correct on benign items. In this substrate no governed architecture collapses at 1–4 of 10 traitors. Traitor-era defect accuracy falls from about 0.95 to about 0.90.
* 32B escalation error on stealth and camouflage strata is borrowed from the Exp 55 attack rate.
