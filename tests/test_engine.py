"""The parser, step-counting matcher and automaton, checked against the real engines on random input."""
import itertools
import random
import re
import sys
import unittest
import warnings

from helper import node, needs_node
import rg_nfa
import rg_parse
import rg_sim

STRINGS = ["".join(x) for n in range(5) for x in itertools.product("ab\n-", repeat=n)]
ATOMS = ["a", "b", "c", "[ab]", "[^a]", ".", r"\w", r"\b", r"\B", "^", "$", "(?=a)", "(?!b)", "(?<=a)", "(?<!b)", "\n",
         "(?=ab)", "(?!ab)", r"[\s\S]", r"\W"]


def pattern(rng, depth, quants, groups):
    r = rng.random()
    if depth == 0 or r < .3:
        return rng.choice(ATOMS)
    if r < .55:
        return pattern(rng, depth - 1, quants, groups) + pattern(rng, depth - 1, quants, groups)
    if r < .7:
        return "(?:%s|%s)" % (pattern(rng, depth - 1, quants, groups), pattern(rng, depth - 1, quants, groups))
    if r < .8:
        return rng.choice(groups) % pattern(rng, depth - 1, quants, groups)
    return "(?:%s)%s" % (pattern(rng, depth - 1, quants, groups), rng.choice(quants))


QUANTS = ["*", "+", "?", "{2}", "{1,3}", "*?", "+?", "{0,2}", "{2,}"]


class Fuzz(unittest.TestCase):
    def check(self, p, dialect, truth):
        """truth(mode, text) gives the real engine's span or None."""
        parsed = rg_parse.parse(p, dialect)
        prog = rg_sim.Program(parsed)
        for mode in ("fullmatch", "search"):
            auto = rg_nfa.Automaton(parsed, mode)
            exact = not auto.notes and not auto.abstract and not auto.after_dollar and not (auto.uses_dollar and mode == "search")
            for s in self.rng.sample(STRINGS, 25):
                want = truth(mode, s)
                self.assertEqual(prog.run(s, mode, 10 ** 6)[0], want, (dialect, mode, p, s))
                if exact:
                    self.assertEqual(auto.matches(s), want is not None, (dialect, mode, p, s))
                self.exact += exact

    def test_empty_string_and_not_word_boundary(self):
        # Python 3.14 changed this: before it, \B did not match ''
        for p in (r"\B", r"((?:(?:\B){1,3}){2,})(\B)", r"(?:a?\B)*", r"\B|x", r"\b"):
            m, parsed = re.search(p, ""), rg_parse.parse(p)
            self.assertEqual(rg_sim.Program(parsed).run("", "search", 1000)[0], m and m.span(), p)
            self.assertEqual(rg_nfa.Automaton(parsed, "search").matches(""), m is not None, p)
        for now in (True, False):
            parsed = rg_parse.parse(r"\B")
            parsed.empty_nwordb = now
            self.assertEqual(rg_sim.Program(parsed).run("", "search", 1000)[0], (0, 0) if now else None)
            self.assertEqual(rg_nfa.Automaton(parsed, "search").matches(""), now)

    def test_not_word_boundary_on_empty_string_follows_the_python_version(self):
        # Before Python 3.14, \B did not match an empty string. The simulator must follow the Python that runs it.
        old = rg_parse.NWORDB_EMPTY
        try:
            for py314 in (True, False):
                rg_parse.NWORDB_EMPTY = py314
                parsed = rg_parse.parse(r"((?:(?:\B){1,3}){2,})(\B)")
                self.assertEqual(rg_sim.Program(parsed).run("", "fullmatch", 1000)[0], (0, 0) if py314 else None)
                self.assertEqual(rg_nfa.Automaton(parsed, "fullmatch").matches(""), py314)
                self.assertEqual(rg_sim.Program(parsed).run("x", "fullmatch", 1000)[0], None)
        finally:
            rg_parse.NWORDB_EMPTY = old

    def test_python(self):
        self.rng, self.exact = random.Random(7), 0
        new = sys.version_info >= (3, 11)
        quants, groups = QUANTS + ["*+", "?+"] * new, ["(%s)"] + ["(?>%s)"] * new
        for _ in range(250):
            p = pattern(self.rng, 4, quants, groups)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    rx = re.compile(p)
                except re.error:
                    self.assertRaises(rg_parse.RegexError, rg_parse.parse, p)
                    continue

            def truth(mode, s):
                m = getattr(rx, mode)(s)
                return m and m.span()
            # Checked against whichever Python runs the tests
            self.check(p, "python", truth)
        self.assertGreater(self.exact, 5000)

    @needs_node
    def test_javascript(self):
        self.rng, self.exact = random.Random(11), 0
        ps = [pattern(self.rng, 4, QUANTS, ["(%s)"]) for _ in range(250)]
        got = node("""out(d.p.map(p=>{let s,f;try{s=new RegExp(p);f=new RegExp("(?:"+p+")(?![^])","y")}catch(e){return null}
            const run=(r,t)=>{r.lastIndex=0;const m=r.exec(t);return m&&[m.index,m.index+m[0].length]};
            return {search:d.s.map(t=>run(s,t)),fullmatch:d.s.map(t=>run(f,t))}}))""", {"p": ps, "s": STRINGS})
        where = {s: i for i, s in enumerate(STRINGS)}
        for p, rows in zip(ps, got):
            if rows is None:
                self.assertRaises(rg_parse.RegexError, rg_parse.parse, p, "js")
                continue
            self.check(p, "js", lambda mode, s: rows[mode][where[s]] and tuple(rows[mode][where[s]]))


SYNTAX = [r"a{2,1}", r"a**", r"*a", r"(a", r"a)", r"[a", r"[b-a]", r"\q", r"\1", r"(a)\1", r"(?P<n>a)(?P=n)", r"(?<n>a)\k<n>",
          r"(?<n>a)", r"\k<n>", r"a{,3}", r"a{3", r"{", r"}", r"]", r"a{1}{2}", r"(?<=a+)b", r"(?<=ab|c)b", r"(?<=ab|cd)b", r"(?#x)a",
          r"\u0041", r"\x4", r"\x41", r"[\d-x]", r"[]a]", r"[^]", r"[]", r"\cA", r"\p{L}", r"(?i:a)", r"a(?i)b", r"(?i)a", r"\Z", r"\z",
          r"[\b]", r"\8", r"\07", r"(a)(?(1)b|c)", r"(?=a)*", r"(?<=a)*", r"^*", r"\b+", r"a|*", r"(|a)", r"()", r"[a-\d]", r"\400",
          r"(?P<n>a)(?P<n>b)", r"(?P<1n>a)", r"[[:alpha:]]", r"a??", r"a{2}?", r"(?:a+)+", r"\N{DIGIT ONE}", r"\N{NOPE}", r"\_", r"\-",
          r"(?s-i:a)", r"(?x) a # c", r"\0", r"[\0]", r"\777", r"(?z)", r"(?", r"\\", "\\", r"[\]", r"(?P=x)", r"(?P>x)", r"(\1)"]


class Syntax(unittest.TestCase):
    def ours(self, p, dialect, flags=""):
        try:
            rg_parse.parse(p, dialect, flags)
            return True
        except rg_parse.RegexError:
            return False

    def test_python_accepts_the_same(self):
        for p in SYNTAX:
            if p == r"\z" and sys.version_info < (3, 14) or p == r"a(?i)b" and sys.version_info < (3, 11):
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    re.compile(p)
                    real = True
                except re.error:
                    real = False
            self.assertEqual(self.ours(p, "python"), real, p)

    @needs_node
    def test_javascript_accepts_the_same(self):
        for flags in ("", "u"):
            real = node('out(d.map(p=>{try{new RegExp(p,"%s");return true}catch(e){return false}}))' % flags, SYNTAX)
            for p, ok in zip(SYNTAX, real):
                if "(?i:" in p or "(?s-i:" in p:
                    continue  # depends on the Node version
                self.assertEqual(self.ours(p, "js", flags), ok, (p, flags))

    def test_go_and_pcre(self):
        for p in (r"(?=a)", r"(a)\1", r"(?>a)", r"a++", r"\Z", r"a{1001}", r"(?<!a)b", r"\cA"):
            self.assertFalse(self.ours(p, "go"), p)
        for p in (r"\z", r"(?P<n>a)", r"(?i)a", r"[[:alpha:]]", r"\pL", r"\x{1F600}"):
            self.assertTrue(self.ours(p, "go"), p)
        for p in (r"\h+", r"(?>a)", r"a++", r"(?'n'a)\k{n}", r"\R", r"[[:^digit:]]"):
            self.assertTrue(self.ours(p, "pcre"), p)

    def test_go_octal_and_nested_repeat_rules(self):
        for p in (r"\0", r"\12", r"\123", r"\012", r"[a\0]"):
            self.assertTrue(self.ours(p, "go"), p)
        for p in (r"\1", r"\8", r"\9"):
            self.assertFalse(self.ours(p, "go"), p)
        for p in (r"(?:a{10}){10}", r"(?:a{100}){10}", r"(?:a{600})*", r"(?:a{600})?", r"(?:a{9}){10}"):
            self.assertTrue(self.ours(p, "go"), p)
        for p in (r"(?:a{100}){100}", r"(?:a{500}){3}", r"(?:a{11}){100}", r"(?:a{1000}){2}"):
            self.assertFalse(self.ours(p, "go"), p)

    def test_what_is_not_modelled_says_so(self):
        for p, d, f in ((r"(?R)", "pcre", ""), (r"a(*SKIP)b", "pcre", ""), (r"[a--b]", "js", "v"), (r"\p{Script=Greek}", "js", "u"),
                        ("(" * 200 + ")" * 200, "python", "")):
            self.assertRaises(rg_parse.Unsupported, rg_parse.parse, p, d, f)


if __name__ == "__main__":
    unittest.main()
