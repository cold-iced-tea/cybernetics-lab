"""Candidate surface notations for Marain-1 frames (Track A).

A1  v0.3 baseline (the shipped wire, including legacy v0.1/v0.2.1 nav spelling)
A2  silent defaults: same keys, default-valued fields omitted
A3  sigil grammar: one ASCII symbol per epistemic idea; derived counts kept
A4  plain ledger: words, positional closed-set values, silent defaults, derived counts elided
A5  sigil ledger: A3's sigils + A4's elision (the most compact line form)
"""
from notation import F, Opt, Kind, Notation, fields_of, DERIVED

PROV = ["exact", "heuristic", "dynamic", "unknown"]
DIR = ["in", "out"]
ROLE = ["source", "transform", "guard", "sink"]
DUR = ["volatile", "normal", "durable"]
ACT = ["ASSERT", "PETITION"]
UNIT = ["sites", "hits", "cocommits"]
TALLY = ["leyline_hash", "signed_epitaph", "tool_receipt"]
TREMOR = ["mana_near_ceiling", "retry_pressure", "recovered_abstain", "close_inquest_split", "surprisal_variance"]
TREND = ["rising", "cooling", "steady"]
STATE = ["pending", "staged", "committed", "aborted", "rolled_back"]

LEGACY_PROV = {"exact": "=", "heuristic": "~", "dynamic": "+", "unknown": "?"}
LEGACY_DIR = {"in": "<-", "out": "->"}


def role(pre=" role="):
    return Opt(pre, F("role", "enum", enum=ROLE))


def uncapped(f, ctx):
    return f is None or not f["capped"]


def capped(f, ctx):
    return f is None or f["capped"]


# ------------------------------------------------------------------ A1 ----
def a1_kinds():
    prov = F("prov", "enum", enum=PROV)
    dirf = F("dir", "enum", enum=DIR)
    lprov = F("prov", "enum", enum=PROV, spell=LEGACY_PROV)
    ldir = F("dir", "enum", enum=DIR, spell=LEGACY_DIR)
    unit = F("unit", "enum", enum=UNIT)
    g_un = lambda p, d: (p, " ", d, " ", F("kind"), " ", F("n", "uint"), " ", unit, "=", F("units", "uint"))
    g_cap = lambda p, d: (p, " ", d, " ", F("kind"), " total=", F("total", "uint"), " displayed=",
                          F("displayed", "uint"), " omitted=", F("omitted", "uint"), " ", unit, "=",
                          F("units", "uint"), "/", F("d", "uint"))
    scoped = lambda kw: Kind(kw, (f"@{kw} scope=", F("scope"), Opt(" dir=", F("dir", "enum", enum=DIR)),
                                  Opt(" kind=", F("kind"))))
    return {
        "header": Kind("header", (
            "@ok", Opt("/", F("version")), " task=", F("task"), " updated=", F("updated", "uint"),
            " inv=", F("inv", "list"), " quarantined=", F("quarantined", "uintq"), " loop=",
            F("loop_action"), "(", F("loop_n", "uint"), ")", Opt(" act=", F("act", "enum", enum=ACT)),
            Opt(" dur=", F("dur", "enum", enum=DUR)), Opt(" wager=", F("wager", "float")))),
        "sym": Kind("sym", (
            Opt("@sym ", F("primary", "flag")), F("file", "fatom"), Opt(":", F("symbol")), " [", F("kind"),
            " L", F("start", "uint"), "-", F("end", "uint"), "]", Opt(" sig=", F("sig")),
            Opt(" body=", F("body")), Opt(" doc=", F("doc")), Opt(" match=", F("match")),
            Opt(" quarantined=true", F("quarantined", "flag")), Opt(" dur=", F("dur", "enum", enum=DUR)),
            Opt(" conf=", F("conf", "enum", enum=PROV)), Opt(" :: ", F("signature", "line")))),
        "imports": Kind("imports", ("@imports ", F("n", "uint"))),
        "imp": Kind("imp", (F("text", "line"),)),
        "nav": Kind("nav", ("@ ", F("root"))),
        "group": Kind("group", g_un(prov, dirf), g_cap(prov, dirf), g_un(lprov, ldir), g_cap(lprov, ldir),
                      when=[lambda f, c: not c["legacy"] and uncapped(f, c),
                            lambda f, c: not c["legacy"] and capped(f, c),
                            lambda f, c: c["legacy"] and uncapped(f, c),
                            lambda f, c: c["legacy"] and capped(f, c)]),
        "leaf": Kind("leaf", (F("target"), Opt(" x", F("count", "uint", default=1)), role(),
                              Opt(" taint=", F("taint", "list")))),
        "not_found": Kind("not_found", ("@not_found do_not_infer=", F("dni", "bool"), " query=", F("query"))),
        "edit": Kind("edit", ("@edit sym=", F("sym"), " sig=", F("sig"), " body=", F("body"), " kind=",
                              F("kind"), Opt(" new_sig=", F("new_sig")), Opt(" new_body=", F("new_body")))),
        "cutover": Kind("cutover", ("@cutover id=", F("id"), " sym=", F("sym"), " sig=", F("sig"), " body=",
                                    F("body"), " pre=", F("pre"), " post=", F("post"), " state=",
                                    F("state", "enum", enum=STATE))),
        "ego": Kind("ego", ("@ego focus=", F("focus"), " hops=", F("hops", "uint"), " nodes=",
                            F("nodes_n", "uint"), " edges=", F("edges_n", "uint"), " attention=",
                            F("att_n", "uint"), Opt(" omitted_peers=", F("omitted", "uint", default=0)))),
        "node": Kind("node", ("node ", F("id"), " hop=", F("hop", "uint"), role(),
                              Opt(" dur=", F("dur", "enum", enum=DUR)), Opt(" conf=", F("conf", "enum", enum=PROV)))),
        "edge": Kind("edge", ("edge ", F("from"), " -> ", F("to"), " kind=", F("kind"), " prov=",
                              F("prov", "enum", enum=PROV), role(), Opt(" taint=", F("taint", "list")))),
        "cue": Kind("cue", ("current-attention ", F("target"), " prio=", F("prio", "uint"), " code=", F("code"))),
        "slice": Kind("slice", ("@slice id=", F("id"), Opt(" dur=", F("dur", "enum", enum=DUR, default="durable")),
                                Opt(" conf=", F("conf", "enum", enum=PROV, default="exact")), " total=",
                                F("total", "uint"), " displayed=", F("displayed", "uint"), " omitted=",
                                F("omitted", "uint"))),
        "entry": Kind("entry", (F("repo", "fatom"), "::", F("pkg", "fatom"), "::", F("path", "fatom"), ":",
                                F("sym"), " kind=", F("kind"), Opt(" conf=", F("conf", "enum", enum=PROV, default="exact")),
                                role())),
        "err": Kind("err", ("@err act=", F("act", "enum", enum=ACT), " code=", F("code"), Opt(" sym=", F("sym")),
                            " retryable=", F("retryable", "bool"))),
        "aspect": Kind("aspect", ("@aspect sig=", F("sigils", "list"), " taint=", F("taint", "list"), " motif=",
                                  F("motifs", "list"), Opt(" trunc=true", F("trunc", "flag")))),
        "strain": Kind("strain", ("@strain subject=", F("subject"), " score=", F("score", "float"), " trend=",
                                  F("trend", "enum", enum=TREND), " window=", F("window", "uint"), " tremors=",
                                  F("tremors", "uint"), Opt(" top_kind=", F("top_kind", "enum", enum=TREMOR)))),
        "none": scoped("none"), "unknown": scoped("unknown"), "unsearched": scoped("unsearched"),
        "quarantined": Kind("quarantined", ("@quarantined sym=", F("sym"), Opt(" sig=", F("sig")),
                                            Opt(" body=", F("body")))),
        "stale": Kind("stale", ("!stale sym=", F("sym"), Opt(" reason=", F("reason")))),
        "suspended": Kind("suspended", ("!suspended sym=", F("sym"), Opt(" reason=", F("reason")))),
        "tally": Kind("tally", ("@tally id=", F("id"), " kind=", F("kind", "enum", enum=TALLY), " subject=",
                                F("subject"), " digest=", F("digest"), Opt(" tool=", F("tool")),
                                Opt(" run_id=", F("run_id")))),
        "hearsay": Kind("hearsay", ("@hearsay epistemic=hearsay subject=", F("subject"), " claim=", F("claim"),
                                    Opt(" source=", F("source")))),
        "tremor": Kind("tremor", ("@tremor kind=", F("kind", "enum", enum=TREMOR), " subject=", F("subject"),
                                  " value=", F("value", "float"), Opt(" aspect=", F("aspect")),
                                  Opt(" run_id=", F("run_id")), Opt(" model=", F("model")),
                                  Opt(" baseline=", F("baseline", "float")))),
        "foil": Kind("foil", ("@foil id=", F("id"), " sim=", F("sim", "bool"), " target=", F("target"),
                              " kind=", F("kind"), " digest=", F("digest"))),
    }


def schema_from(kinds):
    sch = {}
    for name, k in kinds.items():
        names = set()
        for v in k.variants:
            names |= {f.name for f in fields_of(v)}
        sch[name] = names - DERIVED.get(name, set())
    sch["group"] |= {"total", "units"}
    sch["slice"] |= {"total"}
    sch["src"] = {"text"}
    return sch


SCHEMA = schema_from(a1_kinds())


# ------------------------------------------------------------------ A2 ----
def a2_kinds():
    k = a1_kinds()
    k["header"] = Kind("header", (
        "@ok", Opt("/", F("version")), " task=", F("task"), Opt(" updated=", F("updated", "uint", default=0)),
        Opt(" inv=", F("inv", "list")), Opt(" quarantined=", F("quarantined", "uintq", default=0)),
        Opt(" loop=", F("loop_action", default="ok"), "(", F("loop_n", "uint", default=1), ")"),
        Opt(" act=", F("act", "enum", enum=ACT)), Opt(" dur=", F("dur", "enum", enum=DUR)),
        Opt(" wager=", F("wager", "float"))))
    k["not_found"] = Kind("not_found", ("@not_found", Opt(" do_not_infer=", F("dni", "bool", default=True)),
                                        " query=", F("query")))
    k["err"] = Kind("err", ("@err act=", F("act", "enum", enum=ACT), " code=", F("code"), Opt(" sym=", F("sym")),
                            Opt(" retryable=", F("retryable", "bool", default=False))))
    k["hearsay"] = Kind("hearsay", ("@hearsay subject=", F("subject"), " claim=", F("claim"),
                                    Opt(" source=", F("source"))))
    k["foil"] = Kind("foil", ("@foil id=", F("id"), Opt(" sim=", F("sim", "bool", default=True)), " target=",
                              F("target"), " kind=", F("kind"), " digest=", F("digest")))
    return k


# ----------------------------------------------------- shared A3/A4/A5 ----
STANCE_W = {"ASSERT": "assert", "PETITION": "petition"}
STANCE_S = {"ASSERT": "!", "PETITION": "?"}
CONF_S = {"exact": "=", "heuristic": "~", "dynamic": "+", "unknown": "?"}
DUR_S = {d: "^" + d for d in DUR}
DIR_S = {"in": "<", "out": ">"}
ARROW = {(p, "in"): "<" + s for p, s in CONF_S.items()} | {(p, "out"): s + ">" for p, s in CONF_S.items()}
EARROW = {p: s + ">" for p, s in CONF_S.items()}
RETRY = {True: "retry", False: "final"}
LEAD_TOP = "#>-?_"   # sigil-led top-level lines in A3/A5: unquoted file atoms may not start with these


def ledger_kinds(sigils: bool, counts: bool):
    """A4 (sigils=False, counts=False), A5 (True, False), A3 (True, True)."""
    if sigils:
        stance = F("act", "enum", enum=ACT, spell=STANCE_S)
        dur = lambda name="dur", **kw: F(name, "enum", enum=DUR, spell=DUR_S, **kw)
        conf = lambda **kw: F("conf", "enum", enum=PROV, spell=CONF_S, **kw)
        header_start = ("@", F("version", "ver"), " ", F("task"))
    else:
        stance = F("act", "enum", enum=ACT, spell=STANCE_W)
        dur = lambda name="dur", **kw: F(name, "enum", enum=DUR, **kw)
        conf = lambda **kw: F("conf", "enum", enum=PROV, **kw)
        header_start = ("@ok", Opt("/", F("version")), " ", F("task"))
    rare = (Opt(" quarantined=", F("quarantined", "uintq", default=0)),
            Opt(" loop=", F("loop_action", default="ok"), "(", F("loop_n", "uint", default=1), ")"),
            Opt(" updated=", F("updated", "uint", default=0)), Opt(" inv=", F("inv", "list")))
    taint = Opt(" ", F("taint", "list")) if sigils else Opt(" taint=", F("taint", "list"))
    unit = F("unit", "enum", enum=UNIT)
    k = {}
    k["header"] = Kind("header", header_start + (Opt(" ", stance), Opt(" ", F("wager", "float")),
                                                 Opt(" ", dur())) + rare)
    k["sym"] = Kind("sym", (
        Opt("@sym ", F("primary", "flag")), F("file", "fatom", lead=LEAD_TOP if sigils else ""),
        Opt(":", F("symbol")), " [", F("kind"), " L", F("start", "uint"), "-", F("end", "uint"), "]",
        Opt(" sig=", F("sig")), Opt(" body=", F("body")), Opt(" doc=", F("doc")), Opt(" match=", F("match")),
        Opt(" quarantined", F("quarantined", "flag")), Opt(" ", dur()), Opt(" ", conf()),
        Opt(" :: ", F("signature", "line"))))
    k["imports"] = Kind("imports", ("@imports ", F("n", "uint")) if counts else ("@imports",))
    k["imp"] = Kind("imp", (F("text", "line"),))
    k["nav"] = Kind("nav", ("@ ", F("root")))
    if sigils:
        head = (F("arrow", "enum", enum=list(ARROW.values())), " ", F("kind"))
    else:
        head = (F("prov", "enum", enum=PROV), " ", F("dir", "enum", enum=DIR), " ", F("kind"))
    if counts:
        g_un = head + (" ", F("n", "uint"), " ", unit, "=", F("units", "uint"))
        g_cap = head + (" total=", F("total", "uint"), " displayed=", F("displayed", "uint"), " omitted=",
                        F("omitted", "uint"), " ", unit, "=", F("units", "uint"), "/", F("d", "uint"))
    else:
        g_un = head + (Opt(" ", F("unit", "enum", enum=UNIT, default="sites")),)
        g_cap = head + (" total=", F("total", "uint"), " ", unit, "=", F("units", "uint"))
    k["group"] = Kind("group", g_un, g_cap, when=[uncapped, capped])
    k["leaf"] = Kind("leaf", (F("target"), Opt(" x", F("count", "uint", default=1)),
                              Opt(" ", F("role", "enum", enum=ROLE)), taint))
    k["not_found"] = Kind("not_found", ("@not_found ", F("query"),
                                        Opt(" do_not_infer=", F("dni", "bool", default=True))))
    k["edit"] = Kind("edit", ("@edit ", F("sym"), " ", F("kind"), " sig=", F("sig"), " body=", F("body"),
                              Opt(" new_sig=", F("new_sig")), Opt(" new_body=", F("new_body"))))
    k["cutover"] = Kind("cutover", ("@cutover ", F("id"), " ", F("sym"), " ", F("state", "enum", enum=STATE),
                                    " sig=", F("sig"), " body=", F("body"), " pre=", F("pre"), " post=", F("post")))
    ego_counts = (" nodes=", F("nodes_n", "uint"), " edges=", F("edges_n", "uint"), " attention=",
                  F("att_n", "uint")) if counts else ()
    k["ego"] = Kind("ego", ("@ego ", F("focus"), " hops=", F("hops", "uint")) + ego_counts +
                    (Opt(" omitted=", F("omitted", "uint", default=0)),))
    if sigils:
        k["node"] = Kind("node", ("node ", Opt(conf()), F("id", lead="=~+?"), " ", F("hop", "uint"),
                                  Opt(" ", F("role", "enum", enum=ROLE)), Opt(" ", dur())))
        k["edge"] = Kind("edge", (F("from", reserved=("node", "next")), " ", F("earrow", "enum", enum=list(EARROW.values())),
                                  " ", F("to"), " ", F("kind"), Opt(" ", F("role", "enum", enum=ROLE)), taint))
    else:
        k["node"] = Kind("node", ("node ", F("id"), " hop=", F("hop", "uint"), Opt(" ", F("role", "enum", enum=ROLE)),
                                  Opt(" ", dur()), Opt(" ", conf())))
        k["edge"] = Kind("edge", ("edge ", F("from"), " -> ", F("to"), " ", F("kind"), " ",
                                  F("prov", "enum", enum=PROV), Opt(" ", F("role", "enum", enum=ROLE)), taint))
    k["cue"] = Kind("cue", ("next ", F("target"), " ", F("prio", "uint"), " ", F("code")))
    sl_head = ("@slice ", F("id"), Opt(" ", dur(default="durable")), Opt(" ", conf(default="exact")))
    if counts:
        k["slice"] = Kind("slice", sl_head + (" total=", F("total", "uint"), " displayed=", F("displayed", "uint"),
                                              " omitted=", F("omitted", "uint")))
    else:
        k["slice"] = Kind("slice", sl_head, sl_head + (" total=", F("total", "uint")), when=[uncapped, capped])
    k["entry"] = Kind("entry", (F("repo", "fatom"), "::", F("pkg", "fatom"), "::", F("path", "fatom"), ":",
                                F("sym"), " ", F("kind"), Opt(" ", conf(default="exact")),
                                Opt(" ", F("role", "enum", enum=ROLE))))
    k["err"] = Kind("err", ("@err ", stance, " ", F("code"), " ", F("retryable", "bool", spell=RETRY),
                            Opt(" ", F("sym"))))
    if sigils:
        k["aspect"] = Kind("aspect", ("@aspect ", F("sigils", "list"), " ", F("taint", "list"), " ",
                                      F("motifs", "list"), Opt(" trunc", F("trunc", "flag"))))
    else:
        k["aspect"] = Kind("aspect", ("@aspect sig=", F("sigils", "list"), " taint=", F("taint", "list"),
                                      " motif=", F("motifs", "list"), Opt(" trunc", F("trunc", "flag"))))
    k["strain"] = Kind("strain", ("@strain ", F("subject"), " ", F("score", "float"), " ",
                                  F("trend", "enum", enum=TREND), " window=", F("window", "uint"), " tremors=",
                                  F("tremors", "uint"), Opt(" top=", F("top_kind", "enum", enum=TREMOR))))
    if sigils:
        def absence(sig):
            return Kind("x", (sig + " ", F("scope"), Opt(" ", F("dir", "enum", enum=DIR, spell=DIR_S)),
                              Opt(" ", F("kind", lead="<>"))))
        k["none"], k["unknown"], k["unsearched"] = absence("-"), absence("?"), absence("_")
        k["stale"] = Kind("stale", ("@stale ", F("sym"), Opt(" reason=", F("reason"))))
        k["suspended"] = Kind("suspended", ("@suspended ", F("sym"), Opt(" reason=", F("reason"))))
        k["tally"] = Kind("tally", ("#", F("id"), " ", F("kind", "enum", enum=TALLY), " ", F("subject"), " ",
                                    F("digest"), Opt(" tool=", F("tool")), Opt(" run_id=", F("run_id"))))
        k["hearsay"] = Kind("hearsay", ("> ", F("subject"), " ", F("claim", "qatom"), Opt(" source=", F("source"))))
    else:
        def absence(kw):
            return Kind(kw, (f"@{kw} ", F("scope"), Opt(" ", F("dir", "enum", enum=DIR)),
                             Opt(" ", F("kind", reserved=("in", "out")))))
        k["none"], k["unknown"], k["unsearched"] = absence("none"), absence("unknown"), absence("unsearched")
        k["stale"] = Kind("stale", ("!stale ", F("sym"), Opt(" reason=", F("reason"))))
        k["suspended"] = Kind("suspended", ("!suspended ", F("sym"), Opt(" reason=", F("reason"))))
        k["tally"] = Kind("tally", ("@tally ", F("id"), " ", F("kind", "enum", enum=TALLY), " ", F("subject"), " ",
                                    F("digest"), Opt(" tool=", F("tool")), Opt(" run_id=", F("run_id"))))
        k["hearsay"] = Kind("hearsay", ("@hearsay ", F("subject"), " ", F("claim", "qatom"),
                                        Opt(" source=", F("source"))))
    k["quarantined"] = Kind("quarantined", ("@quarantined ", F("sym"), Opt(" sig=", F("sig")), Opt(" body=", F("body"))))
    k["tremor"] = Kind("tremor", ("@tremor ", F("kind", "enum", enum=TREMOR), " ", F("subject"), " ",
                                  F("value", "float"), Opt(" aspect=", F("aspect")), Opt(" run_id=", F("run_id")),
                                  Opt(" model=", F("model")), Opt(" baseline=", F("baseline", "float"))))
    k["foil"] = Kind("foil", ("@foil ", F("id"), " ", F("kind"), " ", F("target"), " ", F("digest"),
                              Opt(" sim=", F("sim", "bool", default=True))))
    return k


SIGIL_VIRT = {
    "group": (lambda f, c: {"arrow": ARROW[(f["prov"], f["dir"])]},
              lambda f, c: dict(zip(("prov", "dir"), {v: k for k, v in ARROW.items()}[f["arrow"]]))),
    "edge": (lambda f, c: {"earrow": EARROW[f["prov"]]},
             lambda f, c: {"prov": {v: k for k, v in EARROW.items()}[f["earrow"]]}),
}

A1 = Notation("A1-v0.3", a1_kinds(), legacy_nav=True, schema=SCHEMA)
A2 = Notation("A2-silent", a2_kinds(), schema=SCHEMA)
A3 = Notation("A3-sigil", ledger_kinds(sigils=True, counts=True), virt=SIGIL_VIRT, schema=SCHEMA)
A4 = Notation("A4-ledger", ledger_kinds(sigils=False, counts=False), schema=SCHEMA)
A5 = Notation("A5-sigil-ledger", ledger_kinds(sigils=True, counts=False), virt=SIGIL_VIRT, schema=SCHEMA)
ALL = [A1, A2, A3, A4, A5]
