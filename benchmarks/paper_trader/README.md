# Paper-trading control plane

Stdlib-only lab for a one-thousand-dollar cash book. Three arms share one daily panel: equal-weight buy and hold, a single ungoverned momentum policy, and the full Summonr control plane (circuit breakers, Brier abstention, conformal cold start, shadow switching, somatic prune, efference copy, `@strain`).

The committed baseline is synthetic and seeded. It is not a Stooq download and it does not send brokerage orders. Compute is `0.00` CU.

```bash
python3 -m py_compile benchmarks/paper_trader/*.py
python3 -m unittest benchmarks/paper_trader/test_paper_trader.py
python3 -m benchmarks.paper_trader.cli --out benchmarks/results/paper_trader_baseline.json
```

Optional switches, both fail soft:

```bash
python3 -m benchmarks.paper_trader.cli --out benchmarks/results/paper_trader_baseline.json --fetch-stooq
python3 -m benchmarks.paper_trader.cli --out benchmarks/results/paper_trader_baseline.json --ollama-smoke
```

`--fetch-stooq` reads free daily CSVs and falls back to the seeded panel if the download is missing, short, or refused. `--ollama-smoke` posts three governance lines to `http://127.0.0.1:11434/v1` and looks for `native-marain-coder-3b-v2` or `qwen2.5-coder:7b`. If neither is loaded, the report records a skip.

## Alpaca paper

The HTTP client is pinned to `https://paper-api.alpaca.markets/v2`. Any other host, including the live Alpaca API, raises `E_INTEGRITY_VIOLATION` before a socket opens.

Put the paper key and paper secret in the process environment under `ALPACA_API_KEY` and `ALPACA_SECRET_KEY`. The client reads them at call time. It does not write them to disk and it does not copy them into errors. If either variable is absent, the call fails closed and does not open a connection.

Do not point this client at a live trading host.
