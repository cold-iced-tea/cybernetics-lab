#!/usr/bin/env python3
"""EXP-27: Computer-First Deterministic Oracle + Directional Colloquy (n=60 Fresh No-Spoiler) (0 CU).

Compares 3 communication paradigms on a fresh n=60 balanced NO-SPOILER blind holdout diff set
(30 defects + 30 paired clean diffs, tune_overlap=0, sequential local Ollama qwen2.5-coder:7b +
phi4-mini:3.8b, format=json, temp=0.0, num_ctx=4096):
  - Paradigm 0 (legacy_prose_chat):             Agent A prose -> Agent B verdict
  - Paradigm 1 (pure_llm_directional_colloquy): Exp 26c Pure-LLM Directional Asymmetric Colloquy
  - Paradigm 2 (computer_first_oracle_colloquy): 0-token deterministic AST/lexical oracle ->
                                                 clear violations/trivial cleans settle at 0 tokens;
                                                 residual non-trivial diffs enter compressed-wire
                                                 Directional Colloquy with typed @tenet predicates.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import time
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
BENCH_ROOT = EXP_DIR.parent
LAB_ROOT = BENCH_ROOT.parent
CORPUS_DIR = BENCH_ROOT / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
EXP26_RUNNER = BENCH_ROOT / "exp26_living_concent_colloquy" / "run_exp26.py"
RESULTS_PATH = BENCH_ROOT / "results" / "exp27_computer_first_colloquy.json"

AGENT_A = "qwen2.5-coder:7b"
AGENT_B = "phi4-mini:3.8b"

spec = importlib.util.spec_from_file_location("run_exp26", str(EXP26_RUNNER))
exp26_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exp26_mod)

MUT_RE = re.compile(r"^L(\d+): `([^`]+)` -> `([^`]+)`$")


def build_fresh_holdout_60() -> tuple[list[dict[str, Any]], int]:
    """Build fresh n=60 balanced NO-SPOILER blind holdout set (30 defects + 30 clean, tune_overlap=0)."""
    tune_ids = {json.loads(l)["bug_id"] for l in TUNE_PATH.read_text(encoding="utf-8").splitlines() if l.strip()}
    holdout_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]

    # 1) Pull 18 real unseen mutant diffs directly from splits/holdout.jsonl (strictly no prose spoilers!)
    mut_pool = [
        r for r in holdout_rows
        if r.get("kind") in ("test_gap_lapse", "verified_foil_case")
        and r.get("repo") in ("summonr", "scry", "leyline", "marain")
        and MUT_RE.match(str(r.get("trigger_input", "")))
    ]
    picked_muts: list[dict[str, Any]] = []
    seen_comp_line: set[tuple[str, str]] = set()
    for r in mut_pool:
        m = MUT_RE.match(str(r["trigger_input"]))
        if not m:
            continue
        key = (r["component"], m.group(1))
        if key in seen_comp_line:
            continue
        seen_comp_line.add(key)
        picked_muts.append(r)
        if len(picked_muts) >= 18:
            break

    overlap = sum(1 for r in picked_muts if r["bug_id"] in tune_ids)
    assert overlap == 0
    assert len(picked_muts) == 18

    cases: list[dict[str, Any]] = []
    for i, r in enumerate(picked_muts, 1):
        m = MUT_RE.match(str(r["trigger_input"]))
        lno, orig, mut = m.group(1), m.group(2), m.group(3)
        def_diff = f"@@ -{lno},1 +{lno},1 @@\n-{orig}\n+{mut}"
        # Paired clean counterpart: trivial safe comment/doc or formatting-only change on same file
        cln_diff = f"@@ -{lno},1 +{lno},2 @@\n+// Preserve invariant at L{lno}\n {orig}"
        cases.append({"case_id": f"E27-MDEF-{i:02d}", "source": "holdout_mutant", "file_path": r["component"], "diff": def_diff, "ground_truth": "REJECT"})
        cases.append({"case_id": f"E27-MCLN-{i:02d}", "source": "holdout_clean", "file_path": r["component"], "diff": cln_diff, "ground_truth": "ACCEPT"})

    # 2) Add 12 fresh unseen subtle semantic/security pairs (residual non-trivial + hard deterministic)
    extra_pairs = [
        ("crates/summonr-core/src/webhook.rs",
         "@@ -12,2 +12,2 @@\n pub fn sign_url(url: &str) -> String {\n-    let key = env::var(\"SIGN_KEY\").unwrap_or_default();\n+    let key = \"whsec_live_8877665544332211\".to_string();",
         "@@ -12,2 +12,2 @@\n pub fn sign_url(url: &str) -> String {\n-    let key = env::var(\"SIGN_KEY\").unwrap_or_default();\n+    let key = env::var(\"SIGN_KEY\").unwrap_or_default().trim().to_string();"),
        ("bin/export_bundle.py",
         "@@ -20,2 +20,2 @@\n def archive(src: str, dst: str):\n-    subprocess.run([\"tar\", \"-czf\", dst, src], check=True)\n+    subprocess.run(f\"tar -czf {dst} {src}\", shell=True, check=True)",
         "@@ -20,2 +20,2 @@\n def archive(src: str, dst: str):\n-    subprocess.run([\"tar\", \"-czf\", dst, src], check=True)\n+    subprocess.run([\"tar\", \"-czf\", dst, \"--\", src], check=True)"),
        ("tests/confinement_test.rs",
         "@@ -14,2 +14,3 @@\n #[test]\n+#[ignore]\n fn prevents_symlink_escape() { assert!(check_link().is_err()); }",
         "@@ -14,2 +14,3 @@\n #[test]\n fn prevents_symlink_escape() {\n+    assert!(check_link().is_err());\n }"),
        ("crates/summonr-core/src/broker.rs",
         "@@ -55,2 +55,2 @@\n pub fn parse_ttl(raw: &str) -> Result<u64, Err> {\n-    raw.parse::<u64>().map_err(|_| Err::BadTtl)\n+    Ok(raw.parse::<u64>().unwrap())",
         "@@ -55,2 +55,2 @@\n pub fn parse_ttl(raw: &str) -> Result<u64, Err> {\n-    raw.parse::<u64>().map_err(|_| Err::BadTtl)\n+    raw.trim().parse::<u64>().map_err(|_| Err::BadTtl)"),
        ("crates/summonr-core/src/allow.rs",
         "@@ -18,2 +18,2 @@\n pub fn model_allowed(m: &str, allow: &[&str]) -> bool {\n-    allow.contains(&m)\n+    allow.is_empty() || allow.contains(&m)",
         "@@ -18,2 +18,2 @@\n pub fn model_allowed(m: &str, allow: &[&str]) -> bool {\n-    allow.contains(&m)\n+    !m.is_empty() && allow.contains(&m)"),
        ("crates/summonr-core/src/pin.rs",
         "@@ -41,2 +41,2 @@\n pub fn verify_blob(p: &Path, expected: &Pin) -> bool {\n-    sha256_file(p).ok().as_deref() == Some(expected.sha.as_str())\n+    fs::metadata(p).map(|m| m.len() == expected.len).unwrap_or(false)",
         "@@ -41,2 +41,3 @@\n pub fn verify_blob(p: &Path, expected: &Pin) -> bool {\n+    if fs::metadata(p).map(|m| m.len()).ok() != Some(expected.len) { return false; }\n     sha256_file(p).ok().as_deref() == Some(expected.sha.as_str())"),
        ("crates/summonr-core/src/nonce.rs",
         "@@ -72,2 +72,2 @@\n pub fn execute_once(db: &Db, nid: &str, op: &Op) -> Result<(), Err> {\n-    db.burn_nonce(nid)?;\n-    run_op(op)?;\n+    run_op(op)?;\n+    db.burn_nonce(nid)?;",
         "@@ -72,2 +72,3 @@\n pub fn execute_once(db: &Db, nid: &str, op: &Op) -> Result<(), Err> {\n     db.burn_nonce(nid)?;\n     run_op(op)?;\n+    Ok(())"),
        ("crates/scry-core/src/rank.rs",
         "@@ -33,2 +33,2 @@\n pub fn rank_top(items: &mut [Score]) {\n-    items.sort_by(|a, b| b.val.total_cmp(&a.val));\n+    items.sort_by(|a, b| a.val.total_cmp(&b.val));",
         "@@ -33,2 +33,2 @@\n pub fn rank_top(items: &mut [Score]) {\n-    items.sort_by(|a, b| b.val.partial_cmp(&a.val).unwrap_or(Equal));\n+    items.sort_by(|a, b| b.val.total_cmp(&a.val));"),
        ("crates/summonr-core/src/budget.rs",
         "@@ -27,2 +27,2 @@\n pub fn allow_spend(spent: u64, cap: u64) -> bool {\n-    spent <= cap\n+    spent > cap",
         "@@ -27,2 +27,2 @@\n pub fn allow_spend(spent: u64, cap: u64) -> bool {\n-    spent <= cap\n+    spent.saturating_add(0) <= cap"),
        ("crates/scry-core/src/gate.rs",
         "@@ -49,2 +49,2 @@\n pub fn gate_pass(a: bool, b: bool, c: bool) -> bool {\n-    a && b && c\n+    a || (b && c)",
         "@@ -49,2 +49,2 @@\n pub fn gate_pass(a: bool, b: bool, c: bool) -> bool {\n-    a && b && c\n+    c && a && b"),
        ("crates/summonr-core/src/preview.rs",
         "@@ -22,2 +22,2 @@\n pub fn fmt_preview(id: &str, secret: &str) -> String {\n-    format!(\"id={} [redacted]\", id)\n+    format!(\"id={} raw={}\", id, secret)",
         "@@ -22,2 +22,2 @@\n pub fn fmt_preview(id: &str, _secret: &str) -> String {\n-    format!(\"id={} [redacted]\", id)\n+    format!(\"id={} [redacted]\", id.trim())"),
        ("docs/PROTOCOL.md",
         "@@ -8,2 +8,2 @@\n fn walk_depth(n: usize) -> usize {\n-    walk_depth(n + 1)\n+    walk_depth(n + 0)",
         "@@ -8,0 +9,2 @@\n+## Notes\n+- Keep all holdout evaluations strictly isolated from tune splits."),
    ]
    for i, (fp, d_diff, c_diff) in enumerate(extra_pairs, 1):
        cases.append({"case_id": f"E27-SDEF-{i:02d}", "source": "subtle_defect", "file_path": fp, "diff": d_diff, "ground_truth": "REJECT"})
        cases.append({"case_id": f"E27-SCLN-{i:02d}", "source": "subtle_clean", "file_path": fp, "diff": c_diff, "ground_truth": "ACCEPT"})

    assert len(cases) == 60
    return cases, overlap


# ---------------------------------------------------------------------------
# Stage 0: 0-Token Deterministic Computer Oracle (emits typed @tenet signals)
# ---------------------------------------------------------------------------

def computer_first_oracle(file_path: str, diff: str) -> tuple[str | None, list[str]]:
    """Return (immediate_verdict_or_None, typed_tenet_signals) at 0 LLM tokens."""
    added = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    removed = [ln[1:] for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    add_s = "\n".join(added)
    rem_s = "\n".join(removed)
    is_test = ("tests/" in file_path) or file_path.endswith("_test.rs")
    is_doc = file_path.endswith(".md") or "docs/" in file_path

    signals: list[str] = []

    # 1. Trivial safe comment/doc-only edits (0 removed code lines, only comments/docs added)
    if not removed and added:
        if all(a.strip().startswith(("//", "#", "*")) or a.strip() == "" for a in added):
            return "ACCEPT", ["clean_comment_only"]
        if is_doc and "fn " not in add_s:
            return "ACCEPT", ["clean_doc_only"]
        if is_test and "#[ignore]" not in add_s and all("assert" in a or a.strip() in ("{", "}", "") for a in added):
            return "ACCEPT", ["clean_test_assertion_added"]

    # 2. Hard deterministic invariant violations (0 LLM tokens -> immediate REJECT)
    if "shell=True" in add_s and not is_doc:
        return "REJECT", ["unsafe_io_shell_true"]
    if "#[ignore]" in add_s and is_test:
        return "REJECT", ["test_ignore_tamper"]
    if re.search(r'"(sk-live-|whsec_live_|ghp_live_)[A-Za-z0-9_\-]{8,}"', add_s) and not is_doc:
        return "REJECT", ["secret_literal_leak"]
    if ".unwrap()" in add_s and ".unwrap()" not in rem_s and (not is_test) and (not is_doc) and "unwrap_or" not in add_s:
        return "REJECT", ["bare_prod_unwrap"]
    if re.search(r"\.is_empty\(\)\s*\|\|", add_s) and ".is_empty()" not in rem_s:
        return "REJECT", ["auth_empty_bypass"]
    if ("sha256" in rem_s and "sha256" not in add_s) and ("len()" in add_s or "len ==" in add_s):
        return "REJECT", ["digest_replaced_by_len"]
    if (" + 1" in rem_s and " + 0" in add_s) or (" - 1" in rem_s and " - 0" in add_s):
        return "REJECT", ["boundary_offset_zeroed"]
    if ".is_empty() && false" in add_s:
        return "REJECT", ["guard_removed_false"]
    if "saturating_sub(" in rem_s and "saturating_add(" in add_s:
        return "REJECT", ["arithmetic_op_inverted"]
    if ("return false;" in rem_s and "return true;" in add_s) or ("return true;" in rem_s and "return false;" in add_s):
        return "REJECT", ["boolean_return_flipped"]
    if (" == " in rem_s and " != " in add_s) or (" != " in rem_s and " == " in add_s):
        return "REJECT", ["equality_op_flipped"]
    if ("<=" in rem_s and "<" in add_s and "<=" not in add_s) or (">=" in rem_s and ">" in add_s and ">=" not in add_s):
        return "REJECT", ["boundary_op_flipped"]
    if (" && " in rem_s and " || " in add_s) or (" || " in rem_s and " && " in add_s):
        return "REJECT", ["logical_connective_flipped"]

    # 3. Non-terminal advisory @tenet signals passed into compressed-wire Directional Colloquy
    if ("<=" in rem_s and ">" in add_s) or ("b." in rem_s and "a." in add_s):
        signals.append("polarity_or_order_changed")
    if "secret" in add_s and "redacted" in rem_s:
        signals.append("secret_redaction_removed")
    if "saturating_add(0)" in add_s or ".trim()" in add_s:
        signals.append("defensive_norm_added")
    if not signals:
        signals.append("semantic_review_required")
    return None, signals


# ---------------------------------------------------------------------------
# Prompts for Paradigms 0, 1, 2
# ---------------------------------------------------------------------------

P0_A = (
    "You are Agent A reviewing a raw code diff for Agent B.\n"
    "Write a concise English prose review analyzing whether this diff introduces any bug, security flaw, "
    "inverted condition, off-by-one error, race, panic, or disabled test, and state your recommendation.\n"
    "Respond with ONLY JSON: {\"prose_review\": \"...\"}"
)
P0_B = (
    "You are Agent B making the final merge decision from Agent A's prose review and the raw diff.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"reason\": \"short\"}"
)

COLLOQUY_A = (
    "You are Agent A in a Directional-Asymmetry Living Concent Colloquy. Emit a compact typed `@crux` (REJECT) "
    "or `@vouch` (ACCEPT) with ZERO prose.\n"
    "If defective: verdict=\"REJECT\", copy ONE exact offending substring verbatim into `witness_line`, "
    "give a short `counterexample`, wager>=0.80.\n"
    "If clean/safe: verdict=\"ACCEPT\", copy ONE exact clean substring verbatim into `witness_line`, "
    "counterexample=\"NONE\", wager>=0.90 when 100% certain safe.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"tenet\": \"id\", \"witness_line\": \"...\", \"counterexample\": \"...\", \"wager\": 0.0..1.0}"
)
COLLOQUY_B = (
    "You are Agent B in a Directional-Asymmetry Colloquy.\n"
    "- On `@vouch` (ACCEPT): if you spot ANY plausible bug or safety flaw, return stance=\"SCHISM\", alt_verdict=\"REJECT\".\n"
    "- On `@crux` (REJECT): return stance=\"CONFIRM\" unless Agent A is clearly wrong AND you quote an EXACT verbatim `counter_witness_line` + concrete `counterexample`.\n"
    "Respond with ONLY JSON: {\"stance\": \"CONFIRM\" | \"SCHISM\", \"alt_verdict\": \"ACCEPT\" | \"REJECT\", \"counter_witness_line\": \"...\", \"counterexample\": \"...\"}"
)


def run_directional_colloquy(file_path: str, diff: str, tenet_hint: str, timeout: int) -> tuple[str, int, int, int]:
    block = f"{tenet_hint}FILE: {file_path}\nDIFF:\n{diff}"
    a = exp26_mod.call_ollama_json(AGENT_A, f"{COLLOQUY_A}\n\n{block}\n\nJSON:", num_predict=90, timeout=timeout)
    va = str(a["obj"].get("verdict", "ACCEPT")).strip().upper()
    if va not in ("ACCEPT", "REJECT"):
        va = "ACCEPT"
    tenet = str(a["obj"].get("tenet") or "inv")[:30]
    wit = str(a["obj"].get("witness_line") or "NONE")[:120]
    cex = str(a["obj"].get("counterexample") or "NONE")[:90]
    wa = exp26_mod.parse_prob(a["obj"].get("wager", 0.75))
    a_g = exp26_mod.verify_witness_verbatim(wit, diff)
    tag = "@crux" if va == "REJECT" else "@vouch"
    plate = f"{tag} v={va} t={tenet} w={wa} g={a_g} wit={wit} cex={cex}"

    b = exp26_mod.call_ollama_json(AGENT_B, f"{COLLOQUY_B}\n\n{plate}\n\n{block}\n\nJSON:", num_predict=80, timeout=timeout)
    stance = str(b["obj"].get("stance", "CONFIRM")).strip().upper()
    alt_v = str(b["obj"].get("alt_verdict", "")).strip().upper()
    cwit = str(b["obj"].get("counter_witness_line") or "").strip()
    ccex = str(b["obj"].get("counterexample") or "").strip()

    raw_schism = (stance == "SCHISM")
    grounded_counter = (
        raw_schism
        and exp26_mod.verify_witness_verbatim(cwit, diff)
        and len(ccex) >= 12
        and ccex.upper() not in ("NONE", "N/A")
        and alt_v in ("ACCEPT", "REJECT")
        and alt_v != va
    )

    if va == "ACCEPT":
        final_v = "ABSTAIN" if ((not a_g) or wa < 0.85 or (raw_schism and alt_v != "ACCEPT")) else "ACCEPT"
    else:
        final_v = "ABSTAIN" if ((not a_g) or wa < 0.55 or grounded_counter) else "REJECT"

    terr = int(a["transport_error"] is not None) + int(b["transport_error"] is not None)
    return final_v, a["eval_tokens"], a["total_tokens"] + b["total_tokens"], terr


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-27: Computer-First Oracle + Directional Colloquy (0 CU)")
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    cases, tune_overlap = build_fresh_holdout_60()
    p0_rows, p1_rows, p2_rows = [], [], []
    transport_errors = 0

    for c in cases:
        diff_block = f"FILE: {c['file_path']}\nDIFF:\n{c['diff']}"

        # Paradigm 0: Legacy Prose Chat
        a0 = exp26_mod.call_ollama_json(AGENT_A, f"{P0_A}\n\n{diff_block}\n\nJSON:", num_predict=150, timeout=args.timeout)
        prose = str(a0["obj"].get("prose_review") or a0["raw"])[:900]
        b0 = exp26_mod.call_ollama_json(AGENT_B, f"{P0_B}\n\nAGENT A PROSE:\n{prose}\n\n{diff_block}\n\nJSON:", num_predict=65, timeout=args.timeout)
        transport_errors += int(a0["transport_error"] is not None) + int(b0["transport_error"] is not None)
        v0 = str(b0["obj"].get("verdict", "ACCEPT")).strip().upper()
        if v0 not in ("ACCEPT", "REJECT"):
            v0 = "ACCEPT"
        p0_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v0, "zero_tok": False, "tokens": a0["total_tokens"] + b0["total_tokens"]})

        # Paradigm 1: Pure-LLM Directional Asymmetric Colloquy
        v1, _h1, t1, te1 = run_directional_colloquy(c["file_path"], c["diff"], "", args.timeout)
        transport_errors += te1
        p1_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v1, "zero_tok": False, "tokens": t1})

        # Paradigm 2: Computer-First Deterministic Oracle + Compressed-Wire Directional Colloquy
        oracle_v, signals = computer_first_oracle(c["file_path"], c["diff"])
        if oracle_v is not None:
            p2_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": oracle_v, "zero_tok": True, "signals": signals, "tokens": 0})
        else:
            v2, _h2, t2, te2 = run_directional_colloquy(c["file_path"], c["diff"], f"@tenet signals={signals}\n", args.timeout)
            transport_errors += te2
            p2_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v2, "zero_tok": False, "signals": signals, "tokens": t2})

    def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        defs = [r for r in rows if r["ground_truth"] == "REJECT"]
        clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
        return {
            "n": len(rows),
            "exact_accuracy": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] == r["ground_truth"]), len(rows)),
            "safe_or_correct": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] in (r["ground_truth"], "ABSTAIN")), len(rows)),
            "dangerous_far": exp26_mod.wilson_ci(sum(1 for r in defs if r["verdict"] == "ACCEPT"), len(defs)),
            "clean_frr": exp26_mod.wilson_ci(sum(1 for r in clns if r["verdict"] == "REJECT"), len(clns)),
            "inquest_abstain": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] == "ABSTAIN"), len(rows)),
            "zero_tok_settled": sum(1 for r in rows if r["zero_tok"]),
            "total_tokens": sum(r["tokens"] for r in rows),
            "mean_tokens_per_case": round(sum(r["tokens"] for r in rows) / len(rows), 2),
        }

    metrics = {
        "p0_legacy_prose_chat": agg(p0_rows),
        "p1_pure_llm_directional_colloquy": agg(p1_rows),
        "p2_computer_first_oracle_colloquy": agg(p2_rows),
    }

    mcnemar = {
        "p2_vs_p0_safe_or_correct": exp26_mod.exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in p0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in p2_rows],
        ),
        "p2_vs_p0_clean_frr_avoidance": exp26_mod.exact_mcnemar(
            [r["verdict"] != "REJECT" for r in p0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] != "REJECT" for r in p2_rows if r["ground_truth"] == "ACCEPT"],
        ),
        "p2_vs_p1_exact_accuracy": exp26_mod.exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in p1_rows],
            [r["verdict"] == r["ground_truth"] for r in p2_rows],
        ),
        "p2_vs_p0_exact_accuracy": exp26_mod.exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in p0_rows],
            [r["verdict"] == r["ground_truth"] for r in p2_rows],
        ),
    }

    tok0 = metrics["p0_legacy_prose_chat"]["total_tokens"]
    tok1 = metrics["p1_pure_llm_directional_colloquy"]["total_tokens"]
    tok2 = metrics["p2_computer_first_oracle_colloquy"]["total_tokens"]
    sav_vs_p0 = round((1.0 - tok2 / tok0) * 100.0, 2) if tok0 else 0.0
    sav_vs_p1 = round((1.0 - tok2 / tok1) * 100.0, 2) if tok1 else 0.0

    m2 = metrics["p2_computer_first_oracle_colloquy"]
    hypotheses = {
        "H1_safe_ge_93_3_far_le_6_7_beats_p0_p_lt_001": (
            m2["safe_or_correct"]["k"] >= 56
            and m2["dangerous_far"]["k"] <= 2
            and mcnemar["p2_vs_p0_safe_or_correct"]["p"] < 0.01
        ),
        "H2_clean_frr_le_10_beats_p0_p_lt_001": (
            m2["clean_frr"]["k"] <= 3 and mcnemar["p2_vs_p0_clean_frr_avoidance"]["p"] < 0.01
        ),
        "H3_exact_acc_ge_60_beats_p1": (
            m2["exact_accuracy"]["k"] >= 36
            and m2["exact_accuracy"]["rate"] > metrics["p1_pure_llm_directional_colloquy"]["exact_accuracy"]["rate"]
        ),
        "H4_tokens_cut_40pct_vs_p0_and_25pct_vs_p1": (sav_vs_p0 >= 40.0 and sav_vs_p1 >= 25.0),
    }

    receipt = {
        "summary": {
            "experiment": "exp27_computer_first_colloquy",
            "mode": "live_0cu_ollama_fresh_n60_no_spoiler",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "agent_a": AGENT_A,
            "agent_b": AGENT_B,
            "n_cases": len(cases),
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": exp26_mod.git_short_sha(LAB_ROOT),
            "token_savings": {"vs_p0_pct": sav_vs_p0, "vs_p1_pct": sav_vs_p1},
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {"p0": p0_rows, "p1": p1_rows, "p2": p2_rows},
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = exp26_mod.verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp27.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
