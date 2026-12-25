#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""ci_results-tests (SHW-T08): the release check reads every job's own result and knows which jobs must exist.

Each case is a stub `gh` on a private PATH that answers from a file; nothing reaches GitHub.
Usage: AI-Agent/vault-python AI-Agent/scripts/ci_results-tests.py"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOL = HERE.parent / "release-overlay/.github/scripts/ci_results.py"  # the overlay in the mother vault
if not TOOL.is_file():
    TOOL = ROOT / ".github/scripts/ci_results.py"
SHA = "a" * 40
CI = """
jobs:
  test:
    strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}
  test-no-utf8: {runs-on: windows-latest}
  new-user:
    strategy: {matrix: {os: [ubuntu-latest], source: [clone, github-zip, zip]}}
  package: {name: "Look at ${{ matrix.os }}", strategy: {matrix: {os: [macos-latest]}}}
"""
NAMES = ["test (ubuntu-latest)", "test (windows-latest)", "test-no-utf8", "new-user (ubuntu-latest, clone)"]
NAMES += ["new-user (ubuntu-latest, zip)", "Look at macos-latest", "new-user (ubuntu-latest, github-zip)"]
# state.json: {"ci": text, "runs": [answer to each look, the last one repeats], "jobs": {"<run>/<attempt>": [...]}}
STUB = """
import json, pathlib, sys
folder, args = pathlib.Path(__file__).parent, sys.argv[1:]
state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
with (folder / "calls.log").open("a", encoding="utf-8") as log:
    log.write(" ".join(args) + "\\n")
if args[0] == "api":
    print(state["ci"])
elif args[:2] == ["run", "list"]:
    looks = (folder / "calls.log").read_text(encoding="utf-8").count("run list")
    print(json.dumps(state["runs"][min(looks, len(state["runs"])) - 1]))
elif args[:2] == ["run", "view"]:
    print(json.dumps({"jobs": state["jobs"][args[2] + "/" + args[args.index("--attempt") + 1]]}))
else:
    sys.exit("the stub knows no such call")
"""
LINUX, WINDOWS = "(macOS and Linux)", "(Windows)"
MAIN = {  # the main steps of each job in NAMES
    NAMES[0]: [f"Run the tests {LINUX}", "Run the pre-commit hook"],
    NAMES[1]: [f"Run the tests {WINDOWS}", "Run the pre-commit hook"],
    NAMES[2]: ["Run the tests without UTF-8 mode"],
    NAMES[3]: [f"A new user from a clone or from GitHub's ZIP {LINUX}"],
    NAMES[4]: [f"A new user from the ZIP {LINUX}"],
    NAMES[5]: ["Pack this checkout"],
    NAMES[6]: [f"A new user from a clone or from GitHub's ZIP {LINUX}"],
}
R: list[tuple[str, bool, object]] = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def jobs(**changed: str) -> list[dict]:
    """Every expected job with the conclusion `success`, but for the ones named by their place: j1="failure"."""
    found = []
    for name in NAMES:
        steps = [{"name": step, "conclusion": "success"} for step in ("Set up job", *MAIN[name])]
        found.append({"name": name, "conclusion": "success", "status": "completed", "steps": steps})
    for key, value in changed.items():
        found[int(key[1:])]["conclusion"] = value
    return found


def with_step(job: int, step: str, conclusion: str | None) -> list[dict]:
    """Every job green, but one step of one job with another conclusion, or gone (None)."""
    found = jobs()
    steps = [s for s in found[job]["steps"] if s["name"] != step]
    found[job]["steps"] = steps + ([{"name": step, "conclusion": conclusion}] if conclusion else [])
    return found


def a_run(status: str = "completed", attempt: int = 1, number: int = 7, event: str = "push") -> dict:
    return {"databaseId": number, "attempt": attempt, "status": status, "event": event}


def ask(runs: list, answers: dict, *extra: str, ci: str = CI) -> subprocess.CompletedProcess:
    """ci_results.py against a stub that holds this state."""
    with tempfile.TemporaryDirectory(prefix="ci-") as name:
        folder = Path(name)
        (folder / "state.json").write_text(json.dumps({"ci": ci, "runs": runs, "jobs": answers}), encoding="utf-8")
        (folder / "stub.py").write_text(STUB, encoding="utf-8")
        if os.name == "nt":
            (folder / "gh.cmd").write_text(f'@"{sys.executable}" "%~dp0stub.py" %*\n', encoding="utf-8")
        else:
            (folder / "gh").write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{folder}/stub.py" "$@"\n', encoding="utf-8"
            )
            (folder / "gh").chmod(0o755)
        command = [sys.executable, str(TOOL), "--repo", "o/n", "--sha", SHA, *extra]
        env = {**os.environ, "PATH": str(folder)}
        return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", env=env, check=False)


def case(name: str, code: int, says: list[str], r: subprocess.CompletedProcess) -> None:
    ok(name, r.returncode == code and all(s in r.stdout for s in says), (r.returncode, r.stdout, r.stderr[-300:]))


def main() -> int:
    done = [[a_run()]]
    case("C01-every-job-succeeded", 0, ["success    test (windows-latest)"], ask(done, {"7/1": jobs()}))
    r = ask(done, {"7/1": jobs(j1="failure")})
    case("C02-a-failed-job-in-a-run-that-succeeded-is-named", 1, ["FAIL test (windows-latest): failure"], r)
    second = {"7/1": jobs(j1="failure"), "7/2": jobs()}
    r = ask([[a_run(attempt=2)]], second)
    case("C03-an-earlier-failure-stays-visible", 0, ["attempt 1: failure test (windows-latest), 3 step(s)"], r)
    for number, result in ((4, "skipped"), (5, "cancelled")):
        r = ask(done, {"7/1": jobs(j2=result)})
        case(f"C0{number}-a-{result}-job-is-a-failure", 1, [f"FAIL test-no-utf8: {result}"], r)
    case("C06-no-run-for-the-commit", 1, ["no ci run for commit"], ask([[]], {}))
    open_run = [a_run("in_progress")]
    unfinished = jobs()
    unfinished[0].update(conclusion="", status="in_progress")
    r = ask([open_run], {"7/1": unfinished})
    case("C07-a-run-that-is-not-finished", 1, ["is not finished", "FAIL test (ubuntu-latest): in_progress"], r)
    r = ask([open_run, open_run, [a_run()]], {"7/1": jobs()}, "--wait", "30", "--poll", "0.1")
    case("C08-a-run-that-finishes-during-the-wait", 0, [], r)
    r = ask([[], [a_run()]], {"7/1": jobs()}, "--wait", "30", "--poll", "0.1")
    case("C08b-a-run-that-appears-during-the-wait", 0, [], r)
    r = ask([[a_run(attempt=2)]], {"7/1": jobs(), "7/2": jobs(j0="failure")})
    case("C09-of-two-attempts-the-later-one-decides", 1, ["FAIL test (ubuntu-latest): failure"], r)
    r = ask(done, {"7/1": [j for j in jobs() if j["name"] != NAMES[4]]})
    case("C10-a-leg-that-is-not-there", 1, ["FAIL new-user (ubuntu-latest, zip): not in run 7"], r)
    r = ask(done, {"7/1": [j for j in jobs() if j["name"] != "test-no-utf8"]})
    case("C11-an-absent-test-no-utf8", 1, ["FAIL test-no-utf8: not in run 7"], r)
    two = [[a_run(), a_run(number=8, event="pull_request")]]
    r = ask(two, {"7/1": jobs(), "8/1": jobs(j3="failure")})
    case("C12-every-run-of-the-commit-is-judged", 1, ["clone): failure (run 8)", "run 7 (push)"], r)
    odd = "jobs: {test: {strategy: {matrix: {os: [a], include: [{os: b}]}}}}"
    r = ask(done, {"7/1": jobs()}, ci=odd)
    case("C13-a-matrix-it-cannot-write-out-is-a-failure", 1, ["could not be read"], r)
    case("C14-a-gh-that-fails-is-a-failure", 1, ["could not be read"], ask(done, {}))
    r = ask(done, {"7/1": jobs()}, "--sha", "abc123")
    ok("C15-a-short-hash-is-refused", r.returncode == 2, r.stderr[-200:])

    # condition 21: a green job whose main step never ran
    tests = f"Run the tests {WINDOWS}"
    r = ask(done, {"7/1": with_step(1, tests, "skipped")})
    case("C16-a-skipped-main-step-of-a-green-job", 1, [f"FAIL test (windows-latest): step «{tests}»: skipped"], r)
    r = ask(done, {"7/1": with_step(1, tests, None)})
    case("C17-a-main-step-that-is-not-there", 1, [f"FAIL test (windows-latest): step «{tests}»: not there"], r)
    r = ask(done, {"7/1": with_step(4, MAIN[NAMES[4]][0], "skipped")})
    case("C18-a-skipped-trial-of-one-leg", 1, ["FAIL new-user (ubuntu-latest, zip): step", "skipped"], r)
    zip_leg = "FAIL new-user (ubuntu-latest, github-zip): "
    r = ask(done, {"7/1": jobs()[:6]})
    case("C21-the-leg-of-githubs-zip-is-not-there", 1, [zip_leg + "not in run 7"], r)
    r = ask(done, {"7/1": jobs(j6="failure")})
    case("C22-the-leg-of-githubs-zip-is-red", 1, [zip_leg + "failure"], r)
    r = ask(done, {"7/1": with_step(6, MAIN[NAMES[6]][0], "skipped")})
    case("C23-the-leg-of-githubs-zip-skipped-its-trial", 1, [zip_leg + "step", "skipped"], r)
    r = ask(done, {"7/1": with_step(0, tests, "skipped")})
    case("C19-the-other-systems-step-may-be-skipped", 0, [], r)
    r = ask(done, {"7/1": jobs()}, ci=CI + "  extra: {runs-on: ubuntu-latest}\n")
    case("C20-a-job-without-a-named-main-step-is-a-failure", 1, ["job extra: MAIN_STEPS"], r)

    # SHW-T112: the Windows tests in parts, a job whose legs have no `os`
    legs = [f"{job} ({k})" for job in ("test-windows", "test-no-utf8") for k in (1, 2)]
    steps = [[f"Run the tests {WINDOWS}", "Run the pre-commit hook"]] * 2 + [["Run the tests without UTF-8 mode"]] * 2
    parts = "jobs:\n" + "".join(
        f"  {j}: {{strategy: {{matrix: {{part: [1, 2]}}}}}}\n" for j in ("test-windows", "test-no-utf8")
    )

    def green(without: str = "", skipped: str = "") -> list[dict]:
        """The four Windows legs, all green; one is missing, or its first main step was skipped."""
        return [{"name": leg, "status": "completed", "conclusion": "success",
                 "steps": [{"name": s, "conclusion": "skipped" if leg == skipped and s == main[0] else "success"}
                           for s in main]}
                for leg, main in zip(legs, steps, strict=True) if leg != without]

    case("C21-both-parts-of-both-windows-jobs", 0, legs, ask(done, {"7/1": green()}, ci=parts))
    r = ask(done, {"7/1": green(without=legs[1])}, ci=parts)
    case("C22-a-part-that-is-not-there", 1, ["FAIL test-windows (2): not in run 7"], r)
    r = ask(done, {"7/1": green(skipped=legs[0])}, ci=parts)
    case("C23-a-part-whose-tests-were-skipped", 1, [f"FAIL test-windows (1): step «{tests}»: skipped"], r)

    failed = [x for x in R if not x[1]]
    for name, passed, got in R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
    print(f"CI-RESULTS-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
