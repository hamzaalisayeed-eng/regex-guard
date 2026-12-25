"""Regular expression parser for the Python, JavaScript, PCRE and Go dialects.

Produces a small tuple-based tree, plus the list of dialect-specific features used.
Anything not understood raises Unsupported, so callers report UNKNOWN instead of guessing.

Tree nodes
  ('set', ranges)                      one character
  ('cat', [nodes])  ('alt', [nodes])
  ('rep', node, min, max|None, mode)   mode: greedy | lazy | possessive
  ('grp', index, name, node)
  ('atomic', node)
  ('look', ahead, negated, node)
  ('ref', index)  ('cond', index, yes, no)
  ('at', kind, ranges)                 bos eos eol mbol meol wordb nwordb
"""
import sys
import unicodedata

MAX = 0x10FFFF
MAX_PATTERN = 50000
MAX_DEPTH = 120
DIALECTS = ("python", "js", "pcre", "go")
# Before Python 3.14, \B did not match an empty string. Tests may patch this constant to model another version.
NWORDB_EMPTY = sys.version_info >= (3, 14)


class RegexError(ValueError):
    """The pattern is not valid in the dialect."""


class Unsupported(ValueError):
    """The pattern may be valid, but this tool does not model it."""


# ---- character sets: sorted, non-overlapping tuples of (low, high) ----

def norm(ranges):
    out = []
    for lo, hi in sorted(ranges):
        if out and lo <= out[-1][1] + 1:
            if hi > out[-1][1]:
                out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    return tuple(out)


def invert(ranges):
    out, at = [], 0
    for lo, hi in ranges:
        if lo > at:
            out.append((at, lo - 1))
        at = hi + 1
    if at <= MAX:
        out.append((at, MAX))
    return tuple(out)


def has(ranges, code):
    lo, hi = 0, len(ranges)
    while lo < hi:
        mid = (lo + hi) // 2
        if ranges[mid][1] < code:
            lo = mid + 1
        else:
            hi = mid
    return lo < len(ranges) and ranges[lo][0] <= code


def chars(text):
    return norm((ord(c), ord(c)) for c in text)


ANY = ((0, MAX),)
A_DIGIT = ((48, 57),)
A_WORD = norm([(48, 57), (65, 90), (95, 95), (97, 122)])
A_SPACE = chars(" \t\n\r\f\v")
NL = chars("\n")
JS_NL = chars("\n\r\u2028\u2029")
JS_SPACE = chars(" \t\n\r\f\v\u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(map(chr, range(0x2000, 0x200b))))
H_SPACE = chars(" \t\u00a0\u1680\u180e\u202f\u205f\u3000" + "".join(map(chr, range(0x2000, 0x200b))))
V_SPACE = chars("\n\v\f\r\x85\u2028\u2029")
POSIX = {
    "alnum": ((48, 57), (65, 90), (97, 122)), "alpha": ((65, 90), (97, 122)), "ascii": ((0, 127),),
    "blank": chars(" \t"), "cntrl": ((0, 31), (127, 127)), "digit": A_DIGIT, "graph": ((33, 126),),
    "lower": ((97, 122),), "print": ((32, 126),), "punct": ((33, 47), (58, 64), (91, 96), (123, 126)),
    "space": A_SPACE, "upper": ((65, 90),), "word": A_WORD, "xdigit": ((48, 57), (65, 70), (97, 102)),
}
_cache = {}


def _scan(name, test):
    if name not in _cache:
        out, start = [], None
        for code in range(MAX + 1):
            if test(chr(code)):
                if start is None:
                    start = code
            elif start is not None:
                out.append((start, code - 1))
                start = None
        if start is not None:
            out.append((start, MAX))
        _cache[name] = tuple(out)
    return _cache[name]


def u_word():
    return _scan("w", lambda c: c == "_" or c.isalnum())


def u_digit():
    return _scan("d", str.isdecimal)


def u_space():
    return _scan("s", str.isspace)


CATEGORY = {
    "letter": "L", "lowercase_letter": "Ll", "uppercase_letter": "Lu", "titlecase_letter": "Lt",
    "modifier_letter": "Lm", "other_letter": "Lo", "mark": "M", "nonspacing_mark": "Mn", "number": "N",
    "decimal_number": "Nd", "letter_number": "Nl", "other_number": "No", "punctuation": "P", "symbol": "S",
    "separator": "Z", "space_separator": "Zs", "other": "C", "control": "Cc", "format": "Cf",
}
_CODES = {"C", "Cc", "Cf", "Cn", "Co", "Cs", "L", "Ll", "Lm", "Lo", "Lt", "Lu", "M", "Mc", "Me", "Mn", "N", "Nd", "Nl",
          "No", "P", "Pc", "Pd", "Pe", "Pf", "Pi", "Po", "Ps", "S", "Sc", "Sk", "Sm", "So", "Z", "Zl", "Zp", "Zs"}


def category(name):
    key = name.split("=", 1)[1] if name.split("=", 1)[0] in ("gc", "General_Category") and "=" in name else name
    key = CATEGORY.get(key.lower(), key)
    if key == "Any":
        return ANY
    if key == "ASCII":
        return ((0, 127),)
    if key not in _CODES:
        raise Unsupported("Unicode property %r is not modelled (only general categories are)" % name)
    return _scan("p" + key, lambda c: unicodedata.category(c).startswith(key))


def fold(ranges):
    """Add simple case variants. Large non-ASCII ranges are left alone."""
    extra = []
    for lo, hi in ranges:
        a, b = max(lo, 65), min(hi, 90)
        if a <= b:
            extra.append((a + 32, b + 32))
        a, b = max(lo, 97), min(hi, 122)
        if a <= b:
            extra.append((a - 32, b - 32))
        if hi > 127 and hi - lo < 2000:
            for code in range(max(lo, 128), hi + 1):
                for v in (chr(code).lower(), chr(code).upper()):
                    if len(v) == 1:
                        extra.append((ord(v), ord(v)))
    return norm(list(ranges) + extra) if extra else ranges


# ---- parser ----

class Parsed:
    def __init__(self, tree, groups, names, features, flags, dialect):
        # The Python running this is the one that is timed, so follow its version.
        self.empty_nwordb = dialect != "python" or NWORDB_EMPTY
        self.tree, self.groups, self.names = tree, groups, names
        self.features, self.flags, self.dialect = features, flags, dialect


FLAGS = {"python": "aiLmsux", "js": "dgimsuvy", "pcre": "imsxnUuJ", "go": "imsU"}


def parse(pattern, dialect="python", flags="", is_bytes=False):
    if dialect not in DIALECTS:
        raise ValueError("unknown dialect: " + dialect)
    if len(pattern) > MAX_PATTERN:
        raise Unsupported("pattern is longer than %d characters" % MAX_PATTERN)
    for f in flags:
        if f not in FLAGS[dialect]:
            raise RegexError("flag %r does not exist in %s" % (f, dialect))
    return _Parser(pattern, dialect, set(flags), is_bytes).run()


class _Parser:
    def __init__(self, text, dialect, flags, is_bytes):
        self.t, self.d, self.flags, self.bytes = text, dialect, set(flags), is_bytes
        self.i, self.depth, self.groups, self.names, self.features = 0, 0, 0, {}, []
        self.open, self.refs, self.widths = set(), [], {}
        self.u = dialect == "js" and ("u" in flags or "v" in flags)
        if "v" in flags:
            self.feat("js-v-flag", 0)
        # In JavaScript without the u flag, \k is only a reference when the pattern has a named group
        self.has_names = "(?<" in text and any(
            text[k + 3:k + 4] not in ("=", "!") for k in range(len(text)) if text.startswith("(?<", k))
        self.total_groups = _count_groups(text) if dialect == "js" else None

    def feat(self, code, pos, detail=""):
        self.features.append((code, pos, detail))

    def err(self, msg, pos=None):
        raise RegexError("%s at position %d" % (msg, self.i if pos is None else pos))

    def peek(self, n=1):
        return self.t[self.i:self.i + n]

    def run(self):
        tree = self.alt()
        if self.i < len(self.t):
            self.err("unbalanced parenthesis")
        for idx, pos in self.refs:
            if isinstance(idx, str):
                if idx not in self.names:
                    self.err("unknown group name %r" % idx, pos)
            elif idx > self.groups:
                self.err("invalid group reference %d" % idx, pos)
        return Parsed(tree, self.groups, self.names, self.features, "".join(sorted(self.flags)), self.d)

    def alt(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise Unsupported("groups nested deeper than %d" % MAX_DEPTH)
        saved = set(self.flags)
        items = [self.cat()]
        while self.peek() == "|":
            self.i += 1
            items.append(self.cat())
        self.depth -= 1
        # inline flags last until the end of the enclosing group; at top level they are global
        if self.depth:
            self.flags = saved
        return items[0] if len(items) == 1 else ("alt", items)

    def cat(self):
        out = []
        while self.i < len(self.t):
            c = self.t[self.i]
            if c in "|)":
                break
            if "x" in self.flags:
                if c in " \t\n\r\f\v":
                    self.i += 1
                    continue
                if c == "#":
                    end = self.t.find("\n", self.i)
                    self.i = len(self.t) if end < 0 else end + 1
                    continue
            node = self.atom()
            if node is None:
                continue
            out.append(self.quant(node))
        return out[0] if len(out) == 1 else ("cat", out)

    def braces(self):
        """Read {n}, {n,}, {n,m} (and {,m} where supported). None means a literal brace."""
        end = self.t.find("}", self.i)
        if end < 0:
            return None
        body = self.t[self.i + 1:end]
        lo, comma, hi = body.partition(",")
        ok = lambda s: s.isascii() and s.isdigit()
        if not comma:
            if not ok(lo):
                return None
            hi = lo
        elif not lo:
            if not ok(hi):
                return None if self.d != "python" or body != "," else self._done(end, 0, None, "open-min")
            if self.d in ("js", "go"):
                self.feat("open-min-brace", self.i)
                return None
            return self._done(end, 0, int(hi), "open-min")
        elif not ok(lo) or (hi and not ok(hi)):
            return None
        a, b = int(lo), int(hi) if hi else None
        if b is not None and b < a:
            self.err("minimum repeat is greater than maximum")
        if max(a, b or 0) > 1000:
            self.feat("repeat-over-1000", self.i)
            if self.d == "go":
                self.err("repeat count over 1000")
        return self._done(end, a, b, None)

    def _done(self, end, a, b, feat):
        if feat:
            self.feat("open-min-brace", self.i)
        self.i = end + 1
        return a, b

    def quant(self, node):
        while True:
            if "x" in self.flags:  # whitespace may separate an atom from its quantifier
                while self.peek() and self.peek() in " \t\n\r\f\v":
                    self.i += 1
            c, pos = self.peek(), self.i
            if c in ("*", "+", "?") and c:
                lo, hi = {"*": (0, None), "+": (1, None), "?": (0, 1)}[c]
                self.i += 1
            elif c == "{":
                got = self.braces()
                if got is None:
                    if self.u:
                        self.err("incomplete quantifier")
                    return node
                lo, hi = got
            else:
                return node
            if node[0] == "at" or (node[0] == "look" and (self.d != "js" or self.u or not node[1])):
                if self.d == "js" or node[0] == "at" and self.d == "python":
                    self.err("nothing to repeat", pos)
            mode = "greedy"
            if self.peek() == "?":
                self.i += 1
                mode = "lazy"
            elif self.peek() == "+" and self.d in ("python", "pcre"):
                self.i += 1
                mode = "possessive"
                self.feat("possessive", pos)
            if "U" in self.flags and mode != "possessive":
                mode = "lazy" if mode == "greedy" else "greedy"
            node = ("rep", node, lo, hi, mode)
            if self.d == "go" and (lo >= 2 or hi is not None and hi >= 2) and not _go_repeat_ok(node):
                self.err("invalid repeat count", pos)
            if self.peek() and self.peek() in "*+?":
                self.err("multiple repeat")
            if self.peek() == "{":
                save = self.i, len(self.features)
                if self.braces() is not None:
                    self.err("multiple repeat", save[0])
                self.i = save[0]
                del self.features[save[1]:]
            return node

    def lit(self, code):
        r = ((code, code),)
        return ("set", fold(r) if "i" in self.flags else r)

    def atom(self):
        c, pos = self.t[self.i], self.i
        self.i += 1
        js = self.d == "js"
        if c == "(":
            return self.group(pos)
        if c == "[":
            return ("set", self.cls(pos))
        if c == "\\":
            return self.escape(pos)
        if c == ".":
            self.feat("dot", pos)
            if "s" in self.flags:
                return ("set", ANY)
            return ("set", invert(JS_NL if js else NL))
        if c == "^":
            if "m" in self.flags:
                self.feat("multiline-anchor", pos)
                return ("at", "mbol", JS_NL if js else NL)
            return ("at", "bos", ())
        if c == "$":
            if "m" in self.flags:
                self.feat("multiline-anchor", pos)
                return ("at", "meol", JS_NL if js else NL)
            self.feat("dollar", pos)
            return ("at", "eos", ()) if self.d in ("js", "go") else ("at", "eol", NL)
        if c in "*+?":
            self.err("nothing to repeat", pos)
        if c == "{":
            self.i = pos
            got = self.braces()
            if got is not None and self.d != "pcre":
                self.err("nothing to repeat", pos)
            if self.u:
                self.err("lone quantifier bracket", pos)
            self.i = pos + 1
        if c in "]}" and self.u:
            self.err("lone quantifier bracket", pos)
        return self.lit(ord(c))

    def group(self, pos):
        kind, idx, name = "cap", None, None
        if self.peek() == "*" and self.d == "pcre":
            raise Unsupported("PCRE verbs such as (*SKIP) are not modelled")
        if self.peek() != "?":
            if "n" in self.flags:
                kind = "non"
            return self.finish(pos, kind, name)
        self.i += 1
        c = self.peek()
        self.i += 1
        py, js, pcre, go = (self.d == x for x in ("python", "js", "pcre", "go"))
        if c == ":":
            return self.finish(pos, "non", None)
        if c in ("=", "!"):
            if go:
                self.feat("lookahead", pos)
                self.err("lookahead is not supported by Go", pos)
            self.feat("lookahead", pos)
            return self.finish(pos, "la" + c, None)
        if c == "<" and self.peek() in ("=", "!") and self.peek():
            c = self.peek()
            self.i += 1
            self.feat("lookbehind", pos)
            if go:
                self.err("lookbehind is not supported by Go", pos)
            node = self.finish(pos, "lb" + c, None)
            lo, hi = width(node[3], self)
            if lo != hi:
                self.feat("lookbehind-variable", pos)
                if py:
                    self.err("look-behind requires fixed-width pattern", pos)
            if len(node[3]) == 2 and node[3][0] == "alt" and len({width(n, self) for n in node[3][1]}) > 1:
                self.feat("lookbehind-alternatives", pos)
            return node
        if c == "<" or c == "'" or (c == "P" and self.peek() == "<"):
            if c == "P":
                if js:
                    self.err("(?P<name>) is not JavaScript syntax", pos)
                self.i += 1
                self.feat("named-P", pos)
            elif py or (c == "'" and not pcre):
                self.err("unknown extension", pos)
            else:
                self.feat("named-angle", pos)
            name = self.name("'" if c == "'" else ">")
            if name in self.names:
                if js:
                    raise Unsupported("duplicate group names are not modelled")
                self.err("redefinition of group name %r" % name, pos)
            return self.finish(pos, "cap", name)
        if c == "P" and self.peek() == "=" and not js:
            self.i += 1
            self.feat("backref-P", pos)
            return self.named_ref(self.name(")"), pos)
        if c == "#":
            if js or go:
                self.err("comments are not supported here", pos)
            self.feat("comment", pos)
            end = self.t.find(")", self.i)
            if end < 0:
                self.err("missing ), unterminated comment", pos)
            self.i = end + 1
            return None
        if c == ">":
            if js or go:
                self.err("atomic groups are not supported here", pos)
            self.feat("atomic", pos)
            return self.finish(pos, "atomic", None)
        if c == "(" and not js and not go:
            self.feat("conditional", pos)
            ref = self.name(")")
            idx = int(ref) if ref.isdigit() else ref
            if not ref.isdigit() and pcre and not ref.strip("<>'").isidentifier():
                raise Unsupported("this kind of conditional group is not modelled")
            self.refs.append((idx, pos))
            node = self.alt()
            self.close(pos)
            parts = node[1] if node[0] == "alt" else [node]
            if len(parts) > 2:
                self.err("conditional group with more than two branches", pos)
            return ("cond", idx, parts[0], parts[1] if len(parts) > 1 else ("cat", []))
        self.i -= 1
        return self.inline_flags(pos)

    def inline_flags(self, pos):
        on, off, neg, start = set(), set(), False, self.i
        while self.peek() and self.peek() not in ":)":
            c = self.peek()
            self.i += 1
            if c == "-" and not neg:
                neg = True
            elif c in {"python": "aiLmsux", "js": "ims", "pcre": "imsxnUJ", "go": "imsU"}[self.d]:
                (off if neg else on).add(c)
            elif self.d == "pcre" and (c in "R&P|+C^" or c.isdigit()):
                self.feat("pcre-only", pos, "(?" + c)
                raise Unsupported("PCRE construct (?%s...) is not modelled" % c)
            else:
                self.err("unknown extension ?" + self.t[start:self.i], pos)
        if not self.peek():
            self.err("missing )", pos)
        if self.peek() == ")":
            if self.d == "js":
                self.err("inline flags need a group in JavaScript, as in (?i:...)", pos)
            self.i += 1
            self.feat("flags-global", pos, "".join(sorted(on)))
            if self.d == "python":
                if off or self.depth > 1 or self.t[:pos].strip() and not self._only_flags_before(pos):
                    self.feat("flags-not-first", pos)
                    self.err("global flags not at the start of the expression", pos)
                if "x" in on and "x" not in self.flags:  # verbose applies to the whole pattern
                    self.flags |= on
            self.flags = (self.flags | on) - off
            return None
        self.i += 1
        self.feat("flags-scoped", pos, "".join(sorted(on | off)))
        saved = set(self.flags)
        self.flags = (self.flags | on) - off
        node = self.finish(pos, "non", None)
        self.flags = saved
        return node

    def _only_flags_before(self, pos):
        rest, k = self.t[:pos], 0
        while rest.startswith("(?", k) and ")" in rest[k:]:
            k = rest.index(")", k) + 1
        return k == len(rest)

    def close(self, pos):
        if self.peek() != ")":
            self.err("missing ), unterminated subpattern", pos)
        self.i += 1

    def finish(self, pos, kind, name):
        idx = None
        if kind == "cap":
            self.groups += 1
            idx = self.groups
            self.open.add(idx)
            if name is not None:
                self.names[name] = idx
        node = self.alt()
        self.close(pos)
        self.open.discard(idx)
        if kind == "cap":
            self.widths[idx] = width(node, self)
            return ("grp", idx, name, node)
        if kind == "atomic":
            return ("atomic", node)
        if kind in ("la=", "la!", "lb=", "lb!"):
            return ("look", kind[1] == "a", kind[2] == "!", node)
        # A one-item wrapper keeps (?:^)* from looking like ^*
        return ("cat", [node]) if node[0] in ("at", "look") else node

    def name(self, end):
        stop = self.t.find(end, self.i)
        if stop < 0:
            self.err("missing %s, unterminated name" % end)
        name = self.t[self.i:stop]
        self.i = stop + 1
        if not name or not (name.isdigit() or name.strip("<>'").replace("$", "_").isidentifier()):
            self.err("bad group name %r" % name)
        return name

    def named_ref(self, name, pos):
        self.refs.append((name, pos))
        if self.d == "python" and name in self.names and self.names[name] in self.open:
            self.err("cannot refer to an open group", pos)
        self.feat("backref", pos)
        return ("ref", name)

    def cls(self, pos):
        neg = self.peek() == "^"
        if neg:
            self.i += 1
        js, items, first = self.d == "js", [], True
        if "v" in self.flags:
            raise Unsupported("the JavaScript v flag (set notation) is not modelled")
        while True:
            c = self.peek()
            if not c:
                self.err("unterminated character set", pos)
            if c == "]" and (not first or js):
                if first:
                    self.feat("js-empty-class", pos)
                self.i += 1
                break
            first = False
            lo = self.cls_item()
            if not isinstance(lo, int) and self.peek() == "-" and self.t[self.i + 1:self.i + 2] not in ("]", "") and (
                    self.d == "python" or self.u):
                self.err("bad character range")
            if isinstance(lo, int) and self.peek() == "-" and self.t[self.i + 1:self.i + 2] not in ("]", ""):
                self.i += 1
                at = self.i
                hi = self.cls_item()
                if not isinstance(hi, int):
                    if js and not self.u or self.d == "pcre":
                        items += [(lo, lo), (45, 45)] + list(hi)
                        continue
                    self.err("bad character range", at)
                if hi < lo:
                    self.err("bad character range", at)
                items.append((lo, hi))
            else:
                items += [(lo, lo)] if isinstance(lo, int) else list(lo)
        r = norm(items)
        if "i" in self.flags:
            r = fold(r)
        return invert(r) if neg else r

    def cls_item(self):
        pos, c = self.i, self.peek()
        if c == "[" and self.t[pos + 1:pos + 2] == ":" and ":]" in self.t[pos + 2:]:
            name = self.t[pos + 2:self.t.index(":]", pos + 2)]
            if name.lstrip("^") in POSIX:
                self.feat("posix-class", pos)
                if self.d in ("pcre", "go"):
                    self.i = pos + len(name) + 4
                    r = POSIX[name.lstrip("^")]
                    return invert(r) if name[0] == "^" else r
        self.i += 1
        if c != "\\":
            return ord(c)
        node = self.escape(pos, True)
        if isinstance(node, int):
            return node
        return node

    def number(self, digits, base, pos):
        try:
            if not digits or not all(c in "0123456789abcdefABCDEF" for c in digits):
                raise ValueError
            v = int(digits, base)
        except ValueError:
            self.err("bad escape", pos)
        if v > MAX:
            self.err("bad escape, code point out of range", pos)
        return v

    def escape(self, pos, cls=False):
        """After a backslash. Returns a node, or inside a class an int or a set of ranges."""
        if self.i >= len(self.t):
            self.err("trailing backslash", pos)
        c = self.t[self.i]
        self.i += 1
        d, py, js, pcre, go = self.d, self.d == "python", self.d == "js", self.d == "pcre", self.d == "go"
        ascii_only = not py or self.bytes or "a" in self.flags

        def one(code):
            return code if cls else self.lit(code)

        def many(ranges):
            return ranges if cls else ("set", ranges)
        if c in "dDwWsS":
            self.feat("shorthand-" + c.lower(), pos)
            low = c.lower()
            if low == "s":
                r = JS_SPACE if js else chars(" \t\n\r\f") if go else A_SPACE if ascii_only else u_space()
            else:
                r = {"d": A_DIGIT, "w": A_WORD}[low] if ascii_only else (u_digit() if low == "d" else u_word())
            return many(invert(r) if c.isupper() else r)
        if c in "bB" and not cls:
            self.feat("word-boundary", pos)
            if c == "B":
                self.feat("not-word-boundary", pos)
            return ("at", "wordb" if c == "b" else "nwordb", A_WORD if ascii_only else u_word())
        if c == "b":
            self.feat("backspace", pos)
            if go:
                self.err("bad escape \\b in a character class", pos)
            return 8
        if c in "AZz" and not cls and not js:
            self.feat("anchor-" + c, pos)
            if c == "A":
                return ("at", "bos", ())
            if c == "z" or py:
                return ("at", "eos", ())
            if go:
                self.err("\\Z is not supported by Go", pos)
            return ("at", "eol", NL)
        if c in "AZz" and js and not self.u and not cls:
            self.feat("js-literal-escape", pos, c)
        simple = {"n": 10, "t": 9, "r": 13, "f": 12}
        if c in simple:
            return one(simple[c])
        if c == "v":
            self.feat("vertical-tab", pos)
            return many(V_SPACE) if pcre else one(11)
        if c == "a" and not js:
            self.feat("bell", pos)
            return one(7)
        if pcre and c == "e":
            self.feat("pcre-only", pos, "\\e")
            return one(27)
        if c == "x":
            if self.peek() == "{" and (pcre or go):
                self.i += 1
                end = self.t.find("}", self.i)
                if end < 0:
                    self.err("bad escape", pos)
                v = self.number(self.t[self.i:end], 16, pos)
                self.i = end + 1
                self.feat("hex-brace", pos)
                return one(v)
            h = self.peek(2)
            if len(h) == 2 and all(x in "0123456789abcdefABCDEF" for x in h):
                self.i += 2
                return one(int(h, 16))
            if js and not self.u:
                return one(ord("x"))
            self.err("incomplete escape \\x", pos)
        if c in "uU" and (js and c == "u" or py and not self.bytes):
            self.feat("unicode-escape", pos)
            if js and self.u and self.peek() == "{":
                end = self.t.find("}", self.i)
                v = self.number(self.t[self.i + 1:end], 16, pos)
                self.i = end + 1
                return one(v)
            n = 4 if c == "u" else 8
            h = self.peek(n)
            if len(h) == n and all(x in "0123456789abcdefABCDEF" for x in h):
                self.i += n
                v = self.number(h, 16, pos)
                if self.u and 0xD800 <= v < 0xDC00 and self.peek(2) == "\\u":
                    try:
                        low = int(self.t[self.i + 2:self.i + 6], 16)
                    except ValueError:
                        low = 0
                    if 0xDC00 <= low < 0xE000:
                        self.i += 6
                        v = 0x10000 + ((v - 0xD800) << 10) + (low - 0xDC00)
                return one(v)
            if js and not self.u:
                return one(ord("u"))
            self.err("incomplete escape", pos)
        if c == "N" and py and self.peek() == "{":
            end = self.t.find("}", self.i)
            try:
                v = ord(unicodedata.lookup(self.t[self.i + 1:end]))
            except KeyError:
                self.err("undefined character name", pos)
            self.i = end + 1
            self.feat("named-character", pos)
            return one(v)
        if c in "pP" and (pcre or go or self.u):
            if self.peek() == "{":
                end = self.t.find("}", self.i)
                name = self.t[self.i + 1:end]
                self.i = end + 1
            else:
                name = self.peek()
                self.i += 1
            self.feat("unicode-property", pos, name)
            neg = (c == "P") != name.startswith("^")
            r = category(name.lstrip("^"))
            return many(invert(r) if neg else r)
        if c in "pP" and js:
            self.feat("js-literal-escape", pos, c)
        if c == "c" and (js or pcre):
            h = self.peek()
            if h.isascii() and h.isalpha():
                self.i += 1
                self.feat("control-escape", pos)
                return one(ord(h.upper()) ^ 64)
            if js and not self.u:
                self.i -= 1  # Annex B: a literal backslash, then the c
                return one(92)
            self.err("bad escape \\c", pos)
        if c == "k" and not cls and (pcre or js and (self.u or self.has_names)):
            close = {"<": ">", "'": "'", "{": "}"}.get(self.peek())
            if close is None or js and self.peek() != "<":
                self.err("bad named reference", pos)
            self.i += 1
            self.feat("backref-k", pos)
            return self.named_ref(self.name(close), pos)
        if c.isdigit():
            return self.digit_escape(c, pos, cls, one)
        if pcre and c in "hHV" or pcre and c in "RKGXCQELUlugN":
            self.feat("pcre-only", pos, "\\" + c)
            if c in "hH":
                return many(H_SPACE if c == "h" else invert(H_SPACE))
            if c == "V":
                return many(invert(V_SPACE))
            if c == "N" and not cls and self.peek() != "{":
                return ("set", invert(NL))
            if c == "R" and not cls:
                return ("atomic", ("alt", [("cat", [self.lit(13), self.lit(10)]), ("set", V_SPACE)]))
            raise Unsupported("PCRE escape \\%s is not modelled" % c)
        if go and c in "QC":
            raise Unsupported("Go escape \\%s is not modelled" % c)
        if c.isascii() and c.isalpha():
            if js and not self.u:
                if c not in "AZzpP":
                    self.feat("js-literal-escape", pos, c)
                return one(ord(c))
            self.err("bad escape \\" + c, pos)
        if self.u and c not in "^$\\.*+?()[]{}|/" and not (cls and c == "-"):
            self.err("invalid escape with the u flag", pos)
        return one(ord(c))

    def digit_escape(self, c, pos, cls, one):
        js, go = self.d == "js", self.d == "go"
        run = c
        while self.i < len(self.t) and self.t[self.i] in "0123456789" and len(run) < 3:
            run += self.t[self.i]
            self.i += 1
        octal = ""
        for x in run:
            if x not in "01234567":
                break
            octal += x

        def use_octal(digits):
            self.i = pos + 1 + len(digits)
            self.feat("octal", pos)
            v = int(digits, 8)
            if v > 0o377 and self.d == "python":
                self.err("octal escape outside of range 0-0o377", pos)
            return one(v)
        if js and self.u and (cls and run != "0" or run[0] == "0" and len(run) > 1):
            self.err("invalid decimal escape", pos)
        if c == "0":
            if js and int(octal, 8) > 0o377:
                octal = octal[:2]
            return use_octal(octal)
        if cls:
            if octal and (self.d != "python" or len(octal) == 3):
                return use_octal(octal if int(octal, 8) <= 0o377 or self.d == "python" else octal[:2])
            if js:
                self.i = pos + 2
                return one(ord(c))
            self.err("bad escape \\" + c, pos)
        if go:
            # Go accepts \0 and two or three octal digits; a single \1 to \9 is a rejected backreference
            if len(octal) >= 2:
                return use_octal(octal)
            if c in "1234567":
                self.err("backreferences are not supported by Go", pos)
            self.err("bad escape \\" + c, pos)
        if self.d == "python":
            if len(octal) == 3:
                return use_octal(octal)
            run = run[:2]
        self.i = pos + 1 + len(run)
        n = int(run)
        if js and not self.u and n > self.total_groups:
            if octal:
                return use_octal(octal if int(octal, 8) <= 0o377 else octal[:2])
            self.i = pos + 2
            return one(ord(c))
        if self.d == "pcre" and n > 9 and octal and n > _count_groups(self.t):
            return use_octal(octal)
        if self.d == "python" and (n > self.groups or n in self.open):
            self.err("invalid group reference %d" % n, pos)
        self.refs.append((n, pos))
        self.feat("backref", pos)
        return ("ref", n)


def _go_kids(node):
    k = node[0]
    if k in ("cat", "alt"):
        return node[1]
    if k in ("rep", "atomic"):
        return [node[1]]
    if k == "grp":
        return [node[3]]
    if k == "look":
        return [node[3]]
    if k == "cond":
        return list(node[2:])
    return []


def _go_repeat_ok(node, n=1000):
    """Go regexp rejects counted repeats whose nested counts multiply past 1000 (see regexp/syntax repeatIsValid)."""
    if node[0] == "rep":
        m = node[3]
        if m == 0:
            return True
        if m is None:
            m = node[2]
        if m > n:
            return False
        if m > 0:
            n //= m
    return all(_go_repeat_ok(x, n) for x in _go_kids(node))


def _count_groups(text):
    n, i, in_class = 0, 0, False
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 1
        elif in_class:
            in_class = c != "]"
        elif c == "[":
            in_class = True
        elif c == "(" and (text[i + 1:i + 2] != "?" or text[i + 2:i + 3] == "<" and text[i + 3:i + 4] not in ("=", "!")):
            n += 1
        i += 1
    return n


def width(node, owner=None):
    """(min, max) length in characters; max None when unbounded or unknown."""
    k = node[0]
    if k == "set":
        return 1, 1
    if k in ("at", "look"):
        return 0, 0
    if k == "cat":
        ws = [width(n, owner) for n in node[1]]
        return sum(w[0] for w in ws), None if any(w[1] is None for w in ws) else sum(w[1] for w in ws)
    if k in ("alt", "cond"):
        ws = [width(n, owner) for n in (node[1] if k == "alt" else node[2:])]
        return min(w[0] for w in ws), None if any(w[1] is None for w in ws) else max(w[1] for w in ws)
    if k == "rep":
        lo, hi = width(node[1], owner)
        return lo * node[2], (0 if hi == 0 else None if hi is None or node[3] is None else hi * node[3])
    if k == "grp":
        return width(node[3], owner)
    if k == "atomic":
        return width(node[1], owner)
    if owner is not None:  # reference
        return owner.widths.get(owner.names.get(node[1], node[1]), (0, None))
    return 0, None


def walk(node):
    yield node
    k = node[0]
    kids = node[1] if k in ("cat", "alt") else [node[1]] if k in ("rep", "atomic") else [node[3]] if k in ("grp", "look") \
        else node[2:] if k == "cond" else []
    for n in kids:
        for x in walk(n):
            yield x
