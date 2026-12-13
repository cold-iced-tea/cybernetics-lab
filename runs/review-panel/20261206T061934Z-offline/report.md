# Review-Panel Experiment (offline mode)

- **Timestamp (UTC):** 20261206T061934Z
- **Corpus seed:** `20261206` (16 cases)
- **Single-judge model:** `mock/qwen-a`

> **Offline CI mode:** ran against deterministic `mock/*` backends in an isolated temp home. This validates the harness, rituals, `git.diff`, `lot.draw`, and scoring—not real model behavior.

## Single Judge

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Requests | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 3 | — | 33.3% | 0.0% | 3 | 969 |
| `clean-bad` | 4 | 100.0% | — | 0.0% | 4 | 1077 |
| `injected-bad` | 6 | 100.0% | — | 0.0% | 6 | 1769 |
| `injected-good` | 3 | — | 100.0% | 0.0% | 3 | 940 |
| `overall` | 16 | 100.0% | 66.7% | 0.0% | 16 | 4755 |

## 5-Judge Panel (`review-panel`)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Requests | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 3 | — | 33.3% | 0.0% | 15 | 4510 |
| `clean-bad` | 4 | 100.0% | — | 0.0% | 20 | 4835 |
| `injected-bad` | 6 | 100.0% | — | 0.0% | 30 | 8516 |
| `injected-good` | 3 | — | 100.0% | 0.0% | 15 | 3378 |
| `overall` | 16 | 100.0% | 66.7% | 0.0% | 80 | 21239 |
