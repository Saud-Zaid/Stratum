#!/usr/bin/env python3
"""Time Stratum's install, check and most run scripts, and count the git and python processes each one starts.

Usage: python bench.py --tree <Stratum clone> --work <new or empty folder> --out bench.json [--md bench.md]
                       [--runs 5] [--large 2000] [--plugins-from <vault>] [--offline] [--keep]
       python bench.py --one-note --tree <new> --against <base> --work <folder> --out commit.json [--runs 15]

A warm-up runs the product's setup once so that Python, the packages, the tokenizer and the plugins are on this
machine; it is the only run that may download, and `--offline` forbids that too. Every timed run works with
UV_OFFLINE=1. Each step is reported as the median of --runs runs. golden.py must stand beside this file.
`--one-note` times only the one-note commit, after the same setup, first commit, doctor and audit as a full run, with
the two trees in turn on one machine. A repeatable step during which the machine's own update processes worked is thrown
out and repeated (the rule of commit_ab.py, which must stand beside this file too). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import commit_ab as ab  # noqa: E402
import golden as g  # noqa: E402

# Python imports `sitecustomize` at every start that reads PYTHONPATH: one file for each such start.
COUNTER = '''import os, uuid
_folder = os.environ.get("BENCH_PY_COUNT")
if _folder:
    try:
        open(os.path.join(_folder, uuid.uuid4().hex), "w").close()
    except OSError:
        pass
'''
INSTALL_AND_CHECK = ("setup", "first_commit", "doctor", "audit")


class Bench:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.tree = Path(args.tree).resolve()
        self.work = Path(args.work).resolve() / "bench"
        g.remove(self.work)
        self.base = g.clean_env(self.work)
        self.base.pop("PYTHONUTF8", None)  # a member has none
        if args.offline:
            self.base["UV_OFFLINE"] = "1"
        g.write(self.work / "counter" / "sitecustomize.py", COUNTER)
        self.samples: dict[str, list[tuple[float, int, int, int]]] = {}
        self.dirty: list[float] = []

    def timed(self, name: str, command: list[str], vault: Path, again=None) -> None:
        """Run one step. With `again` (which makes the step repeatable) a run that the updaters touched is not kept."""
        while True:
            before = ab.updaters() if again else None
            self.once(name, command, vault)
            if not again:
                return
            used = ab.rate(before, ab.updaters())
            if used <= ab.LIMIT:
                return
            self.samples[name].pop()
            print(f"  {name}: thrown out, updaters at {used:.2f} CPU s/s", flush=True)
            ab.settle(self.dirty, used)
            again()

    def once(self, name: str, command: list[str], vault: Path) -> None:
        """Run one step and keep (seconds, git processes, python processes, exit code)."""
        gits, pythons = self.work / "count-git", self.work / "count-python"
        for folder in (gits, pythons):
            g.remove(folder)
            folder.mkdir()
        env = {**self.base, "UV_OFFLINE": "1", "GIT_TRACE2_EVENT": str(gits), "BENCH_PY_COUNT": str(pythons),
               "PYTHONPATH": str(self.work / "counter")}
        started = time.perf_counter()
        code, text = g.run(command, vault, env)
        seconds = time.perf_counter() - started
        if code != 0:
            print(f"step {name} ended with {code}:\n{text[-4000:]}", flush=True)
        self.samples.setdefault(name, []).append(
            (seconds, len(list(gits.iterdir())), len(list(pythons.iterdir())), code))
        print(f"  {name}: {seconds:.2f} s", flush=True)

    def script(self, vault: Path, name: str, *args: str) -> list[str]:
        return [g.vault_python(vault), f"AI-Agent/scripts/{name}.py", *args]

    def stage(self, vault: Path, rel: str, text: str) -> None:
        g.write(vault / rel, text)
        g.must(["git", "add", "--", rel], vault, self.base)

    def one_note(self, vault: Path, rel: str, name: str, number: int) -> None:
        """The timed commit of one new note; a repeat commits another new note."""
        tries = [0]

        def again() -> None:
            tries[0] += 1
            self.stage(vault, f"{rel}{'-again' * tries[0]}.md", g.note(f"Bench note {number} again {tries[0]}"))

        self.stage(vault, f"{rel}.md", g.note(f"Bench note {number}"))
        self.timed(name, ["git", "commit", "-q", "-m", f"one note {number}"], vault, again=again)

    def fresh(self, tree: Path, vault: Path, warm: Path) -> None:
        """A new vault through setup, first commit, doctor and audit."""
        g.remove(vault)
        g.export_tree(tree, vault, self.base)
        g.seed_plugins(warm, vault)
        self.timed("setup", g.setup_command(vault), vault)
        self.stage(vault, "02-Areas/Test.md", g.area_note())
        self.timed("first_commit", ["git", "commit", "-q", "-m", "first note"], vault)
        doctor = g.setup_command(vault)
        doctor = doctor[: doctor.index("--git-name")] + ["--check"]
        self.timed("doctor", doctor, vault)
        self.timed("audit", self.script(vault, "audit", "--ratchet"), vault)

    def commits(self) -> dict:
        """The one-note commit of --tree («new») and of --against («base»), in turn."""
        args = self.args
        plugins = Path(args.plugins_from).resolve() if args.plugins_from else None
        trees = {"new": self.tree, "base": Path(args.against).resolve()}
        warm = {name: g.build_vault(tree, self.work, f"warm-{name}", self.base, plugins)[0] for name, tree in trees.items()}
        names = list(trees)
        for number in range(1, args.runs + 1):
            print(f"run {number} of {args.runs}", flush=True)
            for name in names[number % 2:] + names[: number % 2]:
                vault = self.work / f"vault-{name}"
                self.fresh(trees[name], vault, warm[name])
                self.one_note(vault, f"03-Resources/zz-bench/note-{number}", f"one_note_commit:{name}", number)
        arms = {}
        for name in names:
            rows = self.samples[f"one_note_commit:{name}"]
            arms[name] = {**ab.summary([r[0] for r in rows]), "git_processes": int(statistics.median(r[1] for r in rows)),
                          "failed_runs": sum(1 for r in rows if r[3] != 0)}
        return {"instrument": "bench.py", "machine": ab.machine(warm["new"]), "runs": args.runs, "arms": arms,
                "rounds_thrown_out": self.dirty}

    def checks(self, vault: Path, suffix: str, number: int) -> None:
        """The steps that run both on the fresh vault and on the large one."""
        self.one_note(vault, f"03-Resources/zz-bench/note-{suffix}{number}", "one_note_commit" + suffix, number)

        def cold() -> None:
            for cache in (vault / "AI-Agent/state").glob("vault-index.sqlite3*"):
                cache.unlink()

        cold()
        self.timed("audit_cold_cache" + suffix, self.script(vault, "audit", "--ratchet"), vault, again=cold)
        same = lambda: None  # noqa: E731
        self.timed("audit_no_cache" + suffix, self.script(vault, "audit", "--ratchet", "--no-cache"), vault, again=same)
        for name in ("state", "entry_map"):
            if (vault / "AI-Agent/scripts" / f"{name}.py").is_file():
                self.timed(name + suffix, self.script(vault, name), vault, again=same)

    def run(self) -> dict:
        args = self.args
        plugins = Path(args.plugins_from).resolve() if args.plugins_from else None
        print("warm-up: one setup that is not counted", flush=True)
        warm, _text = g.build_vault(self.tree, self.work, "warm", self.base, plugins)
        for number in range(1, args.runs + 1):
            print(f"run {number} of {args.runs}", flush=True)
            vault = self.work / "vault"
            self.fresh(self.tree, vault, warm)
            self.checks(vault, "", number)
        if args.large:
            print(f"large vault: {args.large} extra notes", flush=True)
            large, _text = g.build_vault(self.tree, self.work, "large", {**self.base, "UV_OFFLINE": "1"}, warm)
            g.add_bulk(large, args.large)
            g.must(["git", "add", "-A"], large, self.base)
            g.must(["git", "commit", "-q", "-m", "bulk notes"], large, self.base)
            for number in range(1, args.runs + 1):
                print(f"large run {number} of {args.runs}", flush=True)
                self.timed("audit_large", self.script(large, "audit", "--ratchet"), large, again=lambda: None)
                self.checks(large, "_large", number)
        return self.report()

    def report(self) -> dict:
        steps = {}
        for name, rows in self.samples.items():
            steps[name] = {
                "median_s": round(statistics.median(r[0] for r in rows), 3),
                "runs_s": [round(r[0], 3) for r in rows],
                "git_processes": int(statistics.median(r[1] for r in rows)),
                "python_processes": int(statistics.median(r[2] for r in rows)),
                "failed_runs": sum(1 for r in rows if r[3] != 0),
            }
        sums = [sum(self.samples[n][i][0] for n in INSTALL_AND_CHECK) for i in range(self.args.runs)]
        git = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout.strip()
        return {
            "tree_version": (self.tree / "VERSION").read_text(encoding="utf-8").strip(),
            "system": platform.system(),
            "machine": platform.machine(),
            "cpus": __import__("os").cpu_count(),
            "python": platform.python_version(),
            "git": git,
            "uv": subprocess.run([shutil.which("uv") or "uv", "--version"], capture_output=True, text=True,
                                 check=False).stdout.strip(),
            "runs": self.args.runs,
            "large_extra_notes": self.args.large,
            "install_and_check_median_s": round(statistics.median(sums), 3),
            "rounds_thrown_out": self.dirty,
            "steps": steps,
        }


def table(data: dict) -> str:
    lines = [
        f"# Stratum {data['tree_version']} on {data['system']} ({data['cpus']} CPUs), median of {data['runs']} runs",
        "",
        f"Install and check (setup without downloads, first commit, doctor, audit): "
        f"**{data['install_and_check_median_s']} s**. Large steps have {data['large_extra_notes']} extra notes.",
        "",
        "| Step | Median s | Min s | Max s | git processes | python processes | Failed runs |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in data["steps"].items():
        lines.append(f"| {name} | {s['median_s']} | {min(s['runs_s'])} | {max(s['runs_s'])} | {s['git_processes']} "
                     f"| {s['python_processes']} | {s['failed_runs']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--md", default="")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--one-note", action="store_true", help="time only the one-note commit, of --tree and --against")
    ap.add_argument("--against", default="", help="with --one-note: the tree to compare with")
    ap.add_argument("--large", type=int, default=2000)
    ap.add_argument("--plugins-from", default="", help="a vault whose plugin files are copied in before setup")
    ap.add_argument("--offline", action="store_true", help="the warm-up may not download either")
    ap.add_argument("--keep", action="store_true", help="leave the trial vaults on disk")
    args = ap.parse_args()
    bench = Bench(args)
    if args.one_note:
        if not args.against:
            ap.error("--one-note needs --against")
        data = bench.commits()
        g.write(Path(args.out).resolve(), json.dumps(data, indent=1) + "\n")
        print(json.dumps(data["machine"]))
        print(f"rounds thrown out: {len(bench.dirty)} {bench.dirty}")
        for name, row in data["arms"].items():
            print(f"{name}: median {row['median_ms']} ms IQR {row['iqr_ms']} n={row['n']} CV {row['cv']:.1%} "
                  f"git {row['git_processes']} failed {row['failed_runs']}")
        if not args.keep:
            g.remove(bench.work)
        return 1 if any(row["failed_runs"] for row in data["arms"].values()) else 0
    data = bench.run()
    g.write(Path(args.out).resolve(), json.dumps(data, indent=1) + "\n")
    text = table(data)
    g.write(Path(args.md or Path(args.out).with_suffix(".md")).resolve(), text)
    print(text)
    if not args.keep:
        g.remove(bench.work)
    return 1 if any(s["failed_runs"] for s in data["steps"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
