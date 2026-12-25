#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

_EMBED_SENTINEL = "BUNDLE_SHA256_EMBEDDED = None"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_EXCLUDED_DIR_NAMES = frozenset({".git", "target", "__pycache__"})

# Single source of truth for TAT-QA v3 Colab bundle contents, shared by both
# this builder (Summonr colab-job) and colab/run-tatqa-v3.sh (--bundle-only).
SUMMONR_BUNDLE_PATHS: tuple[str, ...] = (
    "Cargo.toml",
    "Cargo.lock",
    "src",
    "crates",
    "examples/tatqa/tatqa-demo.yaml",
    "examples/tatqa/sample-5.json",
    "examples/tatqa/tatqa-calc.py",
    "examples/tatqa/gemma-4-26b-sample.cassette.json",
)

LAB_BUNDLE_PATHS: tuple[str, ...] = (
    "cases/tatqa-dev.jsonl",
    "cases/tatqa-test.jsonl",
    "rituals/tatqa/summonr-v3.yaml",
    "external/tatqa-calc-v3.py",
    "external/tatqa/tatqa_dataset_dev.json",
    "external/tatqa/tatqa_dataset_test_gold.json",
    "external/tatqa/tatqa_metric.py",
    "external/tatqa/tatqa_utils.py",
    "generators/tatqa_score.py",
)


def _bundle_tar_filter(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
    parts = Path(tarinfo.name).parts
    if any(part in _EXCLUDED_DIR_NAMES for part in parts):
        return None
    if tarinfo.name.endswith(".pyc") or Path(tarinfo.name).name == ".DS_Store":
        return None
    return tarinfo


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
    """Create the TAT-QA v3 tar.gz bundle and optional .sha256 sidecar; return the SHA-256 hex digest."""
    out_bundle.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_bundle, "w:gz") as tf:
        for rel in SUMMONR_BUNDLE_PATHS:
            tf.add(src / rel, arcname="summonr/" + rel, filter=_bundle_tar_filter)
        for rel in LAB_BUNDLE_PATHS:
            tf.add(lab / rel, arcname="lab/" + rel, filter=_bundle_tar_filter)

    bundle_sha256 = hashlib.sha256(out_bundle.read_bytes()).hexdigest()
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
