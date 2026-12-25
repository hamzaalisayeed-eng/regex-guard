"""Times a candidate in the real engine, in a child process that is killed at a hard limit."""
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FLOOR = 2e-5     # below this, timer noise dominates
MAX_CHARS = 200000


def engine_command(engine, node=None):
    if engine == "python":
        return [sys.executable, "-I", "-S", "-X", "utf8", os.path.join(HERE, "rg_child_py.py")]
    exe = node or shutil.which("node")
    return [exe, "--max-old-space-size=512", os.path.join(HERE, "rg_child_node.js")] if exe else None


RUNNING = set()


def kill_all():
    for p in list(RUNNING):
        try:
            p.kill()
        except OSError:
            pass


def run_child(job, engine, timeout, node=None):
    """Returns (list of JSON lines, killed?)."""
    cmd = engine_command(engine, node)
    job = dict(job, watchdog=timeout + 5)  # the child also ends itself if this process is gone
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("NODE_OPTIONS", "PYTHONPATH", "PYTHONSTARTUP")}
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd=tempfile.gettempdir(), env=env) as p:
        killed = False
        RUNNING.add(p)
        try:
            out, err = p.communicate(json.dumps(job).encode("ascii"), timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
            killed = True
        except BaseException:
            p.kill()
            raise
        finally:
            RUNNING.discard(p)
        code = p.returncode
    lines = []
    for raw in out.decode("utf-8", "replace").splitlines():
        try:
            lines.append(json.loads(raw))
        except ValueError:
            pass  # a line cut short by the kill
    if not killed and not any("end" in x or "error" in x for x in lines):
        tail = err.decode("utf-8", "replace").strip().splitlines()
        lines.append({"error": "child stopped with exit code %s%s" % (code, ": " + tail[-1][:200] if tail else "")})
    return lines, killed


def stream(job, engine, idle, total, node=None):
    """Like run_child, but yields lines and gives up when none arrives for `idle` seconds.

    The last item is {"stopped": "idle" | "total" | None}.
    """
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("NODE_OPTIONS", "PYTHONPATH", "PYTHONSTARTUP")}
    job = dict(job, watchdog=total + 5)
    p = subprocess.Popen(engine_command(engine, node), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, cwd=tempfile.gettempdir(), env=env)
    RUNNING.add(p)
    q = queue.Queue()

    def feed():
        try:
            p.stdin.write(json.dumps(job).encode("ascii"))
            p.stdin.close()
        except OSError:
            pass  # the child ended first; the reader reports that

    def read():
        for raw in p.stdout:
            q.put(raw)
        q.put(None)
    threads = [threading.Thread(target=f, daemon=True) for f in (feed, read)]
    try:
        for t in threads:
            t.start()
        end, why, limit = time.monotonic() + total, None, max(idle, 20)  # starting a process can be slow
        while True:
            left = end - time.monotonic()
            if left <= 0:
                why = "total"
                break
            try:
                raw = q.get(timeout=min(limit, left))
            except queue.Empty:
                why = "idle" if left > limit else "total"
                break
            if raw is None:
                break
            try:
                x = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if "groups" in x:
                limit = idle
            yield x
    finally:
        p.kill()
        p.wait()
        RUNNING.discard(p)
        for t in threads:
            t.join(5)
        p.stdout.close()
    yield {"stopped": why}


def ladder(unit, extra=0):
    pumps = list(range(1, 41))
    n = 48
    while n * unit + extra <= MAX_CHARS:
        pumps.append(n)
        n = n * 4 // 3
    return pumps


def fit(points):
    """Least squares of log(time) against n and against log(n). Returns (exp_base, exp_err, degree, poly_err)."""
    def line(xs, ys):
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var
        return slope, sum((y - my - slope * (x - mx)) ** 2 for x, y in zip(xs, ys)) / len(xs)
    ys = [math.log(p["s"]) for p in points]
    a, ea = line([p["n"] for p in points], ys)
    d, ed = line([math.log(p["len"]) for p in points], ys)
    return math.exp(min(a, 50)), ea, d, ed


def judge(points, killed_at, stop_at):
    """verdict, growth, degree, reason from measured points."""
    good = [p for p in points if p["s"] >= FLOOR]
    last = points[-1] if points else None
    if killed_at is not None:
        size = killed_at["len"]
        if len(good) < 4:
            if size <= 200:
                return "CONFIRMED", "too steep to measure", None, "did not finish on only %d characters" % size
            return "UNKNOWN", None, None, "stopped at the time limit with too few measurements to judge growth"
    if len(good) < 4:
        if last and last["len"] >= 20000:
            return "NOT REPRODUCED", "fast", None, "all inputs were faster than the timer can compare"
        return "UNKNOWN", None, None, "too few measurements above timer noise"
    small = [p for p in good if p["n"] <= 40]
    if last["n"] <= 40 and len(small) >= 4:
        tail = small[-10:]
        base, e_exp, degree, e_pol = fit(tail)
        if (tail[-1]["s"] >= stop_at or killed_at) and base >= 1.3 and (e_exp <= e_pol or degree > 8):
            return "CONFIRMED", "exponential", None, "each extra repeat multiplies the time by about %.1f" % base
        if degree >= 1.6 and tail[-1]["s"] >= stop_at:
            return "CONFIRMED", "polynomial", round(degree, 1), "time grows as length to the power %.1f" % degree
        return "UNKNOWN", None, None, "growth pattern is unclear"
    # fit the end of the curve, where constant costs no longer matter
    tail = [p for p in good if p["len"] * 8 >= last["len"]] or good
    if len(tail) < 4:
        tail = good[-4:]
    degree = fit(tail)[2]
    # Superlinear work reaches the time limit long before the length limit, and linear work never does.
    # That gap, not the fitted slope alone, is what separates them when the clock is noisy.
    if last["len"] >= MAX_CHARS / 2 and last["s"] < 0.05:
        return "NOT REPRODUCED", "linear", None, "%d characters took %.3g ms" % (last["len"], last["s"] * 1000)
    if degree >= 1.6 and (last["s"] >= stop_at or killed_at):
        return "CONFIRMED", "polynomial", round(degree, 1), "time grows as length to the power %.1f" % degree
    if degree <= 1.35 and (last["len"] >= 20000 or last["s"] >= stop_at):
        return "NOT REPRODUCED", "linear", round(degree, 1), "time grew roughly in line with length up to %d characters" % last["len"]
    return "UNKNOWN", None, round(degree, 1), "growth is between linear and quadratic, or the run was too short"


def reach(points, growth, degree, target):
    """Estimated input length for a match to take `target` seconds."""
    last = points[-1]
    if growth == "exponential" and last["s"] < target:
        good = [p for p in points if p["s"] >= FLOOR][-10:]
        if len(good) < 4:
            return None
        more = math.ceil(math.log(target / last["s"]) / math.log(fit(good)[0]))
        return last["len"] + more * (points[-1]["len"] - points[-2]["len"])
    if last["s"] >= target:
        hit = [p["len"] for p in points if p["s"] >= target]
        return hit[0] if hit else None
    if growth == "polynomial" and degree:
        return int(last["len"] * (target / last["s"]) ** (1 / degree))
    return None


def prove(pattern, engine, flags, mode, candidate, is_bytes=False, timeout=15.0, stop_at=0.4, node=None):
    res = {"engine": engine, "engine_version": None, "verdict": "UNKNOWN", "growth": None, "degree": None,
           "reason": None, "points": [], "one_second_at_length": None}
    if engine_command(engine, node) is None:
        res["reason"] = "node was not found on PATH"
        return res
    unit = len(candidate["pump"])
    if not unit:
        res["reason"] = "the repeated part is empty"
        return res
    job = {"task": "time", "patterns": [pattern], "flags": flags, "mode": mode, "bytes": is_bytes, "stop_at": stop_at,
           "pumps": ladder(unit, len(candidate["prefix"] + candidate["suffix"]))}
    job.update({k: candidate[k] for k in ("prefix", "pump", "suffix")})
    lines, killed = run_child(job, engine, timeout, node)
    points = [x for x in lines if "s" in x]
    started = [x["start"] for x in lines if "start" in x]
    for x in lines:
        res["engine_version"] = x.get("ready", res["engine_version"])
    killed_at = None
    if killed:
        if not started:
            res["reason"] = "stopped at the %g s limit before the first match" % timeout
            return res
        n = started[-1]
        killed_at = {"n": n, "len": len(candidate["prefix"] + candidate["suffix"]) + n * unit}
        res["killed_at"] = killed_at
        if points and points[-1]["n"] == n:  # the kill fell between two matches
            killed_at = None
    res["points"] = points
    errors = [x["error"] for x in lines if "error" in x]
    if errors:
        res["reason"] = "engine error: " + errors[0]
        return res
    v, growth, degree, why = judge(points, killed_at, stop_at)
    res.update(verdict=v, growth=growth, degree=degree, reason=why)
    if v == "CONFIRMED" and points:
        res["one_second_at_length"] = reach(points, growth, degree, 1.0)
    return res
