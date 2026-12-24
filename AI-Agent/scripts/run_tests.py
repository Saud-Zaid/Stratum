# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""run_tests.py — run the test files listed in AI-Agent/config/test-classification.yaml.

Usage: python AI-Agent/scripts/run_tests.py [--set core|all] [--lane parallel|serial|all] [--jobs N] [--timeout S]
                                            [--only SUBSTRING] [--list] [--temp-check] [--allow-skip PATH ...]
                                            [--text-defaults cp1252]

The default set is `stratum_core`: the tests that ship with a release. A `parallel` lane runs concurrently, a `serial`
lane runs one file at a time afterwards (tests that touch shared state). A `probe_cli` entry is a probe tool, not a test:
it is listed and skipped. Each test runs in its own process with the interpreter that runs this script, from the vault
root, with the environment as it is (VAULT, TIKTOKEN_CACHE_DIR, ...) and a temp folder of its own (TMPDIR, TEMP, TMP):
what a test leaves there is counted on its line and removed. A test's line comes when it ends, with the output of one
that failed; one that passes its time limit is ended together with the programs it started. Exit code 0 only when every
selected test passes; a test that exits 77 reports SKIP (its inputs are not in this tree). A selection with no test in
it exits 1.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yaml  # noqa: E402

from _vaultlib import VAULT, force_utf8_stdio, rmtree_force, standard_parser  # noqa: E402

CLASSIFICATION = "AI-Agent/config/test-classification.yaml"
SETS = {"core": ("stratum_core",), "all": ("stratum_core", "mother_vault_drop")}
RUNNABLE = {"direct", "pytest_or_direct"}
FAILED = ("FAIL", "TIMEOUT", "MISSING")
NET_LOG = "stratum-tests-net-preflight.log"
# What a Python on Windows without UTF-8 mode does: text files and pipes default to cp1252, file names do not. A
# program's own stdout and stderr exist before this file is loaded: PYTHONIOENCODING sets those. A child that runs in
# UTF-8 mode keeps UTF-8 for all of them, as it would on Windows.
TEXT_DEFAULTS = '''"""Written by run_tests.py --text-defaults: text files and pipes default to {encoding}."""
import builtins
import io
import locale
import sys

ENCODING = "{encoding}"
_open, _Wrapper = io.open, io.TextIOWrapper


def _named(encoding):
    return ENCODING if encoding in (None, "locale") else encoding


def _text_open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
    if "b" not in mode:
        encoding = _named(encoding)
    return _open(file, mode, buffering, encoding, errors, newline, closefd, opener)


class TextIOWrapper(_Wrapper):
    def __init__(self, buffer, encoding=None, *args, **kwargs):
        super().__init__(buffer, _named(encoding), *args, **kwargs)


if sys.flags.utf8_mode:
    for _stream in (sys.stdin, sys.stdout, sys.stderr):
        if _stream is not None:
            _stream.reconfigure(encoding="utf-8")
else:
    io.open = builtins.open = _text_open
    io.TextIOWrapper = TextIOWrapper
    locale.getencoding = lambda: ENCODING
    locale.getpreferredencoding = lambda do_setlocale=True: ENCODING
'''


def load_plan(root: Path, which: str = "core", lane: str = "all", only: str = "") -> list[dict]:
    """Entries of the chosen set(s) in file order; each is {path, runner, lane, set}."""
    data = yaml.safe_load((root / CLASSIFICATION).read_text(encoding="utf-8"))
    plan = []
    for key in SETS[which]:
        for e in data.get(key) or []:
            if isinstance(e, str):   # a bare path (most of the mother-only set): a direct test on the serial lane
                e = {"path": e}
            if lane != "all" and e.get("lane", "serial") != lane:
                continue
            if only and only not in e["path"]:
                continue
            plan.append({"path": e["path"], "runner": e.get("runner", "direct"), "lane": e.get("lane", "serial"), "set": key})
    return plan


def _tail(out: str) -> str:
    """The last 15 lines, preceded by any earlier lines that name a failure (a long suite prints its FAIL line long before its summary)."""
    lines = out.splitlines()
    early = [ln for ln in lines[:-15] if "FAIL" in ln or "Error" in ln][:20]
    return "\n".join(early + lines[-15:])


_running: set[subprocess.Popen] = set()   # what an interrupted run has to end


def _end(p: subprocess.Popen) -> None:
    """End a test together with the programs it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGKILL)
    p.kill()
    p.wait()


def _end_all(lane: list[Future]) -> None:
    """Start no further test of the lane and end the running ones, one that is just starting included."""
    for test in lane:
        test.cancel()
    while not all(test.done() for test in lane):
        for p in list(_running):
            _end(p)
        time.sleep(0.05)


def _stop(number: int, _frame: object) -> None:
    """A signal that ends this program ends the tests too: they have sessions of their own and would live on."""
    signal.signal(number, signal.SIG_IGN)   # a second one must not break off the cleaning up
    print(f"run_tests: stopped by {signal.Signals(number).name}", file=sys.stderr, flush=True)
    raise SystemExit(128 + number)


@contextlib.contextmanager
def _stop_on_signals() -> Iterator[None]:
    """Treat SIGTERM and SIGHUP like Ctrl-C, where the system has them and nobody (nohup) switched them off."""
    taken = []
    if threading.current_thread() is threading.main_thread():   # Python lets no other thread set a handler
        numbers = [getattr(signal, name, None) for name in ("SIGTERM", "SIGHUP")]
        taken = [n for n in numbers if n is not None and signal.getsignal(n) == signal.SIG_DFL]
    for number in taken:
        signal.signal(number, _stop)
    try:
        yield
    finally:
        for number in taken:
            signal.signal(number, signal.SIG_DFL)


def _run_file(command: list[str], root: Path, env: dict, timeout: float) -> tuple[int | None, str]:
    """(exit code, output) of one test; the code is None when it passed its time limit. The output goes to files, not
    to pipes: a program the test left behind keeps a pipe open, and reading it would then wait for that program."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(command, cwd=root, env=env, stdout=out, stderr=err, start_new_session=True)
        _running.add(p)
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            _end(p)
            code = None
        except BaseException:   # Ctrl-C or _stop on the serial lane
            _end(p)
            raise
        finally:
            _running.discard(p)
        text = b""
        for stream in (out, err):
            stream.seek(0)
            text += stream.read()
    return code, text.decode("utf-8", "replace").replace("\r\n", "\n")


def run_one(root: Path, entry: dict, timeout: float, python: str | None = None, env: dict | None = None) -> dict:
    """PASS / FAIL / TIMEOUT / MISSING / SKIP for one entry. The mother-only set may be absent from a release tree."""
    path = root / entry["path"]
    res = {"path": entry["path"], "lane": entry["lane"], "seconds": 0.0, "tail": ""}
    res.update(left=0, folder="", note="")
    if entry["runner"] not in RUNNABLE:
        return {**res, "status": "SKIP", "probe": True, "tail": f"runner {entry['runner']} is a probe, not a test"}
    if not path.is_file():
        return {**res, "status": "SKIP" if entry["set"] != "stratum_core" else "MISSING", "tail": "file not found"}
    t0 = time.perf_counter()
    env = env or dict(os.environ, VAULT=str(root))
    code, out = _run_file([python or sys.executable, str(path)], root, env, timeout)
    status = {None: "TIMEOUT", 0: "PASS", 77: "SKIP"}.get(code, "FAIL")   # 77: the test says its inputs are not here
    res.update(status=status, seconds=round(time.perf_counter() - t0, 1), tail=_tail(out))
    return res


def _remove(folder: Path) -> str:
    """Remove a temp folder; the reason when it stays, which a process a test left behind can cause (Windows)."""
    try:
        rmtree_force(folder)
    except (OSError, TypeError) as e:   # TypeError: rmtree_force retries os.open without flags on an unreadable folder
        return f"{type(e).__name__}: {e}"
    return ""


def _in_own_folder(root: Path, entry: dict, folder: Path, env: dict, timeout: float, python: str | None) -> dict:
    """run_one with `folder` as the test's temp folder; afterwards what is left there is counted and removed."""
    folder.mkdir()
    res = run_one(root, entry, timeout, python, {**env, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(folder))})
    res["left"] = len(list(folder.iterdir()))
    res["note"] = _remove(folder)
    res["folder"] = str(folder) if res["note"] else ""
    return res


def _test_env(root: Path, run_folder: Path, text_defaults: str) -> dict:
    """The environment every test starts with, before its own temp folder."""
    env = dict(os.environ, VAULT=str(root))
    env.setdefault("STRATUM_NET_LOG", str(run_folder / NET_LOG))   # a test run must not write into the tree under test
    if text_defaults:
        site = run_folder / "py"
        site.mkdir()
        (site / "sitecustomize.py").write_text(TEXT_DEFAULTS.replace("{encoding}", text_defaults), encoding="utf-8")
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(site), env.get("PYTHONPATH", "")) if p)
        env.update(PYTHONIOENCODING=text_defaults, PYTHONUTF8="0")
    return env


@contextlib.contextmanager
def _run_folder() -> Iterator[Path]:
    """One folder for the run, with a short name: a path on Windows ends at 260 characters."""
    folder = Path(tempfile.mkdtemp(prefix="rt"))
    try:
        yield folder
    finally:
        why = _remove(folder)
        if why:
            print(f"run_tests: the run's temp folder {folder} was not removed: {why}", file=sys.stderr)


def run_plan(root: Path, plan: list[dict], jobs: int = 4, timeout: float = 280.0, python: str | None = None,
             text_defaults: str = "", tell: Callable[[dict], None] | None = None) -> list[dict]:
    """The parallel lane concurrently, then the serial lane one by one; results come back in plan order. `tell` gets
    each result when its test ends, one at a time."""
    results: dict[int, dict] = {}
    telling = threading.Lock()
    with _stop_on_signals(), _run_folder() as run_folder:
        env = _test_env(root, run_folder, text_defaults)

        def one(i: int) -> None:
            results[i] = _in_own_folder(root, plan[i], run_folder / str(i), env, timeout, python)
            if tell:
                with telling:
                    tell(results[i])

        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            lane = [ex.submit(one, i) for i, e in enumerate(plan) if e["lane"] == "parallel"]
            try:
                for test in lane:
                    test.result()
            except BaseException:   # Ctrl-C and _stop reach this program only: the tests have sessions of their own
                _end_all(lane)
                raise
        for i, e in enumerate(plan):
            if e["lane"] != "parallel":
                one(i)
    return [results[i] for i in range(len(plan))]


def result_line(r: dict) -> str:
    """One test file's line: status, path, seconds, and what it left in its temp folder."""
    left = f", left {r['left']} in its temp folder" if r["left"] else ""
    return f"{r['status']:7} {r['path']} ({r['seconds']}s){left}" + (f", not removed: {r['note']}" if r["note"] else "")


def skip_problems(results: list[dict], allowed: list[str]) -> list[str]:
    """What is wrong with the skips when `allowed` names, by whole path, the test files that may skip and must."""
    skipped = {r["path"] for r in results if r["status"] == "SKIP" and not r.get("probe")}
    return [f"SKIP not allowed: {p}" for p in sorted(skipped - set(allowed))] + [
        f"--allow-skip names a file that did not skip: {p}" for p in sorted(set(allowed) - skipped)
    ]


def summarize(results: list[dict]) -> tuple[int, int, int]:
    """(passed, selected, skipped): SKIP is not selected, so a probe never counts for or against."""
    skipped = sum(1 for r in results if r["status"] == "SKIP")
    return sum(1 for r in results if r["status"] == "PASS"), len(results) - skipped, skipped


def _temp_names() -> set[str]:
    """The names in the system's temp folder."""
    return set(os.listdir(tempfile.gettempdir()))


def print_result(r: dict) -> None:
    """A test file's line, and its output when it failed; flushed, so the log of a run that is stopped holds it."""
    print(result_line(r), flush=True)
    if r["status"] in FAILED:
        print(f"--- {r['status']} {r['path']}\n{r['tail']}\n---", flush=True)


def print_end(results: list[dict]) -> None:
    """The names of the files that failed once more, since their lines are far up, and what the files left behind."""
    for r in results:
        if r["status"] in FAILED:
            print(f"NOT PASSED {r['path']}: {r['status']}")
    print(f"TEMP {sum(1 for r in results if r['left'])} test file(s) left something in their temp folder")


def problems_of(args: argparse.Namespace, results: list[dict], before: set[str]) -> list[str]:
    """What fails the run beside a failed test: no test at all, a skip nobody named, a new name in the temp folder."""
    found = [] if any(not r.get("probe") for r in results) else ["this selection has no test in it"]
    if args.allow_skip:
        found += skip_problems(results, args.allow_skip)
        if any(r.get("probe") for r in results):
            print("the SKIP of a probe tool is not a test file's: it does not count for --allow-skip")
    if args.temp_check:
        folder = tempfile.gettempdir()
        found += [f"TEMP-CHECK new in {folder}: {name}" for name in sorted(_temp_names() - before)]
        print(f"TEMP-CHECK {folder}: {len(before)} name(s) before the run, {len(_temp_names())} after it")
    return found


def main(argv: list[str] | None = None) -> int:
    """Run the chosen tests and print one line each; 0 only when all is well."""
    force_utf8_stdio()
    ap = standard_parser(__doc__, "run_tests")
    ap.add_argument("--set", choices=sorted(SETS), default="core", dest="which",
                    help="core (default): the tests a release ships; all: also the tests the release leaves out")
    ap.add_argument("--lane", choices=["parallel", "serial", "all"], default="all",
                    help="which lane to run (default: all)")
    ap.add_argument("--jobs", type=int, default=4, help="tests run at once on the parallel lane (default 4)")
    ap.add_argument("--timeout", type=float, default=280.0, help="seconds each test file may run (default 280)")
    ap.add_argument("--only", default="", help="run only the tests whose path contains this text")
    ap.add_argument("--list", action="store_true", help="print the plan and exit")
    ap.add_argument("--temp-check", action="store_true",
                    help="exit 1 when the system's temp folder has a new name after the run")
    ap.add_argument("--allow-skip", action="append", default=[], metavar="PATH",
                    help="a test file that has to skip, by its whole path (repeatable); any other skip then fails")
    ap.add_argument("--text-defaults", choices=["cp1252"], default="",
                    help="run the tests with the text defaults of a Windows console without UTF-8 mode")
    args = ap.parse_args(argv)
    root = Path(os.environ.get("VAULT") or VAULT)
    plan = load_plan(root, args.which, args.lane, args.only)
    if args.list:
        for e in plan:
            print(f"{e['lane']:8} {e['runner']:17} {e['path']}")
        print(f"RUN-TESTS plan {len(plan)}")
        return 0
    before = _temp_names()
    results = run_plan(root, plan, args.jobs, args.timeout, text_defaults=args.text_defaults, tell=print_result)
    print_end(results)
    problems = problems_of(args, results, before)
    for line in problems:
        print(f"PROBLEM {line}")
    passed, selected, skipped = summarize(results)
    print(f"RUN-TESTS {passed}/{selected} passed ({skipped} skipped)")
    return 0 if passed == selected and not problems else 1


if __name__ == "__main__":
    sys.exit(main())
