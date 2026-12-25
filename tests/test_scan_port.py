import re
import sys
import unittest
import warnings

from helper import Case, node, needs_node
import rg_port
import rg_scan

TSX = r"""#!/usr/bin/env node
import React from 'react';
type A<T> = { [K in keyof T]?: T[K] };
const id = <T,>(x: T) => x;
const ok = (a: number, b: number) => a / b / 2;
function f(): string { return /ret\/urn[/]x/gi.source }
if (x) /after-if/.test(y);
const obj = { a: 1 } / 2 / 3;
const g = a++ / 2; const h = b / c;
const el = <div className="it's" onClick={() => /in-attr/.test(s)}>Don't / stop {items.map(i => <b key={i}>{i.replace(/child/g, '')} it's</b>)} // not a comment</div>;
const t = `a ${ x / y / z } ${ /in-tpl/u.test(`n ${1}`) } /no/`;
const r1 = new RegExp("^\\d+" + '$', "m"), r2 = new RegExp(`x${id}`), r3 = new RegExp(String.raw`\bq\b`);
const S = "abc\\s+"; const r4 = RegExp(S, 'i');
label: { /in-block/.exec(z) }
const v = x as number / 3; let y2 = arr[0] / 4 / 5; const n = this / 2;
switch (q) { case /case/.test(q): break; default: { /dflt/ } }
class C { static re = /field/y; get() { return 1 } }
const frag = <>a / b's {/* c'omment */} <Foo.Bar x={1} /> </>;
/* /not-this/ */ // nor /this/
const u = new RegExp(/from-literal/, "g");
"""
PY = r'''
import re
import re as r2
from re import compile as c, I, search
PART = r"\d+"
WORD = re.compile(r"\w+" PLACE)
A = re.compile("^" + PART + "$", re.I | re.M)
B = c(b"\x00+", I)
twice = "a"
twice = "b"
def go(x, name):
    A.fullmatch(x)
    re.sub(r"\s+$", "", x)
    r2.split(rf"{PART},", x)
    re.match(name, x)
    re.search(twice, x)
    search("s" "plit", x, flags=re.X)
    re.compile("m").match(x)
    x.match("not a regex")
    re.search("p", x, x.flags)
'''.replace(" PLACE", "")


class Scan(Case):
    def test_typescript_with_jsx(self):
        found, dynamic, lost = rg_scan.scan_js(TSX, "a.tsx")
        self.assertIsNone(lost)
        self.assertEqual([(f["line"], f["pattern"], f["flags"], f["mode"]) for f in found], [
            (6, r"ret\/urn[/]x", "gi", "search"), (7, "after-if", "", "search"), (10, "in-attr", "", "search"),
            (10, "child", "g", "search"), (11, "in-tpl", "u", "search"), (12, r"^\d+$", "m", "search"), (12, r"\bq\b", "", "search"),
            (13, r"abc\s+", "i", "search"), (14, "in-block", "", "search"), (16, "case", "", "search"), (16, "dflt", "", "search"),
            (17, "field", "y", "match"), (20, "from-literal", "g", "search")])
        self.assertEqual([d["line"] for d in dynamic], [12])

    def test_losing_track_is_reported(self):
        for bad in ("const a = /x/;\nconst s = 'oops;\n", "a = /x/; b = `never closed", "f(/x/", "/* /x/ "):
            self.assertIsNotNone(rg_scan.scan_js(bad, "a.js")[2], bad)

    def test_python(self):
        found, dynamic = rg_scan.scan_python(PY, "a.py")
        self.assertEqual([(f["pattern"], f["flags"], f["mode"], f["bytes"]) for f in found], [
            (r"\w+", "", "search", False), (r"^\d+$", "im", "fullmatch", False), ("\0+", "i", "search", True),
            (r"\s+$", "", "search", False), (r"\d+,", "", "search", False), ("split", "x", "search", False), ("m", "", "match", False)])
        self.assertEqual(sorted(d["reason"] for d in dynamic), ["flags are not a constant"] + ["pattern is built at run time"] * 2)

    def test_project(self):
        self.write("app/a.py", "import re\nre.search(r'^(a+)+$', x)\nre.search(r'^(b+)+$', x)  # regex-guard: ignore, trusted input\n")
        self.write("app/b.js", "const x = /^(\\w+\\s?)*$/;\nnew RegExp(user)\n")
        self.write("app/node_modules/dep/c.js", "/(a+)+$/")
        self.write("app/broken.py", "import re\ndef (")
        self.write("app/main.go", "package main")
        self.write("app/lib.min.js", "/(a+)+$/")
        r = self.js("scan", "app", code=1)
        self.assertEqual([(f["file"], f["line"], f["code"]) for f in r["findings"]], [("app/a.py", 2, "RG101"), ("app/b.js", 1, "RG101")])
        self.assertEqual((len(r["skipped"]), len(r["problems"]), r["ignored"]), (1, 1, 1))
        self.assertEqual(r["counts"], {"python_files": 2, "js_files": 1, "minified_skipped": 1, "unsupported_source_files": {".go": 1}})
        self.assertEqual(r["skipped_folders"], {"node_modules": 1})
        text = self.cli("scan", "app", code=1)
        for part in ("Not checked: 1 calls", "Not fully read: app/broken.py", "1 .go", "Findings: 2 high",
                     "Skipped 1 folder(s) not searched: node_modules"):
            self.assertIn(part, text)
        r2 = self.js("scan", "app", "--include-vendored", code=1)
        self.assertIn("app/node_modules/dep/c.js", [f["file"] for f in r2["findings"]])
        self.assertEqual(r2["skipped_folders"], {})

    def test_python_star_import_and_aliases(self):
        found, dynamic = rg_scan.scan_python(
            "from re import *\nA = compile(r'^(a+)+$')\nB = match(r'x', y)\ndef match(a, b):\n    return a\n"
            "def f(q):\n    return fullmatch(q, 'z')\n", "a.py")
        self.assertEqual([(f["line"], f["pattern"], f["call"]) for f in found], [(2, "^(a+)+$", "re.compile")])
        self.assertEqual([(d["line"], d["call"], d["reason"]) for d in dynamic], [(7, "re.fullmatch", "pattern is built at run time")])
        self.write("al.py", "import re\nrc = re.compile\nrc('^(a+)+$')\nrc2 = re.compile\nrc2 = 3\nrc2('x')\n")
        r = self.js("scan", "al.py", code=1)
        self.assertEqual([(f["line"], f["pattern"], f["call"]) for f in r["findings"]], [(3, "^(a+)+$", "re.compile")])
        self.assertEqual([(d["line"], d["call"]) for d in r["skipped"]], [(4, "re.compile")])

    def test_typescript_non_null_assertion_is_not_a_regex(self):
        text = "foo! / 2; const r = /^(a+)+$/;\nconst ok = (!/x/.test(s));\nlet q = a! / b! / c;\n"
        found, dynamic, lost = rg_scan.scan_js(text, "a.ts")
        self.assertIsNone(lost)
        self.assertEqual([(f["line"], f["pattern"]) for f in found], [(1, "^(a+)+$"), (2, "x")])

    def test_prove_also_times_what_was_not_decided(self):
        self.write("a.py", "import re\nre.search(r'(\\d+)(\\d{3})', x)\nre.search(r'^(?:(\\w)|(\\d)){30}$', x)\n")
        r = self.js("scan", "a.py", "--prove", "--timeout", "5", code=1)
        self.assertEqual([(f["line"], f["proof"]["verdict"]) for f in r["findings"]], [(3, "CONFIRMED")])
        self.assertEqual([u["line"] for u in r["unresolved"]], [2])
        self.assertIn(r["unresolved"][0]["proof"]["verdict"], ("UNKNOWN", "NOT REPRODUCED"))

    def test_unreadable_parts_are_not_a_pass(self):
        self.write("x.py", "import re\nre.compile('a'\n")
        self.cli("scan", "x.py", code=3)
        self.write("y.js", "x = /[a&&b]/v")
        self.assertIn("Not resolved", self.cli("scan", "y.js", code=3))
        self.write("z.py", "import re\nre.compile('^a+$')\n")
        self.cli("scan", "z.py", code=0)
        self.cli("scan", "missing", code=2)

    def test_scanning_changes_nothing_and_runs_nothing(self):
        self.write("evil.py", "import re\nopen('ran', 'w')\nre.compile('^a$')\n")
        self.cli("scan", ".")
        import os
        self.assertEqual(os.listdir(self.dir), ["evil.py"])


# (pattern, flags) written for the first engine; expected status in the second
CLAIMS = [
    (r"(?P<y>\d+)", "", "js", "error"), (r"(?P<a>x)(?P=a)", "", "js", "error"), (r"a++", "", "js", "error"), (r"(?>a)", "", "js", "error"),
    (r"(a)(?(1)b|c)", "", "js", "error"), (r"(?i)a", "", "js", "error"), (r"(?#c)a", "", "js", "error"),
    (r"a\Z", "", "js", "differs"), (r"\Aa", "", "js", "differs"), (r"^a$", "", "js", "differs"), (r"\d", "", "js", "differs"),
    (r"\w", "", "js", "differs"), (r"a.b", "", "js", "differs"), (r"a{,2}", "", "js", "differs"), (r"\a", "", "js", "differs"),
    (r"^a", "m", "js", "differs"), (r"(a)?\1b", "", "js", "differs"),
]
# An input on which the two engines disagree
WITNESS = {r"a\Z": "a", r"\Aa": "a", r"^a$": "a\n", r"\d": "\u0663", r"\w": "\u00e9", r"a.b": "a\rb", r"a{,2}": "", r"\a": "a",
           r"^a": "\ra", r"(a)?\1b": "b"}


class Portability(Case):
    def test_quiet_when_nothing_changes(self):
        for src in rg_port.NAME:
            for dst in rg_port.NAME:
                if src != dst:
                    r = rg_port.check(r"^[a-z]+(?:-[0-9]{2,4})*?[^x\n]|b?", src, dst)
                    self.assertEqual((r["status"], r["findings"]), ("NO DIFFERENCE KNOWN", []), (src, dst))

    @needs_node
    def test_claims_about_javascript_hold_in_both_engines(self):
        data = [[p, f, WITNESS.get(p, "")] for p, f, _, _ in CLAIMS]
        js = node('out(d.map(([p,f,s])=>{try{return new RegExp(p,f).test(s)}catch(e){return "error"}}))', data)
        for (p, flags, dst, level), real in zip(CLAIMS, js):
            r = rg_port.check(p, "python", dst, flags)
            self.assertIn(level, [f["level"] for f in r["findings"]], p)
            if level == "error":
                self.assertEqual((r["status"], real), ("REJECTED", "error"), p)
            else:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ours = bool(re.search(p, WITNESS[p], re.M if flags else 0))
                self.assertEqual({ours, real}, {True, False}, p)

    def test_from_javascript(self):
        for p, flags, level in ((r"(?<n>a)", "", "error"), (r"(?<n>a)\k<n>", "", "error"), (r"\u{1F600}", "u", None), (r"\p{L}", "u", "error"),
                                (r"[^]", "", "differs"), (r"^a$", "", "differs"), (r"(?<=a+)b", "", "error"), (r"\cA", "", "error"),
                                (r"\e", "", "error")):
            r = rg_port.check(p, "js", "python", flags)
            self.assertTrue(level is None or level in [f["level"] for f in r["findings"]], (p, r))
            if level == "error":
                self.assertRaises(re.error, re.compile, p)

    def test_go_and_pcre(self):
        def codes(p, src, dst):
            r = rg_port.check(p, src, dst)
            return r["status"], {f["code"] for f in r["findings"]}
        for p in (r"(?=a)b", r"(?<!a)b", r"(a)\1", r"(?>a)", r"a++", r"a\Z", r"a{1001}", r"\u0041"):
            self.assertEqual(codes(p, "python", "go")[0], "REJECTED", p)
        self.assertEqual(codes(r"a\Z", "python", "pcre"), ("DIFFERS", {"RP-anchor-Z"}))
        self.assertEqual(codes(r"a$", "python", "pcre"), ("NO DIFFERENCE KNOWN", set()))
        self.assertEqual(codes(r"a$", "go", "python"), ("DIFFERS", {"RP-dollar"}))
        self.assertIn("RP-backtracking", codes(r"^(a+)+$", "go", "python")[1])
        self.assertEqual(codes(r"(?>a)", "pcre", "python")[0], "NEEDS A RECENT VERSION")
        self.assertEqual(codes(r"\ha", "pcre", "go")[0], "REJECTED")
        self.assertEqual(codes(r"(?R)?", "pcre", "js")[0], "REJECTED")

    def test_javascript_unset_backreference_differs_in_python_and_pcre(self):
        def codes(p, src, dst):
            r = rg_port.check(p, src, dst)
            return r["status"], {f["code"] for f in r["findings"]}
        self.assertEqual(codes(r"(a)|\1b", "js", "python"), ("DIFFERS", {"RP-backref-unset"}))
        self.assertEqual(codes(r"(a)|\1b", "js", "pcre"), ("DIFFERS", {"RP-backref-unset"}))
        self.assertEqual(codes(r"(a)?\1b", "js", "python"), ("DIFFERS", {"RP-backref-unset"}))
        self.assertEqual(codes(r"(a)\1b", "js", "python"), ("NO DIFFERENCE KNOWN", set()))
        # Python and PCRE agree: both fail on an unset group
        self.assertEqual(codes(r"(a)?\1b", "python", "pcre")[0], "NO DIFFERENCE KNOWN")

    def test_go_octal_and_nested_repeats(self):
        def codes(p, src, dst):
            r = rg_port.check(p, src, dst)
            return r["status"], {f["code"] for f in r["findings"]}
        self.assertEqual(codes(r"\0", "python", "go"), ("NO DIFFERENCE KNOWN", set()))
        self.assertEqual(codes(r"\012", "python", "go"), ("NO DIFFERENCE KNOWN", set()))
        self.assertEqual(codes(r"\12", "js", "go"), ("NO DIFFERENCE KNOWN", set()))
        self.assertEqual(codes(r"\1", "js", "go")[0], "REJECTED")
        self.assertEqual(codes(r"(?:a{100}){100}", "python", "go")[0], "REJECTED")
        self.assertEqual(codes(r"(?:a{10}){10}", "python", "go"), ("NO DIFFERENCE KNOWN", set()))


class Cli(Case):
    def test_analyze_and_exit_codes(self):
        self.assertEqual(self.js("analyze", "^(a+)+$", code=1)["code"], "RG101")
        self.assertEqual(self.js("analyze", "^a+$")["verdict"], "NONE FOUND")
        self.assertEqual(self.js("analyze", "--engine", "js", "/[a&&b]/v", code=3)["verdict"], "UNKNOWN")
        self.assertEqual(self.js("analyze", "(", code=2)["verdict"], "INVALID")
        self.cli("analyze", code=2)
        self.cli("analyze", "a", "--file", "b", code=2)

    def test_pattern_sources(self):
        self.write("p.txt", "^(?:\u00e9|\\w)*$\r\n")
        self.assertEqual(self.js("analyze", "--file", "p.txt", code=1)["verdict"], "EXPONENTIAL")
        self.assertEqual(self.js("analyze", "--file", "-", stdin="^(?:\u00e9|\\w)*$".encode("utf-8"), code=1)["verdict"], "EXPONENTIAL")
        self.write("bin.txt", b"\xff\xfe")
        self.cli("analyze", "--file", "bin.txt", code=2)
        self.write("s.py", "import re\n\nX = re.compile(r'\\s+$', re.M)\nX.match(y)\n")
        r = self.js("analyze", "--at", "s.py:3")
        self.assertEqual((r["pattern"], r["flags"], r["mode"]), ("\\s+$", "m", "match"))
        self.cli("analyze", "--at", "s.py:1", code=2)
        self.assertIn("nearest lines: 3", self.err)

    def test_prove(self):
        r = self.js("prove", "^(a+)+$", code=1)
        self.assertEqual((r["verdict"], r["growth"]), ("CONFIRMED", "exponential"))
        self.cli("prove", "^a+$", "--engine", "js", "--node", "no-such-node", code=2)
        self.assertIn("error:", self.err)
        # not modelled, so fast generic inputs do not settle it
        words = "^(?:%s)$" % "|".join("word%d" % k for k in range(1500))
        self.assertEqual(self.js("prove", words, code=3)["analysis"], "UNKNOWN")
        self.cli("prove", "^a+$", "--prefix", "x", code=2)
        self.cli("prove", "a", "--timeout", "0", code=2)

    def test_compare(self):
        self.write("ex.json", '["aaa", "b"]')
        self.write("ex.txt", "aaa\r\nb\n")
        for name in ("ex.json", "ex.txt"):
            r = self.js("compare", "a+", "aa*", "--strings", name, "--count", "600", "--mode", "fullmatch")
            self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND")
        self.assertIn("first difference", self.cli("compare", "a+", "a*", "--count", "600", code=1))
        self.write("s.py", "import re\nre.fullmatch(r'(a|b)+', x, re.I)\n")
        r = self.js("compare", "--old-at", "s.py:2", "([ab])+", "--count", "600")
        self.assertEqual((r["mode"], r["new"]["flags"], r["verdict"]), ("fullmatch", "i", "NO DIFFERENCE FOUND"))

    def test_portability_and_tips(self):
        self.assertEqual(self.js("portability", r"a\Z", "--to", "go", code=1)["results"][0]["status"], "REJECTED")
        self.assertEqual(self.js("portability", "a", "--to", "go")["results"][0]["status"], "NO DIFFERENCE KNOWN")
        self.assertIn("--at", self.cli("tips"))

    def test_output_survives_a_narrow_console_encoding(self):
        self.cli("analyze", "^(?:\u00e9|\\w)*$", code=1, env={"PYTHONIOENCODING": "ascii"})


if __name__ == "__main__":
    unittest.main()
