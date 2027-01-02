#!/usr/bin/env python3
"""Planted results for ci_verdict.py: a good round passes, and each planted fault fails. Usage: ci_verdict_test.py"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ci_verdict as v  # noqa: E402

COMMIT = "a" * 40
SLOWEST = "AMD EPYC 7763 64-Core Processor"
OTHER = "AMD EPYC 9V74 80-Core Processor"


def good(round_: str) -> dict:
    """The results, the needs and the workflow of a round in which everything went well."""
    records = {}
    for job in v.JOBS[round_]:
        records[f"mark-{job}"] = {"kind": "mark", "job": job, "commit": COMMIT}
    for label, suite in v.expected_suites(round_):
        total = v.TOTALS[suite]
        if "privacy_local" in label:  # two parts that add up to the whole
            total = total // 2 + (total % 2 if label.endswith("-1") else 0)
        records[f"suite-{label}-{suite}"] = {
            "kind": "suite",
            "label": label,
            "suite": suite,
            "rc": 0,
            "passed": total,
            "total": total,
            "ran_console": suite == "hook_run",
            "console_failed": False,
            "encoding_warnings": 0,
            "commit": COMMIT,
        }
        records[f"shipped-{label}"] = {"kind": "shipped", "label": label, "absent": list(v.NOT_SHIPPED)}
    for (command, suite), (passed, total) in v.CONTROL.items():
        records[f"control-{command}-{suite}"] = {
            "kind": "control",
            "label": command,
            "suite": suite,
            "passed": passed,
            "total": total,
        }
    timings = {}
    for name in v.TIMINGS:
        arm = {"median_ms": 900.0, "cv": 0.02, "n": 30}
        timings[name] = {"machine": {"cpu": SLOWEST}, "arms": {"base": {**arm, "median_ms": 2000.0}, "new": dict(arm)}}
    needs = {job: {"result": "success" if job in v.JOBS[round_] else "skipped"} for job in v.JOBS["full"]}
    workflow = "on: push\njobs:\n" + "".join(f"  {job}:\n    runs-on: x\n" for job in (*v.JOBS["full"], "verdict"))
    return {"records": records, "needs": needs, "workflow": workflow, "timings": timings}


def verdict(round_: str, planted: dict) -> tuple[int, str]:
    """`ci_verdict.py check` on the planted files, as the job runs it."""
    with tempfile.TemporaryDirectory(dir=".") as top:
        folder = Path(top)
        for name, data in planted["records"].items():
            v.record(str(folder / "results" / name), name, data)
        for name, data in planted["timings"].items():
            sub_folder = folder / "results" / "ssr-commit-ab"  # one job, one artifact, both instruments
            sub_folder.mkdir(parents=True, exist_ok=True)
            (sub_folder / name).write_text(json.dumps(data), encoding="utf-8")
        (folder / "needs.json").write_text(json.dumps(planted["needs"]), encoding="utf-8")
        (folder / "bench.yml").write_text(planted["workflow"], encoding="utf-8")
        command = [
            sys.executable,
            str(HERE / "ci_verdict.py"),
            "check",
            "--round",
            round_,
            "--results",
            str(folder / "results"),
            "--needs",
            str(folder / "needs.json"),
            "--workflow",
            str(folder / "bench.yml"),
        ]
        done = subprocess.run(command, capture_output=True, check=False)
        return done.returncode, done.stdout.decode("utf-8")


def missing_suite(p: dict) -> None:
    """One suite record is not there."""
    del p["records"]["suite-utf8-hook_run-hook_run"]


def failed_before_a_pass(p: dict) -> None:
    """An exit code of 1 although the counts are full, with later suites that passed."""
    p["records"]["suite-utf8-hook_run-hook_run"]["rc"] = 1


def one_too_low(p: dict) -> None:
    """A suite that ran one check fewer, all of them passing."""
    row = p["records"]["suite-utf8-hook_run-hook_run"]
    row["passed"] -= 1
    row["total"] -= 1


def skipped_job(p: dict) -> None:
    """A job that this round needs did not run."""
    p["needs"]["commit-ab"]["result"] = "skipped"


def other_commit(p: dict) -> None:
    """One job built another tree."""
    p["records"]["mark-profile"]["commit"] = "b" * 40


def not_in_needs(p: dict) -> None:
    """The workflow holds a job that the verdict does not wait for."""
    p["workflow"] += "  extra:\n    runs-on: x\n"


def no_console(p: dict) -> None:
    """The console case did not run."""
    p["records"]["suite-utf8-hook_run-hook_run"]["ran_console"] = False


def other_control(p: dict) -> None:
    """beta.17 does not fail with the old command."""
    p["records"]["control-old-team_mode"]["passed"] = 159


def slow_in_commit_ab(p: dict) -> None:
    """The median of commit_ab.py over the gate, the other instrument under it."""
    p["timings"]["commit-ab.json"]["arms"]["new"]["median_ms"] = 1150.1


def slow_in_bench(p: dict) -> None:
    """The median of bench.py over the gate, the other instrument under it."""
    p["timings"]["bench-commit.json"]["arms"]["new"]["median_ms"] = 1499.6


def noisy_new_arm(p: dict) -> None:
    """A median under the gate that a CV over 5% makes unusable."""
    p["timings"]["bench-commit.json"]["arms"]["new"]["cv"] = 0.051


def no_timing(p: dict) -> None:
    """One instrument left no numbers."""
    del p["timings"]["bench-commit.json"]


PLANTED: tuple[Callable[[dict], None], ...] = (
    slow_in_commit_ab,
    slow_in_bench,
    noisy_new_arm,
    no_timing,
    missing_suite,
    failed_before_a_pass,
    one_too_low,
    skipped_job,
    other_commit,
    not_in_needs,
    no_console,
    other_control,
)


def planted_cpu(cpu: str | None, median: float, only: str = "") -> dict:
    """A good quick round whose timing files name `cpu` (None: none) and give the new tree `median`."""
    planted = good("quick")
    for name, data in planted["timings"].items():
        if only in ("", name):
            data["machine"] = {} if cpu is None else {"cpu": cpu}
            data["arms"]["new"]["median_ms"] = median
    return planted


def gate_cases() -> list:
    """The 1,150 ms gate: judged on the slowest runner CPU alone (owner, 2027-01-01)."""
    found = []
    code, out = verdict("quick", planted_cpu(SLOWEST, 1150.0))
    found.append(("at-the-gate-on-7763-passes", code == 0 and "GATE 1150 ms: PASSED" in out, out))
    code, out = verdict("quick", planted_cpu(SLOWEST, 1499.6))
    wanted = ("GATE 1150 ms: MISSED", "CHECKS GREEN", "bench.py new: 1499.6 ms", f"CPU {SLOWEST}")
    found.append(("over-on-7763-is-red", code == 1 and all(w in out for w in wanted), out))
    for label, cpu, median in (("under-on-another-cpu", OTHER, 900.0), ("over-on-another-cpu", OTHER, 1499.6),
                               ("unknown-cpu", "unknown", 900.0), ("no-cpu", None, 900.0)):
        code, out = verdict("quick", planted_cpu(cpu, median))
        plain = "GATE 1150 ms: NOT JUDGED" in out and "PASSED" not in out and f"new: {median} ms" in out
        found.append((f"{label}-is-not-judged", code == 0 and plain and "no merge evidence" in out, out))
    planted = good("full")
    for data in planted["timings"].values():
        data["machine"]["cpu"] = OTHER
    code, out = verdict("full", planted)
    found.append(("a-merge-round-without-7763-does-not-pass", code == 1 and "NOT JUDGED" in out, out))
    code, out = verdict("quick", planted_cpu(OTHER, 900.0, only="bench-commit.json"))
    found.append(("one-instrument-on-another-cpu-is-not-a-pass", "NOT JUDGED" in out and "PASSED" not in out, out))
    planted = planted_cpu(SLOWEST, 1499.6, only="commit-ab.json")
    planted["timings"]["bench-commit.json"]["machine"]["cpu"] = OTHER
    code, out = verdict("quick", planted)
    found.append(("a-miss-on-one-7763-file-is-a-miss", code == 1 and "GATE 1150 ms: MISSED" in out, out))
    return found


def lone_miss_cases() -> list:
    """bench.py left no result (its step failed or was skipped) in a green job: that alone makes the round red."""
    found = []
    for round_ in ("quick", "full"):
        planted = good(round_)
        no_timing(planted)
        code, out = verdict(round_, planted)
        faults = [line for line in out.splitlines() if line.startswith("FAIL ")]
        alone = faults == ["FAIL bench.py: 0 files named bench-commit.json"]
        found.append((f"{round_}-missing-bench-result-alone-is-red", code == 1 and alone and "PASSED" not in out, out))
    return found


def workflow_cases() -> list:
    """The real workflow: its jobs and `needs` are the verdict's, and one job runs both instruments in turn."""
    text = (HERE.parent / "workflows" / "bench.yml").read_text(encoding="utf-8")
    names = re.search(r"(?m)^    needs: \[(.*)\]$", text)[1].split(", ")
    faults = v.job_faults("full", {name: {"result": "success"} for name in names}, text)
    found = [("the-workflow-and-the-job-lists-agree", not faults, "\n".join(faults))]
    body = text.split("\n  commit-ab:\n", 1)[1]
    body = re.split(r"(?m)^  [A-Za-z0-9_-]+:[ \t]*$", body)[0]
    steps = re.split(r"(?m)^      - ", body)
    commit_ab = [i for i, step in enumerate(steps) if "commit_ab.py run " in step]
    bench = [i for i, step in enumerate(steps) if "bench.py --one-note " in step]
    waits = [i for i, step in enumerate(steps) if "quiet.ps1" in step]
    ordered = len(commit_ab) == len(bench) == 1 and len(waits) == 2 and waits[0] < commit_ab[0] < waits[1] < bench[0]
    anyway = ordered and all("if: ${{ !cancelled() }}" in steps[i] for i in (waits[1], bench[0]))
    found.append(("one-job-waits-then-times-with-each-instrument", ordered, body))
    found.append(("bench-runs-after-a-failed-commit-ab", anyway, body))
    return found


def audit_suite_cases(workflow: str) -> list:
    """The full round runs audit_cas and derive_live_arch in every mode; the workflow has a leg and a step for each."""
    found = []
    for suite in ("audit_cas", "derive_live_arch"):
        for mode in v.MODES["full"]:
            planted = good("full")
            planted["records"].pop(f"suite-{mode}-{suite}-{suite}", None)
            code, out = verdict("full", planted)
            wanted = f"FAIL missing: {suite} in {mode}-{suite}"
            found.append((f"a-full-round-without-{suite}-in-{mode}-is-red", code == 1 and wanted in out, out))
        in_matrix = f'"{suite}"' in workflow and f"matrix.group == '{suite}'" in workflow
        found.append((f"{suite}-has-a-leg-and-a-step", in_matrix and f"--suite {suite} " in workflow, suite))
    for suite, line in (("audit_cas", "AUDIT-CAS-TESTS: 7/8 passed"), ("derive_live_arch", "DERIVELIVEARCH-TESTS 7/8"),
                        ("hook_run", "HOOK-RUN-TESTS 7/8")):
        with tempfile.TemporaryDirectory(dir=".") as top:
            script = Path(top) / "AI-Agent" / "scripts" / f"{suite}-tests.py"
            script.parent.mkdir(parents=True)
            script.write_text(f"print({line!r})\n", encoding="utf-8")
            code = (f"import sys; sys.path.insert(0, {str(HERE)!r}); import ci_verdict as v; v.head = lambda: 'x';"
                    f" r = v.run_suite({suite!r}, []); print('GOT', r['passed'], r['total'])")
            done = subprocess.run([sys.executable, "-c", code], cwd=top, capture_output=True, check=False)
            out = done.stdout.decode("utf-8")
            found.append((f"the-count-line-of-{suite}-is-read", "GOT 7 8" in out, out))
    return found


def main() -> int:
    """A good round of each kind is green, every planted fault is red."""
    results = []
    for round_ in ("quick", "full"):
        code, out = verdict(round_, good(round_))
        results.append((f"{round_}-good-round-is-green", code == 0 and f"round={round_}" in out, out))
        for fault in PLANTED:
            planted = good(round_)
            fault(planted)
            code, out = verdict(round_, planted)
            results.append((f"{round_}-{fault.__name__}-is-red", code == 1 and "FAIL " in out, out))
    results += gate_cases() + lone_miss_cases() + workflow_cases()
    results += audit_suite_cases((HERE.parent / "workflows" / "bench.yml").read_text(encoding="utf-8"))
    failed = [r for r in results if not r[1]]
    for name, _, out in failed:
        print(f"FAIL {name}\n{out}")
    print(f"CI-VERDICT-TESTS {len(results) - len(failed)}/{len(results)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
