"""Declarative notation engine for Marain-1 frames.

A notation is a table of line templates, one per line kind. From that one table
the engine derives three things that therefore cannot drift apart:

  * a renderer   IR -> text
  * a strict parser text -> IR (all parses are enumerated; a line that matches
    zero or more than one template is rejected; the whole frame must re-render
    byte-for-byte, so only the canonical spelling of each frame is accepted)
  * a GBNF grammar for grammar-constrained decoding (see gbnf.py)

The IR is the line-structured content of a Marain v0.3 frame, with derived
fields (counts that the v0.3 wire repeats) stripped. Atom *values* live in the
IR; every notation re-quotes them with marain's own lexical rules, optionally
forcing quotes for extra leading characters, so no notation can ever emit an
unquoted newline, control character, U+2028/9 or delimiter.
"""
from __future__ import annotations

import copy
import re

NOTSET = object()
LENIENT = [False]  # set during Notation.parse(strict=False)

# ---------------------------------------------------------------- atoms ----

_ASCII_BAD = set('"\\[](),')


def _invisible(c: str) -> bool:
    o = ord(c)
    return (
        o in (0x00AD, 0x034F, 0x061C, 0x2800, 0x3164, 0xFEFF, 0xFFA0)
        or 0x115F <= o <= 0x1160
        or 0x180B <= o <= 0x180E
        or 0x200B <= o <= 0x200F
        or 0x2028 <= o <= 0x202E
        or 0x2060 <= o <= 0x206F
        or 0xFE00 <= o <= 0xFE0F
        or 0xFFF9 <= o <= 0xFFFB
        or 0xE0000 <= o <= 0xE007F
        or 0xE0100 <= o <= 0xE01EF
    )


def _is_control(c: str) -> bool:
    o = ord(c)
    return o < 0x20 or 0x7F <= o <= 0x9F


def unq_char(c: str, file: bool = False) -> bool:
    o = ord(c)
    if o < 128:
        if file and c == ":":
            return False
        return 0x21 <= o < 0x7F and c not in _ASCII_BAD
    return not c.isspace() and not _is_control(c) and not _invisible(c)


def safe_unquoted(s: str, file: bool = False, lead: str = "") -> bool:
    if not s or s[0] in "@!" or s[0] in lead:
        return False
    return all(unq_char(c, file) for c in s)


def quote(s: str) -> str:
    out = ['"']
    for c in s:
        if c == '"':
            out.append('\\"')
        elif c == "\\":
            out.append("\\\\")
        elif c == "\n":
            out.append("\\n")
        elif c == "\r":
            out.append("\\r")
        elif c == "\t":
            out.append("\\t")
        elif c == "\x08":
            out.append("\\b")
        elif c == "\x0c":
            out.append("\\f")
        elif _is_control(c) or _invisible(c):
            b = c.encode("utf-16-be")
            for i in range(0, len(b), 2):
                out.append("\\u%04x" % int.from_bytes(b[i:i + 2], "big"))
        else:
            out.append(c)
    out.append('"')
    return "".join(out)


def write_atom(s: str, file: bool = False, lead: str = "") -> str:
    return s if safe_unquoted(s, file, lead) else quote(s)


def write_line_text(s: str) -> str:
    safe = not s.startswith('"') and all(not _is_control(c) and not _invisible(c) for c in s)
    return s if safe else quote(s)


_ESC = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "r": "\r", "t": "\t", "b": "\x08", "f": "\x0c"}


def read_quoted(t: str, i: int):
    """Parse a JSON-style quoted string at t[i] == '"'. Returns (value, end) or None."""
    assert t[i] == '"'
    j, out = i + 1, []
    while j < len(t):
        c = t[j]
        if c == '"':
            return "".join(out), j + 1
        if c == "\\":
            if j + 1 >= len(t):
                return None
            e = t[j + 1]
            if e in _ESC:
                out.append(_ESC[e]); j += 2; continue
            if e == "u":
                h = t[j + 2:j + 6]
                if not re.fullmatch(r"[0-9a-fA-F]{4}", h):
                    return None
                u = int(h, 16); j += 6
                if 0xD800 <= u < 0xDC00:
                    if t[j:j + 2] != "\\u":
                        return None
                    h2 = t[j + 2:j + 6]
                    if not re.fullmatch(r"[0-9a-fA-F]{4}", h2):
                        return None
                    u2 = int(h2, 16); j += 6
                    if not 0xDC00 <= u2 < 0xE000:
                        return None
                    u = 0x10000 + ((u - 0xD800) << 10) + (u2 - 0xDC00)
                elif 0xDC00 <= u < 0xE000:
                    return None
                out.append(chr(u)); continue
            return None
        if _is_control(c) or c in "  ":
            return None
        out.append(c); j += 1
    return None


def read_atom(t: str, i: int, file: bool = False, lead: str = ""):
    if i >= len(t):
        return None
    if t[i] == '"':
        return read_quoted(t, i)
    if t[i] in "@!" or t[i] in lead:
        return None
    j = i
    while j < len(t) and unq_char(t[j], file):
        j += 1
    return (t[i:j], j) if j > i else None


# ------------------------------------------------------------ templates ----

class F:
    """A field slot. typ: atom fatom qatom line uint float bool enum list flag uintq ver."""

    def __init__(self, name, typ="atom", *, enum=None, spell=None, default=NOTSET, lead="", reserved=(), nil=None):
        self.name, self.typ, self.enum, self.default, self.lead = name, typ, enum, default, lead
        self.nil = nil  # explicit empty-place spelling (e.g. "~"): the slot is always written
        self.reserved = tuple(reserved)  # values that must be quoted in this slot (would read as a keyword)
        self.spell = spell or {}
        if typ == "bool" and not self.spell:
            self.spell = {True: "true", False: "false"}

    def absent(self, v) -> bool:
        if self.nil is not None:
            return False
        if self.default is not NOTSET and v == self.default:
            return True
        if self.typ == "flag":
            return v is False
        if self.typ in ("list", "qlist"):
            return v == []
        if self.typ in ("uintq", "ver"):
            return False
        return v is None

    def empty(self):
        if self.default is not NOTSET:
            return self.default
        return {"flag": False, "list": [], "qlist": []}.get(self.typ)


class Opt:
    def __init__(self, *items):
        self.items = items


class Kind:
    def __init__(self, name, *variants, when=None):
        # variants: tuples of items; when: list of predicates (f, ctx) -> bool, same length
        self.name = name
        self.variants = list(variants)
        self.when = when or [None] * len(self.variants)


def fields_of(items):
    for it in items:
        if isinstance(it, F):
            yield it
        elif isinstance(it, Opt):
            yield from fields_of(it.items)


_UINT = re.compile(r"0|[1-9][0-9]*")
_FLOAT = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?|-?inf|NaN")


def _rust_exp(v: float) -> str:
    m, e = repr(v).split("e") if "e" in repr(v) else (repr(v), "0")
    if "e" not in repr(v):
        m, e = f"{v:e}".split("e")
        m = repr(float(m))
    if m.endswith(".0"):
        m = m[:-2]
    return f"{m}e{int(e)}"


def canon_float(text: str) -> str:
    """Python port of marain's format_canonical_float (src/codec/orth.rs)."""
    v = float(text)
    if v != v:
        return "NaN"
    if v in (float("inf"), float("-inf")):
        return "inf" if v > 0 else "-inf"
    if v == 0.0:
        return "0.00"
    if not (1e-4 <= abs(v) < 1e15):
        return _rust_exp(v)
    s4 = f"{v:.4f}"
    if float(s4) == v:
        trimmed = s4.rstrip("0")
        dot = trimmed.find(".")
        if dot >= 0 and len(trimmed) - dot - 1 < 2:
            return f"{v:.2f}"
        return trimmed
    s = repr(v)
    return s if len(s) <= 24 else _rust_exp(v)


def render_field(fd: F, v) -> str:
    t = fd.typ
    if fd.nil is not None and (v is None or (t in ("list", "qlist") and v == [])):
        return fd.nil
    if t == "qlist":
        return "[" + ",".join(quote(x) for x in v) + "]"
    if t in ("atom", "fatom"):
        if v in fd.reserved:
            return quote(v)
        return write_atom(v, t == "fatom", fd.lead)
    if t == "qatom":
        return quote(v)
    if t == "line":
        return write_line_text(v)
    if t == "uint":
        return str(v)
    if t == "float":
        return v
    if t in ("bool", "enum"):
        return fd.spell.get(v, v)
    if t == "list":
        return "[" + ",".join(write_atom(x) for x in v) + "]"
    if t == "flag":
        return ""
    if t == "uintq":
        return "?" if v is None else str(v)
    if t == "ver":
        none_sp = fd.spell.get(None, "-")
        if v is None:
            return none_sp
        return quote(v) if v == none_sp else write_atom(v, False, fd.lead)
    raise ValueError(t)


def match_field(fd: F, t: str, i: int):
    """Yield every (value, end) reading of field fd at t[i:]."""
    ty = fd.typ
    if fd.nil is not None and t.startswith(fd.nil, i):
        yield ([] if ty in ("list", "qlist") else None), i + len(fd.nil)
    if ty == "qlist":
        if t.startswith("[]", i):
            yield [], i + 2
            return
        if i < len(t) and t[i] == "[":
            j, vals = i + 1, []
            while j < len(t) and t[j] == '"':
                r = read_quoted(t, j)
                if not r:
                    return
                vals.append(r[0]); j = r[1]
                if t.startswith(",", j):
                    j += 1; continue
                if t.startswith("]", j):
                    yield vals, j + 1
                return
        return
    if ty in ("atom", "fatom"):
        r = read_atom(t, i, ty == "fatom", fd.lead)
        if r and not (t[i] != '"' and r[0] in fd.reserved):
            yield r
    elif ty == "qatom":
        if i < len(t) and t[i] == '"':
            r = read_quoted(t, i)
            if r:
                yield r
    elif ty == "line":
        if i < len(t) and t[i] == '"':
            r = read_quoted(t, i)
            if r and r[1] == len(t):
                yield r
        elif i < len(t):
            yield t[i:], len(t)
    elif ty == "uint":
        m = _UINT.match(t, i)
        if m:
            yield int(m.group()), m.end()
    elif ty == "float":
        m = _FLOAT.match(t, i)
        if m:
            yield canon_float(m.group()), m.end()
    elif ty in ("bool", "enum"):
        vals = [True, False] if ty == "bool" else fd.enum
        for v in vals:
            s = fd.spell.get(v, v)
            if t.startswith(s, i):
                yield v, i + len(s)
    elif ty == "list":
        if i < len(t) and t[i] == "[":
            j, vals = i + 1, []
            if j < len(t) and t[j] == "]":
                yield [], j + 1
                return
            while True:
                r = read_atom(t, j)
                if not r:
                    return
                vals.append(r[0]); j = r[1]
                if j < len(t) and t[j] == ",":
                    j += 1; continue
                if j < len(t) and t[j] == "]":
                    yield vals, j + 1
                return
    elif ty == "flag":
        yield True, i
    elif ty == "uintq":
        if t.startswith("?", i):
            yield None, i + 1
        else:
            m = _UINT.match(t, i)
            if m:
                yield int(m.group()), m.end()
    elif ty == "ver":
        none_sp = fd.spell.get(None, "-")
        if t.startswith(none_sp, i):
            yield None, i + len(none_sp)
        r = read_atom(t, i, False, fd.lead)
        if r and not (t[i] != '"' and r[0] == none_sp):
            yield r
    else:
        raise ValueError(ty)


def match_items(items, t, i, f):
    if not items:
        yield i, f
        return
    it, rest = items[0], items[1:]
    if isinstance(it, str):
        if t.startswith(it, i):
            yield from match_items(rest, t, i + len(it), f)
    elif isinstance(it, F):
        for v, j in match_field(it, t, i):
            yield from match_items(rest, t, j, {**f, it.name: v})
    elif isinstance(it, Opt):
        fs = list(fields_of(it.items))
        # present: at least one field must be non-absent (else it would not be rendered)
        for j, f2 in match_items(list(it.items), t, i, f):
            if LENIENT[0] or not all(fd.absent(f2[fd.name]) for fd in fs):
                yield from match_items(rest, t, j, f2)
        f3 = dict(f)
        for fd in fs:
            f3[fd.name] = fd.empty()
        yield from match_items(rest, t, i, f3)


def render_items(items, f) -> str:
    out = []
    for it in items:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, F):
            out.append(render_field(it, f[it.name]))
        elif isinstance(it, Opt):
            fs = list(fields_of(it.items))
            if all(fd.absent(f.get(fd.name, fd.empty())) for fd in fs):
                continue
            out.append(render_items(it.items, f))
    return "".join(out)


# ------------------------------------------------------- frame structure ----

BODY_KINDS = ["sym", "nav", "not_found", "edit", "cutover", "ego", "slice", "err", "aspect", "strain"]
MARKER_KINDS = ["none", "unknown", "unsearched", "quarantined", "stale", "suspended",
                "tally", "hearsay", "tremor", "foil"]
CHILDREN = {
    "sym": [("imports", "?"), ("src", "?")],
    "imports": [("imp", "*")],
    "nav": [("group", "*")],
    "group": [("leaf", "*")],
    "edit": [("cutover", "?"), ("src", "?")],
    "ego": [("node", "*"), ("edge", "*"), ("cue", "*")],
    "slice": [("entry", "*")],
}
PREFIX = {"imports": "", "src": "", "imp": "  ", "group": "  ", "leaf": "    ", "cutover": "",
          "node": "  ", "edge": "  ", "cue": "  ", "entry": "  ", "filehdr": "    ", "member": "      "}

# Fields the v0.3 wire repeats but that are computable from the rest of the frame.
DERIVED = {
    "group": {"n", "displayed", "omitted", "d", "capped"},
    "ego": {"nodes_n", "edges_n", "att_n"},
    "slice": {"displayed", "omitted", "capped"},
    "imports": {"n"},
    "src": {"len"},
}


def derive(node):
    k, f, c = node["k"], node["f"], node.get("c", [])
    if k == "group":
        d = sum(max(e["f"].get("count") or 1, 1) for e in c)
        if f.get("total") is None:
            f["total"] = len(c)
        if f["total"] == len(c):
            f["units"] = d
        f.update(n=len(c), displayed=len(c), omitted=f["total"] - len(c), d=d, capped=f["total"] > len(c))
    elif k == "ego":
        f["nodes_n"] = sum(1 for x in c if x["k"] == "node")
        f["edges_n"] = sum(1 for x in c if x["k"] == "edge")
        f["att_n"] = sum(1 for x in c if x["k"] == "cue")
    elif k == "slice":
        if f.get("total") is None:
            f["total"] = len(c)
        f.update(displayed=len(c), omitted=f["total"] - len(c), capped=f["total"] > len(c))
    elif k == "imports":
        f["n"] = len(c)
    elif k == "src":
        f["len"] = len(f["text"].encode("utf-8"))
    for x in c:
        derive(x)


class ParseError(Exception):
    pass


class Notation:
    """A surface notation: kind templates plus layout.

    Layout options: per-kind child prefixes; `inline` kinds render their whole subtree
    on one line, with `close` suffixes; top-level parts are joined by `sep` ("\n" for
    line notations, "." for BOND); an optional `preamble` line; and per-kind `hooks`
    (pre_render(node), post_parse(node)) for cross-line references such as ring numbers.
    """

    def __init__(self, name, kinds, virt=None, legacy_nav=False, src_kw="@src ", schema=None,
                 prefix=None, inline=(), close=None, sep="\n", preamble=None, hooks=None):
        self.name, self.kinds, self.virt = name, kinds, virt or {}
        self.legacy_nav = legacy_nav   # only the v0.3 baseline renders v0.1/v0.2.1 grouped leaves
        self.src_kw = src_kw
        self.schema = schema           # canonical field names per kind (set from the baseline)
        self.prefix = {**PREFIX, **(prefix or {})}
        self.inline = set(inline)
        self.close = close or {}
        self.sep = sep
        self.preamble = preamble
        self.hooks = hooks or {}

    def _verbatim_src(self):
        return "src" not in self.kinds

    # -- rendering
    def _line(self, node, ctx):
        kind = self.kinds[node["k"]]
        f = dict(node["f"])
        if node["k"] in self.virt:
            f.update(self.virt[node["k"]][0](f, ctx))
        for items, w in zip(kind.variants, kind.when):
            if w is None or w(f, ctx):
                return render_items(items, f)
        raise ValueError(f"no variant for {node['k']} in {self.name}")

    def _render_inline(self, node, ctx):
        s = self._line(node, ctx)
        for ch in node.get("c", []):
            s += self.prefix.get(ch["k"], "") + self._render_inline(ch, ctx)
        return s + self.close.get(node["k"], "")

    def _render_node(self, node, ctx, out, top=False):
        k = node["k"]
        pre = "" if top else self.prefix.get(k, "")
        if k == "filehdr_raw":
            out.append(node["line"])
            return
        if node.get("member"):
            pre = PREFIX["member"]
        if k == "src" and self._verbatim_src():
            out.append(f"{pre}{self.src_kw}{node['f']['len']}\n{node['f']['text']}")
            return
        if k in self.inline:
            out.append(pre + self._render_inline(node, ctx))
            return
        out.append(pre + self._line(node, ctx))
        kids = node.get("c", [])
        if k == "group" and self.legacy_nav and ctx["legacy"]:
            kids = group_legacy(kids)
        for ch in kids:
            self._render_node(ch, ctx, out)

    def render(self, ir) -> str:
        ir = copy.deepcopy(ir)
        ctx = {"legacy": ir["header"]["f"].get("version") != "0.3"}
        for n in ir["body"] + ir["markers"]:
            derive(n)
            self._walk(n, 0)
        out = [self._line(ir["header"], ctx)]
        for n in ir["body"] + ir["markers"]:
            self._render_node(n, ctx, out, top=True)
        text = self.sep.join(out)
        return f"{self.preamble}\n{text}" if self.preamble else text

    def _walk(self, node, which):
        h = self.hooks.get(node["k"])
        if h:
            h[which](node)
        for ch in node.get("c", []):
            self._walk(ch, which)

    # -- parsing
    def _match(self, kname, line, ctx):
        """All distinct full-line parses of `line` as kind `kname` (with inline children)."""
        res = []
        for node, end in self._match_inline(kname, line, 0, ctx, with_kids=kname in self.inline):
            if end == len(line) and node not in res:
                res.append(node)
        return res

    def _match_inline(self, kname, t, i, ctx, with_kids=True):
        kind = self.kinds[kname]
        for items, w in zip(kind.variants, kind.when):
            if w is not None and not w(None, ctx):
                continue
            for end, f in match_items(list(items), t, i, {}):
                if kname in self.virt:
                    f = {**f, **self.virt[kname][1](f, ctx)}
                if not with_kids:
                    yield {"k": kname, "f": f}, end
                    continue
                close = self.close.get(kname, "")
                for kids, e2 in self._kids(CHILDREN.get(kname, []), t, end, ctx):
                    if t.startswith(close, e2):
                        node = {"k": kname, "f": f}
                        if kids:
                            node["c"] = kids
                        yield node, e2 + len(close)

    def _kids(self, spec, t, i, ctx):
        if not spec:
            yield [], i
            return
        (ck, mult), rest = spec[0], spec[1:]
        pre = self.prefix.get(ck, "")

        def reps(j, count):
            yield [], j
            if mult == "?" and count == 1:
                return
            if t.startswith(pre, j):
                for node, e in self._match_inline(ck, t, j + len(pre), ctx):
                    if e == j:
                        continue
                    for more, e2 in reps(e, count + 1):
                        yield [node] + more, e2

        for seq, e in reps(i, 0):
            for more, e2 in self._kids(rest, t, e, ctx):
                yield seq + more, e2

    def parse(self, text: str, strict: bool = True):
        """strict: only the canonical spelling is accepted (render(parse(t)) == t).
        lenient: spelling variants (explicit defaults, extra quoting, float form) are accepted,
        but any derived count that is written must still equal the computed one."""
        LENIENT[0] = not strict
        try:
            return self._parse(text, strict)
        finally:
            LENIENT[0] = False

    def _parse(self, text: str, strict: bool):
        orig = text
        if self.preamble:
            if not text.startswith(self.preamble + "\n"):
                raise ParseError("missing preamble")
            text = text[len(self.preamble) + 1:]
        if self.sep != "\n":
            if "\n" in text:
                raise ParseError("raw newline in a single-line notation")
            text = "\n".join(split_depth0(text, self.sep))
        cur = _Cursor(text)
        hl = cur.line()
        if hl is None:
            raise ParseError("empty")
        hs = self._match("header", hl, {})
        if len(hs) != 1:
            raise ParseError(f"header: {len(hs)} parses")
        header = {"k": "header", "f": hs[0]["f"]}
        ctx = {"legacy": header["f"].get("version") != "0.3"}
        body, markers, body_closed = [], [], False
        while not cur.eof():
            line = cur.peek()
            allowed = ([] if body_closed else (["sym"] if body and body[0]["k"] == "sym" else BODY_KINDS if not body else [])) + MARKER_KINDS
            hits = [n for k in allowed for n in self._match(k, line, ctx)]
            if len(hits) != 1:
                raise ParseError(f"line {cur.n}: {len(hits)} parses: {line[:80]!r} {[h['k'] for h in hits]}")
            node = hits[0]
            cur.line()
            if node["k"] not in self.inline:
                self._parse_children(node, cur, ctx)
            if node["k"] in MARKER_KINDS:
                markers.append(node); body_closed = True
            else:
                body.append(node)
                if node["k"] != "sym":
                    body_closed = True
        ir = {"header": header, "body": body, "markers": markers}
        for n in body + markers:
            self._walk(n, 1)
            written = _written_derived(n)
            derive(n)
            for node, vals in written:
                for key, v in vals.items():
                    if node["f"].get(key) != v:
                        raise ParseError(f"{node['k']}.{key}={v} contradicts the frame (computed {node['f'].get(key)})")
        if strict and self.render(ir) != orig:
            raise ParseError("non-canonical spelling (re-render differs)")
        return strip(ir, self.schema)

    def _parse_children(self, node, cur, ctx):
        k = node["k"]
        if k == "src" and self._verbatim_src():
            node["f"]["text"] = cur.verbatim(node["f"]["len"])
            return
        spec = CHILDREN.get(k)
        if not spec:
            return
        kids = []
        if k == "group" and self.legacy_nav and ctx["legacy"]:
            kids = self._parse_legacy_leaves(cur, ctx)
            node["c"] = kids
            return
        for ck, mult in spec:
            while not cur.eof():
                line = cur.peek()
                pre = self.prefix.get(ck, "")
                if not line.startswith(pre) or line[len(pre):len(pre) + 1] == " ":
                    break
                if ck == "src" and self._verbatim_src():
                    m = re.fullmatch(re.escape(self.src_kw) + r"(0|[1-9][0-9]*)", line[len(pre):])
                    hits = [{"k": "src", "f": {"len": int(m.group(1))}}] if m else []
                else:
                    hits = self._match(ck, line[len(pre):], ctx)
                if len(hits) > 1:
                    raise ParseError(f"line {cur.n}: ambiguous {ck}")
                if not hits:
                    break
                cur.line()
                ch = hits[0]
                if ck not in self.inline:
                    self._parse_children(ch, cur, ctx)
                kids.append(ch)
                if mult == "?":
                    break
        node["c"] = kids

    def _parse_legacy_leaves(self, cur, ctx):
        kids = []
        while not cur.eof():
            line = cur.peek()
            if not line.startswith("    ") or line[4:5] == " ":
                break
            nxt = cur.peek(1)
            if nxt is not None and nxt.startswith("      ") and nxt[6:7] != " ":
                r = read_atom(line, 4)
                if not r or r[1] != len(line):
                    raise ParseError("bad legacy file header")
                cur.line()
                while not cur.eof() and cur.peek().startswith("      ") and cur.peek()[6:7] != " ":
                    hits = self._match("leaf", cur.peek()[6:], ctx)
                    if len(hits) != 1:
                        raise ParseError("bad legacy member")
                    cur.line()
                    f = dict(hits[0]["f"]); f["target"] = r[0] + ":" + f["target"]
                    kids.append({"k": "leaf", "f": f})
                continue
            hits = self._match("leaf", line[4:], ctx)
            if len(hits) != 1:
                break
            cur.line()
            kids.append(hits[0])
        return kids


def _written_derived(node):
    out = []
    keys = DERIVED.get(node["k"], set()) - {"capped", "len"}
    if node["k"] == "group" and node["f"].get("total") is None:
        keys = keys | {"units"}
    vals = {k: node["f"][k] for k in keys if node["f"].get(k) is not None}
    if vals:
        out.append((node, vals))
    for c in node.get("c", []):
        out.extend(_written_derived(c))
    return out


def split_depth0(text, sep):
    """Split at `sep` occurring outside quotes and outside ()[]{} nesting."""
    parts, depth, i, start = [], 0, 0, 0
    while i < len(text):
        c = text[i]
        if c == '"':
            r = read_quoted(text, i)
            if not r:
                raise ParseError("bad quoted string")
            i = r[1]; continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                raise ParseError("unbalanced")
        elif c == sep and depth == 0:
            parts.append(text[start:i]); start = i + 1
        i += 1
    if depth != 0:
        raise ParseError("unbalanced")
    parts.append(text[start:])
    return parts


def split_file_scope(target: str):
    b = target
    for i, ch in enumerate(b):
        if ch == ":":
            prev = i > 0 and b[i - 1] == ":"
            nxt = i + 1 < len(b) and b[i + 1] == ":"
            if not prev and not nxt:
                file, member = b[:i], b[i + 1:]
                blank = lambda s: (not s) or all(c.isspace() or _is_control(c) or _invisible(c) for c in s)
                if not blank(file) and not blank(member):
                    return file, member
                return None
    return None


def group_legacy(leaves):
    """v0.1/v0.2.1 file-scoped grouping: contiguous runs (>=2) sharing a file prefix."""
    out, i = [], 0
    while i < len(leaves):
        s = split_file_scope(leaves[i]["f"]["target"])
        if s:
            j = i + 1
            while j < len(leaves) and (split_file_scope(leaves[j]["f"]["target"]) or (None,))[0] == s[0]:
                j += 1
            if j - i >= 2:
                hdr = {"k": "filehdr_raw", "line": "    " + write_atom(s[0])}
                out.append(hdr)
                for e in leaves[i:j]:
                    m = dict(e["f"]); m["target"] = split_file_scope(e["f"]["target"])[1]
                    out.append({"k": "leaf", "f": m, "member": True})
                i = j
                continue
        out.append(leaves[i]); i += 1
    return out


class _Cursor:
    def __init__(self, text):
        self.t, self.i, self.n = text, 0, 1

    def eof(self):
        return self.i >= len(self.t)

    def peek(self, ahead=0):
        i = self.i
        for _ in range(ahead + 1):
            if i > len(self.t):
                return None
            j = self.t.find("\n", i)
            line = self.t[i:] if j < 0 else self.t[i:j]
            nxt = len(self.t) + 1 if j < 0 else j + 1
            if _ == ahead:
                return line
            i = nxt
        return None

    def line(self):
        if self.i > len(self.t):
            return None
        j = self.t.find("\n", self.i)
        if j < 0:
            line, self.i = self.t[self.i:], len(self.t) + 1
        else:
            line, self.i = self.t[self.i:j], j + 1
        self.n += 1
        return line

    def verbatim(self, nbytes):
        b = self.t[self.i:].encode("utf-8")
        if len(b) < nbytes:
            raise ParseError("short @src")
        chunk = b[:nbytes].decode("utf-8")  # raises on split code point
        self.i += len(chunk)
        if self.i < len(self.t):
            if self.t[self.i] != "\n":
                raise ParseError("@src not followed by newline")
            self.i += 1
        else:
            self.i = len(self.t) + 1
        return chunk


def strip(ir, schema):
    """Keep only canonical (non-derived) IR fields so notations compare equal."""
    def s(node):
        k = node["k"]
        keep = schema.get(k) if schema else None
        f = {a: b for a, b in node["f"].items()
             if a not in DERIVED.get(k, ()) and (keep is None or a in keep)}
        if k == "src":
            f = {"text": node["f"]["text"]}
        out = {"k": k, "f": f}
        if node.get("c"):
            out["c"] = [s(x) for x in node["c"]]
        return out
    return {"header": s(ir["header"]), "body": [s(x) for x in ir["body"]], "markers": [s(x) for x in ir["markers"]]}
