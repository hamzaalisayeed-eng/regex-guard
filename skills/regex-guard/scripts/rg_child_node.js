// Runs one job in a separate Node process. Same protocol as rg_child_py.py.
"use strict";
const job = JSON.parse(require("fs").readFileSync(0, "utf8"));
const fs = require("fs");
const say = (o) => fs.writeSync(1, JSON.stringify(o) + "\n");
const now = () => Number(process.hrtime.bigint()) / 1e9;

// A stuck match blocks this thread, so another one ends the process if the parent is gone
const { Worker } = require("worker_threads");
new Worker(`setTimeout(() => process.kill(process.pid, "SIGKILL"), ${Number(job.watchdog) * 1000})`, { eval: true }).unref();

function build(pattern) {
  let flags = job.flags.replace(/[gyd]/g, "") + "d";
  if (job.mode === "search") return new RegExp(pattern, flags);
  if (job.mode === "match") return new RegExp(pattern, flags + "y");
  // JavaScript has no fullmatch: anchor a copy, using (?![^]) because $ changes meaning with the m flag
  return new RegExp("(?:" + pattern + ")(?![^])", flags + "y");
}

function main() {
  let rx;
  try {
    for (const p of job.patterns) new RegExp(p, job.flags);
    rx = job.patterns.map(build);
  } catch (e) {
    return say({ error: String(e.message) });
  }
  say({ ready: process.version });
  const run = (r, s) => { r.lastIndex = 0; return r.exec(s); };
  if (job.task === "time") {
    // Time without the d flag, which makes V8 match twice
    const r = new RegExp(rx[0].source, rx[0].flags.replace("d", ""));
    say({ start: 0 });
    for (let i = 0; i < 20; i++) run(r, job.prefix + job.suffix);
    for (const n of job.pumps) {
      // Buffer round trip gives V8 a flat string, so the timing does not include joining it
      const text = Buffer.from(job.prefix + job.pump.repeat(n) + job.suffix, "utf16le").toString("utf16le");
      say({ start: n });
      let best = null, hit = null;
      for (let k = 0; k < 5; k++) { // see rg_child_py.py
        const t0 = now();
        try { hit = run(r, text); } catch (e) { return say({ error: String(e.message), at: n }); }
        const t = now() - t0;
        best = best === null ? t : Math.min(best, t);
        if (t > 1 || (t > 0.02 && k)) break;
      }
      say({ n, len: text.length, s: best, matched: hit !== null });
      if (best > job.stop_at) break;
    }
    return say({ end: true });
  }
  // An added empty alternative always matches, which reveals the group count and names
  const probe = new RegExp(job.patterns[0] + "|", job.flags.replace(/[gyd]/g, "") + "d").exec("");
  const names = {};
  for (const n of Object.keys(probe.groups || {})) names[n] = null;
  say({ names, groups: probe.length - 1 });
  const every = new RegExp(rx[0].source, rx[0].flags + "g");
  job.strings.forEach((s, i) => {
    const o = { i, row: null };
    try {
      const m = run(rx[0], s);
      if (m !== null) {
        o.row = m.indices.map((x) => (x === undefined ? [-1, -1] : x));
        // what matchAll, replace and split would see
        if (job.mode === "search") o.all = [...s.matchAll(every)].map((x) => [x.index, x.index + x[0].length]);
      }
    } catch (e) { return say({ i, failed: String(e.message) }); }
    say(o);
  });
  say({ end: true });
}
main();
