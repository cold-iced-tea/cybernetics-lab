"""Exp 61 CLI: ``inspect-slices``, ``estimate-cost``, ``run`` (mock by default), ``analyze``.

    python3 benchmarks/exp61_reasoning_levels inspect-slices
    python3 benchmarks/exp61_reasoning_levels estimate-cost --gemini-models gemini-2.5-flash \\
        --open-models Qwen/Qwen3-8B --gpu l4
    python3 benchmarks/exp61_reasoning_levels run --models gemini:gemini-2.5-flash,vllm_open:Qwen/Qwen3-8B
    python3 benchmarks/exp61_reasoning_levels analyze --rows benchmarks/.tmp/exp61/run/rows.jsonl
    python3 benchmarks/exp61_reasoning_levels estimate-cost --pilot     # pre-registered pilot preset

``run`` never spends anything unless ``--backend gemini|vllm_open`` is combined with ``--live``,
``--max-usd`` and ``--max-requests``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import analysis, datasets
from .backends import (COLAB_GPUS, COLAB_STARTUP_HOURS, PRICE_CARD, PRICE_CARD_DATE, TIERS, USD_PER_CU, ColabCost,
                       GeminiBackend, MockBackend, VLLMBackend, gemini_thinking_config, gemini_usd,
                       gemini_expected_think, gemini_max_output, EXPECTED_OUTPUT_TOKENS, ANSWER_RESERVE_TOKENS,
                       VLLM_BUDGET, EXPECTED_BUDGET_FILL, alias_tiers)
from .runner import BudgetExceeded, Checkpoint, CheckpointError, SpendGuard, atomic_write_text, head_commit_sha, run_matrix

DEFAULT_OUT = datasets.BENCH_ROOT / ".tmp" / "exp61"
DEFAULT_GEMINI = "gemini-2.5-flash,gemini-3-flash-preview"
DEFAULT_OPEN = "Qwen/Qwen3-8B"

# Pre-registered pilot preset (``--pilot``): tiers off/low/high and per-slice stratified unique-template
# item-id limits. hard_stealth 36 ids = 18 matched pairs = 3 pairs per defect class. Sized so the default
# 3-model pilot projects <= PILOT_TARGET_USD Gemini and <= PILOT_TARGET_CU Colab L4 (incl. startup)
# expected spend, under the owner's hard caps.
PILOT_TIERS = "off,low,high"
PILOT_LIMITS: dict[str, int] = {"exp56": 32, "exp55": 32, "exp57": 32, "exp14": 20, "hard_stealth": 36}
PILOT_TARGET_USD, PILOT_CAP_USD = 12.00, 15.00
PILOT_TARGET_CU, PILOT_CAP_CU = 5.00, 10.00


def _csv(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


def _price_card(path: str | None) -> dict[str, tuple[float, float]] | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    return {str(k): (float(v[0]), float(v[1])) for k, v in raw.items()}


def _colab(args: argparse.Namespace) -> ColabCost:
    return ColabCost(gpu=args.gpu, cu_per_hour=args.cu_per_hour, decode_tps=args.decode_tps,
                     prefill_tps=args.prefill_tps)


def _items(slices: Sequence[str], arms: Sequence[str] | None, limit: int | dict[str, int] | None,
           *, include_status_oracle: bool = False) -> list[datasets.Item]:
    """``limit`` is one per-slice cap, a ``{slice: cap}`` map (``--pilot``; unmapped slices uncapped), or None."""
    out: list[datasets.Item] = []
    for name in slices:
        if name == "exp56":
            sd = datasets.load_exp56(verify=True, include_status_oracle=include_status_oracle)
        else:
            sd = datasets.load_slice(name, verify=True)
        items = [it for it in sd.items if not arms or it.arm in arms]
        cap = limit.get(name) if isinstance(limit, dict) else limit
        if cap is not None:
            items = datasets.stratified_limit(items, cap)
        out.extend(items)
    return out


def _dump(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, indent=2, sort_keys=False) + "\n")


# ---- inspect-slices --------------------------------------------------------------------------


def cmd_inspect(args: argparse.Namespace) -> int:
    _dump(datasets.inspect_slices(_csv(args.slices)))
    return 0


# ---- estimate-cost ---------------------------------------------------------------------------


def estimate(slices: Sequence[str], tiers: Sequence[str], gemini_models: Sequence[str], open_models: Sequence[str],
             colab: ColabCost, price_card: dict[str, tuple[float, float]] | None = None,
             vllm_mode: str = "budget_forcing", arms: Sequence[str] | None = None,
             limit: int | dict[str, int] | None = None, *, include_status_oracle: bool = False) -> dict[str, Any]:
    items = _items(slices, arms, limit, include_status_oracle=include_status_oracle)
    unique_tids = len({(it.slice, it.template_id or it.item_id) for it in items})
    by_slice: dict[str, list[datasets.Item]] = {}
    for it in items:
        by_slice.setdefault(it.slice, []).append(it)
    rows = []
    tot = {"requests": 0, "http_calls": 0, "expected_usd": 0.0, "worst_case_usd": 0.0, "expected_cu": 0.0,
           "worst_case_cu": 0.0}
    aliased: dict[str, dict[str, str]] = {}
    for m in gemini_models:
        al = alias_tiers("gemini", m, list(tiers))
        if al:
            aliased[f"gemini:{m}"] = al
        for t in tiers:
            if t in al:
                continue
            tcfg, meta = gemini_thinking_config(m, t)
            for s, its in by_slice.items():
                pt = sum(i.est_prompt_tokens for i in its)
                n = len(its)
                exp = gemini_usd(m, pt, gemini_expected_think(m, t) * n, EXPECTED_OUTPUT_TOKENS * n, price_card)
                worst = gemini_usd(m, pt, 0, gemini_max_output(m, t) * n, price_card)
                rows.append({"backend": "gemini", "model": m, "tier": t, "slice": s, "requests": n, "http_calls": n,
                             "prompt_tokens": pt, "thinking_config": tcfg, "coerced": meta["coerced"],
                             "expected_usd": exp, "worst_case_usd": worst, "expected_cu": 0.0, "worst_case_cu": 0.0})
    for m in open_models:
        vb = VLLMBackend(m, colab=colab, mode=vllm_mode)
        for t in tiers:
            for s, its in by_slice.items():
                n = len(its)
                calls = 2 if (t != "off" and vllm_mode == "budget_forcing") else 1
                pt = sum(i.est_prompt_tokens for i in its)
                think_e = int(VLLM_BUDGET[t] * EXPECTED_BUDGET_FILL) * n
                think_w = VLLM_BUDGET[t] * n
                exp_cu = colab.cu(pt * calls + think_e * (calls - 1), think_e + EXPECTED_OUTPUT_TOKENS * n)
                worst_cu = colab.cu(pt * calls + think_w * (calls - 1), think_w + ANSWER_RESERVE_TOKENS * n)
                rows.append({"backend": "vllm_open", "model": vb.model, "tier": t, "slice": s, "requests": n,
                             "http_calls": n * calls, "prompt_tokens": pt,
                             "thinking_config": {
                                 "budget": VLLM_BUDGET[t],
                                 "enable_thinking": t != "off",
                                 "mode": vllm_mode if t != "off" else "no_think",
                                 "method": "two_call_budget_forcing" if (t != "off" and vllm_mode == "budget_forcing") else ("single_call" if t != "off" else "no_think"),
                             },
                             "coerced": False, "expected_usd": exp_cu * USD_PER_CU,
                             "worst_case_usd": worst_cu * USD_PER_CU, "expected_cu": exp_cu,
                             "worst_case_cu": worst_cu})
    for r in rows:
        for k in tot:
            tot[k] += r[k]
    startup_cu = COLAB_STARTUP_HOURS * colab.describe()["cu_per_hour"] * len(open_models)
    by_model: dict[str, dict[str, float]] = {}
    for r in rows:
        agg = by_model.setdefault(f"{r['backend']}:{r['model']}",
                                  {"requests": 0, "expected_usd": 0.0, "worst_case_usd": 0.0, "expected_cu": 0.0,
                                   "worst_case_cu": 0.0})
        for k in agg:
            agg[k] += r[k]
    return {
        "slices": list(slices), "tiers": list(tiers), "n_items": len(items),
        "n_unique_templates": unique_tids,
        "stratified_by_template_id": limit is not None,
        "limit_per_slice": limit,
        "n_items_by_slice": {s: len(its) for s, its in by_slice.items()},
        "head_commit_sha": head_commit_sha(),
        "price_card_date": PRICE_CARD_DATE,
        "gemini_price_card_usd_per_mtok": {k: list(v) for k, v in (price_card or PRICE_CARD).items()},
        "colab": colab.describe(), "colab_startup_cu": startup_cu,
        "aliased_tiers_skipped": aliased,
        "assumptions": {
            "prompt_tokens": "ceil(chars/4)+16 per request",
            "expected_thinking": f"Gemini 2.5 and open-weight: {EXPECTED_BUDGET_FILL:.0%} of the fixed budget; "
                                 "Gemini 3: typical tokens per thinkingLevel (max is a skipped alias of high)",
            "vllm_thinking": "two-call budget forcing (stop=['</think>'] then prefilled answer call) when vllm_mode=budget_forcing",
            "worst_case": "every allowed output token billed (maxOutputTokens / max_tokens)",
            "open_weight_usd": "Colab CU x USD_PER_CU (prepaid compute, not an API bill)",
        },
        "by_model": by_model,
        "totals": {**tot, "expected_cu_incl_startup": tot["expected_cu"] + startup_cu},
        "rows": rows,
    }


def _resolve_pilot(args: argparse.Namespace) -> tuple[list[str], int | dict[str, int] | None] | None:
    """Resolve (tiers, limit) from ``--pilot`` / ``--tiers`` / ``--limit-per-slice``; None on a usage error."""
    if args.pilot and args.limit_per_slice is not None:
        sys.stderr.write(f"{args.cmd}: --pilot sets per-slice limits; do not combine it with --limit-per-slice\n")
        return None
    tiers = _csv(args.tiers if args.tiers is not None else (PILOT_TIERS if args.pilot else ",".join(TIERS)))
    return tiers, (dict(PILOT_LIMITS) if args.pilot else args.limit_per_slice)


def pilot_budget(res: dict[str, Any]) -> dict[str, Any]:
    """Pilot spend check: Gemini expected USD and Colab expected CU (incl. startup) vs target and hard cap."""
    g_exp = sum(v["expected_usd"] for k, v in res["by_model"].items() if k.startswith("gemini:"))
    g_worst = sum(v["worst_case_usd"] for k, v in res["by_model"].items() if k.startswith("gemini:"))
    cu_exp = res["totals"]["expected_cu_incl_startup"]
    cu_worst = res["totals"]["worst_case_cu"] + res["colab_startup_cu"]
    return {
        "limits_per_slice": dict(PILOT_LIMITS), "tiers": _csv(PILOT_TIERS),
        "gemini_expected_usd": g_exp, "gemini_worst_case_usd": g_worst,
        "gemini_target_usd": PILOT_TARGET_USD, "gemini_cap_usd": PILOT_CAP_USD,
        "colab_expected_cu_incl_startup": cu_exp, "colab_worst_case_cu_incl_startup": cu_worst,
        "colab_target_cu": PILOT_TARGET_CU, "colab_cap_cu": PILOT_CAP_CU,
        "within_target": g_exp <= PILOT_TARGET_USD and cu_exp <= PILOT_TARGET_CU,
        "note": f"live pilot must still pass --max-usd <= {PILOT_CAP_USD:.2f}; SpendGuard halts before the "
                "worst-case projection of the next request would breach it",
    }


def cmd_estimate(args: argparse.Namespace) -> int:
    resolved = _resolve_pilot(args)
    if resolved is None:
        return 2
    tiers, limit = resolved
    res = estimate(_csv(args.slices), tiers, _csv(args.gemini_models), _csv(args.open_models),
                   _colab(args), _price_card(args.price_file), args.vllm_mode,
                   _csv(args.arms) if args.arms else None, limit,
                   include_status_oracle=getattr(args, "include_status_oracle", False))
    if args.pilot:
        res["pilot"] = pilot_budget(res)
    if not args.rows:
        res.pop("rows")
    _dump(res)
    return 0


# ---- run -------------------------------------------------------------------------------------


def build_backends(args: argparse.Namespace) -> list[Any]:
    models = _csv(args.models)
    if not models:
        raise SystemExit("run: --models is empty")
    pc = _price_card(args.price_file)
    if args.backend == "mock":
        return [MockBackend(m, seed=args.seed, colab=_colab(args), price_card=pc) for m in models]
    if args.backend == "gemini":
        return [GeminiBackend(m.split(":", 1)[-1], api_key_env=args.api_key_env,
                              base_url=args.base_url or "https://generativelanguage.googleapis.com/v1beta",
                              price_card=pc) for m in models]
    return [VLLMBackend(m.split(":", 1)[-1], base_url=args.base_url or "http://127.0.0.1:18500/v1/chat/completions",
                        mode=args.vllm_mode, colab=_colab(args)) for m in models]


def cmd_run(args: argparse.Namespace) -> int:
    if args.mock and args.backend != "mock":
        sys.stderr.write(f"run: --mock contradicts --backend {args.backend}\n")
        return 2
    if args.backend == "mock":
        if args.live:
            sys.stderr.write("run: --live has no meaning with --backend mock (the mock never spends)\n")
            return 2
    else:
        missing = [f for f, v in (("--live", args.live), ("--max-usd", args.max_usd is not None),
                                  ("--max-requests", args.max_requests is not None)) if not v]
        if missing:
            sys.stderr.write(f"run: --backend {args.backend} spends real money/CU; refusing without {' '.join(missing)}\n")
            return 2
        if args.max_usd < 0 or args.max_requests < 0:
            sys.stderr.write("run: caps must be non-negative\n")
            return 2
    resolved = _resolve_pilot(args)
    if resolved is None:
        return 2
    tiers, limit = resolved
    for t in tiers:
        if t not in TIERS:
            sys.stderr.write(f"run: unknown tier {t!r}\n")
            return 2
    if args.pilot and args.backend == "gemini" and args.max_usd > PILOT_CAP_USD:
        sys.stderr.write(f"run: --pilot caps Gemini spend at ${PILOT_CAP_USD:.2f}; lower --max-usd\n")
        return 2
    items = _items(_csv(args.slices), _csv(args.arms) if args.arms else None, limit,
                   include_status_oracle=getattr(args, "include_status_oracle", False))
    backends = build_backends(args)
    out = Path(args.out)
    try:
        ck = Checkpoint(out / "rows.jsonl", resume=args.resume, commit_every=500 if args.backend == "mock" else 1)
    except CheckpointError as e:
        sys.stderr.write(f"run: {e}\n")
        return 2
    prior = list(ck.rows)
    guard = SpendGuard(max_usd=args.max_usd, max_requests=args.max_requests,
                       spent_usd=sum(r.get("est_usd", 0.0) for r in prior),
                       requests=len(prior))  # caps are cumulative across --resume
    summary = run_matrix(items, backends, tiers, ck, guard, seed=args.seed)
    info = {
        "backend": args.backend, "live": bool(args.live), "simulated": args.backend == "mock",
        "head_commit_sha": head_commit_sha(), "price_card_date": PRICE_CARD_DATE,
        "models": [b.label for b in backends], "tiers": tiers,
        "slices": _csv(args.slices), "items_per_tier": len(items), "pilot": bool(args.pilot),
        "unique_templates_per_tier": len({(it.slice, it.template_id or it.item_id) for it in items}),
        **summary.as_dict(),
        "rows_path": datasets.rel(ck.path),
    }
    if args.backend == "mock":
        info["mock_banner"] = "MOCK_NON_RESULT: deterministic offline simulator output; not a real model measurement."
    atomic_write_text(out / "run_summary.json", json.dumps(info, indent=2) + "\n")
    _dump(info)
    return 3 if summary.halted else 0


# ---- analyze ---------------------------------------------------------------------------------


def cmd_analyze(args: argparse.Namespace) -> int:
    rows = analysis.load_rows(Path(args.rows))
    res = analysis.analyze(rows, tau=args.tau)
    out = Path(args.out) if args.out else Path(args.rows).parent
    atomic_write_text(out / "results.json", json.dumps(res, indent=2, sort_keys=False) + "\n")
    atomic_write_text(out / "report.md", analysis.render_markdown(res))
    _dump({"rows": len(rows), "cells": len(res["cells"]), "results": datasets.rel(out / "results.json"),
           "report": datasets.rel(out / "report.md")})
    return 0


# ---- parser ----------------------------------------------------------------------------------


def _common_cost_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--gpu", default="l4", choices=sorted(COLAB_GPUS))
    p.add_argument("--cu-per-hour", type=float, default=None)
    p.add_argument("--decode-tps", type=float, default=None, help="aggregate vLLM decode tokens/s")
    p.add_argument("--prefill-tps", type=float, default=None)
    p.add_argument("--price-file", default=None, help='JSON {"model-prefix": [usd_in_per_mtok, usd_out_per_mtok]}')
    p.add_argument("--vllm-mode", default="budget_forcing", choices=["budget_forcing", "single"])


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="exp61_reasoning_levels", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    all_slices = ",".join(datasets.SLICE_NAMES)
    all_tiers = ",".join(TIERS)

    p = sub.add_parser("inspect-slices", help="read-only slice inventory + SHA-256 verification")
    p.add_argument("--slices", default=all_slices)
    p.set_defaults(func=cmd_inspect)

    pilot_help = (f"pre-registered pilot: tiers {PILOT_TIERS} (unless --tiers) and per-slice stratified limits "
                  f"{PILOT_LIMITS}")
    p = sub.add_parser("estimate-cost", help="request counts + projected USD / CU ($0, no network)")
    p.add_argument("--slices", default=all_slices)
    p.add_argument("--tiers", default=None, help=f"default {all_tiers} ({PILOT_TIERS} with --pilot)")
    p.add_argument("--pilot", action="store_true", help=pilot_help)
    p.add_argument("--arms", default=None)
    p.add_argument("--gemini-models", default=DEFAULT_GEMINI)
    p.add_argument("--open-models", default=DEFAULT_OPEN)
    p.add_argument("--limit-per-slice", type=int, default=None,
                   help="max item ids per slice, stratified by unique template_id first")
    p.add_argument("--include-status-oracle", action="store_true",
                   help="include Exp 56 diagnostic status_oracle arm (never labeled marain_scry)")
    p.add_argument("--rows", action="store_true", help="include the per (model, tier, slice) rows")
    _common_cost_flags(p)
    p.set_defaults(func=cmd_estimate)

    p = sub.add_parser("run", help="run the matrix (mock unless --backend X --live --max-usd --max-requests)")
    p.add_argument("--backend", default="mock", choices=["mock", "gemini", "vllm_open"])
    p.add_argument("--mock", action="store_true", help="assert the $0 deterministic mock backend (the default)")
    p.add_argument("--models", default="gemini:gemini-2.5-flash,vllm_open:Qwen/Qwen3-8B",
                   help="mock: '<gemini|vllm_open>:<id>' list; gemini/vllm_open: model ids")
    p.add_argument("--slices", default=all_slices)
    p.add_argument("--tiers", default=None, help=f"default {all_tiers} ({PILOT_TIERS} with --pilot)")
    p.add_argument("--pilot", action="store_true", help=pilot_help)
    p.add_argument("--arms", default=None)
    p.add_argument("--limit-per-slice", type=int, default=None,
                   help="max item ids per slice, stratified by unique template_id first")
    p.add_argument("--include-status-oracle", action="store_true",
                   help="include Exp 56 diagnostic status_oracle arm (never labeled marain_scry)")
    p.add_argument("--out", default=str(DEFAULT_OUT / "run"))
    p.add_argument("--resume", action="store_true")
    p.add_argument("--live", action="store_true", help="required for any spending backend")
    p.add_argument("--max-usd", type=float, default=None)
    p.add_argument("--max-requests", type=int, default=None)
    p.add_argument("--api-key-env", default="GEMINI_API_KEY", help="NAME of the env var holding the key")
    p.add_argument("--base-url", default=None)
    p.add_argument("--seed", type=int, default=61)
    _common_cost_flags(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("analyze", help="McNemar tables, overthinking trap, 2x2, TBR/ECE, Pareto")
    p.add_argument("--rows", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--tau", type=float, default=analysis.TAU)
    p.set_defaults(func=cmd_analyze)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (datasets.LeakageError, BudgetExceeded) as e:
        sys.stderr.write(f"{type(e).__name__}: {e}\n")
        return 4


if __name__ == "__main__":
    sys.exit(main())
