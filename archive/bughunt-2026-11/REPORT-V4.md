# Bughunt v4 Benchmark Report (External 22-Case + Summonr Core 11-Case)

Generated: 2026-11-24 19:37:36 MST

All hunts ran on the single default Summonr core (`--shared-core`, `--under` grants, `file.walk`, `Qwen3.6-35B-A3B`). Execution-verified repros ran `bughunt-test` (local 35B cross-file triage -> `gemini/default` `kind: command` provider via `model: {one_of, choose}`) followed by `verify_repros.py` (`BUGHUNT-CONFIRMED` on `COMMIT^` AND passing on `COMMIT`).

---

## 1. Out-of-Distribution External Rust Benchmark (6 Crates, 22 Cases)

### Per-Case Results

| Case | Category | Outcome | Gold | Raw Hit | Gathered Hit | Findings | Verified Fix |
|---|---|---|---:|---:|---:|---:|---:|
| `ext-http-a8309a9` | `input-validation` | returned | 2 | 1/2 (50%) | 1/2 (50%) | 45 | - |
| `ext-http-3dd9f5e` | `panic` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 73 | - |
| `ext-http-c6af28b` | `http-framing` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 73 | - |
| `ext-http-e559023` | `input-validation` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 44 | - |
| `ext-http-6e2dd42` | `arithmetic-overflow` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 70 | - |
| `ext-http-a9cdbf8` | `http-framing` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 43 | - |
| `ext-rust-url-e219288` | `recursion-dos` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 107 | - |
| `ext-rust-url-13b385b` | `panic` | returned | 1 | 1/1 (100%) | 1/1 (100%) | 8 | - |
| `ext-rust-url-25137be` | `injection` | returned | 3 | 0/3 (0%) | 0/3 (0%) | 112 | - |
| `ext-rust-url-e654efb` | `logic-state` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 21 | - |
| `ext-httparse-7ab0192` | `http-framing` | returned | 1 | 1/1 (100%) | 1/1 (100%) | 44 | - |
| `ext-httparse-c0631f2` | `http-framing` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 34 | - |
| `ext-httparse-5654959` | `input-validation` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 45 | - |
| `ext-semver-5742fc2` | `logic-state` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 35 | - |
| `ext-tar-rs-bab14dd` | `parser-framing` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 104 | - |
| `ext-tar-rs-17b1fd8` | `path-traversal` | returned | 3 | 0/3 (0%) | 0/3 (0%) | 99 | - |
| `ext-tar-rs-9c5df0b` | `parser-framing` | returned | 1 | 1/1 (100%) | 1/1 (100%) | 99 | - |
| `ext-tar-rs-97d5033` | `logic-state` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 82 | - |
| `ext-toml-a77c61e` | `recursion-dos` | returned | 2 | 2/2 (100%) | 2/2 (100%) | 87 | - |
| `ext-toml-9361907` | `recursion-dos` | returned | 2 | 1/2 (50%) | 1/2 (50%) | 89 | - |
| `ext-toml-fb0c1b3` | `arithmetic-overflow` | returned | 2 | 0/2 (0%) | 0/2 (0%) | 13 | - |
| `ext-toml-ee71246` | `input-validation` | returned | 1 | 0/1 (0%) | 0/1 (0%) | 108 | - |

### Recall & Verification by Category

| Category | Cases | Gold | Raw Recall | Gathered Recall | Findings | Verified Fixes |
|---|---:|---:|---:|---:|---:|---:|
| `arithmetic-overflow` | 2 | 4 | 0/4 (0%) | 0/4 (0%) | 83 | - |
| `http-framing` | 4 | 5 | 1/5 (20%) | 1/5 (20%) | 194 | - |
| `injection` | 1 | 3 | 0/3 (0%) | 0/3 (0%) | 112 | - |
| `input-validation` | 4 | 7 | 1/7 (14%) | 1/7 (14%) | 242 | - |
| `logic-state` | 3 | 5 | 0/5 (0%) | 0/5 (0%) | 138 | - |
| `panic` | 2 | 2 | 1/2 (50%) | 1/2 (50%) | 81 | - |
| `parser-framing` | 2 | 2 | 1/2 (50%) | 1/2 (50%) | 203 | - |
| `path-traversal` | 1 | 3 | 0/3 (0%) | 0/3 (0%) | 99 | - |
| `recursion-dos` | 3 | 5 | 3/5 (60%) | 3/5 (60%) | 283 | - |

---

## 2. Summonr Core Benchmark (8 Bug Categories, 11 Cases)

### Per-Case Results

| Case | Category | Outcome | Gold | Raw Hit | Gathered Hit | Findings | Verified Fix |
|---|---|---|---:|---:|---:|---:|---:|
| `fix-c06fd86` | `injection` | returned | 2 | 2/2 (100%) | 2/2 (100%) | 728 | - |
| `fix-4979f5c` | `auth-rbac` | returned | 2 | 2/2 (100%) | 2/2 (100%) | 819 | - |
| `fix-ea61a3b` | `http-framing` | returned | 8 | 2/8 (25%) | 1/8 (12%) | 729 | 4/4 |
| `fix-8b1890e` | `process-sandbox` | returned | 5 | 2/5 (40%) | 2/5 (40%) | 123 | - |
| `fix-35f37f0` | `auth-rbac` | returned | 9 | 4/9 (44%) | 4/9 (44%) | 887 | - |
| `fix-2d4bdd7` | `injection` | returned | 3 | 1/3 (33%) | 1/3 (33%) | 1184 | - |
| `fix-c2f25ec` | `recursion-dos` | returned | 18 | 5/18 (28%) | 4/18 (22%) | 98 | - |
| `fix-5fb6bbe` | `auth-rbac` | exhausted | 0 | 0/0 (-) | 0/0 (-) | 0 | - |
| `fix-26613c7` | `crypto-secrets` | returned | 4 | 2/4 (50%) | 2/4 (50%) | 1014 | - |
| `fix-ac6e0f0` | `input-validation` | returned | 4 | 1/4 (25%) | 1/4 (25%) | 1012 | - |
| `fix-85f7060` | `logic-state` | returned | 2 | 1/2 (50%) | 1/2 (50%) | 1096 | - |

### Recall & Verification by Category

| Category | Cases | Gold | Raw Recall | Gathered Recall | Findings | Verified Fixes |
|---|---:|---:|---:|---:|---:|---:|
| `auth-rbac` | 3 | 11 | 6/11 (55%) | 6/11 (55%) | 1706 | - |
| `crypto-secrets` | 1 | 4 | 2/4 (50%) | 2/4 (50%) | 1014 | - |
| `http-framing` | 1 | 8 | 2/8 (25%) | 1/8 (12%) | 729 | 4/4 |
| `injection` | 2 | 5 | 3/5 (60%) | 3/5 (60%) | 1912 | - |
| `input-validation` | 1 | 4 | 1/4 (25%) | 1/4 (25%) | 1012 | - |
| `logic-state` | 1 | 2 | 1/2 (50%) | 1/2 (50%) | 1096 | - |
| `process-sandbox` | 1 | 5 | 2/5 (40%) | 2/5 (40%) | 123 | - |
| `recursion-dos` | 1 | 18 | 5/18 (28%) | 4/18 (22%) | 98 | - |

