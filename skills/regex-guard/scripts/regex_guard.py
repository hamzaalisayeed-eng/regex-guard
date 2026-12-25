#!/usr/bin/env python3
"""regex-guard: find, prove and repair slow regular expressions in your own code.

  scan         list and check every regex in Python and JavaScript/TypeScript files
  analyze      look for ambiguity in one pattern and build a worst-case input
  prove        time that input in the real engine, in a process that is killed at a limit
  compare      test whether an old and a new pattern behave the same
  portability  what changes between Python, JavaScript, PCRE and Go
  doctor       check this machine; tips: advice for first use

Exit codes: 0 nothing found, 1 something found, 2 bad arguments or input, 3 unknown (no answer, not a pass).
"""
import argparse
import json
import os
import re
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rg_analyze  # noqa: E402
import rg_compare  # noqa: E402
import rg_parse  # noqa: E402
import rg_port  # noqa: E402
import rg_prove  # noqa: E402
import rg_scan  # noqa: E402

VERSION = "1.0.0"
LEVELS = ["info", "low", "medium", "high"]
TIPS = """First-use tips:
  1. Shells mangle regexes. Use --at file.py:12 or --file pattern.txt instead of pasting the pattern.
  2. analyze finds candidates; prove measures them. Quote the prove line when reporting.
  3. Tell it how the pattern is called (--mode fullmatch|match|search). It changes the answer.
  4. Before replacing a pattern, run compare with real examples: --strings examples.txt"""


class Usage(Exception):
    pass


def show(text):
    """Printable, unambiguous form of a string."""
    return json.dumps(text, ensure_ascii=True)


def short(text, n=100):
    s = text.encode("unicode_escape").decode("ascii") if any(ord(c) < 32 or ord(c) > 126 for c in text) else text
    return s if len(s) <= n else s[:n - 3] + "..."


def read_text(path, limit=5000000):
    data = sys.stdin.buffer.read(limit + 1) if path == "-" else None
    if data is None:
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    if len(data) > limit:
        raise Usage("%s is larger than %d MB" % (path, limit // 1000000))
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Usage("%s is not UTF-8" % path)


def pattern_from(text, engine, flags, mode, is_bytes, file, at):
    """One pattern from an argument, a file, or a source location."""
    given = [x for x in (text, file, at) if x is not None]
    if len(given) != 1:
        raise Usage("give exactly one of: PATTERN, --file, --at FILE:LINE")
    if at:
        path, _, line = at.rpartition(":")
        if not path or not line.isdigit():
            raise Usage("--at needs FILE:LINE, for example --at src/app.py:42")
        got = rg_scan.scan([path])
        hits = [f for f in got["found"] if f["line"] == int(line)]
        if not hits:
            near = sorted({f["line"] for f in got["found"]}, key=lambda x: abs(x - int(line)))[:5]
            why = [d["reason"] for d in got["dynamic"] if d["line"] == int(line)]
            raise Usage("no readable regex at %s%s%s" % (at, " (%s)" % why[0] if why else "",
                                                         "; nearest lines: %s" % ", ".join(map(str, sorted(near))) if near else ""))
        if len({(h["pattern"], h["flags"]) for h in hits}) > 1:
            raise Usage("%d different patterns on that line; use --file for one of:\n  %s" % (
                len(hits), "\n  ".join(h["pattern"] for h in hits)))
        h = hits[0]
        return {"pattern": h["pattern"], "engine": h["engine"], "flags": flags if flags is not None else h["flags"],
                "mode": mode or h["mode"], "bytes": h["bytes"]}
    if file:
        text = read_text(file)
        text = text[:-2] if text.endswith("\r\n") else text[:-1] if text.endswith("\n") else text
    m = re.match(r"(?s)/(.+)/([dgimsuvy]*)\Z", text) if engine == "js" else None
    if m and flags is None:
        text, flags = m.group(1), m.group(2)
    return {"pattern": text, "engine": engine, "flags": flags or "", "mode": mode or "search", "bytes": is_bytes}


def one(a):
    return pattern_from(a.pattern, a.engine, a.flags, a.mode, a.bytes, a.file, a.at)


def emit(a, data, lines):
    if a.json:
        print(json.dumps(data, indent=2, ensure_ascii=True))
    else:
        for x in lines:
            print(x)


def describe(r, prefix="  "):
    out = []
    if r.get("code"):
        out.append("%s%s %s: %s" % (prefix, r["code"], r["severity"], r["title"]))
        if r["degree"]:
            out[-1] += " (about length^%d)" % r["degree"]
    if r.get("reason"):
        out.append("%s%s" % (prefix, r["reason"]))
    if r.get("candidate"):
        c = r["candidate"]
        out.append("%sworst-case input: %s + %s * N + %s" % (prefix, show(c["prefix"]), show(c["pump"]), show(c["suffix"])))
        if r.get("replay_steps"):
            out.append("%sreplay: %s" % (prefix, ", ".join("%d repeats = %d steps" % (p["pumps"], p["steps"])
                                                             for p in r["replay_steps"][-4:])))
    return out


def analyze_text(r):
    out = ["%s  [%s, %s]  %s" % (r["verdict"], r["dialect"], r["mode"], short(r["pattern"]))] + describe(r)
    if r["code"]:
        out += ["  why: " + r["why"], "  fix: " + r["fix"]]
    for n in r["notes"]:
        out.append("  note: " + n)
    if r["verdict"] == "NONE FOUND":
        out.append("  No slow case found in this tool's model of the engine. That is strong evidence, not a guarantee.")
    return out


def cmd_analyze(a):
    p = one(a)
    r = rg_analyze.analyze(p["pattern"], p["engine"], p["flags"], p["mode"], p["bytes"])
    emit(a, r, analyze_text(r))
    return {"NONE FOUND": 0, "UNKNOWN": 3, "INVALID": 2}.get(r["verdict"], 1)


def candidates_for(a, p, r):
    given = [x is not None for x in (a.prefix, a.pump, a.suffix)]
    if any(given):
        if a.pump is None:
            raise Usage("--pump (the part to repeat) is needed with --prefix or --suffix")
        return [{"prefix": a.prefix or "", "pump": a.pump, "suffix": a.suffix or ""}], "yours"
    if r["candidate"]:
        c = r["candidate"]
        # Engines may reject short inputs early, so also try one padded past the minimum length
        padded = dict(c, suffix=c["suffix"] + "!" * 40)
        return [c, padded], "from analyze"
    out = []
    if r.get("undecided_candidate"):
        c = r["undecided_candidate"]
        out += [c, dict(c, suffix=c["suffix"] + "!")]
    try:
        reps = rg_analyze.rg_nfa.Automaton(rg_parse.parse(p["pattern"], p["engine"], p["flags"], p["bytes"]), p["mode"]).reps
    except (ValueError, rg_analyze.rg_nfa.TooComplex, RecursionError):
        reps = ["a", "0", " "]
    for c in reps[:4]:
        out.append({"prefix": "", "pump": c, "suffix": "\x00!"})
    return out, "generic probes, because analyze had no slow candidate"


def prove_one(a, p, r):
    cands, source = candidates_for(a, p, r)
    best = None
    for c in cands:
        got = rg_prove.prove(p["pattern"], p["engine"], p["flags"], p["mode"], c, p["bytes"], a.timeout, node=a.node)
        got["candidate"], got["candidate_source"] = c, source
        if best is None or got["verdict"] == "CONFIRMED" or best["verdict"] == "NOT REPRODUCED" and got["verdict"] == "UNKNOWN":
            best = got
        if best["verdict"] == "CONFIRMED" or not got["points"] and got["reason"]:
            break
    if best["verdict"] == "NOT REPRODUCED" and source.startswith("generic") and r["verdict"] != "NONE FOUND":
        best["verdict"], best["reason"] = "UNKNOWN", "generic inputs were fast, but the pattern was not fully analysed"
    return best


def prove_text(p, g):
    out = ["%s  [%s %s, %s]  %s" % (g["verdict"], g["engine"], g["engine_version"] or "", p["mode"], short(p["pattern"])),
           "  " + (g["reason"] or "")]
    c = g["candidate"]
    out.append("  input (%s): %s + %s * N + %s" % (g["candidate_source"], show(c["prefix"]), show(c["pump"]), show(c["suffix"])))
    pts = [x for x in g["points"] if x["s"] >= 1e-5] or g["points"]
    if pts:
        step = max(1, len(pts) // 5)
        some = pts[::-1][::step][:6][::-1]
        out.append("  measured: " + ", ".join("%d chars %.3g ms" % (x["len"], x["s"] * 1000) for x in some))
    if g.get("killed_at"):
        out.append("  killed at the time limit on %d characters" % g["killed_at"]["len"])
    if g["one_second_at_length"]:
        out.append("  one match takes about 1 second at roughly %d characters on this machine" % g["one_second_at_length"])
    if g["verdict"] == "NOT REPRODUCED":
        out.append("  This input is fast here. Other inputs, engines or versions may differ.")
    if g["verdict"] == "UNKNOWN":
        out.append("  Unknown is not a pass: try another input with --prefix/--pump/--suffix, or a longer --timeout.")
    return out


def cmd_prove(a):
    if not 1 <= a.timeout <= 300:
        raise Usage("--timeout must be between 1 and 300 seconds")
    p = one(a)
    if p["engine"] not in ("python", "js"):
        raise Usage("prove runs Python and JavaScript only")
    r = rg_analyze.analyze(p["pattern"], p["engine"], p["flags"], p["mode"], p["bytes"])
    if r["verdict"] == "INVALID":
        raise Usage("invalid pattern: " + r["reason"])
    g = prove_one(a, p, r)
    g["pattern"], g["mode"], g["flags"], g["analysis"] = p["pattern"], p["mode"], p["flags"], r["verdict"]
    emit(a, g, prove_text(p, g))
    return {"CONFIRMED": 1, "NOT REPRODUCED": 0}.get(g["verdict"], 3)


def read_strings(path):
    text = read_text(path)
    if path.lower().endswith(".json"):
        data = json.loads(text)
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            raise Usage("a .json strings file must hold a list of strings")
        return data
    return [x[:-1] if x.endswith("\r") else x for x in text.split("\n")]


def cmd_compare(a):
    old = pattern_from(a.old, a.engine, a.flags, a.mode, a.bytes, a.old_file, a.old_at)
    new = pattern_from(a.new, a.new_engine or old["engine"], a.new_flags, a.mode, old["bytes"], a.new_file, a.new_at)
    if a.new_flags is None and a.new_at is None and not new["flags"]:
        new["flags"] = "".join(f for f in old["flags"] if f in rg_parse.FLAGS[new["engine"]])
    if {old["engine"], new["engine"]} - {"python", "js"}:
        raise Usage("compare runs Python and JavaScript only; for others see portability")
    mode = a.mode or old["mode"]
    strings = read_strings(a.strings) if a.strings else []
    r = rg_compare.compare(old, new, mode, strings, a.count, a.seed, node=a.node, ignore_groups=a.ignore_groups)
    r["old"], r["new"] = old, new
    out = ["%s  [%s]" % (r["verdict"], mode), "  old: %s /%s/%s" % (old["engine"], short(old["pattern"]), old["flags"]),
           "  new: %s /%s/%s" % (new["engine"], short(new["pattern"]), new["flags"])]
    if r["reason"]:
        out.append("  " + r["reason"])
    d = r["difference"]
    if d:
        what = {"match": "one matches and the other does not", "span": "both match, but a different part",
                "groups": "same match, but a group captured something else",
                "later matches": "the first match agrees, but later ones (findall, sub, split) do not"}[d["kind"]]
        out += ["  first difference: %s" % show(d["string"]), "    " + what,
                "    old: %s" % spans(d["old"], d["string"]), "    new: %s" % spans(d["new"], d["string"]),
                "  %d of %d compared strings differ" % (r["difference_count"], r["tested"])]
    if r["tested"] and not d:
        out.append("  %d strings compared, %d matched by both, %d supplied by you" % (r["tested"], r["matched_by_both"], r["from_user"]))
    if r["automaton"] == "same":
        out.append("  automaton: both accept the same strings in this tool's model (says nothing about positions or groups)")
    if r["verdict"] == "NO DIFFERENCE FOUND":
        out.append("  This is testing, not proof.")
    for w in r["warnings"]:
        out.append("  warning: " + w)
    emit(a, r, out)
    return {"NO DIFFERENCE FOUND": 0, "DIFFERENT": 1}.get(r["verdict"], 3)


def spans(row, text):
    if row is None:
        return "no match"
    return ", ".join("group unset" if x < 0 else "%d-%d %s" % (x, y, show(text[x:y])) for x, y in row[:8])


def cmd_portability(a):
    p = one(a)
    targets = a.to or [t for t in rg_parse.DIALECTS if t != p["engine"]]
    res = [rg_port.check(p["pattern"], p["engine"], t, p["flags"], p["bytes"]) for t in targets]
    out = []
    for r in res:
        out.append("%s -> %s: %s" % (rg_port.NAME[r["from"]], rg_port.NAME[r["to"]], r["status"]))
        if r["reason"]:
            out.append("  " + r["reason"])
        for f in r["findings"]:
            out.append("  %s %s at %d %s: %s%s" % (f["code"], f["level"], f["position"], short(f["text"], 30), f["message"],
                                                  " (+%d more)" % f["more"] if f["more"] else ""))
            out.append("    fix: " + f["fix"])
        if r.get("note"):
            out.append("  note: " + r["note"])
    emit(a, {"results": res}, out)
    status = {r["status"] for r in res}
    return 2 if "INVALID" in status else 1 if status & {"DIFFERS", "REJECTED", "NEEDS A RECENT VERSION"} else 3 if "UNKNOWN" in status else 0


def cmd_scan(a):
    got = rg_scan.scan(a.paths, a.include_vendored)
    rows, cache, unresolved = [], {}, 0
    if a.list:
        lines = ["%s:%d  %s [%s %s] %s" % (f["file"], f["line"], f["call"], f["flags"] or "-", f["mode"], short(f["pattern"])) for f in got["found"]]
        emit(a, {"found": got["found"], "skipped": got["dynamic"], "problems": got["problems"], "counts": got["counts"],
                  "skipped_folders": got["skipped_folders"]}, lines + summary(got, len(got["found"])))
        return 3 if got["problems"] else 0
    total = len({(f["engine"], f["pattern"], f["flags"], f["mode"], f["bytes"]) for f in got["found"]})
    for f in got["found"]:
        key = (f["engine"], f["pattern"], f["flags"], f["mode"], f["bytes"])
        if key not in cache:
            if sys.stderr.isatty() and len(cache) % 25 == 0:
                print("\r%d of %d patterns" % (len(cache), total), end="", file=sys.stderr, flush=True)
            r = cache[key] = rg_analyze.analyze(f["pattern"], f["engine"], f["flags"], f["mode"], f["bytes"])
            slow = r["verdict"] in ("EXPONENTIAL", "POLYNOMIAL") and LEVELS.index(r["severity"]) >= LEVELS.index(a.min_severity)
            if a.prove and (slow or r["verdict"] == "UNKNOWN"):
                a.prefix = a.pump = a.suffix = None
                g = r["proof"] = prove_one(a, f, r)
                if g["verdict"] == "CONFIRMED" and not slow:  # timing settled what the analysis could not
                    poly = g["growth"] == "polynomial"
                    r.update(verdict="POLYNOMIAL" if poly else "EXPONENTIAL", severity="medium" if poly else "high",
                             candidate=g["candidate"], reason="not decided by the analysis, but slow when timed")
        r = cache[key]
        rows.append(dict(r, file=f["file"], line=f["line"], call=f["call"]))
    if sys.stderr.isatty() and total:
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr)
    found = [r for r in rows if r["verdict"] in ("EXPONENTIAL", "POLYNOMIAL")]
    unknown = [r for r in rows if r["verdict"] in ("UNKNOWN", "INVALID")]
    keep = [r for r in found if LEVELS.index(r["severity"]) >= LEVELS.index(a.min_severity)]
    keep.sort(key=lambda r: (-LEVELS.index(r["severity"]), r["file"], r["line"]))
    lines = []
    for r in keep:
        lines.append("%s:%d  %s [%s]" % (r["file"], r["line"], short(r["pattern"]), r["mode"]))
        lines += describe(r, "    ")
        if r.get("proof"):
            lines.append("    prove (%s): %s - %s" % (r["proof"]["engine"], r["proof"]["verdict"], r["proof"]["reason"]))
    if unknown:
        lines.append("Not resolved (unknown, not a pass):")
        for r in unknown[:a.max_unknown]:
            timed = "; timed: " + r["proof"]["verdict"] if r.get("proof") else ""
            lines.append("  %s:%d  %s - %s%s" % (r["file"], r["line"], short(r["pattern"], 60), r["reason"], timed))
        if len(unknown) > a.max_unknown:
            lines.append("  ... and %d more (--json lists all)" % (len(unknown) - a.max_unknown))
    counts = {s: sum(r["severity"] == s for r in found) for s in LEVELS[::-1][:3]}
    lines += summary(got, len(rows))
    lines.append("Findings: %d high, %d medium, %d low; %d unresolved; %d with none found%s" % (
        counts["high"], counts["medium"], counts["low"], len(unknown), len(rows) - len(found) - len(unknown),
        "" if len(keep) == len(found) else " (%d below --min-severity %s not shown)" % (len(found) - len(keep), a.min_severity)))
    data = {"findings": keep, "unresolved": unknown, "skipped": got["dynamic"], "problems": got["problems"],
            "ignored": got["ignored"], "patterns": len(rows), "severity_counts": counts, "counts": got["counts"],
            "skipped_folders": got["skipped_folders"]}
    emit(a, data, lines)
    return 1 if keep else 3 if unknown or got["problems"] else 0


def summary(got, n):
    c = got["counts"]
    out = ["Read %d Python and %d JavaScript/TypeScript files, %d patterns." % (c["python_files"], c["js_files"], n)]
    if got["dynamic"]:
        out.append("Not checked: %d calls whose pattern or flags are only known at run time: %s%s" % (
            len(got["dynamic"]), ", ".join("%s:%d" % (d["file"], d["line"]) for d in got["dynamic"][:5]),
            ", ..." if len(got["dynamic"]) > 5 else ""))
    for p in got["problems"][:10]:
        out.append("Not fully read: %s:%s %s" % (p["file"], p["line"], p["reason"]))
    if len(got["problems"]) > 10:
        out.append("  ... and %d more" % (len(got["problems"]) - 10))
    if got["skipped_folders"]:
        out.append("Skipped %d folder(s) not searched: %s (use --include-vendored to read them)." % (
            sum(got["skipped_folders"].values()), ", ".join(sorted(got["skipped_folders"]))))
    if c["minified_skipped"]:
        out.append("Skipped %d minified files." % c["minified_skipped"])
    if c["unsupported_source_files"]:
        out.append("Languages not supported: " + ", ".join("%d %s" % (n, e) for e, n in sorted(c["unsupported_source_files"].items())))
    if got["ignored"]:
        out.append("Ignored by comment: %d" % got["ignored"])
    return out


def cmd_doctor(a):
    ok, lines, data = True, [], {}

    def row(name, good, text):
        lines.append("%-9s %s  %s" % (name, "ok " if good else "NO ", text))
        data[name] = {"ok": good, "detail": text}
    row("python", sys.version_info >= (3, 9), sys.version.split()[0] + (
        "" if sys.version_info >= (3, 11) else " (atomic groups and possessive quantifiers need 3.11)"))
    cand = {"prefix": "", "pump": "a", "suffix": "!"}
    for engine in ("python", "js"):
        if rg_prove.engine_command(engine, a.node) is None:
            row("js proof", False, "node not found on PATH; JavaScript is still analysed, but not timed or compared")
            continue
        g = rg_prove.prove("^(a+)+$", engine, "", "search", cand, timeout=20, node=a.node)
        good = g["verdict"] == "CONFIRMED"
        ok &= good
        row(engine + " proof", good, "%s: known slow pattern %s" % (g["engine_version"], g["verdict"].lower()) +
            ("" if good else " (%s)" % g["reason"]))
    r = rg_analyze.analyze("^a+$")
    row("analysis", r["verdict"] == "NONE FOUND", "known good pattern: " + r["verdict"].lower())
    emit(a, data, lines + ["", TIPS])
    return 0 if ok else 1


def cmd_tips(a):
    emit(a, {"tips": TIPS}, [TIPS])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="regex_guard.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, text):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        s.add_argument("--json", action="store_true", help="machine-readable output")
        return s

    def source(s):
        s.add_argument("pattern", nargs="?", help="the pattern (for js, /.../flags also works)")
        s.add_argument("--file", help="read the pattern from a file, or - for stdin; one final newline is dropped")
        s.add_argument("--at", metavar="FILE:LINE", help="take the pattern, flags and mode from source code")
        common(s)

    def common(s):
        s.add_argument("--flags", help="flag letters, such as im")
        s.add_argument("--mode", choices=rg_analyze.MODES, help="how the code calls it (default: search, or as found with --at)")
        s.add_argument("--bytes", action="store_true", help="Python bytes pattern")

    def node(s):
        s.add_argument("--node", help="path to the node program")
    s = add("scan", cmd_scan, "Find and check regexes in source files")
    s.add_argument("paths", nargs="+")
    s.add_argument("--list", action="store_true", help="only list the patterns")
    s.add_argument("--prove", action="store_true", help="also time each finding in the real engine")
    s.add_argument("--timeout", type=float, default=15, help="seconds per proof before the process is killed")
    s.add_argument("--min-severity", choices=LEVELS[1:], default="low")
    s.add_argument("--include-vendored", action="store_true", help="also read node_modules, venv, dist and similar")
    s.add_argument("--max-unknown", type=int, default=20)
    node(s)
    s = add("analyze", cmd_analyze, "Look for ambiguity in one pattern")
    source(s)
    s.add_argument("--engine", choices=rg_parse.DIALECTS, default="python")
    s = add("prove", cmd_prove, "Time the worst-case input in the real engine")
    source(s)
    s.add_argument("--engine", choices=["python", "js"], default="python")
    s.add_argument("--timeout", type=float, default=15, help="seconds before the process is killed (default 15)")
    for x in ("prefix", "pump", "suffix"):
        s.add_argument("--" + x, help="your own input: prefix + pump * N + suffix")
    node(s)
    s = add("compare", cmd_compare, "Test whether two patterns behave the same")
    s.add_argument("old", nargs="?")
    s.add_argument("new", nargs="?")
    for x in ("old", "new"):
        s.add_argument("--%s-file" % x)
        s.add_argument("--%s-at" % x, metavar="FILE:LINE")
    s.add_argument("--engine", choices=["python", "js"], default="python")
    s.add_argument("--new-engine", choices=["python", "js"])
    s.add_argument("--new-flags")
    s.add_argument("--strings", help="your examples: one per line, or a .json list")
    s.add_argument("--count", type=int, default=4000, help="generated strings (default 4000)")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--ignore-groups", action="store_true")
    common(s)
    node(s)
    s = add("portability", cmd_portability, "What changes in another regex engine")
    source(s)
    s.add_argument("--from", dest="engine", choices=rg_parse.DIALECTS, default="python")
    s.add_argument("--to", action="append", choices=rg_parse.DIALECTS)
    node(add("doctor", cmd_doctor, "Check this machine"))
    add("tips", cmd_tips, "Advice for first use")
    a = ap.parse_args(argv)
    if a.cmd == "compare" and a.new is None and a.old is not None and (a.old_file or a.old_at):
        a.old, a.new = None, a.old  # the one positional is the new pattern
    try:
        return a.fn(a)
    except (Usage, OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


def run():
    """Deep patterns need a deep stack, so the work happens in a thread with a large one."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.setrecursionlimit(12000)
    threading.stack_size(128 * 1024 * 1024)
    box = [2]

    def work():
        try:
            box[0] = main()
        except SystemExit as e:
            box[0] = e.code if isinstance(e.code, int) else 2
    t = threading.Thread(target=work, daemon=True)
    t.start()
    try:
        while t.is_alive():
            t.join(0.2)
    except KeyboardInterrupt:
        rg_prove.kill_all()
        print("interrupted", file=sys.stderr)
        os._exit(130)
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        os._exit(0)
    return box[0]


if __name__ == "__main__":
    sys.exit(run())
