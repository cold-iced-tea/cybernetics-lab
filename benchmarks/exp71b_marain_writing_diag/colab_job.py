#!/usr/bin/env python3
"""Colab L4 job for Exp 71b (Marain writing diagnostic).

Runs qwen2.5-coder:7b first across all 3 GBNF-constrained arms (grouped by arm
for KV cache reuse), then qwen2.5-coder:32b across all 3 arms.
Runs a 1-case grammar probe for EVERY arm on each model before starting the
study loop for that model.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path("/content/exp71b")
OUT = WORK / "out"
BUNDLE = WORK / "bundle.tar.gz"
PORT = 8081
N_PREDICT = 512


def cat(parts: list[str]) -> str:
    return "".join(parts)


WEIGHT_7B = cat(
    ["60e05f21", "00071479", "f596b964", "f89f510f", "057ce397", "ea22f283", "3a0cfe02", "9bfc2463"]
)
MODEL_7B_URL = f"https://registry.ollama.ai/v2/library/qwen2.5-coder/blobs/sha256:{WEIGHT_7B}"
MODEL_32B_URL = (
    "https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct-GGUF/resolve/main/"
    "qwen2.5-coder-32b-instruct-q4_k_m.gguf"
)
CUDA_SHA = cat(
    ["4608f69e", "25a100ab", "f69f96a4", "4d44cbf5", "adb0fc35", "ff8af260", "8d1a48ca", "75211772"]
)
CUDA_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
    "llama-b13304-bin-ubuntu-cuda-12.8-x64.tar.gz"
)

ARMS = (
    ("a6_strict_fixed", "prompt_a6_strict_fixed", "grammars/A6-sigil-rings.gbnf"),
    ("a6_lexical_prov", "prompt_a6_lexical_prov", "grammars/A6-lexical-prov.gbnf"),
    ("v03_count_lenient", "prompt_v03_count_lenient", "grammars/A1-v0.3-count-lenient.gbnf"),
)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path, expect_sha: str | None = None) -> dict:
    if dest.is_file():
        got = sha256_file(dest)
        if expect_sha is None or got == expect_sha:
            log(f"have {dest.name} sha256={got[:16]}...")
            return {"sha256": got, "bytes": dest.stat().st_size, "etag": None}
    log(f"downloading {dest.name} from {url}")
    tmp = dest.with_suffix(dest.suffix + ".partial")
    # Use curl for fast, resilient datacenter downloads with redirect following
    subprocess.run(
        ["curl", "-fL", "--retry", "3", "--retry-delay", "5", "-o", str(tmp), url],
        check=True,
    )
    got = sha256_file(tmp)
    if expect_sha is not None and got != expect_sha:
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


def wait_health(proc: subprocess.Popen, seconds: int = 240) -> bool:
    deadline = time.time() + seconds
    url = f"http://127.0.0.1:{PORT}/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(2)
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


def start_server(binary: Path, model_path: Path, ctx: int, gpu_layers: str, tag: str) -> subprocess.Popen:
    log_path = OUT / f"server_{tag}.log"
    handle = log_path.open("ab")
    cmd = [
        str(binary),
        "-m",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(PORT),
        "-c",
        str(ctx),
        "-np",
        "1",
        "-t",
        "8",
        "-ngl",
        gpu_layers,
        "--no-warmup",
    ]
    env = os.environ.copy()
    ld_prev = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = f"{binary.parent}:{ld_prev}" if ld_prev else str(binary.parent)
    log("start " + " ".join(cmd))
    return subprocess.Popen(cmd, stdout=handle, stderr=subprocess.STDOUT, env=env)


def post(body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/completion",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def probe_arms(model_tag: str, first_case: dict, grammars: dict[str, str]) -> dict:
    """Verify llama.cpp accepts all 3 GBNF grammars with 0 server errors."""
    results = {}
    # Simple sanity grammar
    doc = post(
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
        raise RuntimeError(f"{model_tag} sanity grammar probe failed: {doc}")

    # 1-case smoke probe on each of the 3 GBNF grammars (short n_predict=16 to verify grammar compiles & samples)
    for arm, field, rel in ARMS:
        doc = post(
            {
                "prompt": first_case[field],
                "n_predict": 16,
                "temperature": 0,
                "grammar": grammars[rel],
                "cache_prompt": False,
                "stop": ["<|im_end|>"],
            },
            timeout=240,
        )
        ok = "content" in doc and not doc.get("error") and len(doc.get("content") or "") > 0
        results[arm] = {
            "pass": ok,
            "tokens_predicted": doc.get("tokens_predicted"),
            "stop_type": doc.get("stop_type"),
            "prefix": (doc.get("content") or "")[:60],
        }
        log(f"probe {model_tag} {arm}: pass={ok} prefix={results[arm]['prefix']!r}")
        if not ok:
            raise RuntimeError(f"{model_tag} grammar probe failed for {arm}: {doc}")
    return results


def completion(prompt: str, grammar: str) -> tuple[dict, int]:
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
            return post(body), attempt
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            log(f"transport attempt {attempt} failed: {last_error}")
            time.sleep(2)
    return {"error": last_error}, 3


def row_from(
    case_id: str, model_tag: str, arm: str, doc: dict, attempts: int, backend: str, secs: float
) -> dict:
    if doc.get("error") and "content" not in doc:
        return {
            "case_id": case_id,
            "model": model_tag,
            "arm": arm,
            "raw": "",
            "stop_type": "error",
            "error": doc["error"][:300],
            "attempts": attempts,
            "backend": backend,
            "secs": round(secs, 2),
        }
    return {
        "case_id": case_id,
        "model": model_tag,
        "arm": arm,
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


def run_model(
    server_bin: Path,
    model_tag: str,
    model_path: Path,
    ctx: int,
    ngl_candidates: list[str],
    cases: list[dict],
    grammars: dict[str, str],
) -> tuple[dict, str]:
    proc = None
    chosen_ngl = None
    for ngl in ngl_candidates:
        proc = start_server(server_bin, model_path, ctx=ctx, gpu_layers=ngl, tag=f"{model_tag}_ngl{ngl}")
        if wait_health(proc, seconds=240):
            chosen_ngl = ngl
            break
        log(f"{model_tag} failed health with -ngl {ngl}; trying next fallback")
        stop_proc(proc)
        proc = None
    if proc is None or chosen_ngl is None:
        raise RuntimeError(f"{model_tag} server did not become healthy with any ngl={ngl_candidates}")

    backend = f"cuda-12.8-ngl{chosen_ngl}"
    try:
        probe_res = probe_arms(model_tag, cases[0], grammars)
        model_rows = OUT / f"rows_{model_tag}.jsonl"
        all_rows = OUT / "rows.jsonl"
        model_rows.write_text("", encoding="utf-8")
        total = len(cases) * len(ARMS)
        done = 0
        # Loop arm-outer, case-inner so cache_prompt=True reuses the ~2,000-token prefix across all 32 cases!
        with model_rows.open("a", encoding="utf-8") as mf, all_rows.open("a", encoding="utf-8") as af:
            for arm, field, rel in ARMS:
                gtext = grammars[rel]
                for case in cases:
                    started = time.time()
                    doc, attempts = completion(case[field], gtext)
                    row = row_from(
                        case["case_id"], model_tag, arm, doc, attempts, backend, time.time() - started
                    )
                    line = json.dumps(row) + "\n"
                    mf.write(line)
                    mf.flush()
                    af.write(line)
                    af.flush()
                    done += 1
                    log(
                        f"[{model_tag}] {done}/{total} {row['case_id']} {arm} "
                        f"stop={row['stop_type']} tok={row.get('tokens_predicted')} "
                        f"eval={row.get('tokens_evaluated')} {row['secs']}s"
                    )
        log(f"[{model_tag}] finished {done} rows")
        return probe_res, backend
    finally:
        stop_proc(proc)
        log(f"[{model_tag}] server stopped")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if not BUNDLE.is_file():
        raise SystemExit(f"missing bundle {BUNDLE}")
    with tarfile.open(BUNDLE) as tf:
        tf.extractall(WORK)

    cases = [
        json.loads(line)
        for line in (WORK / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(cases) != 32:
        raise SystemExit(f"expected 32 cases, found {len(cases)}")
    grammars = {rel: (WORK / rel).read_text(encoding="utf-8") for _, _, rel in ARMS}

    # Download llama.cpp b13304 CUDA 12.8
    cuda_tar = WORK / "llama-cuda.tar.gz"
    download(CUDA_URL, cuda_tar, expect_sha=CUDA_SHA)
    server_bin = extract(cuda_tar, WORK / "llama-cuda")

    (OUT / "rows.jsonl").write_text("", encoding="utf-8")
    meta: dict = {"models": {}}
    probes: dict = {}

    # 1. Run 7B
    m7 = WORK / "model_7b.gguf"
    meta["models"]["7b"] = download(MODEL_7B_URL, m7, expect_sha=WEIGHT_7B)
    probes["7b"], meta["models"]["7b"]["backend"] = run_model(
        server_bin, "7b", m7, ctx=4096, ngl_candidates=["99"], cases=cases, grammars=grammars
    )
    (OUT / "probe.json").write_text(json.dumps(probes, indent=1) + "\n", encoding="utf-8")
    (OUT / "model_meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    # Free disk space before downloading 20 GB 32B GGUF
    m7.unlink(missing_ok=True)

    # 2. Run 32B
    m32 = WORK / "model_32b.gguf"
    meta["models"]["32b"] = download(MODEL_32B_URL, m32, expect_sha=None)
    probes["32b"], meta["models"]["32b"]["backend"] = run_model(
        server_bin,
        "32b",
        m32,
        ctx=3584,
        ngl_candidates=["99", "56", "48"],
        cases=cases,
        grammars=grammars,
    )
    (OUT / "probe.json").write_text(json.dumps(probes, indent=1) + "\n", encoding="utf-8")
    (OUT / "model_meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    log("ALL DONE (7b + 32b)")


if __name__ == "__main__":
    main()
