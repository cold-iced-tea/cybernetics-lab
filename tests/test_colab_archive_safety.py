#!/usr/bin/env python3
"""Offline security tests for Colab archive digest verification, safe extraction, and deterministic bundling."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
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


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_job_module():
    return _load_module("tatqa_v3_job_archive_test", JOB_PATH)


def _load_builder_module():
    return _load_module("build_tatqa_v3_bundle_test", BUILDER_PATH)


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "test@localhost",
        "GIT_COMMITTER_NAME": "Test Author",
        "GIT_COMMITTER_EMAIL": "test@localhost",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {args} failed ({res.returncode}): {res.stderr}")


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial fixture")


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

    def _make_fake_summonr_workspace(self, fake_src: Path) -> Path:
        (fake_src / "src").mkdir(parents=True, exist_ok=True)
        (fake_src / "Cargo.toml").write_text(
            '[workspace]\nresolver = "2"\nmembers = [".", "crates/*"]\n\n'
            '[package]\nname = "summonr"\nversion = "0.6.0"\nedition = "2021"\n\n'
            '[dependencies]\nsummonr-authority = { path = "crates/summonr-authority" }\n',
            encoding="utf-8",
        )
        (fake_src / "Cargo.lock").write_text(
            'version = 4\n\n'
            '[[package]]\nname = "summonr"\nversion = "0.6.0"\n'
            'dependencies = [\n "summonr-authority",\n]\n\n'
            '[[package]]\nname = "summonr-authority"\nversion = "0.6.0"\n',
            encoding="utf-8",
        )
        (fake_src / "build.rs").write_text(
            'fn main() {\n    println!("cargo:rustc-env=SUMMONR_BUILD_CHANNEL=dev");\n}\n',
            encoding="utf-8",
        )
        (fake_src / "src" / "main.rs").write_text(
            '#[cfg(test)]\nmod cli_core_tests;\n'
            'const _A: &str = include_str!("../examples/tatqa/tatqa-demo.yaml");\n'
            'const _B: &str = include_str!("../examples/tatqa/sample-5.json");\n'
            'const _C: &str = include_str!("../examples/tatqa/tatqa-calc.py");\n'
            'const _D: &str = include_str!("../examples/tatqa/gemma-4-26b-sample.cassette.json");\n'
            'fn main() { let _ = (env!("SUMMONR_BUILD_CHANNEL"), summonr_authority::OK, _A, _B, _C, _D); }\n',
            encoding="utf-8",
        )
        (fake_src / "src" / "cli_core_tests.rs").write_text("#[test] fn t() {}\n", encoding="utf-8")

        auth_src = fake_src / "crates" / "summonr-authority" / "src"
        auth_src.mkdir(parents=True, exist_ok=True)
        (fake_src / "crates" / "summonr-authority" / "Cargo.toml").write_text(
            '[package]\nname = "summonr-authority"\nversion = "0.6.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (auth_src / "lib.rs").write_text(
            "#[cfg(test)]\nmod wave3_tests;\npub const OK: bool = true;\n",
            encoding="utf-8",
        )
        (auth_src / "wave3_tests.rs").write_text("#[test] fn w3() {}\n", encoding="utf-8")
        auth_tests = fake_src / "crates" / "summonr-authority" / "tests"
        auth_tests.mkdir(parents=True, exist_ok=True)
        (auth_tests / "integration.rs").write_text("#[test] fn it() {}\n", encoding="utf-8")

        examples_dir = fake_src / "examples" / "tatqa"
        examples_dir.mkdir(parents=True, exist_ok=True)
        for fname in (
            "tatqa-demo.yaml",
            "sample-5.json",
            "tatqa-calc.py",
            "gemma-4-26b-sample.cassette.json",
        ):
            (examples_dir / fname).write_text(f"# {fname}\n", encoding="utf-8")

        _init_git_repo(fake_src)
        return fake_src

    def _make_fake_lab_tree(self, fake_lab: Path) -> Path:
        fake_lab.mkdir(parents=True, exist_ok=True)
        (fake_lab / ".gitignore").write_text(
            "external/tatqa/*.json\nexternal/tatqa/*.py\ncolab/bundles/\n",
            encoding="utf-8",
        )
        for rel in (
            "cases/tatqa-dev.jsonl",
            "cases/tatqa-test.jsonl",
            "rituals/tatqa/summonr-v3.yaml",
            "external/tatqa-calc-v3.py",
            "generators/tatqa_score.py",
        ):
            p = fake_lab / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("stub\n", encoding="utf-8")
        (fake_lab / "colab").mkdir(parents=True, exist_ok=True)
        shutil.copy2(JOB_PATH, fake_lab / "colab" / "tatqa-v3-job.py")
        _init_git_repo(fake_lab)

        # Write the 4 gitignored upstream TAT-QA dataset/scorer files after commit (matching real Lab repo)
        for rel in (
            "external/tatqa/tatqa_dataset_dev.json",
            "external/tatqa/tatqa_dataset_test_gold.json",
            "external/tatqa/tatqa_metric.py",
            "external/tatqa/tatqa_utils.py",
        ):
            p = fake_lab / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("upstream-stub\n", encoding="utf-8")
        return fake_lab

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

        bad_sha = "0" * 64
        with self.assertRaises(RuntimeError):
            job.safe_extract_tar(archive, dest, expected_sha256=bad_sha)
        self.assertEqual(list(dest.iterdir()), [])

        with self.assertRaises(RuntimeError):
            job.safe_extract_tar(archive, dest, expected_sha256="not-a-sha256")
        self.assertEqual(list(dest.iterdir()), [])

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
        builder = _load_builder_module()
        fake_src = self._make_fake_summonr_workspace(self.scratch / "summonr")
        fake_lab = self._make_fake_lab_tree(self.scratch / "lab")

        manifest = builder.build_tatqa_v3_manifest(lab=fake_lab, src=fake_src)
        self.assertEqual(
            manifest["bundle_sha256"],
            hashlib.sha256(Path(manifest["bundle_path"]).read_bytes()).hexdigest(),
        )

        remote_dir = self.scratch / "remote_vm"
        remote_dir.mkdir()
        uploaded_archive = remote_dir / "tatqa-v3-bundle.tar.gz"
        shutil.copy2(manifest["bundle_path"], uploaded_archive)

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
        self.assertTrue((extract_dir / "summonr" / "build.rs").is_file())
        self.assertTrue((extract_dir / "lab" / "rituals" / "tatqa" / "summonr-v3.yaml").is_file())

        tampered = remote_dir / "tampered.tar.gz"
        tampered.write_bytes(uploaded_archive.read_bytes() + b"x")
        bad_dest = remote_dir / "bad_work"
        bad_dest.mkdir()
        with self.assertRaises(RuntimeError):
            ns["safe_extract_tar"](tampered, bad_dest, expected_sha256=expected)
        self.assertEqual(list(bad_dest.iterdir()), [])

    def test_unpacked_bundle_passes_cargo_metadata_and_runner_uses_single_packager(self):
        """Unpack a built bundle with data filter and verify cargo metadata + build.rs + embedded tatqa files."""
        runner_text = RUNNER_PATH.read_text(encoding="utf-8")
        self.assertIn("build-tatqa-v3-bundle.py", runner_text)
        self.assertNotIn("tarfile.open", runner_text, "run-tatqa-v3.sh must delegate packaging to build-tatqa-v3-bundle.py")

        fake_src = self._make_fake_summonr_workspace(self.scratch / "summonr_meta")
        fake_lab = self._make_fake_lab_tree(self.scratch / "lab_meta")
        out_bundle = self.scratch / "cli_bundle.tar.gz"
        out_sha = self.scratch / "cli_bundle.tar.gz.sha256"

        res = subprocess.run(
            [
                "python3",
                str(BUILDER_PATH),
                "--bundle-only",
                "--src",
                str(fake_src),
                "--lab",
                str(fake_lab),
                "--out",
                str(out_bundle),
                "--out-sha",
                str(out_sha),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"bundle-only CLI failed: {res.stderr}")

        job = _load_job_module()
        expected = job.load_expected_bundle_sha256(sha_file=out_sha, env={})
        unpack_dir = self.scratch / "unpacked_meta"
        unpack_dir.mkdir()
        job.safe_extract_tar(out_bundle, unpack_dir, expected_sha256=expected)

        self.assertTrue((unpack_dir / "summonr" / "build.rs").is_file())
        for fname in (
            "tatqa-demo.yaml",
            "sample-5.json",
            "tatqa-calc.py",
            "gemma-4-26b-sample.cassette.json",
        ):
            self.assertTrue(
                (unpack_dir / "summonr" / "examples" / "tatqa" / fname).is_file(),
                f"missing unpacked examples/tatqa/{fname}",
            )

        cargo = shutil.which("cargo")
        self.assertIsNotNone(cargo, "cargo must be available to verify unpacked workspace metadata")
        meta = subprocess.run(
            [
                cargo,
                "metadata",
                "--manifest-path",
                str(unpack_dir / "summonr" / "Cargo.toml"),
                "--offline",
                "--no-deps",
                "--format-version",
                "1",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(meta.returncode, 0, f"cargo metadata failed: {meta.stderr}")
        doc = json.loads(meta.stdout)
        pkg_names = {pkg["name"] for pkg in doc.get("packages", [])}
        self.assertIn("summonr", pkg_names)
        self.assertIn("summonr-authority", pkg_names)

    def test_bundle_excludes_untracked_private_and_test_only_files_and_normalizes_reproducibly(self):
        """Untracked, private-looking, and test-only files stay out; metadata is normalized and byte-identical."""
        builder = _load_builder_module()
        fake_src = self._make_fake_summonr_workspace(self.scratch / "summonr_priv")
        fake_lab = self._make_fake_lab_tree(self.scratch / "lab_priv")

        # Add untracked notes and private-looking files to BOTH repos
        (fake_src / "crates" / "summonr-authority" / "local-notes.txt").write_text("note\n", encoding="utf-8")
        (fake_src / "src" / "private.key").write_text("dummy-key\n", encoding="utf-8")
        (fake_src / "crates" / "summonr-authority" / ".env").write_text("TOKEN=dummy\n", encoding="utf-8")
        (fake_lab / "cases" / "local-notes.txt").write_text("note\n", encoding="utf-8")
        (fake_lab / "external" / "tatqa" / "private.key").write_text("dummy-key\n", encoding="utf-8")
        (fake_lab / "rituals" / "tatqa" / ".env").write_text("TOKEN=dummy\n", encoding="utf-8")

        bundle1 = self.scratch / "repro_one.tar.gz"
        bundle2 = self.scratch / "repro_two.tar.gz"
        sha1 = builder.create_tatqa_v3_bundle(src=fake_src, lab=fake_lab, out_bundle=bundle1)
        # Touch mtime on disk to prove archive bytes do not depend on filesystem timestamps
        os.utime(fake_lab / "external" / "tatqa" / "tatqa_metric.py", (1700000100, 1700000100))
        sha2 = builder.create_tatqa_v3_bundle(src=fake_src, lab=fake_lab, out_bundle=bundle2)

        self.assertEqual(sha1, sha2)
        self.assertEqual(bundle1.read_bytes(), bundle2.read_bytes())

        with tarfile.open(bundle1, "r:gz") as tf:
            members = tf.getmembers()
            names = [m.name for m in members]
            for m in members:
                self.assertEqual(m.uid, 0, f"non-zero uid on {m.name}")
                self.assertEqual(m.gid, 0, f"non-zero gid on {m.name}")
                self.assertEqual(m.uname, "", f"non-empty uname on {m.name}")
                self.assertEqual(m.gname, "", f"non-empty gname on {m.name}")
                self.assertEqual(m.mtime, 0, f"non-zero mtime on {m.name}")
                self.assertIn(m.mode, (0o644, 0o755), f"unexpected mode {oct(m.mode)} on {m.name}")

        self.assertIn("summonr/build.rs", names)
        for forbidden in (
            "summonr/crates/summonr-authority/local-notes.txt",
            "summonr/src/private.key",
            "summonr/crates/summonr-authority/.env",
            "lab/cases/local-notes.txt",
            "lab/external/tatqa/private.key",
            "lab/rituals/tatqa/.env",
            "summonr/src/cli_core_tests.rs",
            "summonr/crates/summonr-authority/src/wave3_tests.rs",
            "summonr/crates/summonr-authority/tests/integration.rs",
        ):
            self.assertNotIn(forbidden, names, f"forbidden file leaked into bundle: {forbidden}")

    def test_bundle_refuses_uncommitted_tracked_changes_in_either_repo(self):
        builder = _load_builder_module()
        fake_src = self._make_fake_summonr_workspace(self.scratch / "summonr_dirty")
        fake_lab = self._make_fake_lab_tree(self.scratch / "lab_dirty")
        out_bundle = self.scratch / "dirty.tar.gz"

        # Unstaged modification to a tracked file in Summonr
        (fake_src / "build.rs").write_text("// dirty\n", encoding="utf-8")
        with self.assertRaises(RuntimeError) as ctx:
            builder.create_tatqa_v3_bundle(src=fake_src, lab=fake_lab, out_bundle=out_bundle)
        self.assertIn("uncommitted changes", str(ctx.exception).lower())
        self.assertFalse(out_bundle.exists())

        # Restore Summonr and stage a modification in Lab
        _git(fake_src, "checkout", "--", "build.rs")
        (fake_lab / "rituals" / "tatqa" / "summonr-v3.yaml").write_text("dirty\n", encoding="utf-8")
        _git(fake_lab, "add", "rituals/tatqa/summonr-v3.yaml")
        with self.assertRaises(RuntimeError) as ctx:
            builder.create_tatqa_v3_bundle(src=fake_src, lab=fake_lab, out_bundle=out_bundle)
        self.assertIn("uncommitted changes", str(ctx.exception).lower())
        self.assertFalse(out_bundle.exists())


if __name__ == "__main__":
    unittest.main()
