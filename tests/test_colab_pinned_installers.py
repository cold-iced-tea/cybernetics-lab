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

    def _make_torch_stub_dir(self, name: str, version: str) -> Path:
        stub_dir = self.scratch / f"torch_stub_{name}"
        stub_dir.mkdir(parents=True, exist_ok=True)
        (stub_dir / "torch.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        return stub_dir

    def _make_fake_bin(self, *, wheel_name: str, wheel_bytes: bytes, install_log: Path, include_vllm: bool) -> Path:
        fake_bin = self.scratch / ("bin_with_vllm" if include_vllm else "bin_no_vllm")
        if fake_bin.exists():
            shutil.rmtree(fake_bin)
        fake_bin.mkdir(parents=True)

        # Fake nvidia-smi printing 48000 (mirrors the standalone review repro)
        nv = fake_bin / "nvidia-smi"
        nv.write_text("#!/usr/bin/env bash\necho 48000\n", encoding="utf-8")
        nv.chmod(nv.stat().st_mode | stat.S_IXUSR)

        # Fake pkill so launchers with `pkill -f "vllm serve"` stay hermetic
        pk = fake_bin / "pkill"
        pk.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        pk.chmod(pk.stat().st_mode | stat.S_IXUSR)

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

        if include_vllm:
            fake_vllm = fake_bin / "vllm"
            fake_vllm.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            fake_vllm.chmod(fake_vllm.stat().st_mode | stat.S_IXUSR)

        return fake_bin

    def test_active_serve_scripts_are_self_contained_pinned_and_valid_syntax(self):
        pinned_versions: set[str] = set()
        pinned_x86_hashes: set[str] = set()
        for script in ACTIVE_SERVE_SCRIPTS:
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"syntax error in {script}: {res.stderr}")
            text = script.read_text(encoding="utf-8")
            self.assertNotRegex(
                text,
                r"pip\s+install[^\n]*\bvllm(\s|$)",
                f"{script.name} still runs unpinned pip install vllm",
            )
            self.assertNotIn(
                "colab_install_vllm.sh",
                text,
                f"{script.name} must be self-contained and not depend on an external helper file",
            )
            ver_match = re.search(r'VLLM_VERSION="([^"]+)"', text)
            sha_match = re.search(r'VLLM_WHEEL_SHA256_X86_64="\$\{VLLM_WHEEL_SHA256_X86_64:-([0-9a-f]{64})\}"', text)
            self.assertIsNotNone(ver_match, f"{script.name} missing pinned VLLM_VERSION")
            self.assertIsNotNone(sha_match, f"{script.name} missing pinned x86_64 SHA-256")
            assert ver_match is not None and sha_match is not None
            self.assertRegex(ver_match.group(1), r"^\d+\.\d+\.\d+$")
            pinned_versions.add(ver_match.group(1))
            pinned_x86_hashes.add(sha_match.group(1))
        self.assertEqual(len(pinned_versions), 1, "all launchers must pin the same vLLM version")
        self.assertEqual(len(pinned_x86_hashes), 1, "all launchers must pin the same vLLM wheel SHA-256")

    def test_standalone_launchers_verify_wheel_sha256_and_real_python_torch_floor(self):
        """Copy each launcher alone into an empty directory and exercise install + real python3 torch checks."""
        sample_text = ACTIVE_SERVE_SCRIPTS[0].read_text(encoding="utf-8")
        ver_match = re.search(r'VLLM_VERSION="([^"]+)"', sample_text)
        self.assertIsNotNone(ver_match, "launcher must define VLLM_VERSION inline")
        assert ver_match is not None
        vllm_ver = ver_match.group(1)

        wheel_bytes = b"fake-vllm-wheel-bytes-for-offline-test"
        wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()
        wheel_name = f"vllm-{vllm_ver}-cp38-abi3-manylinux_2_28_x86_64.whl"

        torch_ok_dir = self._make_torch_stub_dir("ok", "2.14.0+cu128")
        torch_vuln_dir = self._make_torch_stub_dir("vuln", "2.5.1")

        for script in ACTIVE_SERVE_SCRIPTS:
            with self.subTest(launcher=script.name):
                solo_dir = self.scratch / f"solo_{script.stem}"
                solo_dir.mkdir(parents=True, exist_ok=True)
                solo_script = solo_dir / script.name
                shutil.copy2(script, solo_script)

                install_log = solo_dir / "pip_calls.log"
                install_log.write_text("", encoding="utf-8")
                bin_no_vllm = self._make_fake_bin(
                    wheel_name=wheel_name,
                    wheel_bytes=wheel_bytes,
                    install_log=install_log,
                    include_vllm=False,
                )
                base_env = {
                    "PATH": f"{bin_no_vllm}:/usr/bin:/bin",
                    "HOME": str(solo_dir),
                    "VLLM_DOWNLOAD_DIR": str(solo_dir / "dl"),
                }

                # 1. No vllm + tampered wheel -> fails closed on SHA-256 mismatch (never exit 127, never pip install)
                res_bad = subprocess.run(
                    ["bash", str(solo_script)],
                    env={**base_env, "PYTHONPATH": str(torch_ok_dir)},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res_bad.returncode, 0)
                self.assertNotEqual(res_bad.returncode, 127, f"missing helper error: {res_bad.stderr}")
                self.assertNotIn("install ", install_log.read_text(encoding="utf-8"))

                # 2. No vllm + matching wheel + torch 2.5.1 -> real python3 rejects vulnerable torch
                install_log.write_text("", encoding="utf-8")
                matched_env = {
                    **base_env,
                    "VLLM_WHEEL_SHA256_X86_64": wheel_sha,
                    "VLLM_WHEEL_SHA256_AARCH64": wheel_sha,
                }
                res_vuln = subprocess.run(
                    ["bash", str(solo_script)],
                    env={**matched_env, "PYTHONPATH": str(torch_vuln_dir)},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res_vuln.returncode, 0)
                self.assertIn("2.6.0", res_vuln.stderr)
                calls = install_log.read_text(encoding="utf-8")
                self.assertIn(f"vllm=={vllm_ver}", calls)
                self.assertIn(wheel_name, calls)

                # 3. No vllm + matching wheel + torch 2.14.0+cu128 -> real python3 passes torch check
                install_log.write_text("", encoding="utf-8")
                res_ok = subprocess.run(
                    ["bash", str(solo_script)],
                    env={**matched_env, "PYTHONPATH": str(torch_ok_dir)},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertIn("Verified torch 2.14.0+cu128", res_ok.stdout)
                self.assertNotEqual(res_ok.returncode, 127)

                # 4. Preinstalled vllm + torch 2.5.1 -> skips pip but STILL fails closed on torch check
                install_log.write_text("", encoding="utf-8")
                bin_with_vllm = self._make_fake_bin(
                    wheel_name=wheel_name,
                    wheel_bytes=wheel_bytes,
                    install_log=install_log,
                    include_vllm=True,
                )
                res_preinstalled_vuln = subprocess.run(
                    ["bash", str(solo_script)],
                    env={
                        "PATH": f"{bin_with_vllm}:/usr/bin:/bin",
                        "HOME": str(solo_dir),
                        "PYTHONPATH": str(torch_vuln_dir),
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(res_preinstalled_vuln.returncode, 0)
                self.assertIn("2.6.0", res_preinstalled_vuln.stderr)
                self.assertEqual(install_log.read_text(encoding="utf-8").strip(), "")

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
