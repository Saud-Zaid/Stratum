#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""windows_calls-tests (SHW-T08): no shipped Python file uses a name that Windows lacks without a guard.

The scan reads the shipped files, from the export plan in the mother vault and from release_manifest.json in a release,
and walks no folder. It knows members of `os` and `signal` that Python's reference marks as Unix only, and six modules.
A use is guarded when Windows never reaches it: an import inside a `try` that catches ImportError, or a branch on
`os.name`, `sys.platform` or `hasattr`, read for the side Windows takes. A guard the scan cannot follow is named in
FOLLOWED_BY_HAND with its reason.

It also reports a path glued to `file://`: on Windows its backslashes break the address, and as_uri() writes it right.

The command guard is run too: it reads and prints UTF-8, whatever encoding the system gives the pipe.

It sees no more than that. Other text encodings, mode bits, a file held open, quoting, a script that Windows does not
start, short paths and line ends are other kinds of Windows fault, and it is blind to them.
Usage: AI-Agent/vault-python AI-Agent/scripts/windows_calls-tests.py"""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parents[1]

MODULES = {"fcntl", "pwd", "grp", "resource", "termios", "pty"}
UNIX_ONLY = {
    "os": set(
        """chown chroot confstr confstr_names ctermid fchdir fchmod fchown fork forkpty fpathconf fstatvfs getegid
        geteuid getgid getgrouplist getgroups getloadavg getpgid getpgrp getpriority getresgid getresuid getsid getuid
        initgroups killpg lchmod lchown lockf major makedev minor mkfifo mknod nice openpty pathconf pathconf_names
        posix_fadvise posix_fallocate posix_openpt posix_spawn posix_spawnp pread preadv pwrite pwritev readv
        register_at_fork sched_getaffinity sched_setaffinity sched_yield sendfile setegid seteuid setgid setgroups
        setpgid setpriority setregid setresgid setresuid setreuid setsid setuid statvfs sync sysconf sysconf_names
        tcgetpgrp tcsetpgrp ttyname uname wait wait3 wait4 waitid writev O_ASYNC O_CLOEXEC O_DIRECT O_DIRECTORY O_DSYNC
        O_NOATIME O_NOCTTY O_NOFOLLOW O_NONBLOCK O_RSYNC O_SYNC RTLD_LAZY RTLD_NOW WCONTINUED WNOHANG WUNTRACED
        WCOREDUMP WEXITSTATUS WIFCONTINUED WIFEXITED WIFSIGNALED WIFSTOPPED WSTOPSIG WTERMSIG
        environb getenvb""".split()
    ),
    "signal": set(
        """SIGALRM SIGBUS SIGCHLD SIGCONT SIGHUP SIGIO SIGKILL SIGPIPE SIGPROF SIGQUIT SIGSTOP SIGTSTP SIGTTIN SIGTTOU
        SIGURG SIGUSR1 SIGUSR2 SIGVTALRM SIGWINCH SIG_BLOCK SIG_SETMASK SIG_UNBLOCK ITIMER_PROF ITIMER_REAL
        ITIMER_VIRTUAL alarm getitimer pause pthread_kill pthread_sigmask setitimer siginterrupt sigpending
        sigtimedwait sigwait sigwaitinfo""".split()
    ),
}
# (file, name): why Windows never reaches it, where the scan cannot tell
FOLLOWED_BY_HAND = {
    ("AI-Agent/schema/ledger-tests.py", "os.pread"): "takes os.pread away and puts it back only when getattr found it",
    **{
        ("AI-Agent/scripts/privacy_local-tests.py", name): "only in wait_at_the_door, called under hasattr(os, 'fork')"
        for name in ("os.fork", "os.WNOHANG", "os.wait")
    },
    ("AI-Agent/scripts/privacy_local-tests.py", "os.environb"): "only in answer, which only wait_at_the_door calls",
}
R: list[tuple[str, bool, object]] = []


class Use(NamedTuple):
    """One use of a watched module's name in a file."""

    line: int
    name: str
    guarded: bool


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def aliases(tree: ast.AST) -> dict[str, str]:
    """What each imported name of the file stands for: `_os` is os, `kill` is os.kill."""
    known = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            known.update({a.asname or a.name: a.name for a in node.names if a.name in ("os", "signal", "sys")})
        elif isinstance(node, ast.ImportFrom) and node.module in UNIX_ONLY:
            known.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names})
    return known


def full_name(node: ast.AST, known: dict[str, str]) -> str:
    """`os.pread` for os.pread, _os.pread and a pread imported from os; "" for anything else."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{known.get(node.value.id, node.value.id)}.{node.attr}"
    return known.get(node.id, node.id) if isinstance(node, ast.Name) else ""


def _compare(node: ast.Compare, known: dict[str, str]) -> bool | None:
    """The value on Windows of `os.name == "nt"`, `sys.platform != "win32"` and their like."""
    here = {"os.name": "nt", "sys.platform": "win32"}.get(full_name(node.left, known))
    if here is None or len(node.ops) != 1 or not isinstance(node.ops[0], ast.Eq | ast.NotEq | ast.In | ast.NotIn):
        return None
    try:
        other = ast.literal_eval(node.comparators[0])
    except ValueError:
        return None
    same = here in other if isinstance(node.ops[0], ast.In | ast.NotIn) else here == other
    return same if isinstance(node.ops[0], ast.Eq | ast.In) else not same


def _call(node: ast.Call, known: dict[str, str]) -> bool | None:
    """The value on Windows of `hasattr(os, "pread")` and `sys.platform.startswith("win")`."""
    if isinstance(node.func, ast.Name) and node.func.id == "hasattr" and len(node.args) == 2:
        module, name = full_name(node.args[0], known), node.args[1]
        return False if isinstance(name, ast.Constant) and name.value in UNIX_ONLY.get(module, ()) else None
    if isinstance(node.func, ast.Attribute) and node.func.attr == "startswith" and node.args:
        start = node.args[0]
        if full_name(node.func.value, known) == "sys.platform" and isinstance(start, ast.Constant):
            return "win32".startswith(start.value)
    return None


def on_windows(node: ast.AST | None, known: dict[str, str], flags: dict[str, bool]) -> bool | None:
    """The value of a test on Windows; None when the scan cannot tell. `flags` holds the file's own constants."""
    if isinstance(node, ast.Name):
        return flags.get(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value = on_windows(node.operand, known, flags)
        return None if value is None else not value
    if isinstance(node, ast.BoolOp):
        values = [on_windows(v, known, flags) for v in node.values]
        settles = isinstance(node.op, ast.Or)
        return settles if settles in values else None if None in values else not settles
    if isinstance(node, ast.Compare):
        return _compare(node, known)
    return _call(node, known) if isinstance(node, ast.Call) else None


def _leaves(body: list[ast.stmt]) -> bool:
    """True when a block ends the function, the loop's turn or the program."""
    last = body[-1]
    if isinstance(last, ast.Return | ast.Raise | ast.Continue | ast.Break):
        return True
    return isinstance(last, ast.Expr) and isinstance(last.value, ast.Call) and "exit" in ast.unparse(last.value.func)


def _catches_import_error(node: ast.Try) -> bool:
    """True when a missing module does not get out of this `try`."""
    caught = " ".join(ast.unparse(h.type) if h.type else "ImportError" for h in node.handlers)
    return any(name in caught for name in ("ImportError", "ModuleNotFoundError", "Exception"))


class Scan:
    """One file's uses, each with whether Windows can reach it."""

    def __init__(self, source: str) -> None:
        self.tree = ast.parse(source)
        self.known = aliases(self.tree)
        self.flags: dict[str, bool] = {}
        for node in self.tree.body:
            value = on_windows(node.value, self.known, {}) if isinstance(node, ast.Assign) else None
            if value is not None:
                self.flags.update({t.id: value for t in node.targets if isinstance(t, ast.Name)})

    def uses(self) -> Iterator[Use]:
        """Every use of a watched module's name in the file."""
        yield from self._block(self.tree.body, False, False)

    def _block(self, body: list[ast.stmt], safe: bool, tried: bool) -> Iterator[Use]:
        for statement in body:
            yield from self._visit(statement, safe, tried)
            if isinstance(statement, ast.If) and _leaves(statement.body):
                safe = safe or on_windows(statement.test, self.known, self.flags) is True

    def _visit(self, node: ast.AST, safe: bool, tried: bool) -> Iterator[Use]:
        yield from self._own(node, safe, tried)
        if isinstance(node, ast.If | ast.IfExp):
            value = on_windows(node.test, self.known, self.flags)
            yield from self._visit(node.test, safe, tried)
            yield from self._part(node.body, safe or value is False, tried)
            yield from self._part(node.orelse, safe or value is True, tried)
        elif isinstance(node, ast.BoolOp):
            settles = isinstance(node.op, ast.Or)
            for value in node.values:
                yield from self._visit(value, safe, tried)
                safe = safe or on_windows(value, self.known, self.flags) is settles
        elif isinstance(node, ast.Try):
            yield from self._block(node.body, safe, tried or _catches_import_error(node))
            for part in (*node.handlers, *node.orelse, *node.finalbody):
                yield from self._visit(part, safe, tried)
        else:
            for _, value in ast.iter_fields(node):
                yield from self._part(value, safe, tried)

    def _part(self, value: object, safe: bool, tried: bool) -> Iterator[Use]:
        """A node, a block of statements, or a list of other nodes."""
        if isinstance(value, ast.AST):
            yield from self._visit(value, safe, tried)
        elif isinstance(value, list) and value and isinstance(value[0], ast.stmt):
            yield from self._block(value, safe, tried)
        elif isinstance(value, list):
            for item in value:
                yield from self._part(item, safe, tried)

    def _own(self, node: ast.AST, safe: bool, tried: bool) -> Iterator[Use]:
        """What this one node uses, its children left out."""
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                if name.split(".")[0] in MODULES:
                    yield Use(node.lineno, f"import {name}", safe or tried)
        elif isinstance(node, ast.Attribute | ast.Name):
            name = full_name(node, self.known)
            if name.split(".")[0] in UNIX_ONLY and name.count(".") == 1:
                yield Use(node.lineno, name, safe)


def missing(name: str) -> bool:
    """True when Windows lacks the name."""
    module, _, member = name.partition(".")
    return name.startswith("import ") or member in UNIX_ONLY.get(module, ())


def shipped() -> dict[str, Path]:
    """The Python files of the release: its manifest's, or the export plan's in the mother vault."""
    manifest = ROOT / "release_manifest.json"
    if manifest.is_file():
        files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
        return {f: ROOT / f for f in files if f.endswith(".py") and (ROOT / f).is_file()}
    import export_release

    plan = export_release.build_plan(ROOT)["files"]
    chosen = {f: v[0] for f, v in plan.items() if v[0] != "drop" and f.endswith(".py")}
    return {f: export_release.source_of(ROOT, f, action) for f, action in chosen.items()}


def findings(files: dict[str, Path], by_hand: dict) -> tuple[list[str], list[str]]:
    """(uses that Windows would reach, entries of `by_hand` that match nothing)."""
    bad, matched = [], set()
    for rel, path in files.items():
        for use in Scan(path.read_text(encoding="utf-8")).uses():
            if use.guarded or not missing(use.name):
                continue
            if (rel, use.name) in by_hand:
                matched.add((rel, use.name))
            else:
                bad.append(f"{rel}:{use.line} {use.name}")
    return bad, [f"{rel} {name}" for rel, name in by_hand if (rel, name) not in matched]


def unguarded(source: str) -> list[tuple[int, str]]:
    return [(u.line, u.name) for u in Scan(source).uses() if missing(u.name) and not u.guarded]


def glued(source: str) -> list[int]:
    """The lines where a value follows `file://` directly, in an f-string or by `+`."""
    pairs = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.JoinedStr):
            pairs += [(a, b) for a, b in pairwise(node.values) if isinstance(b, ast.FormattedValue)]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            pairs.append((node.left, node.right))
    return [a.lineno for a, _ in pairs if isinstance(a, ast.Constant) and str(a.value).endswith("file://")]


def test_the_addresses(files: dict[str, Path]) -> None:
    wrong = ('x = f"[url file://{p}/public]"\n', 'x = "file://" + p\n')
    right = ('x = f"[url {p.as_uri()}]"\n', 'x = "file:///etc/passwd"\n', 'x = f"see file:// and {p}"\n')
    ok("T12-a-path-glued-to-file-is-reported", [glued(w) for w in wrong] == [[1], [1]], wrong)
    ok("T13-as-uri-and-a-plain-address-are-not", not [r for r in right if glued(r)], right)
    bad = [f"{rel}:{line}" for rel, path in files.items() for line in glued(path.read_text(encoding="utf-8"))]
    ok("T14-no-shipped-file-glues-a-path-to-file", files and not bad, bad)


def test_the_scan() -> None:
    ok("T01-a-bare-call-is-reported-with-its-line", unguarded("import os\n\nos.pread(1, 2, 3)\n") == [(3, "os.pread")])
    ok("T02-under-hasattr-it-is-not", not unguarded('import os\nif hasattr(os, "pread"):\n    os.pread(1, 2, 3)\n'))
    ok(
        "T03-an-import-inside-try-is-not-and-a-bare-one-is",
        not unguarded("try:\n    import fcntl\nexcept ImportError:\n    fcntl = None\n")
        and unguarded("import fcntl\n") == [(1, "import fcntl")]
        and unguarded("try:\n    import fcntl\nfinally:\n    pass\n") == [(2, "import fcntl")],
    )
    guards = (
        'import os\nif os.name == "nt":\n    pass\nelse:\n    os.killpg(1, 9)\n',
        'import os\ndef f():\n    if os.name == "nt":\n        return\n    os.killpg(1, 9)\n',
        'import os, sys\nx = os.getuid() if sys.platform != "win32" else 0\n',
        'import os\nWINDOWS = os.name == "nt"\nif not WINDOWS:\n    os.getuid()\n',
        'import os\nx = hasattr(os, "geteuid") and os.geteuid() == 0\n',
        'import os, sys\nif sys.platform.startswith("win"):\n    sys.exit(77)\nos.getuid()\n',
    )
    ok("T04-every-form-of-guard-is-followed", not [g for g in guards if unguarded(g)], [unguarded(g) for g in guards])
    wrong = (
        'import os\nif os.name == "nt":\n    os.killpg(1, 9)\n',
        'import os\nif hasattr(os, "pread"):\n    pass\nos.pread(1, 2, 3)\n',
        "import os as _o\n_o.getuid()\n",
        "from os import getuid as who\nwho()\n",
        'import os\nif os.name == "nt":\n    print("windows")\nos.getuid()\n',
    )
    ok("T05-the-wrong-side-and-an-alias-are-reported", all(len(unguarded(w)) == 1 for w in wrong), wrong)


def test_the_list(tmp: Path) -> None:
    bare = {"a.py": tmp / "a.py"}
    bare["a.py"].write_text("import os\nos.pread(1, 2, 3)\n", encoding="utf-8")
    ok("T06-the-report-names-path-and-line", findings(bare, {})[0] == ["a.py:2 os.pread"], findings(bare, {}))
    ok("T07-an-entry-of-the-list-lets-its-use-pass", findings(bare, {("a.py", "os.pread"): "why"}) == ([], []))
    stale = findings(bare, {("a.py", "os.pread"): "why", ("gone.py", "os.fork"): "why"})
    ok("T08-an-entry-that-matches-nothing-is-reported", stale == ([], ["gone.py os.fork"]), stale)


def test_the_release(files: dict[str, Path]) -> None:
    bad, stale = findings(files, FOLLOWED_BY_HAND)
    ok("T09-no-shipped-file-uses-a-name-that-windows-lacks", files and not bad, bad)
    ok("T10-every-entry-of-the-list-still-matches", not stale, stale)
    if os.name != "nt":
        return
    absent = []
    for rel, path in files.items():
        for use in Scan(path.read_text(encoding="utf-8")).uses():
            module, _, member = use.name.partition(".")
            listed = missing(use.name) or (rel, use.name) in FOLLOWED_BY_HAND
            if not (use.guarded or listed or hasattr({"os": os, "signal": signal}[module], member)):
                absent.append(f"{rel}:{use.line} {use.name}")
    ok("T11-on-windows-every-name-of-os-and-signal-that-is-not-listed-is-there", not absent, absent)


def pipe_env(encoding: str, **more: str) -> dict[str, str]:
    """A whole environment for a run whose pipes have this encoding. Windows starts no Python without SYSTEMROOT."""
    kept = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    pipes = {"PYTHONUTF8": "1"} if encoding == "utf-8" else {"PYTHONUTF8": "0", "PYTHONIOENCODING": encoding}
    return kept | pipes | {"PYTHONDONTWRITEBYTECODE": "1"} | more


def test_the_guard(tmp: Path) -> None:
    """Only exit 2 refuses a command: a guard that stops on a name, when it reads it or prints it, refuses nothing."""
    arabic = "".join(chr(c) for c in (0x645, 0x644, 0x641))  # no Arabic text stands in a shipped source
    home, other, named = tmp / "home", tmp / "other", tmp / arabic
    for repo in (home, other, named):
        (repo / ".git").mkdir(parents=True)

    def guard(encoding: str, mode: str, *args: str, given: bytes = b"") -> tuple[int, str]:
        r = subprocess.run(
            [sys.executable, str(HERE / "repo_guard.py"), *args],
            input=given,
            env=pipe_env(encoding, STRATUM_REPO_GUARD=mode, STRATUM_HOME_REPO=str(home)),
            cwd=home,
            capture_output=True,
            check=False,
        )
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")

    def event(folder: Path, name: str) -> bytes:
        command = f'git -C "{folder.as_posix()}" add "{name}.md"'
        text = json.dumps(
            {"tool_name": "Bash", "cwd": str(home), "tool_input": {"command": command}}, ensure_ascii=False
        )
        return text.encode("utf-8", "surrogateescape")

    def refused(name: str, got: tuple[int, str], code: int = 2, word: str = "other-repo") -> None:
        ok(
            f"T15-the-guard-{name}",
            got[0] == code and "other-repo" in got[1] and word in got[1],
            (got[0], got[1][-300:]),
        )

    for encoding in ("cp1252", "utf-8"):
        for word, name in (("english", "mend"), ("arabic", arabic)):
            given = event(other, name)
            refused(f"refuses-with-an-{word}-name-and-{encoding}-pipes", guard(encoding, "block", "hook", given=given))
        given = b"\xef\xbb\xbf" + event(other, "mend")
        refused(f"refuses-with-a-utf8-mark-first-and-{encoding}-pipes", guard(encoding, "block", "hook", given=given))
    for way, call in (
        ("argv", ("-C", named.as_posix(), "add", "a.md")),
        ("check", (f'git -C "{named.as_posix()}" add a.md',)),
    ):
        for mode, code in (("block", 2), ("warn", 0)):
            got = guard("cp1252", mode, way, "--", *call)
            refused(f"{way}-in-{mode}-mode-ends-with-{code}-and-prints-an-arabic-folder", got, code, arabic)
    if not sys.platform.startswith("linux"):
        print("LINUX-ONLY a folder whose name has a byte that is no UTF-8: macOS and Windows make no such folder")
        return
    odd = tmp / os.fsdecode(b"caf\xe9")
    (odd / ".git").mkdir(parents=True)
    got = guard("utf-8", "block", "hook", given=event(odd, "mend"))
    refused("refuses-with-a-byte-that-is-no-utf8-in-the-folders-name", got)


def main() -> int:
    import tempfile

    test_the_scan()
    with tempfile.TemporaryDirectory() as folder:
        test_the_list(Path(folder))
        test_the_guard(Path(folder))
    files = shipped()
    test_the_release(files)
    test_the_addresses(files)
    failed = [r for r in R if not r[1]]
    for name, passed, got in R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
    for (rel, name), why in FOLLOWED_BY_HAND.items():
        print(f"BY-HAND {rel} {name}: {why}")
    print(f"WINDOWS-CALLS-TESTS {len(R) - len(failed)}/{len(R)} ({len(files)} shipped files)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
