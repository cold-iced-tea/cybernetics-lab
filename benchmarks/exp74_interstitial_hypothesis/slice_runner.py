"""Exp 74 bounded Stage 1. Default is an offline, digest-only plan."""
import argparse
from contextlib import contextmanager
from datetime import timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from . import run_exp74 as exp
from .serving import Agent, check

BASE = "c18bec62c8f4b26da3aef578860412b2f07ab78c"
BROKER = "94faa28b07438282ef84123eeacd0e39a575da85"
STORE = Path.home() / ".local/state/summonr-lab/exp74-stage1"
SIZES = exp.SLICE_HOLDOUT_CHAINS
LIMIT = exp.SLICE_MAX_CU
SECONDS = exp.SLICE_MAX_MINUTES * 60
SEALED = "benchmarks/marain_v2_hundred_sentences"
RUNTIME = ("colab_foundry.py", "gpu_broker_bounded.py", "foundry_bootstrap.py",
           "foundry_policy.py", "foundry-watch.yaml", "foundry-colab4", "colab_provider.py",
           "foundry_capacity.py", "spend_lock.py")


def command(*args):
    return subprocess.run(args, cwd=exp.REPO, capture_output=True, check=True, timeout=90).stdout


@contextmanager
def runtime():
    """Load only the pinned resource primitives, never a mutable live checkout."""
    root = Path.home() / ".cache/agent-targets"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix="exp74-") as folder:
        for name in RUNTIME:
            target = Path(folder, name)
            target.write_bytes(command("git", "show", BROKER + ":bin/" + name))
            target.chmod(0o700 if name == "foundry-colab4" else 0o600)
        sys.path.insert(0, folder)
        try:
            import colab_foundry as fw
            for name in RUNTIME:
                if name.endswith(".py") and name != "foundry_bootstrap.py":
                    check(Path(sys.modules[name[:-3]].__file__).parent == Path(folder),
                          "unexpected broker import")
            yield fw
        finally:
            sys.path.pop(0)
            for name in RUNTIME:
                module = sys.modules.get(name[:-3])
                if module and Path(module.__file__).parent == Path(folder):
                    del sys.modules[name[:-3]]


def seal():
    ledger = exp._read_json(exp.REPO / SEALED / "blind_ledger.json")
    check(ledger["status"] == "sealed" and ledger["consumed"] == ledger["total_consumption_count"] == 0
          and ledger["consumption_events"] == [], "blind ledger changed")
    command("git", "diff", "--quiet", "--no-ext-diff", "--no-textconv", BASE, "--",
            SEALED + "/blind_ledger.json", SEALED + "/cases_blind_20.jsonl")


def preflight():
    seal()
    fixed = ("codec.py", "fixtures.py", "paired_stats.py", "prereg.json", "rubric.txt",
             "slice_manifest.json", "holdout.jsonl", "dev.jsonl")
    command("git", "diff", "--quiet", BASE, "--",
            *((exp.HERE / name).relative_to(exp.REPO) for name in fixed))
    command(sys.executable, "bin/check_clean_slice.py", "check", exp.HERE / "prereg.json")
    scrub = command(sys.executable, "benchmarks/exp56r_deleaked/scrub.py", "--full-tree")
    check(b"scrub_status=CLEAN" in scrub, "scrub failure")
    manifest = exp._read_json(exp.HERE / "slice_manifest.json")
    cases = exp.load_cases(exp.HERE / "holdout.jsonl", {x["id"]: x["sha256_32"] for x in manifest["items"]})
    check(len(cases) == sum(SIZES) == exp.HOLDOUT, "case count changed")
    return cases


def pins():
    return {**exp.pins(), "broker": BROKER, "adapter": exp._digest([
        hashlib.sha256((exp.HERE / f).read_bytes()).hexdigest()
        for f in ("serving.py", "slice_runner.py")])}


def plan(number, prior):
    spent = sum(r["balance_delta_cu"] for r in prior)
    return dict(schema="exp74/slice/1", pins=pins(), ordinal=number, prior=exp._digest(prior),
                start=sum(SIZES[:number-1]), end=sum(SIZES[:number]), max_seconds=SECONDS,
                max_cu=min(LIMIT, exp.GLOBAL_CU_STOP-spent), profile="l4-7b", slots=1,
                window=8192, fresh_connection=True, max_assign_attempts=4)


def restore(folder, cases, number):
    rows, prior, progress = [], [], exp._initial_progress()
    for i in range(1, number):
        path = folder / str(i)
        receipt = exp._read_json(path / "receipt.json")
        expected = plan(i, prior)
        check(receipt["plan"] == expected and receipt["status"] == "settled"
              and receipt["clear"] is True and receipt["approval"] not in [r["approval"] for r in prior]
              and 0 < receipt["seconds"] < SECONDS
              and 0 < receipt["balance_delta_cu"] < expected["max_cu"]
              and receipt["balance_delta_cu"] == receipt["before"] - receipt["after"],
              "unreconciled prior slice")
        for j in range(expected["start"], expected["end"]):
            row = exp._read_json(path / f"chain-{j:03}.json")
            check(row["case_id"] == cases[j].case_id and row["scenario"] == "live"
                  and row["arm_order"] == list(exp.arm_order(j)) and set(row["arms"]) == set(exp.ARM_IDS)
                  and not exp._record_chain(progress, row), "invalid paired prefix")
            rows.append(row)
        check(progress == receipt["progress"], "prior accounting or chain digest changed")
        check(exp._read_json(path / "seal.json") == exp._digest(receipt), "receipt digest mismatch")
        prior.append(receipt)
    return rows, prior, progress


def run_pairs(path, spec, cases, progress, state, lease, rate):
    rows = []
    reserve = 180.0
    with (path / "attempts.jsonl").open("x") as stream:
        for j in range(spec["start"], spec["end"]):
            seal()
            check(spec["pins"] == pins(), "mid-slice drift")
            check(state._time_left(lease) > reserve, "projected cutoff before next pair")
            start = time.monotonic()

            def journal(event):
                stream.write(json.dumps(dict(event, chain=j), allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

            def make_agent(label):
                return Agent(state, lease, rate, lambda event: journal(dict(event, arm=label)))

            agents = {name: make_agent(name) for name in exp.ARM_IDS}
            row = exp.paired_chain(cases[j], "live", j, agents,
                                   serving_tokenizer={k: v.tokenize for k, v in agents.items()})
            abort = exp._record_chain(progress, row)
            exp._atomic_json(path / f"chain-{j:03}.json", row)
            exp._atomic_json(path / "progress.json", progress)
            check(not abort, abort)
            if j == 7:
                exp._atomic_json(path / "first-eight.json", dict(progress=progress,
                    elapsed=time.monotonic()-lease.started_at, remaining=state._time_left(lease)))
            reserve = max(reserve, (time.monotonic() - start) * 1.25)
            rows.append(row)
    return rows


def campaign(fw, allocator, deadline, path, receipt, cases, progress):
    spec = receipt["plan"]
    tier, model, approval = fw.config(dict(spec, objective="item-619", minutes=SECONDS // 60))
    state = fw.broker.BoundedBroker(
        approval, allocator, approval.max_cu, approval.max_minutes, fw.broker.RATE_UPPER_BOUNDS,
        now=time.monotonic, max_concurrent=1, teardown_buffer_cu=0.25, retry_teardown=False)
    threads = []
    try:
        for target in (state.monitor, state.refresh):
            worker = threading.Thread(target=target, daemon=True)
            worker.start()
            threads.append(worker)
        entry = state.acquire(dict(owner=approval.owner, model=model, gpu=tier,
                                   max_cu=approval.max_cu, max_minutes=approval.max_minutes),
                              deadline=deadline - fw.watch.SETTLEMENT_RESERVE_SECONDS)
        lease = state.validate(entry["lease_id"], entry["lease_token"], model, None)
        usage = allocator.usage(5)
        state._check_usage(usage)
        check(usage.count == 1 and 0 < usage.rate <= lease.rate, "unverified billing")
        receipt.update(session=lease.session, rate=usage.rate)
        exp._atomic_json(path / "receipt.json", receipt)
        rows = run_pairs(path, spec, cases, progress, state, lease, usage.rate)
        for j, row in enumerate(rows, spec["start"]):
            check(exp._read_json(path / f"chain-{j:03}.json") == row, "persisted pair mismatch")
        state._time_left(lease)
        return rows
    finally:
        try:
            state.shutdown()
        finally:
            for worker in threads:
                worker.join(timeout=5)
            receipt["shutdown_clean"] = (state.lease is None and not state.last_error
                                         and not any(t.is_alive() for t in threads))
            receipt["broker_cu_bound"] = state.spent_cu
            receipt["overshoots"] = state.overshoot_events


def supervised(fw, path, receipt, cases, progress):
    """One account claim from before allocation through independent idle checks."""
    spec = receipt["plan"]
    allocator = fw.broker.ColabAllocator(10, fresh_connection=True)
    allocator.binary = fw.broker.COLAB_WRAPPER
    lock = fw.spend_lock.SpendLock()
    start = time.monotonic()
    deadline = start + SECONDS
    run_id = "exp74-" + receipt["approval"]
    receipt.update(queue_seconds=0, capacity_seconds=600, max_assign_attempts=spec["max_assign_attempts"], clear=False)
    fw.watch.await_claim(lock, receipt, deadline)
    code, _ = lock.claim(holder="exp74", kind="worker", run_id=run_id, resource="colab",
                         cu_cap=spec["max_cu"], usd_cap=None,
                         expected_end=fw.spend_lock.now_utc() + timedelta(seconds=SECONDS + 300))
    check(code == 0, "spend lock unavailable")
    invoked = False
    try:
        before = allocator.usage(10)
        check(before.count == before.rate == 0 and before.balance >= spec["max_cu"]
              and not allocator.sessions(10), "account not exclusively idle")
        policy = fw.watch.decide(receipt, "admission", "idle", deadline)
        check(policy["decision"] == "ADMIT" and policy["capacity_seconds"] == 600
              and policy["max_assign_attempts"] == spec["max_assign_attempts"]
              and policy["poll_delays"] == list(fw.POLL_DELAYS)
              and policy["reconciliation_seconds"] == fw.RECONCILIATION_SECONDS,
              "Summonr held admission")
        allocator.watch = policy
        allocator.settlement_reserve = fw.watch.SETTLEMENT_RESERVE_SECONDS
        receipt.update(before=before.balance, events=allocator.events,
                       diagnostics=allocator.diagnostics, transport=allocator.transport_diagnostics)
        exp._atomic_json(path / "receipt.json", receipt)
        invoked = True
        rows = campaign(fw, allocator, deadline, path, receipt, cases, progress)
    finally:
        if invoked:
            receipt["attempts_used"] = allocator.assign_attempts_used
            receipt["orphan_notebooks"] = [allocator.notebooks[k][0] for k in
                (allocator.uncertain | allocator.endpoints.keys()) if k in allocator.notebooks]
            after = allocator.usage(10)
            sessions = allocator.sessions(10)
            idle = (receipt.get("shutdown_clean") and not allocator.uncertain and not allocator.endpoints
                    and after.count == after.rate == 0 and not sessions)
            verdict = fw.watch.decide(receipt, "settlement", "idle" if idle else "uncertain", deadline)
            receipt.update(after=after.balance, balance_delta_cu=before.balance-after.balance)
            check(idle and verdict["decision"] == "RELEASE", "teardown uncertain, lock held")
        code, _ = lock.release(run_id=run_id, holder="exp74")
        check(code == 0, "check spend lock")
        receipt.update(clear=True, seconds=time.monotonic()-start)
    check(0 < receipt["seconds"] < SECONDS and not receipt["overshoots"]
          and 0 < receipt["balance_delta_cu"] < spec["max_cu"], "unknown spend or cutoff")
    return rows


def execute(fw, folder, spec, decision, cases, rows, progress):
    path = folder / str(spec["ordinal"])
    path.mkdir(mode=0o700)
    receipt = dict(plan=spec, approval=decision, status="active", clear=False)
    exp._atomic_json(path / "receipt.json", receipt)
    try:
        rows.extend(supervised(fw, path, receipt, cases, progress))
        preflight()
        check(pins() == spec["pins"] and progress["next_chain"] == spec["end"]
              and progress["safety_gate"]["status"] == "passed", "drift or incomplete slice")
        if len(rows) == exp.HOLDOUT:
            exp._atomic_json(path / "analysis.json", exp.panel(rows))
        receipt.update(status="settled", progress=progress)
        exp._atomic_json(path / "receipt.json", receipt)
        exp._atomic_json(path / "seal.json", exp._digest(receipt))
    except BaseException as exc:
        reason = str(exc) if type(exc) is ValueError and re.fullmatch(r"[A-Za-z_ ,]{1,90}", str(exc)) else type(exc).__name__
        receipt.update(status="void", reason=reason)
        exp._atomic_json(path / "receipt.json", receipt)
        raise
    return dict(status="complete" if len(rows) == exp.HOLDOUT else "planned_pause",
                pairs=len(rows), seconds=receipt["seconds"], cu=receipt["balance_delta_cu"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slice", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", help="owner decision ID for this slice")
    parser.add_argument("--digest")
    args = parser.parse_args()
    if args.live:
        if not (args.digest and args.approval and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.approval)):
            parser.error("live requires a separate slice decision and plan digest")
    elif args.approval or args.digest:
        parser.error("approval applies only to live execution")
    os.umask(0o077)
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / ".lock").open("a") as lock, runtime() as fw:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cases = preflight()
        rows, prior, progress = restore(STORE, cases, args.slice)
        check(not (STORE / str(args.slice)).exists(), "slice already attempted, inspect receipt")
        spec = plan(args.slice, prior)
        digest = exp._digest(spec)
        if not args.live:
            print(json.dumps(dict(spec, digest=digest, mode="offline"), indent=2))
            return
        check(args.digest == digest and args.approval not in [r["approval"] for r in prior],
              "wrong digest or reused decision")
        check(not os.environ.get("LAB_SPEND_LOCK"), "shared default spend lock required")
        check(not command("git", "status", "--porcelain"), "live requires a clean worktree")
        # An owner-issued file is consumed once, before any provider operation.
        grant = STORE / ("approve-" + args.approval + ".json")
        check(exp._read_json(grant) == dict(approval=args.approval, digest=digest, slice=args.slice),
              "missing or mismatched owner grant")
        used = STORE / ("used-" + args.approval + ".json")
        os.link(grant, used)
        grant.unlink()
        def interrupted(*_):
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise InterruptedError()
        signal.signal(signal.SIGTERM, interrupted)
        print(json.dumps(execute(fw, STORE, spec, args.approval, cases, rows, progress)))


if __name__ == "__main__":
    main()
