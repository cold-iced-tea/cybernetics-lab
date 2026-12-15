"""Exp 71b notations:
1. A6_STRICT_FIXED  — A6 sigil rings (<~ vs <=) with fixed GBNF.
2. A6_LEXICAL_PROV  — Identical A6 ring structure with explicit lexical
                      provenance tags (<heur vs <exact) compiling 1-to-1 to
                      the exact same A6 AST.
3. V03_COUNT_LENIENT — v0.3 grammar/parser where header leaf counts are
                       computed by the parser rather than lookahead-counted
                       by the LLM.
"""
from __future__ import annotations

from notation import F, Opt, Kind, Notation
from candidates import (
    A1,
    a1_kinds,
    ledger_kinds,
    SIGIL_VIRT,
    SCHEMA,
    ROLE,
    PROV,
    DIR,
    UNIT,
    DUR,
    uncapped,
    capped,
)
from a6 import A6, a6_kinds, ref
from radical import _ego_pre, _ego_post

# ---------------------------------------------------------------- A6_STRICT_FIXED
A6_STRICT_FIXED = A6

# ---------------------------------------------------------------- A6_LEXICAL_PROV
LEX_ARROW = {
    ("exact", "in"): "<exact",
    ("heuristic", "in"): "<heur",
    ("dynamic", "in"): "<dyn",
    ("unknown", "in"): "<unk",
    ("exact", "out"): "exact>",
    ("heuristic", "out"): "heur>",
    ("dynamic", "out"): "dyn>",
    ("unknown", "out"): "unk>",
}
LEX_EARROW = {
    "exact": "exact>",
    "heuristic": "heur>",
    "dynamic": "dyn>",
    "unknown": "unk>",
}

LEX_VIRT = {
    "group": (
        lambda f, c: {"arrow": LEX_ARROW[(f["prov"], f["dir"])]},
        lambda f, c: dict(zip(("prov", "dir"), {v: k for k, v in LEX_ARROW.items()}[f["arrow"]])),
    ),
    "edge": (
        lambda f, c: {"earrow": LEX_EARROW[f["prov"]]},
        lambda f, c: {"prov": {v: k for k, v in LEX_EARROW.items()}[f["earrow"]]},
    ),
}


def a6_lexical_kinds():
    k = a6_kinds()
    unit = F("unit", "enum", enum=UNIT)
    head = (F("arrow", "enum", enum=list(LEX_ARROW.values())), " ", F("kind"))
    g_un = head + (Opt(" ", F("unit", "enum", enum=UNIT, default="sites")),)
    g_cap = head + (" total=", F("total", "uint"), " ", unit, "=", F("units", "uint"))
    k["group"] = Kind("group", g_un, g_cap, when=[uncapped, capped])
    k["edge"] = Kind(
        "edge",
        (
            *ref("from"),
            " ",
            F("earrow", "enum", enum=list(LEX_EARROW.values())),
            " ",
            *ref("to"),
            " ",
            F("kind"),
            Opt(" ", F("role", "enum", enum=ROLE)),
            Opt(" ", F("taint", "list")),
        ),
    )
    return k


A6_LEXICAL_PROV = Notation(
    "A6-lexical-prov",
    a6_lexical_kinds(),
    virt=LEX_VIRT,
    schema=SCHEMA,
    hooks={"ego": (_ego_pre, _ego_post)},
)


def compile_lexical_to_a6(text: str) -> str:
    """Compile a6_lexical_prov surface text 1-to-1 to canonical A6 surface text via the shared AST."""
    return A6_STRICT_FIXED.render(A6_LEXICAL_PROV.parse(text, strict=True))


def compile_a6_to_lexical(text: str) -> str:
    """Compile A6 surface text 1-to-1 to canonical a6_lexical_prov surface text via the shared AST."""
    return A6_LEXICAL_PROV.render(A6_STRICT_FIXED.parse(text, strict=True))


# ---------------------------------------------------------------- V03_COUNT_LENIENT
def v03_count_lenient_kinds():
    """v0.3 wire syntax where parser-computable header counts are omitted so the
    LLM does not have to lookahead-count leaves, imports, nodes, edges, cues,
    or slice entries before emitting them. All other v0.3 keywords, header
    fields, and leaf syntax are unchanged.
    """
    k = a1_kinds()
    prov = F("prov", "enum", enum=PROV)
    dirf = F("dir", "enum", enum=DIR)
    unit = F("unit", "enum", enum=UNIT)
    # Uncapped group: omit lookahead n and units; optional unit if not default "sites".
    g_un = (prov, " ", dirf, " ", F("kind"), Opt(" ", F("unit", "enum", enum=UNIT, default="sites")))
    # Capped group: keep total and units (not derivable from displayed subset), omit displayed/omitted/d.
    g_cap = (prov, " ", dirf, " ", F("kind"), " total=", F("total", "uint"), " ", unit, "=", F("units", "uint"))
    k["group"] = Kind("group", g_un, g_cap, when=[uncapped, capped])
    k["imports"] = Kind("imports", ("@imports",))
    k["ego"] = Kind(
        "ego",
        ("@ego focus=", F("focus"), " hops=", F("hops", "uint"), Opt(" omitted_peers=", F("omitted", "uint", default=0))),
    )
    sl_head = (
        "@slice id=",
        F("id"),
        Opt(" dur=", F("dur", "enum", enum=DUR, default="durable")),
        Opt(" conf=", F("conf", "enum", enum=PROV, default="exact")),
    )
    k["slice"] = Kind("slice", sl_head, sl_head + (" total=", F("total", "uint")), when=[uncapped, capped])
    return k


V03_COUNT_LENIENT = Notation("A1-v0.3-count-lenient", v03_count_lenient_kinds(), schema=SCHEMA)

ARM_NOTATIONS = {
    "a6_strict_fixed": A6_STRICT_FIXED,
    "a6_lexical_prov": A6_LEXICAL_PROV,
    "v03_count_lenient": V03_COUNT_LENIENT,
}

__all__ = [
    "A1",
    "A6_STRICT_FIXED",
    "A6_LEXICAL_PROV",
    "V03_COUNT_LENIENT",
    "ARM_NOTATIONS",
    "compile_lexical_to_a6",
    "compile_a6_to_lexical",
]
