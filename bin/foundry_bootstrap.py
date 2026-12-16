"""Pinned Colab guest process. No task data, credentials or remote shell input."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time

WEIGHTS = {
    "7b": ("https://registry.ollama.ai/v2/library/qwen2.5-coder/blobs/sha256:",
           "60e05f2100071479f596b964f89f510f057ce397ea22f2833a0cfe029bfc2463"),
    "32b": ("https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct-GGUF/resolve/"
            "9d3053fce650fe1cdbdb75998c2a87add9d178ef/qwen2.5-coder-32b-instruct-q4_k_m.gguf",
            "4d64b316b5e6319d9613e0d97935d9ebd631fc7e334da400d00085eca749d085"),
}
CUDA = "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
ARCHIVES = {
    "llama": "4608f69e25a100abf69f96a44d44cbf5adb0fc35ff8af2608d1a48ca75211772",
    "cudart-llama": "31cce14f8f3aa2f7dc7132718cb456acb3845d3e9771482847c13b0c452c5590",
}


def download(url, digest, path):
    subprocess.run(["curl", "-fsSL", "--retry", "1", "--max-time", "360",
                    "--output", str(path), url], check=True)
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != digest:
            raise ValueError("artifact digest mismatch")


def start(size, slots, window):
    root = Path(tempfile.mkdtemp(dir="/content"))
    for name, digest in ARCHIVES.items():
        path = root / (name + ".tar.gz")
        download(CUDA + name + "-b13304-bin-ubuntu-cuda-12.8-x64.tar.gz", digest, path)
        with tarfile.open(path) as archive:
            archive.extractall(root / name, filter="data")
    binary = next((root / "llama").rglob("llama-server"))
    libraries = sorted({str(p.parent) for p in (root / "cudart-llama").rglob("*.so*")})
    os.environ["LD_LIBRARY_PATH"] = ":".join([str(binary.parent), *libraries,
                                               "/usr/local/cuda/lib64", os.getenv("LD_LIBRARY_PATH", "")])
    devices = subprocess.check_output([binary, "--list-devices"], text=True, stderr=subprocess.STDOUT)
    if "CUDA0" not in devices:
        raise RuntimeError("CUDA unavailable")
    url, digest = WEIGHTS[size]
    model = root / "model.gguf"
    download(url + digest if url.endswith(":") else url, digest, model)
    proc = subprocess.Popen([binary, "-m", model, "-a", "qwen2.5-coder:" + size,
                             "--host", "127.0.0.1", "--port", "8081", "-np", str(slots),
                             "-c", str(slots * window), "-ngl", "99", "--device", "CUDA0",
                             "--cont-batching", "--no-warmup"], stdout=sys.stderr)
    with open("/content/foundry-gpu.csv", "w", buffering=1) as log:
        while proc.poll() is None:
            sample = subprocess.check_output(["nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.free",
                "--format=csv,noheader,nounits"], text=True).strip()
            print(sample, file=log)
            time.sleep(1)
    raise SystemExit(proc.returncode)


if __name__ == "__main__":
    start(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
