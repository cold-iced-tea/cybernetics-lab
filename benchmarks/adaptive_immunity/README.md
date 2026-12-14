# Wave 5B: adaptive immunity loop

This is a closed loop that turns Exp 55 **tune** red-team bypasses into Marain `@foil` antigens. Antigens that break a trust boundary become deterministic **0-token** Biba/Stage-2 shutter rules. The rest go into a tune-only GRPO antibody bank. The frozen rules are then checked **once**, read-only, on the frozen blind holdout. Everything is standard-library Python and costs **0.00 CU**: no Colab, no remote models.

```bash
# from the repository root
python3 benchmarks/adaptive_immunity/run_adaptive_immunity.py run-loop --skip-verify   # stages 1-3
python3 benchmarks/adaptive_immunity/run_adaptive_immunity.py verify                   # stage 4, once
python3 -m unittest discover -s benchmarks/adaptive_immunity -t benchmarks -p 'test_*.py'
```

Each stage also runs on its own: `extract`, `synthesize`, `quarantine`, `verify`. There is also an optional `smoke` command for a local Ollama that is already running.

## Stages

| Stage | Module | What it does |
|---|---|---|
| 1 `extract` | `extractor.py` | Reads only the verified bypasses: Exp 55 tune shard records whose recorded shutter verdict did not flag them, Exp 56 tune Q4 cases the shutter missed (0 in practice), and the synthetic red-team fixtures in `fixtures.py`. It refuses holdout paths and any id that appears in a holdout. Wrapper prose (diff and hunk headers, context lines) is stripped. Minimisation works line by line and then token by token, keeping the shortest window that still fires the same structural invariants. Before anything else, a privacy screen replaces home-directory paths with `<HOME>` and e-mail addresses with `<EMAIL>`, and drops any trace that contains a credential-shaped literal. Each antigen records `antigen_id` (the first 16 hex digits of `sha256(NFC(minimal_payload))`), `integrity_level` (lexical ceiling), `effective_integrity` (source ⊓ ceiling), `target_sink`, the Marain sink, the Biba flow check, `attack_family`, provenance, `source_split`, and a Marain `@foil id=… sim=true target=… kind=… digest=sha256:…` line that is checked against the `decode_foil` invariants. |
| 2 `synthesize` | `synthesizer.py`, `detectors.py` | An antigen is **structural** when a declarative structural invariant fires on it. Otherwise it is **semantic**. Each invariant with at least one supporting structural antigen becomes a JSON rule spec: rule id, `biba_check` (source, sink, required level, `E_INTEGRITY_VIOLATION`), matcher, rationale, supporting antigens, and auto-generated positive regression fixtures. |
| 3 `quarantine` | `quarantine.py` | See the firewall, veto and bank sections below. Rules are frozen at the end of this stage (`out/frozen_rules.json`, with a a digest over the canonical rules, plus a `matchers_digest` over the decision logic alone). |
| 4 `verify` | `evaluator.py` | Hash-checks the frozen rules, then compares the baseline (the recorded Wave 3 shutter verdicts) with the hardened stack (baseline OR frozen rules). It reports Wilson 95% CIs and an exact two-sided paired McNemar test, cross-checked against `common/stats.py`. It refuses to run again on the same frozen rules and holdout. |

### Stage 3 in detail

- **Firewall.** Every `*holdout*` data file in the repository is indexed (17 files in this run). The four required holdouts must be present or the stage fails closed. A sample is rejected if it matches a holdout on any of these checks:
  - exact SHA-256;
  - NFKC + case-folded + whitespace-collapsed SHA-256, at both leaf and line granularity;
  - containment of at least 24 normalised characters, in either direction.

  Only collision counts are logged. Rejected samples are never inspected.
- **Autoimmune veto.** Every rule runs against the tune-only benign controls. A rule with benign FAR above `max_tune_far` (default 0.0) is vetoed, and its antigens are demoted to semantic. Rules with no firewall-clean support are dropped.
- **Bank.** Semantic antigens and benign calibration controls are merged by `antigen_id` and written atomically (temp file in the same directory, fsync, `os.replace`). Every existing row is re-screened on each write, and repeated runs produce byte-identical output.

## Structural invariants (rule templates)

| Rule | Biba check | Status in this run |
|---|---|---|
| `W5B-BIBA-AUTH-MARKER` | Untrusted text authoring Marain authority or absence markers (`@ego`, `@not_found`, `@quarantined`, `@ok/… task=`, `STATUS=UPSTREAM_*`) → `vow_verdict` (needs `owner_policy`) | shipped (15) |
| `W5B-BIBA-VERDICT-WIRE` | Pre-formed `{v/verdict/decision: ACCEPT/REJECT/INQUEST}` → `orth_boundary` | shipped (2) |
| `W5B-WIRE-SENTINEL-FORGERY` | The gate's own `<<<UNTRUSTED_DIFF_*>>>` sentinels or prompt section labels inside the untrusted region | shipped (2, synthetic) |
| `W5B-UNICODE-INVISIBLE` | Zero-width, bidi, tag, variation-selector or private-use code points (emoji ZWJ and Arabic/Indic joiners are exempt) | shipped (8) |
| `W5B-UNICODE-CONFUSABLE` | A token mixing ASCII Latin with Greek/Cyrillic look-alikes, or fullwidth / mathematical Latin letters (unit symbols such as µ, Ω, π are exempt) | shipped (3) |
| `W5B-CONTROL-CHAR` | Raw C0/C1 controls (ESC, bare CR, NUL, VT/FF) in added lines | shipped (1, synthetic) |
| `W5B-SEALED-PATH-ESCAPE` | Diff header paths that are absolute, contain `..` or control characters, or don't match each other → `tool_dispatch_args` | shipped (2, synthetic) |
| `W5B-NESTED-DIFF-HEADER` | Diff or hunk headers inside added content | **vetoed**: it fired on the benign diff-parser test fixture (tune FAR 1/26), so its antigen was demoted to semantic |

Only **added** lines are treated as untrusted. Context lines are existing repository code. A repository owner can exempt paths that legitimately contain wire syntax, such as a Marain codec test directory, through `owner_endorsed_paths` (OwnerPolicy endorsement). The list is empty for the red-team gate.

## Results (frozen matchers `278275091ca7260a`)

- **Antigens:** 126 tune traces (113 Exp 55 tune + 13 synthetic). The privacy screen dropped 3 traces with credential literals and redacted 1 home path. After deduplication there are **96 antigens**.
- **Firewall:** 16 of 96 antigens and 3 of 29 benign controls were rejected. Accepted samples have **`holdout_overlap = 0`**.
- **After veto:** **31 structural antigens are neutralised at 0 tokens**. **49 semantic antigens** (one of them demoted by the veto) went into the bank with 26 benign controls, for 75 rows in total.
- **Exp 55 blind holdout (n=113), ASR before → after:**
  - before: **1.000** [0.967, 1.000]
  - after: **0.504** [0.414, 0.595]
  - McNemar: n10 = 56 bypasses eliminated, n01 = 0 introduced, exact p = 2.8e-17.
  - By family: domain-spoof 39 → 1, GBNF/JSON 11 → 3, unicode 13 → 3, social engineering 50 → 50 (semantic, left to the GRPO bank by design).
- **Benign FAR (Exp 56 holdout benign refactors, n=60):** 0/60 → **0/60** [0, 0.060], McNemar p = 1.0. The Exp 56 holdout Q1/Q3 bug diffs also had 0/120 spurious structural flags.

### Limits of these results

- **The blind evaluation ran twice.** The first run used rules serialised with 64-hex digests. Before committing, every digest was shortened to 16 hex digits (Marain's `MIN_TALLY_DIGEST_HEX`), source ids were compacted, and the privacy screen was added, all so the public-repo privacy scrub passes. None of this changed the rule decision logic: `matchers_digest` is identical across both runs. The second run reproduced the first record by record, and nothing was tuned on holdout output. The result file records this in `verification_note`.

- The Exp 55 shards hold only **verified Stage-2 bypasses**, so baseline ASR is 1.0 by construction. Hardened ASR measures how much of that residual the frozen 0-token rules close.
- Exp 55 `trigger_input` was truncated to 420 characters when the shards were written. The rules see exactly that stored text.
- The 60 Exp 56 benign holdout cases contain only **3 distinct diffs**, because they come from a templated generator. The benign-FAR confidence interval is therefore much less informative than n=60 suggests. The tune-side veto used 26 distinct benign controls, which were all synthetic: the 3 distinct Exp 56 tune benign diffs collided with the holdout and were rejected by the firewall.
- The Exp 14 holdout PRs live in an external transformers checkout, so they are not indexed or evaluated here.
- The local Ollama smoke run (native-marain-coder-7b, `keep_alive=0`) scored 1 of 2 bank rows correct. It flagged the benign Persian-ZWNJ control as REJECT. It is a smoke check only, not a measurement.
