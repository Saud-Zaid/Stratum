#!/usr/bin/env python3
"""Interleaved A/B wall-time benchmark: A B A B ..., then median difference with a bootstrap CI.

Usage: python3 ab_bench.py --runs 10 --warmup 1 -- "cmd A" "cmd B"
Exit code 0 always; read the verdict line.
"""
import argparse, json, random, shlex, statistics, subprocess, sys, time

def run(cmd):
    t0 = time.perf_counter()
    r = subprocess.run(shlex.split(cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    dt = time.perf_counter() - t0
    if r.returncode != 0:
        sys.exit(f"command failed ({r.returncode}): {cmd}")
    return dt

def boot_ci(a, b, n=10000, seed=1):
    rnd = random.Random(seed)
    diffs = sorted(statistics.median(rnd.choices(b, k=len(b))) - statistics.median(rnd.choices(a, k=len(a)))
                   for _ in range(n))
    return diffs[int(0.025 * n)], diffs[int(0.975 * n) - 1]

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--warmup", type=int, default=1)
    p.add_argument("--json")
    p.add_argument("cmds", nargs=2)
    o = p.parse_args()
    a_cmd, b_cmd = o.cmds
    for _ in range(o.warmup):
        run(a_cmd); run(b_cmd)
    a, b = [], []
    for i in range(o.runs):
        pair = [(a_cmd, a), (b_cmd, b)]
        if i % 2:  # alternate who goes first, so drift hits both
            pair.reverse()
        for cmd, out in pair:
            out.append(run(cmd))
    ma, mb = statistics.median(a), statistics.median(b)
    cv = lambda x: statistics.stdev(x) / statistics.mean(x)
    lo, hi = boot_ci(a, b)
    # practical threshold: a change smaller than 2x the noise is not claimed, even if the CI excludes 0
    thr = 2 * max(cv(a), cv(b)) * ma
    if hi < 0 and (ma - mb) >= thr:
        verdict = "B faster"
    elif lo > 0 and (mb - ma) >= thr:
        verdict = "B slower"
    else:
        verdict = "no meaningful difference"
    res = {"n": o.runs, "A_median_s": ma, "B_median_s": mb, "A_cv": cv(a), "B_cv": cv(b),
           "diff_median_s": mb - ma, "diff_ci95_s": [lo, hi], "min_effect_s": thr, "speedup_A_over_B": ma / mb,
           "verdict": verdict, "A_runs": a, "B_runs": b}
    print(f"A median {ma:.3f}s (CV {cv(a):.1%}) | B median {mb:.3f}s (CV {cv(b):.1%}) | n={o.runs} each")
    print(f"B-A {mb-ma:+.4f}s, 95% CI [{lo:+.4f}, {hi:+.4f}], min effect {thr:.4f}s | A/B = {ma/mb:.2f}x | {verdict}")
    if o.json:
        with open(o.json, "w") as f:
            json.dump(res, f, indent=1)

if __name__ == "__main__":
    main()
