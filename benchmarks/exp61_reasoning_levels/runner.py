"""Matrix runner: fail-closed spend caps and crash-safe resumable JSONL checkpoints.

* ``SpendGuard`` halts BEFORE a request when ``spent + projected_worst_case > max_usd`` or when
  ``requests + 1 > max_requests``. Projections bill every allowed output token, so a halted run
  can never have overshot the cap through a request it issued.
* ``Checkpoint`` rewrites the whole JSONL after every record via ``NamedTemporaryFile`` in the
  target directory + ``flush`` + ``os.fsync`` + ``os.replace`` (+ directory fsync), so a crash
  leaves either the previous or the new complete file. ``--resume`` skips every completed
  ``(slice, model, tier, arm, item_id)`` key: completed rows are never re-sent or re-billed.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .backends import PRICE_CARD_DATE, TIERS, BackendError, CallResult, MockBackend, alias_tiers, parse_verdict
from .datasets import REPO_ROOT

KEY_FIELDS = ("slice", "model", "tier", "arm", "item_id")
_HEAD_SHA_CACHE: str | None = None


def head_commit_sha() -> str:
    global _HEAD_SHA_CACHE
    if _HEAD_SHA_CACHE is None:
        try:
            out = subprocess.check_output(
                ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
            ).strip()
            _HEAD_SHA_CACHE = out
        except Exception:
            _HEAD_SHA_CACHE = "unknown"
    return _HEAD_SHA_CACHE


class BudgetExceeded(RuntimeError):
    """The next request would breach ``--max-usd`` or ``--max-requests``."""


class CheckpointError(RuntimeError):
    pass


def row_key(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(str(row[k]) for k in KEY_FIELDS)


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent), prefix=f".{path.name}.",
                                      suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise


class Checkpoint:
    def __init__(self, path: Path, resume: bool = False, commit_every: int = 1):
        """``commit_every=1`` (the default, and forced for every spending backend) commits each
        record atomically. The $0 mock may batch commits; an interrupted mock run only re-simulates."""
        self.path = Path(path)
        self.rows: list[dict[str, Any]] = []
        self.keys: set[tuple[str, ...]] = set()
        self.commit_every = max(1, int(commit_every))
        self._pending = 0
        if self.path.exists():
            if not resume:
                raise CheckpointError(f"{self.path.name} exists: pass --resume to continue it or choose a new --out")
            with open(self.path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        raise CheckpointError(f"{self.path.name}:{n} is not valid JSON") from None
                    k = row_key(row)
                    if k in self.keys:
                        raise CheckpointError(f"{self.path.name}:{n} duplicates a completed key")
                    self.keys.add(k)
                    self.rows.append(row)

    def done(self, key: tuple[str, ...]) -> bool:
        return key in self.keys

    def append(self, row: dict[str, Any]) -> None:
        k = row_key(row)
        if k in self.keys:
            raise CheckpointError(f"duplicate key {k}")
        self.rows.append(row)
        self.keys.add(k)
        self._pending += 1
        if self._pending >= self.commit_every:
            self.commit()

    def commit(self) -> None:
        atomic_write_text(self.path, "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n"
                                             for r in self.rows))
        self._pending = 0


@dataclass
class SpendGuard:
    max_usd: float | None = None
    max_requests: int | None = None
    spent_usd: float = 0.0
    requests: int = 0

    def check(self, projected_usd: float) -> None:
        if self.max_requests is not None and self.requests + 1 > self.max_requests:
            raise BudgetExceeded(f"max_requests={self.max_requests} reached ({self.requests} issued)")
        if self.max_usd is not None and self.spent_usd + projected_usd > self.max_usd + 1e-12:
            raise BudgetExceeded(
                f"next request projects ${projected_usd:.6f}; spent ${self.spent_usd:.6f} of max_usd=${self.max_usd:.6f}")

    def commit(self, actual_usd: float) -> None:
        self.requests += 1
        self.spent_usd += max(0.0, actual_usd)


@dataclass
class RunSummary:
    attempted: int = 0
    completed: int = 0
    skipped_resume: int = 0
    errors: int = 0
    halted: str | None = None
    spent_usd: float = 0.0
    spent_cu: float = 0.0
    requests: int = 0
    out_rows: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def build_row(item: Any, model_label: str, backend_kind: str, tier: str, res: CallResult | None,
              error: str | None = None, *, cell_expected_n: int | None = None) -> dict[str, Any]:
    prompt_sha = getattr(item, "prompt_sha256", None)
    if not prompt_sha:
        prompt_sha = hashlib.sha256((str(getattr(item, "system", "")) + "\n" + str(getattr(item, "prompt", ""))).encode("utf-8")).hexdigest()
    row: dict[str, Any] = {
        "slice": item.slice, "model": model_label, "tier": tier, "arm": item.arm, "item_id": item.item_id,
        "template_id": getattr(item, "template_id", "") or item.item_id,
        "truncated_420": bool(getattr(item, "truncated_420", False)),
        "scorable": bool(getattr(item, "scorable", True)),
        "pair_id": str(getattr(item, "pair_id", "") or ""),
        "prompt_sha256": prompt_sha,
        "head_commit_sha": head_commit_sha(),
        "backend": backend_kind, "ground_truth": item.ground_truth, "group": item.group, "category": item.category,
    }
    if cell_expected_n is not None:
        row["cell_expected_n"] = int(cell_expected_n)
    if res is None:
        row.update({"verdict": "INQUEST", "confidence": None, "parse_ok": False, "correct": False,
                    "error": error or "unknown", "prompt_tokens": 0, "thinking_tokens": 0, "output_tokens": 0,
                    "wall_ms": None, "est_usd": 0.0, "projected_usd": 0.0, "est_cu": 0.0,
                    "temperature": None, "seed": None, "price_card_date": PRICE_CARD_DATE})
        return row
    verdict, conf, ok = parse_verdict(res.text)
    row.update({
        "verdict": verdict, "confidence": conf, "parse_ok": ok, "correct": verdict == item.ground_truth,
        "error": None, "prompt_tokens": res.prompt_tokens, "thinking_tokens": res.thinking_tokens,
        "output_tokens": res.output_tokens, "wall_ms": round(res.wall_ms, 3), "est_usd": res.est_usd,
        "projected_usd": res.projected_usd,
        "est_cu": res.est_cu, "model_requested": model_label.split(":", 1)[-1], "modelVersion": res.model_version,
        "timestamp_utc": res.timestamp_utc, "thinking_config": res.thinking_config,
        "temperature": res.temperature, "seed": res.seed, "price_card_date": res.price_card_date,
        "finish_reason": res.finish_reason, "http_calls": res.http_calls,
        "response_sha16": hashlib.sha256(res.text.encode("utf-8")).hexdigest()[:16],
        "reasoning_chars": res.reasoning_chars,
    })
    return row


def run_matrix(items: Sequence[Any], backends: Sequence[Any], tiers: Iterable[str], checkpoint: Checkpoint,
               guard: SpendGuard, seed: int = 0) -> RunSummary:
    """Run every (backend, tier, item) cell in a deterministic order, checkpointing each row."""
    tiers = list(tiers)
    for t in tiers:
        if t not in TIERS:
            raise ValueError(f"unknown tier {t!r}")
    expected_by_slice_arm: dict[tuple[str, str], int] = {}
    for it in items:
        expected_by_slice_arm[(it.slice, it.arm)] = expected_by_slice_arm.get((it.slice, it.arm), 0) + 1
    summary = RunSummary()
    for be in backends:
        kind = getattr(be, "emulated_kind", getattr(be, "kind", ""))
        aliases = alias_tiers(kind, be.model, tiers)
        for t, base in aliases.items():
            summary.notes.append(f"{be.label}: tier {t} sends the same thinking config as {base}; skipped (not billed)")
        for tier in tiers:
            if tier in aliases:
                continue
            for item in items:
                key = (item.slice, be.label, tier, item.arm, item.item_id)
                if checkpoint.done(key):
                    summary.skipped_resume += 1
                    continue
                summary.attempted += 1
                try:
                    guard.check(be.projected_usd(item.est_prompt_tokens, tier))
                except BudgetExceeded as e:
                    summary.halted = str(e)
                    summary.attempted -= 1
                    break
                res: CallResult | None = None
                err = None
                try:
                    if isinstance(be, MockBackend):
                        res = be.simulate(item, tier)
                    else:
                        res = be.call(item.system, item.prompt, tier, seed=seed)
                except BackendError as e:
                    err = str(e)
                guard.commit(res.est_usd if res else 0.0)
                row = build_row(
                    item, be.label, getattr(be, "kind", "?"), tier, res, err,
                    cell_expected_n=expected_by_slice_arm[(item.slice, item.arm)],
                )
                checkpoint.append(row)
                if err:
                    summary.errors += 1
                else:
                    summary.completed += 1
                    summary.spent_cu += res.est_cu
            if summary.halted:
                break
        if summary.halted:
            break
    if checkpoint._pending:
        checkpoint.commit()
    summary.spent_usd = guard.spent_usd
    summary.requests = guard.requests
    summary.out_rows = len(checkpoint.rows)
    return summary
