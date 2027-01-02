#!/usr/bin/env python3
"""What the split CI run of SSR-T01 has to show before it counts (round 2).

Usage, from the checkout of the tree under test:
  ci_verdict.py mark --job NAME --out DIR                          record the commit that this job checked out
  ci_verdict.py shipped --label L --out DIR                        record which suites the tree does not hold
  ci_verdict.py suite --suite S --label L --out DIR [-- ARGS]      run one suite, record it, exit with its code
  ci_verdict.py control --suite S --label L --out DIR              the same on beta.17; exit 0 once it is recorded
  ci_verdict.py check --round quick|full --results DIR --needs needs.json --workflow bench.yml

What has to arrive is written here as constants, never worked out from the files that did arrive. In a quick round a
job of the full round is «not expected»; it is never «passed».
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

JOBS = {
    "quick": ("profile", "control", "suites", "commit-ab"),
    "full": ("profile", "control", "suites", "commit-ab", "golden", "bench", "update"),
}
# the merge gate (owner, 2027-01-01): the one-note commit on Windows, on both instruments
GATE_MS = 1150
GATE_CPU = "EPYC 7763"  # the slowest runner CPU; the gate is judged there alone (owner, 2027-01-01)
TIMINGS = {"commit-ab.json": "commit_ab.py", "bench-commit.json": "bench.py"}
NOISY = 0.05  # an arm with a CV over this is not usable
MODES = {"quick": ("utf8",), "full": ("utf8", "plain", "warn")}
GROUPS = {
    "quick": ("hook_run", "privacy_local-1", "privacy_local-2"),
    "full": ("hook_run", "privacy_local-1", "privacy_local-2", "rest", "audit_cas", "derive_live_arch"),
}
# checks per suite on windows-2025: run 53137264503, plus the cases that round 2 added (hook_run 9, privacy_local 5)
TOTALS = {
    "hook_run": 520,
    "privacy_local": 1934,
    "folder_check": 385,
    "team_mode": 159,
    "git_rules": 47,
    "large_attachments": 8,
    "project_repo": 58,
    "nested": 25,
    "upgrade_core": 171,
    "vault_doctor": 42,
    "walk_guard": 5,
    # task R2-B changed audit.py and derive_live_arch.py: counted on Linux in the release tree, never yet on Windows
    "audit_cas": 107,
    "derive_live_arch": 23,
}
# the first word of a suite's count line, where it is not the file name in capitals with dashes
WORDS = {"derive_live_arch": "DERIVELIVEARCH"}
UTF8_ONLY = (
    "team_mode",
    "git_rules",
    "large_attachments",
    "project_repo",
    "nested",
    "upgrade_core",
    "vault_doctor",
    "walk_guard",
)
NOT_SHIPPED = ("independence_proof", "release_ratchet", "release_schema")
# (passed, total) of beta.17 with the command of round 1 and with the command of round 2
CONTROL = {
    ("old", "team_mode"): (158, 159),
    ("old", "vault_doctor"): (37, 42),
    ("new", "team_mode"): (159, 159),
    ("new", "vault_doctor"): (42, 42),
}


def head() -> str:
    """The commit of the current checkout."""
    done = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, check=True)
    return done.stdout.decode("ascii").strip()


def record(out: str, name: str, data: dict) -> None:
    """One record; the other JSON files of a job are measurements, which the verdict does not read."""
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.rec.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def run_suite(suite: str, extra: list) -> dict:
    """Run one suite with this Python, pass its lines on, and read its numbers."""
    command = [sys.executable, f"AI-Agent/scripts/{suite}-tests.py", *extra]
    lines = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as running:
        for raw in running.stdout:
            sys.stdout.buffer.write(raw)
            sys.stdout.flush()
            lines.append(raw.decode("utf-8", "replace").rstrip("\r\n"))
    word = WORDS.get(suite, suite.upper().replace("_", "-")) + "-TESTS"
    counts = [m for m in (re.match(re.escape(word) + r":? (\d+)/(\d+)", line) for line in lines) if m]
    return {
        "suite": suite,
        "rc": running.returncode,
        "passed": int(counts[-1][1]) if counts else None,
        "total": int(counts[-1][2]) if counts else None,
        "ran_console": "RAN console" in lines,
        "console_failed": any(line.startswith("FAIL console") for line in lines),
        "encoding_warnings": sum("EncodingWarning" in line for line in lines),
        "commit": head(),
    }


def read_results(folder: Path) -> list:
    """Every record below the folder."""
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.rglob("*.rec.json"))]


def job_faults(round_: str, needs: dict, workflow: str) -> list:
    """The jobs: each one named by the workflow is in `needs`, each expected one succeeded."""
    body = workflow.split("\njobs:\n", 1)[-1]
    declared = set(re.findall(r"(?m)^  ([A-Za-z0-9_-]+):[ \t]*$", body)) - {"verdict"}
    faults = []
    if set(needs) != declared:
        faults.append(f"the needs list and the jobs of the workflow differ: {sorted(set(needs) ^ declared)}")
    if declared != set(JOBS["full"]):
        faults.append(f"the workflow and this file name other jobs: {sorted(declared ^ set(JOBS['full']))}")
    for job in JOBS["full"]:
        result = needs.get(job, {}).get("result", "missing")
        wanted = "success" if job in JOBS[round_] else "skipped"
        if result != wanted:
            faults.append(f"job {job}: {result}, expected {wanted}")
    return faults


def expected_suites(round_: str) -> list:
    """(label, suite) of every suite record that has to arrive."""
    found = []
    for mode in MODES[round_]:
        for group in GROUPS[round_]:
            suites = [group.split("-")[0]]
            if group == "rest":
                suites = ["folder_check", *(UTF8_ONLY if mode == "utf8" else ())]
            found += [(f"{mode}-{group}", suite) for suite in suites]
    return found


def suite_faults(round_: str, results: list) -> list:
    """Every expected suite ran, ended with 0, and passed as many checks as it has to."""
    rows = {(r["label"], r["suite"]): r for r in results if r.get("kind") == "suite"}
    faults = [f"missing: {suite} in {label}" for label, suite in expected_suites(round_) if (label, suite) not in rows]
    sums: dict = {}
    for (label, suite), row in rows.items():
        if row["rc"] != 0:
            faults.append(f"{suite} in {label}: exit code {row['rc']}")
        if row["passed"] is None or row["passed"] != row["total"]:
            faults.append(f"{suite} in {label}: passed {row['passed']} of {row['total']}")
        mode = label.split("-")[0]
        if mode == "warn" and row["encoding_warnings"]:
            faults.append(f"{suite} in {label}: {row['encoding_warnings']} EncodingWarning lines")
        if suite == "hook_run" and (not row["ran_console"] or row["console_failed"]):
            faults.append(f"hook_run in {label}: the console case did not run, or failed")
        passed, total = sums.get((mode, suite), (0, 0))
        sums[(mode, suite)] = (passed + (row["passed"] or 0), total + (row["total"] or 0))
    for (mode, suite), (passed, total) in sums.items():
        if (passed, total) != (TOTALS[suite], TOTALS[suite]):
            faults.append(f"{suite} in mode {mode}: {passed}/{total}, expected {TOTALS[suite]}/{TOTALS[suite]}")
    shipped = {r["label"]: tuple(r["absent"]) for r in results if r.get("kind") == "shipped"}
    for label in dict.fromkeys(label for label, _ in expected_suites(round_)):
        if shipped.get(label) != NOT_SHIPPED:
            faults.append(f"{label}: suites not shipped are {shipped.get(label)}, expected {NOT_SHIPPED}")
    return faults


def control_faults(results: list) -> list:
    """beta.17 fails with the old command and passes with the new one, number by number."""
    rows = {(r["label"], r["suite"]): (r["passed"], r["total"]) for r in results if r.get("kind") == "control"}
    return [
        f"control {key}: {rows.get(key)}, expected {want}" for key, want in CONTROL.items() if rows.get(key) != want
    ]


def commit_faults(round_: str, results: list) -> tuple[list, str]:
    """Every job of the round recorded the same commit of the tree."""
    marks = {r["job"]: r["commit"] for r in results if r.get("kind") == "mark"}
    faults = [f"job {job} recorded no commit" for job in JOBS[round_] if job not in marks]
    found = set(marks.values()) | {r["commit"] for r in results if r.get("kind") == "suite"}
    if len(found) != 1:
        faults.append(f"the jobs checked out different commits: {sorted(found)}")
    return faults, ",".join(sorted(found))


def timings(folder: Path) -> tuple[list, list, list, list]:
    """(lines to print, faults of the run, misses of the gate, reasons it was not judged), from both instruments.

    Both run in the job commit-ab, on one machine. Each file names its CPU, and a median is judged only on GATE_CPU."""
    lines, faults, misses, unjudged = [], [], [], []
    for name, instrument in TIMINGS.items():
        found = sorted(folder.rglob(name))
        if len(found) != 1:
            faults.append(f"{instrument}: {len(found)} files named {name}")
            unjudged.append(f"{instrument}: no numbers and no CPU")
            continue
        data = json.loads(found[0].read_text(encoding="utf-8"))
        cpu = data.get("machine", {}).get("cpu") or "unknown"
        lines.append(f"{instrument}: CPU {cpu}")
        arms = data.get("arms", {})
        for arm, row in arms.items():
            mark = "  NOT USABLE (CV over 5%)" if row["cv"] > NOISY else ""
            lines.append(f"{instrument} {arm}: {row['median_ms']} ms n={row['n']} CV {row['cv']:.1%}{mark}")
        new = arms.get("new")
        if not new:
            faults.append(f"{instrument}: no arm named new")
            unjudged.append(f"{instrument}: no arm named new")
            continue
        if new.get("failed_runs"):
            faults.append(f"{instrument}: {new['failed_runs']} commits of the new tree failed")
        if GATE_CPU not in cpu:
            unjudged.append(f"{instrument}: CPU {cpu}, not {GATE_CPU}; new tree {new['median_ms']} ms")
            continue
        if new["median_ms"] > GATE_MS:
            misses.append(f"{instrument}: the one-note commit of the new tree took {new['median_ms']} ms, over {GATE_MS}")
        if new["cv"] > NOISY:
            misses.append(f"{instrument}: the new arm has CV {new['cv']:.1%}, not usable, so {GATE_MS} ms is not shown")
    return lines, faults, misses, unjudged


def check(o: argparse.Namespace) -> int:
    """The verdict of one run."""
    results = read_results(Path(o.results))
    needs = json.loads(Path(o.needs).read_text(encoding="utf-8-sig"))
    faults = job_faults(o.round, needs, Path(o.workflow).read_text(encoding="utf-8").replace("\r\n", "\n"))
    faults += suite_faults(o.round, results) + control_faults(results)
    more, commit = commit_faults(o.round, results)
    faults += more
    lines, broken, misses, unjudged = timings(Path(o.results))
    faults += broken
    print(f"VERDICT round={o.round} commit={commit}")
    for job in JOBS["full"]:
        if job not in JOBS[o.round]:
            print(f"not expected: {job}")
    for fault in faults:
        print(f"FAIL {fault}")
    print("CHECKS RED" if faults else "CHECKS GREEN")
    for line in lines:
        print(line)
    for miss in misses:
        print(f"FAIL gate: {miss}")
    for reason in unjudged:
        print(f"not judged: {reason}")
    gate = "MISSED" if misses else "NOT JUDGED" if unjudged else "PASSED"
    print(f"GATE {GATE_MS} ms: {gate}")
    # a merge is judged on a full round, which does not pass without a judgement
    red = bool(faults or misses or (unjudged and o.round == "full"))
    unproven = " (gate not judged: no merge evidence)" if gate == "NOT JUDGED" else ""
    print(("RED" if red else "GREEN") + unproven)
    return 1 if red else 0


def main(argv: list | None = None) -> int:
    """The command line."""
    argv = sys.argv[1:] if argv is None else argv
    argv, extra = (argv[: argv.index("--")], argv[argv.index("--") + 1 :]) if "--" in argv else (argv, [])
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=("mark", "shipped", "suite", "control", "check"))
    for word in ("job", "out", "label", "suite", "round", "results", "needs", "workflow"):
        p.add_argument(f"--{word}", default="")
    o = p.parse_args(argv)
    if o.command == "check":
        return check(o)
    if o.command == "mark":
        commit = head()
        print(f"{o.job}: tree commit {commit}")
        record(
            o.out,
            f"mark-{o.job}-{os.environ.get('STRATEGY_LEG', 'one')}",
            {"kind": "mark", "job": o.job, "commit": commit},
        )
        return 0
    if o.command == "shipped":
        absent = [s for s in sorted([*TOTALS, *NOT_SHIPPED]) if not Path(f"AI-Agent/scripts/{s}-tests.py").is_file()]
        print("not shipped:", *absent)
        record(o.out, f"shipped-{o.label}", {"kind": "shipped", "label": o.label, "absent": absent})
        return 0
    row = {"kind": o.command, "label": o.label, **run_suite(o.suite, extra)}
    record(o.out, f"{o.command}-{o.label}-{o.suite}", row)
    if o.command == "control":
        return 0 if row["total"] is not None else 1
    return row["rc"]


if __name__ == "__main__":
    sys.exit(main())
