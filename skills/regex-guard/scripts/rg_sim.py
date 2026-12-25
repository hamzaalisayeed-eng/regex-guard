"""A small backtracking matcher that counts its own steps.

It follows the same rules as the engines (greedy order, atomic groups, lookaround, backreferences) but
has a step limit, so a candidate string can be tried without risk and without a clock.
"""
import math

from rg_parse import has, width


class StepLimit(Exception):
    pass


class Program:
    def __init__(self, parsed):
        self.p, self.code, self.loops = parsed, [], 0
        self.js = parsed.dialect == "js"
        self.emit(parsed.tree)
        self.code.append(("match",))
        self.cache = {}

    def emit(self, n):
        c, k = self.code, n[0]
        if k == "set":
            c.append(("set", n[1], len(c)))
        elif k == "cat":
            for x in n[1]:
                self.emit(x)
        elif k == "alt":
            jumps = []
            for x in n[1][:-1]:
                at = len(c)
                c.append(None)
                self.emit(x)
                jumps.append(len(c))
                c.append(None)
                c[at] = ("split", at + 1, len(c))
            self.emit(n[1][-1])
            for j in jumps:
                c[j] = ("jump", len(c))
        elif k == "grp":
            c.append(("open", n[1]))
            self.emit(n[3])
            c.append(("close", n[1]))
        elif k == "rep":
            if n[4] == "possessive":
                return self.emit(("atomic", ("rep", n[1], n[2], n[3], "greedy")))
            i = self.loops
            self.loops += 1
            c.append(("init", i))
            at = len(c)
            c.append(None)
            self.emit(n[1])
            c.append(("jump", at))
            c[at] = ("loop", i, n[2], n[3], n[4] == "lazy", at + 1, len(c))
        elif k in ("atomic", "look"):
            at = len(c)
            c.append(None)
            self.emit(n[1] if k == "atomic" else n[3])
            c.append(("match",))
            if k == "atomic":
                c[at] = ("atomic", at + 1, len(c))
            elif n[1]:
                c[at] = ("ahead", at + 1, len(c), n[2])
            else:
                # A fixed-width lookbehind can only start at pos - width (Python requires this); variable-width tries every start
                lo, hi = width(n[3], self.p)
                c[at] = ("behind", at + 1, len(c), n[2], lo if lo == hi else None)
        elif k == "ref":
            c.append(("ref", self.p.names.get(n[1], n[1])))
        elif k == "cond":
            at = len(c)
            c.append(None)
            self.emit(n[2])
            j = len(c)
            c.append(None)
            c[at] = ("cond", self.p.names.get(n[1], n[1]), at + 1, len(c))
            self.emit(n[3])
            c[j] = ("jump", len(c))
        elif k == "at":
            c.append(("at", n[1], n[2]))

    def run(self, text, mode="search", limit=200000):
        """Returns (span or None, captures, steps). Raises StepLimit."""
        self.steps, self.limit, self.text = 0, limit, text
        blank = (None,) * (self.p.groups + 1)
        for start in range(len(text) + 1) if mode == "search" else (0,):
            got = self.go(0, start, blank, mode == "fullmatch", None)
            if got:
                return (start, got[0]), got[1], self.steps
        return None, None, self.steps

    def go(self, pc, pos, caps, full, end_at):
        code, text, n, cache = self.code, self.text, len(self.text), self.cache
        stack = [(pc, pos, caps, (None,) * self.loops)]
        while stack:
            pc, pos, caps, loops = stack.pop()
            while True:
                self.steps += 1
                if self.steps > self.limit:
                    raise StepLimit()
                op = code[pc]
                k = op[0]
                if k == "set":
                    if pos >= n:
                        break
                    key = (pc, text[pos])
                    ok = cache.get(key)
                    if ok is None:
                        ok = cache[key] = has(op[1], ord(text[pos]))
                    if not ok:
                        break
                    pos += 1
                    pc += 1
                elif k == "loop":
                    _, i, lo, hi, lazy, body, out = op
                    count, last = loops[i]
                    if self.js and pos == last and count > lo:
                        break  # JavaScript rejects an empty optional iteration; Python and PCRE just stop
                    if count >= lo and pos == last and not self.js or hi is not None and count >= hi:
                        pc = out
                        continue
                    inner = loops[:i] + ((count + 1, pos),) + loops[i + 1:]
                    if count < lo:
                        pc, loops = body, inner
                    elif lazy:
                        stack.append((body, pos, caps, inner))
                        pc = out
                    else:
                        stack.append((out, pos, caps, loops))
                        pc, loops = body, inner
                elif k == "split":
                    stack.append((op[2], pos, caps, loops))
                    pc = op[1]
                elif k == "jump":
                    pc = op[1]
                elif k == "init":
                    loops = loops[:op[1]] + ((0, -1),) + loops[op[1] + 1:]
                    pc += 1
                elif k == "open":
                    i = op[1]
                    caps = caps[:i] + ((pos, None, caps[i]),) + caps[i + 1:]
                    pc += 1
                elif k == "close":
                    i = op[1]
                    caps = caps[:i] + ((caps[i][0], pos),) + caps[i + 1:]
                    pc += 1
                elif k == "at":
                    if not self.at(op, pos, n):
                        break
                    pc += 1
                elif k == "match":
                    if full and pos != n or end_at is not None and pos != end_at:
                        break
                    return pos, caps
                elif k == "atomic":
                    got = self.go(op[1], pos, caps, False, None)
                    if not got:
                        break
                    pos, caps = got
                    pc = op[2]
                elif k == "ahead":
                    got = self.go(op[1], pos, caps, False, None)
                    if bool(got) == op[3]:
                        break
                    if got:
                        caps = got[1]
                    pc = op[2]
                elif k == "behind":
                    got = None
                    if op[4] is not None:
                        if pos >= op[4]:
                            got = self.go(op[1], pos - op[4], caps, False, pos)
                    else:
                        for s in range(pos, -1, -1):
                            got = self.go(op[1], s, caps, False, pos)
                            if got:
                                break
                    if bool(got) == op[3]:
                        break
                    if got:
                        caps = got[1]
                    pc = op[2]
                elif k == "ref":
                    g = caps[op[1]]
                    while g is not None and g[1] is None:  # still open: use the previous value
                        g = g[2]
                    if g is None:
                        if not self.js:
                            break
                    else:
                        part = text[g[0]:g[1]]
                        self.steps += len(part)
                        if text[pos:pos + len(part)] != part and not (
                                "i" in self.p.flags and text[pos:pos + len(part)].lower() == part.lower()):
                            break
                        pos += len(part)
                    pc += 1
                else:  # cond
                    g = caps[op[1]]
                    pc = op[2] if g is not None and g[1] is not None else op[3]
        return None

    def at(self, op, pos, n):
        kind, r, t = op[1], op[2], self.text
        if kind == "bos":
            return pos == 0
        if kind == "eos":
            return pos == n
        if kind == "eol":
            return pos == n or pos == n - 1 and t[pos] == "\n"
        if kind == "mbol":
            return pos == 0 or has(r, ord(t[pos - 1]))
        if kind == "meol":
            return pos == n or has(r, ord(t[pos]))
        if n == 0:
            return kind == "nwordb" and self.p.empty_nwordb
        a = pos > 0 and has(r, ord(t[pos - 1]))
        b = pos < n and has(r, ord(t[pos]))
        return (a != b) == (kind == "wordb")


def growth(program, prefix, pump, suffix, mode, limit=100000, max_length=20000):
    """How step counts grow with the number of pumps.

    Returns {"growth": exponential|polynomial|linear|short, "degree", "points": [(pumps, steps)]}.
    """
    points, small = [], []

    def steps(n, cap):
        try:
            return program.run(prefix + pump * n + suffix, mode, cap)[2]
        except StepLimit:
            return None
    over, cap = False, min(limit, 60000)
    for n in range(1, 27):
        s = steps(n, cap)
        if s is None:
            over = True
            break
        small.append((n, s))
        if n == 10 and small[9][1] - small[8][1] <= 1.4 * (small[5][1] - small[4][1]) + 1:
            break  # not exponential; go straight to the long inputs
    every = [b[1] / a[1] for a, b in zip(small, small[1:])]
    if len(every) >= 14 and min(every[-4:]) >= 1.25 and every[-1] >= 0.98 * every[-7]:
        # A slower exponential: the ratio holds steady, where a polynomial's keeps falling
        return {"growth": "exponential", "degree": None, "points": small}
    ratios = [b[1] / a[1] for a, b in zip(small, small[1:])][-4:]
    if len(small) >= 5 and min(ratios) >= 1.55 and (over or small[-1][0] >= 12):
        return {"growth": "exponential", "degree": None, "points": small}
    if over and len(small) < 5:
        # Tens of thousands of steps on a handful of characters, and rising fast
        rising = ratios + ([cap / small[-1][1]] if small else [])
        base = steps(0, cap)
        if (rising and min(rising) >= 1.55 or base and cap > 15 * base) and len(prefix + pump * (len(small) + 1) + suffix) < 200:
            return {"growth": "exponential", "degree": None, "points": small + [(len(small) + 1, cap)]}
        return {"growth": "short", "degree": None, "points": small}
    n = 8
    while n * len(pump) <= max_length:
        s = steps(n, limit)
        if s is None:
            break
        points.append((n, s))
        if len(points) > 3 and n * len(pump) >= 256 and s <= 2.2 * points[-2][1]:
            break
        n *= 2
    if len(points) < 3 and len(small) >= 12:  # steep, or a long pump: use the short inputs
        m = small[-1][0]
        points = [small[k - 1] for k in (m // 4, m // 2, m // 2 * 2)]
    if len(points) < 3:
        return {"growth": "short", "degree": None, "points": small + points}
    slope = math.log(points[-1][1] / points[-2][1], 2)
    if slope < 1.5:
        return {"growth": "linear", "degree": 1, "points": points}
    return {"growth": "polynomial", "degree": max(2, int(slope + 0.5)), "points": points}


def cost(program, prefix, pump, suffix, mode, cap=30000, max_length=800):
    """Length at which the replay passes `cap` steps, or None. A cheap way to rank candidates."""
    n, before = 4, None
    while len(pump) * n <= max_length or n <= 128:
        text = prefix + pump * n + suffix
        try:
            steps = program.run(text, mode, cap)[2]
        except StepLimit:
            return len(text)
        if before and len(text) >= 200 and n >= 64 and steps <= 2.2 * before:
            return None  # doubling the input only doubled the work
        before = steps
        n *= 2
    return None
