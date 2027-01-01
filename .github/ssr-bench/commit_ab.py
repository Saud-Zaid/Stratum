#!/usr/bin/env python3
"""One-note commits of several trees in rotation, on one machine (SSR-T01 round 2).

Usage:
  commit_ab.py build --tree <release tree> --work <folder> [--floor] [--plugins-from <vault>]
  commit_ab.py run --arm name=<tree> ... [--floor name=<tree>] --pair A:B ... --work <folder> --out ab.json [--runs 30]

Each arm is a member vault of its own. A round commits one new note in every arm, and the arm that starts moves on by
one each round. The verdict of a pair is the rule of the performance method: «B faster» only when the bootstrap interval
of the median difference is below zero and the difference is at least twice the larger CV. The hook output of each round
is compared between the two arms of a pair. golden.py and floor_proto.py stand beside this file.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import re
import statistics as st
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import golden as g  # noqa: E402

HERE = Path(__file__).resolve().parent


def build(tree: Path, work: Path, name: str, env: dict, plugins: Path | None, floor: bool) -> Path:
    """A set-up member vault with its area note committed; `floor` patches it with the prototype, never committed."""
    vault, _ = g.build_vault(tree, work, name, env, plugins)
    g.write(vault / "02-Areas/Test.md", g.area_note())
    g.must(["git", "add", "--", "02-Areas/Test.md"], vault, env)
    g.must(["git", "commit", "-q", "-m", "area"], vault, env)
    if floor:
        g.must([sys.executable, str(HERE / "floor_proto.py"), str(vault), "F,M,Y"], vault, env)
    if os.environ.get("SSR_NOMAINT"):  # diagnosis only: a throwaway vault
        g.must(["git", "config", "maintenance.auto", "false"], vault, env)
        g.must(["git", "config", "gc.auto", "0"], vault, env)
    return vault


def commit(vault: Path, env: dict, number: int) -> tuple[float, str]:
    """(seconds, normalised hook output) of one commit of one new note."""
    rel = f"03-Resources/zz-ab/note-{number}.md"
    g.write(vault / rel, g.note(f"AB note {number}"))
    g.must(["git", "add", "--", rel], vault, env)
    start = time.perf_counter()
    code, out = g.run(["git", "commit", "-q", "-m", f"note {number}"], vault, env)
    seconds = time.perf_counter() - start
    if code:
        raise SystemExit(f"{vault.name}: the commit failed with {code}\n{out}")
    return seconds, normalise(out, vault)


def normalise(text: str, vault: Path) -> str:
    """What may differ between two arms: the folder, cache counts, the order of equal priorities, hashes and times."""
    for found in (str(vault), vault.as_posix()):
        text = text.replace(found, "<VAULT>")
    text = re.sub(r"(?m)^CACHE[^\r\n]*", "CACHE <...>", text)
    text = re.sub(r"(?m)^PRIORITY ([^\r\n]*)", lambda m: "PRIORITY " + " | ".join(sorted(m[1].split(" | "))), text)
    text = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,64}\b", "<HASH>", text)
    return re.sub(r"\b\d+(\.\d+)?\s?(ms|seconds?|secs?|s)\b", "<TIME>", text)


def cv(values: list) -> float:
    """Coefficient of variation."""
    return st.stdev(values) / st.mean(values)


def interval(a: list, b: list, draws: int = 10000) -> tuple[float, float]:
    """The bootstrap 95% interval of median(b) - median(a)."""
    rnd = random.Random(1)
    found = sorted(st.median(rnd.choices(b, k=len(b))) - st.median(rnd.choices(a, k=len(a))) for _ in range(draws))
    return found[int(0.025 * draws)], found[int(0.975 * draws) - 1]


def judge(a: list, b: list) -> dict:
    """The verdict of one pair."""
    ma, mb = st.median(a), st.median(b)
    low, high = interval(a, b)
    least = 2 * max(cv(a), cv(b)) * ma
    verdict = "no meaningful difference"
    if high < 0 and ma - mb >= least:
        verdict = "B faster"
    elif low > 0 and mb - ma >= least:
        verdict = "B slower"
    return {
        "diff_ms": round((mb - ma) * 1e3, 1),
        "ci95_ms": [round(low * 1e3, 1), round(high * 1e3, 1)],
        "min_effect_ms": round(least * 1e3, 1),
        "a_over_b": round(ma / mb, 3),
        "verdict": verdict,
    }


def summary(values: list) -> dict:
    """Median, quartiles and CV of one arm."""
    q = st.quantiles(values, n=4)
    return {
        "n": len(values),
        "median_ms": round(st.median(values) * 1e3, 1),
        "iqr_ms": [round(q[0] * 1e3, 1), round(q[2] * 1e3, 1)],
        "cv": round(cv(values), 4),
        "runs_ms": [round(v * 1e3, 1) for v in values],
    }


def asked(command: list) -> str:
    """The first line a program answers with, or why it did not."""
    try:
        done = subprocess.run(command, capture_output=True, check=False, timeout=60)
    except OSError as e:
        return f"unknown ({e.__class__.__name__})"
    return done.stdout.decode("utf-8", "replace").strip() or "unknown"


def machine(vault: Path) -> dict:
    """CPU, cores, power plan or governor, load and versions, for the reliability line."""
    found = {
        "system": platform.platform(),
        "cpus": os.cpu_count(),
        "git": asked(["git", "--version"]),
        "python": asked([g.vault_python(vault), "--version"]),
        "cache": "warm",
    }
    if os.name == "nt":
        shell = ["powershell", "-NoProfile", "-Command"]
        found["cpu"] = asked([*shell, "(Get-CimInstance Win32_Processor).Name"])
        found["load_percent"] = asked([*shell, "(Get-CimInstance Win32_Processor).LoadPercentage"])
        found["power"] = asked(["powercfg", "/getactivescheme"])
    else:
        info = Path("/proc/cpuinfo")
        names = re.findall(r"model name\s*: (.*)", info.read_text(encoding="utf-8")) if info.exists() else []
        found["cpu"] = names[0] if names else platform.processor()
        found["load"] = os.getloadavg()
        governor = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
        found["power"] = governor.read_text(encoding="utf-8").strip() if governor.exists() else "unknown"
    return found


UPDATERS = "TiWorker,TrustedInstaller,MsMpEng,MpSigStub,UpdatePlatform*,svchost,taskhostw"
LIMIT = 0.10  # CPU seconds of the updaters per second of wall time; their rest level is about 0.02


def updaters() -> tuple[float, float]:
    """(clock, CPU seconds used so far by the machine's own update processes). Windows only; no setting changed."""
    if os.name != "nt":
        return time.monotonic(), 0.0
    command = f"(Get-Process -Name {UPDATERS} -ErrorAction SilentlyContinue | Measure-Object CPU -Sum).Sum"
    out = subprocess.run(["pwsh", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout
    used = float(out.strip().replace(",", "."))  # no reading is an error, never a quiet machine
    return time.monotonic(), used


def rate(before: tuple[float, float], after: tuple[float, float]) -> float:
    """The updaters' CPU per second between two readings."""
    return (after[1] - before[1]) / (after[0] - before[0])


def run_arms(o: argparse.Namespace) -> int:
    """Build the arms, run the rounds, judge the pairs."""
    work = Path(o.work).resolve()
    env = g.clean_env(work)
    env.pop("PYTHONUTF8", None)
    plugins = Path(o.plugins_from).resolve() if o.plugins_from else None
    arms = {}
    for word, floor in [(w, False) for w in o.arm] + [(w, True) for w in o.floor]:
        name, tree = word.split("=", 1)
        arms[name] = build(Path(tree).resolve(), work, name, env, plugins, floor)
    names = list(arms)
    times: dict = {n: [] for n in names}
    texts: dict = {n: [] for n in names}
    dirty: list = []
    number = kept = 0
    while kept < o.warmup + o.runs:
        shift = kept % len(names)
        before = updaters()
        got = {name: commit(arms[name], env, number) for name in names[shift:] + names[:shift]}
        used = rate(before, updaters())
        number += 1
        if used > LIMIT:  # decided by the updaters' CPU alone, never by the timing
            dirty.append(round(used, 2))
            if len(dirty) > 60:
                raise SystemExit(f"the machine never settled: {dirty}")
            while True:
                first = updaters()
                time.sleep(10)
                if rate(first, updaters()) <= LIMIT:
                    break
            continue
        if kept >= o.warmup:
            for name, (seconds, text) in got.items():
                times[name].append(seconds)
                texts[name].append(text)
        kept += 1
    result = {
        "machine": machine(arms[names[0]]),
        "runs": o.runs,
        "warmup": o.warmup,
        "arms": {n: summary(times[n]) for n in names},
        "pairs": {},
        "rounds_thrown_out": dirty,
    }
    for pair in o.pair:
        a, b = pair.split(":")
        differs = [(x, y) for x, y in zip(texts[a], texts[b]) if x != y]
        result["pairs"][pair] = {
            **judge(times[a], times[b]),
            "rounds_with_other_output": len(differs),
            "first_difference": list(differs[0]) if differs else [],
        }
    out = Path(o.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    g.write(out, json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["machine"]))
    print(f"rounds thrown out: {len(dirty)} {dirty}")
    for name in names:
        row = result["arms"][name]
        print(f"{name}: median {row['median_ms']} ms IQR {row['iqr_ms']} n={row['n']} CV {row['cv']:.1%}")
    for pair, row in result["pairs"].items():
        print(
            f"{pair}: B-A {row['diff_ms']} ms CI {row['ci95_ms']} {row['verdict']}; "
            f"rounds with other output {row['rounds_with_other_output']}"
        )
    if not o.keep:
        for vault in arms.values():
            g.remove(vault)
    return 0


def main() -> int:
    """The command line."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    one = sub.add_parser("build", help="one vault for the profile job")
    one.add_argument("--tree", required=True)
    one.add_argument("--work", required=True)
    one.add_argument("--floor", action="store_true")
    one.add_argument("--plugins-from", default="")
    many = sub.add_parser("run", help="the A/B rounds")
    many.add_argument("--arm", action="append", default=[], help="name=<release tree>")
    many.add_argument("--floor", action="append", default=[], help="name=<release tree>, patched by floor_proto.py")
    many.add_argument("--pair", action="append", default=[], help="A:B, two arm names")
    many.add_argument("--work", required=True)
    many.add_argument("--out", required=True)
    many.add_argument("--runs", type=int, default=30)
    many.add_argument("--warmup", type=int, default=3)
    many.add_argument("--plugins-from", default="")
    many.add_argument("--keep", action="store_true")
    o = p.parse_args()
    if o.command == "run":
        return run_arms(o)
    work = Path(o.work).resolve()
    env = g.clean_env(work)
    env.pop("PYTHONUTF8", None)
    plugins = Path(o.plugins_from).resolve() if o.plugins_from else None
    print(build(Path(o.tree).resolve(), work, "vault", env, plugins, o.floor))
    return 0


if __name__ == "__main__":
    sys.exit(main())
