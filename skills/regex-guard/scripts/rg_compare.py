"""Compares two patterns on many strings in the real engine, and in the automaton when that is exact."""
import itertools
import random
from collections import deque

import rg_nfa
import rg_parse
from rg_prove import engine_command, stream

EDGE = ["\n", "\r", "\r\n", "\u2028", " ", "\t", "\v", "\u00a0", "\u00e9", "\u0663", "\u212a", "\u017f", "0", "a", "Z", "_",
        "-", ".", "\x00", "\U0001f600"]
MAX_GENERATED = 5000
MAX_EXAMPLE = 20000     # longest supplied example or bound probe that is tried
BOUND_MIN = 20          # repeats at or above this bound are also tried at n-1, n and n+1
MAX_BOUND_STRINGS = 60


def holds(node, target):
    return any(x is target for x in rg_parse.walk(node))


class Sampler:
    """Random strings that follow a pattern's tree. Assertions are ignored, so some will not match."""

    def __init__(self, parsed, rng):
        self.p, self.r = parsed, rng
        self.reps = {}
        self.groups = {n[1]: n[3] for n in rg_parse.walk(parsed.tree) if n[0] == "grp"}

    def char(self, ranges):
        if not ranges:
            return ""
        r = self.r
        if ranges not in self.reps:
            low = [(a, min(b, 126)) for a, b in ranges if a < 127 and b > 31]
            self.reps[ranges] = [(max(a, 32), b) for a, b in low] or [x for x in ranges[:50] if not 0xD800 <= x[0] <= 0xDFFF]
        lo, hi = r.choice(self.reps[ranges] if r.random() < 0.95 and self.reps[ranges] else ranges)
        c = r.choice([lo, hi, r.randint(lo, hi)])
        return "?" if 0xD800 <= c <= 0xDFFF else chr(c)

    def make(self, n, room, cap=2000):
        """At most cap characters: repeats stop building once the cap is reached."""
        k = n[0]
        if k == "set":
            return self.char(n[1]) if cap > 0 else ""
        if k == "cat":
            out, left = [], cap
            for x in n[1]:
                if left <= 0:
                    break
                part = self.make(x, room, left)
                out.append(part)
                left -= len(part)
            return "".join(out)
        if k == "alt":
            return self.make(self.r.choice(n[1]), room, cap)
        if k == "grp":
            s = self.make(n[3], room, cap)
            self.caps[n[1]] = s
            return s
        if k == "rep":
            lo, hi = n[2], n[3]
            top = lo + self.r.choice([0, 1, 1, 2, 3, room]) if self.r.random() < 0.95 else lo + room * 2
            if hi is not None:
                top = self.r.choice([min(top, hi), min(top, hi), hi if hi <= 300 else min(top, hi)])
            out, left = [], cap
            for _ in range(min(top, cap)):
                if left <= 0:
                    break
                part = self.make(n[1], max(1, room // 3), left)
                out.append(part)
                left -= len(part)
            return "".join(out)
        if k == "atomic":
            return self.make(n[1], room, cap)
        if k == "look":
            return self.make(n[3], 1, cap) if n[1] and not n[2] and self.r.random() < 0.3 else ""
        if k == "ref":
            return self.caps.get(self.p.names.get(n[1], n[1]), "")
        if k == "cond":
            return self.make(self.r.choice(n[2:]), room, cap)
        return ""

    def one(self):
        self.caps = {}
        return self.make(self.p.tree, self.r.choice([1, 2, 3, 6]))

    def forced(self, target, count):
        """A string in which the repeat node `target` runs exactly `count` times, or None if that does not fit."""
        self.caps = {}
        text = self.make_forced(self.p.tree, target, count, 1, MAX_EXAMPLE)
        return text

    def make_forced(self, n, target, count, room, cap):
        if n is target:
            out, left = [], cap
            for _ in range(count):
                if left <= 0:
                    return None
                part = self.make(n[1], 1, left)
                out.append(part)
                left -= len(part)
            return "".join(out)
        k = n[0]
        if k == "cat":
            out, left = [], cap
            for x in n[1]:
                if left <= 0:
                    return None
                part = self.make_forced(x, target, count, max(1, room // 3), left) if holds(x, target) \
                    else self.make(x, max(1, room // 3), left)
                if part is None:
                    return None
                out.append(part)
                left -= len(part)
            return "".join(out)
        if k == "alt":
            for x in n[1]:
                if holds(x, target):
                    return self.make_forced(x, target, count, room, cap)
            return self.make(n, room, cap)
        if k == "grp":
            s = self.make_forced(n[3], target, count, room, cap)
            if s is not None:
                self.caps[n[1]] = s
            return s
        if k in ("atomic", "look"):
            inner = n[1] if k == "atomic" else n[3]
            if not holds(inner, target):
                return self.make(n, room, cap)
            return self.make_forced(inner, target, count, room, cap)
        if k == "rep":
            lo, hi = n[2], n[3]
            reps = max(lo, 1)
            if hi is not None:
                reps = min(reps, hi)
            if reps == 0:
                return None
            out, left = [], cap
            for _ in range(reps):
                if left <= 0:
                    return None
                part = self.make_forced(n[1], target, count, max(1, room // 3), left)
                if part is None:
                    return None
                out.append(part)
                left -= len(part)
            return "".join(out)
        if k == "cond":
            for x in n[2:]:
                if holds(x, target):
                    return self.make_forced(x, target, count, room, cap)
            return self.make(n, room, cap)
        return self.make(n, room, cap)


def mutate(s, rng, alphabet):
    for _ in range(rng.choice([1, 1, 2, 3])):
        i = rng.randint(0, len(s))
        what = rng.randrange(6)
        if what == 0:
            s = s[:i] + s[i + 1:]
        elif what == 1:
            s = s[:i] + rng.choice(alphabet) + s[i:]
        elif what == 2:
            s = s[:i] + rng.choice(alphabet) + s[i + 1:]
        elif what == 3:
            s = s[:i] + s[max(0, i - 2):]
        elif what == 4:
            s = s[:i]
        else:
            s += "\n"
    return s


def example_ok(s, is_bytes):
    return len(s) <= MAX_EXAMPLE and (not is_bytes or all(ord(c) < 256 for c in s))


def bound_strings(parsed, warnings):
    """Strings at n-1, n and n+1 for each large finite repeat bound, so a bound difference is actually exercised."""
    rng, out, seen = random.Random(1), [], set()
    for p in parsed:
        for n in rg_parse.walk(p.tree):
            if n[0] != "rep":
                continue
            lo, hi = n[2], n[3]
            lo_w, hi_w = rg_parse.width(n[1])
            for b in sorted({x for x in (lo, hi) if x is not None and x >= BOUND_MIN}):
                if lo_w != hi_w or not lo_w:
                    warnings.append("repeat bound %d was not exercised at the bound: the repeated part has variable length" % b)
                    continue
                if b * lo_w > MAX_EXAMPLE:
                    warnings.append("repeat bound %d was not exercised at the bound: the input would be longer than %d characters"
                                    % (b, MAX_EXAMPLE))
                    continue
                for k in (b - 1, b, b + 1):
                    if k < 0:
                        continue
                    s = Sampler(p, rng).forced(n, k)
                    if s is None:
                        warnings.append("repeat bound %d was not exercised at the bound" % b)
                        continue
                    if s not in seen:
                        seen.add(s)
                        out.append(s)
    if len(out) > MAX_BOUND_STRINGS:
        warnings.append("%d repeat bound strings were not tried (only the first %d were)" % (
            len(out) - MAX_BOUND_STRINGS, MAX_BOUND_STRINGS))
        out = out[:MAX_BOUND_STRINGS]
    return out


def strings_for(parsed, autos, extra, bounds, mode, count, seed, is_bytes=False):
    rng = random.Random(seed)
    out, seen = [], set()

    def put(s, cap=MAX_GENERATED):
        if s not in seen and len(s) <= cap and (not is_bytes or all(ord(c) < 256 for c in s)):
            seen.add(s)
            out.append(s)
    for s in extra:
        put(s, MAX_EXAMPLE)
    for s in bounds:
        put(s, MAX_EXAMPLE)
    given = len(out)
    put("")
    alphabet = []
    for a in autos:
        alphabet += [r for r in a.reps if r not in alphabet and not 0xD800 <= ord(r) <= 0xDFFF]
    edge = [e for e in EDGE if not is_bytes or all(ord(c) < 256 for c in e)]
    short = (alphabet or ["a", "0", " "])[:12]
    for size in range(1, 6):
        if len(short) ** size > count // 3:
            break
        for t in itertools.product(short, repeat=size):
            put("".join(t))
    for e in edge:
        put(e)
    samplers, tries = [Sampler(p, rng) for p in parsed], 0
    while len(out) < count + given and tries < count * 4:
        tries += 1
        s = rng.choice(samplers).one()
        if tries % 5 < 3:
            s = mutate(s, rng, alphabet + edge if tries % 2 else alphabet or edge)
        if mode != "fullmatch" and tries % 7 == 0:
            s = rng.choice(edge + alphabet) + s + rng.choice(edge + alphabet)
        put(s)
    # Shortest first: if one pattern hangs on longer strings, the short ones are already compared
    return sorted(out, key=len), given


def run_all(side, strings, mode, idle, total, node):
    """Rows per string: list of spans, None for no match, or 'timeout' / 'error' / 'untested'."""
    rows, more, info, start, hangs = ["untested"] * len(strings), {}, {}, 0, 0
    while start < len(strings) and hangs < 4:
        job = {"task": "match", "patterns": [side["pattern"]], "flags": side["flags"], "mode": mode,
               "bytes": side["bytes"], "strings": strings[start:]}
        at, why = start, None
        for x in stream(job, side["engine"], idle, total, node):
            if "error" in x:
                raise ValueError("%s: %s" % (side["engine"], x["error"]))
            if "groups" in x:
                info.update(x)
            if "ready" in x:
                info["version"] = x["ready"]
            if "i" in x:
                at = start + x["i"]
                rows[at] = "error" if "failed" in x else x["row"]
                more[at] = x.get("all")
                at += 1
            why = x.get("stopped", why)
        if why != "idle" or at >= len(strings):
            break
        rows[at] = "timeout"
        hangs += 1
        start = at + 1
    if "groups" not in info:
        raise ValueError("%s did not start" % side["engine"])
    return rows, more, info


def to_points(row, text):
    """JavaScript counts UTF-16 units; convert to characters."""
    if not isinstance(row, list) or all(ord(c) < 0x10000 for c in text):
        return row
    where, k = {}, 0
    for i, c in enumerate(text):
        where[k] = i
        k += 2 if ord(c) > 0xFFFF else 1
    where[k] = len(text)
    return [[where.get(a, a), where.get(b, b)] if a >= 0 else [a, b] for a, b in row]


def automaton_check(parsed, mode, limit=20000):
    """'same', ('different', text), or None when the automaton is not exact or too large."""
    try:
        first = [rg_nfa.Automaton(p, mode) for p in parsed]
        sets = first[0].sets | first[1].sets
        a, b = [rg_nfa.Automaton(p, mode, sets) for p in parsed]
    except rg_nfa.TooComplex:
        return None
    for x in (a, b):
        if x.notes or x.abstract or x.after_dollar or x.uses_dollar and mode != "fullmatch":
            return None
    start = (frozenset([a.start]), frozenset([b.start]))
    seen, todo = {start}, deque([(start, "")])
    while todo:
        (p, q), text = todo.popleft()
        if a.accepts(p, rg_nfa.EOF_) != b.accepts(q, rg_nfa.EOF_):
            return "different", text
        for atom in range(len(a.atoms)):
            pair = []
            for m, s in ((a, p), (b, q)):
                early = s == "yes" or mode != "fullmatch" and m.accepts(s, atom)
                pair.append("yes" if early else m.step(s, atom))
            if pair == ["yes", "yes"]:
                continue
            if "yes" in pair:
                other, m = (pair[1], b) if pair[0] == "yes" else (pair[0], a)
                if not m.accepts(other, rg_nfa.EOF_):
                    return "different", text + a.reps[atom]
                return None  # accepted early on one side only; leave that to the string test
            pair = tuple(pair)
            if pair not in seen and any(pair):
                seen.add(pair)
                if len(seen) > limit:
                    return None
                todo.append((pair, text + a.reps[atom]))
    return "same"


def compare(old, new, mode="fullmatch", strings=(), count=4000, seed=0, idle=1.0, total=60.0, node=None,
            ignore_groups=False):
    """old/new: dicts with pattern, engine, flags, bytes."""
    res = {"verdict": "UNKNOWN", "reason": None, "mode": mode, "tested": 0, "matched_by_both": 0, "from_user": 0,
           "difference": None, "automaton": "not applicable", "warnings": [], "timeouts": {"old": 0, "new": 0}}
    parsed, autos, model = [], [], None
    for side in (old, new):
        if engine_command(side["engine"], node) is None:
            res["reason"] = "node was not found on PATH"
            return res
        try:
            parsed.append(rg_parse.parse(side["pattern"], side["engine"], side["flags"], side["bytes"]))
        except rg_parse.RegexError as e:
            res["reason"] = "invalid %s pattern: %s" % (side["engine"], e)
            return res
        except rg_parse.Unsupported as e:
            res["warnings"].append("not modelled, so fewer strings were generated from it: %s" % e)
    for p in parsed:
        try:
            autos.append(rg_nfa.Automaton(p, mode))
        except rg_nfa.TooComplex:
            pass
    is_bytes = old["bytes"] or new["bytes"]
    model = None
    if len(parsed) == 2:
        model = automaton_check(parsed, mode)
        if model == "same":
            res["automaton"] = "same"
        elif model:
            res["automaton"] = "different"
    distinct = list(dict.fromkeys(strings))
    kept = [s for s in distinct if example_ok(s, is_bytes)]
    too_long = sum(1 for s in distinct if len(s) > MAX_EXAMPLE)
    not_bytes = len(distinct) - len(kept) - too_long
    if too_long:
        res["warnings"].append("%d supplied string(s) were not tested because they are longer than %d characters"
                               % (too_long, MAX_EXAMPLE))
    if not_bytes:
        res["warnings"].append("%d supplied string(s) were not tested because a bytes pattern cannot match their characters"
                               % not_bytes)
    res["from_user"] = len(kept)
    extra = kept + ([model[1]] if model and model != "same" else [])
    bounds = bound_strings(parsed, res["warnings"])
    res["warnings"] = list(dict.fromkeys(res["warnings"]))
    todo, given = strings_for(parsed, autos, extra, bounds, mode, count, seed, is_bytes)
    try:
        rows_a, more_a, info_a = run_all(old, todo, mode, idle, total, node)
        rows_b, more_b, info_b = run_all(new, todo, mode, idle, total, node)
    except ValueError as e:
        res["reason"] = str(e)
        return res
    res["engines"] = {"old": info_a.get("version"), "new": info_b.get("version")}
    groups = not ignore_groups
    if info_a["groups"] != info_b["groups"]:
        res["warnings"].append("group count differs: old has %d, new has %d. Code that reads groups by number may break; "
                               "only the overall match was compared." % (info_a["groups"], info_b["groups"]))
        groups = False
    if sorted(info_a["names"]) != sorted(info_b["names"]):
        res["warnings"].append("group names differ: old %s, new %s" % (sorted(info_a["names"]), sorted(info_b["names"])))
    diffs = []
    for i, (s, x, y) in enumerate(zip(todo, rows_a, rows_b)):
        for name, row in (("old", x), ("new", y)):
            if row in ("timeout", "error"):
                res["timeouts"][name] += 1
        if isinstance(x, str) or isinstance(y, str):
            continue
        res["tested"] += 1
        x = to_points(x, s) if old["engine"] == "js" else x
        y = to_points(y, s) if new["engine"] == "js" else y
        all_x = to_points(more_a.get(i), s) if old["engine"] == "js" else more_a.get(i)
        all_y = to_points(more_b.get(i), s) if new["engine"] == "js" else more_b.get(i)
        if x and y:
            res["matched_by_both"] += 1
        kind = "match" if bool(x) != bool(y) else None if not x else "span" if x[0] != y[0] else \
            "groups" if groups and x != y else "later matches" if all_x != all_y else None
        if kind:
            if kind == "later matches":
                x, y = all_x, all_y
            rank = (("match", "span", "groups", "later matches").index(kind), len(s), s)
            diffs.append((rank, {"kind": kind, "string": s, "old": x, "new": y}))
    if diffs:
        res["verdict"] = "DIFFERENT"
        res["difference"] = min(diffs, key=lambda d: d[0])[1]
        res["difference_count"] = len(diffs)
        return res
    if model and model != "same":
        res["reason"] = "the automaton expected a difference on %r that the engine did not show" % model[1]
        return res
    skipped = len(todo) - res["tested"]
    if not res["matched_by_both"]:
        res["reason"] = "no tested string matched, so agreement means little; supply real examples with --strings"
    elif res["tested"] < 300 or res["matched_by_both"] < 5:
        res["reason"] = "too little was compared: %d of %d strings, %d matched by both" % (
            res["tested"], len(todo), res["matched_by_both"])
    else:
        res["verdict"] = "NO DIFFERENCE FOUND"
    if skipped:
        res["warnings"].append("%d strings were not compared because an engine ran out of time or failed" % skipped)
    return res
