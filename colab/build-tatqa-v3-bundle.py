#!/usr/bin/env python3
import hashlib, json, sys, tarfile
from pathlib import Path

job = sys.argv[1]
if job != "tatqa-v3":
    raise SystemExit(f"unsupported job: {job}")

lab = Path.home() / "Work/summonr-lab-data"
src = Path.home() / "Work/summonr"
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

job_code = (lab / "colab/tatqa-v3-job.py").read_text(encoding="utf-8")
runs_dir = lab / "runs/tatqa"
print(json.dumps({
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
}))
