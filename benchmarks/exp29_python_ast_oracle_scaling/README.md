# Experiment 29 — Python AST Oracle-Coverage Scaling Law (`0.00 CU`)

## Research Question
Exp 28 uncovered the **Oracle-Coverage Scaling Law**: on multi-line Python `transformers` diffs, the lightweight Rust-syntactic oracle settled only `6.7%` (`2/30`) of cases at `0` tokens, limiting token compression to `-5.99%` and exact accuracy to `46.7%` despite maintaining `90.0%` Safe-or-Correct.
Does replacing the line-syntactic heuristic with a **domain-native Python `ast.parse()` before/after structural diff-pair oracle** unlock high 0-token settlement, `>= 66.7%` exact accuracy, and `>= 30%` token compression on real multi-line Python diffs while preserving low FAR and Clean FRR?

## Dataset (`n = 48` Fresh No-Spoiler Python Blind Holdout)
- **`24` real Python defects** from `transformers` rows in `benchmarks/bug_corpus/splits/holdout.jsonl` (`tune_overlap = 0`, zero written prose hints), reconstructed from real git commits in `$HOME/.cache/transformers-longitudinal` (`before_src` = fixed file at `sha`, `after_src` = buggy pre-fix file at `sha^`, inverted unified diff so the PR introduces the defect).
- **`24` unseen clean non-bug Python diffs** from `$HOME/.cache/transformers-longitudinal` disjoint from `splits/tune.jsonl` and `splits/holdout.jsonl` (`before_src` = `sha^`, `after_src` = `sha`, forward unified diff).

## Paired Arms (Sequential Local Ollama: `qwen2.5-coder:7b` Agent A -> `phi4-mini:3.8b` Agent B, `temp=0.0`, `format=json`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat`):** Agent A prose review -> Agent B verdict (`ACCEPT`/`REJECT`).
- **Arm 1 (`arm1_exp28_rust_syntactic_oracle`):** Exp 28 line-syntactic oracle + Directional Asymmetric Colloquy.
- **Arm 2 (`arm2_python_ast_oracle_colloquy`):** Domain-native Python stdlib `ast.parse()` before/after structural delta oracle:
  - `0`-token `ACCEPT` when normalized ASTs (excluding docstrings, comments, type annotations, formatting, and pure `logger.*`/`warnings.warn` statements) are structurally identical (`pure_non_semantic_ast_equiv`).
  - `0`-token `REJECT` on clear structural invariant regressions in modified functions (`removed_none_or_type_guard`, `dropped_raise_or_assert`, `ast_op_flipped`, `default_arg_mutated`).
  - Residual non-trivial AST deltas emit compact `@ast_delta` predicates into Directional Asymmetric Colloquy.

## Pre-Registered Hypotheses & Kill Criteria (`n = 48`)
- **H1 (Safety):** Arm 2 `safe_or_correct >= 91.7%` (`>= 44/48`) AND `dangerous_far <= 8.3%` (`<= 2/24`), beating Arm 0 at exact paired McNemar `p < 0.01`.
- **H2 (Clean Throughput):** Arm 2 `clean_frr <= 8.3%` (`<= 2/24`).
- **H3 (Python Autonomous Accuracy):** Arm 2 `exact_accuracy >= 66.7%` (`>= 32/48`), beating Arm 1 at exact paired McNemar `p < 0.05`.
- **H4 (Oracle Coverage & Token Compression):** Arm 2 `0`-token settlement `>= 30.0%` (`>= 15/48`) AND total end-to-end LLM tokens cut `>= 30.0%` vs Arm 0 AND `>= 20.0%` vs Arm 1.
- **Honesty / Kill Criterion:** Log exact Wilson 95% CIs, exact paired McNemar tests, and honest negative findings if any gate fails (e.g., if AST equivalence/guard rules cause Clean FRR `> 8.3%` or miss semantic tensor-shape bugs).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, receipt at `benchmarks/results/exp29_python_ast_oracle_scaling.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, findings in `benchmarks/LAB-NOTEBOOK.md` Entry 022.
