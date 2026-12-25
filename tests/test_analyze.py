import unittest

from corpus import ORDINARY, VULNERABLE
from helper import Case  # noqa: F401  (sets the import path)
from rg_analyze import analyze


class Corpus(unittest.TestCase):
    def test_published_slow_patterns(self):
        for p, engine, flags, mode, want, source in VULNERABLE:
            r = analyze(p, engine, flags, mode)
            self.assertEqual(r["verdict"], want, (source, r["reason"]))
            self.assertTrue(r["candidate"]["pump"], source)

    def test_ordinary_patterns_raise_no_alarm(self):
        for p, mode in ORDINARY:
            for engine in ("python", "js"):
                r = analyze(p, engine, "", mode)
                self.assertEqual(r["verdict"], "NONE FOUND", (engine, p, r["code"], r["candidate"], r["reason"]))


class Verdicts(unittest.TestCase):
    def verdict(self, p, engine="python", flags="", mode="search"):
        r = analyze(p, engine, flags, mode)
        return r["verdict"], r["code"], r["degree"]

    def test_star_height_is_not_the_test(self):
        # nested loops that are unambiguous, and an ambiguous pattern without nesting
        self.assertEqual(self.verdict(r"^(?:a+b)*$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^(?:ab{1,2}){1,3}$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^(?:a|a)*$")[0], "EXPONENTIAL")
        self.assertEqual(self.verdict(r"^\d*\d*$"), ("POLYNOMIAL", "RG102", 2))

    def test_mode_changes_the_answer(self):
        self.assertEqual(self.verdict(r"\s+$"), ("POLYNOMIAL", "RG103", 2))
        self.assertEqual(self.verdict(r"\s+$", mode="match")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"\s+$", "js", "y", "match")[0], "NONE FOUND")
        # with nothing after the loop, a search always succeeds; fullmatch can fail
        self.assertEqual(self.verdict(r"(?:a|a)*")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"(?:a|a)*", mode="fullmatch")[0], "EXPONENTIAL")

    def test_flags_change_the_answer(self):
        self.assertEqual(self.verdict(r"^(?:a|A)*$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^(?:a|A)*$", flags="i")[0], "EXPONENTIAL")
        self.assertEqual(self.verdict(r"^(?i:(?:a|A)*)$")[0], "EXPONENTIAL")
        self.assertEqual(self.verdict(r"^ab*$", flags="m")[0], "NONE FOUND")

    def test_unicode_overlap(self):
        self.assertEqual(self.verdict("^(?:\\w|\u00e9)*$")[0], "EXPONENTIAL")  # \w includes e-acute in Python
        self.assertEqual(self.verdict("^(?:\\w|\u00e9)*$", "js")[0], "NONE FOUND")
        self.assertEqual(self.verdict("^(?:\\w|\u00e9)*$", flags="a")[0], "NONE FOUND")

    def test_word_boundaries_and_lookaround_are_understood(self):
        self.assertEqual(self.verdict(r"^(?:\w+\b\s*)+$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^(?:\w+\s*)+$")[0], "EXPONENTIAL")
        self.assertEqual(self.verdict(r"^(?:a+(?!a))+$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"(?<!\s)\s+$")[0], "NONE FOUND")

    def test_atomic_repairs_are_recognised(self):
        for p in (r"^(?:a++)+$", r"^(?>a+)+$", r"^(?:a++\s?)*$"):
            self.assertEqual(self.verdict(p)[0], "NONE FOUND", p)
        self.assertEqual(self.verdict(r"^(?:(?=(a+))\1)+$", "js")[0], "NONE FOUND")

    def test_ambiguity_inside_lookahead(self):
        self.assertEqual(self.verdict(r"^(?=(a+)+b)")[0], "EXPONENTIAL")

    def test_backreferences(self):
        self.assertEqual(self.verdict(r"^(a+)\1b")[0], "POLYNOMIAL")

    def test_fixed_width_lookbehind_uses_its_real_pump(self):
        # The automaton assumes (?<=ab) passes; replay knows it only passes after "ab", so the pump must include it
        r = analyze(r"^(?:(?<=ab)c|c|ab)*$")
        self.assertEqual((r["verdict"], r["code"], r["severity"]), ("EXPONENTIAL", "RG101", "high"))
        self.assertEqual((r["candidate"]["prefix"], r["candidate"]["pump"], r["candidate"]["suffix"]), ("", "abc", "!"))

    def test_cases_found_while_scanning_real_code(self):
        # The obvious repeated text contains a match, so a different one is needed
        self.assertEqual(self.verdict(r"[?*]|[+@!]\(.*?\)|\[|\]")[1], "RG103")
        # $ also matches before a final newline in Python, so the input needs more than a newline at the end
        self.assertEqual(self.verdict(r"^[^@]+@.+\..+$")[1], "RG102")
        # Fails only when the lookahead does, which needs a quote at the end
        self.assertEqual(self.verdict(r',(?=(?:[^"]*"[^"]*")*[^"]*$)', "js")[1], "RG103")
        # A long repeated text, and a cubic pattern, must not be dropped for running out of steps early
        self.assertEqual(self.verdict(r"<key>ProductVersion</key>\s*<string>(.*?)</string>")[1], "RG103")
        self.assertEqual(self.verdict(r"(.+)\[([^\]]+)\]\.?(.*)$"), ("POLYNOMIAL", "RG102", 3))

    def test_bounded_repeats(self):
        self.assertEqual(self.verdict(r"^\d{1,3}\d{1,3}$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^.{2000,}$")[0], "NONE FOUND")
        self.assertEqual(self.verdict(r"^(?:a?){30}a{30}$")[1], "RG104")
        self.assertEqual(self.verdict(r"^a{0,300}a{0,300}a{0,300}b")[0], "POLYNOMIAL")

    def test_fixed_repeats_that_multiply(self):
        for p, engine, flags in ((r"^(?:(\w)|(\d)){30}$", "python", ""), (r"^(?:[a-z]|\w){32}$", "js", "i"),
                                 (r"^(?:(?:a{1,6}){1,6}){1,6}$", "python", ""), ("^" + "a?" * 27 + "a" * 27 + "$", "python", "")):
            v, code, _ = self.verdict(p, engine, flags)
            self.assertEqual((v, code), ("EXPONENTIAL", "RG104"), p)
            self.assertEqual(analyze(p, engine, flags)["severity"], "high")

    def test_repeated_text_that_contains_a_match(self):
        for p, engine, mode in ((r"(?:\w|(?:c|ba))+a", "python", "match"), (r"^(?:[ab]|\w)*a", "js", "search"),
                                (r"^(?:(?:[^a]){1,3}|(?:(?:[bc])*)*)b", "python", "match"),
                                (r"(?:(?:(?:[bc])+)+|(?:.|b)(?:c){2})b", "python", "match"),
                                (r"^(?:(?:c|[ab])(?:.){1,3})+c", "python", "match")):
            self.assertEqual(self.verdict(p, engine, mode=mode)[0], "EXPONENTIAL", p)
        self.assertEqual(self.verdict(r"^(?:.\w(?:a)+)*a", mode="match")[0], "POLYNOMIAL")
        self.assertEqual(self.verdict(r"(?:(?:ab|[ab]ba))+b")[0], "POLYNOMIAL")

    def test_undecided_is_not_none_found(self):
        # Overlapping repeats that always match on long text: no slow input is known, and none is ruled out
        r = analyze(r"(\d+)(\d{3})")
        self.assertEqual((r["verdict"], r["code"]), ("UNKNOWN", "RG190"))
        self.assertIn("not decided", r["reason"])

    def test_unknown_is_never_a_pass(self):
        for p, engine, flags in ((r"[a&&b]", "js", "v"), (r"(?R)?", "pcre", ""), (r"(?<!a+)b", "js", ""),
                                 (r"\p{Script=Greek}+$", "js", "u")):
            v, code, _ = self.verdict(p, engine, flags)
            self.assertEqual((v, code), ("UNKNOWN", "RG900"), p)
        self.assertEqual(self.verdict("(")[0], "INVALID")

    def test_huge_patterns_end_quickly_with_an_answer(self):
        words = "|".join("word%d" % i for i in range(5000))
        self.assertEqual(self.verdict("^(?:%s)$" % words)[0], "UNKNOWN")
        self.assertEqual(self.verdict("a" * 60000)[0], "UNKNOWN")
        self.assertIn(self.verdict("(?:a?" * 100 + ")*" * 100)[0], ("UNKNOWN", "EXPONENTIAL"))

    def test_go_does_not_backtrack(self):
        self.assertEqual(self.verdict(r"^(a+)+$", "go")[0], "NONE FOUND")


if __name__ == "__main__":
    unittest.main()
