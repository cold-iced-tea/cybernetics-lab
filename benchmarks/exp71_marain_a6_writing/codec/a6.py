"""A6 "sigil ledger with rings": A5 plus one idea borrowed from Track B's BOND.

Inside an @ego map every node line carries a ring label %n (its position), and edges and
attention cues name declared nodes by ring instead of repeating the full symbol path.
An endpoint that is not a declared node is written as a plain atom (atoms may not start
with %, so the two can never be confused).
"""
from notation import F, Opt, Kind, Notation
from candidates import ledger_kinds, SIGIL_VIRT, SCHEMA, ROLE, EARROW, CONF_S
from radical import _ego_pre, _ego_post


def ref(name):
    return Opt("%", F(name + "_ring", "uint")), Opt(F(name + "_atom", lead="%", reserved=("next",)))


def a6_kinds():
    k = ledger_kinds(sigils=True, counts=False)
    conf = F("conf", "enum", enum=list(CONF_S), spell=CONF_S)
    k["node"] = Kind("node", ("%", F("ring", "uint"), " ", Opt(conf), F("id", lead="=~+?"), " ", F("hop", "uint"),
                              Opt(" ", F("role", "enum", enum=ROLE)), Opt(" ", F("dur", "enum", enum=["volatile", "normal", "durable"],
                                                                                   spell={d: "^" + d for d in ["volatile", "normal", "durable"]}))))
    k["edge"] = Kind("edge", (*ref("from"), " ", F("earrow", "enum", enum=list(EARROW.values())), " ", *ref("to"), " ",
                              F("kind"), Opt(" ", F("role", "enum", enum=ROLE)), Opt(" ", F("taint", "list"))))
    k["cue"] = Kind("cue", ("next ", *ref("target"), " ", F("prio", "uint"), " ", F("code")))
    return k


A6 = Notation("A6-sigil-rings", a6_kinds(), virt=SIGIL_VIRT, schema=SCHEMA, hooks={"ego": (_ego_pre, _ego_post)})
