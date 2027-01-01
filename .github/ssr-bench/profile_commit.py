#!/usr/bin/env python3
"""Where the time of a one-note commit goes: git's trace2 and Python audit events, with no product file changed.
Usage: profile_commit.py --vault <built vault> --out profile.json [--runs 30]     golden.py and commit_ab.py stand beside.

Three series of `--runs` commits: with git's trace (segments); without GIT_TRACE2_EVENT (the wait per git call); and
with the lines of `audit.main` timed (Python 3.12 or newer), which is the audit's own work split by line."""
import argparse, json, os, shutil, statistics as st, subprocess, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import commit_ab as ab
import golden as g

SITE = r'''
import os, sys, time
_f = os.environ.get("PROF_LOG")
if _f:
    import atexit, json, subprocess
    def _w(*a):
        with open(_f, "a", encoding="utf-8") as h: h.write(json.dumps([time.time(), os.getpid(), *a]) + "\n")
    _w("python", sys.argv if hasattr(sys, "argv") else [])
    _at = {"line": None, "t": 0.0}
    _lines = {}
    def _close(now, then):
        if _at["line"] is not None:
            _lines.setdefault(_at["line"], [0.0, 0.0])[0] += now - _at["t"]
        _at["line"], _at["t"] = then, now
    def _watch(module):
        mon = getattr(sys, "monitoring", None)
        main = next((c for c in module.co_consts if getattr(c, "co_name", "") == "main"), None)
        if mon is None or main is None: return
        def on_line(code, line):
            if _at["line"] is None: _w("main", "start")
            _close(time.perf_counter(), line)
        def on_return(code, offset, value):
            _close(time.perf_counter(), None); _w("main", "end")
        tool = mon.PROFILER_ID
        mon.use_tool_id(tool, "lines")
        mon.register_callback(tool, mon.events.LINE, on_line)
        mon.register_callback(tool, mon.events.PY_RETURN, on_return)
        mon.set_local_events(tool, main, mon.events.LINE | mon.events.PY_RETURN)
    def _hook(event, args):
        if event == "exec":
            name = getattr(args[0], "co_filename", "")
            if "AI-Agent" in name and "scripts" in name and args[0].co_name == "<module>":
                try: who = sys._getframe(1).f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
                except ValueError: who = ""
                _w("exec", os.path.basename(name), who)
                if os.environ.get("PROF_LINES") and os.path.basename(name) == "audit.py": _watch(args[0])
    sys.addaudithook(_hook)
    _run = subprocess.run
    def run(*a, **k):
        t = time.time()
        try: return _run(*a, **k)
        finally:
            spent = time.time() - t
            if _at["line"] is not None: _lines.setdefault(_at["line"], [0.0, 0.0])[1] += spent
            _w("run", [str(x) for x in (a[0] if a else k.get("args"))][:14], spent)
    subprocess.run = run
    def _end():
        if _lines: _w("lines", _lines)
        _w("end")
    atexit.register(_end)
'''

def stamp(text): return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()

def one(vault, work, env, n):
    log, t2 = work / "log", work / "t2"
    for p in (log, ): p.unlink(missing_ok=True)
    g.remove(t2); t2.mkdir()
    rel = f"03-Resources/zz-prof/note-{n}.md"
    g.write(vault / rel, g.note(f"Profile note {n}")); g.must(["git", "add", "--", rel], vault, env)
    e = {**env, "PROF_LOG": str(log), "GIT_TRACE2_EVENT": str(t2), "PYTHONPATH": str(work / "site")}
    a = time.time(); code, text = g.run(["git", "commit", "-q", "-m", f"n {n}"], vault, e); b = time.time()
    if code: raise SystemExit(text)
    seg, rows = {"total": b - a}, [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    gits = []
    for file in t2.iterdir():
        ev = [json.loads(x) for x in file.read_text(encoding="utf-8").splitlines()]
        start = next(x for x in ev if x["event"] == "start"); last = ev[-1]
        gits.append((stamp(start["time"]), stamp(last["time"]) - stamp(start["time"]), start["argv"]))
        if "commit" in start["argv"]:
            for x in ev:
                if x["event"] == "child_start" and x.get("child_class") == "hook":
                    seg.setdefault("hooks", []).append([stamp(x["time"]), x["argv"][0].replace("\\", "/").rsplit("/", 1)[-1]])
                if x["event"] == "child_exit" and len(seg.get("hooks", [])) and "t_rel" in x and len(seg["hooks"][-1]) == 2:
                    seg["hooks"][-1].append(x["t_rel"])
    pids = list(dict.fromkeys(r[1] for r in rows)); steps = {}
    hooks = seg.pop("hooks")
    hooks = [h for h in hooks if h[1] in ("pre-commit", "commit-msg")]
    for h, pid in zip(hooks, pids):
        mine = [r for r in rows if r[1] == pid]; t = h[1]
        seg[f"{t}: hook total"] = h[2]
        seg[f"{t}: sh until python"] = mine[0][0] - h[0]
        ex = [r for r in mine if r[2] == "exec" and r[4] == "hook_run.py"]
        seg[f"{t}: python and runner until first step"] = ex[0][0] - mine[0][0]
        end = mine[-1][0]
        seg[f"{t}: python end until hook end"] = h[0] + h[2] - end
        for i, r in enumerate(ex):
            stop = ex[i + 1][0] if i + 1 < len(ex) else end
            waits = [x[4] for x in mine if x[2] == "run" and r[0] <= x[0] <= stop]
            seg[f"{t}: {r[3]}"] = stop - r[0]
            seg[f"{t}: {r[3]} (waiting for children)"] = sum(waits); steps[r[3] + t] = len(waits)
    seg["git commit outside the hooks"] = seg["total"] - sum(h[2] for h in hooks)
    seg["all children of python: wait"] = sum(r[4] for r in rows if r[2] == "run")
    seg["git processes: own run time"] = sum(x[1] for x in gits if "commit" not in x[2] and "maintenance" not in x[2])
    calls = [(r[3], r[4]) for r in rows if r[2] == "run"]
    return seg, calls, steps

def plain(vault, work, env, n, lines):
    """One commit without git's trace: the total, each step from Python's own events, each call's wait; with `lines`,
    the time of each line of `audit.main`."""
    log = work / "log"; log.unlink(missing_ok=True)
    rel = f"03-Resources/zz-prof/note-{n}.md"
    g.write(vault / rel, g.note(f"Profile note {n}")); g.must(["git", "add", "--", rel], vault, env)
    e = {**env, "PROF_LOG": str(log), "PYTHONPATH": str(work / "site"), **({"PROF_LINES": "1"} if lines else {})}
    a = time.time(); code, text = g.run(["git", "commit", "-q", "-m", f"n {n}"], vault, e); b = time.time()
    if code: raise SystemExit(text)
    rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    seg, by_line, edges = {"total": b - a}, {}, {}
    for pid in dict.fromkeys(r[1] for r in rows):
        mine = [r for r in rows if r[1] == pid]
        ex = [r for r in mine if r[2] == "exec" and r[4] == "hook_run.py"]
        for i, r in enumerate(ex):
            stop = ex[i + 1][0] if i + 1 < len(ex) else mine[-1][0]
            seg[f"step {r[3]}"] = seg.get(f"step {r[3]}", 0) + stop - r[0]
            if r[3] == "audit.py": edges = {"start": r[0], "stop": stop}
        for r in mine:
            if r[2] == "lines": by_line = r[3]
            if r[2] == "main" and edges: edges.setdefault("main " + r[3], r[0])
    if lines and "main start" in edges:
        by_line["before main"] = [edges["main start"] - edges["start"], 0.0]
        if "main end" in edges: by_line["after main"] = [edges["stop"] - edges["main end"], 0.0]
    return seg, [(r[3], r[4]) for r in rows if r[2] == "run"], by_line

def series(vault, work, env, first, runs, lines=False):
    return [plain(vault, work, env, first + i, lines) for i in range(runs + 2)][2:]

def split(got, source, commit_ms):
    """The lines of `audit.main` by median own time (total less waiting for children), over 1 ms."""
    out = []
    for key in dict.fromkeys(k for _, _, by in got for k in by):
        total = st.median(by.get(key, [0, 0])[0] for _, _, by in got) * 1e3
        wait = st.median(by.get(key, [0, 0])[1] for _, _, by in got) * 1e3
        own = [(by.get(key, [0, 0])[0] - by.get(key, [0, 0])[1]) for _, _, by in got]
        if total < 1: continue
        number = int(key) if str(key).isdigit() else 0
        out.append({"line": key, "text": source[number - 1].strip()[:90] if number else "", "ms": round(total, 1),
                    "wait_ms": round(wait, 1), "own_ms": line(own)["median_ms"], "cv": line(own)["cv"],
                    "share_of_commit": round(st.median(own) * 1e3 / commit_ms, 3)})
    return sorted(out, key=lambda r: -r["own_ms"])

def per_call(got, calls_of):
    """Median wait and CV of each git call, over the commits that made as many calls as the last one."""
    last = calls_of(got[-1])
    same = [calls_of(x) for x in got if len(calls_of(x)) == len(last)]
    return [{"cmd": " ".join(c[0]), "n": len(same), **line([x[i][1] for x in same])} for i, c in enumerate(last)]

def starts(vault, env, runs):
    py = g.vault_python(vault); out = {}
    for name, cmd in {"git --version": ["git", "--version"], "git rev-parse HEAD": ["git", "rev-parse", "HEAD"],
                      "git ls-files -s": ["git", "ls-files", "-s", "-z"], "python pass": [py, "-c", "pass"],
                      "python import _vaultlib": [py, "-c", "import sys; sys.path.insert(0,'AI-Agent/scripts'); import _vaultlib"],
                      "sh :": [shutil.which("sh") or "sh", "-c", ":"]}.items():
        v = []
        for _ in range(runs + 1):
            t = time.perf_counter(); subprocess.run(cmd, cwd=vault, env=env, capture_output=True, check=True); v.append(time.perf_counter() - t)
        out[name] = v[1:]
    return out

def line(v):
    q = st.quantiles(v, n=4)
    return {"median_ms": round(st.median(v) * 1e3, 1), "iqr_ms": [round(q[0] * 1e3, 1), round(q[2] * 1e3, 1)],
            "cv": round(st.stdev(v) / st.mean(v), 3) if st.mean(v) else 0}

def main():
    p = argparse.ArgumentParser(); p.add_argument("--vault", required=True); p.add_argument("--out", required=True); p.add_argument("--runs", type=int, default=30)
    o = p.parse_args(); vault = Path(o.vault).resolve(); work = vault.parent / "prof"; g.remove(work); work.mkdir()
    g.write(work / "site" / "sitecustomize.py", SITE); env = g.clean_env(work); env.pop("PYTHONUTF8", None)
    if not (vault / "02-Areas/Test.md").exists():
        g.write(vault / "02-Areas/Test.md", g.area_note()); g.must(["git", "add", "--", "02-Areas/Test.md"], vault, env)
        g.must(["git", "commit", "-q", "-m", "area"], vault, env)
    before = ab.updaters()
    got = [one(vault, work, env, i) for i in range(o.runs + 2)][2:]
    keys = list(dict.fromkeys(k for s, _, _ in got for k in s))
    bare = series(vault, work, env, 1000, o.runs)
    timed = series(vault, work, env, 2000, o.runs, lines=True)
    bare_keys = list(dict.fromkeys(k for s, _, _ in bare for k in s))
    source = (vault / "AI-Agent/scripts/audit.py").read_text(encoding="utf-8").splitlines()
    res = {"runs": o.runs, "machine": ab.machine(vault),
           "segments": {k: line([s.get(k, 0) for s, _, _ in got]) for k in keys}, "children_per_step": got[-1][2],
           "calls": per_call(got, lambda x: x[1]),
           "untraced": {"segments": {k: line([s.get(k, 0) for s, _, _ in bare]) for k in bare_keys},
                        "calls": per_call(bare, lambda x: x[1])},
           "audit_lines": split(timed, source, st.median(s["total"] for s, _, _ in bare) * 1e3),
           "starts": {k: line(v) for k, v in starts(vault, env, o.runs).items()},
           "updaters_cpu_per_s": round(ab.rate(before, ab.updaters()), 3)}
    Path(o.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    for k, v in {**res["segments"], **res["starts"]}.items(): print(f"{v['median_ms']:9.1f} ms  cv {v['cv']:.1%}  {k}")
    print(res["children_per_step"])
    print(json.dumps(res["machine"]))
    for name, rows in (("traced", res["calls"]), ("untraced", res["untraced"]["calls"])):
        print(f"calls, {name}")
        for c in rows: print(f"{c['median_ms']:7.1f}  cv {c['cv']:.1%}  {c['cmd'][:170]}")
    print("untraced steps")
    for k, v in res["untraced"]["segments"].items(): print(f"{v['median_ms']:9.1f} ms  cv {v['cv']:.1%}  {k}")
    print("audit.main by line (own time, without waiting for children)")
    for r in res["audit_lines"][:40]:
        print(f"{r['own_ms']:7.1f} ms  {r['share_of_commit']:5.1%}  wait {r['wait_ms']:6.1f}  {r['line']}: {r['text']}")
if __name__ == "__main__": main()
