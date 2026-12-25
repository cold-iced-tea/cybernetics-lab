#!/usr/bin/env python3
"""Offline tests for pinned executable installers in active Colab scripts."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
JOB_PATH = REPO_ROOT / "colab" / "tatqa-v3-job.py"
INSTALL_VLLM_PATH = REPO_ROOT / "benchmarks" / "colab_install_vllm.sh"
ACTIVE_SERVE_SCRIPTS = (
    REPO_ROOT / "benchmarks" / "colab_serve.sh",
    REPO_ROOT / "benchmarks" / "colab_serve_dual.sh",
    REPO_ROOT / "benchmarks" / "colab_serve_l4_dual.sh",
    REPO_ROOT / "benchmarks" / "colab_serve_r2.sh",
)


def _load_job_module():
    spec = importlib.util.spec_from_file_location("tatqa_v3_job_pin_test", str(JOB_PATH))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestColabPinnedInstallers(unittest.TestCase):
    def setUp(self):
        self.scratch = REPO_ROOT / "benchmarks" / ".tmp" / f"test_colab_pins_{self._testMethodName}"
        if self.scratch.exists():
            shutil.rmtree(self.scratch)
        self.scratch.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)

    def test_active_serve_scripts_have_no_unpinned_vllm_install_and_valid_syntax(self):
        self.assertTrue(INSTALL_VLLM_PATH.is_file(), "shared pinned vLLM installer script must exist")
        for script in (INSTALL_VLLM_PATH, *ACTIVE_SERVE_SCRIPTS):
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"syntax error in {script}: {res.stderr}")
        for script in ACTIVE_SERVE_SCRIPTS:
            text = script.read_text(encoding="utf-8")
            self.assertNotRegex(
                text,
                r"pip\s+install[^\n]*\bvllm(\s|$)",
                f"{script.name} still runs unpinned pip install vllm",
            )
            self.assertIn("colab_install_vllm.sh", text)

    def test_vllm_installer_verifies_wheel_sha256_and_torch_floor_offline(self):
        self.assertTrue(INSTALL_VLLM_PATH.is_file(), "shared pinned vLLM installer script must exist")
        text = INSTALL_VLLM_PATH.read_text(encoding="utf-8")
        ver_match = re.search(r'^VLLM_VERSION="([^"]+)"', text, re.MULTILINE)
        self.assertIsNotNone(ver_match)
        assert ver_match is not None
        vllm_ver = ver_match.group(1)
        self.assertRegex(vllm_ver, r"^\d+\.\d+\.\d+$")

        fake_bin = self.scratch / "bin"
        fake_bin.mkdir()
        install_log = self.scratch / "pip_calls.log"
        wheel_bytes = b"fake-vllm-wheel-bytes-for-offline-test"
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        wheel_name = f"vllm-{vllm_ver}-cp38-abi3-manylinux_2_28_x86_64.whl"

        # Fake pip: 'download' writes a wheel into -d <dir>; 'install' logs its args
        fake_pip = fake_bin / "pip"
        fake_pip.write_text(
            f"""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "{install_log}"
if [ "$1" = "download" ]; then
  dest=""
  while [ "$#" -gt 0 ]; do
    if [ "$1" = "-d" ]; then
      dest="$2"
      shift 2
    else
      shift
    fi
  done
  printf '%s' "{wheel_bytes.decode('ascii')}" > "$dest/{wheel_name}"
  exit 0
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_pip.chmod(fake_pip.stat().st_mode | stat.S_IXUSR)

        # Fake python3 that reports torch version controlled by FAKE_TORCH_VERSION
        fake_py = fake_bin / "python3"
        fake_py.write_text(
            """#!/usr/bin/env bash
exec /usr/bin/python3 -c '
import os, sys
req = tuple(int(x) for x in os.environ.get("MIN_TORCH_VERSION", "2.6.0").split("."))
got = tuple(int(x) for x in os.environ.get("FAKE_TORCH_VERSION", "2.14.0").split(".")[:3])
if got < req:
    sys.exit(f"torch {got} < {req}")
'
""",
            encoding="utf-8",
        )
        fake_py.chmod(fake_py.stat().st_mode | stat.S_IXUSR)

        base_env = dict(os.environ)
        base_env["PATH"] = f"{fake_bin}:{base_env.get('PATH', '')}"
        base_env["VLLM_DOWNLOAD_DIR"] = str(self.scratch / "dl")

        # 1. Tampered wheel (hash mismatch against pinned sha256) must fail closed before pip install
        res_bad = subprocess.run(
            ["bash", str(INSTALL_VLLM_PATH)],
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_bad.returncode, 0, "mismatched wheel digest must fail closed")
        self.assertNotIn("install ", install_log.read_text(encoding="utf-8"))

        # 2. Matching digest succeeds and enforces torch>=2.6.0 constraint
        install_log.write_text("", encoding="utf-8")
        ok_env = dict(base_env)
        ok_env["VLLM_WHEEL_SHA256_X86_64"] = wheel_sha
        ok_env["VLLM_WHEEL_SHA256_AARCH64"] = wheel_sha
        ok_env["FAKE_TORCH_VERSION"] = "2.14.0"
        res_ok = subprocess.run(
            ["bash", str(INSTALL_VLLM_PATH)],
            env=ok_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_ok.returncode, 0, f"expected success, stderr={res_ok.stderr}")
        calls = install_log.read_text(encoding="utf-8")
        self.assertIn(f"vllm=={vllm_ver}", calls)
        self.assertIn("install ", calls)
        self.assertIn(wheel_name, calls)

        # 3. Vulnerable torch version (<2.6.0) fails closed
        vuln_env = dict(ok_env)
        vuln_env["FAKE_TORCH_VERSION"] = "2.5.1"
        res_vuln = subprocess.run(
            ["bash", str(INSTALL_VLLM_PATH)],
            env=vuln_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_vuln.returncode, 0, "torch < 2.6.0 must be rejected")

    def test_tatqa_job_pins_llama_commits_and_verified_rustup(self):
        src = JOB_PATH.read_text(encoding="utf-8")
        self.assertNotIn("https://sh.rustup.rs", src, "must not pipe unpinned sh.rustup.rs into sh")
        self.assertNotIn("falling back to latest master", src, "must not fall back to unpinned llama.cpp master")

        job = _load_job_module()
        self.assertRegex(job.LLAMA_COMMIT, r"^[0-9a-f]{40}$")
        self.assertRegex(job.LLAMA_FALLBACK_COMMIT, r"^[0-9a-f]{40}$")
        self.assertRegex(job.RUSTUP_INIT_SHA256, r"^[0-9a-f]{64}$")
        self.assertRegex(job.RUSTUP_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertRegex(job.RUST_TOOLCHAIN, r"^\d+\.\d+\.\d+$")

    def test_download_verified_file_fails_closed_on_sha256_mismatch(self):
        job = _load_job_module()
        payload = b"rustup-init-binary-stub"
        good_sha = hashlib.sha256(payload).hexdigest()
        bad_sha = "0" * 64
        dest = self.scratch / "rustup-init"

        class _FakeResp:
            def __init__(self, data: bytes):
                self._data = data
                self._read = False

            def read(self, n: int = -1) -> bytes:
                if self._read:
                    return b""
                self._read = True
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch.object(job.urllib.request, "urlopen", return_value=_FakeResp(payload)):
            with self.assertRaises(RuntimeError):
                job.download_verified_file("https://static.rust-lang.org/test", dest, bad_sha)
        self.assertFalse(dest.exists())

        with mock.patch.object(job.urllib.request, "urlopen", return_value=_FakeResp(payload)):
            got = job.download_verified_file("https://static.rust-lang.org/test", dest, good_sha)
        self.assertEqual(got, good_sha)
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
