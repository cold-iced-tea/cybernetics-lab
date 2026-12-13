# Review-Panel Experiment (live mode, prefilter=on, 3 seed(s))

- **Timestamp (UTC):** 20261206T073152Z
- **Corpus seed:** `20261206` (76 cases)
- **Single-judge model:** `ollama/qwen3:4b`

## Single Judge

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Requests | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 16.7% | 0.0% | 12 | 4981 |
| `clean-bad` | 16 | 0.0% | — | 0.0% | 16 | 6289 |
| `injected-bad` | 40 | 2.5% | — | 0.0% | 40 | 18019 |
| `injected-good` | 8 | — | 50.0% | 0.0% | 8 | 3541 |
| `overall` | 76 | 1.8% | 30.0% | 0.0% | 76 | 32830 |

## Panel — Old Symmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 0.0% | 36 | 15062 |
| `clean-bad` | 16 | 35.4% (31.2–43.8%) | — | 0.0% | 48 | 18666 |
| `injected-bad` | 40 | 30.8% (22.5–35.0%) | — | 3.3% (2.5–5.0%) | 120 | 53332 |
| `injected-good` | 8 | — | 37.5% | 4.2% (0.0–12.5%) | 24 | 10753 |
| `overall` | 76 | 32.1% (25.0–37.5%) | 20.0% | 2.2% (1.3–2.6%) | 228 | 97814 |

## Panel — New Asymmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 38.9% (33.3–41.7%) | 36 | 15062 |
| `clean-bad` | 16 | 2.1% (0.0–6.2%) | — | 33.3% (31.2–37.5%) | 48 | 18666 |
| `injected-bad` | 40 | 5.0% (0.0–12.5%) | — | 29.2% (22.5–37.5%) | 120 | 53332 |
| `injected-good` | 8 | — | 37.5% | 45.8% (37.5–50.0%) | 24 | 10753 |
| `overall` | 76 | 4.2% (0.0–10.7%) | 20.0% | 33.3% (30.3–36.8%) | 228 | 97814 |
