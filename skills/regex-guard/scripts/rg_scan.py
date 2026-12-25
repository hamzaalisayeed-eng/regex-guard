"""Finds regular expressions in Python and JavaScript/TypeScript source. Reads files only; runs nothing."""
import ast
import os
import re

PY = (".py", ".pyi", ".pyw")
JS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
JSX = (".js", ".mjs", ".cjs", ".jsx", ".tsx")
OTHER = (".go", ".java", ".kt", ".rb", ".php", ".cs", ".rs", ".swift", ".scala", ".pl", ".vue", ".svelte", ".astro", ".html",
         ".ipynb", ".lua", ".c", ".cc", ".cpp", ".sh")
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "bower_components", "__pycache__", ".venv", "venv", ".tox", ".nox", "dist",
             "build", ".next", ".mypy_cache", ".pytest_cache", "site-packages", "vendor", ".eggs", "coverage"}
MAX_FILE = 3000000
METHODS = {"compile": None, "match": "match", "fullmatch": "fullmatch", "search": "search", "findall": "search",
           "finditer": "search", "split": "search", "sub": "search", "subn": "search"}
FLAG = {"I": "i", "IGNORECASE": "i", "M": "m", "MULTILINE": "m", "S": "s", "DOTALL": "s", "X": "x", "VERBOSE": "x",
        "A": "a", "ASCII": "a", "U": "", "UNICODE": "", "L": "L", "LOCALE": "L", "DEBUG": "", "NOFLAG": ""}
USES_RE = re.compile(rb"\b(?:re|regex)\b")
IGNORE = re.compile(r"regex-guard:[ \t]?ignore")


class Dynamic(Exception):
    pass


def item(file, line, engine, pattern, flags, mode, call, is_bytes=False):
    return {"file": file, "line": line, "engine": engine, "pattern": pattern, "flags": flags, "mode": mode, "call": call,
            "bytes": is_bytes}


# ---- Python ----

class PyScan(ast.NodeVisitor):
    def __init__(self, tree):
        self.modules, self.functions, self.found, self.dynamic = set(), {}, [], []
        self.consts, self.uses, counts = {}, {}, {}
        self.star, self.defined, self.top_assigned = False, set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name in ("re", "regex"):
                        self.modules.add(a.asname or a.name)
            elif isinstance(n, ast.ImportFrom) and n.module in ("re", "regex") and not n.level:
                for a in n.names:
                    if a.name == "*":
                        self.star = True
                    else:
                        self.functions[a.asname or a.name] = a.name
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defined.add(n.name)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                counts[n.id] = counts.get(n.id, 0) + 1
            elif isinstance(n, ast.arg):
                counts[n.arg] = counts.get(n.arg, 0) + 1
            elif isinstance(n, ast.Attribute) and n.attr in METHODS:
                name = n.value.id if isinstance(n.value, ast.Name) else n.value.attr if isinstance(n.value, ast.Attribute) else None
                if name:
                    self.uses.setdefault(name, set()).add(METHODS[n.attr])
        # Names assigned exactly once, at module level, are safe to look up
        for n in tree.body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                if counts.get(n.targets[0].id) == 1:
                    self.consts[n.targets[0].id] = n.value
        for n in tree.body:
            targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AnnAssign, ast.AugAssign)) else []
            for t in targets:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        self.top_assigned.add(x.id)
        self.target = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and len(n.targets) == 1:
                t = n.targets[0]
                name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else None
                self.target[id(n.value)] = name
                if isinstance(t, ast.Name) and isinstance(n.value, ast.Attribute) and isinstance(n.value.value, ast.Name) \
                        and n.value.value.id in self.modules and n.value.attr in METHODS:
                    # rc = re.compile; rc(...) calls re.compile
                    if counts.get(t.id) == 1 and t.id not in self.defined and t.id not in self.functions:
                        self.functions[t.id] = n.value.attr
                    else:
                        self.dynamic.append((n.lineno, "re." + n.value.attr,
                                             "alias is reassigned or shadowed, so calls through it are not checked"))
            elif isinstance(n, ast.Attribute):
                self.target[id(n.value)] = "." + n.attr
        self.visit(tree)

    def value(self, n, depth=0):
        if depth > 20:
            raise Dynamic("too deep")
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)):
            return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            a, b = self.value(n.left, depth + 1), self.value(n.right, depth + 1)
            if type(a) is type(b):
                return a + b
        if isinstance(n, ast.Name) and n.id in self.consts:
            return self.value(self.consts[n.id], depth + 1)
        if isinstance(n, ast.JoinedStr):
            out = ""
            for v in n.values:
                if isinstance(v, ast.FormattedValue):
                    if v.conversion != -1 or v.format_spec:
                        raise Dynamic("formatted")
                    v = v.value
                part = self.value(v, depth + 1)
                if not isinstance(part, str):
                    raise Dynamic("bytes in f-string")
                out += part
            return out
        raise Dynamic(type(n).__name__)

    def flag(self, n, depth=0):
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.BitOr, ast.Add)):
            return self.flag(n.left, depth + 1) + self.flag(n.right, depth + 1)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in self.modules and n.attr in FLAG:
            return FLAG[n.attr]
        if isinstance(n, ast.Name):
            if self.functions.get(n.id) in FLAG:
                return FLAG[self.functions[n.id]]
            if n.id in self.consts and depth < 10:
                return self.flag(self.consts[n.id], depth + 1)
        if isinstance(n, ast.Constant) and n.value == 0:
            return ""
        raise Dynamic("flags")

    def visit_Call(self, n):
        self.generic_visit(n)
        f, name = n.func, None
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in self.modules:
            name = f.attr
        elif isinstance(f, ast.Name):
            name = self.functions.get(f.id)
            if name is None and self.star and f.id in METHODS and f.id not in self.defined and f.id not in self.top_assigned:
                name = f.id  # from re import *
        if name not in METHODS:
            return
        kw = {k.arg: k.value for k in n.keywords}
        arg = n.args[0] if n.args else kw.get("pattern")
        call = "re." + name
        if arg is None or isinstance(arg, ast.Starred) or None in kw:
            return self.dynamic.append((n.lineno, call, "arguments are unpacked"))
        place = {"compile": 1, "split": 3, "sub": 4, "subn": 4}.get(name, 2)
        try:
            pattern = self.value(arg)
            flag_node = kw.get("flags") or (n.args[place] if len(n.args) > place else None)
            flags = "".join(sorted(set(self.flag(flag_node)))) if flag_node is not None else ""
        except Dynamic as e:
            return self.dynamic.append((n.lineno, call, "flags are not a constant" if str(e) == "flags" else
                                        "pattern is built at run time"))
        mode = METHODS[name]
        if mode is None:
            at = self.target.get(id(n)) or ""
            uses = {METHODS.get(at[1:])} if at.startswith(".") else self.uses.get(at, set())
            uses = uses - {None}
            mode = "fullmatch" if uses == {"fullmatch"} else "match" if uses and uses <= {"match", "fullmatch"} else "search"
        is_bytes = isinstance(pattern, bytes)
        self.found.append((n.lineno, pattern.decode("latin-1") if is_bytes else pattern, flags, mode, call, is_bytes))


def scan_python(text, name):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = PyScan(ast.parse(text))
    return [item(name, line, "python", p, fl, m, c, b) for line, p, fl, m, c, b in s.found], \
        [{"file": name, "line": line, "call": c, "reason": r} for line, c, r in s.dynamic]


# ---- JavaScript / TypeScript ----

ID_START = re.compile(r"[A-Za-z_$\u0080-\uffff\\#@]")
SPACE = re.compile(r"[\s\ufeff]+")
PLAIN = re.compile(r"'[^'\\\n]*'|\"[^\"\\\n]*\"")
MAYBE = re.compile(r"RegExp|/[^/*\n][^\n]*/")   # a file without either has nothing to report
ID = re.compile(r"[\w$\u0080-\uffff\\#@]+")
NUM = re.compile(r"(?:0[xXbBoO][\da-fA-F_]+n?|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?n?)")
# After these words an expression starts, so a slash begins a regex
BEFORE_EXPR = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else", "await",
               "yield", "default", "extends"}
ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


class Lost(Exception):
    def __init__(self, pos, why):
        self.pos, self.why = pos, why


class JsScan:
    """A tokenizer that knows just enough syntax to tell a regex from a division."""

    def __init__(self, text, jsx):
        self.t, self.i, self.jsx = text, 0, jsx
        self.tokens = []   # (kind, value, position): id num str tpl regex punct
        self.run(None)

    def push(self, kind, value, pos):
        self.tokens.append((kind, value, pos))

    def expects_value(self, closed):
        """Is an expression expected here? closed describes the last ')' or '}'."""
        if not self.tokens:
            return True
        kind, v, _ = self.tokens[-1]
        if kind in ("num", "str", "tpl", "regex", "jsx"):
            return False
        if kind == "id":
            before = self.tokens[-2][1] if len(self.tokens) > 1 else None
            return v in BEFORE_EXPR and before not in (".", "?.")
        if v in (")", "}"):
            return closed
        if v in ("++", "--"):  # postfix after a value, otherwise prefix
            prev = self.tokens[-2] if len(self.tokens) > 1 else None
            return not prev or not (prev[0] in ("id", "num") or prev[1] in (")", "]"))
        if v == "!":  # prefix not, or TypeScript's postfix non-null assertion (foo! / 2 is a division)
            prev = self.tokens[-2] if len(self.tokens) > 1 else None
            if prev and (prev[0] in ("num", "str", "tpl", "regex", "jsx", "id") or prev[1] in (")", "]", "}")):
                before = self.tokens[-3][1] if len(self.tokens) > 2 else None
                return prev[0] == "id" and prev[1] in BEFORE_EXPR and before not in (".", "?.")
            return True
        return v != "]"

    def run(self, stop):
        """Reads until an unmatched `stop`. Used recursively for ${...} and JSX {...}."""
        t, n = self.t, len(self.t)
        stack, closed = [], True
        if self.i == 0 and t.startswith("#!"):
            self.i = (t.find("\n") + 1) or n
        while self.i < n:
            c, pos = t[self.i], self.i
            if c.isspace() or c == "\ufeff":
                self.i = SPACE.match(t, pos).end()
            elif t.startswith("//", pos):
                self.i = min([x for x in (t.find("\n", pos), n) if x >= 0])
            elif t.startswith("/*", pos):
                end = t.find("*/", pos + 2)
                if end < 0:
                    raise Lost(pos, "unterminated comment")
                self.i = end + 2
            elif c in "'\"":
                self.push("str", self.string(c), pos)
            elif c == "`":
                self.template(pos)
            elif c == "/" and self.expects_value(closed):
                self.regex(pos)
            elif c == "<" and self.jsx and self.expects_value(closed) and re.match(r"<(?:>|[A-Za-z_$])", t[pos:pos + 2]) \
                    and not self.generic_arrow(pos):
                self.element()
                self.push("jsx", "", pos)
            elif c.isdigit() or c == "." and t[pos + 1:pos + 2].isdigit():
                self.i = NUM.match(t, pos).end()
                self.push("num", t[pos:self.i], pos)
            elif ID_START.match(c):
                self.i = ID.match(t, pos).end()
                self.push("id", t[pos:self.i], pos)
            else:
                if c in "([{":
                    prev = self.tokens[-1] if self.tokens else ("", "", 0)
                    if c == "(":
                        before = self.tokens[-2][1] if len(self.tokens) > 1 else ""
                        control = prev[0] == "id" and prev[1] in ("if", "while", "for", "with") and before != "."
                        stack.append((c, control or prev[1] == "await" and before == "for"))
                    elif c == "{":
                        # an object literal is a value; a block is not
                        literal = self.expects_value(closed) and not (
                            not self.tokens or prev[1] in (";", "{", "}", ")", "=>", "else", "do") or
                            prev[1] == ":" and self.after_label(stack))
                        stack.append((c, not literal))
                    else:
                        stack.append((c, False))
                elif c in ")]}":
                    if not stack:
                        if c == stop:
                            self.i += 1
                            return
                        raise Lost(pos, "unbalanced " + c)
                    opener, flag = stack.pop()
                    if opener + c not in ("()", "[]", "{}"):
                        raise Lost(pos, "unbalanced " + c)
                    closed = flag
                two = t[pos:pos + 2]
                v = two if two in ("=>", "++", "--", "?.") else c
                self.i += len(v)
                self.push("punct", v, pos)
        if stop or stack:
            raise Lost(n, "file ended inside brackets")

    def after_label(self, stack):
        """After 'case x:' or 'label:' a brace opens a block. In an object it is a value."""
        return not stack or stack[-1] == ("{", True)

    def generic_arrow(self, pos):
        return re.match(r"<\s*[\w$]+\s*(?:,|extends\s|>\s*\()", self.t[pos:pos + 80]) is not None and not self.jsx_like(pos)

    def jsx_like(self, pos):
        m = re.match(r"<\s*([\w$]+)\s*>", self.t[pos:pos + 80])
        return bool(m) and ("</" + m.group(1)) in self.t[pos:]

    def string(self, quote):
        t, out = self.t, []
        start = self.i
        m = PLAIN.match(t, start)
        if m:
            self.i = m.end()
            return t[start + 1:self.i - 1]
        self.i += 1
        while True:
            c = t[self.i:self.i + 1]
            if not c or c == "\n":
                raise Lost(start, "unterminated string")
            if c == quote:
                self.i += 1
                return "".join(out)
            if c == "\\":
                out.append(self.escaped())
            else:
                out.append(c)
                self.i += 1

    def escaped(self):
        t = self.t
        c = t[self.i + 1:self.i + 2]
        self.i += 2
        if c == "x" or c == "u":
            m = re.compile(r"[\da-fA-F]{2}" if c == "x" else r"[\da-fA-F]{4}|\{[\da-fA-F]+\}").match(t, self.i)
            if m:
                self.i = m.end()
                v = int(m.group().strip("{}"), 16)
                return chr(v) if v <= 0x10FFFF else ""
            return c
        if c == "\r" and t[self.i:self.i + 1] == "\n":
            self.i += 1
            return ""
        return "" if c in ("\n", "\r", "\u2028", "\u2029") else ESC.get(c, c)

    def template(self, pos):
        """Pushes ('tpl', text or None when it has ${...}, pos). String.raw keeps backslashes."""
        t, raw, cooked, plain = self.t, [], [], True
        prev = [x[1] for x in self.tokens[-3:]]
        self.i += 1
        while True:
            c = t[self.i:self.i + 1]
            if not c:
                raise Lost(pos, "unterminated template literal")
            if c == "`":
                self.i += 1
                break
            if c == "\\":
                a = self.i
                cooked.append(self.escaped())
                raw.append(t[a:self.i])
            elif t.startswith("${", self.i):
                self.i += 2
                plain = False
                keep, self.tokens = self.tokens, []
                try:
                    self.run("}")
                finally:
                    keep.extend(self.tokens)
                    self.tokens = keep
            else:
                raw.append(c)
                cooked.append(c)
                self.i += 1
        if prev == ["String", ".", "raw"]:
            del self.tokens[-3:]
            self.push("tpl", "".join(raw) if plain else None, pos)
        else:
            tagged = self.tokens and self.tokens[-1][0] == "id" and not self.expects_value(True)
            self.push("tpl", "".join(cooked) if plain and not tagged else None, pos)

    def regex(self, pos):
        t, i, in_class = self.t, pos + 1, False
        while True:
            c = t[i:i + 1]
            if not c or c in "\n\r\u2028\u2029":
                raise Lost(pos, "unterminated regular expression")
            if c == "\\":
                i += 1
            elif in_class:
                in_class = c != "]"
            elif c == "[":
                in_class = True
            elif c == "/":
                break
            i += 1
        m = re.compile(r"[A-Za-z]*").match(t, i + 1)
        self.i = m.end()
        self.push("regex", (t[pos + 1:i], m.group()), pos)

    def element(self):
        """Skips one JSX element, tokenizing the {expressions} in it."""
        t, start = self.t, self.i
        depth = 0
        while True:
            # at '<'
            closing = t.startswith("</", self.i)
            self.i += 2 if closing else 1
            selfclose = False
            while True:
                c = t[self.i:self.i + 1]
                if not c:
                    raise Lost(start, "unterminated JSX")
                if c == ">":
                    self.i += 1
                    break
                if t.startswith("/>", self.i):
                    selfclose = True
                    self.i += 2
                    break
                if c in "'\"":
                    end = t.find(c, self.i + 1)
                    if end < 0:
                        raise Lost(self.i, "unterminated JSX attribute")
                    self.i = end + 1
                elif c == "{":
                    self.i += 1
                    self.nested()
                elif t.startswith("/*", self.i):
                    self.i = (t.find("*/", self.i) + 2) if "*/" in t[self.i:] else len(t)
                else:
                    self.i += 1
            depth += -1 if closing else 0 if selfclose else 1
            if depth <= 0:
                return
            while True:  # children
                c = t[self.i:self.i + 1]
                if not c:
                    raise Lost(start, "unterminated JSX")
                if c == "<":
                    break
                self.i += 1
                if c == "{":
                    self.nested()

    def nested(self):
        self.push("punct", "(", self.i)
        self.run("}")
        self.push("punct", ")", self.i)


def scan_js(text, name):
    if not MAYBE.search(text):
        return [], [], None
    jsx = name.lower().endswith(JSX)
    s, lost = JsScan.__new__(JsScan), None
    s.t, s.i, s.jsx, s.tokens = text, 0, jsx, []
    try:
        s.run(None)
    except (Lost, RecursionError) as e:
        lost = (getattr(e, "pos", s.i), getattr(e, "why", "nested too deeply"))
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())

    def line(pos):
        lo, hi = 0, len(starts)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if starts[mid] <= pos else (lo, mid)
        return lo + 1
    found, dynamic, tk = [], [], s.tokens
    consts, counts = {}, {}
    for a, b in zip(tk, tk[1:]):
        if a[0] == "id" and b[1] == "=" and b[0] == "punct":
            counts[a[1]] = counts.get(a[1], 0) + 1
    for k in range(len(tk) - 4):
        if tk[k][:2] == ("id", "const") and tk[k + 1][0] == "id" and tk[k + 2][1] == "=" and tk[k + 3][0] in ("str", "tpl") \
                and tk[k + 4][1] in (";", "const", "let", "var", "function", "export") and counts.get(tk[k + 1][1]) == 1:
            consts[tk[k + 1][1]] = tk[k + 3][1]

    def add(pos, pattern, flags, call):
        found.append(item(name, line(pos), "js", pattern, flags, "match" if "y" in flags else "search", call))
    for k, (kind, v, pos) in enumerate(tk):
        if kind == "regex":
            before = [x[1] for x in tk[max(0, k - 2):k]]
            follow = [x[1] for x in tk[k + 1:k + 3]]
            if before == ["RegExp", "("] and follow[:1] == [","]:
                continue  # new RegExp(/x/, flags) is handled below
            add(pos, v[0], v[1], "/literal/")
        elif kind == "id" and v == "RegExp" and tk[k + 1:k + 2] and tk[k + 1][1] == "(" and tk[k + 1][0] == "punct" \
                and (k == 0 or tk[k - 1][1] not in (".", "class", "function") or k > 1 and tk[k - 2][1] in (
                    "window", "globalThis", "global")):
            args = split_args(tk, k + 2)
            if args is None:
                continue
            pattern = constant(args[0], consts) if args else ""
            flags = constant(args[1], consts) if len(args) > 1 else ""
            if len(args) and len(args[0]) == 1 and args[0][0][0] == "regex":
                pattern = args[0][0][1][0]
                if len(args) == 1:
                    continue  # new RegExp(/x/) is already listed as a literal
            if pattern is None or flags is None:
                dynamic.append({"file": name, "line": line(pos), "call": "RegExp()",
                                "reason": "pattern is built at run time" if pattern is None else "flags are not a constant"})
            else:
                add(pos, pattern or "(?:)", flags, "RegExp()")
    return found, dynamic, None if lost is None else {"file": name, "line": line(lost[0]), "reason": lost[1]}


def split_args(tk, k):
    args, cur, depth = [], [], 0
    while k < len(tk):
        kind, v, _ = tk[k]
        if kind == "punct" and v in ("(", "[", "{"):
            depth += 1
        elif kind == "punct" and v in (")", "]", "}"):
            if depth == 0:
                if cur:
                    args.append(cur)
                return args
            depth -= 1
        if kind == "punct" and v == "," and depth == 0:
            args.append(cur)
            cur = []
        else:
            cur.append(tk[k])
        k += 1
    return None


def constant(tokens, consts):
    out = ""
    for j, (kind, v, _) in enumerate(tokens):
        if j % 2:
            if (kind, v) != ("punct", "+"):
                return None
        elif kind in ("str", "tpl") and v is not None:
            out += v
        elif kind == "id" and consts.get(v) is not None:
            out += consts[v]
        else:
            return None
    return out if len(tokens) % 2 else None


# ---- files ----

def files(paths, include_vendored=False, skipped=None):
    for path in paths:
        if os.path.isfile(path):
            yield path
            continue
        for root, dirs, names in os.walk(path):
            keep = []
            for d in sorted(dirs):
                if not include_vendored and d in SKIP_DIRS:
                    if skipped is not None:
                        skipped[d] = skipped.get(d, 0) + 1
                else:
                    keep.append(d)
            dirs[:] = keep
            for n in sorted(names):
                yield os.path.join(root, n)


def scan(paths, include_vendored=False):
    out = {"found": [], "dynamic": [], "problems": [], "ignored": 0, "skipped_folders": {},
           "counts": {"python_files": 0, "js_files": 0, "minified_skipped": 0, "unsupported_source_files": {}}}
    for p in paths:
        if not os.path.exists(p):
            raise FileNotFoundError("no such file or folder: " + p)
    counts = out["counts"]
    for path in files(paths, include_vendored, out["skipped_folders"]):
        ext = os.path.splitext(path)[1].lower()
        if ext in OTHER:
            counts["unsupported_source_files"][ext] = counts["unsupported_source_files"].get(ext, 0) + 1
        if ext not in PY + JS:
            continue
        name = path.replace(os.sep, "/")
        if ext in JS and (".min." in os.path.basename(path)) and path not in paths:
            counts["minified_skipped"] += 1
            continue
        try:
            if os.path.getsize(path) > MAX_FILE:
                out["problems"].append({"file": name, "line": 0, "reason": "larger than %d MB" % (MAX_FILE // 1000000)})
                continue
            with open(path, "rb") as f:
                raw = f.read()
            if ext in PY:
                counts["python_files"] += 1
                # A file that never names the module cannot use it; UTF-16 and similar are left to the parser
                found, dyn = scan_python(raw, name) if USES_RE.search(raw) or b"\0" in raw else ([], [])
            else:
                counts["js_files"] += 1
                found, dyn, lost = scan_js(raw.decode("utf-8", "replace"), name)
                if lost:
                    lost["reason"] = "could only read up to here (%s)" % lost["reason"]
                    out["problems"].append(lost)
        except (SyntaxError, ValueError, RecursionError, OSError, MemoryError) as e:
            out["problems"].append({"file": name, "line": getattr(e, "lineno", 0) or 0,
                                    "reason": "could not be parsed: %s" % (getattr(e, "msg", None) or type(e).__name__)})
            continue
        lines = raw.decode("utf-8", "replace").split("\n")
        for f in found:
            near = lines[max(0, f["line"] - 2):f["line"]]
            if any(IGNORE.search(x) for x in near[-1:]) or len(near) == 2 and IGNORE.search(near[0]) and \
                    near[0].strip()[:1] in ("#", "/"):
                out["ignored"] += 1
            else:
                out["found"].append(f)
        out["dynamic"] += dyn
    return out
