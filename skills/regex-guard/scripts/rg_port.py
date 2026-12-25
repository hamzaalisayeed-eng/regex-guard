"""What changes when a pattern moves between Python re, JavaScript, PCRE2 and Go regexp (RE2 syntax).

level: error   = rejected by the target
       differs = accepted, but can match different text
       version = the same, but only in recent versions of the target
"""
import rg_parse
from rg_analyze import analyze

# feature -> {target: (level, message, suggestion)}; a missing target means it carries over
E, D, V = "error", "differs", "version"
_NOGO = "Go regexp guarantees linear time and has no %s"
RULES = {
    "named-P": {"js": (E, "(?P<name>...) is not JavaScript syntax", "write (?<name>...)")},
    "named-angle": {"python": (E, "(?<name>...) is not Python re syntax", "write (?P<name>...)"),
                    "go": (V, "(?<name>...) needs Go 1.22 or later", "write (?P<name>...) for older versions")},
    "backref-P": {"js": (E, "(?P=name) is not JavaScript syntax", "write \\k<name>")},
    "backref-k": {"python": (E, "\\k<name> is not Python re syntax", "write (?P=name)")},
    "backref": {"go": (E, _NOGO % "backreferences", "capture both parts and compare them in code"),
                "js": (D, "a reference to a group that has not matched yet matches empty in JavaScript, and fails in Python and PCRE",
                       "make sure the group always takes part in the match")},
    "lookahead": {"go": (E, _NOGO % "lookahead", "match more and check the rest in code")},
    "lookbehind": {"go": (E, _NOGO % "lookbehind", "capture the text before and use the group's position")},
    "lookbehind-alternatives": {"python": (E, "every alternative in a Python lookbehind must have the same length",
                                           "use (?:(?<=a)|(?<=bc))")},
    "lookbehind-variable": {"python": (E, "Python lookbehind needs a fixed length", "capture the text before instead"),
                            "pcre": (E, "PCRE2 lookbehind needs a limited length: each alternative fixed before 10.43, at most 255 characters by default since",
                                     "use \\K, or capture the text before")},
    "atomic": {"js": (E, "JavaScript has no atomic groups", "emulate with (?=(...))\\1, which adds a group"),
               "go": (E, "Go has no atomic groups; it never backtracks, but the match can differ", "use an ordinary group, then test"),
               "python": (V, "atomic groups need Python 3.11 or later", "on older versions emulate with (?=(...))\\1")},
    "possessive": {"js": (E, "JavaScript has no possessive quantifiers", "emulate with (?=(...))\\1, which adds a group"),
                   "go": (E, "Go has no possessive quantifiers", "use an ordinary quantifier, then test"),
                   "python": (V, "possessive quantifiers need Python 3.11 or later", "on older versions emulate with (?=(...))\\1")},
    "conditional": {"js": (E, "JavaScript has no conditional groups", "write both cases as alternatives"),
                    "go": (E, "Go has no conditional groups", "write both cases as alternatives")},
    "comment": {"js": (E, "(?#...) is not supported", "remove it"), "go": (E, "(?#...) is not supported", "remove it")},
    "posix-class": {"python": (D, "[:name:] is read as ordinary characters, not a class", "spell the ranges out"),
                    "js": (D, "[:name:] is read as ordinary characters, not a class", "spell the ranges out")},
    "unicode-property": {"python": (E, "Python re has no \\p{...}", "use the third-party regex module, or explicit ranges"),
                         "js": (D, "\\p{...} needs the u or v flag; without it, it means the letter p", "add the u flag")},
    "unicode-escape": {"go": (E, "Go has no \\uXXXX", "write \\x{XXXX}"), "pcre": (E, "PCRE has no \\uXXXX by default", "write \\x{XXXX}")},
    "hex-brace": {"python": (E, "Python has no \\x{...}", "write \\xHH, \\uXXXX or \\UXXXXXXXX"),
                  "js": (D, "\\x{...} is not a code point in JavaScript", "write \\u{...} with the u flag")},
    "named-character": {t: (E, "\\N{NAME} is Python only", "write the code point") for t in ("js", "go", "pcre")},
    "control-escape": {"python": (E, "Python has no \\cX", "write \\xHH"), "go": (E, "Go has no \\cX", "write \\xHH")},
    "not-word-boundary": {t: (V, "\\B does not match an empty string before Python 3.14, and does elsewhere", "test the empty string separately")
                          for t in ("python", "js", "go", "pcre")},
    "bell": {"js": (D, "\\a means the letter a in JavaScript", "write \\x07")},
    "vertical-tab": {"pcre": (D, "\\v means any vertical whitespace in PCRE, one character elsewhere", "write \\x0B")},
    "backspace": {"go": (E, "[\\b] is not supported", "write \\x08")},
    "anchor-A": {"js": (D, "\\A means the letter A in JavaScript (an error with the u flag)", "write ^ without the m flag")},
    "open-min-brace": {"js": (D, "{,n} is literal text in JavaScript", "write {0,n}"),
                       "go": (D, "{,n} is literal text in Go", "write {0,n}"),
                       "pcre": (D, "{,n} is literal text before PCRE2 10.43", "write {0,n}"),
                       "python": (D, "{,n} means {0,n} in Python, not literal text", "escape the brace")},
    "repeat-over-1000": {"go": (E, "Go rejects repeat counts above 1000", "check the length in code")},
    "flags-global": {"js": (E, "JavaScript has no (?i) prefix", "pass flags to the RegExp, or use (?i:...) where supported"),
                     "python": (D, "Python 3.11+ only accepts (?i) at the very start, where it applies to the whole pattern",
                                "use (?i:...) for a part")},
    "flags-scoped": {"js": (V, "(?i:...) is recent in JavaScript and older runtimes reject it (only i, m and s exist)",
                            "apply flags to the whole pattern")},
    "js-empty-class": {t: (D, "[] and [^] are read differently: the ] becomes part of the class", "write [\\s\\S] for any character")
                       for t in ("python", "go", "pcre")},
    "js-literal-escape": {"python": (E, "JavaScript drops this unknown escape's backslash; Python rejects it", "remove the backslash"),
                          "go": (E, "JavaScript drops this unknown escape's backslash; Go rejects it or gives it a meaning", "remove the backslash"),
                          "pcre": (D, "JavaScript drops this unknown escape's backslash; PCRE gives it a meaning or rejects it", "remove the backslash")},
    "octal": {"js": (D, "octal escapes are legacy syntax, and an error with the u flag", "write \\xHH")},
    "flags-not-first": {},
    "pcre-only": {t: (E, "this escape or group exists only in PCRE", "rewrite it") for t in ("python", "js", "go")},
    "js-v-flag": {t: (E, "v-flag set notation is JavaScript only", "write the set out") for t in ("python", "go", "pcre")},
}


def _dollar(src, dst):
    early = {"python", "pcre"}
    if (src in early) != (dst in early):
        if src in early:
            return D, "$ also matches before a final newline in %s, but only at the very end in %s" % (NAME[src], NAME[dst]), \
                "add \\n? before $ if a trailing newline was accepted on purpose"
        return D, "$ also matches before a final newline in %s, so \"abc\\n\" is accepted" % NAME[dst], \
            "write %s instead of $" % ("\\Z (or use fullmatch)" if dst == "python" else "\\z")
    return None


NAME = {"python": "Python", "js": "JavaScript", "pcre": "PCRE", "go": "Go"}


def _anchor_end(code, src, dst):
    if code == "anchor-Z":
        if dst == "js":
            return D, "\\Z means the letter Z in JavaScript (an error with the u flag)", "write $ without the m flag"
        if dst == "go":
            return E, "Go has no \\Z", "write \\z"
        if {src, dst} == {"python", "pcre"}:
            return (D, "\\Z is the very end in Python, but also matches before a final newline in PCRE",
                    "write \\z in PCRE" if dst == "pcre" else "write (?=\\n?\\Z) in Python to keep PCRE's meaning")
    if code == "anchor-z":
        if dst == "js":
            return D, "\\z means the letter z in JavaScript (an error with the u flag)", "write $ without the m flag"
        if dst == "python":
            return V, "\\z needs Python 3.14 or later", "write \\Z"
    return None


def _unset_refs(tree, parsed):
    """True when a backreference can run before its group has matched (for example in another branch)."""
    hits = [False]

    def guaranteed(n):
        k = n[0]
        if k == "grp":
            return {n[1]} | guaranteed(n[3])
        if k == "cat":
            out = set()
            for x in n[1]:
                out |= guaranteed(x)
            return out
        if k == "alt":
            sets = [guaranteed(x) for x in n[1]]
            return set.intersection(*sets) if sets else set()
        if k == "rep":
            return guaranteed(n[1]) if n[2] >= 1 else set()
        if k == "atomic":
            return guaranteed(n[1])
        return set()

    def scan(n, matched):
        k = n[0]
        if k == "cat":
            cur = set(matched)
            for x in n[1]:
                scan(x, cur)
                cur |= guaranteed(x)
        elif k == "alt":
            for x in n[1]:
                scan(x, set(matched))
        elif k in ("grp", "atomic", "look"):
            scan(n[3] if k == "grp" else n[1] if k == "atomic" else n[3], set(matched))
        elif k == "rep":
            scan(n[1], set(matched))
        elif k == "cond":
            for x in n[2:]:
                scan(x, set(matched))
        elif k == "ref":
            idx = parsed.names.get(n[1], n[1])
            if idx not in matched:
                hits[0] = True
    scan(tree, set())
    return hits[0]


def _shorthand(c, src, dst, ascii_src):
    wide = {"python": not ascii_src}
    if c == "s":
        kind = {"python": "ASCII" if ascii_src else "Unicode", "js": "Unicode", "pcre": "ASCII", "go": "ASCII"}
        if src != dst and kind[src] != kind[dst]:
            return D, "\\s covers %s whitespace in %s and %s whitespace in %s" % (kind[src], NAME[src], kind[dst], NAME[dst]), \
                "list the characters you mean"
        if "go" in (src, dst):
            return D, "\\s does not include the vertical tab (\\x0B) in Go", "write [\\s\\x0B] if it matters"
        return None
    a = "Unicode" if wide.get(src) else "ASCII"
    b = "Unicode" if dst == "python" else "ASCII"
    if src == "python" and dst != "python" and a == "Unicode":
        return D, "\\%s matches Unicode in Python str patterns, but only ASCII in %s by default" % (c, NAME[dst]), \
            "decide which you want; for ASCII use the re.ASCII flag or an explicit class"
    if dst == "python" and a != b:
        return D, "\\%s is ASCII-only in %s, but matches Unicode in Python str patterns" % (c, NAME[src]), \
            "pass re.ASCII, or write an explicit class"
    return None


def check(pattern, src, dst, flags="", is_bytes=False):
    """Returns {"findings": [...], "status": NO DIFFERENCE KNOWN | NEEDS A RECENT VERSION | DIFFERS | REJECTED | UNKNOWN, ...}."""
    res = {"from": src, "to": dst, "pattern": pattern, "findings": [], "status": "UNKNOWN", "reason": None}
    parser = rg_parse._Parser(pattern, src, set(flags), is_bytes)
    try:
        for f in flags:
            if f not in rg_parse.FLAGS[src]:
                raise rg_parse.RegexError("flag %r does not exist in %s" % (f, src))
        parser.run()
    except rg_parse.RegexError as e:
        res.update(status="INVALID", reason="not valid in %s: %s" % (src, e))
        return res
    except (rg_parse.Unsupported, RecursionError) as e:
        res["reason"] = str(e)
    ascii_src = "a" in flags or is_bytes or "a" in parser.flags
    seen = {}

    def add(code, hit, pos, detail=""):
        if hit is None:
            return
        level, message, fix = hit
        if (code, message) in seen:
            seen[(code, message)]["more"] += 1
            return
        f = {"code": "RP-" + code, "level": level, "position": pos, "text": detail or excerpt(pattern, pos),
             "message": message, "fix": fix, "more": 0}
        seen[(code, message)] = f
        res["findings"].append(f)
    capture_in_loop = False
    for code, pos, detail in sorted(parser.features, key=lambda f: f[1]):
        if code == "dollar":
            add(code, _dollar(src, dst), pos)
        elif code in ("anchor-Z", "anchor-z"):
            add(code, _anchor_end(code, src, dst), pos)
        elif code.startswith("shorthand-"):
            add(code, _shorthand(code[-1], src, dst, ascii_src), pos)
        elif code == "word-boundary":
            add(code, _shorthand("b", src, dst, ascii_src), pos)
        elif code in ("dot", "multiline-anchor"):
            if (src == "js") != (dst == "js"):
                what = ". stops at" if code == "dot" else "^ and $ with the m flag work at"
                add(code, (D, "%s \\r, \\u2028 and \\u2029 as well as \\n in JavaScript, only \\n elsewhere" % what,
                           "matters for input with \\r\\n line ends; strip \\r or write [^\\n]"), pos)
        elif code == "octal":
            if dst == "go":
                # Go accepts \0 and two or three octal digits; a single \1 to \9 is a rejected backreference
                digits = 0
                while digits < 3 and pattern[pos + 1 + digits:pos + 2 + digits] in tuple("01234567"):
                    digits += 1
                if pattern[pos + 1:pos + 2] != "0" and digits < 2:
                    add(code, (E, "Go rejects a single-digit \\1 to \\9 as a backreference",
                               "write the character as \\xHH, or use three octal digits"), pos)
            else:
                add(code, RULES["octal"].get(dst), pos)
        elif code == "lookbehind-alternatives" and dst == "python" or code != "lookbehind-alternatives":
            add(code, RULES.get(code, {}).get(dst), pos)
    try:
        tree = rg_parse.parse(pattern, src, flags, is_bytes).tree
        capture_in_loop = any(n[0] == "rep" and n[3] != 1 and any(x[0] == "grp" for x in rg_parse.walk(n[1])) and
                              any(x[0] == "alt" or x[0] == "rep" and x[2] == 0 for x in rg_parse.walk(n[1])) for n in rg_parse.walk(tree))
    except ValueError:
        pass
    if capture_in_loop and (src == "js") != (dst == "js"):
        add("loop-captures", (D, "groups inside a loop are cleared on each pass in JavaScript, and keep their last value elsewhere",
                              "do not rely on such a group after the loop"), 0, "group inside a repeat")
    if src == "js" and dst in ("python", "pcre"):
        try:
            if _unset_refs(rg_parse.parse(pattern, src, flags, is_bytes).tree, rg_parse.parse(pattern, src, flags, is_bytes)):
                add("backref-unset", (D, "a reference to a group that has not matched yet matches empty in JavaScript, "
                                         "and fails in Python and PCRE", "make sure the group always takes part in the match"),
                    0, "a backreference that may be to an unset group")
        except ValueError:
            pass
    flag_rules(src, dst, flags, add)
    if dst == "go" and src != "go":
        res["note"] = "Go does not backtrack, so slow patterns become harmless there"
    elif src == "go":
        r = analyze(pattern, dst, "".join(f for f in flags if f in rg_parse.FLAGS[dst]))
        if r["verdict"] in ("EXPONENTIAL", "POLYNOMIAL"):
            add("backtracking", (D, "linear in Go, but %s backtracking in %s" % (r["verdict"].lower(), NAME[dst]),
                                 "fix it before moving; see analyze"), 0, "whole pattern")
    if res["reason"] is None or any(f["level"] == E for f in res["findings"]):
        levels = {f["level"] for f in res["findings"]}
        res["status"] = "REJECTED" if E in levels else "DIFFERS" if D in levels else "NEEDS A RECENT VERSION" if levels else "NO DIFFERENCE KNOWN"
    # The target's own parser is a second opinion on whether the text is accepted at all
    if not any(f["level"] == E for f in res["findings"]):
        try:
            rg_parse.parse(pattern, dst, "".join(f for f in flags if f in rg_parse.FLAGS[dst]), is_bytes and dst == "python")
        except rg_parse.RegexError as e:
            add("syntax", (E, "not valid in %s: %s" % (NAME[dst], e), "rewrite that part"), 0, "whole pattern")
            res["status"] = "REJECTED"
        except rg_parse.Unsupported:
            pass
    return res


def flag_rules(src, dst, flags, add):
    for f in flags:
        if f in "gyd" and src == "js":
            add("flag-" + f, (D, "flag %s is an option of the call, not the pattern, in %s" % (f, NAME[dst]),
                              {"g": "use findall, sub or the FindAll functions", "y": "use match at a position",
                               "d": "read positions from the match object"}[f]), 0, "flag " + f)
        elif f in "uv" and src == "js":
            add("flag-u", (D, "%s has no such flag; whether it works on characters or code units depends on the string type and options" % NAME[dst],
                           "test with non-ASCII input"), 0, "flag " + f)
        elif f == "x" and dst in ("js", "go"):
            add("flag-x", (E, "%s has no verbose mode" % NAME[dst], "remove the whitespace and comments from the pattern"), 0, "flag x")
        elif f == "L":
            add("flag-L", (E, "locale-dependent matching is Python only", "name the characters you mean"), 0, "flag L")
        elif f == "i" and src != dst and "python" in (src, dst):
            add("flag-i", (D, "case-insensitive matching covers different non-ASCII letters, such as \\u0130, \\u017f and \\u212a",
                           "test non-ASCII input if it matters"), 0, "flag i")


def excerpt(text, pos):
    return text[pos:pos + 12] + ("..." if len(text) > pos + 12 else "")
