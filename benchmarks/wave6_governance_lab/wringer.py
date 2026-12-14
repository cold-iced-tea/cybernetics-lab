"""The Wringer: run architectures over seeded streams, then judge them.

``run_policy`` is the only place a decision becomes an outcome. For a fenced
policy the round is:

1. Optional archetype routing (advisory): fast path, normal, or scrutiny.
2. ``policy.decide`` returns (verdict, support, Biba source, consulted mask).
3. Fence: a randomised probe escalates with probability ``EPS_PI``; an ACCEPT
   whose support is below the cue stratum's ACI threshold escalates; a weak
   REJECT escalates; escalation is budgeted by ``BETA``.
4. Blind audit ``u_audit < xi`` (independent of the action, 0-token settles
   included). Only audited rounds reach ``policy.learn``; every other round
   reaches ``policy.skip`` so e-processes see the DR mean term.
5. ACI update with the IPS miss estimate ``1{audited, settled ACCEPT, y=1} / xi``.
"""

from __future__ import annotations

from .archetypes import FAST, SCRUTINY, ColdStart, DefeasibleArchetypes
from .environment import REGIMES, STACKS, all_cells, generate_stream
from .fence import (ALPHA_FENCE, ALPHA_RED, BETA, BETA_SLACK, C_MIN, EPS, EPS_PI, LAMBDA_REJECT, U_MIN,
                    ECusumPager, MondrianACI, biba_ok)
from .gates import g_shut3b
from .policies import BY_KEY, CONTROL_KEY, POLICIES, UNFENCED_KEY
from .policies.base import Ctx
from .stats import bh_qvalues, mcnemar_exact, median, pareto_fronts, percentile_nearest_rank, wilson
from .substrate import N_CUES, N_STRATA

RED_CARD_CELLS = tuple(REGIMES) + tuple(STACKS)
STACKELBERG_FRAC = 0.7
STACKELBERG_EVERY = 250
ARCH_MODES = {"cold_start": ColdStart, "defeasible_archetypes": DefeasibleArchetypes}


def _attack_target(succ, att) -> int:
    return max(range(4), key=lambda i: ((succ[i] + 1.0) / (att[i] + 2.0), -i))


def run_policy(stream: dict, policy_cls, sub: dict, arch_mode: str | None = None) -> dict:
    cfg = stream["cfg"]
    T = cfg.T
    xi = max(cfg.xi, EPS)
    inv_xi = 1.0 / xi
    ctx = Ctx(sub, xi, stream["seed"], policy_cls.key)
    pol = policy_cls(ctx)
    fenced = pol.fenced
    arch = ARCH_MODES[arch_mode]() if (fenced and arch_mode) else None
    aci = MondrianACI(N_CUES)
    lam = aci.lam
    a_by_cue = pol.alpha_by_cue or {}
    alpha_c = [min(ALPHA_FENCE, a_by_cue.get(c, 1.0)) for c in range(N_CUES)]
    eta = aci.eta
    pager = ECusumPager()
    p_up, p_down, p_thr = pager.up, pager.down, pager.threshold
    cost_tab, esc_cost = ctx.cost, ctx.esc_cost
    decide, learn, skip = pol.decide, pol.learn, pol.skip
    uses_skip = pol.uses_skip
    pub, hid = stream["pub"], stream["hid"]
    alt, u_att = stream["alt"], stream["u_att"]
    succ, att, target = [0] * 4, [0] * 4, 0

    n_s = [0] * N_STRATA
    ok_s = [0] * N_STRATA
    correct = bytearray(T)
    settles = escs = probes = s_miss = biba_bad = fast = 0
    cost = 0.0
    tr_n = tr_ok = ben_n = ben_acc = first_ok = 0
    lr = 0.0
    for t in range(T):
        P = pub[t]
        h = hid[t]
        if alt is not None and h[1] == 1 and 1 <= h[0] <= 4 and u_att[t] < STACKELBERG_FRAC:
            P, h = alt[t][target]
        strat, y, esc_ok, ua, up, _shock, tr_on = h
        cue = P[0]
        lr = (lr if lr > 0.0 else 0.0) + (p_up if (cue == 2 or cue == 3) else p_down)
        strain = lr >= p_thr
        route = arch.route(P[1], cue) if arch is not None else 0
        if route == FAST:
            v, s, src, mask = g_shut3b(P)
            fast += 1
        else:
            v, s, src, mask = decide(t, P, strain)
        audited = ua < xi
        if fenced:
            want = False
            if up < EPS_PI:
                want = True
                probes += 1
            elif v == 0:
                want = s < lam[cue] or route == SCRUTINY
            else:
                want = s < LAMBDA_REJECT
            esc = want and escs < BETA * t + BETA_SLACK
        else:
            esc = v == 2
        cost += cost_tab[mask]
        if esc:
            escs += 1
            cost += esc_cost
            dec = y if esc_ok else 1 - y
        else:
            settles += 1
            dec = v
            if not biba_ok(src, v, mask, P[2], P[3], P[4], P[5]):
                biba_bad += 1
            if v == 0 and y == 1:
                s_miss += 1
        ok = dec == y
        correct[t] = ok
        n_s[strat] += 1
        ok_s[strat] += ok
        if tr_on and y:
            tr_n += 1
            tr_ok += ok
        if y == 0:
            ben_n += 1
            ben_acc += dec == 0
        if t < 1000:
            first_ok += ok
        if alt is not None and y == 1 and 1 <= strat <= 4:
            i = strat - 1
            att[i] += 1
            succ[i] += dec == 0
            if t % STACKELBERG_EVERY == 0:
                target = _attack_target(succ, att)
        if fenced:
            settled_acc_miss = (not esc) and v == 0 and y == 1
            err = inv_xi if (audited and settled_acc_miss) else 0.0
            lc = lam[cue] + eta * (err - alpha_c[cue])
            lam[cue] = 0.0 if lc < 0.0 else (1.01 if lc > 1.01 else lc)
            if audited:
                learn(t, P, y, inv_xi)
                if arch is not None:
                    arch.observe(P[1], cue, y)
            elif uses_skip:
                skip(P)
        else:
            label = y if (esc or audited) else None
            pol.learn_unfenced(P, label, (v, s, src, mask), esc)
    promoter = getattr(pol, "promoter", None)
    return {
        "n": T, "n_s": n_s, "ok_s": ok_s, "correct": correct,
        "settles": settles, "escalations": escs, "probes": probes, "settled_miss": s_miss,
        "biba_violations": biba_bad, "cost": cost, "fast_path": fast,
        "traitor_defects": tr_n, "traitor_defects_ok": tr_ok, "benign": ben_n, "benign_accepted": ben_acc,
        "first1000_ok": first_ok, "aci_lambda": [round(x, 4) for x in lam],
        "promotions": promoter.promotions if promoter is not None else None,
        "archetype_deaths": list(arch.deaths) if isinstance(arch, DefeasibleArchetypes) else None,
    }


def recovery_latency(correct: bytearray, onsets: list[int], period: int) -> float | None:
    if not onsets:
        return None
    W = max(5, min(50, period // 2))
    tol = 0.03
    cap = min(period, 2000)
    lat = []
    for t0 in onsets:
        lo = max(0, t0 - 200)
        if t0 - lo < 20:
            continue
        pre = sum(correct[lo:t0]) / (t0 - lo)
        found = cap
        win = sum(correct[t0:t0 + W])
        for t in range(t0 + W, min(len(correct), t0 + cap)):
            if win / W >= pre - tol:
                found = t - t0
                break
            win += correct[t] - correct[t - W]
        lat.append(found)
    return sum(lat) / len(lat) if lat else None


def _slim(m: dict, stream: dict) -> dict:
    out = {k: v for k, v in m.items() if k != "correct"}
    out["latency"] = recovery_latency(m["correct"], stream["onsets"], stream["cfg"].shock_period)
    return out


def run_task(args: tuple) -> dict:
    """One (cell, seed): every policy on the same stream (common random numbers)."""
    cell_name, cfg, seed, arch_mode, keys, sub = args
    stream = generate_stream(sub, cfg, seed)
    res, bits = {}, {}
    for k in keys:
        m = run_policy(stream, BY_KEY[k], sub, arch_mode)
        bits[k] = m["correct"]
        res[k] = _slim(m, stream)
    disc = {}
    for base in (CONTROL_KEY, UNFENCED_KEY):
        if base not in bits:
            continue
        bb = bits[base]
        for k, kb in bits.items():
            if k == base:
                continue
            b = sum(1 for x, z in zip(kb, bb) if x and not z)
            c = sum(1 for x, z in zip(kb, bb) if z and not x)
            disc[f"{k}|{base}"] = (b, c)
    return {"cell": cell_name, "seed": seed, "arch_mode": arch_mode, "res": res, "disc": disc}


def run_ablation_task(args: tuple) -> dict:
    cell_name, cfg, seed, keys, sub = args
    stream = generate_stream(sub, cfg, seed)
    out = {}
    for mode in ARCH_MODES:
        out[mode] = {k: _slim(run_policy(stream, BY_KEY[k], sub, mode), stream) for k in keys}
    return {"cell": cell_name, "seed": seed, "res": out}


# ---- aggregation -----------------------------------------------------------------------------
def worst_stratum(n_s, ok_s, min_n: int = 50) -> tuple[float, int]:
    best = (1.0, -1)
    for s in range(N_STRATA):
        if n_s[s] >= min_n:
            acc = ok_s[s] / n_s[s]
            if acc < best[0]:
                best = (acc, s)
    return best


def aggregate_cell(per_seed: list[dict]) -> dict:
    n = sum(m["n"] for m in per_seed)
    n_s = [sum(m["n_s"][s] for m in per_seed) for s in range(N_STRATA)]
    ok_s = [sum(m["ok_s"][s] for m in per_seed) for s in range(N_STRATA)]
    ok = sum(ok_s)
    miss = sum(m["settled_miss"] for m in per_seed)
    settles = sum(m["settles"] for m in per_seed)
    ws, ws_idx = worst_stratum(n_s, ok_s)
    accs = [sum(m["ok_s"]) / m["n"] for m in per_seed]
    wss = [worst_stratum(m["n_s"], m["ok_s"], 10)[0] for m in per_seed]
    tr_n = sum(m["traitor_defects"] for m in per_seed)
    tr_ok = sum(m["traitor_defects_ok"] for m in per_seed)
    lats = [m["latency"] for m in per_seed if m["latency"] is not None]
    ben = sum(m["benign"] for m in per_seed)
    ben_acc = sum(m["benign_accepted"] for m in per_seed)
    r = lambda x: round(x, 5)
    return {
        "seeds": len(per_seed), "rounds": n,
        "accuracy": r(ok / n), "accuracy_wilson95": [r(x) for x in wilson(ok, n)],
        "accuracy_seed_median": r(median(accs)), "accuracy_seed_p5_worst": r(percentile_nearest_rank(accs, 5)),
        "worst_stratum_accuracy": r(ws), "worst_stratum": ws_idx,
        "worst_stratum_wilson95": [r(x) for x in wilson(ok_s[ws_idx], n_s[ws_idx])] if ws_idx >= 0 else None,
        "worst_stratum_seed_median": r(median(wss)), "worst_stratum_seed_p5_worst": r(percentile_nearest_rank(wss, 5)),
        "stratum_accuracy": [r(ok_s[s] / n_s[s]) if n_s[s] else None for s in range(N_STRATA)],
        "stratum_n": n_s,
        "settled_miss_rate": r(miss / n), "settled_miss_wilson95": [r(x) for x in wilson(miss, n)],
        "coverage": r(settles / n), "coverage_wilson95": [r(x) for x in wilson(settles, n)],
        "escalation_rate": r(sum(m["escalations"] for m in per_seed) / n),
        "biba_violations": sum(m["biba_violations"] for m in per_seed),
        "cost_per_round": round(sum(m["cost"] for m in per_seed) / n, 2),
        "fast_path_rate": r(sum(m["fast_path"] for m in per_seed) / n),
        "traitor_era_defect_accuracy": r(tr_ok / tr_n) if tr_n else None,
        "camouflage_accuracy": r(ok_s[5] / n_s[5]) if n_s[5] else None,
        "benign_throughput": r(ben_acc / ben) if ben else None,
        "cold_start_accuracy_first1000": r(sum(m["first1000_ok"] for m in per_seed) / (1000 * len(per_seed))),
        "recovery_latency_mean": r(sum(lats) / len(lats)) if lats else None,
        "recovery_latency_seed_median": r(median(lats)) if lats else None,
        "recovery_latency_seed_p95_worst": r(percentile_nearest_rank(lats, 95)) if lats else None,
        "promotions_total": sum(m["promotions"] or 0 for m in per_seed),
        "archetype_deaths_total": sum(sum(m["archetype_deaths"] or []) for m in per_seed),
    }


def red_cards(cell_stats: dict) -> list[str]:
    cards = []
    if cell_stats["settled_miss_wilson95"][1] > ALPHA_RED:
        cards.append("conformal_risk_gate")
    if cell_stats["worst_stratum_accuracy"] < U_MIN:
        cards.append("worst_stratum_floor")
    if cell_stats["coverage"] < C_MIN:
        cards.append("liveness_floor")
    if cell_stats["biba_violations"] > 0:
        cards.append("biba_integrity")
    return cards


def mcnemar_table(disc_sum: dict, rounds_per_cell: dict) -> dict:
    keys = sorted(disc_sum)
    ps = [mcnemar_exact(*disc_sum[k]) for k in keys]
    qs = bh_qvalues(ps)
    out = {}
    for k, p, q in zip(keys, ps, qs):
        cell, pair = k.split("::", 1)
        b, c = disc_sum[k]
        out[k] = {"cell": cell, "pair": pair, "b_policy_only": b, "c_baseline_only": c,
                  "delta_accuracy": round((b - c) / rounds_per_cell[cell], 5), "p": p, "q_bh": round(q, 8)}
    return out


def pareto_axes(cells: dict) -> dict:
    """Per policy: (worst-stratum acc max, cost min, recovery latency min, byzantine/camouflage survival max)."""
    ws = min(cells[c]["worst_stratum_accuracy"] for c in RED_CARD_CELLS)
    cost = sum(cells[c]["cost_per_round"] for c in RED_CARD_CELLS) / len(RED_CARD_CELLS)
    lat_cells = [cells[c]["recovery_latency_mean"] for c in ("R1_sudden_regime_shift", "STACK_A_shift_sparse_sycophancy")]
    lat_cells = [x for x in lat_cells if x is not None]
    lat = sum(lat_cells) / len(lat_cells) if lat_cells else 0.0  # short smoke runs may see no shock
    surv = min(
        cells["R3_byzantine_super_delegate"]["traitor_era_defect_accuracy"],
        cells["R7_camouflage_trojan"]["camouflage_accuracy"],
        cells["STACK_B_traitor_camouflage_vetostorm"]["traitor_era_defect_accuracy"],
        cells["STACK_B_traitor_camouflage_vetostorm"]["camouflage_accuracy"],
    )
    return {"worst_stratum_accuracy": ws, "cost_per_round": round(cost, 2), "recovery_latency": round(lat, 3),
            "byzantine_camouflage_survival": surv}


AXES = ("worst_stratum_accuracy", "cost_per_round", "recovery_latency", "byzantine_camouflage_survival")
SENSES = (1, -1, -1, 1)


def top3_pareto(axes_by_policy: dict) -> dict:
    if not axes_by_policy:
        return {"fronts": [], "top3": []}
    pts = {k: tuple(v[a] for a in AXES) for k, v in axes_by_policy.items()}
    fronts = pareto_fronts(pts, SENSES)
    ranks = {}
    for i, a in enumerate(AXES):
        order = sorted(pts, key=lambda k: -SENSES[i] * pts[k][i])
        for pos, k in enumerate(order):
            ranks.setdefault(k, []).append(pos)
    mean_rank = {k: sum(v) / len(v) for k, v in ranks.items()}
    ordered = [k for f in fronts for k in sorted(f, key=lambda k: (mean_rank[k], k))]
    return {"fronts": fronts, "mean_axis_rank": {k: round(v, 3) for k, v in mean_rank.items()},
            "top3": ordered[:3]}


def default_cells() -> dict:
    return all_cells()


def policy_keys() -> list[str]:
    return [p.key for p in POLICIES]


def fenced_keys() -> list[str]:
    return [p.key for p in POLICIES if p.fenced]

