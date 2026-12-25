#!/usr/bin/env python3
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

_EMBED_SENTINEL = "BUNDLE_SHA256_EMBEDDED = None"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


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


def build_tatqa_v3_manifest(*, lab: Path, src: Path) -> dict:
    bundle_dir = lab / "colab/bundles"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    out_bundle = bundle_dir / "tatqa-v3-bundle.tar.gz"

    with tarfile.open(out_bundle, "w:gz") as tf:
        for p in [src / "Cargo.toml", src / "Cargo.lock", src / "src"]:
            tf.add(p, arcname="summonr/" + p.name)
        for rel in [
            "cases/tatqa-dev.jsonl",
            "cases/tatqa-test.jsonl",
            "rituals/tatqa/summonr-v3.yaml",
            "external/tatqa-calc-v3.py",
            "external/tatqa/tatqa_dataset_dev.json",
            "external/tatqa/tatqa_dataset_test_gold.json",
            "external/tatqa/tatqa_metric.py",
            "external/tatqa/tatqa_utils.py",
            "generators/tatqa_score.py",
        ]:
            tf.add(lab / rel, arcname="lab/" + rel)

    bundle_sha256 = hashlib.sha256(out_bundle.read_bytes()).hexdigest()
    out_bundle_sha = bundle_dir / "tatqa-v3-bundle.tar.gz.sha256"
    out_bundle_sha.write_text(f"{bundle_sha256}  tatqa-v3-bundle.tar.gz\n", encoding="utf-8")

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
    if not args or args[0] != "tatqa-v3":
        job = args[0] if args else ""
        raise SystemExit(f"unsupported job: {job}")
    lab = Path.home() / "Work/summonr-lab-data"
    src = Path.home() / "Work/summonr"
    print(json.dumps(build_tatqa_v3_manifest(lab=lab, src=src)))


if __name__ == "__main__":
    main()
