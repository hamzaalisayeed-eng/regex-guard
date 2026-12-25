"""Turns automaton findings into a verdict, after replaying each candidate in the step-counting matcher."""
import math
import random

import rg_compare
import rg_nfa
import rg_parse
import rg_sim

CODES = {
    "RG101": ("high", "exponential backtracking",
              "Every extra repeat of the input at least doubles the work; a few dozen characters can hang the process.",
              "Remove the ambiguity: make each repeated alternative start with a different character, or unnest the loops."),
    "RG102": ("medium", "polynomial backtracking inside the pattern",
              "Two loops can share the same text, so a long input is split between them in every possible way.",
              "Separate the loops with something neither can match, or narrow one character class."),
    "RG103": ("low", "polynomial cost from searching at every start position",
              "The pattern itself is not ambiguous, but an unanchored search retries it from each character.",
              "Anchor it, add a lookbehind so it only starts at a boundary, or cap the input length."),
    "RG104": ("low", "bounded repeats that still multiply",
              "Growth stops once the repeat limits are reached, but the cost before that can already be large.",
              "Lower the limits or remove the overlap; use prove to see the real cost."),
    "RG190": ("info", "not decided: ambiguous, but no slow input was found",
              "The automaton allows several readings of the same text, yet no candidate grew when replayed.",
              "Read the pattern by hand or run prove. This is unresolved, not a pass."),
    "RG900": ("info", "not analysed",
              "The pattern uses something this tool does not model, or is too large.",
              "Run prove with your own --prefix/--pump/--suffix, or review by hand."),
}
MODES = ("search", "match", "fullmatch")


def analyze(pattern, dialect="python", flags="", mode="search", is_bytes=False, max_candidates=16):
    """Returns a JSON-ready dict. verdict: EXPONENTIAL | POLYNOMIAL | NONE FOUND | UNKNOWN | INVALID."""
    res = {"pattern": pattern, "dialect": dialect, "flags": flags, "mode": mode, "verdict": "UNKNOWN", "code": None,
           "severity": None, "degree": None, "candidate": None, "notes": [], "reason": None}

    def done(verdict, code=None, reason=None):
        res.update(verdict=verdict, code=code, reason=reason)
        if code:
            res["severity"], res["title"], res["why"], res["fix"] = CODES[code]
        return res
    if dialect == "go":
        try:
            rg_parse.parse(pattern, dialect, flags)
        except rg_parse.RegexError as e:
            return done("INVALID", reason=str(e))
        except rg_parse.Unsupported as e:
            return done("UNKNOWN", "RG900", str(e))
        return done("NONE FOUND", reason="Go's regexp package does not backtrack; matching time is linear in the input")
    try:
        parsed = rg_parse.parse(pattern, dialect, flags, is_bytes)
        auto = rg_nfa.Automaton(parsed, mode)
    except rg_parse.RegexError as e:
        return done("INVALID", reason=str(e))
    except (rg_parse.Unsupported, rg_nfa.TooComplex) as e:
        return done("UNKNOWN", "RG900", str(e))
    except RecursionError:
        return done("UNKNOWN", "RG900", "pattern is nested too deeply")
    found = rg_nfa.Analysis(auto)
    res["notes"] = sorted(auto.notes)
    if auto.abstract:
        res["notes"].append("large bounded repeats treated as unbounded, then checked by replay")
    if auto.abstract:
        found.bounded_probes()
    program = rg_sim.Program(parsed)
    if not found.findings:
        return settle(res, done, found, parsed, program, mode)
    order = sorted(found.findings, key=lambda f: (f["kind"] != "exponential", f["restart"], -(f["degree"] or 0),
                                                  not f["whole_pattern_fails"], len(f["pump"])))
    ranked, tried = [], set()
    # A lookahead can turn any ending into a success, so its own characters are worth trying as endings
    extra = auto.reps[:12] if "lookahead assumed to pass" in auto.notes else []
    # Always try some of each kind: a restart finding must not hide behind the others
    for f in order[:max_candidates] + [f for f in order[max_candidates:] if f["restart"]][:3]:
        for suffix in suffixes(f["suffix"], extra):
            key = (f["prefix"], f["pump"], suffix)
            if key in tried:
                break
            tried.add(key)
            length = rg_sim.cost(program, f["prefix"], f["pump"], suffix, mode)
            if length is not None:
                ranked.append((length, len(ranked), f, suffix))
                break
    ranked.sort(key=lambda r: r[:2])
    grown, checked = [], set()
    for length, _, f, suffix in ranked:
        # the two shortest slow inputs, plus the best of any kind not seen yet
        kind = (f["kind"], f["restart"])
        if len(grown) >= 2 and kind in checked:
            continue
        g = rg_sim.growth(program, f["prefix"], f["pump"], suffix, mode)
        if g["growth"] in ("exponential", "polynomial"):
            checked.add(kind)
            grown.append((f, suffix, g))
            if g["growth"] == "exponential":
                grown = [grown[-1]]
                break
    if not grown:
        kinds = sorted({f["kind"] for f in found.findings} - {"bounded"})
        return settle(res, done, found, parsed, program, mode, kinds)
    f, suffix, g = grown[0]
    res["candidate"] = {"prefix": f["prefix"], "pump": f["pump"], "suffix": suffix}
    res["replay_steps"] = [{"pumps": n, "steps": s} for n, s in g["points"][-6:]]
    if g["growth"] == "exponential":
        return done("EXPONENTIAL", "RG104" if auto.abstract and f["kind"] != "exponential" else "RG101")
    res["degree"] = degree = settle_degree(program, f, suffix, mode, g)
    res["degree_bound"] = max(degree, f["degree"] or 0)
    inside = [x for x in grown if not x[0]["restart"]]
    if auto.abstract and not longest_is_linear(program, f, suffix, mode):
        return done("POLYNOMIAL", "RG104")
    done("POLYNOMIAL", "RG102" if inside else "RG103")
    if degree >= 3:
        res["severity"] = "high" if inside else "medium"
    return res


def settle(res, done, found, parsed, program, mode, kinds=()):
    """No candidate from the automaton grew. Decide between NONE FOUND and not decided, trying more inputs if needed."""
    count = found.readings() if not kinds and found.complete and not found.undecided and not found.dropped else None
    if count is not None:
        res["readings_bound"] = count
        return done("NONE FOUND")
    for prefix, pump, suffix in probes(parsed, found.a, res["notes"]):
        if rg_sim.cost(program, prefix, pump, suffix, mode) is None:
            continue
        g = rg_sim.growth(program, prefix, pump, suffix, mode)
        if g["growth"] not in ("exponential", "polynomial"):
            continue
        res["candidate"] = {"prefix": prefix, "pump": pump, "suffix": suffix}
        res["replay_steps"] = [{"pumps": n, "steps": s} for n, s in g["points"][-6:]]
        unbounded = kinds or found.dropped
        if g["growth"] == "exponential":
            done("EXPONENTIAL", "RG101" if unbounded else "RG104")
            res["severity"] = "high"
            return res
        res["degree"] = res["degree_bound"] = g["degree"]
        inside = mode != "search" or rg_sim.growth(program, prefix, pump, suffix, "match")["growth"] == "polynomial"
        done("POLYNOMIAL", ("RG102" if inside else "RG103") if unbounded else "RG104")
        if g["degree"] >= 3 and unbounded:
            res["severity"] = "high" if inside else "medium"
        return res
    if found.dropped and not found.undecided and not kinds and found.complete:
        return done("NONE FOUND")  # every ambiguous text matches, so there is nothing to retry
    if found.findings:
        f = found.findings[0]
        res["undecided_candidate"] = {k: f[k] for k in ("prefix", "pump", "suffix")}
    what = "%s ambiguity in the automaton" % " and ".join(kinds) if kinds else "the text can be read in many ways"
    return done("UNKNOWN", "RG190", "not decided: %s, but no input tried was slow in replay" % what)


def probes(parsed, auto, notes, limit=260):
    """Extra inputs: single characters, short words, and text made from each repeated or looked-at part."""
    rng = random.Random(1)
    sampler = rg_compare.Sampler(parsed, rng)
    reps = [r for r in auto.reps if not 0xD800 <= ord(r) <= 0xDFFF]
    words = reps[:14]
    looked = []
    for n in rg_parse.walk(parsed.tree):
        if n[0] in ("rep", "look") and len(words) < 60:
            for _ in range(4):
                sampler.caps = {}
                w = sampler.make(n[1] if n[0] == "rep" else n[3], 2)[:24]
                if w:
                    words.append(w)
                    if n[0] == "look":
                        looked.append(w)
    words += [w + x for w in looked[:4] for x in reps[:6]] + [x + w for w in looked[:4] for x in reps[:6]]
    if len(reps) <= 7:
        words += [x + y for x in reps for y in reps]
    if len(reps) <= 4:
        words += [x + y + z for x in reps for y in reps for z in reps]
    sampler.caps = {}
    lead = [""] + [w for w in (sampler.make(before_first_repeat(parsed.tree), 1)[:12],) if w]
    out, seen = [], set()
    for suffix in ["!", "", "\n!"] + reps[:3]:
        for w in words:
            for prefix in lead if suffix == "!" else lead[:1]:
                if (prefix, w, suffix) not in seen:
                    seen.add((prefix, w, suffix))
                    out.append((prefix, w, suffix))
    out = out[:limit]
    # A pattern may only get slow after a particular first character
    return out + [(x, w, "!") for x in reps[:7] for w in reps[:7] if (x, w, "!") not in seen]


def before_first_repeat(tree):
    """What comes before the first repeat, as a prefix to start from."""
    if tree[0] != "cat":
        return ("cat", [])
    head = []
    for n in tree[1]:
        if any(x[0] == "rep" for x in rg_parse.walk(n)):
            break
        head.append(n)
    return ("cat", head)


def settle_degree(program, f, suffix, mode, g):
    """Lower-order terms dominate short runs, so steep growth is measured again with a larger limit."""
    pts = [p[1] for p in g["points"]]
    if g["points"][-1][0] >= 200 or math.log(pts[-1] / pts[-2], 2) < 2.2:
        return g["degree"]
    for n in (g["points"][-1][0] * 2, g["points"][-1][0] * 4):
        try:
            pts.append(program.run(f["prefix"] + f["pump"] * n + suffix, mode, 800000)[2])
        except rg_sim.StepLimit:
            break
    return max(2, int(math.log(pts[-1] / pts[-2], 2) + 0.6))


def longest_is_linear(program, f, suffix, mode):
    """With large bounded repeats: does growth continue well past the bounds (True), or level off (False)?"""
    pts = []
    for n in (400, 800, 1600, 3200):
        try:
            pts.append(program.run(f["prefix"] + f["pump"] * n + suffix, mode, 1500000)[2])
        except rg_sim.StepLimit:
            break
    return len(pts) < 2 or pts[-1] / pts[-2] > 2.8


def suffixes(first, extra=()):
    out = []
    for s in [first, first + "!", "!", "\x00", "\n!", ""] + list(extra):
        if s not in out:
            out.append(s)
    return out
