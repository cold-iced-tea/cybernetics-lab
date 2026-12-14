#!/usr/bin/env python3
"""Exp 56r local-Ollama runner. Phase 1 is $0. No Colab, no gpu-broker, no paid API.

Prepare (no model call) writes preregistration.json, including power at the
frozen n. The run refuses to start unless that file matches the dataset and
the lab notebook already quotes the dataset sha and the seed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
_BENCH = _REPO / "benchmarks"
for entry in (str(_PKG), str(_BENCH)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from analyze import (  # noqa: E402
    PRIMARY_MODEL,
    SECONDARY_MODELS,
    analyze_model,
    join_rows,
    secondary_table,
)
from leakcheck import assert_prompts_clean  # noqa: E402
from power import simulate_power  # noqa: E402
from prompts import SYSTEM_RUBRIC, prompts_for  # noqa: E402
from score import exact_hit, parse_verdict, soc_hit  # noqa: E402

DATASET = _PKG / "dataset.jsonl"
PREREG = _PKG / "preregistration.json"
NOTEBOOK = _BENCH / "LAB-NOTEBOOK.md"
RESULTS = _BENCH / "results" / "exp56r_deleaked.json"
ROWS = _BENCH / "results" / "exp56r_deleaked_rows.jsonl"
STATUS = _PKG / "run_status.json"
OLLAMA = "http://127.0.0.1:11434/api/chat"

SEED = 56056
TEMPERATURE = 0.0
MODELS = (PRIMARY_MODEL, *SECONDARY_MODELS)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_items() -> list[dict[str, Any]]:
    items = []
    with DATASET.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                items.append(json.loads(line))
    return items


def dataset_sha() -> str:
    import hashlib
    return hashlib.sha256(DATASET.read_bytes()).hexdigest()


def write_status(**fields: Any) -> None:
    payload = {"updated": _now(), **fields}
    STATUS.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


def prepare(items: list[dict[str, Any]]) -> dict[str, Any]:
    prompts = []
    for item in items:
        built = prompts_for(item["diff"])
        for arm, text in built.items():
            prompts.append((f"{item['item_id']}:{arm}", item["gold"], SYSTEM_RUBRIC + "\n" + text))
    assert_prompts_clean(prompts)
    n = len(items)
    n_eff = len({it["cluster_id"] for it in items})
    print(f"simulating power at n={n}", flush=True)
    power_n = simulate_power(n)
    power_neff = simulate_power(n_eff)
    prereg = {
        "experiment": "exp56r_deleaked",
        "registered_at": _now(),
        "seed": SEED,
        "temperature": TEMPERATURE,
        "primary_model": PRIMARY_MODEL,
        "other_models": list(SECONDARY_MODELS),
        "primary_endpoint": (
            "exact accuracy, Marain minus prose, on qwen2.5-coder:7b, "
            "paired by item, both arms decided; two-sided exact McNemar, alpha 0.05"
        ),
        "wilson": "95% Wilson interval on each arm's exact accuracy over the paired-complete items",
        "secondary_family": [
            "exact_delta_3b_v2",
            "exact_delta_7b_v2",
            "exact_delta_7b_v3",
            "abstain_delta_base_7b",
            "soc_delta_base_7b",
        ],
        "bh": "Benjamini-Hochberg within the secondary family only. The primary is not in the family.",
        "null_rule": "primary p >= 0.05 is a null, including a point estimate away from zero",
        "undecided": "empty, transport error, or ambiguous parse; excluded; not counted as INQUEST",
        "shutter": "none",
        "system_rubric": SYSTEM_RUBRIC,
        "dataset_sha256": dataset_sha(),
        "n": n,
        "n_eff": n_eff,
        "holdout_overlap": 0,
        "power_primary_at_n": power_n,
        "power_same_alternative_at_n_eff": power_neff,
        "usd": 0,
        "cu": 0,
        "backend": "local ollama only",
    }
    PREREG.write_text(json.dumps(prereg, indent=2) + "\n", encoding="utf-8")
    write_status(phase="preregistered", n=n, n_eff=n_eff, power=power_n["power"])
    return prereg


def notebook_quotes_prereg(prereg: dict[str, Any]) -> bool:
    if not NOTEBOOK.is_file():
        return False
    text = NOTEBOOK.read_text(encoding="utf-8")
    sha = prereg["dataset_sha256"]
    return sha in text and str(SEED) in text and "Exp 56r" in text


def ollama_tags() -> set[str]:
    req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    names = set()
    for row in body.get("models", []):
        name = row.get("name") or ""
        names.add(name)
        names.add(name.split(":")[0] if ":" in name else name)
        if not name.endswith(":latest"):
            names.add(name + ":latest")
    return names


def model_present(tags: set[str], model: str) -> bool:
    if model in tags:
        return True
    if ":" not in model and f"{model}:latest" in tags:
        return True
    return False


def chat(model: str, user: str) -> tuple[str, int, str | None]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_RUBRIC},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "keep_alive": "30m",
        "options": {
            "temperature": TEMPERATURE,
            "seed": SEED,
            "num_predict": 96,
            "num_ctx": 4096,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    last_error = "transport"
    for attempt in range(3):
        req = urllib.request.Request(OLLAMA, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = (body.get("message") or {}).get("content") or ""
            tokens = int(body.get("prompt_eval_count") or 0) + int(body.get("eval_count") or 0)
            return text, tokens, None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as exc:
            last_error = type(exc).__name__
            time.sleep(1.5 * (attempt + 1))
    return "", 0, last_error


def load_done_keys() -> set[tuple[str, str, str]]:
    done: set[tuple[str, str, str]] = set()
    if not ROWS.is_file():
        return done
    with ROWS.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            done.add((row["model"], row["arm"], row["item_id"]))
    return done


def append_row(row: dict[str, Any]) -> None:
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with ROWS.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=True) + "\n")


def run_arm(model: str, arm: str, items: list[dict[str, Any]], done: set[tuple[str, str, str]]) -> str:
    """Return 'ok' or 'stopped'. Stops the arm when errors exceed 20% after 25 calls."""
    errors = 0
    calls = 0
    for index, item in enumerate(items, start=1):
        key = (model, arm, item["item_id"])
        if key in done:
            continue
        user = prompts_for(item["diff"])[arm]
        # Leak check is per prompt as well as the batch check in prepare.
        from leakcheck import leak_hits
        if leak_hits(SYSTEM_RUBRIC + "\n" + user, item["gold"]):
            write_status(phase="failed", model=model, arm=arm, reason="leak check")
            raise RuntimeError(f"leak check failed at call time for {item['item_id']} {arm}")
        started = time.perf_counter()
        text, tokens, error = chat(model, user)
        verdict, how = parse_verdict(text) if not error else (None, "error")
        calls += 1
        if error or verdict is None and how == "error":
            errors += 1
        row = {
            "model": model,
            "arm": arm,
            "item_id": item["item_id"],
            "gold": item["gold"],
            "source": item["source"],
            "cluster_id": item["cluster_id"],
            "verdict": verdict,
            "parse": how,
            "error": error,
            "tokens": tokens,
            "wall_s": round(time.perf_counter() - started, 3),
            "exact": bool(verdict) and exact_hit(verdict, item["gold"]),
            "soc": bool(verdict) and soc_hit(verdict, item["gold"]),
            "response": (text or "")[:400],
            "recorded_at": _now(),
        }
        append_row(row)
        done.add(key)
        if index % 20 == 0 or index == len(items):
            write_status(phase="running", model=model, arm=arm, index=index, n=len(items), errors=errors)
            print(f"{model} {arm} {index}/{len(items)} errors={errors}", flush=True)
        if calls >= 25 and errors / calls > 0.20:
            write_status(phase="arm_stopped", model=model, arm=arm, errors=errors, calls=calls)
            print(f"STOP {model} {arm} error_rate={errors}/{calls}", flush=True)
            return "stopped"
    return "ok"


def load_calls() -> list[dict[str, Any]]:
    calls = []
    if not ROWS.is_file():
        return calls
    with ROWS.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                calls.append(json.loads(line))
    return calls


def write_summary(prereg: dict[str, Any], items: list[dict[str, Any]], stopped: dict[str, str]) -> dict[str, Any]:
    calls = load_calls()
    by_model = {}
    for model in MODELS:
        if model in stopped:
            by_model[model] = {"stopped": True, "reason": stopped[model]}
            continue
        joined = join_rows(items, calls, model)
        if len(joined) != len(items):
            by_model[model] = {"stopped": True, "reason": f"incomplete {len(joined)}/{len(items)}"}
            continue
        by_model[model] = analyze_model(joined)
        by_model[model]["stopped"] = False
    finished_n = None
    primary = by_model.get(PRIMARY_MODEL) or {}
    if primary and not primary.get("stopped"):
        finished_n = int(primary["n_paired_decided"])
    power_finished = simulate_power(finished_n) if finished_n else None
    summary = {
        "experiment": "exp56r_deleaked",
        "recorded_at": _now(),
        "usd": 0,
        "cu": 0,
        "scrub_status": "PENDING",
        "preregistration_sha256": __import__("hashlib").sha256(PREREG.read_bytes()).hexdigest(),
        "dataset_sha256": prereg["dataset_sha256"],
        "n": prereg["n"],
        "n_eff": prereg["n_eff"],
        "holdout_overlap": 0,
        "seed": SEED,
        "temperature": TEMPERATURE,
        "power_before_run": prereg["power_primary_at_n"],
        "power_at_finished_n": power_finished,
        "models": by_model,
        "secondaries": secondary_table(by_model),
        "primary_model": PRIMARY_MODEL,
        "leak_check": "PASS",
    }
    RESULTS.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true", help="write preregistration and exit; no model call")
    parser.add_argument("--summarize", action="store_true", help="rewrite the summary from rows; no model call")
    args = parser.parse_args()
    items = load_items()
    if args.prepare:
        if PREREG.is_file():
            existing = json.loads(PREREG.read_text(encoding="utf-8"))
            if existing.get("dataset_sha256") == dataset_sha() and existing.get("seed") == SEED:
                print("preregistration already frozen", flush=True)
                print(json.dumps({"n": existing["n"], "n_eff": existing["n_eff"], "power": existing["power_primary_at_n"]["power"]}, indent=2))
                return 0
            raise RuntimeError("preregistration.json exists for a different dataset; refusing to overwrite")
        prereg = prepare(items)
        print(json.dumps({"n": prereg["n"], "n_eff": prereg["n_eff"], "power": prereg["power_primary_at_n"]["power"], "power_neff": prereg["power_same_alternative_at_n_eff"]["power"]}, indent=2))
        return 0
    if not PREREG.is_file():
        raise RuntimeError("missing preregistration.json; run --prepare and record it in the notebook first")
    prereg = json.loads(PREREG.read_text(encoding="utf-8"))
    if prereg.get("dataset_sha256") != dataset_sha():
        raise RuntimeError("dataset sha does not match the frozen preregistration")
    if args.summarize:
        write_summary(prereg, items, {})
        return 0
    if not notebook_quotes_prereg(prereg):
        raise RuntimeError("LAB-NOTEBOOK.md does not yet quote the frozen dataset sha and seed")
    # Batch leak check again, immediately before the first model call.
    batch = []
    for item in items:
        for arm, text in prompts_for(item["diff"]).items():
            batch.append((f"{item['item_id']}:{arm}", item["gold"], SYSTEM_RUBRIC + "\n" + text))
    assert_prompts_clean(batch)
    tags = ollama_tags()
    done = load_done_keys()
    stopped: dict[str, str] = {}
    for model in MODELS:
        if not model_present(tags, model):
            stopped[model] = "tag missing"
            print(f"STOP {model} tag missing", flush=True)
            if model == PRIMARY_MODEL:
                write_summary(prereg, items, stopped)
                return 1
            continue
        if model in stopped:
            continue
        for arm in ("prose", "marain"):
            state = run_arm(model, arm, items, done)
            if state != "ok":
                stopped[model] = f"{arm} error rate"
                break
    summary = write_summary(prereg, items, stopped)
    write_status(phase="done", primary_stopped=PRIMARY_MODEL in stopped)
    primary = summary["models"].get(PRIMARY_MODEL, {})
    if primary.get("stopped"):
        print("PRIMARY STOPPED", flush=True)
        return 1
    exact = primary["exact"]
    print(
        f"PRIMARY prose {exact['prose']['k']}/{exact['prose']['n']} "
        f"marain {exact['marain']['k']}/{exact['marain']['n']} "
        f"p={exact['p_value']} null={primary['null_exact']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
