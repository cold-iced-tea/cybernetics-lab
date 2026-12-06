#!/usr/bin/env python3
"""Colab L4 environment probe for Summonr lab runs (stdlib only, no secrets)."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys


def run_cmd(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return {
            "ok": r.returncode == 0,
            "returncode": r.returncode,
            "stdout": r.stdout.strip(),
            "stderr": r.stderr.strip(),
        }
    except FileNotFoundError:
        return {"ok": False, "error": "not_found"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def read_meminfo():
    info = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    parts = line.split()
                    info[parts[0].rstrip(":")] = round(int(parts[1]) / (1024 * 1024), 2)
    except Exception as e:
        info["error"] = str(e)
    return info


def main():
    smi_query = run_cmd(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader",
        ]
    )
    smi_full = run_cmd(["nvidia-smi"])
    cuda_driver = None
    if smi_full.get("ok"):
        m = re.search(r"CUDA Version:\s*([0-9.]+)", smi_full["stdout"])
        if m:
            cuda_driver = m.group(1)

    nvcc = run_cmd(["nvcc", "--version"])
    cuda_nvcc = None
    if nvcc.get("ok"):
        m = re.search(r"release\s+([0-9.]+)", nvcc["stdout"])
        if m:
            cuda_nvcc = m.group(1)

    du = shutil.disk_usage("/")
    tools = {
        name: shutil.which(name)
        for name in [
            "llama-server",
            "llama-cli",
            "cmake",
            "ninja",
            "g++",
            "nvcc",
            "git",
            "curl",
            "huggingface-cli",
            "hf",
        ]
    }
    py_pkgs = {
        pkg: importlib.util.find_spec(pkg) is not None
        for pkg in ["llama_cpp", "torch", "transformers", "huggingface_hub"]
    }

    report = {
        "nvidia_smi_query": smi_query.get("stdout") if smi_query.get("ok") else smi_query,
        "cuda_version": {
            "driver_reported": cuda_driver,
            "nvcc_release": cuda_nvcc,
        },
        "cpu_count": os.cpu_count(),
        "ram_gib": read_meminfo(),
        "disk_root_gib": {
            "total": round(du.total / (1024**3), 2),
            "used": round(du.used / (1024**3), 2),
            "free": round(du.free / (1024**3), 2),
        },
        "python_version": sys.version.split()[0],
        "python_full": sys.version,
        "tools": tools,
        "python_packages": py_pkgs,
        "llama_server_ready": bool(tools["llama-server"]),
        "can_build_llama_cpp_cuda": bool(
            tools["cmake"] and tools["g++"] and tools["nvcc"] and tools["git"]
        ),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
