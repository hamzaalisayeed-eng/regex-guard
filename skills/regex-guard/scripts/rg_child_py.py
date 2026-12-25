"""Runs one job in a separate Python process. Reads JSON on stdin, prints one JSON line per result.

It only matches strings with `re`; the parent process enforces the time limit by killing it.
"""
import faulthandler
import json
import sys
import time


def compile_(job, pattern):
    import re
    import warnings
    warnings.simplefilter("ignore")
    flags = 0
    for f in job.get("flags", ""):
        flags |= getattr(re, f.upper())
    if job.get("bytes"):
        pattern = pattern.encode("latin-1")
    return re.compile(pattern, flags)


def say(obj):
    print(json.dumps(obj), flush=True)


def limit_memory():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    except Exception:  # not available on Windows, and refused by some systems
        pass


def main():
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    limit_memory()
    # Runs in a C thread, so it works even while a match is stuck
    faulthandler.dump_traceback_later(job["watchdog"], exit=True)
    enc = (lambda s: s.encode("latin-1")) if job.get("bytes") else (lambda s: s)
    try:
        rx = [compile_(job, p) for p in job["patterns"]]
    except Exception as e:
        return say({"error": "%s: %s" % (type(e).__name__, e)})
    say({"ready": sys.version.split()[0]})
    if job["task"] == "time":
        fn = getattr(rx[0], job["mode"])
        say({"start": 0})
        fn(enc(job["prefix"] + job["suffix"]))
        for n in job["pumps"]:
            text = enc(job["prefix"] + job["pump"] * n + job["suffix"])
            say({"start": n})
            best = None
            for k in range(5):  # the fastest of several runs, so a busy machine does not look like a slow regex
                t = time.perf_counter()
                hit = fn(text)
                t = time.perf_counter() - t
                best = t if best is None else min(best, t)
                if t > 1 or t > 0.02 and k:
                    break
            say({"n": n, "len": len(text), "s": best, "matched": hit is not None})
            if best > job["stop_at"]:
                break
        return say({"end": True})
    r = rx[0]
    say({"names": dict(r.groupindex), "groups": r.groups})
    fn = getattr(r, job["mode"])
    for i, s in enumerate(job["strings"]):
        text = enc(s)
        m = fn(text)
        out = {"i": i, "row": None if m is None else [list(m.span(g)) for g in range(r.groups + 1)]}
        if m is not None and job["mode"] == "search":  # what findall, sub and split would see
            out["all"] = [list(x.span()) for x in r.finditer(text)]
        say(out)
    say({"end": True})


main()
