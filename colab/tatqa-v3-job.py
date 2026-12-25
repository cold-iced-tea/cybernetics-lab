#!/usr/bin/env python3
"""Self-contained Colab L4 job for TAT-QA v3 (dev re-run + gated single test run).

Expects /content/tatqa-v3-bundle.tar.gz uploaded by run-tatqa-v3.sh (public datasets,
v3 ritual, tatqa-calc-v3.py, official tatqa scorer, and Summonr Rust source; no secrets).
Writes results to /content/out/:
  - tatqa-summonr-v3-dev.jsonl
  - tatqa-summonr-v3-test.jsonl (only if dev EM > 81.3% v2 baseline)
  - tatqa-v3-colab-summary.json
"""
import hashlib
import hmac
import inspect
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

WORK = Path("/content/work")
OUT = Path("/content/out")
BUNDLE = Path("/content/tatqa-v3-bundle.tar.gz")
BUNDLE_SHA256_FILE = Path("/content/tatqa-v3-bundle.tar.gz.sha256")
BUNDLE_SHA256_ENV = "TATQA_BUNDLE_SHA256"
BUNDLE_SHA256_EMBEDDED = None
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
V2_DEV_EM = 81.3
LLAMA_TAG = "b12336"
MODEL_FILENAME = "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf"
MODEL_REPOS = [
    "unsloth/gemma-4-26B-A4B-it-GGUF",
    "unsloth/gemma-4-26B-A4B-it-qat-GGUF",
]


def log(msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def run(cmd, cwd=None, env=None, check=True):
    log("$ " + " ".join(str(c) for c in cmd))
    p = subprocess.run(cmd, cwd=cwd, env=env)
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {cmd}")
    return p


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_sha256_hex(raw_value, source):
    token = (raw_value or "").strip().split()[0] if (raw_value or "").strip() else ""
    if not _SHA256_HEX_RE.fullmatch(token):
        raise RuntimeError(f"invalid SHA-256 digest from {source}")
    return token.lower()


def load_expected_bundle_sha256(sha_file=BUNDLE_SHA256_FILE, env=None, embedded_sha256=None):
    env_map = os.environ if env is None else env
    env_val = env_map.get(BUNDLE_SHA256_ENV)
    if env_val is not None and env_val.strip():
        return _parse_sha256_hex(env_val, BUNDLE_SHA256_ENV)
    embedded = BUNDLE_SHA256_EMBEDDED if embedded_sha256 is None else embedded_sha256
    if embedded is not None and str(embedded).strip():
        return _parse_sha256_hex(str(embedded), "embedded_bundle_sha256")
    sha_path = Path(sha_file)
    if not sha_path.is_file():
        raise RuntimeError(
            f"missing bundle digest file {sha_path} (and {BUNDLE_SHA256_ENV} is not set)"
        )
    return _parse_sha256_hex(sha_path.read_text(encoding="utf-8"), str(sha_path))


def verify_bundle_digest(archive_path, expected_sha256):
    expected = _parse_sha256_hex(expected_sha256, "expected_sha256")
    actual = sha256_file(archive_path).lower()
    if not hmac.compare_digest(actual, expected):
        raise RuntimeError(
            f"bundle SHA-256 mismatch for {archive_path}: got {actual}, expected {expected}"
        )
    return actual


def safe_extract_tar(archive_path, dest_dir, *, expected_sha256):
    """Verify SHA-256 digest and unpack a tar archive using Python's data filter (fail-closed)."""
    verified = verify_bundle_digest(archive_path, expected_sha256)
    if getattr(tarfile, "data_filter", None) is None:
        raise RuntimeError("Python tarfile.data_filter is unavailable; refusing unfiltered extraction")
    if "filter" not in inspect.signature(tarfile.TarFile.extractall).parameters:
        raise RuntimeError("tarfile.TarFile.extractall lacks 'filter' support; refusing unfiltered extraction")
    with tarfile.open(archive_path, "r:gz") as tf:
        tf.extractall(dest_dir, filter="data")
    return verified


def build_llama_cpp():
    llama_dir = WORK / "llama.cpp"
    build_dir = llama_dir / "build"
    cfg = [
        "cmake", "-B", str(build_dir), "-S", str(llama_dir),
        "-DGGML_CUDA=ON", "-DCMAKE_CUDA_ARCHITECTURES=89",
        "-DLLAMA_BUILD_TESTS=OFF", "-DLLAMA_BUILD_EXAMPLES=OFF",
        "-DCMAKE_BUILD_TYPE=Release",
    ]
    nproc = str(os.cpu_count() or 8)
    built_ref = None
    for tag, expected_commit in (
        (LLAMA_TAG, LLAMA_COMMIT),
        (LLAMA_FALLBACK_TAG, LLAMA_FALLBACK_COMMIT),
    ):
        rev = _clone_pinned_llama(llama_dir, tag, expected_commit)
        p = run(cfg, check=False)
        if p.returncode == 0:
            p = run(["cmake", "--build", str(build_dir), "--target", "llama-server", "-j", nproc], check=False)
        if p.returncode == 0:
            built_ref = f"{tag}@{rev[:12]}"
            break
        log(f"llama.cpp {tag} ({rev[:12]}) build failed; trying next pinned commit if available")
    if built_ref is None:
        raise RuntimeError("all pinned llama.cpp builds failed")
    server = build_dir / "bin" / "llama-server"
    if not server.exists():
        raise RuntimeError(f"llama-server not found at {server}")
    return server, built_ref


LLAMA_REPO_URL = "https://github.com/ggml-org/llama.cpp.git"
LLAMA_COMMIT = "cfb9d4b754616ca47d165fa1ff8a7a80c30847e3"
LLAMA_FALLBACK_TAG = "b13304"
LLAMA_FALLBACK_COMMIT = "2dbf557c41a1969a54e1118c9db61c1617ad84b1"

RUSTUP_VERSION = "1.29.4"
RUSTUP_TARGET = "x86_64-unknown-linux-gnu"
RUSTUP_INIT_URL = (
    f"https://static.rust-lang.org/rustup/archive/{RUSTUP_VERSION}/{RUSTUP_TARGET}/rustup-init"
)
RUSTUP_INIT_SHA256 = "dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13"
RUST_TOOLCHAIN = "1.101.0"


def download_verified_file(url, dest, expected_sha256):
    """Download ``url`` to ``dest`` and verify its SHA-256 before moving into place."""
    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(dest_path.name + ".partial")
    try:
        with urllib.request.urlopen(url, timeout=120) as resp, open(tmp_path, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        actual = sha256_file(tmp_path).lower()
        if actual != expected_sha256.lower():
            raise RuntimeError(
                f"SHA-256 mismatch for {dest_path.name}: got {actual}, expected {expected_sha256}"
            )
        tmp_path.replace(dest_path)
        return actual
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _clone_pinned_llama(llama_dir, tag, expected_commit):
    if llama_dir.exists():
        shutil.rmtree(llama_dir)
    run(["git", "clone", "--depth", "1", "--branch", tag, LLAMA_REPO_URL, str(llama_dir)])
    rev = subprocess.check_output(
        ["git", "-C", str(llama_dir), "rev-parse", "HEAD"], text=True
    ).strip()
    if rev.lower() != expected_commit.lower():
        shutil.rmtree(llama_dir, ignore_errors=True)
        raise RuntimeError(
            f"llama.cpp tag {tag} resolved to {rev}, expected pinned commit {expected_commit}"
        )
    return rev


def build_summonr():
    cargo_bin = Path.home() / ".cargo" / "bin"
    env = os.environ.copy()
    env["PATH"] = f"{cargo_bin}:{env.get('PATH', '')}"
    if not shutil.which("cargo", path=env["PATH"]):
        log(f"Installing pinned Rust toolchain {RUST_TOOLCHAIN} via verified rustup-init {RUSTUP_VERSION}...")
        rustup_init = WORK / "rustup-init"
        download_verified_file(RUSTUP_INIT_URL, rustup_init, RUSTUP_INIT_SHA256)
        os.chmod(rustup_init, 0o700)
        run(
            [
                str(rustup_init),
                "-y",
                "--no-modify-path",
                "--profile",
                "minimal",
                "--default-toolchain",
                RUST_TOOLCHAIN,
            ],
            env=env,
        )
    summonr_dir = WORK / "summonr"
    run(["cargo", "build", "--release", "--locked"], cwd=summonr_dir, env=env)
    bin_path = summonr_dir / "target" / "release" / "summonr"
    if not bin_path.exists():
        raise RuntimeError(f"summonr binary not found at {bin_path}")
    return bin_path


def download_model():
    from huggingface_hub import hf_hub_download

    model_dir = WORK / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    last_err = None
    for repo_id in MODEL_REPOS:
        try:
            log(f"Downloading {MODEL_FILENAME} from {repo_id}...")
            path = hf_hub_download(
                repo_id=repo_id,
                filename=MODEL_FILENAME,
                local_dir=str(model_dir),
            )
            return Path(path), repo_id
        except Exception as e:
            last_err = e
            log(f"  not in {repo_id}: {e}")
    raise RuntimeError(f"could not download {MODEL_FILENAME}: {last_err}")


def start_llama_server(server_bin, model_path, api_key):
    key_file = WORK / "throwaway.key"
    key_file.write_text(api_key, encoding="utf-8")
    os.chmod(key_file, 0o600)
    log_file = open(WORK / "llama-server.log", "w", encoding="utf-8")
    cmd = [
        str(server_bin),
        "--model", str(model_path),
        "--alias", "local-worker",
        "--n-gpu-layers", "99",
        "--ctx-size", "32768",
        "--parallel", "1",
        "--host", "127.0.0.1",
        "--port", "18482",
        "--api-key-file", str(key_file),
        "--reasoning", "off",
        "--no-ui",
    ]
    log("Starting llama-server on 127.0.0.1:18482...")
    proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT)
    for _ in range(90):
        if proc.poll() is not None:
            tail = (WORK / "llama-server.log").read_text(encoding="utf-8", errors="ignore")[-1500:]
            raise RuntimeError(f"llama-server exited early ({proc.returncode}):\n{tail}")
        try:
            with urllib.request.urlopen("http://127.0.0.1:18482/health", timeout=2) as resp:
                if resp.status == 200:
                    log("llama-server healthy.")
                    return proc
        except Exception:
            pass
        time.sleep(2)
    proc.terminate()
    raise RuntimeError("llama-server did not become healthy within 180s")


def run_split(summonr_bin, env, ritual, cases_path, out_path):
    cases = [json.loads(l) for l in open(cases_path, encoding="utf-8")]
    t_split = time.time()
    with open(out_path, "w", encoding="utf-8") as out:
        for i, c in enumerate(cases):
            t0 = time.time()
            p = subprocess.run(
                [
                    str(summonr_bin), "run", ritual,
                    "--arg", "question=" + c["question"],
                    "--arg", "context=" + c["context"],
                    "--wait", "--json",
                ],
                env=env, capture_output=True, text=True,
            )
            ms = int((time.time() - t0) * 1000)
            try:
                envelope = json.loads(p.stdout)
            except json.JSONDecodeError:
                envelope = {"error": {"message": (p.stderr or p.stdout)[-300:]}}
            d = envelope.get("data") or {}
            res = d.get("result") or {}
            err = d.get("error") or (envelope.get("error") or {}).get("message")
            row = {
                "id": c["id"], "ritual": ritual, "outcome": d.get("outcome"),
                "answer": res.get("answer"), "scale": res.get("scale"),
                "expression": res.get("expression"), "tokens": d.get("tokens"),
                "requests": d.get("requests"), "ms": ms, "error": err,
                "summon": d.get("id"),
            }
            out.write(json.dumps(row) + "\n")
            out.flush()
            if (i + 1) % 10 == 0 or (i + 1) == len(cases):
                log(f"  {ritual} {cases_path.name}: {i+1}/{len(cases)} (last={row['outcome']} {row['answer']} {row['scale']} {ms}ms)")
    return round(time.time() - t_split, 1)


def score_split(lab_dir, cases_path, run_path):
    p = subprocess.run(
        [sys.executable, str(lab_dir / "generators/tatqa_score.py"), str(cases_path), str(run_path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(p.stdout.strip().splitlines()[-1])


def main():
    t_start = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    if not BUNDLE.exists():
        raise RuntimeError(f"missing bundle at {BUNDLE}")

    expected_sha = load_expected_bundle_sha256()
    log(f"Verifying and unpacking {BUNDLE}...")
    verified_sha = safe_extract_tar(BUNDLE, WORK, expected_sha256=expected_sha)
    log(f"Verified bundle sha256={verified_sha[:16]}...")
    lab_dir = WORK / "lab"

    gpu_info = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
        text=True,
    ).strip()
    log(f"GPU: {gpu_info}")

    server_bin, llama_ref = build_llama_cpp()
    summonr_bin = build_summonr()
    model_path, model_repo = download_model()

    api_key = secrets.token_hex(24)
    server_proc = start_llama_server(server_bin, model_path, api_key)

    summonr_home = WORK / "summonr-home"
    (summonr_home / "config").mkdir(parents=True, exist_ok=True)
    calc_path = lab_dir / "external" / "tatqa-calc-v3.py"
    (summonr_home / "config" / "config.yaml").write_text(
        f"""providers:
  gemma: {{kind: openai, url: "http://127.0.0.1:18482", api_key_env: GEMMA_API_KEY}}
commands:
  tatqa-calc-v3:
    program: /usr/bin/python3
    args: ["-I", "{calc_path}", "--expr=${{expression}}", "--scale=${{scale}}", "--question=${{question}}"]
    stdin: context
    cwd: {lab_dir / "external"}
    effect: read
    params:
      expression: {{max_length: 500}}
      scale: {{max_length: 32}}
      question: {{max_length: 1000}}
      context: {{max_length: 20000}}
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["SUMMONR_HOME"] = str(summonr_home)
    env["GEMMA_API_KEY"] = api_key

    try:
        ritual_path = lab_dir / "rituals" / "tatqa" / "summonr-v3.yaml"
        run([str(summonr_bin), "inscribe", str(ritual_path), "--replace", "--json"], env=env)
        run([str(summonr_bin), "allow", "tatqa-summonr-v3", "--from", "cmd", "--select", "read", "--on", "command=tatqa-calc-v3", "--json"], env=env)

        dev_cases = lab_dir / "cases" / "tatqa-dev.jsonl"
        dev_out = OUT / "tatqa-summonr-v3-dev.jsonl"
        dev_secs = run_split(summonr_bin, env, "tatqa-summonr-v3", dev_cases, dev_out)
        dev_score = score_split(lab_dir, dev_cases, dev_out)
        log(f"DEV SCORE: {json.dumps(dev_score)}")

        test_score = None
        test_secs = None
        test_skipped_reason = None
        if dev_score["exact_match"] > V2_DEV_EM:
            log(f"Dev improved ({dev_score['exact_match']}% > {V2_DEV_EM}%); running held-out TEST once...")
            test_cases = lab_dir / "cases" / "tatqa-test.jsonl"
            test_out = OUT / "tatqa-summonr-v3-test.jsonl"
            test_secs = run_split(summonr_bin, env, "tatqa-summonr-v3", test_cases, test_out)
            test_score = score_split(lab_dir, test_cases, test_out)
            log(f"TEST SCORE: {json.dumps(test_score)}")
        else:
            test_skipped_reason = f"dev EM {dev_score['exact_match']}% did not improve over v2 {V2_DEV_EM}%"
            log(f"STOPPING before test: {test_skipped_reason}")

        summary = {
            "gpu": gpu_info,
            "llama_cpp_ref": llama_ref,
            "model_repo": model_repo,
            "model_file": MODEL_FILENAME,
            "hashes": {
                "dev_cases_sha256": sha256_file(dev_cases),
                "test_cases_sha256": sha256_file(lab_dir / "cases" / "tatqa-test.jsonl"),
                "ritual_v3_sha256": sha256_file(ritual_path),
                "calc_v3_sha256": sha256_file(calc_path),
            },
            "dev_seconds": dev_secs,
            "dev_score": dev_score,
            "test_seconds": test_secs,
            "test_score": test_score,
            "test_skipped_reason": test_skipped_reason,
            "total_wall_seconds": round(time.time() - t_start, 1),
        }
        (OUT / "tatqa-v3-colab-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("=== TATQA-V3-COLAB-SUMMARY ===", flush=True)
        print(json.dumps(summary, indent=2), flush=True)
    finally:
        subprocess.run([str(summonr_bin), "core", "stop"], env=env, capture_output=True)
        server_proc.send_signal(signal.SIGTERM)
        try:
            server_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server_proc.kill()


if __name__ == "__main__":
    main()
