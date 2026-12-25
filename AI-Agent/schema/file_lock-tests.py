# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for file_lock.py (SHW-T108): the wait with an end, the errors that are not waited out, the last line of a
file, and the switch for fsync. The two processes that write at once are in ledger-tests.py and agent_digest-tests.py.
Every test works in a temp folder. Usage: file_lock-tests"""

from __future__ import annotations

import ast
import errno
import os
import shutil
import sys
import tempfile
import threading
import types
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import file_lock as fl

T: list[tuple[str, bool, object]] = []
TMP = Path(tempfile.mkdtemp(prefix="file-lock-tests-"))


def ok(name: str, cond: object, got: object = "") -> None:
    T.append((name, bool(cond), got))


def answered(answers: list[int], run: Callable[[], object]) -> tuple[OSError | None, float]:
    """`run` with a lock that answers each try with the next errno, 0 for «free» and the last one for ever, and with
    a clock that only the pauses move. A free lock is really taken: Windows refuses to give back one that
    nobody took. Returns the error that came out and how long the clock says it took."""
    now = [0.0]
    saved = fl._try_lock, fl.time

    def try_lock(fd: int) -> None:
        code = answers.pop(0) if len(answers) > 1 else answers[0]
        if code:
            raise OSError(code, "no lock")
        saved[0](fd)

    def sleep(seconds: float) -> None:
        now[0] += seconds

    fl._try_lock, fl.time = try_lock, types.SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    came_out = None
    try:
        run()
    except OSError as e:
        came_out = e
    finally:
        fl._try_lock, fl.time = saved
    return came_out, now[0]


def test_wait_with_an_end() -> None:
    f = TMP / "wait.log"
    f.write_bytes(b"a\n")
    for held in (errno.EACCES, errno.EAGAIN):
        name = errno.errorcode[held]
        came_out, took = answered([held], lambda: fl.write_line(f, "b\n", limit=2))
        said = isinstance(came_out, TimeoutError) and "wait.log is still locked after 2 s" in str(came_out)
        ok(f"F1-a-held-lock-ends-at-the-limit-{name}", said and 2 <= took < 2.1, (came_out, took))
        ok(f"F2-and-nothing-is-written-{name}", f.read_bytes() == b"a\n", f.read_bytes())
    came_out, took = answered([errno.EAGAIN] * 50 + [0], lambda: fl.write_line(f, "b\n", limit=2))
    ok("F3-a-lock-that-comes-free-is-taken", came_out is None and 0.4 < took < 0.6, (came_out, took))
    ok("F4-and-the-line-is-there-once", f.read_bytes() == b"a\nb\n", f.read_bytes())
    came_out, _ = answered([errno.EAGAIN], lambda: hold(TMP / "log.jsonl.lock", 2))
    ok("F5-the-error-names-the-log-not-its-lock-file", str(came_out).startswith(f"{TMP / 'log.jsonl'} is"), came_out)


def hold(path: Path, limit: float | None = None) -> None:
    with fl.locked(path, limit):
        pass


def test_other_errors_are_not_waited_out() -> None:
    f = TMP / "other.log"
    f.write_bytes(b"a\n")
    came_out, took = answered([errno.ENOLCK], lambda: fl.write_line(f, "b\n", limit=2))
    raised = came_out is not None and came_out.errno == errno.ENOLCK
    ok("F6-another-error-comes-out-at-once", raised and took == 0 and f.read_bytes() == b"a\n", (came_out, took))
    said: list[str] = []
    came_out, took = answered([errno.ENOLCK], lambda: fl.write_line(f, "b\n", limit=2, no_lock=said.append))
    ok("F7-no_lock-writes-without-a-wait", (came_out, took, f.read_bytes()) == (None, 0, b"a\nb\n"), (came_out, took))
    ok("F8-and-is-told-once-which-file", len(said) == 1 and "other.log cannot be locked" in said[0], said)
    came_out, _ = answered([errno.EAGAIN], lambda: fl.write_line(f, "c\n", limit=2, no_lock=said.append))
    ok("F9-a-held-lock-is-an-error-for-it-too", isinstance(came_out, TimeoutError) and len(said) == 1, (came_out, said))
    try:
        with fl.locked(f, no_lock=said.append):
            raise OSError(errno.ENOSPC, "from the work inside")
    except OSError as e:
        came_out = e
    ok("F10-an-error-of-the-work-inside-comes-out", came_out.errno == errno.ENOSPC and len(said) == 1, (came_out, said))


def test_run_line() -> None:
    """A run log waits once and gives up the line; that log is not waited for again. Without locks it writes at once."""
    f, fl._given_up = TMP / "run.log", set()
    wrote: list[bool] = []

    def line() -> None:
        wrote.append(fl.write_run_line(f, "a\n"))

    first, second = answered([errno.EAGAIN], line)[1], answered([errno.EAGAIN], line)[1]
    ok("F17-a-run-log-waits-once", (wrote, f.read_bytes()) == ([False] * 2, b"") and 2 <= first < 2.1, (wrote, first))
    ok("F18-and-not-again-for-that-log", second == 0, second)
    came_out, took = answered([errno.ENOLCK], line)
    ok("F19-without-locks-it-writes-at-once", (came_out, took, f.read_bytes()) == (None, 0, b"a\n"), (came_out, took))
    fl.write_run_line(f, lambda fd: fl.rewrite_open(fd, fl.read_open(fd) * 2) or "b\n")
    ok("F20-the-line-is-made-from-the-locked-file", f.read_bytes() == b"a\na\nb\n", f.read_bytes())


def test_a_real_lock() -> None:
    """The system's own lock: a second opening waits with a limit and without one, and gets it after the first."""
    f = TMP / "real.lock"
    order: list[str] = []

    def second() -> None:
        hold(f)
        order.append("second")

    with fl.locked(f):
        try:
            hold(f, 0.05)
        except TimeoutError:
            order.append("gave up")
        t = threading.Thread(target=second)
        t.start()
        t.join(0.2)
        order.append("first")
    t.join(60)
    ok("F11-the-lock-is-given-to-one-at-a-time", order == ["gave up", "first", "second"], order)
    ok("F12-the-lock-file-stays", f.is_file() and f.read_bytes() == b"")


def test_last_line() -> None:
    cases = {"lf": (b"a\nb", b"a\nb\nc\n"), "crlf": (b"a\r\nb", b"a\r\nb\r\nc\n"), "whole": (b"a\r\n", b"a\r\nc\n")}
    cases |= {"empty": (b"", b"c\n"), "one-line": (b"a", b"a\nc\n")}
    for name, (before, after) in cases.items():
        for writer in (fl.write_line, fl.append_line):
            f = TMP / f"{name}-{writer.__name__}"
            f.write_bytes(before)
            writer(f, "c\n")
            ok(f"F13-{name}-{writer.__name__}", f.read_bytes() == after, f.read_bytes())


def test_fsync_switch() -> None:
    calls: list[int] = []
    saved, os.fsync = os.fsync, calls.append
    try:
        for writer in (fl.write_line, fl.append_line):
            writer(TMP / "sync.log", "a\n", fsync=False)
        off = len(calls)
        for writer in (fl.write_line, fl.append_line):
            writer(TMP / "sync.log", "a\n")
    finally:
        os.fsync = saved
    ok("F14-fsync-is-on-unless-it-is-switched-off", (off, len(calls)) == (0, 2), (off, len(calls)))


def test_imports() -> None:
    """The ledger does not start without the helper, so the helper needs nothing that an install could lack."""
    names = set()
    for n in ast.walk(ast.parse((HERE / "file_lock.py").read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            names |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names.add((n.module or ".").split(".")[0])
    ok("F15-standard-library-only", names and names <= sys.stdlib_module_names, names - sys.stdlib_module_names)


GUARDED = ("injection-log", "gate-runs", "session-memory", "net-preflight", "last-runs", "session-digests")
# Where a shipped program may append without the helper, or write a whole file although it names a guarded one:
# "file:function" -> (how many calls, why). One call more in such a function, or one less, is an error too.
APPENDS_ALLOWED = {
    "file_lock.py:_open_to_append": (1, "the helper itself"),
    "_vaultlib.py:_refuse_connection": (1, "a list in a suite's own temp folder, no log of the vault"),
}
WHOLE_ALLOWED = {
    "agent_digest.py:save": (1, "run_digest calls it with the lock of the digests held"),
    "agent_digest.py:run_report": (1, "the weekly report, a file of its own"),
    "decision_ledger.py:_rotate": (2, "its callers hold the lock of the injection log"),
    "decision_ledger.py:_migrate_locked": (2, "the ledger's own old rows, no guarded file"),
    "export_release.py:*": (0, "the build writes into a new folder that no other program knows"),
    "run_tests.py:*": (0, "a folder of the test run's own"),
    "team_mode.py:*": (0, "it names last-runs.md for the ignore list and writes settings and .gitignore"),
}
WRITES = {"write_text", "write_bytes", "rename", "renames", "move", "copy", "copy2", "copyfile"}
WRITES |= {"ftruncate", "truncate"}


def open_mode(call: ast.Call) -> str:
    """The mode of an `open`, "" when it has none that can be read. A method such as Path.open has no file argument."""
    f = call.func
    at = 1 if ast.unparse(f) in ("open", "io.open", "builtins.open", "codecs.open", "os.fdopen") else 0
    given = [k.value for k in call.keywords if k.arg == "mode"] + call.args[at : at + 1]
    mode = given[0].value if given and isinstance(given[0], ast.Constant) else ""
    return mode if isinstance(mode, str) and set(mode) <= set("rwxabt+U") else ""


def kind_of(node: ast.AST) -> str:
    """What a piece of code does to a file: "append", "whole" or nothing."""
    if isinstance(node, ast.Attribute) and node.attr == "O_APPEND":
        return "append"
    if not isinstance(node, ast.Call):
        return ""
    name = getattr(node.func, "attr", getattr(node.func, "id", ""))
    if name in ("open", "fdopen"):
        mode = open_mode(node)
        return "append" if "a" in mode else "whole" if set(mode) & set("wx+") and name == "open" else ""
    is_move = name == "replace" and (len(node.args) == 1 or ast.unparse(node.func) == "os.replace")
    return "whole" if name in WRITES or is_move else ""


def writes_of(source: str) -> dict[tuple[str, str], int]:
    """How often each function appends, or writes a whole file outside a lock: (kind, function) -> calls."""
    found: dict[tuple[str, str], int] = {}

    def walk(node: ast.AST, function: str, in_lock: bool) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if isinstance(node, ast.With):
            in_lock = in_lock or any(x in ast.unparse(i) for i in node.items for x in ("locked(", "exclusive("))
        kind = kind_of(node)
        if kind == "append" or (kind == "whole" and not in_lock):
            found[kind, function] = found.get((kind, function), 0) + 1
        for child in ast.iter_child_nodes(node):
            walk(child, function, in_lock)

    walk(ast.parse(source), "", False)
    return found


def not_allowed(name: str, source: str) -> list[str]:
    """What this file writes past the lock and past the two lists."""
    named = any(g in source for g in GUARDED)
    out = []
    for (kind, function), n in writes_of(source).items():
        allowed = APPENDS_ALLOWED if kind == "append" else WHOLE_ALLOWED
        if kind == "whole" and (not named or f"{name}:*" in allowed):
            continue
        if n != allowed.get(f"{name}:{function}", (0, ""))[0]:
            out.append(f"{name}:{function}: {n} x {kind}")
    return out


def shipped() -> list[Path]:
    """The programs of a release: what the manifest keeps. A release has no manifest: all but the suites."""
    manifest = HERE.parent / "config" / "export-manifest.yaml"
    files = [p for folder in (HERE, HERE.parent / "scripts") for p in sorted(folder.glob("*.py"))]
    if not manifest.is_file():
        return [p for p in files if not p.stem.endswith(("-tests", "-test"))]
    import yaml

    keep = yaml.safe_load(manifest.read_text(encoding="utf-8"))["keep"]
    names = {n for group in keep["scripts"].values() for n in group} | set(keep["schema"])
    return [p for p in files if p.stem in names]


def test_no_writer_without_the_lock() -> None:
    """Every append of a shipped program goes through the helper, and a program that names a guarded file writes no
    whole file outside a lock. What is allowed all the same stands on a list with its reason."""
    sources = {p.name: p.read_text(encoding="utf-8") for p in shipped()}
    bad = [x for name, text in sources.items() for x in not_allowed(name, text)]
    ok("F21-no-shipped-program-writes-past-the-lock", len(sources) > 60 and not bad, (len(sources), bad))
    rows = {**APPENDS_ALLOWED, **WHOLE_ALLOWED}
    gone = []
    for row in rows:
        name, function = row.split(":")
        if name in sources and function != "*" and function not in {f for _, f in writes_of(sources[name])}:
            gone.append(row)
    ok("F22-each-row-has-a-reason-and-is-needed", all(why for _, why in rows.values()) and not gone, gone)
    tool = sources["gate_log.py"]
    appends = tool + "\n\ndef more(where):\n    with where.open('a') as fh:\n        fh.write('x')\n"
    whole = tool + "\n\ndef more(vault, text):\n    (vault / 'last-runs.md').write_text(text)\n"
    guarded = whole.replace("    (vault", "    with locked(vault):\n        (vault")
    got = [not_allowed("gate_log.py", x) for x in (appends, whole, guarded)]
    want = [["gate_log.py:more: 1 x append"], ["gate_log.py:more: 1 x whole"], []]
    ok("F23-a-copy-with-an-append-or-a-whole-write-is-found", got == want, got)
    move = "        os.replace(tmp, path)\n"
    once_more = sources["agent_digest.py"].replace(move, move * 2)
    got = not_allowed("agent_digest.py", once_more)
    ok("F24-one-more-call-in-a-listed-function-is-found", got == ["agent_digest.py:save: 2 x whole"], got)


def test_who_may_import_it() -> None:
    """ADR-006: a script may import the schema modules that are named, and no other one."""
    sys.path.insert(0, str(HERE.parent / "scripts"))
    from _vaultlib import unapproved_imports

    refused = unapproved_imports({"file_lock", "made_up_schema_unit"}, set())
    ok("F16-the-helper-is-named-and-an-unnamed-schema-module-is-refused", refused == ["made_up_schema_unit"], refused)


for _t in (
    test_wait_with_an_end,
    test_other_errors_are_not_waited_out,
    test_run_line,
    test_a_real_lock,
    test_last_line,
    test_fsync_switch,
    test_imports,
    test_no_writer_without_the_lock,
    test_who_may_import_it,
):
    try:
        _t()
    except (AttributeError, TypeError, ValueError, OSError) as _e:  # one failure, and the run goes on
        ok(f"{_t.__name__}-crashed", False, f"{type(_e).__name__}: {_e}")

shutil.rmtree(TMP, ignore_errors=True)
FAILS = [t for t in T if not t[1]]
for name, cond, got in T:
    print(("PASS" if cond else "FAIL") + f" {name}" + (f" [{str(got)[:300]}]" if not cond else ""))
print(f"FILE-LOCK-TESTS {len(T) - len(FAILS)}/{len(T)}")
if FAILS:
    raise SystemExit(1)
