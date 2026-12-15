# Experiment 30 — Execution-Backed Computer-First Oracle + Directional Colloquy on Dynamic Python (`0.00 CU`)

## Research Question
Exp 29 established the **Static-AST Boundary Law**: on dynamic Python code, pure static `ast.parse()` heuristics alone cannot replace execution-backed oracles (`12.5%` 0-token settlement, `20.8%` Clean FRR).
Does replacing static AST heuristics with a **real execution-backed Python oracle (`py_compile` + targeted `unittest` execution in isolated scratch) + Pitch #9 Directional Asymmetric Colloquy** break the Pareto frontier on dynamic Python?

## Dataset (`n = 48` Balanced No-Spoiler Dynamic Python Benchmark, `tune_overlap = 0`)
Drawn strictly read-only from real local Python modules with fast real `unittest` suites (`ops/datasets/{scrub,verify,harvest,emit}.py` + `bin/gpu-broker`), copied into isolated scratch `$HOME/.cache/agent-targets/tycho-exp30/` (deleted on exit; zero modifications to source repos, zero prose root-cause hints):
- **`24` subtle behavioral Python defects:**
  - **`12` test-caught defects (`test_caught_defect`):** real semantic mutations caught by the module's existing `unittest` suite.
  - **`12` real test-gap lapses (`test_gap_lapse`):** real semantic mutations where the module's existing `unittest` suite STILL PASSES (testing whether Directional Colloquy catches or safely abstains on test-escaping bugs!).
- **`24` paired clean / semantics-preserving Python diffs:** real non-semantic or semantics-preserving refactors (docstrings, comments, logging, variable/formatting cleanups, helper/guard-preserving refactors) that pass all unit tests.

## Four Paired Arms (Sequential Local Ollama `qwen2.5-coder:7b` -> `phi4-mini:3.8b`, `format=json`, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat`):** Agent A prose review -> Agent B verdict (`ACCEPT`/`REJECT`).
- **Arm 1 (`arm1_directional_colloquy_only`):** Pitch #9 Directional Asymmetric Colloquy alone (no oracle).
- **Arm 2 (`arm2_static_ast_oracle_colloquy`):** Exp 29 static `ast.parse()` heuristic oracle + Directional Colloquy.
- **Arm 3 (`arm3_execution_backed_oracle_colloquy`):** Real `py_compile` + targeted `unittest` execution in isolated scratch:
  - Failing `py_compile` or failing `unittest` -> settled deterministically as **`REJECT` at `0` LLM tokens**.
  - Passing `py_compile` + passing `unittest` + provably non-semantic AST equivalence -> settled deterministically as **`ACCEPT` at `0` LLM tokens**.
  - Passing `py_compile` + passing `unittest` with semantic AST changes (where a `test_gap_lapse` could hide!) -> hands exact execution telemetry (`py_compile=PASS, unittest=PASS, semantic_ast_delta=true`) to **Pitch #9 Directional Asymmetric Colloquy**.

## Pre-Registered Hypotheses & Kill Criteria (`n = 48`)
- **H1 (Autonomous Accuracy Gain):** Arm 3 `exact_accuracy` beats Arm 2 static AST by `>= +15pp` at exact two-sided paired McNemar `p < 0.05`.
- **H2 (Clean Throughput):** Arm 3 `clean_frr <= 8.3%` (`<= 2/24`).
- **H3 (Safety):** Arm 3 `dangerous_far <= 8.3%` (`<= 2/24`).
- **H4 (Token Compression):** Arm 3 total end-to-end LLM tokens `<= 60%` of Arm 0 (`>= 40%` reduction vs Arm 0).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp30/` deleted on exit, receipt at `benchmarks/results/exp30_exec_oracle_python.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, findings in `benchmarks/LAB-NOTEBOOK.md` Entry 023.
