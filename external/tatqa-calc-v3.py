#!/usr/bin/env python3
"""Deterministic calculator + scale normalizer for TAT-QA v3, run by Summonr's cmd reagent.

argv:
  --expr=EXPRESSION       (numbers, + - * /, parentheses, unary minus; nothing else)
  --scale=SCALE           (none | thousand | million | billion | percent)
  --question=QUESTION     (question text, used only for deterministic ratio/percent check)
stdin:
  context (table and paragraphs) that numbers and currency scales must be grounded in.

Prints JSON:
  {"value": float, "rounded": float, "scale": str, "scale_note": str,
   "numbers": [...], "ungrounded": [...]}
Exit 2 on malformed expression or arguments.
"""
import ast
import json
import re
import sys
from decimal import Decimal, ROUND_HALF_UP, getcontext

getcontext().prec = 40
CONSTANTS = {Decimal(c) for c in ("1", "2", "3", "4", "12", "100", "1000")}
VALID_SCALES = {"none", "thousand", "million", "billion", "percent"}

SCALE_PATTERNS = {
    "thousand": re.compile(
        r"\bthousand|['\u2018\u2019`]000|\$000|£000|€000|000['\u2018\u2019]?s\b|\(000\)",
        re.I,
    ),
    "million": re.compile(r"\bmillion|\$\s*m\b|£\s*m\b|€\s*m\b|\(m\)", re.I),
    "billion": re.compile(r"\bbillion|\$\s*b\b|£\s*b\b|€\s*b\b|\(b\)", re.I),
}
RATIO_PAT = re.compile(r"\b(ratio|proportion)\b", re.I)
PERCENT_PAT = re.compile(r"\bpercent|%|\bpercentage\b", re.I)
MUL_100_PAT = re.compile(r"\*\s*100(?:\.0+)?\b")


def fail(msg):
    print(json.dumps({"error": msg}))
    sys.exit(2)


def context_numbers(text):
    out = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?|\.\d+", text):
        try:
            out.add(Decimal(m.group(0).replace(",", "")))
        except Exception:
            pass
    return out


def evaluate(node, seen):
    if isinstance(node, ast.Expression):
        return evaluate(node.body, seen)
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        d = Decimal(str(node.value))
        seen.append(d)
        return d
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = evaluate(node.operand, seen)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and isinstance(
        node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
    ):
        a, b = evaluate(node.left, seen), evaluate(node.right, seen)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if b == 0:
            fail("division by zero")
        return a / b
    fail(f"not allowed in an expression: {ast.dump(node)[:80]}")


def resolve_scale(expr, model_scale, question, context):
    if model_scale not in VALID_SCALES:
        fail(f"invalid scale: {model_scale}")
    if model_scale in ("thousand", "million", "billion"):
        if (
            RATIO_PAT.search(question)
            and not PERCENT_PAT.search(question)
            and not MUL_100_PAT.search(expr)
        ):
            return "none", "ratio_dimensionless"
        if not SCALE_PATTERNS[model_scale].search(context):
            return "none", "ungrounded_scale"
    return model_scale, "kept"


def parse_args(argv):
    expr = None
    scale = None
    question = ""
    for arg in argv:
        if arg.startswith("--expr="):
            expr = arg[len("--expr=") :]
        elif arg.startswith("--scale="):
            scale = arg[len("--scale=") :]
        elif arg.startswith("--question="):
            question = arg[len("--question=") :]
        else:
            fail(f"unknown argument: {arg}")
    if expr is None or scale is None:
        fail("usage: tatqa-calc-v3.py --expr=EXPR --scale=SCALE [--question=Q] < context")
    return expr, scale, question


def main():
    raw_expr, model_scale, question = parse_args(sys.argv[1:])
    expr = re.sub(r"[,$%]", "", raw_expr)
    if len(expr) > 500 or not re.fullmatch(r"[0-9.+\-*/() ]+", expr):
        fail("expression may contain only numbers, + - * / and parentheses")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        fail(f"malformed expression: {e.msg}")
    seen = []
    value = evaluate(tree, seen)
    context = sys.stdin.read()
    known = context_numbers(context)
    ungrounded = sorted(
        {str(n) for n in seen if abs(n) not in known and abs(n) not in CONSTANTS}
    )
    rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    final_scale, scale_note = resolve_scale(expr, model_scale, question, context)
    print(
        json.dumps(
            {
                "value": float(value),
                "rounded": float(rounded),
                "scale": final_scale,
                "scale_note": scale_note,
                "numbers": [str(n) for n in seen],
                "ungrounded": ungrounded,
            }
        )
    )


if __name__ == "__main__":
    main()
