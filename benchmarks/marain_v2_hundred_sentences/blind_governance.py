#!/usr/bin/env python3
"""Blind-case governance and replenishment ledger for Phase 1 (Hundred Sentences).

Enforces strict separation between design_80 development scoring and sealed
blind_20 evaluation:
- Kernel authors (Brunelleschi, Alcuin) must NEVER open cases_blind_20.jsonl.
- Blind evaluation stays sealed until the first candidate v2 architecture exists,
  requires explicit opt-in (`allow_blind_eval=True` / `--allow-blind-eval`), and
  records every consumption event in blind_ledger.json.
- Verifies cryptographic SHA-256 seals on cases_blind_20.jsonl,
  cases_design_80.jsonl, and RUBRIC.md before any evaluation proceeds.
- Tracks evaluation epochs (`consumed` / `consumption_count_in_epoch`) and
  triggers replenishment flags once blind cases are spent.

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

LEDGER_SCHEMA_VERSION = "blind-ledger/v1"
DEFAULT_MAX_EVALUATIONS_PER_EPOCH = 1
RESTRICTED_ROLES: tuple[str, ...] = ("Brunelleschi", "Alcuin")


class BlindGovernanceError(RuntimeError):
    """Raised when a blind-case access, seal, or replenishment invariant is violated."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def default_ledger() -> dict[str, Any]:
    return {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "suite_id": "marain-v2-hundred-sentences-phase1",
        "suite_schema": "hundred-sentences/1",
        "status": "awaiting_diogenes_ingest",
        "consumed": 0,
        "access_policy": {
            "blind_file": "cases_blind_20.jsonl",
            "restricted_roles": list(RESTRICTED_ROLES),
            "rule": (
                "Kernel authors (Brunelleschi, Alcuin) must never open or inspect "
                "cases_blind_20.jsonl. Blind evaluation stays sealed until the first "
                "candidate v2 architecture exists, requires --allow-blind-eval, and "
                "logs an immutable consumption event."
            ),
            "author_independent_verifier": "Diogenes",
        },
        "seals": {
            "cases_design_80.jsonl": {
                "sha256": None,
                "n_cases": 0,
                "sealed_at_utc": None,
            },
            "cases_blind_20.jsonl": {
                "sha256": None,
                "n_cases": 0,
                "sealed_at_utc": None,
            },
            "RUBRIC.md": {
                "sha256": None,
                "sealed_at_utc": None,
            },
        },
        "epoch": 0,
        "corpus_version": "v1.0",
        "max_evaluations_per_epoch": DEFAULT_MAX_EVALUATIONS_PER_EPOCH,
        "consumption_count_in_epoch": 0,
        "total_consumption_count": 0,
        "replenishment_required": False,
        "errata_history": [],
        "replenishment_history": [],
        "consumption_events": [],
    }


def _collect_seen_blind_digests(ledger: dict[str, Any]) -> set[str]:
    """Return every blind_20 SHA-256 ever sealed, replenished, erratum-recorded, or consumed."""
    seen: set[str] = set()
    cur_blind = ledger.get("seals", {}).get("cases_blind_20.jsonl", {}).get("sha256")
    if isinstance(cur_blind, str) and cur_blind:
        seen.add(cur_blind.lower())
    for entry in ledger.get("replenishment_history", []):
        if isinstance(entry, dict):
            for key in ("previous_blind_sha256", "new_blind_sha256"):
                val = entry.get(key)
                if isinstance(val, str) and val:
                    seen.add(val.lower())
    for entry in ledger.get("errata_history", []):
        if isinstance(entry, dict):
            for key in ("previous_blind_sha256", "new_blind_sha256"):
                val = entry.get(key)
                if isinstance(val, str) and val:
                    seen.add(val.lower())
    for ev in ledger.get("consumption_events", []):
        if isinstance(ev, dict):
            val = ev.get("blind_sha256")
            if isinstance(val, str) and val:
                seen.add(val.lower())
    return seen


def load_ledger(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise BlindGovernanceError(f"blind ledger not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != LEDGER_SCHEMA_VERSION:
        raise BlindGovernanceError(f"invalid blind ledger schema in {path}")
    return data


def save_ledger(path: Path, ledger: dict[str, Any]) -> None:
    path.write_text(json.dumps(ledger, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def seal_splits(
    ledger_path: Path,
    *,
    design_path: Path,
    design_sha256: str,
    design_count: int,
    blind_path: Path,
    blind_sha256: str,
    blind_count: int,
    rubric_path: Path | None = None,
    rubric_sha256: str | None = None,
    reason: str = "initial_diogenes_seal",
    erratum_version: str | None = None,
) -> dict[str, Any]:
    """Seal design_80, blind_20, and optional RUBRIC.md SHA-256 digests into the ledger.

    Explicitly distinguishes:
    - Initial sealing (epoch == 0)
    - Pre-merge author erratum initialization (`erratum_version` set, strictly requires
      `consumed == 0` and `total_consumption_count == 0`, preserves prior digest provenance
      in `errata_history`)
    - Post-seal replenishment (epoch > 0 without `erratum_version`, strictly rejects any
      `blind_sha256` that matches ANY previously sealed or consumed blind digest)
    """
    design_sha256 = design_sha256.strip().lower()
    blind_sha256 = blind_sha256.strip().lower()
    if rubric_sha256 is not None:
        rubric_sha256 = rubric_sha256.strip().lower()

    actual_design = sha256_file(design_path)
    if actual_design != design_sha256:
        raise BlindGovernanceError(
            f"design_80 SHA-256 mismatch: expected {design_sha256}, got {actual_design}"
        )
    actual_blind = sha256_file(blind_path)
    if actual_blind != blind_sha256:
        raise BlindGovernanceError(
            f"blind_20 SHA-256 mismatch: expected {blind_sha256}, got {actual_blind}"
        )
    if rubric_path is not None and rubric_sha256 is not None:
        actual_rubric = sha256_file(rubric_path)
        if actual_rubric != rubric_sha256:
            raise BlindGovernanceError(
                f"RUBRIC.md SHA-256 mismatch: expected {rubric_sha256}, got {actual_rubric}"
            )

    ledger = load_ledger(ledger_path) if ledger_path.is_file() else default_ledger()
    ledger.setdefault("errata_history", [])
    ledger.setdefault("replenishment_history", [])
    ledger.setdefault("consumption_events", [])

    now = datetime.now(timezone.utc).isoformat()
    prev_epoch = int(ledger.get("epoch", 0))
    prev_design_sha = ledger.get("seals", {}).get("cases_design_80.jsonl", {}).get("sha256")
    prev_blind_sha = ledger.get("seals", {}).get("cases_blind_20.jsonl", {}).get("sha256")
    prev_rubric_sha = ledger.get("seals", {}).get("RUBRIC.md", {}).get("sha256")

    if prev_epoch == 0:
        new_epoch = 1
        ledger["corpus_version"] = erratum_version or ledger.get("corpus_version", "v1.0")
    elif erratum_version is not None:
        # Pre-merge author erratum re-initialization: ONLY allowed before any blind consumption
        consumed_now = int(ledger.get("consumed", 0))
        total_consumed = int(ledger.get("total_consumption_count", 0))
        if consumed_now > 0 or total_consumed > 0 or ledger.get("consumption_events"):
            raise BlindGovernanceError(
                "ERRATUM_BLOCKED_AFTER_CONSUMPTION: pre-merge author erratum initialization "
                f"({erratum_version}) is forbidden once blind_20 has been consumed "
                f"(consumed={consumed_now}, total_consumption_count={total_consumed}). "
                "Use post-consumption replenishment with a genuinely unseen blind corpus."
            )
        new_epoch = prev_epoch
        ledger["errata_history"].append(
            {
                "from_version": ledger.get("corpus_version", "v1.0"),
                "to_version": erratum_version,
                "epoch": prev_epoch,
                "timestamp_utc": now,
                "previous_design_sha256": prev_design_sha,
                "new_design_sha256": design_sha256,
                "previous_blind_sha256": prev_blind_sha,
                "new_blind_sha256": blind_sha256,
                "previous_rubric_sha256": prev_rubric_sha,
                "new_rubric_sha256": rubric_sha256 if rubric_sha256 is not None else prev_rubric_sha,
                "consumed_at_erratum": 0,
                "reason": reason,
            }
        )
        ledger["corpus_version"] = erratum_version
    else:
        # Post-seal replenishment: MUST supply a genuinely new, never-seen blind_20 SHA-256
        seen_blind = _collect_seen_blind_digests(ledger)
        if blind_sha256 in seen_blind:
            raise BlindGovernanceError(
                "REPLENISHMENT_DUPLICATE_DIGEST: post-seal replenishment rejected because "
                f"blind_20 SHA-256 {blind_sha256} matches a previously sealed or consumed digest. "
                "Replenishment requires a genuinely unseen blind_20 corpus."
            )
        new_epoch = prev_epoch + 1
        ledger["replenishment_history"].append(
            {
                "from_epoch": prev_epoch,
                "to_epoch": new_epoch,
                "timestamp_utc": now,
                "previous_blind_sha256": prev_blind_sha,
                "new_blind_sha256": blind_sha256,
                "reason": reason,
            }
        )

    ledger["status"] = "sealed"
    ledger["suite_schema"] = "hundred-sentences/1.1" if erratum_version else ledger.get("suite_schema", "hundred-sentences/1")
    ledger["epoch"] = new_epoch
    ledger["consumed"] = 0
    ledger["consumption_count_in_epoch"] = 0
    ledger["replenishment_required"] = False
    ledger["seals"]["cases_design_80.jsonl"] = {
        "sha256": design_sha256,
        "n_cases": design_count,
        "sealed_at_utc": now,
    }
    ledger["seals"]["cases_blind_20.jsonl"] = {
        "sha256": blind_sha256,
        "n_cases": blind_count,
        "sealed_at_utc": now,
    }
    if rubric_sha256 is not None:
        ledger["seals"]["RUBRIC.md"] = {
            "sha256": rubric_sha256,
            "sealed_at_utc": now,
        }
    save_ledger(ledger_path, ledger)
    return ledger


def verify_all_seals(ledger_path: Path, suite_dir: Path) -> dict[str, str]:
    """Verify cases_design_80.jsonl, cases_blind_20.jsonl, AND RUBRIC.md seals up front."""
    if not ledger_path.is_file():
        raise BlindGovernanceError(f"blind ledger required before evaluation: {ledger_path}")
    return {
        "cases_design_80.jsonl": verify_seal(
            ledger_path, suite_dir / "cases_design_80.jsonl", "cases_design_80.jsonl"
        ),
        "cases_blind_20.jsonl": verify_seal(
            ledger_path, suite_dir / "cases_blind_20.jsonl", "cases_blind_20.jsonl"
        ),
        "RUBRIC.md": verify_seal(
            ledger_path, suite_dir / "RUBRIC.md", "RUBRIC.md"
        ),
    }


def verify_seal(ledger_path: Path, split_file: Path, split_key: str) -> str:
    """Verify a sealed file matches its pinned SHA-256 in the ledger."""
    ledger = load_ledger(ledger_path)
    seals = ledger.get("seals", {})
    if split_key not in seals:
        raise BlindGovernanceError(f"unknown split key {split_key!r} in ledger")
    expected = seals[split_key].get("sha256")
    if not expected:
        raise BlindGovernanceError(f"{split_key} is not yet sealed in {ledger_path}")
    if not split_file.is_file():
        raise BlindGovernanceError(f"sealed file missing: {split_file}")
    actual = sha256_file(split_file)
    if actual != expected:
        raise BlindGovernanceError(
            f"TAMPER_DETECTED: {split_key} SHA-256 mismatch (expected {expected}, got {actual})"
        )
    return actual


def authorize_and_record_blind_eval(
    ledger_path: Path,
    blind_path: Path,
    *,
    allow_blind_eval: bool,
    adapter_name: str,
    operator: str = "harness",
    allow_spent_epoch: bool = False,
) -> dict[str, Any]:
    """Gate blind_20 evaluation, verify seal, enforce policy, and log consumption."""
    if not allow_blind_eval:
        raise BlindGovernanceError(
            "Blind evaluation blocked: pass --allow-blind-eval explicitly to evaluate on sealed blind_20."
        )
    for role in RESTRICTED_ROLES:
        if operator.strip().lower() == role.lower():
            raise BlindGovernanceError(
                f"Access policy violation: kernel author role {role!r} is prohibited from opening blind_20."
            )

    actual_sha = verify_seal(ledger_path, blind_path, "cases_blind_20.jsonl")
    ledger = load_ledger(ledger_path)

    if ledger.get("replenishment_required") and not allow_spent_epoch:
        raise BlindGovernanceError(
            f"Blind epoch {ledger['epoch']} is spent (consumption_count_in_epoch="
            f"{ledger['consumption_count_in_epoch']} >= max_evaluations_per_epoch="
            f"{ledger['max_evaluations_per_epoch']}). Replenish blind_20 with a fresh "
            "Diogenes slice before running another blind evaluation."
        )

    now = datetime.now(timezone.utc).isoformat()
    ledger["consumption_count_in_epoch"] = int(ledger.get("consumption_count_in_epoch", 0)) + 1
    ledger["total_consumption_count"] = int(ledger.get("total_consumption_count", 0)) + 1
    ledger["consumed"] = ledger["consumption_count_in_epoch"]
    max_eval = int(ledger.get("max_evaluations_per_epoch", DEFAULT_MAX_EVALUATIONS_PER_EPOCH))
    ledger["replenishment_required"] = ledger["consumption_count_in_epoch"] >= max_eval
    if ledger["replenishment_required"]:
        ledger["status"] = "spent_needs_replenishment"

    event = {
        "event_index": ledger["total_consumption_count"],
        "timestamp_utc": now,
        "epoch": ledger["epoch"],
        "adapter_name": adapter_name,
        "operator": operator,
        "blind_sha256": actual_sha,
        "replenishment_required_after": ledger["replenishment_required"],
    }
    ledger["consumption_events"].append(event)
    save_ledger(ledger_path, ledger)
    return event


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect or verify Phase 1 blind-case governance ledger.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("status", help="Print blind governance ledger status")
    st.add_argument("--ledger", type=Path, default=Path(__file__).with_name("blind_ledger.json"))

    vf = sub.add_parser("verify", help="Verify sealed SHA-256 digests on disk")
    vf.add_argument("--ledger", type=Path, default=Path(__file__).with_name("blind_ledger.json"))
    vf.add_argument("--dir", type=Path, default=Path(__file__).parent)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "status":
            ledger = load_ledger(args.ledger)
            print(json.dumps(ledger, indent=2))
            return 0
        if args.cmd == "verify":
            d_sha = verify_seal(args.ledger, args.dir / "cases_design_80.jsonl", "cases_design_80.jsonl")
            b_sha = verify_seal(args.ledger, args.dir / "cases_blind_20.jsonl", "cases_blind_20.jsonl")
            r_sha = verify_seal(args.ledger, args.dir / "RUBRIC.md", "RUBRIC.md")
            print(f"OK: design_80={d_sha[:16]}... blind_20={b_sha[:16]}... rubric={r_sha[:16]}...")
            return 0
    except BlindGovernanceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
