"""Generate, from a notation's templates, (1) a fixed GBNF grammar for
grammar-constrained decoding and (2) a mechanical syntax card for prompts.

Exp 71b fixes (verified against Notation.parse(strict=True)):
- Forbids redundant `x1` (and `x0`) on leaf counts (`uint-ge2 ::= [2-9] | [1-9] [0-9]+`).
- Forbids emitting default values inside `Opt(...)` clauses (`quarantined=0`,
  `updated=0`, `inv=[]`, `loop=ok(1)`, `unit=sites`, `do_not_infer=true`,
  `omitted=0`, `taint=[]`, `sim=true`, default `dur`/`conf` on slice/entry).
- Enforces canonical float spelling matching `canon_float()` (e.g., `1.00`,
  `0.92`, `0.50`, `0.925`; forbids `1`, `0.5`, `0.920`, `-0.00`).
"""
from notation import F, Opt, NOTSET, CHILDREN, BODY_KINDS, MARKER_KINDS, fields_of

ORDER = BODY_KINDS + MARKER_KINDS


def lit(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _cls(chars):
    return "".join("\\" + c if c in "\\]^-[" else c for c in chars)


class G:
    def __init__(self):
        self.rules = {}

    def add(self, name, body):
        if name not in self.rules:
            self.rules[name] = body
        return name

    def atom(self, file=False, lead=""):
        q = self.add(
            "qstr",
            '"\\"" ( [^"\\\\\\x00-\\x1F\\x7F] | "\\\\" ( ["\\\\/bfnrt] | "u" [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F] ) )* "\\""',
        )
        bad = ' \\t\\n\\r"\\\\\\[\\](),\\x00-\\x1F\\x7F' + (":" if file else "")
        rest = self.add("ach-file" if file else "ach", f"[^{bad}]")
        key = "".join(f"{ord(c):x}" for c in sorted(set(lead)))
        first = self.add(
            f"afirst{'-file' if file else ''}{'-' + key if key else ''}",
            f"[^{bad}@!{_cls(lead)}]",
        )
        return self.add(
            f"atom{'-file' if file else ''}{'-' + key if key else ''}",
            f"{q} | {first} {rest}*",
        )

    def atom_not_ok(self):
        """Any unquoted atom other than literal 'ok', or a quoted string."""
        self.atom()
        bad = ' \\t\\n\\r"\\\\\\[\\](),\\x00-\\x1F\\x7F'
        afirst_no_o = self.add("afirst-no-o", f"[^{bad}@!o]")
        ach_no_k = self.add("ach-no-k", f"[^{bad}k]")
        return self.add(
            "atom-not-ok",
            f'qstr | afirst | {afirst_no_o} ach+ | "o" {ach_no_k} ach* | "ok" ach+',
        )

    def uint(self):
        return self.add("uint", '"0" | [1-9] [0-9]*')

    def uint_ge1(self):
        return self.add("uint-ge1", "[1-9] [0-9]*")

    def uint_ge2(self):
        return self.add("uint-ge2", "[2-9] | [1-9] [0-9]+")

    def uint_ne1(self):
        return self.add("uint-ne1", '"0" | [2-9] | [1-9] [0-9]+')

    def canon_float(self):
        return self.add(
            "float",
            '"0.00" | "-"? "0." ( [0-9] [1-9] | [1-9] "0" | [0-9] [0-9] [1-9] | [0-9] [0-9] [0-9] [1-9] ) | "-"? [1-9] [0-9]* "." ( [0-9] [0-9] | [0-9] [0-9] [0-9]? [1-9] )',
        )

    def field(self, fd: F, *, in_single_opt: bool = False):
        t = fd.typ
        if t in ("atom", "fatom"):
            body = self.atom(t == "fatom", fd.lead)
        elif t == "qatom":
            self.atom()
            body = "qstr"
        elif t == "line":
            self.atom()
            body = self.add("linetext", 'qstr | [^"\\x00-\\x1F\\x7F] [^\\x00-\\x1F\\x7F]*')
        elif t == "uint":
            if in_single_opt and fd.default == 1:
                # Leaf multiplier xN: forbid x0 and x1 (require N >= 2).
                body = self.uint_ge2()
            elif in_single_opt and fd.default == 0:
                body = self.uint_ge1()
            else:
                body = self.uint()
        elif t == "float":
            body = self.canon_float()
        elif t in ("bool", "enum"):
            vals = [True, False] if t == "bool" else list(fd.enum)
            if in_single_opt and fd.default is not NOTSET:
                vals = [v for v in vals if v != fd.default]
            body = "( " + " | ".join(lit(fd.spell.get(v, v)) for v in vals) + " )"
        elif t == "list":
            a = self.atom()
            if in_single_opt:
                body = self.add("alist-nonempty", f'"[" {a} ( "," {a} )* "]"')
            else:
                body = self.add("alist", f'"[" ( {a} ( "," {a} )* )? "]"')
        elif t == "qlist":
            self.atom()
            if in_single_opt:
                body = self.add("qlist-nonempty", '"[" qstr ( "," qstr )* "]"')
            else:
                body = self.add("qlist", '"[" ( qstr ( "," qstr )* )? "]"')
        elif t == "flag":
            return ""
        elif t == "uintq":
            if in_single_opt and fd.default == 0:
                body = self.add("uintq-ne0", '"?" | ' + self.uint_ge1())
            else:
                body = self.add("uintq", '"?" | ' + self.uint())
        elif t == "ver":
            body = "( " + lit(fd.spell.get(None, "-")) + " | " + self.atom(False, fd.lead) + " )"
        else:
            raise ValueError(t)
        if fd.nil is not None:
            body = f"( {lit(fd.nil)} | {body} )"
        return body

    def _opt(self, opt: Opt):
        fs = list(fields_of(opt.items))
        # Special-case multi-field Opt: loop=ACTION(N) with defaults ("ok", 1).
        if (
            len(fs) == 2
            and fs[0].name == "loop_action"
            and fs[0].default == "ok"
            and fs[1].name == "loop_n"
            and fs[1].default == 1
        ):
            u_ne1 = self.uint_ne1()
            u_any = self.uint()
            a_not_ok = self.atom_not_ok()
            return f'( " loop=" ( "ok(" {u_ne1} ")" | {a_not_ok} "(" {u_any} ")" ) )?'
        single = len(fs) == 1
        inner = []
        for it in opt.items:
            if isinstance(it, str):
                inner.append(lit(it))
            elif isinstance(it, F):
                f = self.field(it, in_single_opt=single)
                if f:
                    inner.append(f)
            elif isinstance(it, Opt):
                inner.append(self._opt(it))
        return "( " + " ".join(inner) + " )?"

    def items(self, items):
        out = []
        for it in items:
            if isinstance(it, str):
                out.append(lit(it))
            elif isinstance(it, F):
                f = self.field(it, in_single_opt=False)
                if f:
                    out.append(f)
            elif isinstance(it, Opt):
                out.append(self._opt(it))
        return out


def _variants(nota, kname):
    k = nota.kinds[kname]
    return [v for v, w in zip(k.variants, k.when) if w is None or w(None, {"legacy": False})]


def gbnf(nota, emission=True):
    g = G()
    skip = {"src"} if emission else set()
    inline = nota.inline

    def line_rule(kname):
        alts = [" ".join(g.items(v)) or '""' for v in _variants(nota, kname)]
        return g.add(f"{kname}-line".replace("_", "-"), " | ".join(f"( {a} )" for a in alts))

    def block(kname):
        name = f"{kname}-block".replace("_", "-")
        if name in g.rules:
            return name
        g.rules[name] = None
        parts = [line_rule(kname)]
        for ck, mult in CHILDREN.get(kname, []):
            if ck in skip:
                continue
            pre = nota.prefix.get(ck, "")
            sep = "" if kname in inline else "\\n"
            seq = f'"{sep}{pre}" {block(ck)}' if (sep or pre) else block(ck)
            parts.append(f"( {seq} ){'?' if mult == '?' else '*'}")
        if kname in inline and nota.close.get(kname):
            parts.append(lit(nota.close[kname]))
        g.rules[name] = " ".join(parts)
        return name

    sep = lit(nota.sep)
    header = line_rule("header")
    sym = block("sym")
    others = " | ".join(block(k) for k in BODY_KINDS if k != "sym")
    body = g.add("body", f"{sym} ( {sep} {sym} )* | {others}")
    marker = g.add("marker", " | ".join(block(k) for k in MARKER_KINDS))
    pre = lit(nota.preamble + "\n") + " " if nota.preamble else ""
    g.rules = {"root": f"{pre}{header} ( {sep} {body} )? ( {sep} {marker} )*", **g.rules}
    return "\n".join(f"{k} ::= {v}" for k, v in g.rules.items()) + "\n"


# ---------------------------------------------------------------- cards ----

def _card_items(items):
    out = []
    for it in items:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, F):
            if it.typ == "flag":
                continue
            if it.typ in ("bool", "enum"):
                vals = [True, False] if it.typ == "bool" else it.enum
                s = "|".join(it.spell.get(v, v) for v in vals)
            elif it.typ == "uintq":
                s = "N|?"
            elif it.typ == "ver":
                s = "version"
            elif it.typ in ("list", "qlist"):
                s = it.name + "-list"
            elif it.typ == "qatom":
                s = '"' + it.name + '"'
            else:
                s = it.name
            if it.nil is not None:
                s += "|" + it.nil
            out.append("<" + s + ">")
        elif isinstance(it, Opt):
            out.append("[" + "".join(_card_items(it.items)) + "]")
    return "".join(out)


CHILD_KINDS = {ck for spec in CHILDREN.values() for ck, _ in spec} - {"cutover"}
CARD_KINDS = [
    "header", "sym", "imports", "imp", "nav", "group", "leaf", "not_found",
    "ego", "node", "edge", "cue", "err", "strain", "none", "unknown",
    "unsearched", "quarantined", "stale", "suspended", "tally", "hearsay",
    "tremor", "foil",
]


def card(nota):
    lines = []
    for k in CARD_KINDS:
        for v in _variants(nota, k):
            pre = nota.prefix.get(k, "") if k in CHILD_KINDS else ""
            shown = pre.replace(" ", "\u00b7") if pre else ""
            lines.append(f"{k:12} {shown}{_card_items(v)}")
    if nota.sep != "\n":
        lay = (
            f"Layout: the whole frame is ONE line. Components (header, body, each marker) are joined by "
            f"'{nota.sep}'. Child items follow their parent on the same line"
            + (", then the closing " + ", ".join(f"'{c}' after {k}" for k, c in nota.close.items() if c) if nota.close else "")
            + "."
        )
    else:
        lay = (
            "Layout: one item per line. Header first, then the body, then markers. A middle dot (\u00b7) above "
            "stands for one space of indentation."
        )
    if nota.preamble:
        lay += f" The first line is exactly {nota.preamble}."
    lay += (
        " [...] is optional (omit it entirely when the value is absent or default); <a|b> means one of; "
        "<x-list> is a [..] list; quote any value containing spaces or punctuation with \"...\" (JSON escapes)."
    )
    return lay + "\n" + "\n".join(lines)
