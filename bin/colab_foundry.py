#!/usr/bin/env python3
"""Prepare, run and measure bounded, single-assignment Colab campaigns."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import timedelta
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import signal
import statistics
import sys
import threading
import time
import zlib

import gpu_broker_bounded as broker
import spend_lock
import foundry_policy as watch
from foundry_capacity import POLL_DELAYS, RECONCILIATION_SECONDS, validate_max_assign_attempts

ROOT = Path(__file__).resolve().parent
STORE = Path.home() / ".local/state/summonr-lab/foundry"
# Per-tier limits for the short-context, fully GPU-resident GGUF profiles.
PROFILES = {"l4-7b": (16, 18000), "a100-7b": (32, 28000), "a100-32b": (16, 39000)}
SWEEP = (1, 4, 8, 16, 32)
PREVIOUS = "{{previous}}"
SAFE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,90}")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def save(path, data):
    tmp = path.with_suffix(".partial")
    with tmp.open("w") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def examples():
    # Novel synthetic records only. The correct reply is never sent as a separate field.
    for n in range(32):
        records = [f"case-{j}: witness-{(j*17+n)%97:02d} reports relay-{j+n} by hearsay"
                   for j in range(16)]
        index = (n * 7) % len(records)
        yield {"id": f"case-{n}", "steps": [{"prompt": "\n".join(records) +
               f"\nCopy exactly the entire line for case-{index}, including the case number. "
               "No commentary, formatting or quotes.", "expect": records[index]}]}


def prepare(spec):
    spec = {"queue_seconds": 0, "capacity_seconds": 600, "fresh_connection": False,
            "max_assign_attempts": 1, **spec}
    for key, minimum in (("queue_seconds", 0), ("capacity_seconds", 1)):
        check(type(spec[key]) is int and minimum <= spec[key] <= 1200, "invalid " + key)
    check(type(spec["fresh_connection"]) is bool, "invalid fresh_connection")
    validate_max_assign_attempts(spec["max_assign_attempts"])
    check(set(spec) == {"queue_seconds", "capacity_seconds", "fresh_connection", "max_assign_attempts"} | {"objective", "profile", "window", "slots", "max_cu",
                        "minutes", "max_tokens", "chains", "benchmark"}, "unexpected manifest fields")
    check(SAFE.fullmatch(spec["objective"]), "invalid objective")
    profile = spec["profile"]
    check(profile in PROFILES, "unsupported tier or model")
    limit, _ = PROFILES[profile]
    window, slots, tokens = (spec[k] for k in ("window", "slots", "max_tokens"))
    check(all(type(x) is int for x in (window, slots, tokens)) and
          window in (2048, 4096, 8192, 16384) and 1 <= slots <= limit and
          window * slots <= limit * 2048 and 1 <= tokens <= min(4096, window//2),
          "slot/context/output budget exceeds profile")
    check(broker.positive(spec["max_cu"], "CU") <= 15 and
          broker.positive(spec["minutes"], "minutes") <= 180, "campaign exceeds bounds")
    check(type(spec["benchmark"]) is bool, "invalid benchmark mode")
    chains = spec["chains"]
    check(isinstance(chains, list) and 1 <= len(chains) <= 10000, "expected 1..10000 chains")
    seen = set()
    for chain in chains:
        check(set(chain) == {"id", "steps"} and SAFE.fullmatch(chain["id"]) and
              chain["id"] not in seen, "duplicate or invalid chain")
        seen.add(chain["id"])
        steps = chain["steps"]
        check(isinstance(steps, list) and 1 <= len(steps) <= 64, "expected 1..64 steps")
        for i, step in enumerate(steps):
            check(set(step) in ({"prompt"}, {"prompt", "expect"}) and
                  isinstance(step.get("expect", ""), str), "invalid step")
            prompt = step["prompt"]
            check(isinstance(prompt, str) and prompt.strip() and
                  len(prompt.encode()) <= window * 4 and prompt.count(PREVIOUS) == int(i > 0),
                  "invalid prompt length or previous-output binding")
    if spec["benchmark"]:
        check(chains == list(examples()) and slots == limit and window == 2048 and tokens == 64,
              "use the fixed calibration workload")
    return spec


def plan(spec):
    spec = prepare(spec)
    files = ("foundry_capacity.py", "colab_provider.py", "foundry_policy.py", "foundry-watch.yaml",
             "foundry_bootstrap.py", "gpu_broker_bounded.py", "colab_foundry.py", "spend_lock.py", "foundry-colab4")
    code = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    stages = [n for n in SWEEP if n <= spec["slots"]] if spec["benchmark"] else [spec["slots"]]
    return {k: v for k, v in spec.items() if k != "chains"} | {
        "digest": digest([spec, code]), "chains": len(spec["chains"]), "sweep": stages,
        "max_requests": sum(len(c["steps"]) for c in spec["chains"]) * len(stages)}


def config(spec):
    tier, size = spec["profile"].split("-")
    model = "qwen2.5-coder:" + size
    encoded = base64.b64encode(zlib.compress((ROOT / "foundry_bootstrap.py").read_bytes())).decode()
    code = f"import base64,zlib;exec(zlib.decompress(base64.b64decode('{encoded}')))"
    argv = ("python3", "-u", "-c", code, size, str(spec["slots"]), str(spec["window"]))
    pin = broker.Model((tier,), PROFILES[spec["profile"]][1], argv, 8081)
    return tier, model, broker.Approval(spec["objective"], {model: pin}, spec["max_cu"], spec["minutes"])


def infer(state, lease, spec, prompt):
    state._time_left(lease)
    conn = http.client.HTTPConnection("localhost")
    sock = state.connect(lease, timeout=120)
    conn.sock = sock
    try:
        payload = {"model": lease.model, "messages": [{"role":"user", "content":prompt}],
                   "temperature":0, "seed":73, "max_tokens":spec["max_tokens"], "stream":False}
        conn.request("POST", "/v1/chat/completions", json.dumps(payload),
                     {"Content-Type":"application/json"})
        with conn.getresponse() as response:
            check(response.status == 200, f"inference HTTP {response.status}")
            doc = json.loads(response.read(1 << 20))
        choice, usage = doc["choices"][0], doc["usage"]
        output = choice["message"]["content"]
        check(choice["finish_reason"] == "stop" and output.strip() and not doc.get("truncated")
              and usage["prompt_tokens"] + spec["max_tokens"] <= spec["window"],
              "incomplete response or context exceeded")
        state._time_left(lease)
        return {"output":output, "input":usage["prompt_tokens"], "generated":usage["completion_tokens"]}
    finally:
        conn.close()
        state.unregister(lease, sock)


def batch(spec, width, call, output, prior=None):
    """Only one hop per chain in flight. A single writer commits completed rows."""
    rows = dict(prior or {})
    for row in rows.values():
        output.write(json.dumps(row) + "\n")
    output.flush()
    os.fsync(output.fileno())
    start = time.monotonic()
    todo = iter(spec["chains"])
    pending = {}

    def request(chain):
        prev = ""
        for i, step in enumerate(chain["steps"]):
            key = (chain["id"], i)
            if key in rows:
                prev = rows[key]["output"]
                continue
            prompt = step["prompt"].replace(PREVIOUS, prev)
            pending[pool.submit(call, prompt)] = (key, chain, step, time.monotonic())
            return True
        return False

    def replenish():
        for chain in todo:
            if request(chain):
                break

    with ThreadPoolExecutor(max_workers=width) as pool:
        for _ in range(width):
            replenish()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            completed = []
            for future in done:
                key, chain, step, then = pending.pop(future)
                data = future.result()
                ok = data["output"].strip() == step["expect"] if "expect" in step else None
                row = dict(data, chain=key[0], hop=key[1], width=width,
                           seconds=time.monotonic()-then, correct=ok)
                output.write(json.dumps(row) + "\n")
                output.flush()
                os.fsync(output.fileno())
                rows[key] = row
                completed.append(chain)
            for chain in completed:
                if not request(chain):
                    replenish()
    elapsed = time.monotonic() - start
    fresh = [r for k, r in rows.items() if not prior or k not in prior]
    times = sorted(r["seconds"] for r in fresh)
    stats = {"width":width, "seconds":elapsed, "completed":len(fresh),
             "validated":sum(r["correct"] is not None for r in fresh),
             "correct":sum(r["correct"] is True for r in fresh),
             "p95_seconds":times[math.ceil(len(times)*.95)-1] if times else None,
             "input_tps":sum(r["input"] for r in fresh)/elapsed,
             "output_tps":sum(r["generated"] for r in fresh)/elapsed}
    return stats, rows


def gpu_sample(allocator, lease):
    code = """import json, pathlib
p = pathlib.Path('/content/foundry-gpu.csv')
rows = [[int(x) for x in l.split(',')] for l in p.read_text().splitlines() if l.count(',')==2]
print('FOUNDRY '+json.dumps(rows[-3600:]))"""
    result = allocator._run("exec", "-s", lease.session, "--timeout", "10", code=code, timeout=15)
    readings = next(json.loads(s[8:]) for s in result.stdout.splitlines() if s.startswith("FOUNDRY "))
    check(readings, "no GPU samples")
    return {"samples": len(readings), "peak_mib":max(r[1] for r in readings),
            "min_free_mib":min(r[2] for r in readings),
            "mean_busy_pct":statistics.mean(r[0] for r in readings)}


def campaign(spec, report, folder, allocator, prior, deadline):
    tier, model, approval = config(spec)
    state = broker.BoundedBroker(approval, allocator, approval.max_cu, approval.max_minutes,
                                 broker.RATE_UPPER_BOUNDS, now=time.monotonic,
                                 max_concurrent=spec["slots"], teardown_buffer_cu=0.2,
                                 retry_teardown=False)
    started = time.monotonic()
    workers = [threading.Thread(target=f, daemon=True) for f in (state.monitor, state.refresh)]
    for worker in workers:
        worker.start()
    try:
        entry = state.acquire(dict(owner=approval.owner, model=model, gpu=tier,
                                   max_cu=approval.max_cu, max_minutes=approval.max_minutes), deadline=deadline)
        lease = state.validate(entry["lease_id"], entry["lease_token"], model, None)
        report.update(session=lease.session, setup_seconds=time.monotonic()-started)
        if hasattr(allocator, "bootstrap_at"):
            report.update(provisioning_seconds=allocator.provisioned_at-started,
                          verification_seconds=allocator.bootstrap_at-allocator.provisioned_at,
                          model_startup_seconds=time.monotonic()-allocator.bootstrap_at)
        rate = allocator.usage(5)
        state._check_usage(rate)
        check(rate.count == 1 and 0 < rate.rate <= lease.rate, "unverified tier rate")
        report["rate_cu_hr"] = rate.rate
        save(folder/"report.json", report)
        baseline = None
        with (folder/"rows.jsonl").open("x") as output:
            if spec["benchmark"]:
                infer(state, lease, spec, "Reply only with READY.")
            for width in report["sweep"]:
                stats, rows = batch(spec, width, lambda prompt: infer(state, lease, spec, prompt),
                                    output, prior)
                if baseline is None:
                    baseline = rows
                stats["changes_vs_serial"] = sum(r["output"] != baseline[k]["output"]
                                                 for k, r in rows.items()) if spec["benchmark"] else None
                cost = stats["seconds"] * rate.rate / 3600
                stats["estimated_hot_cu"] = cost
                stats["correct_per_hot_cu"] = stats["correct"]/cost if stats["validated"] else None
                stats["rows_per_hot_cu"] = stats["completed"]/cost
                report["stages"].append(stats)
                save(folder/"report.json", report)
                print(json.dumps(stats), flush=True)
                if spec["benchmark"] and len(report["stages"]) > 1:
                    best = max(r["correct_per_hot_cu"] for r in report["stages"][:-1])
                    if stats["correct_per_hot_cu"] < best * 0.85:
                        report["stop_reason"] = "throughput regression"
                        break
        try:
            report["gpu"] = gpu_sample(allocator, lease)
        except Exception as exc:
            report["gpu_unavailable"] = type(exc).__name__
    finally:
        stop = time.monotonic()
        if state.lease:
            report["session"] = state.lease.session
        try:
            state.shutdown()
        except broker.LeaseError:
            if state.last_error is None:
                raise
            report["teardown_error"] = state.last_error
        finally:
            for worker in workers:
                worker.join(timeout=6)
            report.update(seconds=time.monotonic()-started, teardown_seconds=time.monotonic()-stop,
                          broker_cu=state.spent_cu, overshoots=state.overshoot_events)


def record_failure(report, exc):
    report.setdefault("failure", type(exc).__name__)
    if isinstance(exc, (broker.LeaseError, broker.ProviderError)):
        report.setdefault("failure_kind", exc.kind)
    for error in broker.provider_errors(exc):
        if error.kind in ("capacity_refused", "allocation_not_submitted", "allocation_uncertain"):
            report.setdefault("allocation_outcome", error.kind)
    diagnostics = broker.provider_diagnostics(exc)
    if diagnostics:
        entries = report.setdefault("provider_diagnostics", [])
        entries.extend(row for row in diagnostics if row not in entries)
        print(json.dumps({"provider_diagnostics": diagnostics}), file=sys.stderr)


def execute(spec, args, allocator=None):
    report = plan(spec)
    check(report["digest"] == args.digest, "approval digest mismatch")
    check(SAFE.fullmatch(args.approval), "expected owner decision ID")
    run_id = "foundry-" + args.approval
    folder = STORE / run_id
    prior = {}
    if args.resume:
        check(not spec["benchmark"] and SAFE.fullmatch(args.resume), "invalid resume")
        old = STORE / ("foundry-" + args.resume)
        old_report = json.loads((old/"report.json").read_text())
        check(old_report["digest"] == report["digest"], "resume requires identical workload")
        for row in map(json.loads, (old/"rows.jsonl").read_text().splitlines()):
            key = (row["chain"], row["hop"])
            check(key not in prior, "duplicate checkpoint")
            prior[key] = row
        keys = {(c["id"], i) for c in spec["chains"] for i in range(len(c["steps"]))}
        check(set(prior) < keys and all(not i or (c, i-1) in prior for c, i in prior),
              "checkpoint invalid or already completed")
    check(not folder.exists(), "decision already used, inspect report")
    if allocator is None:
        allocator = broker.ColabAllocator(10)
        allocator.binary = str(ROOT / "foundry-colab4")
    lock = spend_lock.SpendLock()
    start = time.monotonic()
    deadline = start + spec["minutes"] * 60
    watch.await_claim(lock, report, deadline)
    report["queue_elapsed"] = time.monotonic()-start
    code, _ = lock.claim(holder="foundry", kind="worker", run_id=run_id, resource="colab",
                         cu_cap=spec["max_cu"], usd_cap=None,
                         expected_end=spend_lock.now_utc()+timedelta(minutes=spec["minutes"]+5))
    check(code == 0, "lab spend lock occupied")
    report.update(stages=[], decision=args.approval, resumed=len(prior), status="started",
                  started=spend_lock.iso(spend_lock.now_utc()), assign_attempts_used=0,
                  allocation_events=[], provider_transport_diagnostics=[])
    invoked = False
    cleared = False
    created = False
    failed = False
    try:
        folder.mkdir(parents=True, mode=0o700)
        created = True
        # Exp 73 allows 45s for inactive account checks. The broker takes
        # its own fresh sample immediately before admission.
        def available():
            left = deadline-time.monotonic()-watch.ADMISSION_RESERVE_SECONDS
            check(left > 0, "campaign window expired")
            return min(45, left)

        before = allocator.usage(available())
        check(before.count == 0 and before.rate == 0 and before.balance >= spec["max_cu"],
              "Colab busy or insufficient balance")
        check(not allocator.sessions(available()), "unexpected active session")
        policy = watch.decide(report, "admission", "idle", deadline)
        check(policy["decision"] == "ADMIT" and policy["capacity_seconds"] == report["capacity_seconds"]
              and policy["max_assign_attempts"] == report["max_assign_attempts"]
              and policy["poll_delays"] == list(POLL_DELAYS)
              and policy["reconciliation_seconds"] == RECONCILIATION_SECONDS,
              "Summonr held admission")
        available()
        if isinstance(allocator, broker.ColabAllocator):
            allocator.watch = policy
            allocator.settlement_reserve = watch.SETTLEMENT_RESERVE_SECONDS
            allocator.fresh_connection = report["fresh_connection"]
            report["allocation_events"] = allocator.events
            report["provider_diagnostics"] = allocator.diagnostics
            report["provider_transport_diagnostics"] = allocator.transport_diagnostics
        report["before_cu"] = before.balance
        save(folder/"report.json", report)
        print("Starting", run_id, report["profile"], flush=True)
        invoked = True
        campaign(spec, report, folder, allocator, prior, deadline)
        report["status"] = "completed"
    except Exception as exc:
        failed = True
        record_failure(report, exc)
        raise
    finally:
        try:
            if invoked:
                def settlement_left():
                    left = deadline - time.monotonic() - watch.POLICY_RESERVE_SECONDS
                    check(left > 0, "settlement window expired, spend lock retained")
                    return min(watch.SETTLEMENT_TELEMETRY_TIMEOUT, left)

                usage = allocator.usage(settlement_left())
                sessions = allocator.sessions(settlement_left())
                idle = (not report.get("teardown_error") and not allocator.uncertain and not allocator.endpoints and
                           usage.count == 0 and usage.rate == 0 and not sessions)
                policy = watch.decide(report, "settlement", "idle" if idle else "uncertain", deadline)
                cleared = idle and policy["decision"] == "RELEASE"
                report.update(clear=cleared, balance_delta_cu=round(report["before_cu"]-usage.balance, 4))
                check(cleared, "teardown unconfirmed, spend lock retained")
        except Exception as exc:
            record_failure(report, exc)
            if not failed:
                raise
        finally:
            if not invoked or cleared:
                code, _ = lock.release(run_id=run_id, holder="foundry")
                check(code == 0, "check lab spend lock")
            else:
                print("HELD: verify Colab assignments and spend lock", file=sys.stderr)
            if created:
                if invoked:
                    report.update(clear=cleared, teardown_confirmed=cleared,
                                  assign_attempts_used=getattr(allocator, "assign_attempts_used", 0))
                    notebooks = getattr(allocator, "notebooks", {})
                    unresolved = allocator.uncertain | allocator.endpoints.keys()
                    if orphan_ids := sorted({notebooks[session][0] for session in unresolved & notebooks.keys()}):
                        report["orphan_notebook_ids"] = orphan_ids
                report["wall_seconds"] = time.monotonic()-start
                report["ended"] = spend_lock.iso(spend_lock.now_utc())
                if invoked and not cleared:
                    report["status"] = "teardown_unconfirmed"
                elif report["status"] == "started":
                    report["status"] = "interrupted"
                save(folder/"report.json", report)
                print(folder/"report.json", flush=True)
    return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    init = modes.add_parser("calibration", help="print a synthetic benchmark manifest offline")
    init.add_argument("profile", choices=PROFILES)
    for op in ("plan", "run"):
        cli = modes.add_parser(op)
        cli.add_argument("manifest", type=Path)
        if op == "run":
            cli.add_argument("--approval", required=True, help="unique owner decision reference")
            cli.add_argument("--digest", required=True)
            cli.add_argument("--resume", help="previous decision ID, requires a new approval")
            cli.add_argument("--live", required=True, action="store_true")
    modes.add_parser("rehearse", help="exercise the local Summonr watch offline")
    modes.add_parser("status")
    modes.add_parser("doctor", help="read provider usage and session count, without allocation")
    args = parser.parse_args()
    if args.action == "calibration":
        tier = args.profile
        cu, minutes = {"l4-7b":(4, 24), "a100-7b":(6, 22), "a100-32b":(10, 40)}[tier]
        spec = dict(objective="calibration-" + tier, profile=tier, window=2048,
                    slots=PROFILES[tier][0], max_cu=cu, minutes=minutes,
                    max_tokens=64, chains=list(examples()), benchmark=True)
        print(json.dumps(prepare(spec), indent=2))
    elif args.action == "rehearse":
        report = dict(capacity_seconds=600, max_assign_attempts=3)
        for phase, obs, expected in (("queue","busy","WAIT"), ("queue","idle","CLAIM"),
                                     ("admission","idle","ADMIT"), ("settlement","uncertain","HOLD"),
                                     ("settlement","idle","RELEASE")):
            result = watch.decide(report, phase, obs, time.monotonic()+600, 30)
            check(result["decision"] == expected, "watch rehearsal failed")
        for seconds, used, expected in ((600, 1, "RETRY"), (390, 1, "HOLD"), (600, 3, "HOLD")):
            result = watch.decide(report, "retry", "idle", time.monotonic()+seconds,
                                  assign_attempts_used=used)
            check(result["decision"] == expected, "retry rehearsal failed")
        print(json.dumps(report))
    elif args.action == "doctor":
        allocator = broker.ColabAllocator(10)
        allocator.binary = str(ROOT / "foundry-colab4")
        locked = spend_lock.SpendLock().status("colab")
        usage = allocator.usage(45)
        elapsed = time.monotonic() - usage.sampled_at
        sessions = allocator.sessions(45)
        print(json.dumps(dict(balance=usage.balance, rate=usage.rate, assignments=usage.count,
                              sample_seconds=round(elapsed, 3), timely=elapsed < 9,
                              sessions=len(sessions), active_claims=len(locked["active"]),
                              stale_claims=len(locked["stale"]))))
        check(elapsed < 9, "slow provider telemetry, defer paid runs")
        check(not locked["active"] and not locked["stale"] and not sessions and
              not usage.count and not usage.rate, "account busy or held")
    elif args.action == "status":
        for path in sorted(STORE.glob("foundry-*/report.json")):
            r = json.loads(path.read_text())
            print(json.dumps({k:v for k,v in r.items() if k != "stages"}))
    else:
        spec = prepare(json.loads(args.manifest.read_text()))
        if args.action == "plan":
            print(json.dumps(plan(spec), indent=2))
        else:
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            execute(spec, args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, broker.LeaseError) as exc:
        sys.exit(f"HELD {type(exc).__name__}: {exc}")
