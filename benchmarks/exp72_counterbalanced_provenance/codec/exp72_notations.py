"""Exp 72 experimental-only counterbalanced provenance mappings.

EXPERIMENTAL-ONLY NOTICE:
All five provenance mappings defined here (especially reversed_a6, neutral_sym,
and reversed_neutral_sym) are EXPERIMENTAL-ONLY diagnostic probes for Exp 72 and
MUST NEVER enter stable Marain wire specifications.

Frozen header & structural treatment:
- Identical explicit key=value header syntax (from A1 / V03_COUNT_LENIENT) across
  all 5 mappings:
    @ok/0.3 task=<task> updated=<updated> inv=<inv-list> quarantined=<N|?>
    loop=<loop_action>(<loop_n>)[ act=<ASSERT|PETITION>][ dur=<dur>][ wager=<wager>]
- Identical count-lenient uncapped nav group, leaf, ego, symbol, and marker syntax
  across all 5 mappings.
- ONLY the mapped provenance arrow tokens differ across the 5 mappings.
- Every mapping compiles 1-to-1 to the exact same canonical Marain AST (A1).
"""
from __future__ import annotations

from notation import F, Opt, Kind, Notation
from candidates import (
    A1,
    a1_kinds,
    SCHEMA,
    ROLE,
    PROV,
    UNIT,
    DUR,
    uncapped,
    capped,
)

EXPERIMENTAL_ONLY_NOTICE = (
    "ALL FIVE provenance mappings in Exp 72 (conventional_a6, reversed_a6, "
    "neutral_sym, reversed_neutral_sym, lexical) are EXPERIMENTAL-ONLY diagnostic "
    "probes and MUST NEVER enter stable Marain wire specifications."
)

MAPPING_SPECS: dict[str, dict] = {
    "conventional_a6": {
        "name": "Exp72-conventional-a6",
        "grammar_file": "grammars/exp72-conventional-a6.gbnf",
        "experimental_only": True,
        "role": "Baseline A6 sigil mapping from Exp 71b",
        "arrow": {
            ("exact", "in"): "<=",
            ("heuristic", "in"): "<~",
            ("dynamic", "in"): "<+",
            ("unknown", "in"): "<?",
            ("exact", "out"): "=>",
            ("heuristic", "out"): "~>",
            ("dynamic", "out"): "+>",
            ("unknown", "out"): "?>",
        },
        "earrow": {
            "exact": "=>",
            "heuristic": "~>",
            "dynamic": "+>",
            "unknown": "?>",
        },
        "legend": (
            "Provenance arrows: exact = <= (in) / => (out); "
            "heuristic = <~ (in) / ~> (out); "
            "dynamic = <+ (in) / +> (out); "
            "unknown = <? (in) / ?> (out)."
        ),
    },
    "reversed_a6": {
        "name": "Exp72-reversed-a6",
        "grammar_file": "grammars/exp72-reversed-a6.gbnf",
        "experimental_only": True,
        "role": "Reverses sigil-to-meaning mapping to directly measure operator-specific <= vs <~ bias",
        "arrow": {
            ("exact", "in"): "<~",
            ("heuristic", "in"): "<=",
            ("dynamic", "in"): "<+",
            ("unknown", "in"): "<?",
            ("exact", "out"): "~>",
            ("heuristic", "out"): "=>",
            ("dynamic", "out"): "+>",
            ("unknown", "out"): "?>",
        },
        "earrow": {
            "exact": "~>",
            "heuristic": "=>",
            "dynamic": "+>",
            "unknown": "?>",
        },
        "legend": (
            "Provenance arrows: exact = <~ (in) / ~> (out); "
            "heuristic = <= (in) / => (out); "
            "dynamic = <+ (in) / +> (out); "
            "unknown = <? (in) / ?> (out)."
        ),
    },
    "neutral_sym": {
        "name": "Exp72-neutral-sym",
        "grammar_file": "grammars/exp72-neutral-sym.gbnf",
        "experimental_only": True,
        "role": "Arbitrary non-semantic symbol control (order A)",
        "arrow": {
            ("exact", "in"): "<a",
            ("heuristic", "in"): "<b",
            ("dynamic", "in"): "<c",
            ("unknown", "in"): "<d",
            ("exact", "out"): "a>",
            ("heuristic", "out"): "b>",
            ("dynamic", "out"): "c>",
            ("unknown", "out"): "d>",
        },
        "earrow": {
            "exact": "a>",
            "heuristic": "b>",
            "dynamic": "c>",
            "unknown": "d>",
        },
        "legend": (
            "Provenance arrows: exact = <a (in) / a> (out); "
            "heuristic = <b (in) / b> (out); "
            "dynamic = <c (in) / c> (out); "
            "unknown = <d (in) / d> (out)."
        ),
    },
    "reversed_neutral_sym": {
        "name": "Exp72-reversed-neutral-sym",
        "grammar_file": "grammars/exp72-reversed-neutral-sym.gbnf",
        "experimental_only": True,
        "role": "Arbitrary non-semantic symbol control (order B, paired with neutral_sym in DiD interaction)",
        "arrow": {
            ("exact", "in"): "<b",
            ("heuristic", "in"): "<a",
            ("dynamic", "in"): "<c",
            ("unknown", "in"): "<d",
            ("exact", "out"): "b>",
            ("heuristic", "out"): "a>",
            ("dynamic", "out"): "c>",
            ("unknown", "out"): "d>",
        },
        "earrow": {
            "exact": "b>",
            "heuristic": "a>",
            "dynamic": "c>",
            "unknown": "d>",
        },
        "legend": (
            "Provenance arrows: exact = <b (in) / b> (out); "
            "heuristic = <a (in) / a> (out); "
            "dynamic = <c (in) / c> (out); "
            "unknown = <d (in) / d> (out)."
        ),
    },
    "lexical": {
        "name": "Exp72-lexical",
        "grammar_file": "grammars/exp72-lexical.gbnf",
        "experimental_only": True,
        "role": "Transparent lexical provenance tags compiling 1-to-1 to the same canonical AST",
        "arrow": {
            ("exact", "in"): "<exact",
            ("heuristic", "in"): "<heur",
            ("dynamic", "in"): "<dyn",
            ("unknown", "in"): "<unk",
            ("exact", "out"): "exact>",
            ("heuristic", "out"): "heur>",
            ("dynamic", "out"): "dyn>",
            ("unknown", "out"): "unk>",
        },
        "earrow": {
            "exact": "exact>",
            "heuristic": "heur>",
            "dynamic": "dyn>",
            "unknown": "unk>",
        },
        "legend": (
            "Provenance arrows: exact = <exact (in) / exact> (out); "
            "heuristic = <heur (in) / heur> (out); "
            "dynamic = <dyn (in) / dyn> (out); "
            "unknown = <unk (in) / unk> (out)."
        ),
    },
}

MAPPING_ORDER = (
    "conventional_a6",
    "reversed_a6",
    "neutral_sym",
    "reversed_neutral_sym",
    "lexical",
)


def _make_exp72_notation(mapping_id: str) -> Notation:
    spec = MAPPING_SPECS[mapping_id]
    arrow_map = spec["arrow"]
    inv_arrow = {v: k for k, v in arrow_map.items()}
    earrow_map = spec["earrow"]
    inv_earrow = {v: k for k, v in earrow_map.items()}

    # Start from explicit key=value A1 kinds (same explicit header & markers across all 5 mappings)
    # with count-lenient uncapped groups/imports/ego/slice so parser computes derived counts.
    k = a1_kinds()
    unit = F("unit", "enum", enum=UNIT)
    head = (F("arrow", "enum", enum=list(arrow_map.values())), " ", F("kind"))
    g_un = head + (Opt(" ", F("unit", "enum", enum=UNIT, default="sites")),)
    g_cap = head + (" total=", F("total", "uint"), " ", unit, "=", F("units", "uint"))
    k["group"] = Kind("group", g_un, g_cap, when=[uncapped, capped])
    k["edge"] = Kind(
        "edge",
        (
            "edge ",
            F("from"),
            " ",
            F("earrow", "enum", enum=list(earrow_map.values())),
            " ",
            F("to"),
            " kind=",
            F("kind"),
            Opt(" role=", F("role", "enum", enum=ROLE)),
            Opt(" taint=", F("taint", "list")),
        ),
    )
    k["imports"] = Kind("imports", ("@imports",))
    k["ego"] = Kind(
        "ego",
        (
            "@ego focus=",
            F("focus"),
            " hops=",
            F("hops", "uint"),
            Opt(" omitted_peers=", F("omitted", "uint", default=0)),
        ),
    )
    sl_head = (
        "@slice id=",
        F("id"),
        Opt(" dur=", F("dur", "enum", enum=DUR, default="durable")),
        Opt(" conf=", F("conf", "enum", enum=PROV, default="exact")),
    )
    k["slice"] = Kind("slice", sl_head, sl_head + (" total=", F("total", "uint")), when=[uncapped, capped])

    virt = {
        "group": (
            lambda f, c, am=arrow_map: {"arrow": am[(f["prov"], f["dir"])]},
            lambda f, c, ia=inv_arrow: dict(zip(("prov", "dir"), ia[f["arrow"]])),
        ),
        "edge": (
            lambda f, c, em=earrow_map: {"earrow": em[f["prov"]]},
            lambda f, c, ie=inv_earrow: {"prov": ie[f["earrow"]]},
        ),
    }
    return Notation(spec["name"], k, virt=virt, schema=SCHEMA)


EXP72_NOTATIONS: dict[str, Notation] = {
    mid: _make_exp72_notation(mid) for mid in MAPPING_ORDER
}


def compile_between(text: str, src_mapping: str, dst_mapping: str) -> str:
    """Compile surface text 1-to-1 between any two Exp 72 mappings via canonical AST."""
    ir = EXP72_NOTATIONS[src_mapping].parse(text, strict=True)
    return EXP72_NOTATIONS[dst_mapping].render(ir)


def compile_to_canonical_v03(text: str, mapping_id: str) -> str:
    """Compile any Exp 72 mapping surface text 1-to-1 to canonical A1 v0.3 wire text."""
    return A1.render(EXP72_NOTATIONS[mapping_id].parse(text, strict=True))


__all__ = [
    "A1",
    "EXPERIMENTAL_ONLY_NOTICE",
    "MAPPING_ORDER",
    "MAPPING_SPECS",
    "EXP72_NOTATIONS",
    "compile_between",
    "compile_to_canonical_v03",
]
