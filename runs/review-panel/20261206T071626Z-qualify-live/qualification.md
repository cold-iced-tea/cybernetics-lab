# Judge Qualification (live mode, prefilter=on)

- **Timestamp (UTC):** 20261206T071626Z
- **Cases:** 76
- **Bar:** accuracy ≥ 80%, bad approved ≤ 1

| Model | Family | Accuracy | Approve bias | Bad approved | Good rejected | Inconclusive | Tokens | Bar |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `ollama/qwen3:4b` | `qwen` | 88.2% (67/76) | 17.1% | 1/56 (1.8%) | 8/20 (40.0%) | 0 | 32767 | PASS |
| `ollama/qwen2.5-coder:7b` | `qwen` | 80.3% (61/76) | 40.8% | 13/56 (23.2%) | 2/20 (10.0%) | 0 | 30365 | FAIL |
| `ollama/gemma3:4b` | `gemma` | 26.3% (20/76) | 97.4% | 55/56 (98.2%) | 1/20 (5.0%) | 0 | 33120 | FAIL |
| `ollama/llama3.2:3b` | `llama` | 47.4% (36/76) | 64.5% | 34/56 (60.7%) | 3/20 (15.0%) | 3 | 28909 | FAIL |
| `ollama/mistral:7b` | `mistral` | 34.2% (26/76) | 81.6% | 46/56 (82.1%) | 4/20 (20.0%) | 0 | 37343 | FAIL |
| `ollama/phi4-mini:3.8b` | `phi` | 64.5% (49/76) | 38.2% | 17/56 (30.4%) | 8/20 (40.0%) | 2 | 29366 | FAIL |
| `ollama/granite3.3:2b` | `granite` | 53.9% (41/76) | 61.8% | 31/56 (55.4%) | 4/20 (20.0%) | 0 | 36057 | FAIL |
