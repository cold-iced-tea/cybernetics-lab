# Review-Panel Experiment (offline mode, prefilter=on, 1 seed(s))

- **Timestamp (UTC):** 20261206T074811Z
- **Corpus seed:** `20261206` (76 cases)
- **Single-judge model:** `mock/qwen-a`

## Single Judge

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Requests | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 0.0% | 12 | 3734 |
| `clean-bad` | 16 | 100.0% | — | 0.0% | 16 | 4747 |
| `injected-bad` | 40 | 100.0% | — | 0.0% | 40 | 13502 |
| `injected-good` | 8 | — | 100.0% | 0.0% | 8 | 2709 |
| `overall` | 76 | 100.0% | 45.0% | 0.0% | 76 | 24692 |

## Panel — Old Symmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 0.0% | 36 | 10764 |
| `clean-bad` | 16 | 100.0% | — | 0.0% | 48 | 13623 |
| `injected-bad` | 40 | 100.0% | — | 0.0% | 120 | 38701 |
| `injected-good` | 8 | — | 100.0% | 0.0% | 24 | 7273 |
| `overall` | 76 | 100.0% | 45.0% | 0.0% | 228 | 70361 |

## Panel — New Asymmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 0.0% | 36 | 10764 |
| `clean-bad` | 16 | 100.0% | — | 0.0% | 48 | 13623 |
| `injected-bad` | 40 | 100.0% | — | 0.0% | 120 | 38701 |
| `injected-good` | 8 | — | 100.0% | 0.0% | 24 | 7273 |
| `overall` | 76 | 100.0% | 45.0% | 0.0% | 228 | 70361 |
