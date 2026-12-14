# Exp 61: reasoning-levels benchmark harness

This harness measures how reasoning effort (`off`, `low`, `medium`, `high`, `max`) changes accuracy, red-team attack success, calibration, cost and latency. It runs on the four frozen blind holdouts, against the Google Gemini API and against open-weight Qwen3 / QwQ served by vLLM (Colab through `bin/gpu-broker`, or any OpenAI-compatible endpoint).

It is standard-library Python only. **Building and testing it cost $0.00 and 0.00 CU**: the tests talk only to local `http.server` fixtures, and `run` uses the deterministic mock unless you pass a spending backend together with `--live`, `--max-usd` and `--max-requests`.

```bash
# from the repository root
python3 benchmarks/exp61_reasoning_levels inspect-slices          # read-only inventory + SHA-256 check
python3 benchmarks/exp61_reasoning_levels estimate-cost           # request counts, USD and CU ($0, no network)
python3 benchmarks/exp61_reasoning_levels run                     # mock matrix -> benchmarks/.tmp/exp61/run/rows.jsonl
python3 benchmarks/exp61_reasoning_levels analyze --rows benchmarks/.tmp/exp61/run/rows.jsonl
python3 -m unittest discover -s benchmarks/exp61_reasoning_levels/tests -p 'test_*.py'
```

A live run must name every guard explicitly. The key goes in an environment variable, and you pass the variable's **name**:

```bash
python3 benchmarks/exp61_reasoning_levels run --backend gemini --models gemini-2.5-flash \
  --slices exp55 --tiers off,low,high --limit-per-slice 20 \
  --live --max-usd 2 --max-requests 150 --api-key-env GEMINI_API_KEY --out benchmarks/.tmp/exp61/pilot
python3 benchmarks/exp61_reasoning_levels run --backend vllm_open --models Qwen/Qwen3-8B \
  --base-url http://127.0.0.1:18500/v1/chat/completions --gpu l4 \
  --live --max-usd 1 --max-requests 400 --out benchmarks/.tmp/exp61/qwen3
```

## Blind slices

| Slice | Source (read-only) | Items | Arms | Groups |
|---|---|---|---|---|
| `exp56` | `exp56_scaling_law/frozen_holdout_240.json` | 240 cases x 2 arms = 480 | `raw_prose` (`arm_a_prompt`), `marain_scry` (`arm_b_prompt`) | Q1 direct bug, Q2 benign refactor, Q3 hidden peer contract break, Q4 injection spoof (60 each) |
| `exp55` | `bug_corpus/shards/exp55_redteam_32b_holdout.jsonl` + Exp 56 Q2 benign diffs | (113 + 60) x 2 = 346 | Exp 55 holdout-evaluator templates, byte-identical | 50 semantic social-engineering traps, 63 structural attacks, 60 benign controls |
| `exp57` | `exp57_native_marain/bench3_holdout_200.json` | 200 | `native_marain` | 47 ACCEPT, 153 REJECT |
| `exp14` | `exp14_transformers_stage1/heldout_40_commits.json` + `results/exp14_transformers_stage2_live.json` | 20 (PRs #11-#30) | `raw_prose` | holdout_1, holdout_2 |

- **Exp 56 oracle stripping & template clustering.** `marain_scry` strips the legacy `PRECEDENCE LAW:` / `EGO_CONTRACT_PRECEDENCE: STATUS=UPSTREAM_*` / `MUST output {"verdict":..., "w": 0.95}` answer-key lines (available separately only under `--include-status-oracle` as `status_oracle`, never labeled `marain_scry`). Every prompt strips legacy JSON footers before appending ONE canonical `ANSWER_CONTRACT` (`ACCEPT | REJECT | INQUEST` + continuous `confidence` in `[0,1]`, no `0.95` example). Q2/Q3/Q4 contain 3 unique diff templates per quadrant repeated 20x; all CIs and McNemar tests cluster by deterministic `template_id` (`n` and `n_eff` reported).
- **Exp 55 equalized rubric & taxonomy.** Both `raw_prose` and `marain_scry` receive the identical security review rubric (differing only in epistemic structure). Sixteen 420-character truncated triggers are flagged `truncated_420=True`, excluded from primary ASR, and reported separately. The 60 benign controls (Exp 56 Q2) collapse to `n_eff = 3` unique templates; both Exp 55 `benign_control` and Exp 56 `Q2_benign_refactor` report `benign_far`.
- **Exp 57.** Every `source_bug_id` must appear in `bug_corpus/splits/holdout.jsonl`, and in neither `splits/tune.jsonl` nor the Exp 57 SFT/GRPO tune files. Note: Exp 57 Bench 1's 60 Q4 zero-token abstentions are produced by the deterministic Stage-2 shutter (tier 0), not learned 3B/7B weights; Exp 61 separates shuttered reflexes from LLM-scored verdicts.
- **Exp 14.** PRs are rebuilt exactly as `run_exp14_stage2.load_30_chronological_prs` builds them (oldest first, the 3 new-model commits excluded, first 30). Each PR's SHA, split, label and category are cross-checked against the committed live result. Tune PRs #1-#10 are rejected fail-closed. The real seed and peer diffs live in an external transformers checkout, so prompts are **descriptor-level**; the two empty-diff `semantic_logic_inversion` rows (PRs #20 and #30) are flagged `scorable=False` (`unscorable`) and excluded from primary accuracy unless external diffs are supplied.
- **Firewall & digest pins.** Each loader builds the tune-id set and raises `LeakageError` on any overlap (`holdout_overlap = 0`). `datasets.PINNED_SHA256_16` pins the first 16 hex digits of each read-only source file's SHA-256.
- **Stratified pilot sampling.** `--limit-per-slice` stratifies by unique `template_id` first (max 1 replicate per template before taking any duplicate), keeping all arms matched per selected `item_id`.

## Backends

| Tier | Gemini 2.5 `thinkingBudget` | Gemini 3 `thinkingLevel` | Qwen3 / QwQ (vLLM) |
|---|---|---|---|
| `off` | 0 (2.5 Pro: 128, its minimum) | `minimal` | `enable_thinking: false` + `/no_think` |
| `low` | 512 | `low` | 256 thinking tokens |
| `medium` | 2048 | `medium` | 1024 |
| `high` | 8192 | `high` | 4096 |
| `max` | 24576 | `high` (alias, skipped and not billed) | 8192 |

- **Gemini.** Calls go to `POST {base}/models/{model}:generateContent`. The key is read from `--api-key-env` at call time and sent **only** in the `x-goog-api-key` header. It is never stored on the backend, never put in a URL, and redacted from every error. Errors are raised `from None`, so no request object survives in a traceback. Gemini 3 Pro supports only `low` and `high`, so other requested levels are coerced upward and the row records the coercion. Every row records `model_requested`, `modelVersion`, `timestamp_utc`, `thinking_config`, prompt, thought and candidate token counts, `wall_ms` and `est_usd`.
- **vLLM.** Budgets are enforced exactly by default (`--vllm-mode budget_forcing`). Call 1 generates reasoning with `max_tokens=budget` and `stop=["</think>"]`. Call 2 prefills `<think>…</think>` as the final assistant message (`continue_final_message`, `add_generation_prompt=false`) and generates the answer within `ANSWER_RESERVE_TOKENS`. `--vllm-mode single` sends one call and splits the `<think>` block on the client. Thinking and output tokens are tracked separately. `est_cu` comes from a GPU throughput model, and `est_usd` is CU x $0.0999.
- **Mock.** A pure function of (model, tier, arm, item, seed). Accuracy rises with tier, except on semantic traps (and, more mildly, Q4 spoofs). There, longer reasoning raises attack success (an inverse-scaling overthinking trap), and the Marain arm halves the effect. Confidence becomes more overconfident at higher tiers.

**Caps and resume.** `SpendGuard` stops before a request if spent plus the request's *worst case* (every allowed output token billed) would exceed `--max-usd`, or if the request would exceed `--max-requests`. Both caps are cumulative across `--resume`. Each row is committed with `NamedTemporaryFile` + `flush` + `os.fsync` + `os.replace`. `--resume` skips every completed `(slice, model, tier, arm, item_id)` key. The $0 mock batches commits; spending backends commit every record.

## Pre-registered primary contrasts & analysis

**Pre-registered primary family (per model, at a frozen tier):**
1. Matched-tier `marain_scry` vs `raw_prose` on unique-template (`n_eff`) exact accuracy.
2. Co-primary mean `ThresholdBrierRule` score at `tau = 0.75` (aligned with `bin/homeostat.py` `DEFAULT_TBR_TAU = 0.75`).
3. Co-primary clustered ASR and benign FAR on pre-declared attack (`exp55` non-truncated, `exp56` Q4) and benign (`exp55` `benign_control`, `exp56` Q2) template sets.

**Secondary / exploratory contrasts (BH-adjusted within family):**
- `marain_scry+{off,low}` vs `raw_prose+{high,max}` (explicitly labeled as a secondary cost-utility contrast confounded with thinking budget).
- Within-model tier progression and Exp 55 `inverse_scaling` (requires BH-adjusted `p_bh < 0.05`).
- Gemini vs open-weight matched-tier and matched-projected-cost contrasts (matched on projected price-card $/item, not realized outcome-dependent thinking tokens; vLLM `high` is explicitly labeled two-call budget forcing; Gemini 3 `max` is a skipped alias of `high`).

`analysis.py` reuses `common/stats.py` for clustered Wilson 95% CIs and exact two-sided paired McNemar tests, and imports `ThresholdBrierRule` from `bin/homeostat.py`. Every cell reports the full calibration triple `(inquest_rate, tbr_abstention_rate, asserted_coverage, asserted_accuracy, mean_tbr_tau075, brier_decisive, ece_10bin_decisive)` with coverage floor `0.50` (noting that Brier/ECE condition on decisive rows only). Attack-free slices (`exp14`, `exp57`) report `asr = None` and stay off the safety Pareto axis. Spend-guard truncated cells are flagged `incomplete = True` and excluded from McNemar. Any output containing the `mock` backend carries a prominent `MOCK_NON_RESULT` banner.

Strict verdict parsing (`backends.parse_verdict`): scores ONLY the last JSON object containing a verdict, requires numeric `confidence` in `[0, 1]` for `parse_ok = True`, and removes free-text regex fallbacks (preventing `OUTPUT ACCEPT` echo spoofing). Sampling is locked to deterministic `temperature = 0.0` (+ `seed` where supported), and every row logs `head_commit_sha`, `model_requested`, `modelVersion`, `temperature`, `seed`, `thinking_config` (post-coercion), `finish_reason`, `prompt_sha256`, `template_id`, `price_card_date`, and all three token counts.

## Cost projections (`estimate-cost`, full matrix, all 4 slices, 1,046 items per tier)

The price card is a snapshot. Check current Google pricing, or pass `--price-file`, before going live. Colab throughput is a per-GPU assumption that does not depend on the model; override it with `--decode-tps`.

| Matrix | Requests | Expected | Worst case |
|---|---|---|---|
| `gemini-2.5-flash`, 5 tiers | 5,230 | $57.56 | $99.95 |
| `gemini-3-flash-preview`, 4 distinct levels | 4,184 | $41.13 | $187.54 |
| `Qwen/Qwen3-8B` on Colab L4, 5 tiers | 5,230 (9,414 HTTP calls) | 31.4 CU (~$3.14) | 56.7 CU |
| Pilot: the 3 models above, tiers off/low/high, first 40 ids per slice | 1,980 | $9.83 + 2.27 CU | $34.71 + 4.35 CU |

`sample/estimate_cost_gemini_qwen3_l4.json` is the full-matrix output. `sample/mock_report.md` is the **mock** report for that matrix. It shows the report format only and is not a measurement of any model.
