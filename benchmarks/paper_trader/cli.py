"""Offline paper-trader command line.

    python3 -m benchmarks.paper_trader.cli --out benchmarks/results/paper_trader_baseline.json

The default path spends 0.00 CU and does not open a socket. ``--fetch-stooq``
and ``--ollama-smoke`` are optional and both fail soft.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.error
import urllib.request

from benchmarks.paper_trader.control_plane import homeostat
from benchmarks.paper_trader.simulator import run_experiment

OLLAMA_ROOT = "http://127.0.0.1:11434/v1"
OLLAMA_MODELS = ("native-marain-coder-3b-v2", "qwen2.5-coder:7b")
SAMPLE_FRAMES = (
    "@ok/0.3 task=paper_day regime=bull_trend act=PETITION reason=brier_abstain",
    "@ok/0.3 task=paper_day regime=drawdown_shock act=PETITION reason=daily_freeze",
    "@ok/0.3 task=paper_day regime=recovery act=ASSERT reason=allocate",
)


def _pick_model(names: list[str]) -> str | None:
    for wanted in OLLAMA_MODELS:
        for name in names:
            if name == wanted or name.startswith(wanted + ":"):
                return name
    return None


def _ollama_json(method: str, path: str, payload: dict | None, timeout: float):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(OLLAMA_ROOT + path, data=data, method=method)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ollama_smoke() -> dict:
    """Three local frames. Skip cleanly when the daemon or the model is absent."""
    try:
        listed = _ollama_json("GET", "/models", None, 2.0)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return {"status": "skipped", "reason": "ollama_unavailable", "compute_units": "0.00"}
    names: list[str] = []
    for item in listed.get("data", []) if isinstance(listed, dict) else []:
        if isinstance(item, dict):
            label = item.get("id") or item.get("name") or ""
            if label:
                names.append(str(label))
    model = _pick_model(names)
    if model is None:
        return {
            "status": "skipped",
            "reason": "model_unavailable",
            "compute_units": "0.00",
        }
    frames = []
    for frame in SAMPLE_FRAMES:
        body = {
            "model": model,
            "temperature": 0,
            "max_tokens": 32,
            "messages": [
                {
                    "role": "user",
                    "content": "Reply with the single act token from this governance line: " + frame,
                }
            ],
        }
        try:
            reply = _ollama_json("POST", "/chat/completions", body, 20.0)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            return {
                "status": "skipped",
                "reason": "ollama_unavailable",
                "model": model,
                "compute_units": "0.00",
            }
        text = ""
        choices = reply.get("choices") if isinstance(reply, dict) else None
        if isinstance(choices, list) and choices:
            message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
            text = str(message.get("content", "")) if isinstance(message, dict) else ""
        frames.append(
            {
                "chars": len(text),
                "empty": text.strip() == "",
                "digest16": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
            }
        )
    return {
        "status": "ok",
        "model": model,
        "frames": frames,
        "compute_units": "0.00",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Summonr paper-trading control-plane lab (0.00 CU)")
    parser.add_argument("--out", required=True, help="Path for the JSON report")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--fetch-stooq",
        action="store_true",
        help="Try free Stooq CSVs. On failure, use the seeded offline panel.",
    )
    parser.add_argument(
        "--ollama-smoke",
        action="store_true",
        help="Score three local governance frames at 127.0.0.1. Skip if no model.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    document = run_experiment(seed=args.seed, fetch_stooq=args.fetch_stooq)
    if args.ollama_smoke:
        document["ollama_smoke"] = ollama_smoke()
    homeostat().atomic_write_json(args.out, document)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
