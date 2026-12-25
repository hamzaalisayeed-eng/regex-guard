"""Ambiguity analysis on a position automaton.

A backtracking engine is slow on a failing input when the same text can be read in many ways.
  exponential: some state returns to itself on one word along two different paths
  polynomial:  a word loops on state p, leads from p to q, and also loops on q
"q starts anywhere" is one more loop when the pattern is searched for rather than anchored.
"""
from collections import deque

from rg_parse import MAX, has, invert, norm, walk, width

EOF_ = -1
SMALL_REPEAT = 6
MAX_STATES = 900
WORK = 2500000


class TooComplex(Exception):
    pass


class Builder:
    """Thompson-style graph. Nodes are ('char', ranges, next) or ('eps', [(target, label)])."""

    def __init__(self, parsed, mode):
        self.p, self.mode = parsed, mode
        self.nodes, self.notes, self.abstract = [], set(), False
        self.groups = {}
        for n in walk(parsed.tree):
            if n[0] == "grp":
                self.groups[n[1]] = n[3]
        self.accept = self.new(("accept",))
        self.done = self.new(("lookend",))
        self.ref_depth = 0
        self.entry = self.build(parsed.tree, self.accept)

    def new(self, node):
        self.nodes.append(node)
        if len(self.nodes) > MAX_STATES * 6:
            raise TooComplex("pattern expands to too many states")
        return len(self.nodes) - 1

    def eps(self, *edges):
        return self.new(("eps", list(edges)))

    def build(self, n, nxt):
        k = n[0]
        if k == "set":
            return self.new(("char", n[1], nxt))
        if k == "cat":
            items = self.atomic_idiom(n[1])
            for item in reversed(items):
                nxt = self.build(item, nxt)
            return nxt
        if k == "alt":
            return self.eps(*[(self.build(x, nxt), None) for x in n[1]])
        if k == "grp":
            return self.build(n[3], nxt)
        if k == "cond":
            self.notes.add("conditional group treated as a free choice")
            return self.eps((self.build(n[2], nxt), None), (self.build(n[3], nxt), None))
        if k == "ref":
            idx = self.p.names.get(n[1], n[1])
            self.notes.add("backreference treated as a repeat of its group")
            if idx not in self.groups or self.ref_depth > 2:
                raise TooComplex("nested backreferences")
            self.ref_depth += 1
            out = self.build(self.groups[idx], nxt)
            self.ref_depth -= 1
            return self.eps((out, None), (nxt, None)) if self.p.dialect == "js" else out
        if k == "at":
            return self.eps((nxt, self.anchor(n)))
        if k == "look":
            return self.look(n, nxt)
        if k == "atomic":
            return self.atomic(n[1], nxt)
        lo, hi, mode, body = n[2], n[3], n[4], n[1]
        if mode == "possessive":
            return self.atomic(("rep", body, lo, hi, "greedy"), nxt)
        if hi == 0:
            return nxt
        w = width(body)
        if w == (0, 0) and body[0] != "look":
            lo, hi = min(lo, 1), 1
        fixed = lo == hi and w[0] == w[1]
        loop_from = None
        if hi is None:
            loop_from = lo
            if lo > SMALL_REPEAT and (not fixed or lo > 60):
                loop_from, self.abstract = 2, True
        elif hi > SMALL_REPEAT and not (fixed and hi <= 60):
            loop_from, self.abstract = min(lo, 2), True
        if loop_from is not None:
            loop = self.new(None)
            inner = self.build(body, loop)
            self.nodes[loop] = ("eps", [(inner, loop), (nxt, None)])
            if loop_from == 0:
                return loop
            nxt = inner  # x+ enters the body directly
            lo, hi = loop_from - 1, loop_from - 1
        out = nxt
        for _ in range(hi - lo):
            nxt = self.eps((self.build(body, nxt), None), (out, None))
        for _ in range(lo):
            nxt = self.build(body, nxt)
        return nxt

    def atomic_idiom(self, items):
        """(?=(X))\\1 is how JavaScript spells the atomic group (?>X)."""
        out, i = [], 0
        while i < len(items):
            a = items[i]
            if (i + 1 < len(items) and a[0] == "look" and a[1] and not a[2] and a[3][0] == "grp"
                    and items[i + 1][0] == "ref" and self.p.names.get(items[i + 1][1], items[i + 1][1]) == a[3][1]):
                out.append(("atomic", a[3][3]))
                i += 2
            else:
                out.append(a)
                i += 1
        return out

    def atomic(self, body, nxt):
        inner = body
        while inner[0] == "cat" and len(inner[1]) == 1 or inner[0] == "grp":
            inner = inner[1][0] if inner[0] == "cat" else inner[3]
        if inner[0] == "set":
            return self.build(inner, nxt)
        if inner[0] == "rep" and inner[1][0] == "set" and inner[3] is None and inner[4] != "lazy":
            # Exact: such a group can only stop where the next character is outside the set
            stop = self.eps((nxt, ("next", invert(inner[1][1]), True)))
            return self.build(("rep", inner[1], inner[2], None, "greedy"), stop)
        if width(inner)[0] != width(inner)[1] or any(x[0] == "alt" for x in walk(inner)):
            self.notes.add("atomic group treated as an ordinary group")
        return self.build(body, nxt)

    def anchor(self, n):
        kind, ranges = n[1], n[2]
        if kind == "bos":
            return ("prev", (), True)
        if kind == "mbol":
            return ("prev", ranges, True)
        if kind == "eos":
            return ("next", (), True)
        if kind == "meol":
            return ("next", ranges, True)
        if kind == "eol":
            return ("eol", ranges, True)
        return ("word", ranges, kind == "nwordb")

    def look(self, n, nxt):
        ahead, neg, body = n[1:]
        while body[0] == "cat" and len(body[1]) == 1:
            body = body[1][0]
        sets = [x[1] for x in body[1]] if body[0] == "alt" and all(x[0] == "set" for x in body[1]) else None
        if body[0] == "set" or sets:
            merged = body[1] if not sets else None
            if sets:
                merged = norm([r for s in sets for r in s])
            return self.eps((nxt, ("next" if ahead else "prev", invert(merged) if neg else merged, neg)))
        if not ahead:
            if width(body)[1] is None:
                raise TooComplex("unbounded lookbehind is not modelled")
            self.notes.add("lookbehind assumed to pass")
            return self.eps((nxt, ("maybe",)))
        self.notes.add("lookahead assumed to pass")
        return self.eps((self.build(body, self.done), None), (nxt, ("maybe",)))


class Automaton:
    def __init__(self, parsed, mode="search", extra_sets=()):
        self.b = Builder(parsed, mode)
        self.empty_nwordb = parsed.empty_nwordb
        self.mode, self.notes, self.abstract = mode, self.b.notes, self.b.abstract
        self.after_dollar = False
        nodes = self.b.nodes
        labels = [lab for n in nodes if n and n[0] == "eps" for _, lab in n[1] if isinstance(lab, tuple)]
        self.prev_sets = sorted({lab[1] for lab in labels if lab[0] in ("prev", "word")})
        sets = {n[1] for n in nodes if n[0] == "char"} | {lab[1] for lab in labels if lab[0] != "maybe"} | set(extra_sets)
        self.uses_dollar = any(lab[0] == "eol" for lab in labels)
        self.sets = sets
        self.make_atoms(sorted(sets))
        self.memo, self.work = {}, 0
        # graph states: (char node or -1 for "not started yet", context of the previous character)
        self.ids, self.states, self.out = {}, [], []
        self.search = mode == "search"
        self.start = self.state(-1, None)
        i = 0
        while i < len(self.states):
            self.expand(i)
            i += 1
            if len(self.states) > MAX_STATES:
                raise TooComplex("pattern expands to more than %d states" % MAX_STATES)

    def make_atoms(self, sets):
        cuts = sorted({0} | {x for s in sets for lo, hi in s for x in (lo, hi + 1)})
        cuts = [c for c in cuts if c <= MAX]
        groups = {}
        for i, c in enumerate(cuts):
            end = cuts[i + 1] - 1 if i + 1 < len(cuts) else MAX
            sig = tuple(j for j, s in enumerate(sets) if has(s, c))
            groups.setdefault(sig, []).append((c, end))
        self.atoms, self.reps = [], []
        for sig, spans in groups.items():
            self.atoms.append(frozenset(sig))
            self.reps.append(pick(spans))
        if len(self.atoms) > 400:
            raise TooComplex("too many distinct character classes")
        self.set_id = {s: j for j, s in enumerate(sets)}

    def member(self, atom, ranges):
        return self.set_id[ranges] in self.atoms[atom]

    def context(self, atom):
        return tuple(self.member(atom, s) for s in self.prev_sets)

    def state(self, node, ctx):
        key = (node, ctx)
        if key not in self.ids:
            self.ids[key] = len(self.states)
            self.states.append(key)
            self.out.append(None)
        return self.ids[key]

    def passes(self, label, ctx, atom):
        """True, False, or None when the assertion is not modelled."""
        k = label[0]
        if k == "maybe":
            return None
        if k == "eol" and atom != EOF_:  # $ before a newline holds only if that newline is the last character
            return None if self.member(atom, label[1]) else False
        if k in ("next", "eol"):
            return label[2] if atom == EOF_ else self.member(atom, label[1])
        before = False if ctx is None else ctx[self.prev_sets.index(label[1])]
        if k == "prev":
            return label[2] if ctx is None else before
        if ctx is None and atom == EOF_:  # the empty string
            return label[2] and self.empty_nwordb
        after = atom != EOF_ and self.member(atom, label[1])
        return (before == after) == label[2]

    def closure(self, node, entered):
        """{(target, labels): path count capped at 2}. A loop body is entered once per step, as engines do."""
        key = (node, entered)
        if key in self.memo:
            return self.memo[key]
        n, out = self.b.nodes[node], {}
        if n[0] != "eps":
            out[(node, frozenset())] = 1
        else:
            for target, label in n[1]:
                now = entered
                if isinstance(label, int):
                    if label in entered:
                        continue
                    now, label = entered | {label}, None
                for (t, labs), count in self.closure(target, now).items():
                    k = (t, labs | {label} if label else labs)
                    out[k] = min(2, out.get(k, 0) + count)
                    self.work += 1
            if self.work > WORK // 4:
                raise TooComplex("too many ways through optional parts")
        self.memo[key] = out
        return out

    def expand(self, sid):
        node, ctx = self.states[sid]
        entry = self.b.entry if node == -1 else self.b.nodes[node][2]
        paths = self.closure(entry, frozenset())
        table, accept, sure = {}, {}, {}
        for (target, labels), count in paths.items():
            kind = self.b.nodes[target][0]
            for atom in list(range(len(self.atoms))) + [EOF_]:
                verdicts = [self.passes(lab, ctx, atom) for lab in labels]
                self.work += 1
                if False in verdicts:
                    continue
                certain = None not in verdicts
                if kind != "char":
                    if kind == "accept" and (self.mode != "fullmatch" or atom == EOF_):
                        accept[atom] = accept.get(atom, False) or certain
                    elif kind == "lookend":
                        accept.setdefault(atom, False)
                    continue
                if atom == EOF_ or not self.member(atom, self.b.nodes[target][1]):
                    continue
                if any(lab[0] == "eol" for lab in labels):
                    self.after_dollar = True
                t = self.state(target, self.context(atom))
                row = table.setdefault(atom, {})
                row[t] = min(2, row.get(t, 0) + count)
                if certain:
                    sure.setdefault(atom, set()).add(t)
        if node == -1 and self.search:
            for atom in range(len(self.atoms)):
                t = self.state(-1, self.context(atom))
                table.setdefault(atom, {})[t] = 1
                sure.setdefault(atom, set()).add(t)
        if self.work > WORK:
            raise TooComplex("pattern is too large to analyse")
        self.out[sid] = (table, accept, sure)

    # ---- set simulation (also used by the equivalence check) ----

    def step(self, states, atom, sure=False):
        out = set()
        for s in states:
            table, _, certain = self.out[s]
            out.update(certain.get(atom, ()) if sure else table.get(atom, ()))
        return frozenset(out)

    def accepts(self, states, atom, sure=False):
        return any(self.out[s][1].get(atom, False) if sure else atom in self.out[s][1] for s in states)

    def atom_of(self, ch):
        sig = frozenset(j for s, j in self.set_id.items() if has(s, ord(ch)))
        return self.atoms.index(sig)

    def matches(self, text):
        """Whole-string acceptance, for cross-checking against a real engine."""
        cur = frozenset([self.start])
        for ch in text:
            a = self.atom_of(ch)
            if self.mode != "fullmatch" and self.accepts(cur, a):
                return True
            cur = self.step(cur, a)
        return self.accepts(cur, EOF_)

    def word(self, atoms):
        return "".join(self.reps[a] for a in atoms)


def pick(spans):
    for want in ("a", "0", "A", " ", "-", "!", ".", "_"):
        if has(tuple(spans), ord(want)):
            return want
    for lo, hi in spans:
        for c in range(max(lo, 33), min(hi, 126) + 1):
            return chr(c)
    for lo, hi in spans:
        for c in range(lo, min(hi, lo + 5000) + 1):
            if not 0xD800 <= c <= 0xDFFF:
                return chr(c)
    return chr(spans[0][0])


def sccs(n, succ):
    """Iterative Tarjan. Returns component id per node."""
    index, low, comp, stack, on, count, ncomp = {}, {}, {}, [], set(), 0, 0
    for root in range(n) if isinstance(n, int) else n:
        if root in index:
            continue
        work = [(root, iter(succ(root)))]
        index[root] = low[root] = count
        count += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = count
                    count += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(succ(w))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp[w] = ncomp
                        if w == v:
                            break
                    ncomp += 1
    return comp


class Analysis:
    """findings: dicts with kind, prefix, pump, suffixes, degree. complete is False when a limit was hit."""

    def __init__(self, auto):
        self.a, self.findings, self.complete, self.budget = auto, [], True, WORK
        n = len(auto.states)
        self.succ = [sorted({t for row in auto.out[s][0].values() for t in row}) for s in range(n)]
        self.comp = sccs(n, lambda s: self.succ[s])
        members = {}
        for s, c in self.comp.items():
            members.setdefault(c, []).append(s)
        self.loops = {c: sorted(m) for c, m in members.items() if len(m) > 1 or m[0] in self.succ[m[0]]}
        self.expo = set()
        self.undecided = False    # ambiguity was seen that could neither be used nor ruled out
        self.dropped = False      # ambiguity was seen, and ruled out because every such text matches
        try:
            for c, m in self.loops.items():
                self.exponential(c, m)
            self.polynomial()
        except TooComplex:
            self.complete = False

    def spend(self, n=1):
        self.budget -= n
        if self.budget < 0:
            raise TooComplex("analysis budget used up")

    def exponential(self, c, members):
        inside, out = set(members), self.a.out
        for s in members:
            for atom, row in out[s][0].items():
                for t, count in row.items():
                    if t in inside and count > 1:
                        back = self.path(t, s, inside)
                        self.expo.add(c)
                        return self.add("exponential", s, [atom] + back, c, starts=members)
        # pairs of states reached by the same word
        def succ(pair):
            p, q = pair
            for atom, row in out[p][0].items():
                other = out[q][0].get(atom, ())
                for x in row:
                    if x in inside:
                        for y in other:
                            if y in inside:
                                self.spend()
                                yield (x, y)
        comp = sccs([(s, s) for s in members], succ)
        kinds = {}
        for (p, q), k in comp.items():
            kinds.setdefault(k, [None, None])[p != q] = (p, q)
        both = {k for k, (diag, off) in kinds.items() if diag and off}
        starts = [s for s in members if comp.get((s, s)) in both]
        for diag, off in kinds.values():
            if diag and off:
                self.expo.add(c)
                there = self.search(diag, lambda x: x[0] != x[1], inside, comp)
                back = self.search(there[1], lambda x: x == diag, inside, comp)
                return self.add("exponential", diag[0], there[0] + back[0], c, starts=starts)

    def search(self, start, goal, inside, comp):
        seen, todo = {start: None}, deque([start])
        while todo:
            cur = todo.popleft()
            p, q = cur
            for atom, row in self.a.out[p][0].items():
                other = self.a.out[q][0].get(atom, ())
                for x in row:
                    for y in other:
                        nxt = (x, y)
                        if x in inside and y in inside and comp.get(nxt) == comp[start]:
                            if goal(nxt):
                                return self.trace(seen, cur) + [atom], nxt
                            if nxt not in seen:
                                seen[nxt] = (cur, atom)
                                todo.append(nxt)
        raise TooComplex("internal: no path")

    @staticmethod
    def trace(seen, cur):
        word = []
        while seen[cur] is not None:
            cur, atom = seen[cur]
            word.append(atom)
        return word[::-1]

    def path(self, src, dst, inside=None):
        if src == dst:
            return []
        seen, todo = {src: None}, deque([src])
        while todo:
            cur = todo.popleft()
            for atom, row in self.a.out[cur][0].items():
                for t in row:
                    if t not in seen and (inside is None or t in inside):
                        seen[t] = (cur, atom)
                        if t == dst:
                            return self.trace(seen, t)
                        todo.append(t)
        return None

    def polynomial(self):
        reach = {}
        order = sorted(self.loops, reverse=True)  # Tarjan numbers components in reverse topological order
        for c in order:
            seen, todo = set(self.loops[c]), list(self.loops[c])
            while todo:
                for t in self.succ[todo.pop()]:
                    if t not in seen:
                        seen.add(t)
                        todo.append(t)
            reach[c] = seen
        edges = {}
        for c in order:
            for d in order:
                if c != d and self.loops[d][0] in reach[c]:
                    hit = self.pair(c, d, reach[c])
                    if hit:
                        edges.setdefault(c, []).append((d, hit))
        depth = {}
        for c in sorted(self.loops):
            depth[c] = max([1 + depth[d] for d, _ in edges.get(c, [])] or [0])
        for c, targets in edges.items():
            for d, (p, q, word) in targets:
                self.add("polynomial", p, word, c, q, 1 + max(1, depth[c]), target=d)

    def avoid_match(self, kind, comp, starts, target):
        """Look again for a repeated text, this time one that does not complete a match on the way.

        Returns (prefix, word, suffix, whole_pattern_fails) or None. Besides the ambiguous paths, the search carries
        every state the engine could be in ("live"), and drops a text as soon as one of them has matched. Repeating
        a text forever needs a cycle among the live sets, so if there is none, every repeated text matches.
        """
        a, best = self.a, None
        ends = [(p, None) for p in starts] if target is None else [(p, q) for p in starts for q in self.loops[target]]
        self.left = 400000
        gave_up = len(ends) > 40
        for p, q in ends[:40]:
            route = self.quiet_route(p)
            if route is None:
                continue
            for whole in (True, False):
                live = frozenset([a.start if whole else p if q is None else q])
                for x in route if whole else []:
                    live = None if live is None or a.accepts(live, x, True) else a.step(live, x, True)
                if live is None:
                    continue
                got, sure = self.repeatable(p, q, comp, target, route, live, whole)
                if got and got[3]:
                    return got
                best = best or got
                gave_up = gave_up or not sure
                if best:
                    break
            if self.left <= 0:
                gave_up = True
                break
        self.undecided = self.undecided or gave_up and best is None
        return best

    def repeatable(self, p, q, comp, target, route, live, whole):
        """((prefix, word, suffix, strict) or None, whether the search was exhaustive)."""
        end, tests, best, sure = p if q is None else q, 0, None, True
        graph, todo = {}, deque([live])
        while todo:
            cur = todo.popleft()
            if cur in graph:
                continue
            if len(graph) >= 12:
                sure = False
                break
            words, finished = self.segments(p, q, comp, target, cur, whole)
            sure = sure and finished
            graph[cur] = words
            for word, after in words:
                tests += 1
                if tests <= 25:
                    suffix, strict = self.failing_suffix(route, word, end)
                    if strict:
                        return (route, word, suffix, True), True
                    if suffix is not None:
                        best = best or (route, word, suffix, False)
                todo.append(after)
        # drop live sets that lead nowhere; anything left lies on, or leads to, a cycle
        while True:
            dead = [d for d, words in graph.items() if not any(after in graph for _, after in words)]
            if not dead:
                break
            for d in dead:
                del graph[d]
        return best, sure and not graph

    def segments(self, p, q, comp, target, live, whole):
        """All (word, live set afterwards) that read one ambiguous round without matching."""
        a, out, found = self.a, self.a.out, []
        inside = set(self.loops[comp])
        there = can = inside
        if target is not None:
            there, can = set(self.loops[target]), self.can_reach(self.loops[target][0])
        start = (p, p, q, False, live)
        seen, todo, limit = {start: None}, deque([start]), 60000
        while todo:
            node = todo.popleft()
            x, y, z, split, cur = node
            for atom, r1 in out[x][0].items():
                r2 = out[y][0].get(atom)
                r3 = {None: 1} if q is None else out[z][0].get(atom)
                if not r2 or not r3 or a.accepts(cur, atom, True):
                    continue
                after = a.step(cur, atom, True)
                for i, ways in r1.items():
                    if i not in inside:
                        continue
                    for j in r2:
                        if j not in can:
                            continue
                        for k in r3:
                            if q is not None and k not in there:
                                continue
                            limit -= 1
                            now = q is None and (split or i != j or ways > 1 and x == y)
                            nxt = (i, j, k, now, after | {i, j} if q is None or whole else after | {k})
                            if nxt in seen:
                                continue
                            seen[nxt] = (node, atom)
                            if (i, j, now) == (p, p, True) if q is None else (i, j, k) == (p, q, q):
                                found.append((self.trace(seen, node) + [atom], nxt[4]))
                            todo.append(nxt)
            if limit < 0 or len(found) > 60:
                self.left -= 60000 - max(limit, 0)
                return found, False
        self.left -= 60000 - limit
        return found, True

    def quiet_route(self, state):
        """Shortest way to a state, preferring one on which nothing has matched yet."""
        first = None
        for lead, begin in self.leads():
            rest = self.path(begin, state)
            if rest is None:
                continue
            route, cur = lead + rest, frozenset([self.a.start])
            first = first if first is not None else route
            for x in route:
                if self.a.accepts(cur, x, True):
                    break
                cur = self.a.step(cur, x, True)
            else:
                if not all(self.a.accepts(cur, x, True) for x in range(len(self.a.atoms))):
                    return route
        return first

    def bounded_probes(self):
        """One candidate per loop. Large {n,m} repeats can multiply without any unbounded ambiguity."""
        for c, members in list(self.loops.items())[:12]:
            s, inside = members[0], set(members)
            if self.a.states[s][0] == -1:
                continue
            for atom, row in self.a.out[s][0].items():
                t = next((t for t in row if t in inside), None)
                if t is not None:
                    self.add("bounded", s, [atom] + self.path(t, s, inside), c)
                    break

    def readings(self, cap=5000):
        """Upper bound on how many ways one text can be read from one start, or None if it may exceed `cap`.

        Without ambiguous loops the number is finite, but unrolled repeats and optional parts can still make it
        huge. Counts are only added for states that some text can reach together.
        """
        a, out = self.a, self.a.out
        if all(len(row) == 1 and max(row.values()) == 1 for s, (t, _, _) in enumerate(out) if a.states[s][0] != -1
               for row in t.values()):
            return 1
        steps = [{x: {t: n for t, n in row.items() if a.states[t][0] != -1} for x, row in t.items()} for t, _, _ in out]
        begin = [s for s in range(len(out)) if a.states[s][0] == -1]
        together, todo = {}, [(s, s) for s in begin]
        work = 600000
        seen = set(todo)
        while todo:
            p, q = todo.pop()
            for x, r1 in steps[p].items():
                for i in r1:
                    for j in steps[q].get(x, ()):
                        work -= 1
                        if (i, j) not in seen:
                            seen.add((i, j))
                            todo.append((i, j))
                            together.setdefault(i, set()).add(j)
            if work < 0:
                return None
        back = {}
        for p, table in enumerate(steps):
            for x, row in table.items():
                for t, n in row.items():
                    back.setdefault((t, x), []).append((p, n))
        most, count = 1, {s: 1 for s in begin}
        for _ in range(3 * len(out)):
            now = {}
            for (t, x), froms in back.items():
                live = [(p, n * count[p]) for p, n in froms if p in count]
                work -= len(live) ** 2
                for p, _n in live:
                    mates = together.get(p, ())
                    total = sum(n for q, n in live if q == p or q in mates)
                    if total > now.get(t, 0):
                        now[t] = total
            if work < 0:
                return None
            most = max(most, max(now.values(), default=0))
            if most > cap:
                return None
            if now == count:
                break
            count = now
        return most

    def pair(self, c, d, area):
        out = self.a.out
        ins, ous = set(self.loops[c]), set(self.loops[d])
        can = self.can_reach(self.loops[d][0]) & area
        for p in self.loops[c]:
            for q in self.loops[d]:
                if not set(out[p][0]) & set(out[q][0]):
                    continue
                start, goal = (p, p, q), (p, q, q)
                seen, todo = {start: None}, deque([start])
                while todo:
                    cur = todo.popleft()
                    x, y, z = cur
                    for atom, r1 in out[x][0].items():
                        r3 = out[z][0].get(atom)
                        r2 = out[y][0].get(atom)
                        if not r3 or not r2:
                            continue
                        for i in r1:
                            if i not in ins:
                                continue
                            for k in r3:
                                if k not in ous:
                                    continue
                                for j in r2:
                                    if j not in can:
                                        continue
                                    self.spend()
                                    nxt = (i, j, k)
                                    if nxt == goal:
                                        return p, q, self.trace(seen, cur) + [atom]
                                    if nxt not in seen:
                                        seen[nxt] = (cur, atom)
                                        todo.append(nxt)
        return None

    _back = None

    def can_reach(self, state):
        if self._back is None:
            self._back = [[] for _ in self.succ]
            for s, ts in enumerate(self.succ):
                for t in ts:
                    self._back[t].append(s)
            self._seen = {}
        if state not in self._seen:
            seen, todo = {state}, [state]
            while todo:
                for s in self._back[todo.pop()]:
                    if s not in seen:
                        seen.add(s)
                        todo.append(s)
            self._seen[state] = seen
        return self._seen[state]

    def add(self, kind, state, pump, comp, q=None, degree=None, starts=(), target=None):
        prefix = suffix = None
        for lead in self.leads():
            route = self.path(lead[1], state)
            if route is None:
                continue
            word, strict = self.failing_suffix(lead[0] + route, pump, state if q is None else q)
            if word is not None and (suffix is None or strict):
                prefix, suffix, whole = lead[0] + route, word, strict
                if strict:
                    break
        if kind != "bounded" and (suffix is None or not whole):
            better = self.avoid_match(kind, comp, starts or self.loops[comp], target)
            if better and (suffix is None or better[3]):
                prefix, pump, suffix, whole = better
        if suffix is None:
            self.dropped = self.dropped or kind != "bounded"
            return  # every way out of the loop matches, so the engine never has to go back
        self.findings.append({
            "kind": kind, "degree": degree, "prefix": self.a.word(prefix), "pump": self.a.word(pump),
            "suffix": self.a.word(suffix), "whole_pattern_fails": whole,
            "restart": self.a.states[state][0] == -1, "atoms": (tuple(prefix), tuple(pump))})

    def leads(self):
        """Where to begin: at the start, or for a search after one ignored character."""
        yield [], self.a.start
        if self.a.search:
            for atom in range(min(len(self.a.atoms), 40)):
                yield [atom], self.a.ids[(-1, self.a.context(atom))]

    def failing_suffix(self, prefix, pump, state):
        a = self.a
        for strict in (True, False):
            cur, ok = frozenset([a.start] if strict else [state]), True
            for atom in (prefix if strict else []) + pump * 3:
                if a.accepts(cur, atom, True):
                    ok = False
                    break
                cur = a.step(cur, atom, True) | (frozenset([state]) if not strict else frozenset())
            if not ok:
                continue
            seen, todo = {cur}, deque([(cur, [])])
            while todo and len(seen) < 400:
                now, word = todo.popleft()
                if not a.accepts(now, EOF_, True):
                    return word, strict
                if len(word) < 6:
                    for atom in range(len(a.atoms)):
                        if a.accepts(now, atom, True):
                            continue
                        nxt = a.step(now, atom, True)
                        if nxt not in seen:
                            seen.add(nxt)
                            todo.append((nxt, word + [atom]))
        return None, False
