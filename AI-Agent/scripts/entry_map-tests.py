#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""entry_map-tests -- the entry map prints what it printed before the one-scandir walk, and opens each folder once
(SSR-T02 tests E1 to E12). Planted trees in temp folders; every expected text is written out, none computed from a walk.
No time limit: the count of opened folders stands in for speed. Usage: entry_map-tests [script under test]"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "entry_map.py"
TOP = Path(tempfile.mkdtemp(prefix="entrymap-")).resolve()
POSIX_USER = os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0
R: list = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def tree(
    name: str, files: Iterable[str] = (), ignore: Iterable[str] = (), links: Iterable[tuple[str, str]] = ()
) -> Path:
    root = TOP / name
    root.mkdir()
    if ignore:
        (root / ".gitignore").write_text("\n".join(ignore) + "\n", encoding="utf-8")
    for f in files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text("", encoding="utf-8")
    for link, target in links:
        (root / link).parent.mkdir(parents=True, exist_ok=True)
        # Windows reads a relative link target only with its own separator
        os.symlink(target.replace("/", os.sep), root / link)
    return root


def run(*args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
    e = {**os.environ, "PYTHONUTF8": "1", "COLUMNS": "200", **env}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, cwd=cwd or TOP, env=e, check=False)


def untimed(text: str) -> str:
    return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "TIME", text)


def text_of(proc: subprocess.CompletedProcess) -> str:
    return untimed(proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n"))


def shown(root: Path) -> str:
    return text_of(run(str(root)))


def expected(total: int, *lines: str) -> str:
    body = [f"# Entry Map -- {total} files -- read-only -- TIME", *lines]
    return "\n".join(body) + f"\n---\nlines={len(body)} files={total} caps: depth=3 lines<=200\n"


def inside(root: Path) -> tuple[str, list[str]]:
    """The map made in this process, and every folder it opened."""
    spec = importlib.util.spec_from_file_location("entry_map_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    opened: list[str] = []
    real = {"scandir": os.scandir, "listdir": os.listdir}

    def counting(kind: str) -> Callable[..., object]:
        def call(path: str = ".") -> object:
            opened.append(os.path.realpath(os.fspath(path)))
            return real[kind](path)

        return call

    argv, buf = sys.argv, io.StringIO()
    os.scandir, os.listdir = counting("scandir"), counting("listdir")
    sys.argv = ["entry_map", str(root)]
    try:
        with contextlib.redirect_stdout(buf):
            mod.main()
    finally:
        os.scandir, os.listdir, sys.argv = real["scandir"], real["listdir"], argv
    return untimed(buf.getvalue()), opened


def e1() -> None:
    root = tree("e1", ["00-Inbox/a.md", "AI-Agent/s.py", "b/note.md", "z.md", "P/.stratum-project", "P/x", ".hidden/h"])
    lines = ("z.md", "AI-Agent/", "  s.py", "00-Inbox/", "  a.md", "b/", "  note.md", "P/ (project repository)")
    want = expected(4, *lines)
    got = shown(root)
    ok("E1-map-of-a-planted-tree", got == want, got)


def e2() -> None:
    cases = (
        ("bare", ["foo"], ["x/foo/1", "x/k"], 3),
        ("tmp", ["*.tmp"], ["z.tmp/in.md", "k"], 3),
        ("part", ["a/b"], ["a/b/1", "a/c"], 2),
        ("slash", ["build/"], ["build/1", "h/build/2"], 1),
    )
    got = {}
    for name, pats, files, _n in cases:
        first = shown(tree(f"e2{name}", files, pats)).splitlines()[:1]
        m = re.search(r"-- (\d+) files", first[0] if first else "")
        got[name] = m and int(m[1])
    ok("E2-only-what-every-path-below-inherits-is-pruned", got == {c[0]: c[3] for c in cases}, got)


def e3() -> None:
    files = [f"a/b/c/{i}.log" for i in range(16)] + ["a/b/c/keep", "a/b/c/.git/x", "a/b/c/node_modules/y"]
    got = shown(tree("e3", files, ["*.log"]))
    ok("E3-a-collapsed-folder-counts-ignored-files-too", "\n    c/ (19 files)\n" in got, got)


def e4() -> None:
    try:
        root = tree(
            "e4",
            [f"real/f{i:02}" for i in range(16)] + [f"u/v/c/k{i:02}" for i in range(16)],
            links=[
                ("lnk", "real"),
                ("u/v/deep", "../../real"),
                ("u/v/c/inner", "../../../real"),
                ("dead", "nowhere"),
                ("loop", "loop"),
            ],
        )
    except OSError:
        return ok("E4-links", True, "no links on this disk")
    listed = [f"  f{i:02}" for i in range(16)]
    folded = ("u/", "  v/", "    c/ (16 files)", "    deep/ (16 files)")
    want = expected(34, "dead", "loop", "lnk/", *listed, "real/", *listed, *folded)
    got = shown(root)
    ok("E4-a-linked-folder-is-walked-and-left-out-of-the-total", got == want, got)


def e5() -> None:
    root = tree("e5", ["a.pyc", "k"], ["*.PYC"])
    real = os.path.normcase
    os.path.normcase = lambda s: os.fspath(s).lower()
    try:
        got, _ = inside(root)
    finally:
        os.path.normcase = real
    ok("E5-patterns-fold-case-through-normcase", got == expected(2, ".gitignore", "k"), got)


def e6() -> None:
    root = tree("e6", ["a/b/c/d/e.md", "x/y.md", ".claude/worktrees/w1/n.md", ".claude/worktrees/w1/deep/n.md"])
    _got, opened = inside(root)
    twice = sorted({p for p in opened if opened.count(p) > 1})
    wt = [p for p in opened if "worktrees" in Path(p).parts]
    ok("E6-each-folder-opened-once-and-none-in-a-worktree", opened and not twice and not wt, (twice, wt))


def e7() -> None:
    usage = "usage: entry_map [-h] [root] [max_depth]"
    h = run("--help")
    out = h.stdout.decode("utf-8")
    ok(
        "E7-help",
        h.returncode == 0
        and out.startswith(usage)
        and "Usage: python entry_map.py [root] [max_depth]" in out
        and "directory to map (default: current)" in out
        and "accepted for compatibility and ignored: the caps are fixed by D6" in out,
        out,
    )
    for name, args, bad in (("wrong-option", ["--nope"], "--nope"), ("three-arguments", ["a", "b", "c"], "c")):
        p = run(*args)
        err = p.stderr.decode("utf-8").replace("\r\n", "\n")
        said = f"{usage}\nentry_map: error: unrecognized arguments: {bad}\n"
        ok(f"E7-{name}", p.returncode == 2 and p.stdout == b"" and err == said, err)
    root = tree("e7", ["k"])
    p = run(cwd=root)
    ok("E7-no-argument-maps-the-current-folder", p.returncode == 0 and text_of(p) == expected(1, "k"), text_of(p))


def e8() -> None:
    for name, files in (
        ("lines", [f"d{i:03}/f{j}" for i in range(90) for j in range(4)]),
        ("bytes", [f"long-name-{i:03}-" + "x" * 90 for i in range(150)]),
    ):
        got = run(str(tree(f"e8{name}", files))).stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n")
        lines = got.split("\n")
        ok(
            f"E8-{name}-cap-keeps-the-footer",
            len(lines) <= 201
            and len(got.encode("utf-8")) <= 8192
            and lines[-2] == "---"
            and lines[-1].startswith("lines=")
            and lines[-1].endswith("caps: depth=3 lines<=200"),
            lines[-3:],
        )


def e9() -> None:
    root = tree(
        "e9",
        [
            "keep.md",
            "secrets.json",
            "notes/ok.md",
            "a/ok.json",
            "x/y/open.txt",
            "conf/app.json",
            "tool/run.py",
            "me-private/other.txt",
            "notes/Untitled 1.md",
            "a/data-1.json",
            "a/b/data-2.json",
            "x/y/secret-token",
            "conf/secrets.json",
            "tool/cache",
            "me-private/notes.txt",
        ],
        ["Untitled*.md", "data-*.json", "secret-*", "*/secrets.json", "*/cache", "*-private/notes.txt"],
    )
    want = expected(
        9,
        ".gitignore",
        "keep.md",
        "secrets.json",
        "a/",
        "  ok.json",
        "  b/",
        "conf/",
        "  app.json",
        "me-private/",
        "  other.txt",
        "notes/",
        "  ok.md",
        "tool/",
        "  run.py",
        "x/",
        "  y/",
        "    open.txt",
    )
    got = shown(root)
    ok("E9-star-patterns-in-sub-folders", got == want, got)
    real = os.path.normcase
    os.path.normcase = lambda s: os.fspath(s).lower().replace("/", "\\")
    try:
        got, _ = inside(root)
    finally:
        os.path.normcase = real
    ok("E9-the-same-under-a-Windows-normcase", got == want, got)


def e10() -> None:
    if not POSIX_USER:
        return ok("E10-closed-folders", True, "not run as root or on Windows")
    shallow, deep = ("a/shut/1", "a/shut"), ("a/b/c/d/e/shut/1", "a/b/c/d/e/shut")
    for mode, (f, shut), name in (
        (0o000, shallow, "000"),
        (0o444, shallow, "444"),
        (0o311, shallow, "311"),
        (0o000, deep, "deep000"),
        (0o444, deep, "deep444"),
    ):
        root = tree(f"e10-{name}", [f, "b/2"])
        os.chmod(root / shut, mode)
        try:
            p = run(str(root))
        finally:
            os.chmod(root / shut, 0o755)
        got, err = text_of(p), p.stderr.decode("utf-8", "replace")
        if name in ("000", "444") and sys.version_info >= (3, 14):  # Path.is_file stopped raising in 3.14
            closed = expected(1, "a/", "  shut/", "b/", "  2")
            want = closed if name == "000" else expected(2, "a/", "  shut/", "    1", "b/", "  2")
            ok(f"E10-mode-{name}-is-listed", p.returncode == 0 and got == want, got or err[-200:])
        elif name in ("000", "444"):
            ok(f"E10-mode-{name}-raises", p.returncode == 1 and "PermissionError" in err, (p.returncode, err[-200:]))
        elif name == "311":
            alone = expected(1, "a/", "  shut/", "b/", "  2")
            ok("E10-mode-311-names-the-folder-alone", p.returncode == 0 and got == alone, got)
        else:
            want = 1 if name == "deep000" else 2
            ok(f"E10-mode-{name}-total", p.returncode == 0 and f"-- {want} files" in got, got or err[-200:])


def e11() -> None:
    word = "".join(map(chr, (0x645, 0x644, 0x641)))  # a name cp1252 cannot hold
    root = tree("e11", [f"{word}.md"])
    p = run(str(root), PYTHONUTF8="0", PYTHONIOENCODING="cp1252")
    ok(
        "E11-an-Arabic-name-comes-out-as-UTF-8",
        p.returncode == 0 and f"{word}.md".encode("utf-8") in p.stdout,
        (p.returncode, p.stderr.decode("utf-8", "replace")[-200:]),
    )


def e12() -> None:
    try:
        root = tree("e12", [f"R/r{i}/k" for i in range(8)], links=[(f"R/R{i}", f"r{i}") for i in range(8)])
    except OSError:
        return ok("E12-case-twins", True, "no links, or a disk that folds case")
    lines = ["R/"]
    for n in sorted(os.listdir(root / "R"), key=str.lower):
        lines += [f"  {n}/", "    k"]
    got = shown(root)
    ok("E12-names-that-differ-in-case-keep-disk-order", got == expected(8, *lines), got)


# what a broken script under test can raise: such a case fails by name and the others still run
CRASHES = (ArithmeticError, AssertionError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError)
try:
    for case in (e1, e2, e3, e4, e5, e6, e7, e8, e9, e10, e11, e12):
        try:
            case()
        except CRASHES as exc:
            ok(f"{case.__name__.upper()}-crashed", False, repr(exc))
finally:
    shutil.rmtree(TOP, ignore_errors=True)

P = sum(1 for _, c, _ in R if c)
print(f"ENTRY_MAP-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(0 if P == len(R) else 1)
