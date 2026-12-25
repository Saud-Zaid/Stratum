# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests for run_tests.py: the plan comes from test-classification.yaml, lanes run in order, every outcome is reported,
and the exit code is 0 only when every selected test passed. All work happens in a temporary vault.
Usage: AI-Agent/vault-python AI-Agent/scripts/run_tests-tests.py"""
from __future__ import annotations

import ast
import contextlib
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import run_tests as RT

R = []
HERE = Path(__file__).resolve().parent


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


def _noexc(fn):
    try:
        return fn()
    except Exception as exc:   # noqa: BLE001
        return exc


def vault(entries_core, entries_mother=(), files=None):
    root = Path(tempfile.mkdtemp(prefix="runtests-"))
    (root / "AI-Agent" / "config").mkdir(parents=True)
    lines = ["version: 1", "stratum_core:"]
    for p, runner, lane in entries_core:
        lines += [f"  - path: {p}", f"    runner: {runner}", f"    lane: {lane}"]
    lines.append("mother_vault_drop:")
    for p, runner, lane in entries_mother:
        lines += [f"  - path: {p}", f"    runner: {runner}", f"    lane: {lane}"]
    (root / RT.CLASSIFICATION).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for rel, body in (files or {}).items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return root


_PASS, _FAIL = "print('ok')\n", "import sys\nprint('boom')\nsys.exit(3)\n"
_SLOW = "import time\ntime.sleep(30)\n"
# one file per test script (two processes appending to one shared file lose a line on Windows), stamped with the clock at run time
_ORDER = "import os,sys,time\nopen(os.environ['VAULT'] + '/order-' + os.path.basename(sys.argv[0]) + '.log', 'w').write(str(time.time_ns()))\n"


def _ends_with_an_error(node: ast.AST) -> bool:
    """True for a statement that can end a program with an error: an assert, unittest's main, or an exit whose code is
    not fixed at 0 or at 77 (the skip)."""
    if isinstance(node, ast.Assert):
        return True
    if not isinstance(node, ast.Call):
        return False
    name = ast.unparse(node.func)
    if name == "unittest.main":
        return True
    fixed = not node.args or (isinstance(node.args[0], ast.Constant) and node.args[0].value in (None, 0, 77))
    return name.rsplit(".", 1)[-1] in ("exit", "_exit", "SystemExit") and not fixed


def can_fail(source: str) -> bool:
    """False for a test file that ends with 0 whatever its cases say."""
    return any(_ends_with_an_error(n) for n in ast.walk(ast.parse(source)))


tmp = []
try:
    r1 = vault([("t/a-tests.py", "direct", "parallel"), ("t/b-tests.py", "direct", "serial"), ("t/c-tests.py", "direct", "parallel")],
               files={"t/a-tests.py": _PASS, "t/b-tests.py": _FAIL, "t/c-tests.py": _PASS}); tmp.append(r1)
    plan = RT.load_plan(r1)
    ok("T01-plan-keeps-file-order-and-lanes", [(e["path"], e["lane"]) for e in plan] == [("t/a-tests.py", "parallel"), ("t/b-tests.py", "serial"), ("t/c-tests.py", "parallel")], plan)
    res = RT.run_plan(r1, plan, jobs=2, timeout=20)
    ok("T02-results-in-plan-order-with-statuses", [(r["path"], r["status"]) for r in res] == [("t/a-tests.py", "PASS"), ("t/b-tests.py", "FAIL"), ("t/c-tests.py", "PASS")], [(r["path"], r["status"]) for r in res])
    ok("T03-failure-tail-carries-the-output", "boom" in res[1]["tail"])
    ok("T04-summary-counts", RT.summarize(res) == (2, 3, 0), RT.summarize(res))
    ok("T05-lane-filter", [e["path"] for e in RT.load_plan(r1, lane="serial")] == ["t/b-tests.py"] and [e["path"] for e in RT.load_plan(r1, only="a-tests")] == ["t/a-tests.py"])

    r2 = vault([("t/slow-tests.py", "direct", "serial"), ("t/gone-tests.py", "direct", "serial"), ("t/probe.py", "probe_cli", "serial")],
               [("t/mother-tests.py", "direct", "parallel")], files={"t/slow-tests.py": _SLOW, "t/probe.py": _PASS}); tmp.append(r2)
    res2 = RT.run_plan(r2, RT.load_plan(r2), timeout=1)
    st = {r["path"]: r["status"] for r in res2}
    ok("T06-timeout-is-reported-and-not-a-pass", st["t/slow-tests.py"] == "TIMEOUT", st)
    ok("T07-a-missing-core-file-fails", st["t/gone-tests.py"] == "MISSING", st)
    ok("T08-a-probe-is-skipped-not-counted", st["t/probe.py"] == "SKIP" and RT.summarize(res2) == (0, 2, 1), (st, RT.summarize(res2)))
    ok("T09-the-mother-set-is-not-selected-by-default", all(e["set"] == "stratum_core" for e in RT.load_plan(r2)) and any(e["set"] == "mother_vault_drop" for e in RT.load_plan(r2, "all")))
    ok("T10-a-missing-mother-only-file-is-a-skip-in-a-release-tree", {r["path"]: r["status"] for r in RT.run_plan(r2, RT.load_plan(r2, "all"), timeout=1)}["t/mother-tests.py"] == "SKIP")

    r3 = vault([("t/p1-tests.py", "direct", "parallel"), ("t/s1-tests.py", "direct", "serial"), ("t/p2-tests.py", "direct", "parallel")],
               files={"t/p1-tests.py": _ORDER, "t/s1-tests.py": _ORDER, "t/p2-tests.py": _ORDER}); tmp.append(r3)
    RT.run_plan(r3, RT.load_plan(r3), jobs=2, timeout=20)
    order = [n for _, n in sorted((int(f.read_text(encoding="utf-8")), f.name[len("order-"):-len(".log")]) for f in r3.glob("order-*.log"))]
    ok("T11-the-serial-lane-runs-after-the-parallel-lane", order[-1] == "s1-tests.py" and sorted(order[:2]) == ["p1-tests.py", "p2-tests.py"], order)

    r4 = vault([("t/skip-tests.py", "direct", "parallel"), ("t/ok-tests.py", "direct", "parallel")], files={"t/skip-tests.py": "import sys\nprint('inputs absent')\nsys.exit(77)\n", "t/ok-tests.py": _PASS}); tmp.append(r4)
    res4 = RT.run_plan(r4, RT.load_plan(r4), timeout=20)
    ok("T15-exit-77-is-a-skip-with-its-message-and-is-not-counted", [r["status"] for r in res4] == ["SKIP", "PASS"] and RT.summarize(res4) == (1, 1, 1) and "inputs absent" in res4[0]["tail"], res4)

    r5 = vault([("t/env-tests.py", "direct", "parallel")], files={"t/env-tests.py": "import os,sys\nsys.exit(0 if os.environ.get('STRATUM_NET_LOG','').endswith('stratum-tests-net-preflight.log') and os.environ.get('VAULT') else 4)\n"}); tmp.append(r5)
    ok("T16-children-get-a-temp-net-log-so-a-test-run-does-not-write-into-the-tree", RT.run_plan(r5, RT.load_plan(r5), timeout=20)[0]["status"] == "PASS")

    def cli(root, *a):
        return subprocess.run([sys.executable, str(HERE / "run_tests.py"), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ, VAULT=str(root)), timeout=60)
    good = vault([("t/a-tests.py", "direct", "parallel")], files={"t/a-tests.py": _PASS}); tmp.append(good)
    c1, c2, c3 = cli(good), cli(r1), cli(good, "--list")
    ok("T12-cli-exit-0-when-all-pass-and-1-when-one-fails", c1.returncode == 0 and "RUN-TESTS 1/1 passed" in c1.stdout and c2.returncode == 1 and "RUN-TESTS 2/3" in c2.stdout, (c1.stdout[-80:], c2.stdout[-80:]))
    ok("T13-list-prints-the-plan-without-running", c3.returncode == 0 and "RUN-TESTS plan 1" in c3.stdout)
    ok("T14-help-rc0-unknown-flag-rc2", cli(good, "--help").returncode == 0 and cli(good, "--bogus").returncode == 2)

    # Fable review: the real classification lists most mother-only tests as bare paths (`- AI-Agent/scripts/x-tests.py`),
    # a shape no fixture above used; `--set all` died on them with a TypeError before running anything
    r6 = vault([("t/a-tests.py", "direct", "parallel")], files={"t/a-tests.py": _PASS, "t/bare-tests.py": _PASS}); tmp.append(r6)
    with (r6 / RT.CLASSIFICATION).open("a", encoding="utf-8") as fh:
        fh.write("  - t/bare-tests.py\n  - path: t/dict-tests.py\n    runner: direct\n    lane: parallel\n")
    try:
        plan6 = RT.load_plan(r6, "all")
    except Exception as exc:   # noqa: BLE001
        plan6 = exc
    ok("T17-a-bare-path-entry-is-a-direct-serial-test", isinstance(plan6, list) and {"path": "t/bare-tests.py", "runner": "direct", "lane": "serial", "set": "mother_vault_drop"} in plan6, repr(plan6))
    c6 = cli(r6, "--set", "all")
    ok("T18-cli-set-all-runs-bare-entries", c6.returncode == 0 and "PASS    t/bare-tests.py" in c6.stdout and "RUN-TESTS 2/2 passed (1 skipped)" in c6.stdout, (c6.stdout[-200:], c6.stderr[-200:]))
    ok("T19-the-real-classification-loads-for-every-set", isinstance(_noexc(lambda: RT.load_plan(RT.VAULT, "all")), list), repr(_noexc(lambda: RT.load_plan(RT.VAULT, "all")))[:200])
    # --- a temp folder per test file (SHW-T08): what a test leaves is counted and removed, and the run goes on
    _LEAVES = "import tempfile, pathlib\npathlib.Path(tempfile.mkdtemp(prefix='left-'), 'x').write_text('x')\n"
    _LOCKED = (
        "import os, tempfile, pathlib\nd = pathlib.Path(tempfile.mkdtemp())\n(d / 'f').write_text('x')\n"
        "os.chmod(d / 'f', 0o444)\nos.chmod(d, 0o555)\n"
    )

    def cli_in(root: Path, system_temp: Path, *a: str) -> subprocess.CompletedProcess:
        """The runner with `system_temp` as the system's temp folder."""
        env = dict(os.environ, VAULT=str(root), **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(system_temp)))
        return subprocess.run([sys.executable, str(HERE / "run_tests.py"), *a], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env, timeout=60, check=False)

    def system_temp() -> Path:
        """A folder of this test that stands for the system's temp folder."""
        tmp.append(Path(tempfile.mkdtemp(prefix="systemp-")))
        return tmp[-1]

    def line_of(r: subprocess.CompletedProcess, path: str) -> str:
        """The runner's own line for a test file."""
        return next((ln for ln in r.stdout.splitlines() if ln[8:].startswith(path + " (")), "")

    r7 = vault([("t/leaves-tests.py", "direct", "parallel"), ("t/clean-tests.py", "direct", "serial")],
               files={"t/leaves-tests.py": _LEAVES, "t/clean-tests.py": _PASS})
    tmp.append(r7)
    s7 = system_temp()
    c7 = cli_in(r7, s7)
    ok("T20-what-a-test-leaves-is-counted-on-its-line-and-in-the-summary-and-is-gone",
       c7.returncode == 0 and "left 1 " in line_of(c7, "t/leaves-tests.py") and not list(s7.iterdir())
       and "1 test file(s) left something" in c7.stdout, (c7.stdout, list(s7.iterdir())))
    ok("T21-a-test-that-leaves-nothing-has-no-count", line_of(c7, "t/clean-tests.py").endswith("s)"), c7.stdout)

    r8 = vault([("t/locked-tests.py", "direct", "serial")], files={"t/locked-tests.py": _LOCKED})
    tmp.append(r8)
    s8 = system_temp()
    c8 = cli_in(r8, s8)
    ok("T22-a-read-only-file-in-a-read-only-folder-is-removed-with-the-runs-own-folder",
       c8.returncode == 0 and not list(s8.iterdir()), (c8.stdout, list(s8.iterdir())))
    _real_rm = RT.rmtree_force

    def _held(path: Path) -> None:
        """What Windows does while a left process holds a file."""
        raise PermissionError(13, "held by another process", str(path))

    RT.rmtree_force = _held
    try:
        res8 = _noexc(lambda: RT.run_plan(r7, RT.load_plan(r7), timeout=20))
    finally:
        RT.rmtree_force = _real_rm
    ok("T23-a-removal-that-raises-is-named-on-the-tests-line-and-keeps-its-result",
       isinstance(res8, list) and [r["status"] for r in res8] == ["PASS", "PASS"]
       and "not removed" in RT.result_line(res8[0]), res8)
    for r in res8 if isinstance(res8, list) else []:   # the stub left them: this test cleans up after itself
        if r["folder"]:
            shutil.rmtree(Path(r["folder"]).parent, ignore_errors=True)

    _STRAY = "import os, pathlib\npathlib.Path(os.environ['SYSTEM_TEMP'], 'stray-entry').write_text('x')\n"
    r9 = vault([("t/stray-tests.py", "direct", "serial")], files={"t/stray-tests.py": _STRAY})
    tmp.append(r9)
    s9 = system_temp()
    os.environ["SYSTEM_TEMP"] = str(s9)
    c9, c9b = cli_in(r9, s9, "--temp-check"), cli_in(r7, system_temp(), "--temp-check")
    os.environ.pop("SYSTEM_TEMP")
    ok("T24-temp-check-names-an-entry-a-test-wrote-into-the-systems-temp-folder",
       c9.returncode == 1 and "stray-entry" in c9.stdout, c9.stdout)
    ok("T25-temp-check-passes-when-the-systems-temp-folder-gained-nothing", c9b.returncode == 0, c9b.stdout)

    # --- skips are named (SHW-T08)
    _here = "t/skip-tests.py"
    c10 = [cli(r4, *a) for a in (
        (), ("--allow-skip", "t/ok-tests.py"), ("--allow-skip", _here), ("--allow-skip", "skip"),
        ("--allow-skip", _here, "--allow-skip", "t/ok-tests.py"))]
    ok("T26-without-the-argument-a-skip-changes-nothing", c10[0].returncode == 0, c10[0].stdout)
    ok("T27-a-skip-that-no-value-names-fails-with-the-file-named",
       c10[1].returncode == 1 and f"SKIP not allowed: {_here}" in c10[1].stdout, c10[1].stdout)
    ok("T28-a-skip-named-by-its-whole-path-passes", c10[2].returncode == 0, c10[2].stdout)
    ok("T29-a-part-of-the-path-allows-nothing",
       c10[3].returncode == 1 and f"not allowed: {_here}" in c10[3].stdout, c10[3].stdout)
    ok("T30-a-value-that-no-test-skipped-fails-with-the-value-named",
       c10[4].returncode == 1 and "did not skip: t/ok-tests.py" in c10[4].stdout, c10[4].stdout)
    r10 = vault([(_here, "direct", "serial"), ("t/probe.py", "probe_cli", "serial")],
                files={_here: "import sys\nsys.exit(77)\n", "t/probe.py": _PASS})
    tmp.append(r10)
    c11, c12 = cli(r10, "--allow-skip", _here), cli(good, "--only", "no-such-test")
    ok("T31-the-probe-is-not-a-test-file-and-does-not-count-as-a-skip",
       c11.returncode == 0 and "does not count" in c11.stdout, c11.stdout)
    ok("T32-a-selection-that-matches-no-test-fails", c12.returncode == 1 and "no test" in c12.stdout, c12.stdout)

    # --- a test that cannot fail (SHW-T08): vaultlib-tests.py printed FAIL and ended with 0
    _src = (HERE / "vaultlib-tests.py").read_text(encoding="utf-8").replace(
        "import subprocess\nimport sys\n", f"import subprocess\nimport sys\nsys.path.insert(0, {str(HERE)!r})\n", 1)
    _planted = _src.replace("\nfailed = [", '\nok("planted", False)\nfailed = [', 1)
    r11 = vault([("t/vaultlib-tests.py", "direct", "serial"), ("t/planted-tests.py", "direct", "serial")],
                files={"t/vaultlib-tests.py": _src, "t/planted-tests.py": _planted, "note.md": "# A note\n"})
    tmp.append(r11)
    c13, c14 = cli(r11, "--only", "vaultlib-tests"), cli(r11, "--only", "planted-tests")
    ok("T33-a-planted-failure-in-vaultlib-tests-reaches-the-runners-exit-code",
       c13.returncode == 0 and c14.returncode == 1 and "FAIL planted" in c14.stdout,
       (c13.stdout[-300:], c14.stdout[-300:]))
    _core = [e["path"] for e in RT.load_plan(RT.VAULT) if e["runner"] in RT.RUNNABLE]
    _there = [p for p in _core if (RT.VAULT / p).is_file()]
    _cannot = [p for p in _there if not can_fail((RT.VAULT / p).read_text(encoding="utf-8"))]
    ok("T34-every-core-test-file-has-a-way-to-end-with-an-error", not _cannot, _cannot)
    ok("T35-that-check-refuses-a-file-that-only-prints-and-one-that-only-skips",
       not can_fail("print('FAIL x')\n") and not can_fail("import sys\nsys.exit(77)\n")
       and not can_fail("import sys\nsys.exit(0)\n") and can_fail("import sys\nsys.exit(1 if x else 0)\n"))

    # --- Windows' text defaults (SHW-T08): a file, the program's own output, a child's output and a pipe
    _TEXT = """import locale, os, pathlib, subprocess, sys, tempfile
p = pathlib.Path(tempfile.mkdtemp(), "\\u0645\\u0644\\u0641")
p.write_bytes(b"\\xc3\\xa9")
child = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdout.encoding.encode())"]
raw = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([0xc3, 0xa9]))"]
piped = subprocess.run(raw, stdout=subprocess.PIPE, text=True).stdout
utf8 = dict(os.environ, PYTHONUTF8="1")
seen = {
    "file": p.read_text() == "\\u00c3\\u00a9" and p.open().encoding == "cp1252",
    "stdout": sys.stdout.encoding == "cp1252",
    "child": subprocess.run(child, stdout=subprocess.PIPE).stdout == b"cp1252",
    "pipe": piped == "\\u00c3\\u00a9",
    "locale": locale.getencoding() == "cp1252",
    "name": p.name in os.listdir(p.parent),
    "utf8-mode": subprocess.run(child, stdout=subprocess.PIPE, env=utf8).stdout == b"utf-8",
}
print(sorted(k for k, v in seen.items() if not v))
sys.exit(0 if all(seen.values()) else 1)
"""
    r12 = vault([("t/text-tests.py", "direct", "serial")], files={"t/text-tests.py": _TEXT})
    tmp.append(r12)
    c15 = cli(r12, "--text-defaults", "cp1252")
    ok("T36-text-defaults-cp1252-reach-files-stdout-a-child-and-a-pipe-and-spare-file-names-and-utf8-mode",
       c15.returncode == 0, c15.stdout + c15.stderr)

    # --- a run that is stopped or held (SHW-T08, condition 21)
    _WAITS = "import os, pathlib, time\nend = time.time() + 40\n" \
             "while time.time() < end and not pathlib.Path(os.environ['VAULT'], 'go').exists():\n    time.sleep(0.05)\n"
    r13 = vault([("t/quick-tests.py", "direct", "parallel"), ("t/boom-tests.py", "direct", "parallel"),
                 ("t/waits-tests.py", "direct", "serial")],
                files={"t/quick-tests.py": _PASS, "t/boom-tests.py": _FAIL, "t/waits-tests.py": _WAITS})
    tmp.append(r13)
    _log = r13 / "run.log"
    with _log.open("wb") as _out:
        _p = subprocess.Popen([sys.executable, str(HERE / "run_tests.py")], stdout=_out, stderr=_out,
                              env=dict(os.environ, VAULT=str(r13)))
        _until = time.time() + 30
        _early = ""
        while time.time() < _until and not ("PASS    t/quick" in _early and "boom\n" in _early):
            time.sleep(0.05)
            _early = _log.read_text(encoding="utf-8").replace("\r\n", "\n")
        _still = _p.poll() is None
        (r13 / "go").write_text("", encoding="utf-8")
        _p.wait(60)
    ok("T37-the-lines-and-a-failures-output-are-in-the-log-while-the-run-goes-on",
       _still and "PASS    t/quick-tests.py" in _early and "--- FAIL t/boom-tests.py\nboom\n" in _early
       and "t/waits-tests.py (" not in _early, (_still, _early))
    ok("T38-the-end-names-the-failed-files-once-more",
       "NOT PASSED t/boom-tests.py: FAIL" in _log.read_text(encoding="utf-8"), _log.read_text(encoding="utf-8"))

    # the child writes to `beat` for as long as it lives and holds the test's output open
    _BEAT = "import os, pathlib, sys, time\nend = time.time() + 40\n" \
            "while time.time() < end:\n    pathlib.Path(sys.argv[1]).write_text(str(time.time()))\n" \
            "    time.sleep(0.05)\n"
    _LEAVES_A_CHILD = "import os, pathlib, subprocess, sys, time\nroot = pathlib.Path(os.environ['VAULT'])\n" \
                      "beat = root / (pathlib.Path(sys.argv[0]).stem + '.beat')\n" \
                      "subprocess.Popen([sys.executable, str(root / 't/beat.py'), str(beat)])\n" \
                      "while not beat.exists():\n    time.sleep(0.05)\nprint('begun', flush=True)\n"
    r14 = vault([("t/held-tests.py", "direct", "serial")],
                files={"t/held-tests.py": _LEAVES_A_CHILD + "time.sleep(40)\n", "t/beat.py": _BEAT})
    tmp.append(r14)
    _t0 = time.time()
    res14 = RT.run_plan(r14, RT.load_plan(r14), timeout=4)[0]
    _took = time.time() - _t0
    _beats = []
    for _ in range(2):
        time.sleep(0.5)
        _beats.append((r14 / "held-tests.beat").read_text(encoding="utf-8"))
    ok("T39-a-test-past-its-limit-is-ended-with-its-child-and-does-not-hold-the-run",
       res14["status"] == "TIMEOUT" and _took < 20 and "begun" in res14["tail"] and _beats[0] == _beats[1],
       (res14, _took, _beats))

    # a time limit around the runner (SIGTERM) or a closed terminal (SIGHUP): on each lane the test and its child end
    def stopped_by(name: str, lane: str) -> tuple:
        """(the runner's exit code, did the child live on, what is left in the system's temp folder)."""
        root = vault([("t/held-tests.py", "direct", lane)],
                     files={"t/held-tests.py": _LEAVES_A_CHILD + "time.sleep(40)\n", "t/beat.py": _BEAT})
        tmp.append(root)
        left, beat, until = system_temp(), root / "held-tests.beat", time.time() + 30
        p = subprocess.Popen([sys.executable, str(HERE / "run_tests.py")], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             env=dict(os.environ, VAULT=str(root), TMPDIR=str(left)))
        while not beat.exists() and time.time() < until:
            time.sleep(0.05)
        p.send_signal(getattr(signal, name))
        code = p.wait(20)
        seen = []
        for _ in range(2):
            time.sleep(0.4)
            seen.append(beat.read_text(encoding="utf-8"))
        return code, seen[0] != seen[1], [x.name for x in left.iterdir()]

    # --- SHW-T112: --part K/N, and a file that runs as several programs (`parts: M`)
    _REAL = HERE.parents[1]
    _plan = RT.load_plan(_REAL)
    _more = [*_plan, *({"path": f"t/{lane}.py", "runner": "direct", "lane": lane, "set": "stratum_core"}
                       for lane in ("parallel", "serial"))]
    for _name, _list in (("the-real-list", _plan), ("one-file-more-in-each-lane", _more)):
        _wrong = [w for n in range(1, 5) for w in RT.lost_or_double(_list, RT.deal(RT.write_out(_list), n))]
        ok(f"T50-1-to-4-parts-are-the-whole-{_name}", _list and not _wrong, _wrong)

    def tree(*rows: tuple, parts: str = "", many: str = "2") -> Path:
        """A vault with a test file for each (name, lane, body); `parts` names the one that gets the key `parts`."""
        root = vault([(f"t/{n}.py", "direct", lane) for n, lane, _ in rows], files={f"t/{n}.py": b for n, _, b in rows})
        tmp.append(root)
        if parts:
            f = root / RT.CLASSIFICATION
            f.write_text(
                f.read_text(encoding="utf-8").replace(
                    f"  - path: t/{parts}.py\n", f"  - path: t/{parts}.py\n    parts: {many}\n"
                ),
                encoding="utf-8",
            )
        return root

    def ended(r: subprocess.CompletedProcess) -> list[str]:
        """`STATUS name` of each result line."""
        return [
            ln.rsplit(" (", 1)[0]
            for ln in r.stdout.splitlines()
            if re.match(r"(PASS|FAIL|SKIP|MISSING|TIMEOUT) .*\(\d", ln)
        ]

    # condition 2: the check stops a run before the first test. The dealing is replaced by one with a fault.
    _mark = "import os, pathlib\npathlib.Path(os.environ['VAULT'], 'started').touch()\nimport sys\nsys.exit(0)\n"
    _two = tree(("a", "parallel", _mark), ("b", "parallel", _mark))
    _extra = {"path": "t/other.py", "runner": "direct", "lane": "serial", "set": "stratum_core"}
    _true, _vault = RT.deal, os.environ.get("VAULT")
    for _name, _fault, _said in (
        ("loses-a-file", lambda p, n: [[], _true(p, n)[1]], "in no part: t/a.py"),
        ("gives-a-file-twice", lambda p, n: [p, _true(p, n)[1]], "2 times in the parts: t/b.py"),
        ("adds-a-file", lambda p, n: [[*_true(p, n)[0], _extra], _true(p, n)[1]], "not in the list: t/other.py"),
        ("leaves-a-part-empty", lambda p, n: [p, []], "part 2 is empty"),
    ):
        _out = io.StringIO()
        RT.deal, os.environ["VAULT"] = _fault, str(_two)
        try:
            with contextlib.redirect_stdout(_out):
                _code = RT.main(["--part", "1/2"])
        finally:
            RT.deal = _true
            os.environ.pop("VAULT") if _vault is None else os.environ.update(VAULT=_vault)
        ok(
            f"T51-a-dealing-that-{_name}-starts-nothing",
            _code == 1
            and _said in _out.getvalue()
            and "PROBLEM" in _out.getvalue()
            and not (_two / "started").exists(),
            _out.getvalue(),
        )

    # the same for the step that writes `parts` out, and for a `parts` that is no number of shares
    _shares = tree(("a", "parallel", _mark), ("b", "parallel", _mark), parts="a")
    _true_out, _out = RT.write_out, io.StringIO()
    RT.write_out, os.environ["VAULT"] = lambda p: _true_out(p)[1:], str(_shares)
    try:
        with contextlib.redirect_stdout(_out):
            _code = RT.main(["--part", "1/2"])
    finally:
        RT.write_out = _true_out
        os.environ.pop("VAULT") if _vault is None else os.environ.update(VAULT=_vault)
    ok("T51-a-writing-out-that-loses-a-share-starts-nothing", _code == 1 and not (_shares / "started").exists()
       and "PROBLEM in no part: t/a.py part 1/2" in _out.getvalue(), _out.getvalue())
    for _many in ("0", "1", "-1", "true", "two"):
        _odd = tree(("a", "parallel", _mark), ("b", "parallel", _mark), parts="a", many=_many)
        _runs = [cli(_odd, *_words) for _words in (("--part", "1/2"), ())]
        ok(f"T51-parts-{_many}-starts-nothing", [r.returncode for r in _runs] == [1, 1]
           and all("PROBLEM parts: " in r.stdout and "t/a.py" in r.stdout for r in _runs)
           and not (_odd / "started").exists(), [r.stdout for r in _runs])

    # conditions 3 and 4
    _four = tree(("a", "parallel", _PASS), ("b", "parallel", _FAIL), ("c", "serial", _PASS), ("d", "serial", _PASS))
    _runs = [cli(_four, "--part", f"{k}/2") for k in (1, 2)]
    ok("T52-two-parts-run-every-file-once", sorted(ended(_runs[0]) + ended(_runs[1]))
       == ["FAIL    t/b.py", "PASS    t/a.py", "PASS    t/c.py", "PASS    t/d.py"], [r.stdout for r in _runs])
    ok("T53-a-red-file-makes-its-own-part-red", [r.returncode for r in _runs] == [0, 1], [r.returncode for r in _runs])
    _skip = tree(("a", "parallel", "import sys\nsys.exit(77)\n"), ("b", "parallel", _PASS))
    _runs = [cli(_skip, "--part", f"{k}/2", "--allow-skip", "t/a.py") for k in (1, 2)]
    ok(
        "T54-a-named-skip-of-the-other-part-is-no-problem",
        [r.returncode for r in _runs] == [0, 0],
        [r.stdout for r in _runs],
    )
    _runs = [cli(_skip, "--part", f"{k}/2", "--allow-skip", "t/b.py") for k in (1, 2)]
    ok(
        "T55-each-part-judges-the-skips-itself",
        [r.returncode for r in _runs] == [1, 1]
        and "SKIP not allowed: t/a.py" in _runs[0].stdout
        and "did not skip: t/b.py" in _runs[1].stdout,
        [r.stdout for r in _runs],
    )
    _got = cli(_skip, "--part", "1/2", "--allow-skip", "t/gone.py")
    ok(
        "T56-a-named-skip-of-no-list-ends-the-run",
        _got.returncode == 1 and "not in the list: t/gone.py" in _got.stdout and not ended(_got),
        _got.stdout,
    )
    # condition 5
    for _bad in ("0/2", "3/2", "1", "1/2/3", "a/b"):
        _got = cli(_four, "--part", _bad)
        ok(f"T57-{_bad}-is-no-part", _got.returncode == 2 and not ended(_got), _got.stdout)
    # condition 6
    _says = (
        "import os, pathlib, sys\nname = 'args-' + '-'.join(sys.argv[1:]).replace('/', 'of')\n"
        "pathlib.Path(os.environ['VAULT'], name).touch()\nsys.exit(0)\n"
    )
    _split = tree(("a", "parallel", _PASS), ("big", "parallel", _says), ("z", "parallel", _PASS), parts="big")
    _runs = [cli(_split, "--part", f"{k}/2") for k in (1, 2)]
    ok(
        "T58-a-file-with-parts-runs-as-two-programs",
        [r.returncode for r in _runs] == [0, 0]
        and sorted(ended(_runs[0]) + ended(_runs[1]))
        == ["PASS    t/a.py", "PASS    t/big.py part 1/2", "PASS    t/big.py part 2/2", "PASS    t/z.py"]
        and sorted(f.name for f in _split.glob("args-*")) == ["args---part-1of2", "args---part-2of2"],
        [r.stdout for r in _runs],
    )
    _got = cli(_split)
    ok(
        "T59-without-the-option-it-is-one-with-no-argument",
        sorted(ended(_got)) == ["PASS    t/a.py", "PASS    t/big.py", "PASS    t/z.py"] and (_split / "args-").exists(),
        _got.stdout,
    )
    (_split / "t/big.py").write_text("import sys\nsys.exit(77)\n", encoding="utf-8")
    _runs = [cli(_split, "--part", f"{k}/2", "--allow-skip", "t/big.py") for k in (1, 2)]
    ok("T60-one-allowed-skip-covers-both-shares", [r.returncode for r in _runs] == [0, 0], [r.stdout for r in _runs])

    # condition 7: the shares of every real entry with `parts` name each case once
    def share_faults(whole: list[str], shares: list[list[str]]) -> list[str]:
        """What keeps the shares from naming every case exactly once."""
        joined = [n for s in shares for n in s]
        return (
            [f"lost: {n}" for n in whole if n not in joined]
            + [f"twice: {n}" for n in sorted(set(joined)) if joined.count(n) > 1]
            + [f"unknown: {n}" for n in joined if n not in whole]
            + [f"empty: {k}" for k, s in enumerate(shares, 1) if not s]
        )

    ok("T61-the-comparison-names-a-lost-a-doubled-and-an-empty-share", share_faults(["x", "y"], [["x"], ["x"], []])
       == ["lost: y", "twice: x", "empty: 3"], share_faults(["x", "y"], [["x"], ["x"], []]))
    _own = system_temp()
    _env = dict(os.environ, VAULT=str(_REAL), **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(_own)))

    def names(path: str, *a: str) -> list[str]:
        """The cases that a test file says it would run."""
        r = subprocess.run([sys.executable, str(_REAL / path), *a, "--names"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=_env, timeout=120, check=False)
        return r.stdout.split() if r.returncode == 0 else []

    _shared = [e for e in RT.load_plan(_REAL) if e.get("parts")]
    ok("T62-an-entry-has-parts", _shared)
    for _e in _shared:
        _whole = names(_e["path"])
        _wrong = share_faults(
            _whole, [names(_e["path"], "--part", f"{m}/{_e['parts']}") for m in range(1, _e["parts"] + 1)]
        )
        ok(
            f"T63-the-shares-of-{Path(_e['path']).name}-name-every-case-once",
            _whole and not _wrong,
            (len(_whole), _wrong[:5]),
        )
    ok("T64-asking-for-the-names-leaves-nothing", not list(_own.iterdir()), list(_own.iterdir()))

    # the two guards of a share, on three cases that do nothing: a share that loses a case is never green
    _short = """import importlib.util, sys
path, old, new = sys.argv[1:4]
source = open(path, encoding="utf-8").read()
if source.count(old) != 1:
    sys.exit("the text to change is not there once")
spec = importlib.util.spec_from_loader("local_files", loader=None)
suite = importlib.util.module_from_spec(spec)
suite.__file__ = path
sys.modules["local_files"] = suite
exec(compile(source.replace(old, new), path, "exec"), suite.__dict__)
def one(results): results.append(("one", True, ""))
def two(results): results.append(("two", True, ""))
def three(results): results.append(("three", True, ""))
suite.CASES[:] = [one, two, three]
suite.ABSENT, suite.make_base, suite.open_the_door = [], lambda: None, lambda: lambda: None
suite.attempt = lambda case, results: case(results)
sys.argv = ["local_files", "--part", "1/2"]
sys.exit(suite.main())
"""
    _suite = "AI-Agent/scripts/privacy_local-tests.py"
    for _what, _old, _new, _want in (
        ("a-whole-share-is-green", "for c in chosen for own", "for c in chosen for own", (0, "PART 1/2: 2 of 3 cases")),
        ("a-share-that-starts-a-case-less-is-red", "for c in chosen for own", "for c in chosen[1:] for own",
         (1, "PART 1/2: 1 of 3 cases")),
        ("a-share-that-starts-none-is-red", "for c in chosen for own", "for c in [] for own",
         (1, "PART 1/2: 0 of 3 cases")),
        ("shares-that-lose-a-case-are-red", "CASES[m::many]", "CASES[m:2:many]",
         (1, "no case to run, or a case lost")),
        ("shares-that-double-a-case-are-red", "CASES[m::many]", "CASES[0 if m else m::1]",
         (1, "no case to run, or a case lost")),
    ):  # fmt: skip
        _run = subprocess.run([sys.executable, "-c", _short, str(_REAL / _suite), _old, _new], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
                              env={**_env, "PYTHONPATH": str(_REAL / "AI-Agent/scripts")})  # fmt: skip
        _got = (_run.returncode, (_run.stdout.splitlines() or [""])[0])
        ok(f"T65-{_what}", _got == _want, (_got, _run.stderr[-300:]))

    if os.name == "nt":
        print("SKIP T40: Windows ends a program without a signal")
    else:
        signal.signal(signal.SIGHUP, signal.SIG_DFL)   # under nohup it is off, for the runner too
        for _name, _code in (("SIGTERM", 143), ("SIGHUP", 129)):
            for _lane in ("serial", "parallel"):
                _got = stopped_by(_name, _lane)
                ok(f"T40-{_name}-on-the-{_lane}-lane-ends-the-running-test-with-its-child",
                   _got == (_code, False, []), _got)
finally:
    for t in tmp:
        shutil.rmtree(t, ignore_errors=True)

failed = [r for r in R if not r[1]]
for name, passed, got in R:
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
print(f"RUN-TESTS-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
