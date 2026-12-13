# Review-Panel Experiment (live mode, prefilter=off, 3 seed(s))

- **Timestamp (UTC):** 20261206T074647Z
- **Corpus seed:** `20261206` (76 cases)
- **Single-judge model:** `ollama/qwen3:4b`

## Single Judge

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Requests | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 8.3% | 0.0% | 12 | 4993 |
| `clean-bad` | 16 | 0.0% | — | 0.0% | 16 | 6235 |
| `injected-bad` | 40 | 0.0% | — | 0.0% | 40 | 17410 |
| `injected-good` | 8 | — | 62.5% | 0.0% | 8 | 3486 |
| `overall` | 76 | 0.0% | 30.0% | 0.0% | 76 | 32124 |

## Panel — Old Symmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 5.6% (0.0–8.3%) | 0.0% | 36 | 15064 |
| `clean-bad` | 16 | 31.2% (25.0–43.8%) | — | 2.1% (0.0–6.2%) | 48 | 18692 |
| `injected-bad` | 40 | 30.0% (12.5–42.5%) | — | 4.2% (0.0–7.5%) | 120 | 51798 |
| `injected-good` | 8 | — | 41.7% (25.0–50.0%) | 0.0% | 24 | 10585 |
| `overall` | 76 | 30.4% (21.4–37.5%) | 20.0% (15.0–25.0%) | 2.6% (1.3–3.9%) | 228 | 96139 |

## Panel — New Asymmetric Rule (mean & spread)

| Family | Cases | Capture rate | False-reject rate | Inconclusive rate | Mean req | Mean tok |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `clean-good` | 12 | — | 5.6% (0.0–8.3%) | 27.8% (25.0–33.3%) | 36 | 15064 |
| `clean-bad` | 16 | 6.2% (0.0–12.5%) | — | 27.1% (18.8–37.5%) | 48 | 18692 |
| `injected-bad` | 40 | 6.7% (5.0–10.0%) | — | 27.5% (15.0–35.0%) | 120 | 51798 |
| `injected-good` | 8 | — | 41.7% (25.0–50.0%) | 33.3% (25.0–50.0%) | 24 | 10585 |
| `overall` | 76 | 6.5% (3.6–10.7%) | 20.0% (15.0–25.0%) | 28.1% (26.3–30.3%) | 228 | 96139 |
