"""Track B radical designs (RADICAL.md), ASCII wire forms, implemented on the same engine.

BLOCK  one radical letter per line, fixed pin order, `~` for every empty optional pin,
       open strings always quoted (RADICAL.md section 6).
BOND   the whole frame on one line: SMILES-style navigation branches, `{TAG key:val}` bags
       for header and markers, components joined by `.` at depth zero (section 4).

RADICAL.md fully specifies the header, navigation, tally and hearsay for both designs, and
the pin lists for every BLOCK radical. Where it names a constructor but not its spelling,
this file fills the gap in the same style; each such choice is marked EXTRAPOLATED.
"""
from notation import F, Opt, Kind, Notation, ParseError
from candidates import PROV, DIR, ROLE, DUR, ACT, UNIT, TALLY, TREMOR, TREND, STATE, SCHEMA

LOOP = ["ok", "warn", "halt", "stop"]
B01 = {True: "1", False: "0"}


def q(n):
    return F(n, "qatom")


def qn(n):
    return F(n, "qatom", nil="~")


def en(n, vals, nil=None, spell=None):
    return F(n, "enum", enum=vals, nil=nil, spell=spell)


# ---------------------------------------------------------------- BLOCK ----
def block_kinds():
    k = {}
    k["header"] = Kind("header", ("H ", F("version", "qatom", nil="~"), " ", q("task"), " ", F("updated", "uint"), " ",
                                  F("inv", "qlist"), " ", F("quarantined", "uintq"), " ", en("loop_action", LOOP), "/",
                                  F("loop_n", "uint"), " ", en("act", ACT, "~"), " ", en("dur", DUR, "~"), " ",
                                  F("wager", "float", nil="~")))
    k["nav"] = Kind("nav", ("N ", q("root")))
    k["group"] = Kind("group", ("E ", en("prov", PROV), " ", en("dir", DIR), " ", q("kind"), " ", en("unit", UNIT), " ",
                                F("total", "uint"), " ", F("units", "uint")))
    k["leaf"] = Kind("leaf", ("L ", q("target"), " ", F("count", "uint"), " ", en("role", ROLE, "~"), " ",
                              F("taint", "qlist", nil="~")))
    k["sym"] = Kind("sym", ("S ", F("primary", "bool", spell=B01), " ", q("file"), " ", qn("symbol"), " ", q("kind"), " ",
                            F("start", "uint"), " ", F("end", "uint"), " ", qn("sig"), " ", qn("body"), " ", qn("doc"), " ",
                            qn("match"), " ", F("quarantined", "bool", spell=B01), " ", en("dur", DUR, "~"), " ",
                            en("conf", PROV, "~"), " ", qn("signature")))
    # EXTRAPOLATED: RADICAL.md gives no radical for import lists or verbatim source.
    k["imports"] = Kind("imports", ("R ", F("n", "uint")))
    k["imp"] = Kind("imp", ("T ", q("text")))
    k["not_found"] = Kind("not_found", ("U ", F("dni", "bool", spell=B01), " ", q("query")))
    k["edit"] = Kind("edit", ("D ", q("sym"), " ", q("sig"), " ", q("body"), " ", q("kind"), " ", qn("new_sig"), " ",
                              qn("new_body")))
    k["cutover"] = Kind("cutover", ("K ", q("id"), " ", q("sym"), " ", q("sig"), " ", q("body"), " ", q("pre"), " ",
                                    q("post"), " ", en("state", STATE)))
    k["ego"] = Kind("ego", ("C ", q("focus"), " ", F("hops", "uint"), " ", F("omitted", "uint")))
    k["node"] = Kind("node", ("I ", q("id"), " ", F("hop", "uint"), " ", en("role", ROLE, "~"), " ", en("dur", DUR, "~"),
                              " ", en("conf", PROV, "~")))
    k["edge"] = Kind("edge", ("J ", q("from"), " ", q("to"), " ", q("kind"), " ", en("prov", PROV), " ",
                              en("role", ROLE, "~"), " ", F("taint", "qlist", nil="~")))
    k["cue"] = Kind("cue", ("Q ", q("target"), " ", F("prio", "uint"), " ", q("code")))
    k["slice"] = Kind("slice", ("W ", q("id"), " ", en("dur", DUR), " ", en("conf", PROV), " ", F("total", "uint")))
    k["entry"] = Kind("entry", ("B ", q("repo"), " ", q("pkg"), " ", q("path"), " ", q("sym"), " ", q("kind"), " ",
                                en("conf", PROV), " ", en("role", ROLE, "~")))
    k["err"] = Kind("err", ("X ", en("act", ACT), " ", q("code"), " ", qn("sym"), " ", F("retryable", "bool", spell=B01)))
    k["aspect"] = Kind("aspect", ("A ", F("sigils", "qlist"), " ", F("taint", "qlist"), " ", F("motifs", "qlist"), " ",
                                  F("trunc", "bool", spell=B01)))
    k["strain"] = Kind("strain", ("Z ", q("subject"), " ", F("score", "float"), " ", en("trend", TREND), " ",
                                  F("window", "uint"), " ", F("tremors", "uint"), " ", en("top_kind", TREMOR, "~")))
    for pitch in ("none", "unknown", "unsearched"):
        k[pitch] = Kind(pitch, (f"G {pitch} ", q("scope"), " ", en("dir", DIR, "~"), " ", qn("kind")))
    k["quarantined"] = Kind("quarantined", ("G quarantined ", q("sym"), " ", qn("sig"), " ", qn("body")))
    k["stale"] = Kind("stale", ("G stale ", q("sym"), " ", qn("reason")))
    k["suspended"] = Kind("suspended", ("G suspended ", q("sym"), " ", qn("reason")))
    k["tally"] = Kind("tally", ("M ", q("id"), " ", en("kind", TALLY), " ", q("subject"), " ", q("digest"), " ",
                                qn("tool"), " ", qn("run_id")))
    k["hearsay"] = Kind("hearsay", ("O ", q("subject"), " ", qn("source"), " ", q("claim")))
    k["tremor"] = Kind("tremor", ("P ", en("kind", TREMOR), " ", q("subject"), " ", F("value", "float"), " ", qn("aspect"),
                                  " ", qn("run_id"), " ", qn("model"), " ", F("baseline", "float", nil="~")))
    k["foil"] = Kind("foil", ("F ", q("id"), " ", F("sim", "bool"), " ", q("target"), " ", q("kind"), " ", q("digest")))
    return k


FLAT = {c: "" for c in ("imports", "src", "imp", "group", "leaf", "cutover", "node", "edge", "cue", "entry")}
BLOCK = Notation("B-BLOCK", block_kinds(), src_kw="V ", schema=SCHEMA, prefix=FLAT, preamble="BLOCK/1")


# ----------------------------------------------------------------- BOND ----
BOND_PROV = {"exact": "-", "heuristic": "~", "dynamic": "+", "unknown": "?"}
BOND_DIR = {"in": "/", "out": "\\"}


def ref(name):
    """A node reference: ring number `%n` for a declared ego node, else a bracketed atom."""
    return Opt("%", F(name + "_ring", "uint")), Opt("[", F(name + "_atom", "qatom"), "]")


def bond_kinds():
    k = {}
    k["header"] = Kind("header", ("{H v:", F("version", "qatom", nil="~"), " task:", q("task"), " upd:", F("updated", "uint"),
                                  " inv:", F("inv", "qlist"), " q:", F("quarantined", "uintq"), " loop:", en("loop_action", LOOP),
                                  "/", F("loop_n", "uint"), " act:", en("act", ACT, "~"), " dur:", en("dur", DUR, "~"),
                                  " w:", F("wager", "float", nil="~"), "}"))
    k["nav"] = Kind("nav", ("[", q("root"), "]"))
    k["group"] = Kind("group", ("(", en("prov", PROV, spell=BOND_PROV), en("dir", DIR, spell=BOND_DIR), q("kind"), "<",
                                F("total", "uint"), ",", F("units", "uint"), ",", en("unit", UNIT), ">"))
    k["leaf"] = Kind("leaf", ("[", q("target"), "]", Opt("<x", F("count", "uint", default=1), ">"),
                              Opt("{", Opt("r:", en("role", ROLE)), Opt(" t:", F("taint", "qlist")), "}")))
    # EXTRAPOLATED below: RADICAL.md names these tags but does not spell their keys.
    k["sym"] = Kind("sym", ("{S p:", F("primary", "bool", spell=B01), " f:", q("file"), " s:", qn("symbol"), " k:", q("kind"),
                            " l:", F("start", "uint"), "-", F("end", "uint"), " sig:", qn("sig"), " body:", qn("body"),
                            " doc:", qn("doc"), " m:", qn("match"), " qu:", F("quarantined", "bool", spell=B01),
                            " dur:", en("dur", DUR, "~"), " conf:", en("conf", PROV, "~"), " txt:", qn("signature")))
    k["imports"] = Kind("imports", ("imp:",))
    k["imp"] = Kind("imp", ("[", q("text"), "]"))
    k["src"] = Kind("src", ("src:", q("text")))
    k["not_found"] = Kind("not_found", ("{NF dni:", F("dni", "bool", spell=B01), " q:", q("query"), "}"))
    k["edit"] = Kind("edit", ("{E sym:[", q("sym"), "] sig:", q("sig"), " body:", q("body"), " k:", q("kind"),
                              " nsig:", qn("new_sig"), " nbody:", qn("new_body")))
    k["cutover"] = Kind("cutover", ("{C id:", q("id"), " sym:[", q("sym"), "] sig:", q("sig"), " body:", q("body"),
                                    " pre:", q("pre"), " post:", q("post"), " st:", en("state", STATE), "}"))
    k["ego"] = Kind("ego", ("{G foc:[", q("focus"), "] hops:", F("hops", "uint"), " om:", F("omitted", "uint")))
    k["node"] = Kind("node", ("[", q("id"), "]%", F("ring", "uint"), "{h:", F("hop", "uint"), " r:", en("role", ROLE, "~"),
                              " d:", en("dur", DUR, "~"), " c:", en("conf", PROV, "~"), "}"))
    k["edge"] = Kind("edge", (*ref("from"), en("prov", PROV, spell=BOND_PROV), *ref("to"), q("kind"), "{r:",
                              en("role", ROLE, "~"), " t:", F("taint", "qlist", nil="~"), "}"))
    k["cue"] = Kind("cue", (">", *ref("target"), "{p:", F("prio", "uint"), " c:", q("code"), "}"))
    k["slice"] = Kind("slice", ("{Z id:", q("id"), " dur:", en("dur", DUR), " conf:", en("conf", PROV), " tot:",
                                F("total", "uint")))
    k["entry"] = Kind("entry", ("[", q("repo"), "::", q("pkg"), "::", q("path"), ":", q("sym"), "]{k:", q("kind"),
                                " c:", en("conf", PROV), " r:", en("role", ROLE, "~"), "}"))
    k["err"] = Kind("err", ("{X act:", en("act", ACT), " code:", q("code"), " sub:", qn("sym"), " retry:",
                            F("retryable", "bool", spell=B01), "}"))
    k["aspect"] = Kind("aspect", ("{A sig:", F("sigils", "qlist"), " t:", F("taint", "qlist"), " m:", F("motifs", "qlist"),
                                  " tr:", F("trunc", "bool", spell=B01), "}"))
    k["strain"] = Kind("strain", ("{R sub:[", q("subject"), "] s:", F("score", "float"), " tr:", en("trend", TREND),
                                  " win:", F("window", "uint"), " n:", F("tremors", "uint"), " top:",
                                  en("top_kind", TREMOR, "~"), "}"))
    for tag, kind in (("0", "none"), ("?", "unknown"), ("U", "unsearched")):
        k[kind] = Kind(kind, ("{" + tag + " sc:[", q("scope"), "] dir:", en("dir", DIR, "~", BOND_DIR), " k:", qn("kind"), "}"))
    k["quarantined"] = Kind("quarantined", ("{Q sym:[", q("sym"), "] sig:", qn("sig"), " body:", qn("body"), "}"))
    k["stale"] = Kind("stale", ("{STL sym:[", q("sym"), "] why:", qn("reason"), "}"))
    k["suspended"] = Kind("suspended", ("{SUS sym:[", q("sym"), "] why:", qn("reason"), "}"))
    # Specified in RADICAL.md 4.1:
    k["tally"] = Kind("tally", ("{T id:", q("id"), " k:", en("kind", TALLY), " sub:[", q("subject"), "] dig:", q("digest"),
                                " tool:", qn("tool"), " run:", qn("run_id"), "}"))
    k["hearsay"] = Kind("hearsay", ("{Y sub:[", q("subject"), "] org:", qn("source"), " claim:", q("claim"), "}"))
    k["tremor"] = Kind("tremor", ("{M k:", en("kind", TREMOR), " sub:[", q("subject"), "] v:", F("value", "float"),
                                  " asp:", qn("aspect"), " run:", qn("run_id"), " mod:", qn("model"), " base:",
                                  F("baseline", "float", nil="~"), "}"))
    k["foil"] = Kind("foil", ("{F id:", q("id"), " sim:", F("sim", "bool"), " tgt:[", q("target"), "] k:", q("kind"),
                              " dig:", q("digest"), "}"))
    return k


def _ego_pre(ego):
    kids = ego.get("c", [])
    ids = [c["f"]["id"] for c in kids if c["k"] == "node"]
    r = 0
    for c in kids:
        f = c["f"]
        if c["k"] == "node":
            r += 1
            f["ring"] = r
        for end in (("from", "to") if c["k"] == "edge" else ("target",) if c["k"] == "cue" else ()):
            if f[end] in ids:
                f[end + "_ring"], f[end + "_atom"] = ids.index(f[end]) + 1, None
            else:
                f[end + "_ring"], f[end + "_atom"] = None, f[end]


def _ego_post(ego):
    kids = ego.get("c", [])
    ids = [c["f"]["id"] for c in kids if c["k"] == "node"]
    for c in kids:
        f = c["f"]
        for end in (("from", "to") if c["k"] == "edge" else ("target",) if c["k"] == "cue" else ()):
            ring, atom = f.get(end + "_ring"), f.get(end + "_atom")
            if (ring is None) == (atom is None):
                raise ParseError("ego reference must be exactly one of %ring or [atom]")
            if ring is not None:
                if not 1 <= ring <= len(ids):
                    raise ParseError("dangling ring number")
                f[end] = ids[ring - 1]
            else:
                f[end] = atom


ALLK = ["nav", "group", "leaf", "sym", "imports", "imp", "src", "not_found", "edit", "cutover", "ego", "node",
        "edge", "cue", "slice", "entry", "err", "aspect", "strain", "none", "unknown", "unsearched", "quarantined",
        "stale", "suspended", "tally", "hearsay", "tremor", "foil"]
BOND = Notation(
    "B-BOND", bond_kinds(), schema=SCHEMA, sep=".", inline=ALLK,
    prefix={"group": "", "leaf": "", "imports": " ", "imp": "", "src": " ", "cutover": " ", "node": " ",
            "edge": " ", "cue": " ", "entry": " "},
    close={"group": ")", "sym": "}", "edit": "}", "ego": "}", "slice": "}"},
    hooks={"ego": (_ego_pre, _ego_post)})

RADICAL = [BLOCK, BOND]
