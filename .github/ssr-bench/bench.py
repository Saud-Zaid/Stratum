#!/usr/bin/env python3
"""Time Stratum's install, check and most run scripts, and count the git and python processes each one starts.

Usage: python bench.py --tree <Stratum clone> --work <new or empty folder> --out bench.json [--md bench.md]
                       [--runs 5] [--large 2000] [--plugins-from <vault>] [--offline] [--keep]

A warm-up runs the product's setup once so that Python, the packages, the tokenizer and the plugins are on this
machine; it is the only run that may download, and `--offline` forbids that too. Every timed run works with
UV_OFFLINE=1. Each step is reported as the median of --runs runs. golden.py must stand beside this file.
Standard library only.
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

    def timed(self, name: str, command: list[str], vault: Path) -> None:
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

    def checks(self, vault: Path, suffix: str, number: int) -> None:
        """The steps that run both on the fresh vault and on the large one."""
        commit = ["git", "commit", "-q", "-m", f"one note {number}"]
        self.stage(vault, f"03-Resources/zz-bench/note-{suffix}{number}.md", g.note(f"Bench note {number}"))
        self.timed("one_note_commit" + suffix, commit, vault)
        for cache in (vault / "AI-Agent/state").glob("vault-index.sqlite3*"):
            cache.unlink()
        self.timed("audit_cold_cache" + suffix, self.script(vault, "audit", "--ratchet"), vault)
        self.timed("audit_no_cache" + suffix, self.script(vault, "audit", "--ratchet", "--no-cache"), vault)
        for name in ("state", "entry_map"):
            if (vault / "AI-Agent/scripts" / f"{name}.py").is_file():
                self.timed(name + suffix, self.script(vault, name), vault)

    def run(self) -> dict:
        args = self.args
        plugins = Path(args.plugins_from).resolve() if args.plugins_from else None
        print("warm-up: one setup that is not counted", flush=True)
        warm, _text = g.build_vault(self.tree, self.work, "warm", self.base, plugins)
        for number in range(1, args.runs + 1):
            print(f"run {number} of {args.runs}", flush=True)
            vault = self.work / "vault"
            g.remove(vault)
            g.export_tree(self.tree, vault, self.base)
            g.seed_plugins(warm, vault)
            self.timed("setup", g.setup_command(vault), vault)
            self.stage(vault, "02-Areas/Test.md", g.area_note())
            self.timed("first_commit", ["git", "commit", "-q", "-m", "first note"], vault)
            doctor = g.setup_command(vault)
            doctor = doctor[: doctor.index("--git-name")] + ["--check"]
            self.timed("doctor", doctor, vault)
            self.timed("audit", self.script(vault, "audit", "--ratchet"), vault)
            self.checks(vault, "", number)
        if args.large:
            print(f"large vault: {args.large} extra notes", flush=True)
            large, _text = g.build_vault(self.tree, self.work, "large", {**self.base, "UV_OFFLINE": "1"}, warm)
            g.add_bulk(large, args.large)
            g.must(["git", "add", "-A"], large, self.base)
            g.must(["git", "commit", "-q", "-m", "bulk notes"], large, self.base)
            for number in range(1, args.runs + 1):
                print(f"large run {number} of {args.runs}", flush=True)
                self.timed("audit_large", self.script(large, "audit", "--ratchet"), large)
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
    ap.add_argument("--large", type=int, default=2000)
    ap.add_argument("--plugins-from", default="", help="a vault whose plugin files are copied in before setup")
    ap.add_argument("--offline", action="store_true", help="the warm-up may not download either")
    ap.add_argument("--keep", action="store_true", help="leave the trial vaults on disk")
    args = ap.parse_args()
    bench = Bench(args)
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
