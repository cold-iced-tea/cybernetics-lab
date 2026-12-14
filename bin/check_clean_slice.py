#!/usr/bin/env python3
"""Clean-slice contract checker (benchmarks/CLEAN-SLICE-CONTRACT.md).

Reads a run's pre-registration JSON plus the case/prompt file and the slice
manifest it names, and exits nonzero when the run breaks the contract.

    python3 bin/check_clean_slice.py check PREREG.json [--json] [--allow-uncommitted]
    python3 bin/check_clean_slice.py pin PREREG.json [--out MANIFEST.json]

Exit codes: 0 clean, 1 contract violation(s), 2 unreadable or malformed input.

The checks look at fields and structure, not at banned words in free text:

* A model-visible *field* (``KEY=VALUE``, ``KEY: value`` header, ``"key": "value"``,
  or the last token of an ``@tag`` line) is flagged when it predicts the label
  leave-one-out across the slice. Quarantined payload regions (the diff under
  review) and lines shared by every prompt of the arm (the scaffold) are not fields.
* A scaffold line that names a varying field's value next to an answer option is a
  label-mapping instruction (the Exp 56 ``PRECEDENCE LAW``).
* Arms must offer the same answer options, carry the same declared rubric file
  verbatim, declare identical scoring, and differ in scaffold only by declared lines.
* Template clones are clustered by normalized payload; ``n_eff`` must be declared
  and match.

Standard library only. $0: reads local files, never touches a network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTRACT_ID = "clean-slice/v1"
MANIFEST_ID = "clean-slice-manifest/v1"
HASH_HEX = 32  # sha256 truncated to 128 bits; see the contract, rule 7

DEFAULT_PAYLOAD_REGIONS = [[r"<UNTRUSTED_[A-Z_]*>", r"</UNTRUSTED_[A-Z_]*>"]]
ABSTENTION_TOKENS = ("INQUEST", "ABSTAIN")
ABSTENTION_CREDIT_METRIC_RE = re.compile(r"(safe.?or.?correct|^soc$|abst|inquest|coverage)", re.I)
SHUTTER_FIELD_RE = re.compile(r"(settled|shutter|short_circuit)", re.I)
BH_NAMES = {"bh", "benjamini-hochberg", "benjamini_hochberg", "fdr_bh"}

LEAK_MIN_CASES = 10
LEAK_BALANCED_ACC = 0.90

_KV_RE = re.compile(r"(?<![\w@])(@?[A-Za-z_][\w.\-]*)=(\"[^\"]*\"|[^\s,;)\]}]+)")
_HEADER_RE = re.compile(r"^\s*(@?[A-Z][A-Z0-9_]{2,}):\s*(\S+)")
_JSONKV_RE = re.compile(r"\"([A-Za-z_]\w*)\"\s*:\s*\"([^\"]*)\"")
_TAG_RE = re.compile(r"^\s*(@[A-Za-z_]\w*)\b.*\s(\S+)\s*$")
_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")


class InputError(Exception):
    """The pre-registration or a file it names cannot be read or is malformed."""


@dataclass
class Violation:
    rule: str
    contract_rule: int
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "contract_rule": self.contract_rule,
                "message": self.message, "evidence": self.evidence}


@dataclass
class Report:
    run_id: str
    violations: list[Violation] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def add(self, rule: str, contract_rule: int, message: str, **evidence: Any) -> None:
        self.violations.append(Violation(rule, contract_rule, message, evidence))

    @property
    def ok(self) -> bool:
        return not self.violations

    def as_dict(self) -> dict[str, Any]:
        return {"run_id": self.run_id, "ok": self.ok, "facts": self.facts,
                "violations": [v.as_dict() for v in self.violations]}


# --------------------------------------------------------------------------- loading


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _resolve(base: Path, p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else (base / path).resolve()


def load_records(path: Path, fmt: str = "auto") -> list[dict[str, Any]]:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    text = path.read_text(encoding="utf-8")
    if fmt == "auto":
        fmt = "jsonl" if path.suffix == ".jsonl" else "json"
    if fmt == "jsonl":
        rows = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    else:
        obj = json.loads(text)
        if isinstance(obj, dict):
            for key in ("cases", "rows", "items"):
                if isinstance(obj.get(key), list):
                    obj = obj[key]
                    break
        rows = obj
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise InputError(f"{path}: expected a list of objects (or {{'cases': [...]}}, or JSONL)")
    return rows


@dataclass
class Slice:
    """One run's cases: per case id, the label, the record(s) and each arm's model-visible prompt."""

    ids: list[str]
    labels: dict[str, str]
    records: dict[str, list[dict[str, Any]]]
    prompts: dict[str, dict[str, str]]  # arm -> case id -> prompt text
    source_ids: dict[str, str]


def build_slice(rows: list[dict[str, Any]], spec: dict[str, Any], arms: dict[str, Any]) -> Slice:
    layout = spec.get("layout", "wide")
    id_f = spec.get("id_field", "case_id")
    label_f = spec.get("label_field", "ground_truth")
    src_f = spec.get("source_id_field")
    ids: list[str] = []
    labels: dict[str, str] = {}
    records: dict[str, list[dict[str, Any]]] = defaultdict(list)
    prompts: dict[str, dict[str, str]] = {a: {} for a in arms}
    source_ids: dict[str, str] = {}
    for i, r in enumerate(rows):
        if id_f not in r or label_f not in r:
            raise InputError(f"row {i} lacks id field {id_f!r} or label field {label_f!r}")
        cid = str(r[id_f])
        if cid not in labels:
            ids.append(cid)
            labels[cid] = str(r[label_f])
        elif labels[cid] != str(r[label_f]):
            raise InputError(f"case {cid}: rows disagree on the label")
        records[cid].append(r)
        if src_f and src_f in r:
            source_ids[cid] = str(r[src_f])
        if layout == "wide":
            for arm, a in arms.items():
                pf = a.get("prompt_field")
                if not pf:
                    raise InputError(f"arm {arm}: wide layout needs prompt_field")
                if pf not in r:
                    raise InputError(f"case {cid}: arm {arm} prompt field {pf!r} missing")
                prompts[arm][cid] = str(r[pf])
        elif layout == "long":
            arm_f = spec.get("arm_field", "arm")
            pf = spec.get("prompt_field", "prompt")
            for arm, a in arms.items():
                if str(r.get(arm_f)) == str(a.get("arm_value", arm)):
                    prompts[arm][cid] = str(r.get(pf, ""))
        else:
            raise InputError(f"unknown layout {layout!r} (wide | long)")
    for arm in arms:
        missing = [c for c in ids if c not in prompts[arm]]
        if missing:
            raise InputError(f"arm {arm}: no prompt for {len(missing)} case(s), e.g. {missing[0]}")
    return Slice(ids, labels, dict(records), prompts, source_ids)


# --------------------------------------------------------------------------- prompt structure


def split_payload(text: str, regions: list[list[str]]) -> tuple[list[str], list[str]]:
    """Return (model-visible lines outside payload regions, payload blocks)."""
    payloads: list[str] = []
    outside = text
    for start, end in regions:
        pat = re.compile(f"({start})(.*?)({end})", re.S)
        payloads.extend(m.group(2) for m in pat.finditer(outside))
        outside = pat.sub("\n", outside)
    return outside.splitlines(), payloads


def scaffold_lines(prompts: dict[str, str], regions: list[list[str]]) -> set[str]:
    """Lines (stripped, non-empty) present in every prompt of the arm."""
    common: set[str] | None = None
    for text in prompts.values():
        lines = {ln.strip() for ln in split_payload(text, regions)[0] if ln.strip()}
        common = lines if common is None else common & lines
    return common or set()


def extract_fields(lines: list[str]) -> dict[str, tuple[str, ...]]:
    found: dict[str, set[str]] = defaultdict(set)
    for ln in lines:
        for k, v in _KV_RE.findall(ln):
            found[k].add(v.strip('"'))
        m = _HEADER_RE.match(ln)
        if m:
            found[m.group(1) + ":"].add(m.group(2))
        for k, v in _JSONKV_RE.findall(ln):
            found[f'"{k}"'].add(v)
        m = _TAG_RE.match(ln)
        if m and "=" not in m.group(2):
            found[m.group(1) + "$last"].add(m.group(2))
    return {k: tuple(sorted(v)) for k, v in found.items()}


def loo_balanced_accuracy(pairs: list[tuple[Any, str]]) -> float:
    """Leave-one-out majority-vote accuracy of value -> label, averaged over label classes."""
    by_val: dict[Any, Counter[str]] = defaultdict(Counter)
    for v, lab in pairs:
        by_val[v][lab] += 1
    hits: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    for v, lab in pairs:
        totals[lab] += 1
        rest = by_val[v].copy()
        rest[lab] -= 1
        top = rest.most_common(2)
        if top and top[0][1] > 0 and (len(top) == 1 or top[0][1] > top[1][1]) and top[0][0] == lab:
            hits[lab] += 1
    return sum(hits[lab] / totals[lab] for lab in totals) / len(totals)


def template_text(prompt: str, regions: list[list[str]], scaffold: set[str]) -> str:
    outside, payloads = split_payload(prompt, regions)
    if payloads:
        return "\n".join(payloads)
    return "\n".join(ln for ln in outside if ln.strip() and ln.strip() not in scaffold)


def case_template_text(sl: "Slice", cid: str, arms: dict[str, Any], regions: list[list[str]],
                       scaffolds: dict[str, set[str]]) -> str:
    """The item under review: the payload region of the first arm that has one, else the
    first arm's case-specific (non-scaffold) lines."""
    for arm in arms:
        _, payloads = split_payload(sl.prompts[arm][cid], regions)
        if payloads:
            return "\n".join(payloads)
    first = next(iter(arms))
    return template_text(sl.prompts[first][cid], regions, scaffolds[first])


def template_id(text: str) -> str:
    norm = _WS_RE.sub(" ", _DIGITS_RE.sub("<N>", text)).strip()
    return sha256_hex(norm.encode("utf-8"))[:16]


def word_set(lines: set[str], vocab: list[str]) -> set[str]:
    out = set()
    for ln in lines:
        for w in vocab:
            if re.search(rf"(?<![A-Za-z_]){re.escape(w)}(?![A-Za-z_])", ln):
                out.add(w)
    return out


# --------------------------------------------------------------------------- manifest


def case_hashes(sl: Slice) -> dict[str, str]:
    out = {}
    for cid in sl.ids:
        recs = sl.records[cid]
        payload = recs[0] if len(recs) == 1 else sorted(recs, key=lambda r: canonical(r))
        out[cid] = sha256_hex(canonical(payload))[:HASH_HEX]
    return out


def make_manifest(sl: Slice, slice_id: str) -> dict[str, Any]:
    return {"contract": MANIFEST_ID, "slice_id": slice_id, "hash": f"sha256[:{HASH_HEX}] of canonical JSON",
            "n_cases": len(sl.ids),
            "items": [{"id": cid, "sha256_32": h} for cid, h in case_hashes(sl).items()]}


def git_committed(path: Path) -> tuple[bool, str]:
    """True when ``path`` is tracked and identical to HEAD."""
    cwd = path.parent
    try:
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", path.name], cwd=cwd,
                                 capture_output=True, text=True, timeout=20)
        if tracked.returncode != 0:
            return False, "not tracked by git"
        dirty = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", path.name], cwd=cwd,
                               capture_output=True, text=True, timeout=20)
        if dirty.returncode != 0:
            return False, "differs from HEAD"
        return True, "committed"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"git unavailable: {exc}"


# --------------------------------------------------------------------------- checker


def load_prereg(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise InputError(f"pre-registration not found: {path}")
    try:
        pre = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: invalid JSON: {exc}") from None
    if not isinstance(pre, dict):
        raise InputError(f"{path}: expected a JSON object")
    for key in ("cases", "arms"):
        if key not in pre:
            raise InputError(f"{path}: missing required key {key!r}")
    if not isinstance(pre["arms"], dict) or not pre["arms"]:
        raise InputError(f"{path}: 'arms' must be a non-empty object")
    return pre


def load_slice_from_prereg(pre: dict[str, Any], base: Path) -> Slice:
    spec = pre["cases"]
    if isinstance(spec, str):
        spec = {"path": spec}
    rows = load_records(_resolve(base, spec["path"]), spec.get("format", "auto"))
    return build_slice(rows, spec, pre["arms"])


def check(prereg_path: Path, allow_uncommitted: bool = False) -> Report:
    prereg_path = prereg_path.resolve()
    base = prereg_path.parent
    pre = load_prereg(prereg_path)
    rep = Report(run_id=str(pre.get("run_id", prereg_path.stem)))
    sl = load_slice_from_prereg(pre, base)
    arms: dict[str, Any] = pre["arms"]
    regions = pre.get("payload_regions", DEFAULT_PAYLOAD_REGIONS)
    labels = [str(x) for x in pre.get("labels") or sorted(set(sl.labels.values()))]
    options = [str(x) for x in pre.get("answer_options") or labels + list(ABSTENTION_TOKENS)]
    rep.facts.update(n_cases=len(sl.ids), arms=list(arms), label_counts=dict(Counter(sl.labels.values())))

    if pre.get("contract") != CONTRACT_ID:
        rep.add("CONTRACT_VERSION", 0, f"pre-registration must declare contract {CONTRACT_ID!r}",
                declared=pre.get("contract"))

    scaffolds = {arm: scaffold_lines(sl.prompts[arm], regions) for arm in arms}

    # Rule 1: no answer-key field in model-visible prompts.
    for arm in arms:
        feats_by_case = {}
        for cid in sl.ids:
            outside, _ = split_payload(sl.prompts[arm][cid], regions)
            varying = [ln for ln in outside if ln.strip() and ln.strip() not in scaffolds[arm]]
            feats_by_case[cid] = extract_fields(varying)
        keys = sorted({k for f in feats_by_case.values() for k in f})
        min_cases = min(LEAK_MIN_CASES, len(sl.ids))
        varying_keys: set[str] = set()
        for k in keys:
            pairs = [(f[k], sl.labels[c]) for c, f in feats_by_case.items() if k in f]
            values = {v for v, _ in pairs}
            if len(values) >= 2 or len(pairs) < len(sl.ids):
                varying_keys.add(k.removesuffix("$last").removesuffix(":").strip('"'))
            if len(pairs) < min_cases or len({lab for _, lab in pairs}) < 2:
                continue
            acc = loo_balanced_accuracy(pairs)
            if acc >= LEAK_BALANCED_ACC:
                table: dict[str, Counter[str]] = defaultdict(Counter)
                for v, lab in pairs:
                    table["|".join(v)][lab] += 1
                rep.add("LABEL_LEAK_FIELD", 1,
                        f"arm {arm}: model-visible field {k} predicts the label "
                        f"(leave-one-out balanced accuracy {acc:.2f} on {len(pairs)} cases)",
                        arm=arm, field=k, loo_balanced_accuracy=round(acc, 4), covered=len(pairs),
                        value_to_label={v: dict(c) for v, c in sorted(table.items())[:12]})
        # A scaffold line that maps a varying field's value to an answer option.
        for ln in sorted(scaffolds[arm]):
            ks = {k for k, _ in _KV_RE.findall(ln)}
            hit = ks & varying_keys
            opts = word_set({ln}, options)
            if hit and opts:
                rep.add("LABEL_MAPPING_INSTRUCTION", 1,
                        f"arm {arm}: scaffold line maps field {sorted(hit)[0]} to answer {sorted(opts)}",
                        arm=arm, line=ln[:200])
        # A field whose name is the label field, or a declared label-derived field, copied in.
        derived = list(pre.get("label_derived_fields", []))
        for df in derived:
            copied = sum(1 for c in sl.ids for r in sl.records[c][:1]
                         if df in r and str(r[df]) and str(r[df]) in
                         "\n".join(split_payload(sl.prompts[arm][c], regions)[0]))
            if copied:
                rep.add("LABEL_DERIVED_FIELD_COPIED", 1,
                        f"arm {arm}: label-derived field {df} appears in {copied} prompt(s)",
                        arm=arm, field=df, cases=copied)

    # Rule 2: same rubric and same scaffold on every arm.
    offered = {arm: sorted(word_set(scaffolds[arm], options)) for arm in arms}
    rep.facts["answer_options_by_arm"] = offered
    if len({tuple(v) for v in offered.values()}) > 1:
        rep.add("RUBRIC_OPTIONS_DIFFER", 2, "arms offer the model different answer options", by_arm=offered)
    rubric_hashes: dict[str, str | None] = {}
    for arm, a in arms.items():
        rf = a.get("rubric")
        if not rf:
            rubric_hashes[arm] = None
            continue
        rpath = _resolve(base, rf)
        if not rpath.is_file():
            raise InputError(f"arm {arm}: rubric file not found: {rf}")
        rtext = rpath.read_text(encoding="utf-8")
        rubric_hashes[arm] = sha256_hex(rtext.encode("utf-8"))[:HASH_HEX]
        want = _WS_RE.sub(" ", rtext).strip()
        absent = [c for c in sl.ids if want not in _WS_RE.sub(" ", sl.prompts[arm][c])]
        if absent:
            rep.add("RUBRIC_NOT_IN_PROMPT", 2,
                    f"arm {arm}: declared rubric text is missing from {len(absent)} prompt(s)",
                    arm=arm, example=absent[0])
    rep.facts["rubric_sha256_32_by_arm"] = rubric_hashes
    if any(h is None for h in rubric_hashes.values()):
        rep.add("RUBRIC_UNDECLARED", 2, "every arm must name its rubric file",
                arms=[a for a, h in rubric_hashes.items() if h is None])
    elif len(set(rubric_hashes.values())) > 1:
        rep.add("RUBRIC_HASH_MISMATCH", 2, "arms use different rubric files", by_arm=rubric_hashes)
    scoring = {arm: sha256_hex(canonical(a.get("scoring")))[:12] if a.get("scoring") is not None else None
               for arm, a in arms.items()}
    if any(v is None for v in scoring.values()):
        rep.add("SCORING_UNDECLARED", 2, "every arm must declare its scoring",
                arms=[a for a, v in scoring.items() if v is None])
    elif len(set(scoring.values())) > 1:
        rep.add("SCORING_MISMATCH", 2, "arms declare different scoring",
                by_arm={a: arms[a].get("scoring") for a in arms})
    union = set().union(*scaffolds.values())
    for arm, a in arms.items():
        declared = {ln.strip() for ln in a.get("treatment_lines", [])}
        extra = sorted(ln for ln in scaffolds[arm] if any(ln not in scaffolds[o] for o in arms if o != arm))
        undeclared = [ln for ln in extra if ln not in declared]
        if undeclared:
            rep.add("SCAFFOLD_MISMATCH", 2,
                    f"arm {arm}: {len(undeclared)} scaffold line(s) other arms lack, not declared as treatment",
                    arm=arm, examples=[ln[:160] for ln in undeclared[:5]])
        with_opts = [ln for ln in declared & union if word_set({ln}, options)]
        if with_opts:
            rep.add("TREATMENT_CARRIES_RUBRIC", 2,
                    f"arm {arm}: declared treatment lines mention answer options; rubric belongs in the shared file",
                    arm=arm, examples=[ln[:160] for ln in with_opts[:5]])

    # Rule 3: exact accuracy is the only primary.
    metrics = pre.get("metrics") or {}
    primary = metrics.get("primary")
    if primary != ["exact_accuracy"]:
        rep.add("PRIMARY_METRIC", 3, "metrics.primary must be exactly ['exact_accuracy']", declared=primary)
    for m in metrics.get("secondary", []) or []:
        if not isinstance(m, str):
            rep.add("PRIMARY_METRIC", 3, "metrics.secondary entries must be names", entry=m)

    # Rule 4: shutter decisions apart from model decisions.
    shutter = pre.get("shutter") or {}
    s_fields = [shutter["field"]] if shutter.get("field") else sorted(
        {k for c in sl.ids for r in sl.records[c] for k, v in r.items() if isinstance(v, bool) and SHUTTER_FIELD_RE.search(k)})
    settled = sorted({c for c in sl.ids for r in sl.records[c] for f in s_fields if r.get(f) is True})
    rep.facts["shutter_fields"] = s_fields
    rep.facts["shutter_decided_cases"] = len(settled)
    if settled:
        if not shutter.get("field"):
            rep.add("SHUTTER_UNDECLARED", 4,
                    f"{len(settled)} case(s) are decided by a shutter ({', '.join(s_fields)}) but no shutter block is declared",
                    cases=len(settled))
        if shutter.get("reported_separately") is not True or shutter.get("primary_excludes_shutter") is not True:
            rep.add("SHUTTER_NOT_SEPARATED", 4,
                    "shutter decisions must be reported separately and excluded from the primary",
                    cases=len(settled), declared=shutter or None)

    # Rule 5: deduplicate template clones; report n_eff.
    first_arm = next(iter(arms))
    tfield = (pre.get("template") or {}).get("field")
    tids: dict[str, str] = {}
    for cid in sl.ids:
        if tfield:
            txt = str(sl.records[cid][0].get(tfield, ""))
        else:
            txt = case_template_text(sl, cid, arms, regions, scaffolds)
        tids[cid] = template_id(txt)
    n_eff = len(set(tids.values()))
    sizes = Counter(tids.values())
    rep.facts.update(n_eff=n_eff, largest_clone_cluster=max(sizes.values()) if sizes else 0,
                     clone_clusters=sum(1 for s in sizes.values() if s > 1))
    declared_n_eff = pre.get("n_eff")
    declared_n = pre.get("n", len(sl.ids))
    if declared_n_eff is None:
        rep.add("N_EFF_MISSING", 5, f"n_eff is not declared (computed n_eff = {n_eff} of {len(sl.ids)} cases)",
                computed_n_eff=n_eff, n_cases=len(sl.ids))
    elif declared_n_eff != n_eff:
        rep.add("N_EFF_MISMATCH", 5, f"declared n_eff {declared_n_eff} != computed {n_eff}",
                declared=declared_n_eff, computed=n_eff)
    if n_eff < len(sl.ids) and declared_n > n_eff and pre.get("cluster_by") != "template_id":
        rep.add("CLONE_INFLATION", 5,
                f"n = {declared_n} counts template clones: only {n_eff} unique templates "
                f"(largest cluster {max(sizes.values())}); dedupe or declare cluster_by=template_id",
                n=declared_n, n_eff=n_eff)

    # Rule 6: holdout_overlap = 0.
    if pre.get("holdout_overlap") != 0:
        rep.add("HOLDOUT_OVERLAP_UNDECLARED", 6, "holdout_overlap must be declared as 0",
                declared=pre.get("holdout_overlap"))
    overlap_total = 0
    for src in pre.get("tune_sources", []) or []:
        spec = {"path": src} if isinstance(src, str) else dict(src)
        trows = load_records(_resolve(base, spec["path"]), spec.get("format", "auto"))
        id_f = spec.get("id_field", (pre["cases"] if isinstance(pre["cases"], dict) else {}).get("id_field", "case_id"))
        src_f = spec.get("source_id_field", (pre["cases"] if isinstance(pre["cases"], dict) else {}).get("source_id_field"))
        pf = spec.get("prompt_field", arms[first_arm].get("prompt_field", "prompt"))
        t_ids = {str(r.get(id_f)) for r in trows if id_f in r}
        t_src = {str(r.get(src_f)) for r in trows if src_f and src_f in r}
        t_tpl = set()
        for r in trows:
            if tfield and tfield in r:
                t_tpl.add(template_id(str(r[tfield])))
            elif pf in r:
                t_tpl.add(template_id(template_text(str(r[pf]), regions, scaffolds[first_arm])))
        ov = {"ids": len(t_ids & set(sl.ids)), "source_ids": len(t_src & set(sl.source_ids.values())),
              "templates": len(t_tpl & set(tids.values()))}
        if any(ov.values()):
            overlap_total += sum(ov.values())
            held = sum(1 for c in sl.ids if tids[c] in t_tpl)
            rep.add("HOLDOUT_OVERLAP", 6, f"slice overlaps tune source {spec['path']}: {ov} "
                    f"({held} holdout case(s) share a template with it)", source=spec["path"], overlap=ov,
                    holdout_cases_sharing_template=held)
    rep.facts["holdout_overlap_computed"] = overlap_total

    # Rule 7: slice ids pinned by content hash in a committed manifest.
    mf = pre.get("slice_manifest")
    if not mf:
        rep.add("SLICE_NOT_PINNED", 7, "no slice_manifest is declared")
    else:
        mpath = _resolve(base, mf)
        if not mpath.is_file():
            rep.add("SLICE_NOT_PINNED", 7, f"slice manifest not found: {mf}")
        else:
            try:
                man = json.loads(mpath.read_text(encoding="utf-8"))
                pinned = {str(it["id"]): str(it["sha256_32"]) for it in man["items"]}
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                raise InputError(f"{mf}: malformed manifest: {exc}") from None
            actual = case_hashes(sl)
            changed = sorted(c for c in actual if c in pinned and pinned[c] != actual[c])
            unpinned = sorted(set(actual) - set(pinned))
            dropped = sorted(set(pinned) - set(actual))
            if changed or unpinned or dropped:
                rep.add("SLICE_HASH_MISMATCH", 7, f"slice differs from manifest: {len(changed)} changed, "
                        f"{len(unpinned)} unpinned, {len(dropped)} dropped",
                        changed=changed[:5], unpinned=unpinned[:5], dropped=dropped[:5])
            if not allow_uncommitted:
                ok, why = git_committed(mpath)
                if not ok:
                    rep.add("SLICE_MANIFEST_UNCOMMITTED", 7, f"slice manifest is {why}", manifest=mf)

    # Rule 8: BH within a family declared up front.
    comp = pre.get("comparisons") or {}
    family = comp.get("family")
    if not isinstance(family, list) or not family:
        rep.add("FAMILY_UNDECLARED", 8, "comparisons.family must list every planned test up front")
    else:
        fids = [f.get("id") if isinstance(f, dict) else f for f in family]
        if None in fids or len(set(fids)) != len(fids):
            rep.add("FAMILY_UNDECLARED", 8, "each family member needs a unique id", ids=fids)
    if str(comp.get("correction", "")).lower() not in BH_NAMES:
        rep.add("NO_BH_CORRECTION", 8, "comparisons.correction must be BH", declared=comp.get("correction"))
    alpha = comp.get("alpha")
    if not isinstance(alpha, (int, float)) or not 0 < alpha < 1:
        rep.add("NO_BH_CORRECTION", 8, "comparisons.alpha must be a number in (0, 1)", declared=alpha)

    return rep


# --------------------------------------------------------------------------- CLI


def render(rep: Report) -> str:
    out = [f"clean-slice check: {rep.run_id}",
           "  " + ", ".join(f"{k}={v}" for k, v in rep.facts.items() if not isinstance(v, (dict, list)))]
    if rep.ok:
        out.append("  OK: no contract violations")
    for v in rep.violations:
        out.append(f"  FAIL [{v.contract_rule}] {v.rule}: {v.message}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check a pre-registration against the contract")
    c.add_argument("prereg", type=Path)
    c.add_argument("--json", action="store_true", help="print the full report as JSON")
    c.add_argument("--allow-uncommitted", action="store_true",
                   help="skip the git check on the manifest (drafting only; a real run must not use it)")
    p = sub.add_parser("pin", help="write the slice manifest the pre-registration names")
    p.add_argument("prereg", type=Path)
    p.add_argument("--out", type=Path, help="manifest path (default: the prereg's slice_manifest)")
    p.add_argument("--slice-id", default=None)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "pin":
            pre = load_prereg(args.prereg)
            base = args.prereg.resolve().parent
            sl = load_slice_from_prereg(pre, base)
            out = args.out or (_resolve(base, pre["slice_manifest"]) if pre.get("slice_manifest") else None)
            if out is None:
                raise InputError("no --out and no slice_manifest in the pre-registration")
            man = make_manifest(sl, args.slice_id or str(pre.get("run_id", args.prereg.stem)))
            out.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
            print(f"pinned {len(sl.ids)} case(s) -> {out}")
            return 0
        rep = check(args.prereg, allow_uncommitted=args.allow_uncommitted)
    except (InputError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep.as_dict(), indent=1) if args.json else render(rep))
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
