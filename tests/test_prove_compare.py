import random
import time
import unittest

from corpus import REWRITES, VULNERABLE
from helper import NODE, Case, needs_node
import rg_compare
import rg_parse
import rg_prove
from rg_analyze import analyze


def side(pattern, engine="python", flags="", is_bytes=False):
    return {"pattern": pattern, "engine": engine, "flags": flags, "bytes": is_bytes}


def stable_prove(*args, **kw):
    """prove() may say UNKNOWN on a busy one-core machine. Try again, but never treat UNKNOWN as a pass."""
    kw.setdefault("timeout", 15)
    for _ in range(3):
        g = rg_prove.prove(*args, **kw)
        if g["verdict"] != "UNKNOWN":
            return g
    return g


class Prove(unittest.TestCase):
    def test_exponential_patterns_in_the_real_engines(self):
        done = set()
        for p, engine, flags, mode, want, source in VULNERABLE:
            if want != "EXPONENTIAL" or engine == "js" and not NODE:
                continue
            g = stable_prove(p, engine, flags, mode, analyze(p, engine, flags, mode)["candidate"])
            self.assertEqual((g["verdict"], g["growth"]), ("CONFIRMED", "exponential"), (source, g["reason"], g["points"][-3:]))
            done.add(engine)
        self.assertIn("python", done)

    def test_lookbehind_pump_is_confirmed(self):
        r = analyze(r"^(?:(?<=ab)c|c|ab)*$")
        g = stable_prove(r["pattern"], "python", "", "search", r["candidate"])
        self.assertEqual((g["verdict"], g["growth"]), ("CONFIRMED", "exponential"), g["reason"])

    def test_polynomial(self):
        g = stable_prove(r"\s+$", "python", "", "search", {"prefix": "", "pump": " ", "suffix": "x"})
        self.assertEqual((g["verdict"], g["growth"]), ("CONFIRMED", "polynomial"), g)
        self.assertTrue(1.6 <= g["degree"] <= 2.6, g["degree"])
        self.assertGreater(g["one_second_at_length"], 500)

    def test_linear_is_not_reproduced(self):
        for engine in ["python"] + ["js"] * bool(NODE):
            g = stable_prove("^a+$", engine, "", "search", {"prefix": "", "pump": "a", "suffix": "!"})
            self.assertEqual(g["verdict"], "NOT REPRODUCED", g["reason"])
            self.assertGreater(g["points"][-1]["len"], 20000)

    def test_a_stuck_match_is_killed(self):
        start = time.monotonic()
        g = rg_prove.prove("^(a+)+$", "python", "", "search", {"prefix": "a" * 60, "pump": "a", "suffix": "!"}, timeout=2)
        self.assertLess(time.monotonic() - start, 20)
        self.assertIn("killed_at", g)
        self.assertEqual(g["verdict"], "CONFIRMED" if g["points"] or g["killed_at"]["len"] < 200 else "UNKNOWN")

    def test_missing_node_is_unknown(self):
        old, rg_prove.shutil.which = rg_prove.shutil.which, lambda n: None
        try:
            g = rg_prove.prove("^(a+)+$", "js", "", "search", {"prefix": "", "pump": "a", "suffix": "!"})
        finally:
            rg_prove.shutil.which = old
        self.assertEqual(g["verdict"], "UNKNOWN")

    def test_engine_error_is_unknown(self):
        g = rg_prove.prove("(", "python", "", "search", {"prefix": "", "pump": "a", "suffix": ""})
        self.assertEqual(g["verdict"], "UNKNOWN")
        self.assertIn("engine error", g["reason"])


class Judge(unittest.TestCase):
    """The growth test on curves whose answer is known exactly."""

    def curve(self, f, ns):
        out = []
        for n in ns:
            out.append({"n": n, "len": n, "s": f(n)})
            if f(n) > 0.4:
                break
        return rg_prove.judge(out, None, 0.4)[:3]

    def test_curves(self):
        ns = rg_prove.ladder(1)
        self.assertEqual(self.curve(lambda n: 1e-7 * 2 ** n, ns)[:2], ("CONFIRMED", "exponential"))
        self.assertEqual(self.curve(lambda n: 1e-7 * 1.6 ** n, ns)[:2], ("CONFIRMED", "exponential"))
        self.assertEqual(self.curve(lambda n: 1e-6 + 2e-8 * n ** 2, ns), ("CONFIRMED", "polynomial", 2.0))
        self.assertEqual(self.curve(lambda n: 1e-6 + 1e-8 * n ** 3, ns), ("CONFIRMED", "polynomial", 3.0))
        self.assertEqual(self.curve(lambda n: 1e-6 + 2e-8 * n, ns)[0], "NOT REPRODUCED")
        self.assertEqual(self.curve(lambda n: 1e-6, ns)[0], "NOT REPRODUCED")
        self.assertEqual(self.curve(lambda n: 1e-7 * n ** 1.5, ns)[0], "UNKNOWN")
        self.assertEqual(rg_prove.judge([], None, 0.4)[0], "UNKNOWN")

    def test_noise_on_a_busy_machine_is_not_a_confirmation(self):
        rng = random.Random(3)
        for _ in range(500):
            v = self.curve(lambda n: 1e-6 + 5e-9 * n * rng.choice([1, 1, 1, 2, 5, 15]), rg_prove.ladder(1))
            self.assertNotEqual(v[0], "CONFIRMED", v)

    def test_too_little_data_is_unknown(self):
        self.assertEqual(rg_prove.judge([], {"n": 9, "len": 90000}, 0.4)[0], "UNKNOWN")


class Compare(unittest.TestCase):
    def run_(self, old, new, mode="fullmatch", **kw):
        kw.setdefault("count", 1500)
        return rg_compare.compare(old if isinstance(old, dict) else side(old), new if isinstance(new, dict) else side(new), mode, **kw)

    def test_equal_patterns(self):
        for a, b in ((r"^(?:a+)+$", r"^a+$"), (r"(\w+)-(\d+)", r"(\w+)-(\d\d*)"), (r"(?:ab|ac)*", r"(?:a[bc])*")):
            r = self.run_(a, b)
            self.assertEqual((r["verdict"], r["automaton"]), ("NO DIFFERENCE FOUND", "same"), (a, r))

    def test_documented_rewrites(self):
        for old, new, flags in REWRITES:
            self.assertIn(analyze(old, flags=flags)["verdict"], ("EXPONENTIAL", "POLYNOMIAL"), old)
            self.assertEqual(analyze(new, flags=flags)["verdict"], "NONE FOUND", new)
            r = self.run_(side(old, flags=flags), side(new, flags=flags), "search", count=1200)
            self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND", (old, new, r["difference"], r["reason"]))

    def test_first_difference(self):
        r = self.run_(r"a{1,3}", r"a{1,4}")
        self.assertEqual((r["verdict"], r["difference"]["string"], r["difference"]["kind"]), ("DIFFERENT", "aaaa", "match"))
        r = self.run_(r"(a|ab)(c|bcd)(d*)", r"(ab|a)(c|bcd)(d*)")
        self.assertEqual((r["difference"]["string"], r["difference"]["kind"]), ("abcd", "groups"))
        r = self.run_(r"a|ab", r"ab|a", "search")
        self.assertEqual((r["difference"]["string"], r["difference"]["kind"]), ("ab", "span"))

    def test_automaton_finds_what_random_strings_miss(self):
        r = self.run_(r"[ab]{12}c?", r"[ab]{12}c?|abbabaabbaababba", count=200)
        self.assertEqual((r["verdict"], r["difference"]["string"]), ("DIFFERENT", "abbabaabbaababba"))

    def test_later_matches(self):
        r = self.run_(r"\s*,\s*", r"(?<!\s)\s*,\s*", "search")
        self.assertEqual((r["verdict"], r["difference"]["kind"]), ("DIFFERENT", "later matches"))

    def test_trailing_newline(self):
        r = self.run_(r"^\d+$", r"\A\d+\Z", "search")
        self.assertEqual((r["verdict"], r["difference"]["string"]), ("DIFFERENT", "0\n"))

    def test_group_count_change_is_reported(self):
        r = self.run_(r"(a)+", r"(?:a)+")
        self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND")
        self.assertIn("group count differs", r["warnings"][0])

    def test_user_strings_and_bytes(self):
        r = self.run_(r"[^q]*", r"(?s:(?!q|.*zebra-42).)*", strings=["zebra-42"])
        self.assertEqual(r["verdict"], "DIFFERENT")
        r = self.run_(side(r"\w+", is_bytes=True), side(r"[a-zA-Z0-9_]+", is_bytes=True))
        self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND")
        r = self.run_(r"\w+", r"[a-zA-Z0-9_]+")
        self.assertEqual(r["verdict"], "DIFFERENT")

    def test_a_hanging_old_pattern_does_not_hang_the_comparison(self):
        start = time.monotonic()
        r = self.run_(r"^(a+)+$", r"^(a+)$", strings=["a" * 60 + "!"])
        self.assertLess(time.monotonic() - start, 60)
        self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND", r)
        self.assertGreater(r["timeouts"]["old"], 0)
        self.assertTrue(any("not compared" in w for w in r["warnings"]))

    def test_agreement_without_a_match_is_unknown(self):
        self.assertEqual(self.run_(r"(?!x)x", r"(?!y)y")["verdict"], "UNKNOWN")
        self.assertEqual(self.run_("(", "a")["verdict"], "UNKNOWN")

    def test_long_supplied_examples_are_tested_and_counted(self):
        r = self.run_(r"^a{1,6000}$|^abc$", r"^a{1,5000}$|^abc$", "fullmatch", strings=["a" * 5500], count=600)
        self.assertEqual((r["verdict"], r["from_user"]), ("DIFFERENT", 1))
        self.assertEqual(r["difference"]["kind"], "match")

    def test_supplied_examples_that_cannot_be_tested_are_reported_not_counted(self):
        r = self.run_(r"a+", r"aa*", "fullmatch", strings=["a" * (rg_compare.MAX_EXAMPLE + 1), "aa"], count=600)
        self.assertEqual((r["verdict"], r["from_user"]), ("NO DIFFERENCE FOUND", 1))
        self.assertTrue(any("1 supplied string(s) were not tested because they are longer" in w for w in r["warnings"]))
        r = self.run_(side(r"\w+", is_bytes=True), side(r"[\w]+", is_bytes=True), "fullmatch",
                      strings=["\u0100x", "abc"], count=600)
        self.assertEqual(r["from_user"], 1)
        self.assertTrue(any("bytes pattern cannot match" in w for w in r["warnings"]))

    def test_large_bounds_are_tested_at_the_boundary(self):
        r = self.run_(r"^x{0,2000}$", r"^x{0,1999}$", count=400)
        self.assertEqual((r["verdict"], r["difference"]["string"]), ("DIFFERENT", "x" * 2000))
        r = self.run_(r"^x+$", r"^x{1,4000}$", count=400)
        self.assertEqual((r["verdict"], r["difference"]["string"]), ("DIFFERENT", "x" * 4001))
        self.assertEqual(r["warnings"], [])

    def test_a_bound_that_cannot_be_tested_says_so(self):
        r = self.run_(r"^(?:a?){0,2000}$", r"^(?:a?){0,1999}$", count=400)
        self.assertTrue(any("repeat bound 2000 was not exercised" in w for w in r["warnings"]), r["warnings"])

    def test_huge_repeats_are_not_built_before_truncating(self):
        s = rg_compare.Sampler(rg_parse.parse(r"a{1000000}b?"), random.Random(0))
        calls, orig = [0], s.char

        def counted(ranges):
            calls[0] += 1
            return orig(ranges)
        s.char = counted
        self.assertLessEqual(len(s.one()), 2000)
        self.assertLessEqual(calls[0], 2100)
        r = self.run_(r"a{1000000}b?", r"a{1000000}c?", "fullmatch", count=60, total=5)
        self.assertTrue(any("repeat bound 1000000 was not exercised" in w for w in r["warnings"]))

    def test_comma_rewrite_differs_with_dotall(self):
        r = self.run_(side(r"^(.*),(.*)$", flags="s"), side(r"^(.*),([^,\n]*)$", flags="s"), "fullmatch",
                      strings=[",\n\n"], count=300)
        self.assertEqual(r["verdict"], "DIFFERENT")

    @needs_node
    def test_comma_rewrite_differs_in_javascript(self):
        r = self.run_(side(r"^(.*),(.*)$", "js"), side(r"^(.*),([^,\n]*)$", "js"), "fullmatch",
                      strings=[",\r"], count=300)
        self.assertEqual(r["verdict"], "DIFFERENT")

    @needs_node
    def test_across_engines(self):
        js = side(r"^\d+$", "js")
        r = self.run_(side(r"^[0-9]+\Z"), js, "search")
        self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND", r)
        r = self.run_(side(r"^\d+$"), js, "search")
        self.assertEqual(r["difference"]["kind"], "match")
        # positions are characters on both sides, also beyond U+FFFF
        r = self.run_(side("(\U0001f600)x"), side("(\U0001f600)x", "js", "u"), "search", strings=["a\U0001f600x"])
        self.assertEqual(r["verdict"], "NO DIFFERENCE FOUND", r)


if __name__ == "__main__":
    unittest.main()
