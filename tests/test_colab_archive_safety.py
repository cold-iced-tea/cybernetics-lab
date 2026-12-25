#!/usr/bin/env python3
"""Offline security tests for Colab archive digest verification and safe extraction."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import shutil
import subprocess
import tarfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
JOB_PATH = REPO_ROOT / "colab" / "tatqa-v3-job.py"
RUNNER_PATH = REPO_ROOT / "colab" / "run-tatqa-v3.sh"
BUILDER_PATH = REPO_ROOT / "colab" / "build-tatqa-v3-bundle.py"


def _load_job_module():
    spec = importlib.util.spec_from_file_location("tatqa_v3_job_archive_test", str(JOB_PATH))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_tar_gz(archive_path: Path, entries: list[tuple[str, bytes | None, str | None]]) -> str:
    """Create a .tar.gz archive from (arcname, data_bytes, symlink_target) tuples and return sha256."""
    with tarfile.open(archive_path, "w:gz") as tf:
        for arcname, data, linkname in entries:
            info = tarfile.TarInfo(name=arcname)
            if linkname is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = linkname
                tf.addfile(info)
            else:
                payload = data or b""
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
    return hashlib.sha256(archive_path.read_bytes()).hexdigest()


class TestColabArchiveSafety(unittest.TestCase):
    def setUp(self):
        self.scratch = REPO_ROOT / "benchmarks" / ".tmp" / f"test_colab_archive_{self._testMethodName}"
        if self.scratch.exists():
            shutil.rmtree(self.scratch)
        self.scratch.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)

    def test_job_has_no_unfiltered_extractall_calls(self):
        tree = ast.parse(JOB_PATH.read_text(encoding="utf-8"))
        extractall_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "extractall"
        ]
        self.assertGreaterEqual(len(extractall_calls), 1)
        for call in extractall_calls:
            filter_kw = [kw for kw in call.keywords if kw.arg == "filter"]
            self.assertEqual(len(filter_kw), 1, "extractall must pass explicit filter='data'")
            self.assertIsInstance(filter_kw[0].value, ast.Constant)
            self.assertEqual(filter_kw[0].value.value, "data")

    def test_safe_extract_verifies_digest_before_unpacking(self):
        job = _load_job_module()
        archive = self.scratch / "bundle.tar.gz"
        dest = self.scratch / "out"
        dest.mkdir()
        real_sha = _make_tar_gz(archive, [("lab/ok.txt", b"hello\n", None)])

        # Wrong digest must fail closed before extracting any file
        bad_sha = "0" * 64
        with self.assertRaises(RuntimeError):
            job.safe_extract_tar(archive, dest, expected_sha256=bad_sha)
        self.assertEqual(list(dest.iterdir()), [])

        # Missing or malformed digest must fail closed
        with self.assertRaises(RuntimeError):
            job.safe_extract_tar(archive, dest, expected_sha256="not-a-sha256")
        self.assertEqual(list(dest.iterdir()), [])

        # Matching digest extracts cleanly
        got_sha = job.safe_extract_tar(archive, dest, expected_sha256=real_sha)
        self.assertEqual(got_sha, real_sha)
        self.assertEqual((dest / "lab" / "ok.txt").read_text(encoding="utf-8"), "hello\n")

    def test_load_expected_bundle_sha256_reads_sidecar_or_env_and_fails_closed(self):
        job = _load_job_module()
        missing = self.scratch / "missing.sha256"
        with self.assertRaises(RuntimeError):
            job.load_expected_bundle_sha256(sha_file=missing, env={})

        valid_hex = "a" * 64
        sha_file = self.scratch / "bundle.tar.gz.sha256"
        sha_file.write_text(f"{valid_hex}  tatqa-v3-bundle.tar.gz\n", encoding="utf-8")
        self.assertEqual(job.load_expected_bundle_sha256(sha_file=sha_file, env={}), valid_hex)

        env_hex = "b" * 64
        self.assertEqual(
            job.load_expected_bundle_sha256(sha_file=missing, env={job.BUNDLE_SHA256_ENV: env_hex}),
            env_hex,
        )

        sha_file.write_text("short\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            job.load_expected_bundle_sha256(sha_file=sha_file, env={})

    def test_safe_extract_rejects_traversal_absolute_and_escape_symlinks(self):
        job = _load_job_module()

        cases = [
            ("traversal", [("../escape.txt", b"bad", None)]),
            ("absolute_symlink", [("link", None, "/etc/passwd")]),
            ("symlink_escape", [("link", None, "../outside.txt")]),
        ]
        for label, entries in cases:
            with self.subTest(label=label):
                archive = self.scratch / f"{label}.tar.gz"
                dest = self.scratch / f"dest_{label}"
                dest.mkdir()
                digest = _make_tar_gz(archive, entries)
                with self.assertRaises((tarfile.TarError, RuntimeError)):
                    job.safe_extract_tar(archive, dest, expected_sha256=digest)
                self.assertFalse((self.scratch / "escape.txt").exists())

    def test_safe_extract_fails_closed_without_data_filter_support(self):
        job = _load_job_module()
        archive = self.scratch / "good.tar.gz"
        dest = self.scratch / "dest_nofilter"
        dest.mkdir()
        digest = _make_tar_gz(archive, [("lab/ok.txt", b"ok", None)])

        with mock.patch.object(tarfile, "data_filter", None):
            with self.assertRaises(RuntimeError):
                job.safe_extract_tar(archive, dest, expected_sha256=digest)
        self.assertEqual(list(dest.iterdir()), [])

    def test_runner_and_builder_emit_and_upload_bundle_sha256(self):
        res = subprocess.run(["bash", "-n", str(RUNNER_PATH)], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)

        runner_text = RUNNER_PATH.read_text(encoding="utf-8")
        self.assertIn("content/tatqa-v3-bundle.tar.gz.sha256", runner_text)

        builder_text = BUILDER_PATH.read_text(encoding="utf-8")
        ast.parse(builder_text)
        self.assertIn("bundle_sha256", builder_text)
        self.assertIn("content/tatqa-v3-bundle.tar.gz.sha256", builder_text)

    def test_summonr_colab_job_flow_without_sidecar_upload_verifies_and_extracts(self):
        """Reproduces Summonr colab-job.yaml: uploads only bundle_path, executes returned job_code."""
        spec = importlib.util.spec_from_file_location("build_tatqa_v3_bundle_test", str(BUILDER_PATH))
        assert spec and spec.loader
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)

        # Build a synthetic lab + summonr tree inside scratch
        fake_src = self.scratch / "summonr"
        (fake_src / "src").mkdir(parents=True)
        (fake_src / "Cargo.toml").write_text("[package]\nname = 'stub'\n", encoding="utf-8")
        (fake_src / "Cargo.lock").write_text("# lock\n", encoding="utf-8")
        (fake_src / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

        fake_lab = self.scratch / "lab"
        for rel in (
            "cases/tatqa-dev.jsonl",
            "cases/tatqa-test.jsonl",
            "rituals/tatqa/summonr-v3.yaml",
            "external/tatqa-calc-v3.py",
            "external/tatqa/tatqa_dataset_dev.json",
            "external/tatqa/tatqa_dataset_test_gold.json",
            "external/tatqa/tatqa_metric.py",
            "external/tatqa/tatqa_utils.py",
            "generators/tatqa_score.py",
        ):
            p = fake_lab / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("stub\n", encoding="utf-8")
        (fake_lab / "colab").mkdir(parents=True, exist_ok=True)
        shutil.copy2(JOB_PATH, fake_lab / "colab" / "tatqa-v3-job.py")

        manifest = builder.build_tatqa_v3_manifest(lab=fake_lab, src=fake_src)
        self.assertEqual(
            manifest["bundle_sha256"],
            hashlib.sha256(Path(manifest["bundle_path"]).read_bytes()).hexdigest(),
        )

        # Copy ONLY the archive (no .sha256 sidecar), matching Summonr colab-job.yaml:133-148
        remote_dir = self.scratch / "remote_vm"
        remote_dir.mkdir()
        uploaded_archive = remote_dir / "tatqa-v3-bundle.tar.gz"
        shutil.copy2(manifest["bundle_path"], uploaded_archive)

        # Execute the returned job_code as a module namespace (without running main())
        ns: dict = {"__name__": "summonr_generated_job"}
        exec(compile(manifest["job_code"], "tatqa-v3-job.py", "exec"), ns)

        missing_sidecar = str(uploaded_archive) + ".sha256"
        expected = ns["load_expected_bundle_sha256"](sha_file=missing_sidecar, env={})
        self.assertEqual(expected, manifest["bundle_sha256"])

        extract_dir = remote_dir / "work"
        extract_dir.mkdir()
        verified = ns["safe_extract_tar"](uploaded_archive, extract_dir, expected_sha256=expected)
        self.assertEqual(verified, manifest["bundle_sha256"])
        self.assertTrue((extract_dir / "summonr" / "Cargo.toml").is_file())
        self.assertTrue((extract_dir / "lab" / "rituals" / "tatqa" / "summonr-v3.yaml").is_file())

        # Tampering with the uploaded archive must still fail closed before extraction
        tampered = remote_dir / "tampered.tar.gz"
        tampered.write_bytes(uploaded_archive.read_bytes() + b"x")
        bad_dest = remote_dir / "bad_work"
        bad_dest.mkdir()
        with self.assertRaises(RuntimeError):
            ns["safe_extract_tar"](tampered, bad_dest, expected_sha256=expected)
        self.assertEqual(list(bad_dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
