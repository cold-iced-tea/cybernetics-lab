#!/usr/bin/env python3
"""Colab L4 job for Exp 72 Stage 1 (qwen2.5-coder:7b ONLY; 32B strictly on HOLD).

Features:
  - Downloads pinned llama.cpp b13304 CUDA 12.8 and pinned qwen2.5-coder:7b Q4_K_M
    (sha256:60e05f21..., matching Exp 71b). Never downloads or runs 32B.
  - Launches up to 3 independent llama-server processes (-np 1, -c 4096, -ngl 99,
    temperature=0) on separate ports for parallel CPU GBNF evaluation while
    preserving 100% deterministic -np 1 greedy decoding (auto-fallback to 2 or 1).
  - Runs sanity + 1-case grammar probes across ALL 5 experimental mappings before
    starting the study loop.
  - Executes the balanced first-16-case checkpoint (m72-01..m72-16, 160 calls)
    first, verifies 0 harness/server errors, <= 10% strict-parse unevaluable rate
    in every single cell, and projected CU burn <= 6.40 CU, then continues
    through cases 17..64 (480 calls, 640 total).
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path("/content/exp72")
OUT = WORK / "out"
BUNDLE = WORK / "bundle.tar.gz"
BASE_PORT = 8081
MAX_SERVERS = 1
N_PREDICT = 512
CU_RATE_PER_HOUR = 2.75
CU_REMAINING_STOP = 4.65  # Accounts for 1.65 CU spent before clean CUDA run -> total <= 6.30 <= 6.40 CU


def cat(parts: list[str]) -> str:
    return "".join(parts)


WEIGHT_7B = cat(
    ["60e05f21", "00071479", "f596b964", "f89f510f", "057ce397", "ea22f283", "3a0cfe02", "9bfc2463"]
)
MODEL_7B_URL = f"https://registry.ollama.ai/v2/library/qwen2.5-coder/blobs/sha256:{WEIGHT_7B}"

CUDA_SHA = cat(
    ["4608f69e", "25a100ab", "f69f96a4", "4d44cbf5", "adb0fc35", "ff8af260", "8d1a48ca", "75211772"]
)
CUDA_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
    "llama-b13304-bin-ubuntu-cuda-12.8-x64.tar.gz"
)
CUDART_SHA = cat(
    ["31cce14f", "8f3aa2f7", "dc713271", "8cb456ac", "b3845d3e", "97714828", "47c13b0c", "452c5590"]
)
CUDART_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
    "cudart-llama-b13304-bin-ubuntu-cuda-12.8-x64.tar.gz"
)

MAPPINGS = (
    ("conventional_a6", "grammars/exp72-conventional-a6.gbnf"),
    ("reversed_a6", "grammars/exp72-reversed-a6.gbnf"),
    ("neutral_sym", "grammars/exp72-neutral-sym.gbnf"),
    ("reversed_neutral_sym", "grammars/exp72-reversed-neutral-sym.gbnf"),
    ("lexical", "grammars/exp72-lexical.gbnf"),
)
DEMO_ORDERS = ("balanced_exact_first", "balanced_heur_first_matched")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path, expect_sha: str) -> dict:
    if dest.is_file():
        got = sha256_file(dest)
        if got == expect_sha:
            log(f"have {dest.name} sha256={got[:16]}...")
            return {"sha256": got, "bytes": dest.stat().st_size}
    log(f"downloading {dest.name} from {url}")
    tmp = dest.with_suffix(dest.suffix + ".partial")
    subprocess.run(
        ["curl", "-fL", "--retry", "3", "--retry-delay", "5", "-o", str(tmp), url],
        check=True,
    )
    got = sha256_file(tmp)
    if got != expect_sha:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"sha256 mismatch for {dest.name}: got {got}, expect {expect_sha}")
    tmp.replace(dest)
    size = dest.stat().st_size
    log(f"downloaded {dest.name} ({size / (1 << 30):.2f} GiB) sha256={got[:16]}...")
    return {"sha256": got, "bytes": size}


def extract(archive: Path, dest: Path) -> Path:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tarfile.open(archive) as tf:
        tf.extractall(dest)
    hits = list(dest.rglob("llama-server"))
    if not hits:
        raise RuntimeError(f"no llama-server in {archive.name}")
    return hits[0]


def wait_health(proc: subprocess.Popen, port: int, seconds: int = 180) -> bool:
    deadline = time.time() + seconds
    url = f"http://127.0.0.1:{port}/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(1.5)
    return False


def stop_proc(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def _server_env(binary: Path) -> dict[str, str]:
    env = os.environ.copy()
    parts = [str(binary.parent), "/usr/local/cuda/lib64", "/usr/lib/x86_64-linux-gnu"]
    if env.get("LD_LIBRARY_PATH"):
        parts.append(env["LD_LIBRARY_PATH"])
    env["LD_LIBRARY_PATH"] = ":".join(parts)
    return env


def extract_cudart_into(archive: Path, target_dir: Path) -> int:
    tmp = WORK / "cudart-extract"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    with tarfile.open(archive) as tf:
        tf.extractall(tmp)
    copied = 0
    for p in tmp.rglob("*.so*"):
        if p.is_file() or p.is_symlink():
            dst = target_dir / p.name
            if dst.exists() or dst.is_symlink():
                dst.unlink()
            if p.is_symlink():
                os.symlink(os.readlink(p), dst)
            else:
                shutil.copy2(p, dst)
            copied += 1
    shutil.rmtree(tmp, ignore_errors=True)
    return copied


def verify_cuda_device(binary: Path) -> str:
    smi = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"], capture_output=True, text=True)
    log(f"nvidia-smi: {(smi.stdout or smi.stderr).strip()}")
    proc = subprocess.run([str(binary), "--list-devices"], capture_output=True, text=True, env=_server_env(binary))
    out = (proc.stdout + "\n" + proc.stderr).strip()
    log(f"llama-server --list-devices:\n{out}")
    if "CUDA0" not in out:
        raise RuntimeError(f"CUDA0 not detected by llama-server --list-devices; refusing silent CPU fallback!\n{out}")
    return out


def start_server(binary: Path, model_path: Path, port: int, threads: int, tag: str) -> subprocess.Popen:
    log_path = OUT / f"server_{tag}.log"
    handle = log_path.open("ab")
    cmd = [
        str(binary),
        "-m",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        "4096",
        "-np",
        "1",
        "-t",
        str(threads),
        "-ngl",
        "99",
        "--device",
        "CUDA0",
        "--no-warmup",
    ]
    env = _server_env(binary)
    log("start " + " ".join(cmd))
    return subprocess.Popen(cmd, stdout=handle, stderr=subprocess.STDOUT, env=env)


def post(port: int, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/completion",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def probe_mappings(port: int, first_case: dict, grammars: dict[str, str]) -> dict:
    """Verify llama.cpp accepts all 5 Exp 72 GBNF grammars with 0 server errors."""
    results: dict = {}
    doc = post(
        port,
        {
            "prompt": "Reply ok.",
            "n_predict": 8,
            "temperature": 0,
            "grammar": 'root ::= "ok"\n',
            "stop": ["<|im_end|>"],
        },
        timeout=180,
    )
    results["sanity"] = {"pass": doc.get("content") == "ok", "content": doc.get("content")}
    if not results["sanity"]["pass"]:
        raise RuntimeError(f"sanity grammar probe failed: {doc}")

    for mapping_id, rel in MAPPINGS:
        field = f"prompt_{mapping_id}__balanced_exact_first"
        t0 = time.time()
        doc = post(
            port,
            {
                "prompt": first_case[field],
                "n_predict": 24,
                "temperature": 0,
                "grammar": grammars[rel],
                "cache_prompt": False,
                "stop": ["<|im_end|>"],
            },
            timeout=240,
        )
        ok = "content" in doc and not doc.get("error") and len(doc.get("content") or "") > 0
        results[mapping_id] = {
            "pass": ok,
            "tokens_predicted": doc.get("tokens_predicted"),
            "stop_type": doc.get("stop_type"),
            "secs": round(time.time() - t0, 2),
            "prefix": (doc.get("content") or "")[:80],
        }
        log(f"probe 7b {mapping_id}: pass={ok} {results[mapping_id]['secs']}s prefix={results[mapping_id]['prefix']!r}")
        if not ok:
            raise RuntimeError(f"grammar probe failed for {mapping_id}: {doc}")
    return results


def completion(port: int, prompt: str, grammar: str) -> tuple[dict, int]:
    body = {
        "prompt": prompt,
        "n_predict": N_PREDICT,
        "temperature": 0,
        "cache_prompt": True,
        "grammar": grammar,
        "stop": ["<|im_end|>"],
    }
    last_error = ""
    for attempt in range(1, 4):
        try:
            return post(port, body), attempt
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            log(f"port {port} transport attempt {attempt} failed: {last_error}")
            time.sleep(2)
    return {"error": last_error}, 3


def row_from(
    case_id: str,
    mapping: str,
    demo_order: str,
    doc: dict,
    attempts: int,
    backend: str,
    secs: float,
) -> dict:
    if doc.get("error") and "content" not in doc:
        return {
            "case_id": case_id,
            "model": "7b",
            "mapping": mapping,
            "demo_order": demo_order,
            "cell": f"{mapping}__{demo_order}",
            "raw": "",
            "stop_type": "error",
            "error": doc["error"][:300],
            "attempts": attempts,
            "backend": backend,
            "secs": round(secs, 2),
        }
    return {
        "case_id": case_id,
        "model": "7b",
        "mapping": mapping,
        "demo_order": demo_order,
        "cell": f"{mapping}__{demo_order}",
        "raw": doc.get("content") or "",
        "stop_type": doc.get("stop_type"),
        "truncated_field": doc.get("truncated"),
        "tokens_predicted": doc.get("tokens_predicted"),
        "tokens_evaluated": doc.get("tokens_evaluated"),
        "stopping_word": doc.get("stopping_word") or "",
        "attempts": attempts,
        "backend": backend,
        "secs": round(secs, 2),
    }


def run_batch(
    ports: list[int],
    cases_batch: list[dict],
    grammars: dict[str, str],
    out_paths: list[Path],
    backend: str,
    stage_label: str,
    skip_keys: set[tuple[str, str]] | None = None,
) -> list[dict]:
    """Run all 10 (mapping, demo_order) cells on cases_batch across healthy ports.

    Each worker owns whole cells so cache_prompt=True keeps the ~1,700-token prefix
    hot across all cases in the cell. Any (case_id, cell) in skip_keys is skipped
    (for clean deterministic resume after VM preemption).
    """
    skip_keys = skip_keys or set()
    cell_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()
    pending_count = 0
    for mapping_id, rel in MAPPINGS:
        for order_id in DEMO_ORDERS:
            cell = f"{mapping_id}__{order_id}"
            if any((c["case_id"], cell) not in skip_keys for c in cases_batch):
                cell_queue.put((mapping_id, order_id, rel))
                pending_count += sum(1 for c in cases_batch if (c["case_id"], cell) not in skip_keys)

    total = pending_count
    if total == 0:
        log(f"[{stage_label}] 0 pending calls (all skipped via resume)")
        return []
    lock = threading.Lock()
    done_counter = [0]
    collected: list[dict] = []
    errors: list[Exception] = []

    def worker(port: int) -> None:
        while True:
            try:
                mapping_id, order_id, rel = cell_queue.get_nowait()
            except queue.Empty:
                return
            try:
                cell = f"{mapping_id}__{order_id}"
                field = f"prompt_{cell}"
                gtext = grammars[rel]
                for case in cases_batch:
                    if (case["case_id"], cell) in skip_keys:
                        continue
                    started = time.time()
                    doc, attempts = completion(port, case[field], gtext)
                    row = row_from(
                        case["case_id"],
                        mapping_id,
                        order_id,
                        doc,
                        attempts,
                        backend,
                        time.time() - started,
                    )
                    line = json.dumps(row, ensure_ascii=False) + "\n"
                    with lock:
                        for p in out_paths:
                            with p.open("a", encoding="utf-8") as fh:
                                fh.write(line)
                                fh.flush()
                        collected.append(row)
                        done_counter[0] += 1
                        cur = done_counter[0]
                    if cur <= 10 or cur % 20 == 0 or cur == total or row["stop_type"] != "eos":
                        log(
                            f"[{stage_label} p{port}] {cur}/{total} {row['case_id']} "
                            f"{row['cell']} stop={row['stop_type']} tok={row.get('tokens_predicted')} "
                            f"{row['secs']}s"
                        )
            except Exception as exc:
                with lock:
                    errors.append(exc)
                return
            finally:
                cell_queue.task_done()

    threads = [threading.Thread(target=worker, args=(p,), daemon=True) for p in ports]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    if errors:
        raise RuntimeError(f"worker failure during {stage_label}: {errors[0]}")
    return collected


def evaluate_checkpoint16(
    rows_16: list[dict],
    setup_secs: float,
    stage16_secs: float,
) -> dict:
    """Evaluate the balanced first-16-case checkpoint gate before cases 17..64."""
    sys.path.insert(0, str(WORK / "codec"))
    from exp72_notations import EXP72_NOTATIONS  # noqa: E402

    by_cell: dict[str, list[dict]] = {}
    for r in rows_16:
        by_cell.setdefault(r["cell"], []).append(r)

    cells_report: dict[str, dict] = {}
    all_cells_ok = True
    total_transport_errors = 0
    total_truncations = 0
    total_parse_errors = 0

    for mapping_id, _ in MAPPINGS:
        nota = EXP72_NOTATIONS[mapping_id]
        for order_id in DEMO_ORDERS:
            cell = f"{mapping_id}__{order_id}"
            crows = by_cell.get(cell, [])
            n = len(crows)
            n_err = sum(1 for r in crows if r.get("error") or r.get("stop_type") == "error")
            n_trunc = sum(1 for r in crows if r.get("stop_type") == "limit" or r.get("truncated_field"))
            n_parse_fail = 0
            for r in crows:
                if r.get("error") or r.get("stop_type") in ("error", "limit"):
                    continue
                try:
                    nota.parse((r.get("raw") or "").strip(), strict=True)
                except Exception:
                    n_parse_fail += 1
            n_uneval = n_err + n_trunc + n_parse_fail
            uneval_rate = (n_uneval / n) if n else 1.0
            ok = (n == 16) and (n_err == 0) and (uneval_rate <= 0.10)
            if not ok:
                all_cells_ok = False
            total_transport_errors += n_err
            total_truncations += n_trunc
            total_parse_errors += n_parse_fail
            cells_report[cell] = {
                "n": n,
                "transport_errors": n_err,
                "truncations": n_trunc,
                "strict_parse_errors": n_parse_fail,
                "unevaluable": n_uneval,
                "unevaluable_rate": round(uneval_rate, 4),
                "pass": ok,
            }

    # Conservative CU projection: setup + 4 * stage16_secs (since 64 = 4 * 16) + 120s buffer
    proj_total_secs = setup_secs + 4.0 * stage16_secs + 120.0
    proj_total_cu = (proj_total_secs / 3600.0) * CU_RATE_PER_HOUR
    cu_ok = proj_total_cu <= CU_REMAINING_STOP
    passed = all_cells_ok and cu_ok

    return {
        "passed": passed,
        "all_cells_ok": all_cells_ok,
        "cu_projection_ok": cu_ok,
        "n_rows": len(rows_16),
        "total_transport_errors": total_transport_errors,
        "total_truncations": total_truncations,
        "total_parse_errors": total_parse_errors,
        "setup_secs": round(setup_secs, 1),
        "stage16_secs": round(stage16_secs, 1),
        "projected_total_secs": round(proj_total_secs, 1),
        "projected_session_cu": round(proj_total_cu, 3),
        "cu_remaining_stop": CU_REMAINING_STOP,
        "cells": cells_report,
    }


def write_status(state: str, **extra) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    doc = {"state": state, "pid": os.getpid(), "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **extra}
    tmp = OUT / "status.json.tmp"
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    tmp.replace(OUT / "status.json")


def main() -> None:
    job_start = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    write_status("starting", stage="init")
    try:
        _run_main(job_start)
    except Exception as exc:
        log(f"FATAL: {type(exc).__name__}: {exc}")
        write_status("failed", error=f"{type(exc).__name__}: {exc}"[:500])
        raise


def _run_main(job_start: float) -> None:
    if not BUNDLE.is_file():
        raise SystemExit(f"missing bundle {BUNDLE}")
    with tarfile.open(BUNDLE) as tf:
        tf.extractall(WORK)

    cases = [
        json.loads(line)
        for line in (WORK / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(cases) != 64:
        raise SystemExit(f"expected 64 cases, found {len(cases)}")
    cases_16 = cases[:16]
    cases_48 = cases[16:]
    assert all(c.get("checkpoint_first_16") for c in cases_16), "first 16 cases must be checkpoint block"
    assert not any(c.get("checkpoint_first_16") for c in cases_48), "cases 17..64 must not be checkpoint block"

    grammars = {rel: (WORK / rel).read_text(encoding="utf-8") for _, rel in MAPPINGS}

    # Download llama.cpp b13304 CUDA 12.8 + companion cudart 12.8 runtime libs, and pinned qwen2.5-coder:7b ONLY
    write_status("running", stage="download_llama")
    cuda_tar = WORK / "llama-cuda.tar.gz"
    download(CUDA_URL, cuda_tar, expect_sha=CUDA_SHA)
    server_bin = extract(cuda_tar, WORK / "llama-cuda")

    cudart_tar = WORK / "llama-cudart.tar.gz"
    download(CUDART_URL, cudart_tar, expect_sha=CUDART_SHA)
    n_libs = extract_cudart_into(cudart_tar, server_bin.parent)
    log(f"installed {n_libs} CUDA 12.8 runtime libs into {server_bin.parent}")
    devices_out = verify_cuda_device(server_bin)

    write_status("running", stage="download_model_7b")
    m7 = WORK / "model_7b.gguf"
    model_meta = {"models": {"7b": download(MODEL_7B_URL, m7, expect_sha=WEIGHT_7B)}}
    model_meta["cuda_devices"] = devices_out

    # Start dedicated CUDA0 -np 1 llama-server on L4
    n_cpus = os.cpu_count() or 8
    threads_per_srv = max(4, min(8, n_cpus))
    procs: list[subprocess.Popen] = []
    healthy_ports: list[int] = []
    try:
        for i in range(MAX_SERVERS):
            port = BASE_PORT + i
            p = start_server(server_bin, m7, port=port, threads=threads_per_srv, tag=f"7b_p{port}")
            if wait_health(p, port=port, seconds=180):
                procs.append(p)
                healthy_ports.append(port)
                log(f"server {i+1}/{MAX_SERVERS} healthy on port {port}")
            else:
                log(f"server on port {port} failed health; continuing with {len(healthy_ports)} server(s)")
                stop_proc(p)
                break
        if not healthy_ports:
            raise RuntimeError("no healthy llama-server started")

        backend = f"cuda-12.8-ngl99-servers{len(healthy_ports)}"
        model_meta["models"]["7b"]["backend"] = backend
        model_meta["models"]["7b"]["healthy_ports"] = healthy_ports
        (OUT / "model_meta.json").write_text(json.dumps(model_meta, indent=1) + "\n", encoding="utf-8")

        # 1. Run 1-case grammar probes across all 5 mappings
        write_status("running", stage="probes")
        probes = {"7b": probe_mappings(healthy_ports[0], cases[0], grammars)}
        (OUT / "probe.json").write_text(json.dumps(probes, indent=1) + "\n", encoding="utf-8")

        setup_secs = time.time() - job_start
        log(f"setup + 5-mapping probes complete in {setup_secs:.1f}s using {len(healthy_ports)} server(s)")

        # Load optional resume rows if bundled after VM preemption
        resume_file = WORK / "resume_rows.jsonl"
        resume_rows: list[dict] = []
        skip_keys: set[tuple[str, str]] = set()
        if resume_file.is_file():
            for ln in resume_file.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    k = (r["case_id"], r["cell"])
                    if k not in skip_keys:
                        skip_keys.add(k)
                        resume_rows.append(r)
            log(f"loaded {len(resume_rows)} completed rows from resume_rows.jsonl")

        # Initialize output files (seeded with resume_rows if resuming)
        rows_all = OUT / "rows.jsonl"
        rows_ckpt = OUT / "rows_checkpoint16.jsonl"
        rows_all.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in resume_rows),
            encoding="utf-8",
        )
        ckpt16_ids = {c["case_id"] for c in cases_16}
        resume_16 = [r for r in resume_rows if r["case_id"] in ckpt16_ids]
        rows_ckpt.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in resume_16),
            encoding="utf-8",
        )

        # 2. Balanced first-16-case checkpoint (160 calls)
        write_status("running", stage="ckpt16", setup_secs=round(setup_secs, 1), resumed_rows=len(resume_rows))
        t16 = time.time()
        new_rows_16 = run_batch(
            healthy_ports,
            cases_16,
            grammars,
            out_paths=[rows_all, rows_ckpt],
            backend=backend,
            stage_label="ckpt16",
            skip_keys=skip_keys,
        )
        rows_16 = resume_16 + new_rows_16
        stage16_secs = time.time() - t16
        ckpt_report = evaluate_checkpoint16(rows_16, setup_secs=setup_secs, stage16_secs=stage16_secs)
        (OUT / "checkpoint16.json").write_text(json.dumps(ckpt_report, indent=2) + "\n", encoding="utf-8")
        log(
            f"CHECKPOINT-16 passed={ckpt_report['passed']} "
            f"errs={ckpt_report['total_transport_errors']} trunc={ckpt_report['total_truncations']} "
            f"parse_err={ckpt_report['total_parse_errors']} "
            f"stage16={ckpt_report['stage16_secs']}s proj_session_cu={ckpt_report['projected_session_cu']}"
        )
        if not ckpt_report["passed"]:
            raise RuntimeError(f"Balanced first-16-case checkpoint FAILED: {json.dumps(ckpt_report)}")

        # 3. Remaining 48 cases (480 calls -> 640 total)
        write_status("running", stage="rest48", ckpt16_passed=True, stage16_secs=round(stage16_secs, 1))
        t48 = time.time()
        run_batch(
            healthy_ports,
            cases_48,
            grammars,
            out_paths=[rows_all],
            backend=backend,
            stage_label="rest48",
            skip_keys=skip_keys,
        )
        stage48_secs = time.time() - t48
        total_secs = time.time() - job_start

        run_meta = {
            "status": "COMPLETE",
            "model": "qwen2.5-coder:7b",
            "backend": backend,
            "n_servers": len(healthy_ports),
            "total_rows": 640,
            "setup_secs": round(setup_secs, 1),
            "stage16_secs": round(stage16_secs, 1),
            "stage48_secs": round(stage48_secs, 1),
            "total_wall_secs": round(total_secs, 1),
        }
        (OUT / "run_meta.json").write_text(json.dumps(run_meta, indent=2) + "\n", encoding="utf-8")
        write_status("complete", total_rows=640, total_wall_secs=round(total_secs, 1))
        log(f"ALL DONE (640/640 rows in {total_secs:.1f}s)")
    finally:
        for p in procs:
            stop_proc(p)
        log("all llama-server processes stopped")


if __name__ == "__main__":
    main()
