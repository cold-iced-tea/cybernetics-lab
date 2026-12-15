#!/usr/bin/env python3
"""Colab L4 job. Grammar probe first. Study items only after the probe passes.

Downloads llama.cpp b13304. CUDA 12.8 is tried first. The CPU build of the
same release is the only fallback, and only if the CUDA server never becomes
healthy. A failed probe exits before any study item.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path("/content/marain-a6")
OUT = WORK / "out"
BUNDLE = WORK / "bundle.tar.gz"
MODEL = WORK / "model.gguf"
PORT = 8081
N_PREDICT = 700


def cat(parts: list[str]) -> str:
    return "".join(parts)


WEIGHT = cat(
    ["60e05f21", "00071479", "f596b964", "f89f510f", "057ce397", "ea22f283", "3a0cfe02", "9bfc2463"]
)
MODEL_URL = f"https://registry.ollama.ai/v2/library/qwen2.5-coder/blobs/sha256:{WEIGHT}"
CUDA_SHA = cat(
    ["4608f69e", "25a100ab", "f69f96a4", "4d44cbf5", "adb0fc35", "ff8af260", "8d1a48ca", "75211772"]
)
CPU_SHA = cat(
    ["d7de277f", "65d7238f", "d8751d9e", "784e20a8", "7e6db1b2", "c89204f0", "d042378a", "d310c805"]
)
CUDA_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
    "llama-b13304-bin-ubuntu-cuda-12.8-x64.tar.gz"
)
CPU_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
    "llama-b13304-bin-ubuntu-x64.tar.gz"
)
ARMS = (
    ("a6_constrained", "prompt_a6", "grammars/A6-sigil-rings.gbnf"),
    ("a6_free", "prompt_a6", None),
    ("v03_constrained", "prompt_v03", "grammars/A1-v0.3.gbnf"),
    ("v03_free", "prompt_v03", None),
)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path, expect: str) -> None:
    if dest.is_file() and sha256_file(dest) == expect:
        log(f"have {dest.name}")
        return
    log(f"download {dest.name}")
    tmp = dest.with_suffix(dest.suffix + ".partial")
    urllib.request.urlretrieve(url, tmp)
    got = sha256_file(tmp)
    if got != expect:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"sha256 mismatch for {dest.name}")
    tmp.replace(dest)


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


def wait_health(proc: subprocess.Popen, seconds: int = 180) -> bool:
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


def start_server(binary: Path, gpu_layers: str) -> subprocess.Popen:
    log_path = OUT / "server.log"
    handle = log_path.open("ab")
    cmd = [
        str(binary),
        "-m",
        str(MODEL),
        "--host",
        "127.0.0.1",
        "--port",
        str(PORT),
        "-c",
        "8192",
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


def probe(backend: str) -> dict:
    body = {
        "prompt": "Count to five in words.",
        "n_predict": 16,
        "temperature": 0,
        "grammar": 'root ::= "ok"\n',
        "stop": ["<|im_end|>"],
    }
    doc = post(body, timeout=180)
    result = {
        "backend": backend,
        "content": doc.get("content"),
        "stop_type": doc.get("stop_type"),
        "tokens_predicted": doc.get("tokens_predicted"),
        "pass": doc.get("content") == "ok",
    }
    (OUT / "probe.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    log(f"probe pass={result['pass']} content={result['content']!r} stop_type={result['stop_type']}")
    return result


def completion(prompt: str, grammar: str | None) -> tuple[dict, int]:
    body = {
        "prompt": prompt,
        "n_predict": N_PREDICT,
        "temperature": 0,
        "cache_prompt": True,
        "stop": ["<|im_end|>"],
    }
    if grammar is not None:
        body["grammar"] = grammar
    last_error = ""
    for attempt in range(1, 4):
        try:
            return post(body), attempt
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            log(f"transport attempt {attempt} failed")
            time.sleep(2)
    return {"error": last_error}, 3


def row_from(case_id: str, arm: str, doc: dict, attempts: int, backend: str, secs: float) -> dict:
    if doc.get("error") and "content" not in doc:
        return {
            "case_id": case_id,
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


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if not BUNDLE.is_file():
        raise SystemExit(f"missing bundle {BUNDLE}")
    with tarfile.open(BUNDLE) as tf:
        tf.extractall(WORK)
    if not MODEL.is_file():
        download(MODEL_URL, MODEL, WEIGHT)
    elif sha256_file(MODEL) != WEIGHT:
        raise SystemExit("model weight sha256 does not match the pin")
    log("model weight matches")
    cuda_tar = WORK / "llama-cuda.tar.gz"
    download(CUDA_URL, cuda_tar, CUDA_SHA)
    server = extract(cuda_tar, WORK / "llama-cuda")
    backend = "cuda-12.8"
    proc = start_server(server, "99")
    if not wait_health(proc):
        log("cuda server did not become healthy; switching to the cpu build")
        stop_proc(proc)
        cpu_tar = WORK / "llama-cpu.tar.gz"
        download(CPU_URL, cpu_tar, CPU_SHA)
        server = extract(cpu_tar, WORK / "llama-cpu")
        backend = "cpu"
        proc = start_server(server, "0")
        if not wait_health(proc, seconds=300):
            stop_proc(proc)
            raise SystemExit("cpu server did not become healthy")
    (OUT / "backend.json").write_text(json.dumps({"backend": backend}) + "\n", encoding="utf-8")
    try:
        if not probe(backend)["pass"]:
            raise SystemExit("grammar probe failed; no study items were sent")
        grammars = {}
        for _arm, _field, rel in ARMS:
            if rel and rel not in grammars:
                grammars[rel] = (WORK / rel).read_text(encoding="utf-8")
        cases = [
            json.loads(line)
            for line in (WORK / "cases.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(cases) != 19:
            raise SystemExit(f"expected 19 cases, found {len(cases)}")
        rows_path = OUT / "rows.jsonl"
        rows_path.write_text("", encoding="utf-8")
        done = 0
        with rows_path.open("a", encoding="utf-8") as handle:
            for case in cases:
                for arm, field, rel in ARMS:
                    started = time.time()
                    doc, attempts = completion(case[field], grammars.get(rel) if rel else None)
                    row = row_from(case["case_id"], arm, doc, attempts, backend, time.time() - started)
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()
                    done += 1
                    log(f"{done}/76 {row['case_id']} {arm} stop={row['stop_type']} tokens={row.get('tokens_predicted')}")
        log(f"wrote {done} rows")
    finally:
        stop_proc(proc)
        log("server stopped")


if __name__ == "__main__":
    main()
