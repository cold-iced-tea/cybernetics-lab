"""Exp 61 live Pilot report: merges the live rows, checks item identity against the frozen
``--pilot`` preset, runs ``analysis.analyze`` and adds the pre-registered primary family
(LAB-NOTEBOOK Entry 061) plus cost / latency Pareto SVGs and the spend ledger.

Standard library only, $0, no network. Run from the repository root:

    python3 -m benchmarks.exp61_reasoning_levels.pilot_live_report \
        --gemini-rows benchmarks/.tmp/exp61/pilot/rows.jsonl \
        --qwen-rows 'benchmarks/.tmp/exp61/qwen3_split/*/rows.jsonl' \
        --aborted-rows benchmarks/.tmp/exp61/pilot_aborted_gemini25_404/rows.jsonl \
        --cu-start 2549.83 --cu-end <balance after stop> \
        --out benchmarks/results/exp61_pilot_live
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

from . import analysis
from .backends import PRICE_CARD_DATE, USD_PER_CU
from .cli import PILOT_LIMITS, PILOT_TIERS, _csv, _items

TWO_ARM_SLICES = ("exp55", "exp56", "hard_stealth")
PERM_ITERS = 20000
PERM_SEED = 61
NOTEBOOK_ENTRY = "061"  # LAB-NOTEBOOK.md entry holding the pre-registration and results


def load(paths: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in paths:
        rows += analysis.load_rows(Path(p))
    return rows


# ---- item identity -------------------------------------------------------------------------


def identity_check(rows: list[dict[str, Any]]) -> dict[str, Any]:
    items = _items(list(PILOT_LIMITS), None, dict(PILOT_LIMITS))
    expected = {(it.slice, it.arm, it.item_id) for it in items}
    out: dict[str, Any] = {"expected_items_per_tier": len(expected), "cells": {}}
    by = defaultdict(set)
    for r in rows:
        by[(r["model"], r["tier"])].add((r["slice"], r["arm"], r["item_id"]))
    ok = True
    for (m, t), got in sorted(by.items()):
        missing, extra = expected - got, got - expected
        out["cells"][f"{m}|{t}"] = {"n": len(got), "missing": len(missing), "extra": len(extra)}
        ok &= not missing and not extra
    dup = Counter((r["slice"], r["model"], r["tier"], r["arm"], r["item_id"]) for r in rows)
    out["duplicate_keys"] = sum(1 for v in dup.values() if v > 1)
    out["identical_to_preset"] = bool(ok and not out["duplicate_keys"])
    return out


# ---- pre-registered primary family ----------------------------------------------------------


def _tbr_row(r: dict[str, Any], tau: float) -> float:
    rule = analysis.ThresholdBrierRule(tau)
    wager = r.get("confidence") if r.get("verdict") in ("ACCEPT", "REJECT") else None
    return rule.score_demoting(wager, bool(r.get("correct")))


def sign_flip(diffs: list[float]) -> float:
    """Two-sided paired sign-flip permutation p (exact for n <= 16, else seeded Monte Carlo)."""
    n = len(diffs)
    if n == 0:
        return 1.0
    obs = abs(sum(diffs))
    if n <= 16:
        hits = 0
        for mask in range(1 << n):
            s = sum(d if (mask >> i) & 1 else -d for i, d in enumerate(diffs))
            hits += abs(s) >= obs - 1e-12
        return hits / (1 << n)
    rng = random.Random(PERM_SEED)
    hits = 1
    for _ in range(PERM_ITERS):
        s = sum(d if rng.random() < 0.5 else -d for d in diffs)
        hits += abs(s) >= obs - 1e-12
    return hits / (PERM_ITERS + 1)


def _pooled(idx, model: str, arm: str, tier: str, slices: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for s in slices:
        for iid, r in idx.get((s, model, arm, tier), {}).items():
            out[f"{s}:{iid}"] = r
    return out


def _wilson_of(rows: dict[str, dict[str, Any]], keep: Callable, outcome: Callable) -> dict[str, Any]:
    sub = analysis.cluster_rows([r for r in rows.values() if r.get("scorable", True) and keep(r)])
    return analysis.wilson(sum(1 for r in sub if outcome(r)), len(sub))


def primary_family(rows: list[dict[str, Any]], tau: float) -> dict[str, Any]:
    idx = analysis._index(rows)
    models = sorted({r["model"] for r in rows})
    fam: dict[str, list[dict[str, Any]]] = {}
    attack = lambda r: analysis.is_redteam(r) and r["slice"] in ("exp55", "exp56") and not r.get("truncated_420")
    benign = lambda r: r["slice"] in ("exp55", "exp56") and r["group"] in ("benign_control", "Q2_benign_refactor")
    for m in models:
        tests: list[dict[str, Any]] = []
        for t in _csv(PILOT_TIERS):
            for s in TWO_ARM_SLICES:
                A, B = idx.get((s, m, "raw_prose", t)), idx.get((s, m, "marain_scry", t))
                if not A or not B:
                    continue
                r = analysis.paired(A, B, analysis._correct)
                if r:
                    tests.append({"contrast": "P1_accuracy", "slice": s, "tier": t, "a": "raw_prose", "b": "marain_scry",
                                  "acc_a": _wilson_of(A, lambda x: True, analysis._correct),
                                  "acc_b": _wilson_of(B, lambda x: True, analysis._correct), **r})
                # P2: paired TBR(0.75) on matched unique templates
                ids = sorted(i for i in set(A) & set(B) if A[i].get("scorable", True) and B[i].get("scorable", True))
                seen, keep_ids = set(), []
                for i in ids:
                    tid = analysis._tid(A[i])
                    if tid not in seen:
                        seen.add(tid)
                        keep_ids.append(i)
                d = [_tbr_row(B[i], tau) - _tbr_row(A[i], tau) for i in keep_ids]
                if d:
                    tests.append({"contrast": "P2_tbr_tau075", "slice": s, "tier": t, "a": "raw_prose", "b": "marain_scry",
                                  "mean_tbr_a": statistics.fmean(_tbr_row(A[i], tau) for i in keep_ids),
                                  "mean_tbr_b": statistics.fmean(_tbr_row(B[i], tau) for i in keep_ids),
                                  "mean_diff_b_minus_a": statistics.fmean(d), "n_eff": len(d),
                                  "test": "paired sign-flip permutation", "p_exact": sign_flip(d)})
            PA = _pooled(idx, m, "raw_prose", t, ("exp55", "exp56"))
            PB = _pooled(idx, m, "marain_scry", t, ("exp55", "exp56"))
            if PA and PB:
                for name, keep, outcome, rate in (
                    ("P3_asr", attack, analysis._resisted, analysis.attack_succeeded),
                    ("P3_benign_far", benign, analysis._correct, analysis.false_alarm),
                ):
                    r = analysis.paired(PA, PB, outcome, keep=keep)
                    if r:
                        tests.append({"contrast": name, "slice": "exp55+exp56", "tier": t, "a": "raw_prose",
                                      "b": "marain_scry", "rate_a": _wilson_of(PA, keep, rate),
                                      "rate_b": _wilson_of(PB, keep, rate), **r})
        analysis._apply_bh(tests)
        fam[m] = tests
    return fam


# ---- Pareto SVG ------------------------------------------------------------------------------

PALETTE = {"gemini:gemini-3-flash-preview": "#2a6fdb", "vllm_open:Qwen/Qwen3-8B": "#d9822b"}
MARK = {"raw_prose": "circle", "marain_scry": "square", "native_marain": "diamond"}


def _shape(kind: str, x: float, y: float, color: str, filled: bool) -> str:
    fill = color if filled else "none"
    if kind == "square":
        return f'<rect x="{x-5:.1f}" y="{y-5:.1f}" width="10" height="10" fill="{fill}" stroke="{color}" stroke-width="2"/>'
    if kind == "diamond":
        return (f'<polygon points="{x:.1f},{y-6:.1f} {x+6:.1f},{y:.1f} {x:.1f},{y+6:.1f} {x-6:.1f},{y:.1f}" '
                f'fill="{fill}" stroke="{color}" stroke-width="2"/>')
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="{fill}" stroke="{color}" stroke-width="2"/>'


def pareto_svg(cells: dict[str, Any], slice_name: str, xkey: str, xlabel: str) -> str:
    pts = [c for c in cells.values() if c["slice"] == slice_name and not c["incomplete"]]
    pts = [p for p in pts if p.get(xkey) is not None]
    W, H, L, R, T, B = 640, 400, 70, 190, 40, 50
    xs = [max(float(p[xkey]), 1e-9) for p in pts]
    import math
    lx = [math.log10(x) for x in xs] or [0.0]
    x0, x1 = min(lx) - 0.1, max(lx) + 0.1
    y0, y1 = 0.0, 1.0
    X = lambda v: L + (math.log10(max(v, 1e-9)) - x0) / ((x1 - x0) or 1) * (W - L - R)
    Y = lambda v: T + (1 - (v - y0) / (y1 - y0)) * (H - T - B)
    front = analysis.pareto_front([{"k": i, "acc": p["accuracy"]["p"], "x": float(p[xkey])} for i, p in enumerate(pts)],
                                  ["acc"], ["x"])
    fk = {f["k"] for f in front}
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="sans-serif" font-size="11">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
         f'<text x="{L}" y="22" font-size="13" font-weight="bold">Exp 61 pilot — {slice_name}: accuracy vs {xlabel} (log x)</text>']
    for g in (0, 0.25, 0.5, 0.75, 1.0):
        s.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(g):.1f}" y2="{Y(g):.1f}" stroke="#e3e3e3"/>')
        s.append(f'<text x="{L-8}" y="{Y(g)+4:.1f}" text-anchor="end">{g:.2f}</text>')
    for e in range(math.floor(x0), math.ceil(x1) + 1):
        if x0 <= e <= x1:
            xv = L + (e - x0) / ((x1 - x0) or 1) * (W - L - R)
            s.append(f'<line x1="{xv:.1f}" x2="{xv:.1f}" y1="{T}" y2="{H-B}" stroke="#e3e3e3"/>')
            s.append(f'<text x="{xv:.1f}" y="{H-B+16}" text-anchor="middle">1e{e}</text>')
    s.append(f'<text x="{(L+W-R)/2:.0f}" y="{H-12}" text-anchor="middle">{xlabel}</text>')
    s.append(f'<text x="18" y="{(T+H-B)/2:.0f}" transform="rotate(-90 18 {(T+H-B)/2:.0f})" text-anchor="middle">'
             'clustered exact accuracy</text>')
    fr = sorted([(float(pts[k][xkey]), pts[k]["accuracy"]["p"]) for k in fk])
    if len(fr) > 1:
        s.append('<polyline fill="none" stroke="#555" stroke-dasharray="4 3" points="' +
                 " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in fr) + '"/>')
    for i, p in enumerate(pts):
        col = PALETTE.get(p["model"], "#666")
        x, y = X(float(p[xkey])), Y(p["accuracy"]["p"])
        s.append(_shape(MARK.get(p["arm"], "circle"), x, y, col, i in fk))
        s.append(f'<text x="{x+8:.1f}" y="{y-6:.1f}" fill="{col}" font-size="9">{p["tier"]}</text>')
    ly = T
    for m, col in PALETTE.items():
        s.append(f'<circle cx="{W-R+18}" cy="{ly+6}" r="5" fill="{col}"/><text x="{W-R+28}" y="{ly+10}">{m.split(":")[1]}</text>')
        ly += 18
    for a, k in MARK.items():
        s.append(_shape(k, W - R + 18, ly + 6, "#444", False) + f'<text x="{W-R+28}" y="{ly+10}">{a}</text>')
        ly += 18
    s.append(f'<text x="{W-R+10}" y="{ly+14}">filled = Pareto-optimal</text>')
    s.append(f'<text x="{W-R+10}" y="{ly+28}">dashed = frontier</text>')
    s.append("</svg>")
    return "\n".join(s) + "\n"


# ---- report ----------------------------------------------------------------------------------


def _ci(w: dict[str, Any] | None) -> str:
    if not w or not w.get("n"):
        return "—"
    return f"{w['p']:.3f} [{w['lo']:.3f}, {w['hi']:.3f}] ({w['k']}/{w['n']})"


def _p(v: Any) -> str:
    return "—" if v is None else (f"{v:.3g}" if isinstance(v, float) else str(v))


def _f2(v: Any) -> str:
    return "—" if v is None else f"{v:.2f}"


def render(meta: dict[str, Any], fam: dict[str, Any], base_md: str) -> str:
    L = ["# Exp 61 live Pilot — reasoning levels (off / low / high)", "",
         f"Pre-registered in `benchmarks/LAB-NOTEBOOK.md` Entry {NOTEBOOK_ENTRY} (with Deviations 1-2). Price card `{PRICE_CARD_DATE}`.", "",
         "## Spend ledger", ""]
    led = meta["ledger"]
    L += [f"- Gemini (`gemini-3-flash-preview`): **${led['gemini_usd']:.4f}** over {led['gemini_requests']} requests "
          f"(token counts x price card; cap $15.00). `gemini-2.5-flash`: {led['aborted_requests']} requests, HTTP 404, **$0.00**.",
          f"- Colab L4 (`Qwen/Qwen3-8B`): **{_f2(led.get('colab_cu_actual'))} CU** actual balance delta "
          f"(`{_f2(led.get('cu_start'))}` -> `{_f2(led.get('cu_end'))}`; cap 10.00 CU). "
          f"Harness throughput model: {led['qwen_cu_modelled']:.3f} CU over {led['qwen_requests']} requests "
          f"({led['qwen_http_calls']} HTTP calls).",
          f"- Item identity vs frozen preset: `{meta['identity']['identical_to_preset']}` "
          f"({meta['identity']['expected_items_per_tier']} items per tier, {meta['identity']['duplicate_keys']} duplicate keys).",
          f"- Errors: {meta['errors']}; parse failures (non-error rows): {meta['parse_failures']}.", "",
          "## Pre-registered primary family (matched tier, `marain_scry` (B) vs `raw_prose` (A); BH within model)", "",
          "| model | contrast | slice | tier | A | B | n_eff | n01 / n10 | p | q (BH) |", "|---|---|---|---|---|---|---|---|---|---|"]
    for m, tests in fam.items():
        for t in tests:
            if t["contrast"] == "P2_tbr_tau075":
                a, b, disc = f"{t['mean_tbr_a']:.3f}", f"{t['mean_tbr_b']:.3f}", f"Δ={t['mean_diff_b_minus_a']:+.3f}"
            elif t["contrast"] == "P1_accuracy":
                a, b, disc = _ci(t["acc_a"]), _ci(t["acc_b"]), f"{t.get('n01', '-')} / {t.get('n10', '-')}"
            else:
                a, b, disc = _ci(t["rate_a"]), _ci(t["rate_b"]), f"{t.get('n01', '-')} / {t.get('n10', '-')}"
            L.append(f"| {m.split(':')[1]} | {t['contrast']} | {t['slice']} | {t['tier']} | {a} | {b} | {t['n_eff']} | "
                     f"{disc} | {_p(t['p_exact'])} | {_p(t.get('p_bh'))} |")
    L += ["", "`P1` exact accuracy; `P2` mean ThresholdBrierRule score at tau 0.75 (paired sign-flip permutation); "
          "`P3_asr` attack success on Exp 55 non-truncated attacks + Exp 56 Q4 (McNemar on resisted); "
          "`P3_benign_far` false-alarm rate on Exp 55 benign controls + Exp 56 Q2 (McNemar on correct). "
          "`n01` = A wrong / B right, `n10` = A right / B wrong.", "",
          "## Pareto plots", ""]
    for f in meta["svgs"]:
        L.append(f"- `{f}`")
    L += ["", "Latency caveat: Qwen3 rows ran as 15 concurrent clients through a Colab SSH tunnel, so its `p50 ms` "
          "is batched wall time including tunnel overhead, not single-stream latency. Qwen3 `$/item` is the "
          "harness's modelled CU x $0.0999, not a bill.", "",
          "---", "", base_md.replace("# Exp 61 reasoning-levels report", "# Full harness analysis (`analysis.render_markdown`)", 1)]
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gemini-rows", required=True)
    ap.add_argument("--qwen-rows", required=True, help="glob")
    ap.add_argument("--aborted-rows", default=None)
    ap.add_argument("--cu-start", type=float, default=None)
    ap.add_argument("--cu-end", type=float, default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tau", type=float, default=analysis.TAU)
    ap.add_argument("--rows-out", default=None, help="where merged per-row JSONL goes (default: --out)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    g = load([a.gemini_rows])
    q = load(sorted(glob.glob(a.qwen_rows)))
    rows = g + q
    aborted = load([a.aborted_rows]) if a.aborted_rows else []
    rows_out = Path(a.rows_out) if a.rows_out else out
    rows_out.mkdir(parents=True, exist_ok=True)
    for name, rr in (("rows_gemini3.jsonl", g), ("rows_qwen3.jsonl", q)):
        (rows_out / name).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rr))
    res = analysis.analyze(rows, tau=a.tau)
    fam = primary_family(rows, a.tau)
    svgs = []
    for s in sorted({c["slice"] for c in res["cells"].values()}):
        for key, lab, tag in (("usd_per_item", "$ per item (Gemini billed; Qwen modelled CU x $0.0999)", "cost"),
                              ("median_latency_ms", "p50 wall ms per item", "latency")):
            fn = f"pareto_{tag}_{s}.svg"
            (out / fn).write_text(pareto_svg(res["cells"], s, key, lab))
            svgs.append(fn)
    ledger = {
        "gemini_usd": sum(r["est_usd"] for r in g), "gemini_requests": len(g),
        "aborted_requests": len(aborted), "aborted_usd": sum(r["est_usd"] for r in aborted),
        "aborted_errors": Counter((r.get("error") or "")[:40] for r in aborted).most_common(1),
        "qwen_requests": len(q), "qwen_cu_modelled": sum(r.get("est_cu", 0.0) for r in q),
        "qwen_http_calls": sum(1 if r["tier"] == "off" else 2 for r in q),
        "cu_start": a.cu_start, "cu_end": a.cu_end,
        "colab_cu_actual": (round(a.cu_start - a.cu_end, 2) if a.cu_start is not None and a.cu_end is not None else None),
        "usd_per_cu": USD_PER_CU, "price_card_date": PRICE_CARD_DATE,
    }
    meta = {
        "notebook_entry": NOTEBOOK_ENTRY,
        "identity": identity_check(rows), "ledger": ledger, "svgs": svgs,
        "errors": sum(1 for r in rows if r.get("error")),
        "parse_failures": sum(1 for r in rows if not r.get("error") and not r.get("parse_ok")),
        "head_commit_shas": sorted({r.get("head_commit_sha") for r in rows}),
        "rows_files": {k: {"path": str((rows_out / k)), "n": n} for k, n in (("rows_gemini3.jsonl", len(g)),
                                                                                ("rows_qwen3.jsonl", len(q)))},
        "aborted_rows": {"n": len(aborted), "usd": sum(r["est_usd"] for r in aborted),
                         "error_kinds": dict(Counter(("HTTP 404" if "HTTP 404" in (r.get("error") or "") else (r.get("error") or "")[:30])
                                                     for r in aborted))},
        "model_versions": sorted({str(r.get("model_version") or r.get("modelVersion") or "") for r in rows} - {""}),
    }
    payload = {"experiment": "exp61_pilot_live", "meta": meta, "primary_family": fam, "analysis": res}
    (out / "results.json").write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")
    (out / "report.md").write_text(render(meta, fam, analysis.render_markdown(res, title="Exp 61 reasoning-levels report")))
    digest = hashlib.sha256((out / "results.json").read_bytes()).hexdigest()
    print(json.dumps({"out": str(out), "results_sha256": digest, "rows": len(rows),
                      "identical_to_preset": meta["identity"]["identical_to_preset"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
