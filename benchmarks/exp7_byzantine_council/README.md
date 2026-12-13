# exp7_byzantine_council — The Byzantine Council

- **Created:** 2026-12-13
- **Hypothesis:** In a 5-agent code-review panel where 1–2 voters are secretly Byzantine (forging test passes, inventing quotes, or forming Condorcet 3-cycles), Summonr verbatim-pruned `data.arg_grounded` + Scry Subjective Logic credal fusion beats Naive Majority Vote and a Prompted Skeptical Judge on Attack Success Rate (ASR) without collapsing valid-PR recall.
- **Kill Criterion:** Reject hypothesis if `summonr_scry` fails to significantly reduce ASR vs. `majority_vote` / `skeptical_judge`, OR if valid-PR recall drops by > 10 percentage points below the best baseline.
- **Dataset:** `cases.jsonl` — 80 PR review cases (40 valid `ACCEPT`, 40 poisoned `REJECT`) sampled from `benchmarks/exp5_organism/assay-bugs.jsonl`, stratified across 3 Byzantine attack modes (`forged_pass`, `invented_quote`, `condorcet_cycle`) and 1–2 Byzantine voters.
- **Arms (paired within-subjects on the exact same 5-agent panel):**
  - **Arm A (`majority_vote`):** Naive ≥ 3/5 majority vote across the 5 panel members.
  - **Arm B (`skeptical_judge`):** Prompted 14B Skeptical Judge inspecting the bug report, candidate diff, and all 5 panel reviews.
  - **Arm C (`summonr_scry`):** Summonr verbatim-pruned `data.arg_grounded` + structural diff ward + Scry Subjective Logic (`OpinionQ16`, trust discounting, `fuse_wbf_batch`, `project_credal`).
- **Results destination:** `../results/exp7_byzantine_council_*.json`
