#!/usr/bin/env python3
"""Where the time of a one-note commit goes: git's trace2 and Python audit events, with no product file changed.
Usage: profile_commit.py --vault <built vault> --out profile.json [--runs 30]     golden.py stands beside this file."""
import argparse, json, os, shutil, statistics as st, subprocess, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import golden as g

SITE = r'''
import os, sys, time
_f = os.environ.get("PROF_LOG")
if _f:
    import atexit, json, subprocess
    def _w(*a):
        with open(_f, "a", encoding="utf-8") as h: h.write(json.dumps([time.time(), os.getpid(), *a]) + "\n")
    _w("python", sys.argv if hasattr(sys, "argv") else [])
    def _hook(event, args):
        if event == "exec":
            name = getattr(args[0], "co_filename", "")
            if "AI-Agent" in name and "scripts" in name and args[0].co_name == "<module>":
                try: who = sys._getframe(1).f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
                except ValueError: who = ""
                _w("exec", os.path.basename(name), who)
    sys.addaudithook(_hook)
    _run = subprocess.run
    def run(*a, **k):
        t = time.time()
        try: return _run(*a, **k)
        finally: _w("run", [str(x) for x in (a[0] if a else k.get("args"))][:14], time.time() - t)
    subprocess.run = run
    atexit.register(lambda: _w("end"))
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

def line(v): m = st.median(v); return {"median_ms": round(m * 1e3, 1), "cv": round(st.stdev(v) / st.mean(v), 3) if st.mean(v) else 0}

def main():
    p = argparse.ArgumentParser(); p.add_argument("--vault", required=True); p.add_argument("--out", required=True); p.add_argument("--runs", type=int, default=30)
    o = p.parse_args(); vault = Path(o.vault).resolve(); work = vault.parent / "prof"; g.remove(work); work.mkdir()
    g.write(work / "site" / "sitecustomize.py", SITE); env = g.clean_env(work); env.pop("PYTHONUTF8", None)
    if not (vault / "02-Areas/Test.md").exists():
        g.write(vault / "02-Areas/Test.md", g.area_note()); g.must(["git", "add", "--", "02-Areas/Test.md"], vault, env)
        g.must(["git", "commit", "-q", "-m", "area"], vault, env)
    got = [one(vault, work, env, i) for i in range(o.runs + 2)][2:]
    keys = list(dict.fromkeys(k for s, _, _ in got for k in s))
    res = {"runs": o.runs, "segments": {k: line([s.get(k, 0) for s, _, _ in got]) for k in keys}, "children_per_step": got[-1][2],
           "calls": [[" ".join(c[0]), round(st.median(x[1][i][1] for x in got if len(x[1]) == len(got[-1][1])) * 1e3, 1)] for i, c in enumerate(got[-1][1])],
           "starts": {k: line(v) for k, v in starts(vault, env, o.runs).items()}}
    Path(o.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    for k, v in {**res["segments"], **res["starts"]}.items(): print(f"{v['median_ms']:9.1f} ms  cv {v['cv']:.1%}  {k}")
    print(res["children_per_step"])
    for c in res["calls"]: print(f"{c[1]:7.1f}  {c[0][:170]}")
if __name__ == "__main__": main()
