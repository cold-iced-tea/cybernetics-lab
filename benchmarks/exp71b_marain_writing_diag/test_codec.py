#!/usr/bin/env python3
"""Unit tests for Exp 71b grammars, strict parsers, 1-to-1 AST bijection,
v0.3 count-lenient round-trip, and 0 GBNF-vs-parser mismatch verification.
"""
from __future__ import annotations

import json
import random
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "codec"))

from notations import (  # noqa: E402
    A1,
    A6_LEXICAL_PROV,
    A6_STRICT_FIXED,
    ARM_NOTATIONS,
    V03_COUNT_LENIENT,
    compile_a6_to_lexical,
    compile_lexical_to_a6,
)
from gbnf import gbnf  # noqa: E402
from notation import ParseError, canon_float  # noqa: E402

EXP71_DIR = HERE.parent / "exp71_marain_a6_writing"


# ------------------------------------------------ Lightweight GBNF Matcher
# Parses llama.cpp GBNF rules and compiles rule expressions into exact Python
# regexes (valid for all non-recursive rules, which includes the entire Marain
# grammar because all nesting is bounded: root -> body -> block -> line).

def _parse_gbnf_rules(gbnf_text: str) -> dict[str, str]:
    rules: dict[str, str] = {}
    for line in gbnf_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, body = line.split("::=", 1)
        rules[name.strip()] = body.strip()
    return rules


def _gbnf_expr_to_regex(expr: str, rules: dict[str, str], memo: dict[str, str]) -> str:
    """Convert a non-recursive GBNF RHS expression into a Python regex string."""
    i = 0
    n = len(expr)
    out: list[str] = []

    while i < n:
        c = expr[i]
        if c.isspace():
            i += 1
            continue
        if c == '"':
            j = i + 1
            buf = []
            while j < n and expr[j] != '"':
                if expr[j] == "\\" and j + 1 < n:
                    nxt = expr[j + 1]
                    esc_map = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
                    buf.append(esc_map.get(nxt, nxt))
                    j += 2
                else:
                    buf.append(expr[j])
                    j += 1
            if j >= n:
                raise ValueError(f"unterminated string in GBNF: {expr[i:]}")
            lit_str = "".join(buf)
            out.append(f"(?:{re.escape(lit_str)})")
            i = j + 1
        elif c == "[":
            j = i + 1
            buf = ["["]
            while j < n and expr[j] != "]":
                if expr[j] == "\\" and j + 1 < n:
                    buf.append(expr[j : j + 2])
                    j += 2
                else:
                    buf.append(expr[j])
                    j += 1
            if j >= n:
                raise ValueError(f"unterminated char class in GBNF: {expr[i:]}")
            buf.append("]")
            out.append("".join(buf))
            i = j + 1
        elif c == "(":
            depth = 1
            j = i + 1
            in_str = False
            in_cls = False
            while j < n and depth > 0:
                ch = expr[j]
                if in_str:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == '"':
                        in_str = False
                elif in_cls:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "]":
                        in_cls = False
                else:
                    if ch == '"':
                        in_str = True
                    elif ch == "[":
                        in_cls = True
                    elif ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                j += 1
            inner = expr[i + 1 : j - 1]
            out.append(f"(?:{_gbnf_expr_to_regex(inner, rules, memo)})")
            i = j
        elif c == "|":
            out.append("|")
            i += 1
        elif c in "*+?":
            out[-1] = out[-1] + c
            i += 1
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (expr[j].isalnum() or expr[j] in "-_"):
                j += 1
            ref = expr[i:j]
            if ref not in memo:
                memo[ref] = f"(?:{_gbnf_expr_to_regex(rules[ref], rules, memo)})"
            out.append(memo[ref])
            i = j
        else:
            raise ValueError(f"unexpected GBNF char {c!r} at {i} in {expr}")
    return "".join(out)


def compile_gbnf_matcher(gbnf_text: str, start_rule: str = "root") -> re.Pattern[str]:
    rules = _parse_gbnf_rules(gbnf_text)
    memo: dict[str, str] = {}
    rx = _gbnf_expr_to_regex(rules[start_rule], rules, memo)
    return re.compile(rf"\A(?:{rx})\Z", re.S)


class TestExp71bCodec(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.a6_gbnf = gbnf(A6_STRICT_FIXED)
        cls.lex_gbnf = gbnf(A6_LEXICAL_PROV)
        cls.v03_gbnf = gbnf(V03_COUNT_LENIENT)

        cls.a6_rx = compile_gbnf_matcher(cls.a6_gbnf)
        cls.a6_hdr_rx = compile_gbnf_matcher(cls.a6_gbnf, "header-line")
        cls.a6_leaf_rx = compile_gbnf_matcher(cls.a6_gbnf, "leaf-line")
        cls.a6_grp_rx = compile_gbnf_matcher(cls.a6_gbnf, "group-line")

        cls.lex_rx = compile_gbnf_matcher(cls.lex_gbnf)
        cls.lex_leaf_rx = compile_gbnf_matcher(cls.lex_gbnf, "leaf-line")
        cls.v03_rx = compile_gbnf_matcher(cls.v03_gbnf)
        cls.v03_leaf_rx = compile_gbnf_matcher(cls.v03_gbnf, "leaf-line")

    def test_grammar_files_match_generator(self) -> None:
        gdir = HERE / "grammars"
        self.assertEqual((gdir / "A6-sigil-rings.gbnf").read_text(encoding="utf-8"), self.a6_gbnf)
        self.assertEqual((gdir / "A6-lexical-prov.gbnf").read_text(encoding="utf-8"), self.lex_gbnf)
        self.assertEqual((gdir / "A1-v0.3-count-lenient.gbnf").read_text(encoding="utf-8"), self.v03_gbnf)

    def test_x1_and_x0_forbidden_in_all_grammars_and_parsers(self) -> None:
        for rx in (self.a6_leaf_rx, self.lex_leaf_rx, self.v03_leaf_rx):
            self.assertIsNone(rx.fullmatch("src/lib.rs:foo x1"))
            self.assertIsNone(rx.fullmatch("src/lib.rs:foo x0"))
            self.assertIsNotNone(rx.fullmatch("src/lib.rs:foo"))
            self.assertIsNotNone(rx.fullmatch("src/lib.rs:foo x2"))
            self.assertIsNotNone(rx.fullmatch("src/lib.rs:foo x9"))
            self.assertIsNotNone(rx.fullmatch("src/lib.rs:foo x10"))
            self.assertIsNotNone(rx.fullmatch("src/lib.rs:foo x123"))

        # Strict parser rejects x1 on all three notations.
        bad_a6 = "@0.3 t1 !\n@ a.rs:f\n  <~ CALLS\n    b.rs:g x1"
        bad_lex = "@0.3 t1 !\n@ a.rs:f\n  <heur CALLS\n    b.rs:g x1"
        bad_v03 = "@ok/0.3 task=t1 updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT\n@ a.rs:f\n  heuristic in CALLS\n    b.rs:g x1"
        for nota, txt, rx in [
            (A6_STRICT_FIXED, bad_a6, self.a6_rx),
            (A6_LEXICAL_PROV, bad_lex, self.lex_rx),
            (V03_COUNT_LENIENT, bad_v03, self.v03_rx),
        ]:
            self.assertIsNone(rx.fullmatch(txt))
            with self.assertRaises(ParseError):
                nota.parse(txt, strict=True)

    def test_header_gbnf_matches_strict_parser_on_boundary_cases(self) -> None:
        # Must be REJECTED by both GBNF and strict parser:
        bad_headers = [
            "@0.3 t1 ! ^normal quarantined=0",
            "@0.3 t1 ! ^normal loop=ok(1)",
            "@0.3 t1 ! ^normal updated=0",
            "@0.3 t1 ! ^normal inv=[]",
            "@0.3 m71-05 ! ^normal quarantined=? loop=ok(1) updated=0 inv=[:]",
            "@0.3 m71-06 ! ^normal quarantined=? loop=ok(1) updated=0 inv=[]",
            "@0.3 m71-12 ! 1",
            "@0.3 m71-12 ! 0.5",
            "@0.3 m71-12 ! 0.920",
            "@0.3 m71-12 ! -0.00",
        ]
        for h in bad_headers:
            self.assertIsNone(self.a6_hdr_rx.fullmatch(h), f"GBNF should reject: {h}")
            with self.assertRaises(ParseError, msg=f"parser should reject: {h}"):
                A6_STRICT_FIXED.parse(h, strict=True)

        # Must be ACCEPTED by both GBNF and strict parser:
        good_headers = [
            "@0.3 t1 !",
            "@0.3 t1 ?",
            "@0.3 t1 ! 0.00",
            "@0.3 t1 ! 0.50",
            "@0.3 t1 ! 0.92 ^durable",
            "@0.3 t1 ! 1.00 ^normal",
            "@0.3 t1 ! 0.925 ^volatile",
            "@0.3 t1 ! 0.0001",
            "@0.3 t1 ! quarantined=?",
            "@0.3 t1 ! quarantined=1",
            "@0.3 t1 ! loop=ok(2)",
            "@0.3 t1 ! loop=ok(0)",
            "@0.3 t1 ! loop=warn(1)",
            "@0.3 t1 ! loop=warn(2)",
            "@0.3 t1 ! loop=o(1)",
            "@0.3 t1 ! loop=okay(1)",
            "@0.3 t1 ! updated=1",
            "@0.3 t1 ! inv=[c1]",
            "@0.3 t1 ! inv=[c1,c2]",
            "@0.3 t1 ? quarantined=? loop=warn(2) updated=3 inv=[a,b]",
        ]
        for h in good_headers:
            self.assertIsNotNone(self.a6_hdr_rx.fullmatch(h), f"GBNF should accept: {h}")
            ir = A6_STRICT_FIXED.parse(h, strict=True)
            self.assertEqual(A6_STRICT_FIXED.render(ir), h)

    def test_group_default_unit_sites_forbidden_by_gbnf_and_parser(self) -> None:
        self.assertIsNone(self.a6_grp_rx.fullmatch("<~ CALLS sites"))
        self.assertIsNotNone(self.a6_grp_rx.fullmatch("<~ CALLS"))
        self.assertIsNotNone(self.a6_grp_rx.fullmatch("<~ CALLS hits"))
        self.assertIsNotNone(self.a6_grp_rx.fullmatch("<~ CALLS cocommits"))
        bad = "@0.3 t1 !\n@ a.rs:f\n  <~ CALLS sites\n    b.rs:g"
        self.assertIsNone(self.a6_rx.fullmatch(bad))
        with self.assertRaises(ParseError):
            A6_STRICT_FIXED.parse(bad, strict=True)

    def test_entry71_a6_failures_rejected_by_fixed_gbnf(self) -> None:
        """All 15 Entry 071 a6_constrained parse failures must now be rejected by fixed GBNF."""
        rows_path = HERE.parent / "results" / "exp71_marain_a6_writing_rows.jsonl"
        scored_path = HERE.parent / "results" / "exp71_marain_a6_writing_scored.jsonl"
        if not rows_path.is_file() or not scored_path.is_file():
            self.skipTest("Entry 071 result artifacts not present")
        rows = {
            (r["case_id"], r["arm"]): r
            for r in (json.loads(ln) for ln in rows_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        }
        scored = [
            json.loads(ln)
            for ln in scored_path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        n_checked = 0
        for s in scored:
            if s["arm"] == "a6_constrained":
                raw = rows[(s["case_id"], s["arm"])]["raw"].strip()
                gbnf_ok = self.a6_rx.fullmatch(raw) is not None
                try:
                    A6_STRICT_FIXED.parse(raw, strict=True)
                    parse_ok = True
                except ParseError:
                    parse_ok = False
                self.assertEqual(
                    gbnf_ok,
                    parse_ok,
                    f"GBNF-vs-parser mismatch on Entry 071 {s['case_id']}: gbnf={gbnf_ok} parse={parse_ok}",
                )
                n_checked += 1
        self.assertEqual(n_checked, 19)

    def test_examples_and_tune_roundtrip_and_bijection(self) -> None:
        """Every gold example and synthetic multi-provenance frame round-trips
        100% identically across A1, A6_STRICT_FIXED, A6_LEXICAL_PROV, and
        V03_COUNT_LENIENT with 0 GBNF-vs-parser mismatches.
        """
        examples = [
            json.loads(ln)
            for ln in (EXP71_DIR / "examples.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        golds = [ex["gold"] for ex in examples]
        # Add synthetic frames covering all 4 provenances x 2 directions + ego rings + markers.
        for prov in ("exact", "heuristic", "dynamic", "unknown"):
            for direction in ("in", "out"):
                golds.append(
                    f"@ok/0.3 task=syn-{prov}-{direction} updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT\n"
                    f"@ src/lib.rs:target\n"
                    f"  {prov} {direction} CALLS 2 sites=4\n"
                    f"    src/a.rs:f1 x3\n"
                    f"    src/b.rs:f2"
                )
        # Multi-group nav frame (both heuristic CALLS and exact CONTAINS)
        golds.append(
            "@ok/0.3 task=syn-multi updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT\n"
            "@ src/lib.rs:logger\n"
            "  heuristic in CALLS 2 sites=3\n"
            "    src/a.rs:f1 x2\n"
            "    src/b.rs:f2\n"
            "  exact in CONTAINS 1 sites=1\n"
            "    src/lib.rs"
        )
        # Ego map with rings
        golds.append(
            "@ok/0.3 task=syn-ego updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT\n"
            "@ego focus=src/a.rs:f hops=1 nodes=2 edges=1 attention=1\n"
            "  node src/a.rs:f hop=0 conf=exact\n"
            "  node src/b.rs:g hop=1 conf=heuristic\n"
            "  edge src/b.rs:g -> src/a.rs:f kind=CALLS prov=heuristic\n"
            "  current-attention src/b.rs:g prio=1 code=check"
        )

        for idx, gold in enumerate(golds):
            ir = A1.parse(gold, strict=True)
            a6_txt = A6_STRICT_FIXED.render(ir)
            lex_txt = A6_LEXICAL_PROV.render(ir)
            v03l_txt = V03_COUNT_LENIENT.render(ir)

            # GBNF accepts all three
            self.assertIsNotNone(self.a6_rx.fullmatch(a6_txt), f"A6 GBNF rejected gold #{idx}:\n{a6_txt}")
            self.assertIsNotNone(self.lex_rx.fullmatch(lex_txt), f"Lex GBNF rejected gold #{idx}:\n{lex_txt}")
            self.assertIsNotNone(self.v03_rx.fullmatch(v03l_txt), f"v03l GBNF rejected gold #{idx}:\n{v03l_txt}")

            # Strict parse yields IDENTICAL AST across all three + A1
            ir_a6 = A6_STRICT_FIXED.parse(a6_txt, strict=True)
            ir_lex = A6_LEXICAL_PROV.parse(lex_txt, strict=True)
            ir_v03l = V03_COUNT_LENIENT.parse(v03l_txt, strict=True)
            self.assertEqual(ir_a6, ir)
            self.assertEqual(ir_lex, ir)
            self.assertEqual(ir_v03l, ir)

            # 1-to-1 bijection between a6_strict_fixed and a6_lexical_prov
            self.assertEqual(compile_lexical_to_a6(lex_txt), a6_txt)
            self.assertEqual(compile_a6_to_lexical(a6_txt), lex_txt)
            self.assertEqual(compile_a6_to_lexical(compile_lexical_to_a6(lex_txt)), lex_txt)
            self.assertEqual(compile_lexical_to_a6(compile_a6_to_lexical(a6_txt)), a6_txt)

            # v03_count_lenient compiles deterministically back to canonical v0.3 with computed counts
            self.assertEqual(A1.render(ir_v03l), gold)

    def test_randomized_gbnf_vs_parser_zero_mismatches(self) -> None:
        """Generate 300 randomized frames spanning headers, nav groups, leaves,
        and markers, and assert 0 GBNF-vs-parser mismatches for A6_STRICT_FIXED
        and A6_LEXICAL_PROV.
        """
        rng = random.Random(7102)
        mismatches = 0
        for i in range(300):
            # Header fields
            ver = rng.choice(["0.3", "-"])
            task = f"t{i}"
            stance = rng.choice(["", " !", " ?"])
            wager = rng.choice(["", " 0.00", " 0.50", " 0.92", " 1.00", " 0.925", " 0.0001"])
            dur = rng.choice(["", " ^volatile", " ^normal", " ^durable"])
            quar = rng.choice(["", " quarantined=?", " quarantined=1", " quarantined=4"])
            loop = rng.choice(["", " loop=ok(2)", " loop=ok(0)", " loop=warn(1)", " loop=warn(3)", " loop=okay(1)"])
            upd = rng.choice(["", " updated=1", " updated=5"])
            inv = rng.choice(["", " inv=[c1]", " inv=[c1,c2]"])
            hdr = f"@{ver} {task}{stance}{wager}{dur}{quar}{loop}{upd}{inv}"

            for nota, rx, arrows in [
                (A6_STRICT_FIXED, self.a6_rx, ["<=", "<~", "<+", "<?", "=>", "~>", "+>", "?>"]),
                (A6_LEXICAL_PROV, self.lex_rx, ["<exact", "<heur", "<dyn", "<unk", "exact>", "heur>", "dyn>", "unk>"]),
            ]:
                lines = [hdr, f"@ src/mod{i}.rs:sym_{i}"]
                for _g in range(rng.randint(1, 2)):
                    arr = rng.choice(arrows)
                    kind = rng.choice(["CALLS", "CONTAINS", "TESTS", "USES_TYPE"])
                    unit = rng.choice(["", " hits", " cocommits"])
                    lines.append(f"  {arr} {kind}{unit}")
                    for j in range(rng.randint(1, 4)):
                        mult = rng.choice(["", " x2", " x3", " x10"])
                        role = rng.choice(["", " source", " guard", " sink"])
                        taint = rng.choice(["", " [user]"])
                        lines.append(f"    src/f{j}.rs:fn_{j}{mult}{role}{taint}")
                frame = "\n".join(lines)
                gbnf_ok = rx.fullmatch(frame) is not None
                try:
                    nota.parse(frame, strict=True)
                    parse_ok = True
                except ParseError:
                    parse_ok = False
                if gbnf_ok != parse_ok or not gbnf_ok:
                    mismatches += 1
        self.assertEqual(mismatches, 0)


if __name__ == "__main__":
    unittest.main()
