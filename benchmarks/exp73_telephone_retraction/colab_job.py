#!/usr/bin/env python3
"""Colab L4 CUDA0 job for Exp 73 Stage 1 (7-Arm Telephone & Retraction, qwen2.5-coder:7b ONLY).

Scope & Guardrails:
  - Pinned llama.cpp b13304 CUDA 12.8 + companion cudart-12.8 libs; asserts CUDA0 via
    --list-devices and runs llama-server with --device CUDA0 -ngl 99 -c 8192 -np 1.
  - Pinned qwen2.5-coder:7b Q4_K_M (sha256:60e05f21...) ONLY. NEVER downloads or runs 32B.
  - Uniform unconstrained greedy decoding (temperature=0, n_predict=1536, cache_prompt=true)
    across all 6 model-mediated arms (A-F) to eliminate any GBNF-asymmetry confound.
  - Runs 1-case smoke probes across all 6 model arms (A-F) before the study loop.
  - Gate 3B: executes balanced first-8-chain checkpoint (ch73-01..ch73-08, 192 calls),
    writes checkpoint8.json + rows_checkpoint8.jsonl, verifies 0 truncations, 0 transport
    errors, and projected total 48-chain CU <= 11.00 CU internal stop (<= 12.00 CU hard cap).
  - Proceeds through chains 9..48 (960 calls -> 1,152 total LLM calls) with deterministic
    resume support and incremental streaming to rows.jsonl.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path("/content/exp73")
OUT = WORK / "out"
BUNDLE = WORK / "bundle.tar.gz"
PORT = 8081
CONTEXT_SIZE = 8192
N_PREDICT = 1536
CU_RATE_PER_HOUR = 2.75
INTERNAL_STOP_CU = 11.00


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


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def write_status(state: str, **extra) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    doc = {
        "state": state,
        "pid": os.getpid(),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **extra,
    }
    tmp = OUT / "status.json.tmp"
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    tmp.replace(OUT / "status.json")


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
    smi = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
        capture_output=True,
        text=True,
    )
    log(f"nvidia-smi: {(smi.stdout or smi.stderr).strip()}")
    proc = subprocess.run(
        [str(binary), "--list-devices"],
        capture_output=True,
        text=True,
        env=_server_env(binary),
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    log(f"llama-server --list-devices:\n{out}")
    if "CUDA0" not in out:
        raise RuntimeError(f"CUDA0 not detected by llama-server --list-devices; refusing CPU fallback!\n{out}")
    return out


def start_server(binary: Path, model_path: Path, port: int, threads: int) -> subprocess.Popen:
    log_path = OUT / f"server_7b_p{port}.log"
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
        str(CONTEXT_SIZE),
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
    log("start " + " ".join(cmd))
    return subprocess.Popen(cmd, stdout=handle, stderr=subprocess.STDOUT, env=_server_env(binary))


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


def post(port: int, body: dict, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/completion",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def completion(port: int, prompt: str, *, n_predict: int = N_PREDICT, cache_prompt: bool = True) -> tuple[dict, int]:
    body = {
        "prompt": prompt,
        "n_predict": n_predict,
        "temperature": 0,
        "cache_prompt": cache_prompt,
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


def row_from(chain_id: str, arm: str, hop: int, doc: dict, attempts: int, backend: str, secs: float) -> dict:
    if doc.get("error") and "content" not in doc:
        return {
            "chain_id": chain_id,
            "arm": arm,
            "hop": hop,
            "model": "qwen2.5-coder:7b",
            "raw": "",
            "stop_type": "error",
            "error": str(doc["error"])[:300],
            "attempts": attempts,
            "backend": backend,
            "secs": round(secs, 2),
        }
    return {
        "chain_id": chain_id,
        "arm": arm,
        "hop": hop,
        "model": "qwen2.5-coder:7b",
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


def run_probes(port: int, first_chain: dict) -> dict:
    sys.path.insert(0, str(WORK / "codec"))
    sys.path.insert(0, str(WORK))
    from arm_codecs import MODEL_ARM_IDS  # noqa: E402
    from prompts import build_hop1_prompt  # noqa: E402

    results: dict = {}
    doc = post(
        port,
        {
            "prompt": (
                "<|im_start|>system\nYou are Qwen, created by Alibaba Cloud. You are a helpful assistant.<|im_end|>\n"
                "<|im_start|>user\nReply with the single word ok.<|im_end|>\n"
                "<|im_start|>assistant\n"
            ),
            "n_predict": 8,
            "temperature": 0,
            "stop": ["<|im_end|>"],
        },
        timeout=120,
    )
    results["sanity"] = {"pass": bool(doc.get("content")), "content": (doc.get("content") or "")[:40]}
    if not results["sanity"]["pass"]:
        raise RuntimeError(f"sanity probe failed: {doc}")

    for arm in MODEL_ARM_IDS:
        t0 = time.time()
        prompt = build_hop1_prompt(arm, first_chain)
        doc, _ = completion(port, prompt, n_predict=64, cache_prompt=False)
        ok = "content" in doc and not doc.get("error") and len((doc.get("content") or "").strip()) > 0
        results[arm] = {
            "pass": ok,
            "tokens_evaluated": doc.get("tokens_evaluated"),
            "tokens_predicted": doc.get("tokens_predicted"),
            "stop_type": doc.get("stop_type"),
            "secs": round(time.time() - t0, 2),
            "prefix": (doc.get("content") or "")[:90],
        }
        log(
            f"probe 7b {arm}: pass={ok} eval={results[arm]['tokens_evaluated']} "
            f"pred={results[arm]['tokens_predicted']} {results[arm]['secs']}s"
        )
        if not ok:
            raise RuntimeError(f"smoke probe failed for {arm}: {doc}")
    return results


def run_batch(
    port: int,
    chains_batch: list[dict],
    out_paths: list[Path],
    backend: str,
    stage_label: str,
    resume_map: dict[tuple[str, str, int], dict],
) -> list[dict]:
    """Run all 6 model arms x 4 sequential hops across chains_batch.

    Iterates arm-by-arm so llama-server cache_prompt=True keeps each arm's shared
    rubric + format-card + 2-shot demo prefix hot in GPU KV cache.
    """
    sys.path.insert(0, str(WORK / "codec"))
    sys.path.insert(0, str(WORK))
    from arm_codecs import MODEL_ARM_IDS  # noqa: E402
    from prompts import (  # noqa: E402
        build_hop1_prompt,
        build_hop2_prompt,
        build_hop3_prompt,
        build_hop4_prompt,
    )

    total_calls = len(MODEL_ARM_IDS) * len(chains_batch) * 4
    done = 0
    collected: list[dict] = []

    for arm in MODEL_ARM_IDS:
        for ch in chains_batch:
            cid = ch["chain_id"]
            prev_raw = ""
            for hop in (1, 2, 3, 4):
                key = (cid, arm, hop)
                done += 1
                if key in resume_map:
                    row = resume_map[key]
                    prev_raw = row.get("raw") or ""
                    collected.append(row)
                    continue

                if hop == 1:
                    prompt = build_hop1_prompt(arm, ch)
                elif hop == 2:
                    prompt = build_hop2_prompt(arm, ch, prev_raw)
                elif hop == 3:
                    prompt = build_hop3_prompt(arm, ch, prev_raw)
                else:
                    prompt = build_hop4_prompt(arm, ch, prev_raw)

                t0 = time.time()
                doc, attempts = completion(port, prompt, n_predict=N_PREDICT, cache_prompt=True)
                row = row_from(cid, arm, hop, doc, attempts, backend, time.time() - t0)
                prev_raw = row.get("raw") or ""
                line = json.dumps(row, ensure_ascii=False) + "\n"
                for p in out_paths:
                    with p.open("a", encoding="utf-8") as fh:
                        fh.write(line)
                        fh.flush()
                collected.append(row)

                if done <= 12 or done % 16 == 0 or done == total_calls or row["stop_type"] != "eos":
                    log(
                        f"[{stage_label}] {done}/{total_calls} {cid} {arm} H{hop} "
                        f"stop={row['stop_type']} tok={row.get('tokens_predicted')} "
                        f"eval={row.get('tokens_evaluated')} {row['secs']}s"
                    )
    return collected


def evaluate_checkpoint8(
    rows_8: list[dict],
    chains_8: list[dict],
    setup_secs: float,
    stage8_secs: float,
) -> dict:
    """Gate 3B: evaluate balanced first-8-chain checkpoint (192 calls) before chains 9..48."""
    sys.path.insert(0, str(WORK / "codec"))
    sys.path.insert(0, str(WORK))
    from arm_codecs import MODEL_ARM_IDS, normalize_state_ir, parse_arm  # noqa: E402
    from exp72_notations import A1  # noqa: E402

    chain_map = {c["chain_id"]: c for c in chains_8}
    by_arm: dict[str, list[dict]] = {a: [] for a in MODEL_ARM_IDS}
    for r in rows_8:
        by_arm[r["arm"]].append(r)

    per_arm: dict[str, dict] = {}
    total_errors = 0
    total_truncs = 0

    for arm in MODEL_ARM_IDS:
        arows = by_arm[arm]
        n = len(arows)
        n_err = sum(1 for r in arows if r.get("error") or r.get("stop_type") == "error")
        n_trunc = sum(1 for r in arows if r.get("stop_type") == "limit" or r.get("truncated_field"))
        n_eval = 0
        h4_conserved = 0
        max_tok = max((r.get("tokens_predicted") or 0) for r in arows) if arows else 0
        mean_secs = round(sum(r.get("secs") or 0.0 for r in arows) / n, 2) if n else 0.0
        for r in arows:
            if r.get("error") or r.get("stop_type") in ("error", "limit"):
                continue
            try:
                ir = parse_arm(arm, r.get("raw") or "", strict_raw=False)
                n_eval += 1
                if r["hop"] == 4:
                    ch = chain_map[r["chain_id"]]
                    gold = A1.parse(ch["gold_hop3_v03"], strict=True)
                    n1 = normalize_state_ir(ir)
                    n2 = normalize_state_ir(gold)
                    if n1["header"]["f"].get("dur") is None:
                        n1["header"]["f"]["dur"] = "durable"
                    if n2["header"]["f"].get("dur") is None:
                        n2["header"]["f"]["dur"] = "durable"
                    if n1 == n2:
                        h4_conserved += 1
            except Exception:
                pass
        total_errors += n_err
        total_truncs += n_trunc
        per_arm[arm] = {
            "n_rows": n,
            "transport_errors": n_err,
            "truncations": n_trunc,
            "evaluable": n_eval,
            "hop4_conserved": h4_conserved,
            "max_tokens_predicted": max_tok,
            "mean_secs": mean_secs,
        }

    # Conservative 48-chain CU projection: setup + 6 * stage8_secs + 180s margin at 2.75 CU/hr
    proj_total_secs = setup_secs + 6.0 * stage8_secs + 180.0
    proj_total_cu = (proj_total_secs / 3600.0) * CU_RATE_PER_HOUR
    cu_ok = proj_total_cu <= INTERNAL_STOP_CU
    all_rows_present = len(rows_8) == len(chains_8) * len(MODEL_ARM_IDS) * 4
    passed = all_rows_present and (total_errors == 0) and (total_truncs == 0) and cu_ok

    return {
        "passed": passed,
        "all_rows_present": all_rows_present,
        "n_rows": len(rows_8),
        "total_transport_errors": total_errors,
        "total_truncations": total_truncs,
        "cu_projection_ok": cu_ok,
        "setup_secs": round(setup_secs, 1),
        "stage8_secs": round(stage8_secs, 1),
        "projected_total_secs": round(proj_total_secs, 1),
        "projected_total_cu": round(proj_total_cu, 3),
        "internal_stop_cu": INTERNAL_STOP_CU,
        "hard_cap_cu": 12.0,
        "per_arm": per_arm,
    }


def _run_main(job_start: float) -> None:
    if not BUNDLE.is_file():
        raise SystemExit(f"missing bundle {BUNDLE}")
    with tarfile.open(BUNDLE) as tf:
        tf.extractall(WORK)

    chains = [
        json.loads(ln)
        for ln in (WORK / "frozen_chains.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    if len(chains) != 48:
        raise SystemExit(f"expected 48 chains, found {len(chains)}")
    chains_8 = chains[:8]
    chains_40 = chains[8:]
    assert all(c.get("checkpoint_first_8") for c in chains_8), "first 8 chains must be checkpoint block"
    assert not any(c.get("checkpoint_first_8") for c in chains_40), "chains 9..48 must not be checkpoint block"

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

    n_cpus = os.cpu_count() or 8
    threads = max(4, min(8, n_cpus))
    proc = start_server(server_bin, m7, port=PORT, threads=threads)
    try:
        if not wait_health(proc, port=PORT, seconds=180):
            raise RuntimeError("llama-server failed health check on port 8081")
        backend = f"cuda-12.8-ngl99-c{CONTEXT_SIZE}-np1-unconstrained"
        model_meta["models"]["7b"]["backend"] = backend
        (OUT / "model_meta.json").write_text(json.dumps(model_meta, indent=1) + "\n", encoding="utf-8")

        # 1. Smoke probes across all 6 model arms (A-F)
        write_status("running", stage="probes")
        probes = {"7b": run_probes(PORT, chains[0])}
        (OUT / "probe.json").write_text(json.dumps(probes, indent=1) + "\n", encoding="utf-8")
        setup_secs = time.time() - job_start
        log(f"setup + 6-arm smoke probes complete in {setup_secs:.1f}s")

        # Load optional resume rows if recovering from preemption
        resume_file = WORK / "resume_rows.jsonl"
        resume_rows: list[dict] = []
        resume_map: dict[tuple[str, str, int], dict] = {}
        if resume_file.is_file():
            for ln in resume_file.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    k = (r["chain_id"], r["arm"], int(r["hop"]))
                    if k not in resume_map:
                        resume_map[k] = r
                        resume_rows.append(r)
            log(f"loaded {len(resume_rows)} completed rows from resume_rows.jsonl")

        rows_all = OUT / "rows.jsonl"
        rows_ckpt = OUT / "rows_checkpoint8.jsonl"
        rows_all.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in resume_rows),
            encoding="utf-8",
        )
        ckpt8_ids = {c["chain_id"] for c in chains_8}
        resume_8 = [r for r in resume_rows if r["chain_id"] in ckpt8_ids]
        rows_ckpt.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in resume_8),
            encoding="utf-8",
        )

        # 2. Gate 3B: Balanced first-8-chain checkpoint (192 calls)
        write_status("running", stage="ckpt8", setup_secs=round(setup_secs, 1), resumed_rows=len(resume_rows))
        t8 = time.time()
        rows_8 = run_batch(
            PORT,
            chains_8,
            out_paths=[rows_all, rows_ckpt],
            backend=backend,
            stage_label="ckpt8",
            resume_map=resume_map,
        )
        stage8_secs = time.time() - t8
        if stage8_secs < 1.0 and rows_8:
            stage8_secs = sum(float(r.get("secs") or 0.0) for r in rows_8)
        ckpt_report = evaluate_checkpoint8(rows_8, chains_8, setup_secs=setup_secs, stage8_secs=stage8_secs)
        (OUT / "checkpoint8.json").write_text(json.dumps(ckpt_report, indent=2) + "\n", encoding="utf-8")
        log(
            f"CHECKPOINT-8 passed={ckpt_report['passed']} "
            f"errs={ckpt_report['total_transport_errors']} trunc={ckpt_report['total_truncations']} "
            f"stage8={ckpt_report['stage8_secs']}s proj_total_cu={ckpt_report['projected_total_cu']}"
        )
        if not ckpt_report["passed"]:
            raise RuntimeError(f"Gate 3B first-8-chain checkpoint FAILED: {json.dumps(ckpt_report)}")

        # 3. Remaining 40 chains (960 calls -> 1,152 total)
        write_status("running", stage="rest40", ckpt8_passed=True, stage8_secs=round(stage8_secs, 1))
        t40 = time.time()
        run_batch(
            PORT,
            chains_40,
            out_paths=[rows_all],
            backend=backend,
            stage_label="rest40",
            resume_map=resume_map,
        )
        stage40_secs = time.time() - t40
        total_secs = time.time() - job_start

        run_meta = {
            "status": "COMPLETE",
            "model": "qwen2.5-coder:7b",
            "backend": backend,
            "total_model_rows": 1152,
            "setup_secs": round(setup_secs, 1),
            "stage8_secs": round(stage8_secs, 1),
            "stage40_secs": round(stage40_secs, 1),
            "total_wall_secs": round(total_secs, 1),
        }
        (OUT / "run_meta.json").write_text(json.dumps(run_meta, indent=2) + "\n", encoding="utf-8")
        write_status("complete", total_rows=1152, total_wall_secs=round(total_secs, 1))
        log(f"ALL DONE (1,152/1,152 model rows in {total_secs:.1f}s)")
    finally:
        stop_proc(proc)
        log("llama-server stopped")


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


if __name__ == "__main__":
    main()
