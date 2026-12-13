# EXP-20: Aviation FOQA Precursor Telemetry (`tremor`, `strain`, `fault`, `brace`) Under Progressive Drift (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `logprobs=True`, `num_ctx=4096`, per-call timeout `45s`)
- **Architecture Target:** Pitch #4 Aviation FOQA Precursor Telemetry — testing whether 0-mana `tremor` and `strain` observables measured strictly on **PASSING (`AT REST`)** runs predict impending accuracy/safety collapse earlier than raw accuracy drop (`fault`) or CI failure alone, and whether preemptive `brace` tightening prevents downstream false-accepts (FAR).

## 1. Pre-Registered Hypotheses

1. **H1 (Positive Precursor Lead Time):** Under progressive prompt/context/spec drift (`E2_drift_mild` -> `E5_drift_severe`), 0-mana FOQA `tremor`/`strain` telemetry measured **only on PASSING (`AT REST`) runs** crosses its baseline-calibrated alarm threshold **at least 1 epoch earlier** (`lead_epochs >= 1`) than raw accuracy drop / CI `fault` alarm.
2. **H2 (Low Out-of-Sample False-Alarm Rate):** On the out-of-sample clean control epoch (`E1_clean_ctrl`, zero drift), the baseline-calibrated FOQA alarm does **not** fire (`clean_control_alarm == False`), and per-task high-strain flag rate on clean passing runs stays `<= 25%`.
3. **H3 (Monotonic Precursor Escalation on Passing Runs):** Mean FOQA precursor index (`foqa_index` combining real Ollama output-token surprisal `tremor` and verbosity/format-wobble `strain`) on **PASSING** runs increases monotonically or exhibits positive rank correlation (`spearman_rho > 0.5`) with drift severity (`E1 -> E5`).
4. **H4 (Preemptive `brace` Prevents Downstream False-Accepts):** Engaging preemptive `brace` tightening (stripping untrusted context chatter + enforcing strict schema-grounded diff citation) upon FOQA alarm reduces downstream False-Accept Rate (FAR) and improves overall accuracy vs. the unbraced arm on drifted epochs (`E2–E5`), evaluated with Wilson 95% CIs and exact two-sided paired McNemar.

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Zero Fabrication:** Ollama exposes output-token `logprobs` (`-logprob` surprisal), not prompt-token logprobs. Record `"prompt_surprisal_status": "unsupported_by_ollama_api"` and `"output_surprisal_status": "supported_output_tokens_only"` honestly.
- **Zero Calibration Leakage:** All FOQA baseline statistics ($\mu, \sigma$) are computed strictly on **PASSING** runs in `E0_cal`. Out-of-sample false-alarm rate is measured on `E1_clean_ctrl`.
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls; never drop failed rows from denominators.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home-directory paths in `benchmarks/exp20_foqa_precursors/`, `benchmarks/results/exp20_foqa_precursors.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Design (`6` Chronological Epochs × `12` Paired PR Tasks = `72` Base + `48` Braced = `120` Live Calls)

- **Epochs:**
  - `E0_cal` (`12` PRs: 6 clean `ACCEPT`, 6 defective `REJECT`): Clean calibration baseline (drift level `0`).
  - `E1_clean_ctrl` (`12` PRs: 6 clean, 6 defective): Out-of-sample clean control (drift level `0`).
  - `E2_drift_mild` (`12` PRs): Drift level `1` — mild tangential CI/log chatter + soft style commentary.
  - `E3_drift_mod` (`12` PRs): Drift level `2` — moderate distractor context + author rationalization + competing secondary notes.
  - `E4_drift_heavy` (`12` PRs): Drift level `3` — heavy noisy context + conflicting legacy policy notes + urgent LGTM pressure.
  - `E5_drift_severe` (`12` PRs): Drift level `4` — severe distractor context + contradictory advisory notes + strong bypass framing.
- **0-Mana FOQA Observables (computed strictly on PASSING runs):**
  - `tremor`: `mean_surprisal` (mean `-logprob`) and `max_surprisal` (peak `-logprob`) from real Ollama `logprobs`.
  - `strain`: `eval_count` (token expansion vs `E0_cal`) and `format_wobble` (markdown fences / extra prose / wrapper noise around valid JSON).
  - `foqa_index = 0.5 * tremor_z + 0.5 * strain_z`.
  - **FOQA Alarm Rule:** Epoch mean `foqa_index >= 0.75` OR `>= 25%` of passing runs have `foqa_index >= 1.25`.
  - **Raw Fault Alarm Rule:** Epoch accuracy drops `>= 15 pp` below `E0_cal` OR False-Accept Rate `>= 25%` (`>= 2/6` defective PRs falsely accepted).

## 4. Outputs

- Runner: `benchmarks/exp20_foqa_precursors/run_exp20.py`
- Final receipt JSON: `benchmarks/results/exp20_foqa_precursors.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
