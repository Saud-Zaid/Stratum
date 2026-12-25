#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""ci_results.py: read the real result of every job of the `ci` runs of one commit, before a release is published.

Usage: python .github/scripts/ci_results.py --repo OWNER/NAME --sha COMMIT [--wait SECONDS] [--poll SECONDS]

A run's own conclusion is not enough: a job with `continue-on-error` can fail inside a run that says `success`. So this
reads each job. The names of the jobs that must exist come from `.github/workflows/ci.yml` of the same commit, with each
matrix written out, so a job that was renamed, removed or lost from a matrix is a failure too. No job may fail.
A step whose `if` is wrong is skipped and its job still says `success`, so the steps in MAIN_STEPS, which do the work a
job exists for, must have succeeded as well.
When a commit has several `ci` runs, each one is judged, in its latest attempt; the jobs of an earlier attempt that did
not succeed are printed with the number of their steps, because a second attempt hides them.

It only reads, through `gh`. It needs PyYAML: run it with the vault's own Python.
Exit code: 0 when every expected job is there and every job and every main step has the conclusion `success`; else 1;
2 for bad usage.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import shutil
import subprocess
import sys
import time

import yaml

WORKFLOW = ".github/workflows/ci.yml"
# job id: the steps that must have succeeded. {system} and {source} come from the leg's matrix.
MAIN_STEPS = {
    "test": ("Run the tests ({system})", "Run the pre-commit hook"),
    "test-windows": ("Run the tests (Windows)", "Run the pre-commit hook"),
    "test-no-utf8": ("Run the tests without UTF-8 mode",),
    "package": ("Pack this checkout",),
    "new-user": ("A new user from {source} ({system})",),
    "update-from-published": ("Update from the published release ({system})",),
    "update-from-last-release": (
        "Update to N+1 with the vault's own engine",
        "Commit the update through the member's own hook",
        "Undo returns the bytes from before the update",
    ),
}


class ResultError(Exception):
    """The results could not be read, which is never a pass."""


def gh(*args: str) -> str:
    """The output of one `gh` call that only reads."""
    program = shutil.which("gh")
    if not program:
        raise ResultError("gh is not installed")
    r = subprocess.run([program, *args], capture_output=True, encoding="utf-8", errors="replace", check=False)
    if r.returncode:
        raise ResultError(f"gh {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def _legs(job_id: str, job: dict) -> list[dict]:
    """The matrix of a job written out, one {key: value} per leg; one empty leg when it has no matrix."""
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    known = isinstance(matrix, dict) and not {"include", "exclude"} & set(matrix)
    if "uses" in job or not known or not all(isinstance(v, list) and v for v in matrix.values()):
        raise ResultError(
            f"job {job_id}: a called workflow or this form of matrix is not one this script can write out"
        )
    return [dict(zip(matrix, values, strict=True)) for values in itertools.product(*matrix.values())]


def _main_steps(job_id: str, leg: dict) -> list[str]:
    """The names of the steps that do the work of this leg."""
    if job_id not in MAIN_STEPS:
        raise ResultError(f"job {job_id}: MAIN_STEPS does not say which of its steps does its work")
    system = "Windows" if str(leg.get("os", "")).startswith("windows") else "macOS and Linux"
    source = "the ZIP" if leg.get("source") == "zip" else "a clone or from GitHub's ZIP"
    return [name.format(system=system, source=source) for name in MAIN_STEPS[job_id]]


def expected_steps(workflow: str) -> dict[str, list[str]]:
    """The names GitHub gives the jobs of a workflow file, in its order, each with its main steps."""
    found = {}
    for job_id, job in (yaml.safe_load(workflow).get("jobs") or {}).items():
        for leg in _legs(job_id, job):
            if "name" in job:
                name = re.sub(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}", lambda m, leg=leg: str(leg[m[1]]), str(job["name"]))
            else:
                name = f"{job_id} ({', '.join(map(str, leg.values()))})" if leg else job_id
            found[name] = _main_steps(job_id, leg)
    if not found:
        raise ResultError(f"{WORKFLOW} has no job")
    return found


def step_problems(job: dict, main: list[str]) -> list[str]:
    """The main steps of a job that did not succeed, or that it does not have."""
    ended = {step.get("name"): step.get("conclusion") or step.get("status") for step in job.get("steps") or []}
    return [f"step «{name}»: {ended.get(name, 'not there')}" for name in main if ended.get(name) != "success"]


def find_runs(repo: str, sha: str) -> list[dict]:
    """The `ci` runs of the commit, newest first."""
    fields = "databaseId,attempt,status,event"
    return json.loads(gh("run", "list", "-R", repo, "-w", "ci", "--commit", sha, "-L", "50", "--json", fields))


def jobs_of(repo: str, run: int, attempt: int) -> list[dict]:
    """The jobs of one attempt of a run."""
    answer = gh("run", "view", str(run), "-R", repo, "--attempt", str(attempt), "--json", "jobs")
    return json.loads(answer)["jobs"]


def wait_for_runs(repo: str, sha: str, wait: float, poll: float) -> list[dict]:
    """The commit's runs once they have all finished, or as they are when the wait ends."""
    end = time.monotonic() + wait
    while True:
        runs = find_runs(repo, sha)
        left = end - time.monotonic()
        if left <= 0 or (runs and all(r["status"] == "completed" for r in runs)):
            return runs
        time.sleep(min(poll, left))


def judge(repo: str, run: dict, expected: dict[str, list[str]]) -> list[str]:
    """Print a line per job of a run's latest attempt and return what is wrong with it."""
    number, last = run["databaseId"], run["attempt"]
    print(f"run {number} ({run['event']}), attempt {last}, {run['status']}")
    wrong = [] if run["status"] == "completed" else [f"run {number} is not finished: {run['status']}"]
    jobs = jobs_of(repo, number, last)
    for job in jobs:
        result = job["conclusion"] or job["status"]
        print(f"  {result:10} {job['name']}")
        if result != "success":
            wrong.append(f"{job['name']}: {result} (run {number})")
            continue
        for problem in step_problems(job, expected.get(job["name"], [])):
            print(f"  {'':10} {problem}")
            wrong.append(f"{job['name']}: {problem} (run {number})")
    names = [job["name"] for job in jobs]
    wrong += [
        f"{name}: not in run {number}, and {WORKFLOW} of this commit has it" for name in expected if name not in names
    ]
    for attempt in range(1, last):
        for job in jobs_of(repo, number, attempt):
            if job["conclusion"] != "success":
                steps = len(job.get("steps") or [])
                print(f"  earlier attempt {attempt}: {job['conclusion']} {job['name']}, {steps} step(s)")
    return wrong


def check(repo: str, sha: str, wait: float, poll: float) -> list[str]:
    """Everything that keeps the commit from being released."""
    path = f"repos/{repo}/contents/{WORKFLOW}?ref={sha}"
    expected = expected_steps(gh("api", "-H", "Accept: application/vnd.github.raw+json", path))
    runs = wait_for_runs(repo, sha, wait, poll)
    if not runs:
        return [f"no ci run for commit {sha}"]
    return [line for run in runs for line in judge(repo, run, expected)]


def _commit(text: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise argparse.ArgumentTypeError("give the whole commit hash, 40 characters")
    return text


def main(argv: list[str] | None = None) -> int:
    """Judge one commit."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    form = argparse.RawDescriptionHelpFormatter
    ap = argparse.ArgumentParser(prog="ci_results", description=__doc__, formatter_class=form)
    ap.add_argument("--repo", required=True, help="OWNER/NAME on GitHub")
    ap.add_argument("--sha", required=True, type=_commit, help="the whole hash of the commit")
    ap.add_argument("--wait", type=float, default=0, help="seconds to wait for a run to appear and finish (default 0)")
    ap.add_argument("--poll", type=float, default=20, help="seconds between two looks during the wait (default 20)")
    args = ap.parse_args(argv)
    try:
        wrong = check(args.repo, args.sha, args.wait, args.poll)
    except (ResultError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
        wrong = [f"the results could not be read: {type(e).__name__}: {e}"]
    for line in wrong:
        print(f"FAIL {line}")
    print(f"CI-RESULTS {args.sha[:12]} {'every job succeeded' if not wrong else f'{len(wrong)} problem(s)'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
