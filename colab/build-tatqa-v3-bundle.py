#!/usr/bin/env python3
"""Deterministic, Git-tracked bundle packager for the TAT-QA v3 Colab job.

Single source of truth shared by both Summonr (`colab-bundle` JSON manifest) and
`colab/run-tatqa-v3.sh` (`--bundle-only`). Reads tracked files strictly from
`git archive HEAD` after refusing uncommitted changes in tracked files, adds only
the four explicitly gitignored upstream TAT-QA dataset/scorer files, excludes
test-only and private-looking files, and normalizes all tar/gzip metadata so
identical inputs produce byte-for-byte identical archives and SHA-256 digests.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tarfile
from pathlib import Path

_EMBED_SENTINEL = "BUNDLE_SHA256_EMBEDDED = None"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_FIXED_MTIME = 0
_GIT_ENV_STRIP = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)

_EXCLUDED_DIR_NAMES = frozenset({".git", "target", "__pycache__", "tests", "benches"})
_TEST_ONLY_RS_NAMES = frozenset({"tests.rs", "test_home.rs", "perf_bench.rs"})

_SUMMONR_ROOT_FILES = frozenset({
    "Cargo.toml",
    "Cargo.lock",
    "rust-toolchain",
    "rust-toolchain.toml",
})
_SUMMONR_INCLUDED_DIRS = ("src/", "crates/", "examples/tatqa/", ".cargo/")

# Upstream CC-BY-4.0 TAT-QA files excluded by Lab's .gitignore (external/tatqa/*.json, *.py).
LAB_UPSTREAM_TATQA_FILES: tuple[str, ...] = (
    "external/tatqa/tatqa_dataset_dev.json",
    "external/tatqa/tatqa_dataset_test_gold.json",
    "external/tatqa/tatqa_metric.py",
    "external/tatqa/tatqa_utils.py",
)


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _GIT_ENV_STRIP}


def _run_git(repo: Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        env=_clean_git_env(),
        capture_output=True,
        text=not binary,
        check=False,
    )


def _require_clean_git_repo(repo: Path, label: str) -> str:
    """Verify ``repo`` is a Git repository with no uncommitted changes to tracked files."""
    head = _run_git(repo, "rev-parse", "--verify", "HEAD")
    if head.returncode != 0:
        raise RuntimeError(f"refusing to build bundle: {label} ({repo}) is not a valid Git repository")
    status = _run_git(repo, "status", "--porcelain=v1", "--untracked-files=no")
    if status.returncode != 0:
        raise RuntimeError(f"refusing to build bundle: git status failed in {label} ({repo}): {status.stderr.strip()}")
    if status.stdout.strip():
        changed = ", ".join(line.strip() for line in status.stdout.splitlines()[:8])
        raise RuntimeError(
            f"refusing to build bundle: {label} ({repo}) has uncommitted changes in tracked files "
            f"({changed}); commit or stash changes first"
        )
    hidden = _run_git(repo, "ls-files", "-v")
    if hidden.returncode == 0:
        hidden_lines = [
            ln for ln in hidden.stdout.splitlines() if ln and (ln[0].islower() or ln[0] == "S")
        ]
        if hidden_lines:
            raise RuntimeError(
                f"refusing to build bundle: {label} ({repo}) has hidden skip-worktree or assume-unchanged edits"
            )
    return head.stdout.strip()


def _is_private_filename(rel: str) -> bool:
    name = posixpath.basename(rel).lower()
    if name in (".env", ".ds_store") or name.startswith(".env."):
        return True
    if name.startswith(("id_rsa", "id_ed25519")):
        return True
    if name.endswith((".key", ".pem", ".p12", ".pfx", ".secret", ".secrets", ".pyc")):
        return True
    return False


def _is_test_only_path(rel: str) -> bool:
    parts = rel.split("/")
    if any(part in _EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return True
    name = parts[-1]
    if name in _TEST_ONLY_RS_NAMES or name.endswith(("_tests.rs", "_test.rs")):
        return True
    return False


def _include_summonr_path(rel: str) -> bool:
    if _is_private_filename(rel) or _is_test_only_path(rel):
        return False
    if "/" not in rel:
        return rel in _SUMMONR_ROOT_FILES or rel.endswith(".rs")
    return rel.startswith(_SUMMONR_INCLUDED_DIRS)


def _include_lab_tracked_path(rel: str) -> bool:
    if _is_private_filename(rel) or _is_test_only_path(rel):
        return False
    if rel in (
        "cases/tatqa-dev.jsonl",
        "cases/tatqa-test.jsonl",
        "rituals/tatqa/summonr-v3.yaml",
        "external/tatqa-calc-v3.py",
        "generators/tatqa_score.py",
    ):
        return True
    if rel in LAB_UPSTREAM_TATQA_FILES:
        return True
    return False


def _read_git_archive_entries(
    repo: Path,
    *,
    prefix: str,
    predicate,
    label: str,
) -> dict[str, tuple[bytes, bool]]:
    """Read regular files from ``git archive HEAD`` matching ``predicate``."""
    proc = _run_git(repo, "archive", "--format=tar", "HEAD", binary=True)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git archive failed for {label} ({repo}): {err}")

    entries: dict[str, tuple[bytes, bool]] = {}
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = posixpath.normpath(member.name.lstrip("./"))
            if rel.startswith("..") or rel.startswith("/"):
                continue
            if not predicate(rel):
                continue
            fh = tf.extractfile(member)
            if fh is None:
                continue
            data = fh.read()
            is_exec = bool(member.mode & 0o111)
            entries[f"{prefix}/{rel}"] = (data, is_exec)
    return entries


def _write_deterministic_tar_gz(out_bundle: Path, entries: dict[str, tuple[bytes, bool]]) -> str:
    """Write a reproducible tar.gz with uid/gid=0, empty uname/gname, mtime=0, plain modes."""
    out_bundle.parent.mkdir(parents=True, exist_ok=True)
    with open(out_bundle, "wb") as raw_fh:
        with gzip.GzipFile(
            filename="",
            mode="wb",
            fileobj=raw_fh,
            mtime=_FIXED_MTIME,
            compresslevel=9,
        ) as gz_fh:
            with tarfile.open(fileobj=gz_fh, mode="w", format=tarfile.GNU_FORMAT) as tf:
                for arcname in sorted(entries):
                    data, is_exec = entries[arcname]
                    info = tarfile.TarInfo(name=arcname)
                    info.type = tarfile.REGTYPE
                    info.size = len(data)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = _FIXED_MTIME
                    info.mode = 0o755 if is_exec else 0o644
                    tf.addfile(info, io.BytesIO(data))
    return hashlib.sha256(out_bundle.read_bytes()).hexdigest()


def embed_bundle_sha256(job_code: str, bundle_sha256: str) -> str:
    """Embed the built bundle's SHA-256 directly into job_code for callers that only upload the archive."""
    digest = bundle_sha256.strip().lower()
    if not _SHA256_HEX_RE.fullmatch(digest):
        raise ValueError(f"invalid SHA-256 digest: {bundle_sha256!r}")
    count = job_code.count(_EMBED_SENTINEL)
    if count != 1:
        raise RuntimeError(
            f"expected exactly one {_EMBED_SENTINEL!r} sentinel in job_code, found {count}"
        )
    return job_code.replace(_EMBED_SENTINEL, f'BUNDLE_SHA256_EMBEDDED = "{digest}"', 1)


def create_tatqa_v3_bundle(
    *,
    src: Path,
    lab: Path,
    out_bundle: Path,
    out_sha: Path | None = None,
) -> str:
    """Create the deterministic TAT-QA v3 tar.gz bundle and optional .sha256 sidecar."""
    _require_clean_git_repo(src, "summonr")
    _require_clean_git_repo(lab, "lab")

    entries = _read_git_archive_entries(
        src,
        prefix="summonr",
        predicate=_include_summonr_path,
        label="summonr",
    )
    lab_entries = _read_git_archive_entries(
        lab,
        prefix="lab",
        predicate=_include_lab_tracked_path,
        label="lab",
    )
    entries.update(lab_entries)

    # Add the four explicitly gitignored upstream TAT-QA dataset/scorer files if not tracked.
    for rel in LAB_UPSTREAM_TATQA_FILES:
        arcname = f"lab/{rel}"
        if arcname in entries:
            continue
        file_path = lab / rel
        if file_path.is_symlink() or not file_path.is_file():
            raise FileNotFoundError(f"missing required upstream TAT-QA file: {file_path}")
        is_exec = bool(file_path.stat().st_mode & 0o111)
        entries[arcname] = (file_path.read_bytes(), is_exec)

    if "summonr/Cargo.toml" not in entries or "summonr/Cargo.lock" not in entries:
        raise RuntimeError("summonr archive is missing Cargo.toml or Cargo.lock")

    bundle_sha256 = _write_deterministic_tar_gz(out_bundle, entries)
    if out_sha is not None:
        out_sha.parent.mkdir(parents=True, exist_ok=True)
        out_sha.write_text(f"{bundle_sha256}  tatqa-v3-bundle.tar.gz\n", encoding="utf-8")
    return bundle_sha256


def build_tatqa_v3_manifest(*, lab: Path, src: Path) -> dict:
    bundle_dir = lab / "colab/bundles"
    out_bundle = bundle_dir / "tatqa-v3-bundle.tar.gz"
    out_bundle_sha = bundle_dir / "tatqa-v3-bundle.tar.gz.sha256"
    bundle_sha256 = create_tatqa_v3_bundle(
        src=src,
        lab=lab,
        out_bundle=out_bundle,
        out_sha=out_bundle_sha,
    )

    raw_job_code = (lab / "colab/tatqa-v3-job.py").read_text(encoding="utf-8")
    job_code = embed_bundle_sha256(raw_job_code, bundle_sha256)
    runs_dir = lab / "runs/tatqa"
    return {
        "bundle_path": str(out_bundle),
        "bundle_sha256": bundle_sha256,
        "bundle_sha256_path": str(out_bundle_sha),
        "remote_bundle_path": "content/tatqa-v3-bundle.tar.gz",
        "remote_bundle_sha256_path": "content/tatqa-v3-bundle.tar.gz.sha256",
        "job_code": job_code,
        "outputs": [
            {
                "remote_path": "content/out/tatqa-v3-colab-summary.json",
                "local_path": str(runs_dir / "tatqa-v3-colab-summary.json"),
                "optional": False,
            },
            {
                "remote_path": "content/out/tatqa-summonr-v3-dev.jsonl",
                "local_path": str(runs_dir / "tatqa-summonr-v3-dev.jsonl"),
                "optional": False,
            },
            {
                "remote_path": "content/out/tatqa-summonr-v3-test.jsonl",
                "local_path": str(runs_dir / "tatqa-summonr-v3-test.jsonl"),
                "optional": True,
            },
        ],
    }


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "--bundle-only":
        p = argparse.ArgumentParser(description="Build TAT-QA v3 tar.gz bundle and .sha256 sidecar")
        p.add_argument("--bundle-only", action="store_true")
        p.add_argument("--src", type=Path, required=True)
        p.add_argument("--lab", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--out-sha", type=Path, required=True)
        ns = p.parse_args(args)
        digest = create_tatqa_v3_bundle(
            src=ns.src,
            lab=ns.lab,
            out_bundle=ns.out,
            out_sha=ns.out_sha,
        )
        print(
            f"[runner] Bundle: {ns.out} ({ns.out.stat().st_size / 1024:.1f} KiB, sha256={digest[:16]})"
        )
        return

    if not args or args[0] != "tatqa-v3":
        job = args[0] if args else ""
        raise SystemExit(f"unsupported job: {job}")
    lab = Path.home() / "Work/summonr-lab-data"
    src = Path.home() / "Work/summonr"
    print(json.dumps(build_tatqa_v3_manifest(lab=lab, src=src)))


if __name__ == "__main__":
    main()
