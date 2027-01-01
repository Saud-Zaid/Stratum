#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""privacy_local-tests (SHW-T05): a note marked `privacy: local` never reaches a commit or a push, and the rest does.

Every case is a temporary repository with the real member hooks, the other hook steps as stubs, and a bare repository as
the remote. Nothing outside the temporary folder is read or written. The number in a case's name is the condition of the
plan it stands for. Each case works in its own copy of a prepared vault and changes nothing in this process, so they run
four at a time; the lines come out in the order of the cases.
Usage: privacy_local-tests [word] [--part m/M] [--names]
       only the cases whose name holds the word; one of M shares of them; their names, without a run"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import random
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

scrub_git_env()
os.environ.pop("VAULT", None)
os.environ.pop("OBSIDIAN_GIT", None)  # the plugin's backup sets it, and the hook that runs this suite hands it on
import privacy_local as P  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="pl-tests-")).resolve()


HOOKS = TMP / "release-hooks"
ABSENT, IN_PLACE = P.copy_release_hooks(HERE.parents[1], HOOKS)
ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": str(TMP / "gitconfig"),
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_EDITOR": "true",
    "LC_ALL": "C.UTF-8",
}
(TMP / "gitconfig").write_text(
    "[user]\n\tname = t\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n"
    "[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n[receive]\n\tautoGC = false\n"  # no clean-up after a commit
    '[core]\n\tautocrlf = false\n\tfsync = none\n[pull]\n\trebase = false\n[protocol "file"]\n\tallow = always\n',
    encoding="utf-8",
)
R: list = []
OWN = threading.local()  # the results of the case that this thread runs
CASES: list = []
STUBS = (
    "progress_check",
    "folder_check",
    "team_mode",
    "large_attachments",
    "readme_check",
    "project_repo",
    "git_rules",
    "audit",
    "consumer_suites",
)
TOOL = "AI-Agent/scripts/privacy_local.py"
STUB = "# stub: this step passes\n"
CLIENT_MARK = "# client: the tool runs in a process that is ready"
# What stands for AI-Agent/vault-python: a stub ends without Python, the client starts Python without its libraries, and
# any other file, such as one that a case writes itself, runs as it is.
WRAPPER = f"""#!/bin/sh
IFS= read -r line < "$1"
[ "$line" = "{STUB.strip()}" ] && exit 0
[ "$line" = "{CLIENT_MARK}" ] && exec "{Path(sys.executable).as_posix()}" -I -S "$@"
exec "{Path(sys.executable).as_posix()}" "$@"
"""
# Most of the time of a start goes into the imports of the tool, and the cases start it 2,000 times. Where the system
# can copy a running process, one that has the imports done waits at a socket and copies itself for each start; the copy
# gets the folder, the words, the environment and the three streams of the caller, and runs the tool's own `main`.
# Only on Linux: on GitHub's Mac the suite did not end within 900 seconds with it, and a client waits without a limit.
DOOR = TMP / "door"
CLIENT = f"""{CLIENT_MARK}
import _socket, os, struct, sys
door = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
door.connect({str(DOOR)!r})
words = [os.getcwdb(), b"%d" % (len(sys.argv) - 1), *map(os.fsencode, sys.argv[1:])]
text = b"\\0".join([*words, *(k + b"=" + v for k, v in os.environb.items())])
sent = door.sendmsg([text], [(_socket.SOL_SOCKET, _socket.SCM_RIGHTS, struct.pack("3i", 0, 1, 2))])
door.sendall(text[sent:])
door.shutdown(_socket.SHUT_WR)
sys.exit(int(door.recv(9) or sys.exit("the tool ended without an answer")))
"""
# The file itself in a new Python, as in a member's vault. Some cases always start it so, since the way above does not
# reach the last line of the file, which hands the exit code to the hook. Without that way every start is this one.
FILE = HERE / "privacy_local.py"
START = f"""import runpy, sys
sys.argv[0] = {FILE.as_posix()!r}
runpy.run_path(sys.argv[0], run_name="__main__")
"""
WAY = {
    "text": START,
    "start": [sys.executable, FILE],
}  # what TOOL holds, and a command's start; open_the_door sets both
SECRET = "blood pressure 151 over 94"
WINDOWS = os.name == "nt"


def _U(s: str) -> str:  # noqa: N802
    """ASCII-escaped test data: the shipped sources hold no Arabic literal."""
    return s.encode("ascii").decode("unicode_escape")


def ok(name: str, cond: object, got: object = "") -> None:
    OWN.results.append((name, bool(cond), got))


def case(fn: Callable) -> Callable:
    CASES.append(fn)
    return fn


def note(value: str | None, text: str = SECRET) -> str:
    return f"---\ntype: note\n{f'privacy: {value}' + chr(10) if value is not None else ''}---\n# A note\n{text}\n"


def run(cmd: list, cwd: Path, data: bytes | None = None, **env: str) -> subprocess.CompletedProcess:
    done = subprocess.run(
        [str(c) for c in cmd], cwd=cwd, input=data, capture_output=True, env={**ENV, **env}, check=False
    )
    out, err = (b.decode("utf-8", "surrogateescape") for b in (done.stdout, done.stderr))
    return subprocess.CompletedProcess(cmd, done.returncode, out, err)


class Vault:
    """A clone with the member hooks and the bare repository behind it."""

    def __init__(self, root: Path, bare: Path) -> None:
        self.root, self.bare = root, bare

    def git(self, *args: object, **env: str) -> subprocess.CompletedProcess:
        return run(["git", "-c", "core.quotePath=false", *args], self.root, **env)

    def out(self, *args: object) -> str:
        return self.git(*args).stdout

    def write(self, rel: str, text: str | bytes) -> bytes:
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        f.write_bytes(data)
        return data

    def read(self, rel: str) -> bytes:
        f = self.root / rel
        return f.read_bytes() if f.is_file() else b"<no file>"

    def tool(self, *args: str, data: bytes | None = None, itself: bool = False) -> subprocess.CompletedProcess:
        start = [sys.executable, FILE] if itself else WAY["start"]
        return run([*start, "--root", self.root, *args], self.root, data)

    def save(self, message: str = "backup", *extra: str) -> str:
        """What Obsidian Git does: stage everything, then commit. The output of the commit, with its exit code."""
        self.git("add", "-A")
        r = self.git("commit", "-m", message, *extra)
        return f"rc={r.returncode}\n{r.stdout}{r.stderr}"

    def push(self, *args: str) -> subprocess.CompletedProcess:
        return self.git("push", *(args or ("-u", "origin", "HEAD")))

    def clean(self) -> subprocess.CompletedProcess:
        return self.tool("clean-unpushed", "--yes")

    def files(self, rev: str = "HEAD") -> list:
        return [p for p in self.out("ls-tree", "-r", "-z", "--name-only", rev).split("\0") if p]

    def ever(self, rel: str) -> bool:
        """A commit of any branch holds the path."""
        return bool(self.out("--literal-pathspecs", "log", "--all", "-m", "--format=%H", "--", rel).strip())

    def entries(self) -> list:
        return P.listed(self.root)

    def kept(self, rel: str, before: bytes) -> bool:
        """The plan's «kept»: not in the last commit, the same bytes on disk, and git status is silent."""
        status = self.out("status", "--short", "-z")
        return rel not in self.files() and self.read(rel) == before and rel not in status

    def tip(self, branch: str = "main") -> str:
        return run(["git", "rev-parse", "-q", "--verify", f"refs/heads/{branch}"], self.bare).stdout.strip()

    def in_remote(self, rel: str = "", text: str = SECRET) -> list:
        """Where the remote holds the text, in UTF-8 or UTF-16, or the name of a note; [] is «not in the remote»."""
        found = []
        oids = run(["git", "rev-list", "--objects", "--all"], self.bare).stdout.split("\n")
        data = "".join(f"{o.split(' ')[0]}\n" for o in oids if o).encode()
        held = subprocess.run(
            ["git", "cat-file", "--batch"], cwd=self.bare, input=data, capture_output=True, env=ENV, check=True
        ).stdout
        if text and any(text.encode(code) in held for code in ("utf-8", "utf-16-le", "utf-16-be")):
            found.append("text")
        if rel and rel in run(["git", "log", "--all", "--format=%B"], self.bare).stdout:
            found.append("message")
        names = run(["git", "log", "--all", "-m", "--root", "-z", "--name-only", "--format="], self.bare).stdout
        if rel and rel in [n.strip("\n") for n in names.split("\0")]:
            found.append("path")
        return found


def answer(caller: socket.socket) -> None:
    """One start of the tool, in a process of its own that ends here."""
    code: object = 1
    try:
        text, streams, _flags, _from = socket.recv_fds(caller, 1 << 16, 3)
        while more := caller.recv(1 << 16):
            text += more
        for number, stream in enumerate(streams):
            os.dup2(stream, number)
            os.close(stream)
        sys.stdin = open(0, encoding="utf-8", errors="surrogateescape", closefd=False)
        sys.stdout = open(1, "w", encoding="utf-8", errors="surrogateescape", closefd=False)
        sys.stderr = open(2, "w", 1, encoding="utf-8", errors="backslashreplace", closefd=False)
        folder, count, *rest = text.split(b"\0")
        os.chdir(folder)
        os.environ.clear()
        os.environb.update(pair.split(b"=", 1) for pair in rest[int(count) :])
        sys.argv = [str(HERE / "privacy_local.py"), *map(os.fsdecode, rest[: int(count)])]
        code = P.main()
    except SystemExit as e:
        code = e.code
    finally:
        try:
            if sys.exc_info()[0]:  # any other end: its lines, and exit 1, as Python does
                traceback.print_exc()
            sys.stdout.flush()
            sys.stderr.flush()
            caller.sendall(str(code or 0).encode())
        finally:
            os._exit(0)


def wait_at_the_door() -> Callable:
    """Start the process that is ready, before this one has threads. What comes back ends it."""
    door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    door.bind(str(DOOR))
    door.listen(16)
    here, there = os.pipe()  # the end of this process closes `there`, however it comes
    ready = os.fork()
    if ready:
        door.close()
        os.close(here)
        return lambda: (os.close(there), os.waitpid(ready, 0))
    try:
        os.close(there)
        started = 0
        while door in select.select([door, here], [], [])[0]:
            caller = door.accept()[0]
            if not os.fork():
                answer(caller)
            caller.close()
            started += 1
            while started and os.waitpid(-1, os.WNOHANG)[0]:
                started -= 1
        while started:
            os.wait()
            started -= 1
    finally:
        os._exit(0)


def open_the_door() -> Callable:
    """Use the process that is ready where the system can have one. What comes back ends it."""
    if sys.platform.startswith("linux") and hasattr(os, "fork") and hasattr(socket, "recv_fds"):
        try:
            end = wait_at_the_door()
        except OSError:  # no such sockets on this disk, or the name is too long for one
            return lambda: None
        (TMP / "tool.py").write_text(CLIENT, encoding="utf-8")
        WAY.update(text=CLIENT, start=[sys.executable, "-I", "-S", TMP / "tool.py"])
        return end
    return lambda: None


def make_base() -> None:
    """The two vaults that every case copies, and none writes into: `new` has an empty remote, `pushed` a first push."""
    v = Vault(TMP / "new/v", TMP / "new/r.git")
    for name in STUBS:
        v.write(f"AI-Agent/scripts/{name}.py", STUB)
    v.write(TOOL, WAY["text"])
    v.write("AI-Agent/vault-python", WRAPPER)
    (v.root / "AI-Agent/vault-python").chmod(0o755)
    v.write("Home.md", "# Home\n")
    v.git("init", "-q")
    v.git("add", "-A")
    v.git("commit", "-q", "-m", "base")
    run(["git", "init", "-q", "--bare", v.bare], TMP)
    v.git("remote", "add", "origin", v.bare)
    for samples in (v.root / ".git/hooks", v.bare / "hooks"):  # git's own examples, which no case reads
        shutil.rmtree(samples, ignore_errors=True)
    shutil.copytree(TMP / "new", TMP / "pushed", symlinks=True)
    p = Vault(TMP / "pushed/v", TMP / "pushed/r.git")
    p.git("remote", "set-url", "origin", p.bare)
    p.git("push", "-q", "-u", "origin", "main")
    run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], p.bare)
    for each in (v, p):
        each.git("config", "core.hooksPath", HOOKS.as_posix())


def vault(tag: str, pushed: bool = True) -> Vault:
    """A vault whose first commit is on the remote, or one with an empty remote."""
    top = TMP / tag
    shutil.copytree(TMP / ("pushed" if pushed else "new"), top, symlinks=True)
    v = Vault(top / "v", top / "r.git")
    v.git("remote", "set-url", "origin", v.bare)
    return v


def clone(v: Vault, name: str, hooks: bool = False) -> Vault:
    root = v.root.parent / name
    run(["git", "clone", "-q", v.bare, root], v.root.parent)
    c = Vault(root, v.bare)
    if hooks:
        c.git("config", "core.hooksPath", HOOKS.as_posix())
    return c


def refused_then_clean(name: str, v: Vault, rel: str, text: str = SECRET, push: tuple = ()) -> None:
    """The push is refused and changes nothing; after clean-unpushed it goes through without the note."""
    before = run(["git", "for-each-ref"], v.bare).stdout
    r = v.push(*push)
    said = r.stdout + r.stderr
    same = run(["git", "for-each-ref"], v.bare).stdout == before
    ok(f"{name}-is-refused", r.returncode != 0 and same and "clean-unpushed" in said and rel in said, said)
    c = v.clean()
    r = v.push(*push)
    held = v.in_remote(rel, text)
    ok(f"{name}-is-clean-after", c.returncode == 0 and r.returncode == 0 and not held, (held, c, r))


# ---- the commit step -----------------------------------------------------------------------------------------------
@case
def c01_a_new_local_note() -> None:
    v = vault("c01")
    v.write(TOOL, START)
    data = v.write("00-Inbox/health.md", note("local"))
    v.write("00-Inbox/plan.md", note("private", "plan"))
    said = v.save()
    ok("01-the-note-is-kept", "rc=0" in said and v.kept("00-Inbox/health.md", data), said)
    ok("01-the-ordinary-note-is-in-the-commit", "00-Inbox/plan.md" in v.files(), v.files())
    ok("01-the-output-names-it", "00-Inbox/health.md" in said and "no copy on GitHub" in said, said)
    v.write("a.md", "a\n")
    v.save()
    ok("02-a-second-commit-does-not-hold-it", v.kept("00-Inbox/health.md", data) and "a.md" in v.files())
    for i in range(3):
        v.write("a.md", f"{i}\n")
        v.save()
    ok("02-one-entry-after-three-more", v.entries() == ["00-Inbox/health.md"], v.entries())
    ok("02-no-commit-ever-holds-it", not v.ever("00-Inbox/health.md"))


@case
def c03_a_tracked_note() -> None:
    v = vault("c03")
    v.write("n.md", note("private"))
    v.save()
    data = v.write("n.md", note("local"))
    said = v.save()
    gone = v.out("show", "--name-status", "--format=", "HEAD").split()
    ok("03-the-commit-records-the-removal", gone == ["D", "n.md"] and v.kept("n.md", data), (gone, said))
    ok("03-both-lines", "stay in the history" in said and "next pull" in said, said)


@case
def c04_other_forms_of_commit() -> None:
    v = vault("c04a")
    v.write("n.md", note("private", "old"))
    v.save()
    v.write("n.md", note("local"))
    r = v.git("commit", "-a", "-m", "x")
    ok("04-commit-a", r.returncode == 0 and "n.md" not in v.files(), r)
    v = vault("c04b")
    v.write("n.md", note("local"))
    v.write("o.md", "o\n")
    v.git("add", "-A")
    r = v.git("commit", "-m", "x", "--", "n.md", "o.md")
    ok("04-commit-paths", r.returncode == 0 and not v.ever("n.md") and "o.md" in v.files(), r)
    v.write("p.md", "p\n")
    said = v.save()
    ok("04-the-next-commit-drops-it-with-no-mark", not v.ever("n.md") and "still kept" not in said, said)


@case
def c05_the_only_staged_file() -> None:
    v = vault("c05")
    data = v.write("n.md", note("local"))
    said = v.save()
    ok("05-no-commit-holds-it", "rc=0" in said and not v.ever("n.md") and v.kept("n.md", data), said)


@case
def c06_the_other_values() -> None:
    v = vault("c06")
    v.write(TOOL, START)
    for value in ("private", "personal", "shareable", None):
        v.write(f"{value}.md", note(value, f"text of {value}"))
        said = v.save()
        r = v.push()
        said += r.stdout + r.stderr
        silent = not any(w in said for w in ("privacy", "GitHub", "upload", "warning"))
        held = v.in_remote(f"{value}.md", f"text of {value}")
        ok(f"06-{value}", r.returncode == 0 and silent and "path" in held and "text" in held, (said, held))


@case
def c07_reading_the_value() -> None:
    v = vault("c07")
    plain = note("local")
    local = {
        "quoted": note('"local"'),
        "case": note("Local"),
        "spaces": note("local   "),
        "crlf": plain.replace("\n", "\r\n"),
        "bom": "\ufeff" + plain,
        "list": "---\nprivacy:\n  - local\n---\nx\n",
        "flow-list": note("[private, local]"),
        "bad-byte-body": plain.encode() + b"caf\xe9\n",
        "bad-byte-title": plain.encode().replace(b"type: note", b"title: caf\xe9"),
        "bad-yaml": "---\ntitle: a: b: [\nprivacy: local\n---\nx\n",
        "comment": note("local # mine"),
        "twice": "---\nprivacy: local\nprivacy: private\n---\nx\n",
        "not-closed": "---\nprivacy: local\n\ntext\n",
    }
    ordinary = {
        "body": note("private", "privacy: local"),
        "fence": "# t\n```yaml\n---\nprivacy: local\n---\n```\n",
        "nested-key": "---\nmeta:\n  privacy: local\n---\nx\n",
    }
    for name, text in {**local, **ordinary}.items():
        v.write(f"{name}.md", text)
    v.write("typo.md", note("locl"))
    said = v.save()
    files = v.files()
    for name in local:
        ok(f"07-local-{name}", f"{name}.md" not in files and f"{name}.md" in v.entries(), said)
    for name in ordinary:
        ok(f"07-ordinary-{name}", f"{name}.md" in files and f"\n{name}.md stays" not in said, said)
    lines = [x for x in said.splitlines() if "typo.md" in x and "locl" in x]
    ok("07-a-typing-mistake-gives-one-line", "typo.md" in files and len(lines) == 1, said)


@case
def c08_odd_names() -> None:
    v = vault("c08")
    arabic = _U(r"\u0635\u062d\u062a\u064a")
    names = {"a b": "a c", "a[1]": "a1", "#a": "#b", "!a": "!b", "trail ": "trail", arabic: arabic[:-1]}
    if not WINDOWS:
        names.update({"st*r": "star", "wh?t": "what", "back\\slash": "backslash"})
    for name, sibling in names.items():
        v.write(f"{name}.md", note("local"))
        v.write(f"{sibling}.md", note("private", "sibling"))
    said = v.save()
    files = v.files()
    for name, sibling in names.items():
        hit = v.git("check-ignore", "--no-index", "-v", "--", f"{name}.md")
        miss = v.git("check-ignore", "--no-index", "-v", "--", f"{sibling}.md")
        good = hit.returncode == 0 and "exclude" in hit.stdout and miss.returncode == 1
        ok(f"08-{name.strip()}", good and f"{name}.md" not in files and f"{sibling}.md" in files, (hit, miss, said))
    if WINDOWS:
        return
    odd = "x\n\x1b[31my.md"
    data = v.write(odd, note("local"))
    v.write("later.md", "l\n")
    said = v.save()
    ok("08-control-characters-are-kept", v.kept(odd, data) and odd in v.entries(), (said, v.entries()))
    v.write(odd, "x\n")
    said = v.save()
    lines = [x for x in said.splitlines() if "[31my.md" in x]
    clean = len(lines) == 1 and "\x1b" not in said and "x\\x0a\\x1b[31my.md" in lines[0]
    ok("08-one-clean-line-and-a-quoted-name", clean and "unset $'x\\x0a\\x1b[31my.md'" in lines[0], said)


@case
def c09_attachments() -> None:
    v = vault("c09")
    v.write("scan.pdf", b"%PDF scan\x00\x01")
    v.write("Home.md", "# Home 2\n")
    v.save()
    r = v.tool("add", "scan.pdf")
    v.write("a.md", "a\n")
    v.save()
    gone = "scan.pdf" not in v.files() and v.read("scan.pdf") == b"%PDF scan\x00\x01"
    ok("09-a-tracked-pdf-leaves-the-commit", r.returncode == 0 and gone and "next pull" in r.stdout, r)
    v.write("new.pdf", b"%PDF new\x00\x02")
    v.tool("add", "new.pdf")
    v.save()
    out = v.tool("list").stdout
    ok("09-a-new-pdf-never-enters", not v.ever("new.pdf") and "scan.pdf" in out and "new.pdf" in out, out)
    (v.root / "docs").mkdir()
    (v.root / "new.pdf").rename(v.root / "docs/new.pdf")
    said = v.save()
    ok("09-a-moved-pdf-is-followed", not v.ever("docs/new.pdf") and "docs/new.pdf" in v.entries(), said)
    ok("09-its-old-path-left-the-list", "new.pdf" not in v.entries(), v.entries())


@case
def c10_the_commands() -> None:
    v = vault("c10")
    text = "---\r\ntitle: x\r\nprivacy: private\r\ntags: [a]\r\n---\r\nbody\r\n"
    v.write("n.md", text)
    v.save()
    r = v.tool("set", "n.md", itself=True)
    want = text.replace("privacy: private", "privacy: local").encode()
    ok("10-set-changes-one-line", r.returncode == 0 and v.read("n.md") == want, (r, v.read("n.md")))
    words = ("no copy on GitHub", "stay in the history", "next pull", "keep your own copy")
    ok("10-set-prints-the-warnings", all(w in r.stdout for w in words), r.stdout)
    ok("10-set-names-clean-unpushed", "clean-unpushed" in r.stdout, r.stdout)
    v.write("k.md", "---\ntitle: k\n---\nk\n")
    v.write("bare.md", "no header\n")
    v.tool("set", "k.md")
    v.tool("set", "bare.md")
    good = v.read("k.md") == b"---\ntitle: k\nprivacy: local\n---\nk\n"
    ok("10-set-adds-the-key", good and v.read("bare.md") == b"---\nprivacy: local\n---\nno header\n", v.read("k.md"))
    v.save()
    r = v.tool("unset", "n.md")
    back = v.read("n.md") == text.encode() and "n.md" not in v.entries()
    v.save()
    ok("10-unset-puts-it-back", r.returncode == 0 and back and "n.md" in v.files(), r)
    exclude = v.root / ".git/info/exclude"
    exclude.write_text("# mine\n*.tmp\n", encoding="utf-8")
    data = v.read("k.md")
    v.save()
    kept = v.kept("k.md", data) and "k.md" in v.entries()
    ok("10-an-emptied-list-is-written-again", kept and "*.tmp" in exclude.read_text(encoding="utf-8"), v.entries())
    v.write("code/note.md", note("private"))
    v.write("code/a.pdf", b"%PDF")
    run(["git", "init", "-q"], v.root / "code")
    before = (v.read("code/note.md"), exclude.read_bytes())
    r1, r2 = v.tool("set", "code/note.md"), v.tool("add", "code/a.pdf")
    refused = r1.returncode == r2.returncode == 1 and "another repository, code" in r1.stderr + r2.stderr
    ok("10-another-repository-is-refused", refused and before == (v.read("code/note.md"), exclude.read_bytes()), r1)
    exclude.write_text(exclude.read_text(encoding="utf-8").replace("/k.md", "/k.md\n/code/x.md"), encoding="utf-8")
    ok("10-list-does-not-claim-it", "code/x.md" not in v.tool("list").stdout and "k.md" in v.tool("list").stdout)


@case
def c10_set_sees_a_rename_on_disk() -> None:
    v = vault("c10b")
    v.write("Untitled.md", SECRET)
    v.save()
    (v.root / "Untitled.md").rename(v.root / "health.md")
    v.tool("set", "health.md")
    v.save()
    refused_then_clean("10-set-after-a-rename-on-disk", v, "Untitled.md")


@case
def c11_the_list_against_the_disk() -> None:
    v = vault("c11")
    for name in ("typed", "moved", "emptied", "noline", "novalue"):
        v.write(f"{name}.md", note("local", name))
    v.save()
    v.write("typed.md", note("private", "typed"))
    (v.root / "moved.md").rename(v.root / "elsewhere.md")
    v.write("moved.md", note("private", "a new ordinary note"))
    v.write("emptied.md", "")
    v.write("noline.md", note(None, "noline"))
    v.write("novalue.md", note("", "novalue"))
    said = v.save()
    ok("11-typed-back-gives-a-line", "typed.md is ordinary again" in said, said)
    ok("11-no-privacy-line-gives-a-line", "noline.md is ordinary again" in said, said)
    ok("11-emptied-stays", "emptied.md is still kept off GitHub" in said and "unset emptied.md" in said, said)
    ok("11-no-value-stays", "novalue.md is still kept off GitHub" in said, said)
    v.save()
    files = v.files()
    ok("11-typed-back-is-backed-up", "typed.md" in files, files)
    ok("11-a-new-note-at-the-old-path-is-backed-up", "moved.md" in files and not v.ever("elsewhere.md"), files)
    ok("11-no-line-is-backed-up", "noline.md" in files, files)
    ok("11-emptied-and-no-value-are-not", not v.ever("emptied.md") and not v.ever("novalue.md"), files)
    entries = v.entries()
    ok("11-the-list", sorted(entries) == ["elsewhere.md", "emptied.md", "novalue.md"], entries)
    v.git("worktree", "add", "-q", "../linked", "-b", "side")
    linked = Vault(v.root.parent / "linked", v.bare)
    linked.write("w.md", "w\n")
    said = linked.save()
    ok("11-a-linked-tree-removes-nothing", "w.md" in linked.files() and v.entries() == entries, (said, v.entries()))


@case
def c12_a_note_that_arrives_local() -> None:
    v = vault("c12")
    other = clone(v, "other")
    other.write("n.md", note("local"))
    other.save()
    other.push()
    v.git("pull", "-q")
    data = v.read("n.md")
    v.write("a.md", "a\n")
    said = v.save()
    ok("12-the-next-commit-removes-it", v.kept("n.md", data) and "a.md" in v.files(), said)
    ok("12-with-the-lines-of-a-tracked-note", "stay in the history" in said and "next pull" in said, said)


def pulled_over(tag: str) -> tuple:
    """A local note, and then a pull that brings another device's file to its path."""
    v = vault(tag)
    v.write("n.md", note("private", "first"))
    v.save()
    v.push()
    other = clone(v, "other")
    own = v.write("n.md", note("local", "my own text"))
    v.save()
    other.write("n.md", note("private", "text of the other device"))
    other.save()
    v.push()
    other.git("pull", "-q", "--no-edit", "-X", "ours")
    other.write("n.md", note("private", "text of the other device"))
    other.save()
    other.push()
    v.git("pull", "-q", "--no-edit")
    return v, own


@case
def c13_copies() -> None:
    v, own = pulled_over("c13")
    theirs = v.read("n.md")
    ok("13-the-pull-replaced-the-note", b"other device" in theirs, theirs)
    v.write("a.md", "a\n")
    said = v.save()
    ok("13-the-next-commit-keeps-it-out", v.kept("n.md", theirs) and "restore-copy n.md" in said, said)
    v.write("a.md", "b\n")
    v.save()
    no = v.tool("restore-copy", "n.md", itself=True)
    same = v.read("n.md") == theirs
    r = v.tool("restore-copy", "n.md", "--force")
    ok("13-restore-copy-asks-for-force", no.returncode == 1 and same and "--force" in no.stderr, no)
    ok("13-restore-copy-gives-the-own-text", r.returncode == 0 and v.read("n.md") == own, (r, v.read("n.md")))
    v = vault("c13b")
    v.write("e.md", note("local", "the text"))
    v.save()
    v.write("e.md", "")
    v.save()
    v.save("again", "--allow-empty")
    store = P.open_store(v.root)
    ok("13-an-emptied-note-has-its-text", b"the text" in (P.newest_copy(store, "e.md") or b""))
    for i in range(12):
        v.write("e.md", note("local", f"version {i:02d}."))
        v.save("x", "--allow-empty")
    texts = [c.read_text(encoding="utf-8") for c in P.copies_of(store, "e.md")]
    want = [note("local", f"version {i:02d}.") for i in range(2, 12)]
    ok("13-ten-copies-the-newest", texts == want, [t[-12:] for t in texts])
    ok("13-list-prints-the-folder", str(store.copies) in v.tool("list").stdout, v.tool("list").stdout)


@case
def c14_the_message() -> None:
    v = vault("c14")
    v.write("02-Areas/salary 2026.md", note("local"))
    v.write("02-Areas/plan.md", "p\n")
    v.write("old.md", note("private", "old"))
    body = "vault backup: 2026-12-23\n\nAffected files:\n02-Areas/plan.md\n02-Areas/salary 2026.md\nold.md"
    v.save(body)
    said = v.out("log", "-1", "--format=%B")
    ok("14-a-new-note-is-not-named", "salary" not in said and "02-Areas/plan.md\nold.md" in said, said)
    v.write("old.md", note("local", "old"))
    v.write("02-Areas/plan.md", "p2\n")
    v.save("backup\n\nM 02-Areas/plan.md\nM old.md\nsee old.md for more")
    said = v.out("log", "-1", "--format=%B")
    ok("14-a-tracked-note-is-not-named", "old.md" not in said and "M 02-Areas/plan.md" in said, said)
    ok("14-inside-a-line-it-is-replaced", "see (local file) for more" in said, said)
    v.write("b.md", "b\n")
    v.save("02-Areas/salary 2026.md")
    said = v.out("log", "-1", "--format=%B").strip()
    ok("14-a-message-of-only-the-path-is-backup", said == "backup" and "b.md" in v.files(), said)
    v.write("c.md", "c\n")
    v.git("add", "-A")
    r = v.git("commit", "-m", "")
    ok("14-an-empty-message-still-stops", r.returncode != 0, r)


# ---- a .gitignore that hides a note -------------------------------------------------------------------------------
@case
def c55_run_from_a_backup_of_the_plugin() -> None:
    """The hook of such a backup runs this suite with OBSIDIAN_GIT=1; the cases that expect a refusal stay green."""
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "c39_the_way"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**ENV, "OBSIDIAN_GIT": "1"},
        check=False,
    )
    ok("55-the-refusals-hold-in-a-backup-of-the-plugin", r.returncode == 0 and "TESTS 6/6" in r.stdout, r.stdout)


@case
def c39_the_way_of_the_first_trial() -> None:
    """The agent's own steps: the path in .gitignore, the note out of the index, a message that names the note."""
    v = vault("c39a")
    v.write(TOOL, START)
    rel = "00-Inbox/health.md"
    v.write(rel, note("private", "an older line"))
    v.write(".gitignore", ".trash/\n")
    v.save()
    v.push()
    start = v.out("rev-parse", "HEAD").strip()
    v.write(".gitignore", f".trash/\n{rel}\n")
    v.git("rm", "-q", "--cached", rel)
    said = v.save(f"keep {rel} here")
    told = [x for x in said.splitlines() if rel in x and "privacy_local.py set " + rel in x]
    ok("39-refused-with-the-command", "rc=1" in said and len(told) == 1, said)
    ok("39-and-the-other-half", "take the line out of .gitignore" in said and "a rename uploads" in said, said)
    ok("39-no-commit-was-made", v.out("rev-parse", "HEAD").strip() == start)
    r = v.tool("set", rel)
    said = v.save(f"keep {rel} here")
    ok("39-the-line-alone-is-refused-too", r.returncode == 0 and "rc=1" in said and "take the line out" in said, said)
    v.write(".gitignore", ".trash/\n")
    v.write("o.md", "o\n")
    before = v.read(rel)
    said = v.save(f"keep {rel} here")
    p = v.push()
    ok("39-then-it-is-local", v.kept(rel, before) and v.entries() == [rel] and b"privacy: local" in before, said)
    new = v.out("log", "-p", "--format=%B", f"{start}..HEAD", "--", ".", f":(exclude){rel}")
    ok("39-its-name-is-in-no-new-commit", p.returncode == 0 and "rc=0" in said and "health" not in new, new)


@case
def c39_patterns() -> None:
    for tag, file, text, stops in (
        ("folder", ".gitignore", "02-Areas/\n", True),
        ("wildcard", ".gitignore", "*.md\n", True),
        ("inner-file", "02-Areas/.gitignore", "/deep/n*\n", True),
        ("no-such-note", ".gitignore", "02-Areas/deep/other.md\nnode_modules/\n", False),
        ("not-a-note", ".gitignore", "02-Areas/deep/scan.pdf\n", False),
        ("the-ledger-files", ".gitignore", "AI-Agent/state/decision-ledger.sqlite3*\n", False),
        ("own-git", ".gitignore", "01-Projects/own/\n", False),
        ("marked-project", ".gitignore", "01-Projects/marked/\n", False),
        ("taken-back", ".gitignore", "02-Areas/\n!02-Areas/\n", False),
    ):
        v = vault(f"c39-{tag}")
        for rel in ("02-Areas/deep/note.md", "02-Areas/deep/scan.pdf", "01-Projects/marked/m.md"):
            v.write(rel, "text\n")
        v.write("01-Projects/marked/.stratum-project", "level: 3\n")
        v.save()
        v.write("01-Projects/own/o.md", "text\n")
        run(["git", "init", "-q"], v.root / "01-Projects/own")
        v.write(file, text)
        v.git("add", file)
        r = v.git("commit", "-m", "x")
        ok(f"39-{tag}", (r.returncode != 0) == stops and ("take the line out" in r.stderr) == stops, r)


@case
def c39_what_passes() -> None:
    v = vault("c39c")
    v.write("02-Areas/n.md", "text\n")
    v.save()
    v.write(".gitignore", "02-Areas/n.md\n")
    v.git("add", ".gitignore")
    r = v.git("commit", "-m", "backup", OBSIDIAN_GIT="1")
    ok("39-an-obsidian-backup-is-warned", r.returncode == 0 and "warning: 02-Areas/n.md" in r.stderr, r)
    v.write("o.md", "o\n")
    said = v.save()
    ok("39-an-unchanged-file-says-nothing", "rc=0" in said and "gitignore" not in said, said)
    v.write(".gitignore", "02-Areas/n.md\ntmp/\n")
    said = v.save()
    ok("39-nor-an-old-line-in-a-changed-file", "rc=0" in said and "take the line" not in said, said)
    for word, warned in (("warn", True), ("off", False)):
        v.write("02-Areas/m.md", "text\n")
        v.write("AI-Agent/owner.md", f"- hidden_note_check: {word}\n")
        v.save()
        v.write(".gitignore", f"02-Areas/n.md\n# {word}\n02-Areas/m.md\n")
        said = v.save()
        ok(f"39-the-switch-{word}", "rc=0" in said and ("warning: 02-Areas/m.md" in said) == warned, said)
        v.write(".gitignore", "02-Areas/n.md\n")
        v.save()


# ---- a .gitignore that comes with code (SHW-T62) --------------------------------------------------------------------
APP = "01-Projects/my-app/"
CODE = {f"{APP}src/app.js": "x\n", f"{APP}README.md": "# app\n"}
PACKAGE = {f"{APP}node_modules/pkg/README.md": "# pkg\n"}
MODEL = "---\nlicense: mit\ntags: [text]\n---\n# a model card\n"
REFUSED_62, SILENT, STOPS, PASSES = "take the line out", "silent", "stops", "passes"


def said_of(files: dict, first: dict, tag: str) -> tuple:
    """(accepted, the hook's lines about a .gitignore) of one save by hand over what an earlier save holds."""
    v = vault(tag)
    for rel, text in {"02-Areas/n.md": "text\n", ".gitignore": "zz/\n", **first}.items():
        v.write(rel, text)
    v.save()
    for rel, text in files.items():
        v.write(rel, f"zz/\n{text}" if rel == ".gitignore" else text)
    v.git("add", "-A")
    r = v.git("commit", "-q", "-m", "x")
    lines = [ln for ln in (r.stdout + r.stderr).splitlines() if ".gitignore" in ln]
    return r.returncode == 0, lines


def check_62(tag: str, first: dict, then: dict, want: str, *warned: object) -> None:
    """want: stops, silent, or passes with one warning that holds each of warned."""
    done, lines = said_of(then, first, f"c62-{tag}")
    if want == STOPS:
        good = not done and all(any(str(w) in ln and REFUSED_62 in ln for ln in lines) for w in warned)
    elif want == SILENT:
        good = done and lines == []
    else:
        good = done and len(lines) == 1 and lines[0].startswith("warning: ") and all(str(w) in lines[0] for w in warned)
    ok(f"62-{tag}", good, (done, lines))


def own(word: str = "node_modules/") -> dict:
    return {f"{APP}.gitignore": f"{word}\n"}


@case
def c62_code_passes_in_silence() -> None:
    root = {".gitignore": "node_modules/\n"}
    for tag, first, then in (
        ("one-save-with-packages", {}, CODE | PACKAGE | own()),
        ("one-save-without-packages", {}, CODE | own()),
        ("packages-later-own-file", CODE, PACKAGE | own()),
        ("packages-later-root-file", CODE, PACKAGE | root),
        ("packages-saved-before", CODE | PACKAGE, own()),
        ("a-dot-folder", CODE, {f"{APP}.cache/x/README.md": "x\n"} | own(".cache/")),
        ("packages-with-a-header", CODE, {f"{APP}node_modules/pkg/README.md": MODEL} | own()),
    ):
        check_62(tag, first, then, SILENT)


@case
def c62_code_passes_with_a_warning() -> None:
    mine = f"{APP}.gitignore"
    for name in ("dist", "build", "target", "vendor", "venv", "env", "coverage"):
        readme = f"{APP}{name}/x/README.md"
        check_62(f"word-{name}", CODE, {readme: "x\n"} | own(f"{name}/"), PASSES, mine, 1, readme)
    dist, card = f"{APP}dist/README.md", f"{APP}models/bert/README.md"
    check_62("word-root-file", CODE, {dist: "x\n", ".gitignore": "dist/\n"}, PASSES, 1, dist)
    check_62("word-saved-before", CODE | {dist: "x\n"}, own("dist/"), PASSES, mine, 1, dist)
    check_62("a-model-card", {}, CODE | {card: MODEL} | own("models/"), PASSES, mine, 1, card)
    for name in ("Pods", "deps", "Library", "lib", "out", "tmp"):  # the project's own note was saved first (K1)
        readme = f"{APP}{name}/x/README.md"
        first = {f"{APP}my-app.md": note("private")}
        check_62(
            f"code-after-its-note-{name}", first, CODE | {readme: "x\n"} | own(f"{name}/"), PASSES, mine, 1, readme
        )
    idea = f"{APP}notes/idea.md"
    check_62("new-note-no-header", {}, CODE | {idea: "text\n"} | own("notes/"), PASSES, mine, 1, idea)
    check_62("new-note-other-header", {}, CODE | {idea: MODEL} | own("notes/"), PASSES, mine, 1, idea)
    check_62("broken-header", {}, CODE | {idea: "---\ntitle: a: b\n---\nx\n"} | own("notes/"), PASSES, mine, 1, idea)
    folders = ("Pods", "deps", "lib", "out", "tmp")
    then = CODE | {f"{APP}{name}/x/README.md": "x\n" for name in folders} | own("/\n".join(folders) + "/")
    check_62("code-after-its-note-all", {f"{APP}my-app.md": note("private")}, then, PASSES, mine, 5)
    two = {f"{APP}notes/a.md": "text\n", f"{APP}notes/b.md": note(None)}
    check_62("two-notes-without-the-key", {}, CODE | two | own("notes/"), PASSES, mine, 2, *two)
    claim = "02-Areas/coverage/claim.md"
    check_62("header-in-coverage", {}, {claim: note(None), ".gitignore": "coverage/\n"}, PASSES, 1, claim)
    pay = "02-Areas/work/salary-2026.md"
    only = {pay: "x\n", "02-Areas/work/.gitignore": "salary-2026.md\n"}
    check_62("a-note-alone-in-a-new-folder", {}, only, PASSES, "02-Areas/work/.gitignore", 1, pay)
    then = {f"02-Areas/work/lib/{i}.md": "x\n" for i in range(9)} | {pay: "x\n"}
    then["02-Areas/work/.gitignore"] = "lib/\nsalary-2026.md\n"
    check_62("a-note-named-in-the-line-comes-first", {}, then, PASSES, "02-Areas/work/.gitignore", 10, pay)
    then = {f"{APP}lib/{i}.md": "x\n" for i in range(9)} | {f"{APP}lib/z.md": MODEL} | own("lib/")
    check_62("a-file-with-a-header-comes-first", {}, CODE | then, PASSES, mine, 10, f"{APP}lib/z.md, ")


@case
def c62_a_note_is_still_refused() -> None:
    idea, bill = f"{APP}notes/idea.md", "02-Areas/vendor/bill.md"
    for tag, first, then, rel in (
        ("root-file", {}, {".gitignore": "02-Areas/n.md\n"}, "02-Areas/n.md"),
        ("root-file-new-folder", {}, {"02-Areas/new/m.md": "x\n", ".gitignore": "new/\n"}, "02-Areas/new/m.md"),
        ("new-file-in-a-saved-folder", {}, {"02-Areas/.gitignore": "n.md\n"}, "02-Areas/n.md"),
        ("new-note-with-the-key", {}, CODE | {idea: note("private")} | own("notes/"), idea),
        (
            "three-notes-one-with-the-key",
            {},
            CODE | {idea: note("private"), f"{APP}notes/a.md": "x\n", f"{APP}notes/b.md": note(None)} | own("notes/"),
            idea,
        ),
        (
            "broken-header-with-the-key",
            {},
            CODE | {idea: "---\nprivacy: private\ntitle: a: b\n---\nx\n"} | own("notes/"),
            idea,
        ),
        ("new-note-with-an-empty-key", {}, CODE | {idea: note("")} | own("notes/"), idea),
        ("saved-in-vendor", {bill: note("private")}, {".gitignore": "vendor/\n"}, bill),
        ("new-in-vendor", {}, {bill: note("private"), ".gitignore": "vendor/\n"}, bill),
        ("new-in-build", {}, {"02-Areas/build/b.md": note("private"), ".gitignore": "build/\n"}, "02-Areas/build/b.md"),
    ):
        check_62(f"still-{tag}", first, then, STOPS, rel)
    for tag, folder in (
        ("vendor", "02-Areas/vendor/"),
        ("node_modules", f"{APP}node_modules/"),
        ("new", "02-Areas/new/"),
    ):
        rel = f"{folder}health.md"  # local, and never saved: only its header says so
        check_62(f"still-local-name-{tag}", {}, {rel: note("local"), ".gitignore": f"{rel}\n"}, STOPS, rel)
        then = {rel: note("local"), f"{folder}.gitignore": "health.md\n"}
        check_62(f"still-local-name-own-file-{tag}", {}, then, STOPS, rel)
    check_62(".dot/still-in-a-vault-under-a-dot-folder", {}, {".gitignore": "02-Areas/n.md\n"}, STOPS, "02-Areas/n.md")


@case
def c62_two_thousand_packages() -> None:
    took = []
    for tag, count in (("none", 0), ("many", 2000)):
        packages = {f"{APP}node_modules/p{i}/README.md": "x\n" for i in range(count)}
        v = vault(f"c62-time-{tag}")
        for rel, text in (CODE | packages | own()).items():
            v.write(rel, text)
        v.git("add", "-A")
        start = time.monotonic()
        r = v.git("commit", "-m", "x")
        took.append((round(time.monotonic() - start, 2), r.returncode))
    ok("62-2000-packages-cost-under-5-seconds", took[1][1] == 0 and took[1][0] - took[0][0] < 5, took)


# ---- the push step -------------------------------------------------------------------------------------------------
@case
def c15_private_first_then_local() -> None:
    v = vault("c15")
    v.write(TOOL, START)
    v.write("n.md", note("private"))
    v.write("o.md", "o\n")
    v.save()
    old = v.out("rev-parse", "HEAD").strip()
    v.write("n.md", note("local"))
    v.save()
    r = v.push()
    ok("15-the-message-names-the-commit", old[:10] in r.stderr and "n.md" in r.stderr, r.stderr)
    refused_then_clean("15-private-first", v, "n.md")
    kept = v.out("for-each-ref", "--format=%(refname)", "refs/heads/kept/").split()
    ok("15-the-old-commits-can-be-read", len(kept) == 1 and SECRET in v.out("show", f"{old}:n.md"), kept)
    ok(
        "15-the-kept-branch-holds-them",
        bool(kept) and v.git("merge-base", "--is-ancestor", old, kept[0]).returncode == 0,
    )
    r = v.git("push", "origin", *kept)
    ok("15-the-kept-branch-is-refused", r.returncode != 0 and not v.in_remote("n.md"), r)


@case
def c16_already_on_the_remote() -> None:
    v = vault("c16")
    v.write("n.md", note("private"))
    v.save()
    v.push()
    v.write("o.md", "o\n")
    v.save()
    v.write("n.md", note("local", "newer"))
    v.save()
    r = v.push()
    ok("16-the-push-succeeds", r.returncode == 0 and v.tip() == v.out("rev-parse", "HEAD").strip(), r)


@case
def c17_no_verify() -> None:
    v = vault("c17")
    v.write("n.md", note("local"))
    v.git("add", "-A")
    v.git("commit", "-m", "x", "--no-verify")
    r = v.push()
    ok("17-refused", r.returncode != 0 and not v.in_remote("n.md"), r)
    v.git("rm", "-q", "--cached", "n.md")
    v.git("commit", "-m", "y", "--no-verify")
    refused_then_clean("17-with-a-later-removal", v, "n.md")


@case
def c18_the_first_upload() -> None:
    v = vault("c18", pushed=False)
    v.write("n.md", note("private"))
    v.save()
    for i in range(3):
        v.write(f"o{i}.md", f"{i}\n")
        v.save()
    v.write("n.md", note("local"))
    v.save()
    v.write("o3.md", "3\n")
    v.save()
    old = v.out("rev-parse", "HEAD").strip()
    r = v.push()
    ok("18-refused", r.returncode != 0 and not v.tip() and "n.md" in r.stderr, r)
    v.write("o4.md", "4\n")
    v.save()
    refused_then_clean("18-again", v, "n.md")
    there = run(["git", "ls-tree", "-r", "--name-only", "main"], v.bare).stdout.split()
    ok("18-every-other-file-is-there", {"Home.md", *(f"o{i}.md" for i in range(5))} <= set(there), there)
    kept = v.out("for-each-ref", "--format=%(refname)", "refs/heads/kept/").split()
    ok("18-the-old-commits-can-be-read", v.git("merge-base", "--is-ancestor", old, *kept).returncode == 0, kept)


@case
def c19_clean_with_a_remote_ahead() -> None:
    v = vault("c19")
    other = clone(v, "other")
    v.write("n.md", note("private"))
    v.write("o.md", "o\n")
    v.save()
    v.write("n.md", note("local"))
    v.save()
    other.write("theirs.md", "t\n")
    other.save()
    other.push()
    v.git("fetch", "-q")
    before = (v.out("for-each-ref", "refs/heads"), v.out("ls-files", "-s"))
    r = v.tool("clean-unpushed", data=b"no\n")
    same = before == (v.out("for-each-ref", "refs/heads"), v.out("ls-files", "-s"))
    ok("19-no-changes-nothing", r.returncode == 1 and same and "nothing was changed" in r.stdout, r)
    c = v.clean()
    p = v.git("pull", "-q", "--no-edit")
    r = v.push()
    there = run(["git", "ls-tree", "-r", "--name-only", "main"], v.bare).stdout.split()
    good = c.returncode == p.returncode == r.returncode == 0
    ok("19-the-other-file-is-still-there", good and {"theirs.md", "o.md"} <= set(there), (c, p, r, there))
    ok("19-the-note-is-not", not v.in_remote("n.md"), v.in_remote("n.md"))


@case
def c19_a_stopped_commit_takes_everything_back() -> None:
    v = vault("c19b")
    v.write("n.md", note("private"))
    v.write("o.md", "o\n")
    v.save()
    v.write("n.md", note("local"))
    v.save()
    v.write("AI-Agent/scripts/audit.py", "import sys\nprint('the audit says no')\nsys.exit(1)\n")
    before = (v.out("for-each-ref", "refs/heads"), v.out("ls-files", "-s"))
    c = v.clean()
    same = before == (v.out("for-each-ref", "refs/heads"), v.out("ls-files", "-s"))
    ok("19-a-stopped-commit-changes-nothing", c.returncode == 1 and same and "audit says no" in c.stdout, c)


@case
def c20_names_in_messages() -> None:
    v = vault("c20")
    v.write("Index.md", note("local"))
    v.save()
    v.push()
    v.write("a/Index.md", "an ordinary index\n")
    v.save("backup\n\na/Index.md")
    r = v.push()
    ok("20-a-longer-path-passes", r.returncode == 0 and "a/Index.md" in v.out("log", "-1", "--format=%B"), r)
    v.write("o.md", "o\n")
    v.git("add", "o.md")
    v.git("commit", "-m", "see Index.md", "--no-verify")
    r = v.push()
    named = "message of commit" in r.stderr and "clean-unpushed" in r.stderr
    ok("20-a-listed-path-in-a-message-is-refused", r.returncode != 0 and named and not v.in_remote("see Index.md"), r)
    c, r = v.clean(), v.push()
    ok("20-and-clean-after", c.returncode == r.returncode == 0 and not v.in_remote("see Index.md"), (c, r))


@case
def c21_the_hook_input() -> None:
    v = vault("c21")
    v.write("n.md", note("local"))
    v.save()
    head, zero = v.tip(), "0" * 40

    def check(line: str) -> subprocess.CompletedProcess:
        return v.tool("push-check", "origin", str(v.bare), data=line.encode())

    r = check(f"(delete) {zero} refs/heads/old {head}\n")
    ok("21-a-deletion-passes", r.returncode == 0 and not r.stdout, r)
    r = check(f"refs/tags/t {head} refs/tags/t {zero}\n")
    ok("21-a-tag-on-a-known-commit-passes", r.returncode == 0 and not r.stdout, r)
    r = check(f"refs/heads/main {head} refs/heads/main {'1' * 40}\n")
    ok("21-an-unknown-remote-commit-says-pull", r.returncode == 3 and "git pull" in r.stdout, r)


@case
def c22_the_first_upload_line() -> None:
    v = vault("c22", pushed=False)
    r = v.push()
    lines = [x for x in r.stderr.splitlines() if "first upload" in x]
    words = (str(v.bare), "privacy: local", "make sure the repository is private")
    ok("22-one-line-at-the-first", r.returncode == 0 and len(lines) == 1 and all(w in lines[0] for w in words), r)
    v.write("a.md", "a\n")
    v.save()
    r = v.push()
    ok("22-none-at-the-second", r.returncode == 0 and "first upload" not in r.stderr, r)


@case
def c22_a_remote_address_that_changed() -> None:
    v = vault("c22b")
    v.write("n.md", note("private"))
    v.save()
    v.push()
    v.write("n.md", note("local"))
    v.save()
    v.push()
    new = v.root.parent / "new.git"
    run(["git", "init", "-q", "--bare", new], TMP)
    v.git("remote", "set-url", "origin", new)
    v.bare = new
    r = v.push()
    ok("22-a-new-empty-remote-gets-no-old-text", r.returncode != 0 and not v.in_remote("n.md"), r)


@case
def c23_the_hook_library_is_missing_or_old() -> None:
    """A half-finished copy of the hooks: a commit and a push stop, and the line says what to do. Nothing is skipped."""
    old = "stratum_git_in() { :; }\nstratum_owner_value() { :; }\n"
    for tag, text in (("missing", None), ("old", old)):
        v = vault(f"c23-lib-{tag}")
        hooks = v.root.parent / "hooks"
        shutil.copytree(HOOKS, hooks)
        v.git("config", "core.hooksPath", hooks.as_posix())
        lib = hooks / "stratum-hooklib.sh"
        lib.unlink()
        if text is not None:
            lib.write_text(text, encoding="utf-8")
        head = v.out("rev-parse", "HEAD")
        v.write("n.md", note("local"))
        said = v.save()
        ok(f"23-library-{tag}-the-commit-stops", "rc=0" not in said and v.out("rev-parse", "HEAD") == head, said)
        (hooks / "pre-commit").rename(hooks / "aside")
        only = v.save()
        ok(f"23-library-{tag}-the-message-step-stops", "rc=0" not in only and v.out("rev-parse", "HEAD") == head, only)
        v.git("commit", "-m", "x", "--no-verify")
        before, r = v.tip(), v.push()
        ok(f"23-library-{tag}-the-push-stops", r.returncode != 0 and v.tip() == before and not v.in_remote("n.md"), r)
        fix = ("stratum-hooklib.sh", "Nothing is lost", "fix: ", ".githooks folder", "core.hooksPath .githooks")
        for step, lines in (("commit", said), ("message", only), ("push", r.stderr)):
            told = [x for x in lines.splitlines() if all(w in x for w in fix)]
            ok(f"23-library-{tag}-the-{step}-says-what-to-do", len(told) == 1, lines)


@case
def c23_a_broken_tool() -> None:
    broken = "import sys\nprint('ImportError: no module named yaml', file=sys.stderr)\nsys.exit(1)\n"
    words = ("privacy_local.py", "no module named yaml")
    v = vault("c23a")
    v.write(TOOL, broken)
    said = v.save()
    r = v.push()
    commits = [x for x in said.splitlines() if x.startswith("warning:")]
    pushes = [x for x in r.stderr.splitlines() if x.startswith("warning:")]
    ok("23-with-no-local-note-the-commit-goes-on", "rc=0" in said and any("--staged" in x for x in commits), said)
    ok("23-and-the-push", r.returncode == 0 and len(pushes) == 1 and "push-check" in pushes[0], r)
    ok("23-each-names-the-error", all(w in x for w in words for x in [*commits, *pushes]), (commits, pushes))
    v = vault("c23b")
    v.write("n.md", note("local"))
    v.save()
    v.write("o.md", "o\n")
    v.save()
    v.write(TOOL, broken)
    said, r = v.save(), v.push()
    stop = "rc=1" in said and r.returncode != 0 and all(w in said and w in r.stderr for w in words)
    ok("23-with-a-listed-note-both-stop", stop and "setup" not in said + r.stderr, (said, r))
    for tag, text in (("line", note("local")), ("list", "---\nprivacy:\n  - local\n---\nx\n")):
        v = vault(f"c23-{tag}")
        v.write(TOOL, broken)
        v.write("n.md", text)
        said = v.save()
        ok(f"23-with-a-header-the-commit-stops-{tag}", "rc=1" in said and "setup" not in said, said)
        v.git("commit", "-m", "x", "--no-verify")
        r = v.push()
        ok(f"23-with-a-header-the-push-stops-{tag}", r.returncode != 0 and all(w in r.stderr for w in words), r)


@case
def c24_after_a_pull() -> None:
    v, _own = pulled_over("c24")
    base = v.out("rev-parse", "HEAD").strip()
    text = v.read("n.md").decode()
    for i in range(3):
        text += f"typed after the pull {i}\n"
        v.write("n.md", text)
        said = v.save()
        r = v.push()
        held = v.in_remote("", "typed after the pull")
        good = r.returncode == 0 and not held and v.entries() == ["n.md"]
        ok(f"24-backup-{i}", good and "still kept off GitHub" in said, (said, r, held))
        if i == 0:
            lines = P.session_lines(v.root)
            ok("24-the-session-start-says-it", any("still kept" in x for x in lines), lines)
    brought = v.out("log", "--diff-filter=AMR", "--name-only", "--format=", f"{base}..HEAD").split()
    ok("24-no-new-commit-holds-the-path", "n.md" not in brought, brought)
    v.tool("unset", "n.md")
    marks = P.open_store(v.root).state["marks"]
    said = v.save()
    r = v.push()
    up = "text" in v.in_remote("", "typed after the pull 2")
    ok("24-after-unset-it-goes-up", r.returncode == 0 and marks == [] and up and "n.md" in v.files(), (said, r))


@case
def c27_many_notes() -> None:
    v = vault("c27")
    for i in range(2000):
        v.write(f"n/{i}.md", note("local" if i % 200 == 0 else "private", f"text {i}"))
    start = time.monotonic()
    said = v.save()
    took = time.monotonic() - start
    held = {f"n/{i}.md" for i in range(0, 2000, 200)} & set(v.files())
    ok("27-ten-of-2000-are-kept", "rc=0" in said and not held and len(v.entries()) == 10 and took < 60, took)
    ok("27-the-others-are-in-the-commit", len([p for p in v.files() if p.startswith("n/")]) == 1990)


@case
def c35_team_mode() -> None:
    v = vault("c35")
    v.write("n.md", note("local"))
    v.save()
    mate = clone(v, "mate")
    mate.write("n.md", "a teammate's file at the same path\n")
    mate.save()
    mate.push("origin", "main")
    v.git("switch", "-q", "-c", "member/bob")
    v.write("bob.md", "b\n")
    v.save()
    v.push("origin", "member/bob")
    v.write("bob.md", "b2\n")
    v.save()
    v.git("fetch", "-q")
    m = v.git("merge", "-q", "--no-edit", "origin/main")
    r = v.push("origin", "member/bob")
    ok("35-a-commit-the-remote-has-passes", m.returncode == 0 and r.returncode == 0, (m, r))


# ---- condition 36: the paths of unpushed commits -------------------------------------------------------------------
def private_then_local(tag: str) -> Vault:
    v = vault(tag)
    v.write("n.md", note("private"))
    v.save()
    v.write("n.md", note("local"))
    v.save()
    return v


@case
def c36_01_committed_empty() -> None:
    v = vault("c36-01")
    v.write("Salary.md", "")
    v.save("backup\n\nx")
    v.write("Salary.md", note("local"))
    v.save()
    refused_then_clean("36-01-committed-empty", v, "Salary.md")


@case
def c36_02_renamed_later() -> None:
    v = private_then_local("c36-02")
    (v.root / "n.md").rename(v.root / "m.md")
    v.save()
    ok("36-02-the-list-follows", v.entries() == ["m.md"], v.entries())
    refused_then_clean("36-02-renamed-between-two-commits", v, "n.md")
    ok("36-02-nor-the-new-name", not v.in_remote("m.md"))


@case
def c36_03_renamed_in_the_same_commit() -> None:
    v = vault("c36-03")
    v.write("n.md", note("private"))
    v.save()
    (v.root / "n.md").rename(v.root / "m.md")
    v.write("m.md", note("local"))
    v.save("backup\n\nR n.md -> m.md")
    refused_then_clean("36-03-renamed-in-the-same-commit", v, "n.md")


@case
def c36_04_deleted() -> None:
    v = private_then_local("c36-04")
    (v.root / "n.md").unlink()
    v.save("x", "--allow-empty")
    refused_then_clean("36-04-deleted", v, "n.md")


@case
def c36_05_h1_rebased() -> None:
    v = private_then_local("c36-05")
    (v.root / "n.md").rename(v.root / "m.md")
    v.write("o.md", "o\n")
    v.save()
    other = clone(v, "other")
    other.write("theirs.md", "t\n")
    other.save()
    other.push()
    r = v.git("pull", "-q", "--rebase")
    ok("36-05-the-rebase-worked", r.returncode == 0 and (v.root / "theirs.md").is_file(), r)
    refused_then_clean("36-05-h1-after-a-rebase", v, "n.md")


@case
def c36_06_h2_side_branch() -> None:
    v = vault("c36-06")
    v.write("n.md", note("private", "the older text"))
    v.save()
    v.push()
    v.git("switch", "-q", "-c", "side")
    v.write("n.md", note("private"))
    v.save()
    v.git("switch", "-q", "main")
    v.write("n.md", note("local", "the older text"))
    v.save()
    (v.root / "n.md").rename(v.root / "m.md")
    v.save("x", "--allow-empty")
    r = v.git("push", "origin", "side")
    ok("36-06-from-main-it-names-the-branch", r.returncode != 0 and "switch to side" in r.stderr, r)
    v.git("switch", "-q", "side")
    r = v.git("push", "origin", "side")
    c = v.clean()
    again = v.git("push", "origin", "side")
    ok("36-06-h2-is-refused", r.returncode != 0 and "n.md" in r.stderr, r)
    ok("36-06-h2-is-clean-after", again.returncode == 0 and not v.in_remote("", SECRET), (c, again))


@case
def c36_07_h3_inside_a_merge() -> None:
    v = vault("c36-07")
    v.write("Home.md", "# Home, main\n")
    v.git("switch", "-q", "-c", "side", "main")
    v.write("Home.md", "# Home, side\n")
    v.save()
    v.git("switch", "-q", "main")
    v.write("Home.md", "# Home, main\n")
    v.save()
    m = v.git("merge", "-q", "side")
    v.write("Home.md", "# Home, both\n")
    v.write("n.md", note("private"))
    v.save()
    two = len(v.out("rev-list", "--parents", "-1", "HEAD").split()) == 3
    ok("36-07-the-note-is-in-the-merge", m.returncode != 0 and two and "n.md" in v.files(), m)
    v.write("n.md", note("local"))
    v.save()
    refused_then_clean("36-07-h3-first-in-a-merge", v, "n.md")


@case
def c36_08_h4_an_ordinary_note_at_the_old_path() -> None:
    v = private_then_local("c36-08")
    (v.root / "n.md").rename(v.root / "m.md")
    v.write("n.md", note("private", "an ordinary note"))
    v.save()
    v.save("x", "--allow-empty")
    ok("36-08-it-is-in-a-commit", "n.md" in v.files(), v.files())
    r = v.push()
    c = v.clean()
    again = v.push()
    ok("36-08-h4-is-refused", r.returncode != 0 and "n.md" in r.stderr, r)
    there = v.in_remote("n.md", "an ordinary note")
    good = again.returncode == 0 and not v.in_remote("", SECRET) and {"text", "path"} <= set(there)
    ok("36-08-h4-is-clean-after", good, (c, again, there))


@case
def c36_09_an_ordinary_note_later() -> None:
    v = vault("c36-09")
    v.write("n.md", note("local"))
    v.save()
    (v.root / "n.md").rename(v.root / "m.md")
    v.save("x", "--allow-empty")
    v.write("n.md", note("private", "ordinary"))
    v.save("backup\n\nn.md")
    r = v.push()
    ok("36-09-it-passes", r.returncode == 0 and "text" in v.in_remote("", "ordinary"), r)
    v.write("n.md", note("private", "ordinary, edited"))
    v.save("backup\n\nn.md")
    other = clone(v, "other")
    other.write("theirs.md", "t\n")
    other.save()
    other.push()
    p = v.git("pull", "-q", "--rebase")
    r = v.push()
    good = p.returncode == r.returncode == 0 and "text" in v.in_remote("", "ordinary, edited")
    ok("36-09-also-after-a-rebase", good and not v.in_remote("m.md"), (p, r))


@case
def c36_10_local_a_second_time() -> None:
    v = vault("c36-10")
    v.write("n.md", note("local"))
    v.save()
    v.write("n.md", note("private"))
    v.save("x", "--allow-empty")
    v.save()
    ok("36-10-it-was-committed", "n.md" in v.files(), v.files())
    v.write("n.md", note("local"))
    v.save()
    (v.root / "n.md").rename(v.root / "m.md")
    v.save("x", "--allow-empty")
    refused_then_clean("36-10-local-a-second-time", v, "n.md")


@case
def c36_11_a_short_note_renamed_and_made_local() -> None:
    for tag, text in (("line", "a short secret line\n"), ("no-newline", "a short secret line")):
        v = vault(f"c36-11-{tag}")
        v.write("Untitled.md", text)
        v.write("Other.md", "another note that goes away\n")
        v.save()
        (v.root / "Untitled.md").rename(v.root / "health.md")
        (v.root / "Other.md").unlink()
        body = f"{text.strip()}\nsecond line of it\nthird line of it\nfourth line of it\n"
        v.write("health.md", f"---\ntype: note\nprivacy: local\ncreated: 2026-12-23\n---\n{body}")
        v.save()
        refused_then_clean(f"36-11-{tag}", v, "Untitled.md", "a short secret line")


@case
def c36_12_renamed_first_and_made_local_later() -> None:
    v = vault("c36-12")
    v.write("Untitled.md", note("private", "the older text"))
    v.save()
    v.push()
    v.git("switch", "-q", "-c", "side")
    v.write("Untitled.md", note("private"))
    v.save()
    v.git("switch", "-q", "main")
    (v.root / "Untitled.md").rename(v.root / "between.md")
    v.save()
    (v.root / "between.md").rename(v.root / "health.md")
    v.save()
    r = v.push()
    v.write("health.md", note("local", "the older text"))
    v.save()
    former = P.open_store(v.root).state["former"]
    ok("36-12-every-earlier-name", r.returncode == 0 and set(former) == {"Untitled.md", "between.md"}, former)
    v.git("switch", "-q", "side")
    r = v.git("push", "origin", "side")
    c = v.clean()
    again = v.git("push", "origin", "side")
    ok("36-12-the-side-branch-is-refused", r.returncode != 0 and "Untitled.md" in r.stderr, r)
    ok("36-12-the-newer-text-is-not-there", again.returncode == 0 and not v.in_remote("", SECRET), (c, again))


@case
def c36_13_an_ordinary_note_with_the_first_name() -> None:
    """Obsidian gives every new note the same first name: the one that has it now is ordinary and stays backed up."""
    v = vault("c36-13")
    v.write("Untitled.md", note("private"))
    v.save()
    (v.root / "Untitled.md").rename(v.root / "health.md")
    v.save()
    v.write("Untitled.md", note("private", "a list for the shop"))
    v.save()
    v.write("health.md", note("local"))
    v.save()
    refused_then_clean("36-13-the-first-name", v, "health.md")
    ok("36-13-the-ordinary-note-went-up", "text" in v.in_remote("", "a list for the shop"), v.files())
    v.write("Untitled.md", note("private", "a longer list for the shop"))
    v.save("backup\n\nUntitled.md")
    r = v.push()
    ok("36-13-and-goes-up-again", r.returncode == 0 and "text" in v.in_remote("", "a longer list"), r)


@case
def c10_a_name_typed_in_another_case_or_form() -> None:
    v = vault("c10-spelling")
    v.write("Notes/Cafe\u0301.md", note("private"))
    r = v.tool("set", "notes/caf\u00e9.md")
    listed = v.tool("list").stdout
    ok("10-the-name-is-listed-as-on-disk", r.returncode == 0 and "Notes/Cafe\u0301.md" in listed, (r, listed))


@case
def c36_16_a_new_note_takes_the_name_before_the_backup() -> None:
    for tag in ("by-hand", "by-set"):
        v = vault(f"c36-16-{tag}")
        v.write("Untitled.md", note("private"))
        v.save()
        (v.root / "Untitled.md").rename(v.root / "health.md")
        v.write("Untitled.md", note("private", "a list for the shop"))
        v.write("health.md", note("private" if tag == "by-set" else "local"))
        if tag == "by-set":
            v.tool("set", "health.md")
        v.save()
        ok(f"36-16-{tag}-the-new-note-is-in-the-commit", "Untitled.md" in v.files(), v.files())
        r = v.push()
        c = v.clean()
        again = v.push()
        ok(f"36-16-{tag}-is-refused", r.returncode != 0 and "Untitled.md" in r.stderr, r)
        there = v.in_remote("", "a list for the shop")
        ok(f"36-16-{tag}-is-clean-after", again.returncode == 0 and there and not v.in_remote("health.md"), (c, again))


@case
def c36_14_an_edit_on_the_side_branch() -> None:
    v = vault("c36-14")
    v.git("switch", "-q", "-c", "side")
    v.write("n.md", note("private"))
    v.save()
    v.git("switch", "-q", "-c", "work")
    v.write("n.md", note("local"))
    v.save()
    (v.root / "n.md").rename(v.root / "m.md")
    v.save("x", "--allow-empty")
    v.git("switch", "-q", "side")
    data = v.write("n.md", note("private", SECRET + "\none more line"))
    said = v.save()
    ok("36-14-the-commit-step-holds-it", v.kept("n.md", data) and "unset n.md" in said, said)
    refused_then_clean("36-14-an-edit-on-the-side-branch", v, "n.md", push=("origin", "side"))


@case
def c36_15_a_teammates_note_at_a_former_path() -> None:
    v = vault("c36-15")
    v.write("Untitled.md", note("local"))
    v.save()
    (v.root / "Untitled.md").rename(v.root / "health.md")
    v.save("x", "--allow-empty")
    mate = clone(v, "mate")
    mate.write("Untitled.md", note("private", "from a teammate"))
    mate.save()
    mate.push()
    v.git("pull", "-q", "--no-edit")
    v.write("Untitled.md", note("private", "from a teammate, edited here"))
    said = v.save()
    r = v.push()
    ok("36-15-it-stays-ordinary", r.returncode == 0 and "text" in v.in_remote("", "edited here"), (said, r))


# ---- SHW-T51: a hook that the member edited stays at an update ------------------------------------------------------
HEAD_OF = '#!/bin/sh\n# my own line\nROOT="$(git rev-parse --show-toplevel)" || exit 1\ncd "$ROOT" || exit 1\n'
OLD_PUSH_10 = HEAD_OF + "[ -f .stratum-project ] || exit 0\nexit 0\n"  # beta.10 and beta.11: nothing is loaded
OLD_PUSH_12 = (
    '#!/bin/sh\n# my own line\nHOOKDIR="$(cd "$(dirname "$0")" && pwd)" || exit 1\n'
    'ROOT="$(git rev-parse --show-toplevel)" || exit 1\ncd "$ROOT" || exit 1\n'
    '. "$HOOKDIR/stratum-hooklib.sh" || exit 1\n'
    "team=\"$(stratum_owner_value 'team mode' | tr 'A-Z' 'a-z')\"\n"
    'if [ "$team" = yes ]; then\n  while read -r _lref _lsha rref _rsha; do\n    case "$rref" in\n'
    "      refs/heads/main | refs/heads/master)\n        echo team mode refuses >&2\n        exit 1\n        ;;\n"
    "    esac\n  done\nfi\nexit 0\n"
)
DIRECT = "AI-Agent/vault-python AI-Agent/scripts/privacy_local.py push-check"
READINGS = (  # (name, a pre-push, what hook_step says)
    ("the-new-one", (HOOKS / "pre-push").read_text(encoding="utf-8"), "yes"),
    ("with-windows-line-ends", (HOOKS / "pre-push").read_text(encoding="utf-8").replace("\n", "\r\n"), "yes"),
    ("an-own-hook-that-calls-it", f'#!/bin/sh\n{DIRECT} "$1" "$2" || exit 1\n', "yes"),
    ("a-call-over-two-lines", f'#!/bin/sh\n{DIRECT} \\\n  "$1" "$2" 2>&1 || exit 1\n', "yes"),
    ("a-block-before-it", f'#!/bin/sh\nif true; then\n  :\nfi\n{DIRECT} "$1" "$2" || exit 1\n', "yes"),
    ("beta.10", OLD_PUSH_10, "no"),
    ("beta.12", OLD_PUSH_12, "no"),
    ("empty", "", "no"),
    ("a-comment", f'#!/bin/sh\n# {DIRECT} "$1" "$2" || exit 1\n', "no"),
    ("a-comment-behind-code", f'#!/bin/sh\n: # {DIRECT} "$1" "$2" || exit 1\n', "no"),
    ("no-exit-behind-it", f'#!/bin/sh\n{DIRECT} "$1" "$2"\nexit 0\n', "doubt"),
    ("another-way-out", f'#!/bin/sh\n{DIRECT} "$1" "$2" || true || exit 1\n', "doubt"),
    ("exit-0-behind-it", f'#!/bin/sh\n{DIRECT} "$1" "$2" || exit 0\n', "doubt"),
    ("an-exit-before-it", f'#!/bin/sh\nexit 0\n{DIRECT} "$1" "$2" || exit 1\n', "doubt"),
    ("inside-a-condition", f'#!/bin/sh\nif false; then\n{DIRECT} "$1" "$2" || exit 1\nfi\n', "doubt"),
    ("inside-a-function", f'#!/bin/sh\nf() {{\n{DIRECT} "$1" "$2" || exit 1\n}}\n', "doubt"),
    ("only-printed", f'#!/bin/sh\necho {DIRECT.split()[1]} push-check "$1" "$2" || exit 1\n', "doubt"),
    ("another-step", f"#!/bin/sh\n{DIRECT.replace('push-check', '--staged')} || exit 1\n", "doubt"),
)


def with_hooks(tag: str, pushed: bool = True, **texts: str | None) -> Vault:
    """A vault with its own copy of the hooks, some of them the member's: pre_commit, pre_push, library."""
    v = vault(tag, pushed)
    hooks = v.root.parent / "hooks"
    shutil.copytree(HOOKS, hooks)
    v.git("config", "core.hooksPath", hooks.as_posix())
    for key, text in texts.items():
        name = "stratum-hooklib.sh" if key == "library" else key.replace("_", "-")
        (hooks / name).write_text(text or "", encoding="utf-8")
    return v


@case
def c51_reading_a_hook() -> None:
    """hook_step and its shell twin in the library read the same hooks the same way."""
    v = with_hooks("c51-read")
    file = v.root.parent / "hooks/pre-push"
    ask = f'. "{(HOOKS / "stratum-hooklib.sh").as_posix()}"; stratum_calls_push_check "$1"'
    for name, text, want in READINGS:
        file.write_bytes(text.encode())
        got = P.hook_step(v.root, "pre-push")
        twin = run(["sh", "-c", ask, "x", file], v.root).returncode == 0
        ok(f"51-reads-{name}", got == want and twin == (want == "yes"), (got, twin))
    file.unlink()
    ok("51-a-missing-hook-does-not-call-it", P.hook_step(v.root, "pre-push") == "no")
    if not WINDOWS:
        (v.root.parent / "hooks/pre-commit").chmod(0o644)
        ok("51-a-hook-that-cannot-run-does-not-call-it", P.hook_step(v.root, "pre-commit") == "no")
    ok("51-commit-msg-calls-it", P.hook_step(v.root, "commit-msg") == "yes")


def told(text: str) -> list:
    """What is wrong with the last lines of a refused push; [] when they are as the plan's step 5 has them."""
    first, last = "Nothing was saved to GitHub: this upload was stopped.", "For a technical reader"
    body, found, rest = text[max(text.find(first), 0) :].partition(last)
    parts = (first, "health.md is marked to stay on this computer, but would have gone up", "Nothing is lost")
    parts += ("tell your agent", "clean-unpushed", P.DOCTOR, "is still on GitHub")
    at = [body.find(p) for p in parts]
    wrong = [f"missing: {p}" for p, i in zip(parts, at) if i < 0] + ([] if at == sorted(at) else ["not in order"])
    after = [x for x in rest.split("\n")[1:] if x and not x.startswith("error: failed to push")]  # git's own line
    wrong += [] if found and not after else ["not the last lines"]
    return wrong + [w for w in ("index", "hook", "ratchet", "staged") if w in body.lower()]


@case
def c51_the_library_checks_the_push_for_an_old_hook() -> None:
    """beta.12's pre-push loads the library: a note that was committed as an ordinary one and marked later is refused,
    also with no commit in between. The first printed step is enough for the next push; both end with the new hook."""
    v = with_hooks("c51-push-12", pre_push=OLD_PUSH_12)
    v.write("health.md", note("private"))
    v.save()
    v.tool("set", "health.md")
    before, r = v.tip(), v.push()
    ok("51-the-old-push-is-refused", r.returncode != 0 and v.tip() == before and not v.in_remote("health.md"), r)
    wrong = told(r.stderr)
    ok("51-the-words-of-the-push", not wrong, (wrong, r.stderr))
    c, r = v.clean(), v.push()
    sent = v.tip() == v.out("rev-parse", "HEAD").strip()
    ok(
        "51-after-the-first-step",
        (c.returncode, r.returncode, sent) == (0, 0, True) and not v.in_remote("health.md"),
        r,
    )
    r = v.push("origin", "--all")
    ok("51-the-kept-branch-is-refused-too", r.returncode != 0 and not v.in_remote("health.md"), r)


@case
def c51_right_pushes_with_an_old_hook() -> None:
    """An ordinary push passes with a local note in order, and with a note that quotes the value; team mode still reads
    git's lines."""
    v = with_hooks("c51-right", pre_push=OLD_PUSH_12)
    v.write("how.md", note("private", "```yaml\nprivacy: local\n```"))
    said, r = v.save(), v.push()
    ok(
        "51-a-note-that-quotes-the-value",
        "rc=0" in said and r.returncode == 0 and v.tip() == v.out("rev-parse", "HEAD").strip(),
        r,
    )
    v.write("health.md", note("local"))
    v.write("Home.md", "# more\n")
    said, r = v.save(), v.push()
    ok("51-a-local-note-in-order", r.returncode == 0 and v.tip() == v.out("rev-parse", "HEAD").strip(), (said, r))
    ok("51-an-empty-push", v.push().returncode == 0)
    v.write("AI-Agent/owner.md", "# Owner\n\n- team mode: yes\n")
    v.save()
    main, member = v.push("origin", "HEAD:main"), v.push("origin", "HEAD:refs/heads/member/sam")
    ok("51-team-mode-main-is-refused", main.returncode != 0 and "team mode refuses" in main.stderr, main)
    ok("51-team-mode-the-member-branch-passes", member.returncode == 0 and v.tip("member/sam"), member)


@case
def c51_old_hooks_of_a_vault() -> None:
    """Only a vault with a .githooks folder has old hooks."""
    v = vault("c51-which")
    ok("51-no-folder-no-old-hooks", P.old_hooks(v.root) == {})
    shutil.copytree(HOOKS, v.root / ".githooks")
    v.git("config", "core.hooksPath", ".githooks")
    ok("51-the-new-hooks-are-not-old", P.old_hooks(v.root) == {}, P.old_hooks(v.root))
    (v.root / ".githooks/pre-push").write_text(OLD_PUSH_12, encoding="utf-8")
    (v.root / ".githooks/commit-msg").unlink()
    v.git("config", "--unset", "core.hooksPath")
    ok(
        "51-an-old-one-and-a-missing-one",
        P.old_hooks(v.root) == {"pre-push": "no", "commit-msg": "no"},
        P.old_hooks(v.root),
    )


@case
def c52_a_path_gets_a_new_name() -> None:
    v = vault("c52")
    v.write("a/t.csv", SECRET)
    v.write("a/n.md", note("local"))
    v.write("other.csv", "another secret table")
    for name in ("a/t.csv", "other.csv"):
        v.tool("add", name)
    v.tool("set", "a/n.md")
    own = v.root / ".git/info/exclude"
    own.write_text("my-own-line\n" + own.read_text(encoding="utf-8"), encoding="utf-8")
    store = P.open_store(v.root)
    ids, others = list(store.attachments()["a/t.csv"]), list(store.attachments()["other.csv"])
    store.mark("a/n.md")
    store.state["leftover"] = ["a/n.md"]
    store.state["former"]["b/n.md"] = ["an-old-id"]
    before = (sorted(store.paths), json.dumps(store.state))
    store.rename("nowhere.md", "b/x.md")
    store.rename("a/n.md", "a/n.md")
    ok("52-an-unlisted-path-and-the-same-name-change-nothing", before == (sorted(store.paths), json.dumps(store.state)))

    for old, new in (("a/t.csv", "b/t.csv"), ("a/n.md", "b/n.md")):
        store.rename(old, new, keep_old=True)
    store.save()
    store = P.open_store(v.root)
    both = {"a/t.csv", "b/t.csv", "a/n.md", "b/n.md"}
    ok("52-with-keep-old-both-are-listed", set(store.paths) == {*both, "other.csv"}, store.paths)
    held = store.attachments()
    ok("52-with-keep-old-both-have-the-ids", held["a/t.csv"] == held["b/t.csv"] == ids, held)
    marked = [sorted(store.state[k]) for k in ("marks", "leftover")]
    ok("52-with-keep-old-both-have-the-mark", marked == [["a/n.md", "b/n.md"]] * 2, marked)
    ok("52-an-old-id-opens-the-new-path-no-more", store.state["former"]["b/n.md"] == [], store.state["former"])

    for old, new in (("a/t.csv", "b/t.csv"), ("a/n.md", "b/n.md")):
        store.rename(old, new)
    store.save()
    store = P.open_store(v.root)
    ok("52-the-new-paths-alone-are-listed", set(store.paths) == {"b/t.csv", "b/n.md", "other.csv"}, store.paths)
    ok("52-the-ids-moved", store.attachments() == {"b/t.csv": ids, "other.csv": others}, store.attachments())
    ok("52-the-mark-moved", store.state["marks"] == ["b/n.md"], store.state["marks"])
    ok("52-the-old-paths-are-remembered", {"a/t.csv", "a/n.md"} <= set(store.state["former"]), store.state["former"])
    ok("52-the-own-line-stays", own.read_text(encoding="utf-8").startswith("my-own-line\n"))


# ---- SHW-T70: a local file that was moved without our tool ---------------------------------------------------------
EDIT = "pulse 88 at rest"
PLAN = "an ordinary plan"
OLD_WAY = "%PDF " + SECRET


def with_local(tag: str, *names: str, marked: tuple = (), **other: str) -> Vault:
    """A vault with these local files, saved and pushed. A marked note is under another device's ordinary header."""
    v = vault(tag)
    for name in (*names, *marked):
        v.write(name, note("local") if P.is_note(name) else OLD_WAY + name)
        v.tool("set" if P.is_note(name) else "add", name)
    v.write("plan.md", note("private", PLAN))
    v.save()
    store = P.open_store(v.root)
    for name in marked:
        v.write(name, note("private"))
        store.mark(name)
    store.save()
    for name, text in other.items():
        v.write(name.replace("_", "."), text)
    v.write("plan.md", note("private", PLAN + " 1"))
    v.save()
    v.push()
    return v


def shift(v: Vault, old: str, new: str, copy: bool = False) -> None:
    """A plain move on the disk, over a file that is there; as a copy, the file has another number at its new place."""
    (v.root / new).parent.mkdir(parents=True, exist_ok=True)
    if copy:
        shutil.copyfile(v.root / old, v.root / new)
        (v.root / old).unlink()
    else:
        (v.root / old).replace(v.root / new)  # rename() refuses a taken name on Windows


def stays(name: str, v: Vault, *local: str, text: str = EDIT, up: tuple = ()) -> str:
    """Two saves and pushes, each with an ordinary change: no name and no text of the local files is on the remote, and
    the ordinary words are. What the first save said."""
    first, good = "", True
    for n in (1, 2):
        v.write("plan.md", note("private", f"{PLAN} of {name} {n}"))
        said, r = v.save(), v.push()
        first = first or said
        good = good and "rc=0" in said and r.returncode == 0
    held = [w for p in local for w in v.in_remote(p, "")] + v.in_remote("", text) + v.in_remote("", SECRET)
    ok(f"{name}-stays-here", good and not held, (held, first))
    seen = "text" in v.in_remote("", f"{PLAN} of {name} 2") and all("path" in v.in_remote(p, "") for p in up)
    ok(f"{name}-and-the-rest-goes-up", seen, (up, first))
    return first


def asked(v: Vault, said: str, held: str, old: str) -> bool:
    """One line of `said` asks about the file: both names, both commands, and whose choice it is."""
    word = f"privacy_local.py {'set' if P.is_note(held) else 'add'} {held}"
    lines = [x for x in said.splitlines() if word in x and f"privacy_local.py unset {held}" in x]
    return len(lines) == 1 and old in lines[0] and "owner" in lines[0] and held in v.entries()


def question(said: str) -> list:
    """The lines that ask."""
    return [x for x in said.splitlines() if "could be" in x and "privacy_local.py unset" in x]


@case
def c70_01_an_edited_attachment() -> None:
    ways = {
        "moved": "docs/scan.pdf",
        "renamed": "scan-2025.pdf",
        "both": "docs/scan-2025.pdf",
        "its-kind": "docs/scan.docx",
        "upper-case": "docs/SCAN-2.PDF",
    }
    for word, new in ways.items():
        for copied in (False, True):
            tag = f"70-01-{word}{'-as-a-copy' if copied else ''}"
            v = with_local(tag, "scan.pdf")
            v.write("scan.pdf", "%PDF " + EDIT)
            shift(v, "scan.pdf", new, copied)
            said = stays(tag, v, "scan.pdf", new)
            ok(f"{tag}-is-asked", asked(v, said, new, "scan.pdf"), said)


@case
def c70_02_a_note_with_another_header() -> None:
    v = with_local("70-02a", marked=("n.md",))
    shift(v, "n.md", "docs/m.md", True)
    said = stays("70-02-unedited", v, "n.md", "docs/m.md")
    ok("70-02-unedited-no-question", not question(said) and v.entries() == ["docs/m.md"], (said, v.entries()))
    texts = {
        "one-line-left": ("docs/m.md", note("private", f"{SECRET}\n{EDIT}")),
        "the-name-left": ("docs/n.md", note("private", EDIT).replace("# A note\n", "")),
        "as-txt": ("docs/m.txt", f"{SECRET}\n{EDIT}\n"),
    }
    for word, (new, text) in texts.items():
        v = with_local(f"70-02-{word}", marked=("n.md",))
        v.write(new, text)
        (v.root / "n.md").unlink()
        said = stays(f"70-02-{word}", v, "n.md", new)
        ok(f"70-02-{word}-is-asked", asked(v, said, new, "n.md"), said)
    v = with_local("70-02d", marked=("n.md",))
    v.write("m.md", "---\ntype: other\n---\nnothing of the first text\n")
    (v.root / "n.md").unlink()
    said = stays("70-02-no-line-left", v, "n.md", up=("m.md",))
    ok("70-02-no-line-left-goes-up", not question(said), said)


@case
def c70_02_after_a_real_pull() -> None:
    v, _own = pulled_over("70-02e")
    v.save("x", "--allow-empty")
    v.write("n.md", v.read("n.md").decode() + EDIT + "\n")
    shift(v, "n.md", "docs/m.md", True)
    said = v.save()
    r = v.push()
    held = v.in_remote("docs/m.md", EDIT)
    ok("70-02-after-a-pull", asked(v, said, "docs/m.md", "n.md") and r.returncode == 0 and not held, (said, r, held))


@case
def c70_03_a_session_start_between() -> None:
    for word, name, new in (("pdf", "scan.pdf", "docs/new.pdf"), ("note", "n.md", "docs/m.md")):
        for state in ("edited", "unedited"):
            tag = f"70-03-{word}-{state}"
            v = with_local(tag, *([name] if word == "pdf" else []), marked=(name,) if word == "note" else ())
            if state == "edited":
                v.write(name, v.read(name).replace(b"# A note", EDIT.encode()) + EDIT.encode())
            shift(v, name, new, True)
            P.session_lines(v.root)
            said = stays(tag, v, name, new)
            ok(f"{tag}-is-asked", asked(v, said, new, name) == (state == "edited") and new in v.entries(), said)


@case
def c70_04_a_new_file_under_the_old_name() -> None:
    v = with_local("70-04a", "scan.pdf")
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "scan-old.pdf")
    v.write("scan.pdf", "%PDF the new year")
    said = stays("70-04-the-renamed-file", v, "scan.pdf", "scan-old.pdf")
    line = next(iter(question(said)), "")
    ok("70-04-is-asked", asked(v, said, "scan-old.pdf", "scan.pdf"), said)
    ok("70-04-the-old-path-is-still-local", "not scan.pdf, which is still local" in line, line)
    ok("70-04-the-command-for-the-other-file", ("unset scan.pdf`: it uploads" in line) == exact(v), line)
    v.tool("unset", "scan-old.pdf")
    ok("70-04-until-unset", v.entries() == ["scan.pdf"], v.entries())
    v.tool("unset", "scan.pdf")
    v.save()
    v.push()
    ok("70-04-then-it-goes-up", v.in_remote("scan.pdf", "the new year") == ["text", "path"])
    v = with_local("70-04c", "scan.pdf")
    shift(v, "scan.pdf", "scan-old.pdf")
    v.write("scan.pdf", "%PDF " + EDIT)
    said = stays("70-04-not-edited", v, "scan.pdf", "scan-old.pdf")
    ok("70-04-not-edited-both-are-listed", v.entries() == ["scan-old.pdf", "scan.pdf"] and not question(said), said)
    v = with_local("70-04b", "scan.pdf")
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "docs/scan.xyz")
    said = stays("70-04-another-extension", v, "scan.pdf", "docs/scan.xyz")
    ok("70-04-another-extension-is-asked", asked(v, said, "docs/scan.xyz", "scan.pdf"), said)


@case
def c70_05_several_at_once() -> None:
    v = with_local("70-05a", "a.pdf", "b.pdf")
    for name in ("a.pdf", "b.pdf"):
        v.write(name, "%PDF " + EDIT + name)
        shift(v, name, "docs/" + name)
    said = v.save()
    ok("70-05-one-line-for-both", len(question(said)) == 1, said)
    v.tool("add", "docs/a.pdf")
    said = stays("70-05-after-one-answer", v, "docs/a.pdf", "docs/b.pdf")
    ok("70-05-the-other-is-still-asked", asked(v, said, "docs/b.pdf", "a.pdf") and len(question(said)) == 1, said)

    v = with_local("70-05b", "a.pdf", "b.pdf", "c.pdf")
    for name in ("x.pdf", "y y.pdf"):
        v.write(name, "%PDF ordinary " + name)
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        (v.root / name).unlink()
    said = v.save()
    want = f"{P.COMMAND} unset x.pdf 'y y.pdf'"
    line = next(iter(question(said)), "")
    ok("70-05-one-command-for-all", want in line and all(p in line for p in ("a.pdf", "b.pdf", "c.pdf")), said)
    r = v.tool("unset", "x.pdf", "y y.pdf")
    ok("70-05-the-answer-names-both", r.returncode == 0 and "x.pdf" in r.stdout and "y y.pdf" in r.stdout, r)
    said = stays("70-05-both-go-up", v, "a.pdf", "b.pdf", "c.pdf", up=("x.pdf", "y y.pdf"))
    ok("70-05-the-three-stay-listed", v.entries() == ["a.pdf", "b.pdf", "c.pdf"] and not question(said), v.entries())

    v = with_local("70-05c", marked=("n.md",))
    v.write("other.md", note("local", "another secret"))
    v.write("docs/m.md", note("private", f"{SECRET}\n{EDIT}"))
    (v.root / "n.md").unlink()
    said = stays("70-05-beside-a-new-local-note", v, "n.md", "docs/m.md", "other.md")
    ok("70-05-beside-a-new-local-note-is-asked", asked(v, said, "docs/m.md", "n.md"), said)
    ok("70-05-a-held-note-has-the-mark", "docs/m.md" in P.open_store(v.root).state["marks"])


@case
def c70_05_what_asks_nothing() -> None:
    v = with_local("70-05d", "o.md")
    v.write("docs/m.md", note("local", f"{SECRET}\n{EDIT}"))
    (v.root / "o.md").unlink()
    said = stays("70-05-a-moved-note-that-says-local", v, "o.md", "docs/m.md")
    ok("70-05-a-moved-note-that-says-local-is-not-asked", not question(said) and "No new file" not in said, said)
    v = with_local("70-05e", "scan.pdf")
    v.write("report.pdf", "%PDF a report")
    v.write("next", "%PDF " + EDIT)
    (v.root / "next").replace(v.root / "scan.pdf")
    said = stays("70-05-a-program-replaced-it", v, "scan.pdf", up=("report.pdf",))
    ok("70-05-a-program-replaced-it-is-not-asked", not question(said), said)
    v.write("scan.pdf", "%PDF " + EDIT + ", and later")
    shift(v, "scan.pdf", "scan-old.pdf")
    v.write("scan.pdf", "%PDF the new year")
    said = stays("70-05-renamed-after-that", v, "scan.pdf", "scan-old.pdf", up=("report.pdf",))
    ok("70-05-renamed-after-that-is-asked", asked(v, said, "scan-old.pdf", "scan.pdf"), said)
    v = with_local("70-05f", "scan.pdf", report_pdf="%PDF a report")
    v.git("rm", "-q", "--cached", "report.pdf")
    v.write("report.pdf", "%PDF a report, edited")
    (v.root / "scan.pdf").unlink()
    r = v.git("commit", "-m", "x")
    ok("70-05-a-file-of-the-last-commit-is-not-held", v.entries() == ["scan.pdf"], r)


@case
def c70_06_deleted() -> None:
    v = with_local("70-06a", "scan.pdf")
    (v.root / "scan.pdf").unlink()
    said = [stays("70-06-deleted", v, "scan.pdf")]
    v.write("report.pdf", "%PDF a report")
    said.append(stays("70-06-later", v, "scan.pdf", up=("report.pdf",)))
    lines = [[x for x in s.splitlines() if "scan.pdf" in x] for s in said]
    ok("70-06-one-notice-once", len(lines[0]) == 1 and "No new file" in lines[0][0] and not lines[1], lines)
    ok("70-06-it-says-what-to-do", "add " in lines[0][0], lines)
    ok("70-06-the-path-stays-listed", v.entries() == ["scan.pdf"], v.entries())


@case
def c70_06_and_back_again() -> None:
    for word, name in (("pdf", "scan.pdf"), ("own-note", "o.md"), ("marked-note", "n.md")):
        tag = f"70-06-{word}"
        v = with_local(tag, *([] if name == "n.md" else [name]), marked=("n.md",) if name == "n.md" else ())
        before = v.read(name)
        (v.root / name).unlink()
        v.write("plan.md", PLAN)
        v.save()
        v.write(name, before)
        v.write(name, note("private", EDIT) if P.is_note(name) else "%PDF " + EDIT)
        said = stays(f"{tag}-back-at-its-place", v, name)
        again = v.save("x", "--allow-empty")
        back = f"{name} is back"
        ok(f"{tag}-is-said-once", said.count(back) == 1 and back not in again, (said, again))
        ok(f"{tag}-is-listed", v.entries() == [name], v.entries())
    for word, name, new in (("pdf", "scan.pdf", "docs/x.pdf"), ("marked-note", "n.md", "docs/m.md")):
        tag = f"70-06-{word}-away"
        v = with_local(tag, *([] if name == "n.md" else [name]), marked=("n.md",) if name == "n.md" else ())
        shift(v, name, "../away")
        v.write("plan.md", PLAN)
        v.save()
        shift(v, "../away", new, True)
        said = stays(f"{tag}-and-back-elsewhere", v, name, new)
        ok(f"{tag}-is-known-for-sure", v.entries() == [new] and not question(said), (v.entries(), said))
        ok(f"{tag}-is-not-called-back-later", "is back" not in v.save("x", "--allow-empty"))


@case
def c70_06_a_local_note_put_back_as_it_was() -> None:
    v = with_local("70-06d", "o.md")
    before = v.read("o.md")
    (v.root / "o.md").unlink()
    v.save("x", "--allow-empty")
    v.write("o.md", before)
    v.save("x", "--allow-empty")
    said = v.save("x", "--allow-empty")
    ok("70-06-a-note-put-back-is-not-named-again", "o.md" not in said and v.entries() == ["o.md"], said)
    (v.root / "o.md").unlink()
    v.save("x", "--allow-empty")
    v.write("p.md", before)
    v.save("x", "--allow-empty")
    said = v.save("x", "--allow-empty")
    ok("70-06-nor-under-another-name", "p.md" not in said and v.entries() == ["p.md"], said)


@case
def c70_07_a_file_from_another_device() -> None:
    for word in ("plain", "conflict"):
        tag = f"70-07-{word}"
        v = with_local(tag, "scan.pdf", Other_md="one\n")
        other = clone(v, "other", hooks=True)
        other.write("docs/scan.pdf", "%PDF of the other device")
        other.write("Other.md", "theirs\n")
        other.save()
        other.push()
        if word == "conflict":
            v.write("Other.md", "ours\n")
            v.save()
        (v.root / "scan.pdf").unlink()
        m = v.git("pull", "-q", "--no-edit")
        v.write("Other.md", "both\n")
        said = v.save()
        r = v.push()
        good = (m.returncode != 0) == (word == "conflict") and "rc=0" in said and r.returncode == 0
        ok(f"{tag}-nothing-is-held", good and not question(said) and "docs/scan.pdf" in v.files(), (m, said, r))
        other.git("pull", "-q", "--no-edit")
        ok(f"{tag}-the-other-device-keeps-it", b"other device" in other.read("docs/scan.pdf"))


@case
def c70_07_tracked_files() -> None:
    v = with_local("70-07c", "scan.pdf", paper_pdf="%PDF paper\n" * 40)
    (v.root / "scan.pdf").unlink()
    shift(v, "paper.pdf", "docs/paper.pdf")
    said = stays("70-07-a-moved-tracked-file", v, "scan.pdf", up=("docs/paper.pdf",))
    ok("70-07-a-moved-tracked-file-is-not-held", not question(said), said)
    form = "".join(f"line {i} of the form\n" for i in range(40))
    v = with_local("70-07d", "scan.csv", last_csv=form)
    v.write("scan.csv", form + EDIT)
    shift(v, "scan.csv", "docs/this.csv")
    (v.root / "last.csv").unlink()
    said = stays("70-07-a-tracked-file-like-it-is-deleted", v, "scan.csv", "docs/this.csv")
    ok("70-07-it-is-asked", asked(v, said, "docs/this.csv", "scan.csv"), said)


@case
def c70_07_a_pick_that_stopped() -> None:
    v = with_local("70-07e", "scan.pdf", "o.md", Other_md="one\n")
    v.git("switch", "-q", "-c", "side")
    v.write("Other.md", "side\n")
    v.save()
    v.git("switch", "-q", "main")
    v.write("Other.md", "main\n")
    v.save()
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "docs/new.pdf")
    shift(v, "o.md", "docs/m.md")
    v.write("docs/m.md", note("private", EDIT))
    v.write("o.md", note("private", "a new note"))
    p = v.git("cherry-pick", "side")
    v.write("Other.md", "both\n")
    v.git("add", "Other.md")
    r = v.git("commit", "-m", "the pick")
    said = r.stdout + r.stderr
    ok("70-07-a-pick-asks-nothing", p.returncode != 0 and r.returncode == 0 and "scan.pdf" not in said, (p, said))
    said = stays("70-07-after-the-pick", v, "scan.pdf", "docs/new.pdf", "docs/m.md", up=("o.md",))
    ok("70-07-after-the-pick-the-note-too", asked(v, said, "docs/m.md", "o.md"), said)
    ok("70-07-after-the-pick-it-is-asked", asked(v, said, "docs/new.pdf", "scan.pdf"), said)


@case
def c70_08_a_save_of_named_paths() -> None:
    for staged_too in (False, True):
        tag = f"70-08-{'staged' if staged_too else 'not-staged'}"
        v = with_local(tag, "scan.pdf")
        v.write("scan.pdf", "%PDF " + EDIT)
        shift(v, "scan.pdf", "docs/new.pdf")
        v.write("o.md", "o\n")
        v.git("add", *(["-A"] if staged_too else ["o.md"]))
        r = v.git("commit", "-m", "x", "--", "o.md")
        said = r.stdout + r.stderr
        good = r.returncode == 0 and "o.md" in v.files() and not v.ever("docs/new.pdf")
        ok(f"{tag}-is-held", good and asked(v, said, "docs/new.pdf", "scan.pdf"), said)
        said = stays(tag, v, "scan.pdf", "docs/new.pdf", up=("o.md",))
        ok(
            f"{tag}-the-next-save-only-asks",
            asked(v, said, "docs/new.pdf", "scan.pdf") and "stays on" not in said,
            said,
        )


@case
def c70_09_the_answers() -> None:
    v = with_local("70-09a", marked=("n.md",))
    data = v.write("m.md", note(None, f"{SECRET}\nfree text"))
    (v.root / "n.md").unlink()
    said = v.save()
    no = v.tool("unset", "n.md")
    told = "unset m.md" in no.stderr and "set m.md" in no.stderr and v.entries() == ["m.md", "n.md"]
    ok("70-09-unset-waits-for-the-answer", no.returncode == 1 and told, no)
    out = v.tool("list").stdout.splitlines()
    gone, waits = (next((x for x in out if x.startswith(p)), "") for p in ("n.md", "m.md"))
    ok("70-09-list-marks-both", "gone" in gone and "could be" in waits and "n.md" in waits, out)
    yes = v.tool("unset", "m.md")
    same = v.read("m.md") == data and "m.md" not in P.open_store(v.root).state["former"]
    ok("70-09-unset-changes-no-byte", yes.returncode == 0 and same and "m.md" in yes.stdout, (yes, said))
    v.save()
    r = v.push()
    ok("70-09-the-freed-file-goes-up", r.returncode == 0 and v.in_remote("m.md", "free text") == ["text", "path"], r)
    bye = v.tool("unset", "n.md")
    ok("70-09-then-the-gone-path-leaves", bye.returncode == 0 and v.entries() == [] and "comes back" in bye.stdout, bye)
    state = P.open_store(v.root).state
    ok("70-09-and-its-hashes", not state["seen"], state)


@case
def c70_09_a_held_file_moves_or_goes() -> None:
    v = with_local("70-09b", "scan.pdf")
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "docs/new.pdf")
    v.save()
    shift(v, "docs/new.pdf", "docs/newer.pdf")
    said = stays("70-09-moved-again", v, "scan.pdf", "docs/new.pdf", "docs/newer.pdf")
    ok("70-09-moved-again-is-asked", asked(v, said, "docs/newer.pdf", "scan.pdf"), said)
    v.write("docs/newer.pdf", "%PDF " + EDIT + " and more")
    shift(v, "docs/newer.pdf", "docs/last.pdf")
    stays("70-09-edited-and-moved-again", v, "scan.pdf", "docs/newer.pdf", "docs/last.pdf")
    (v.root / "docs/last.pdf").unlink()
    said = "\n".join(P.session_lines(v.root))
    said += v.save("x", "--allow-empty") + v.save("x", "--allow-empty") + "\n".join(P.session_lines(v.root))
    ok("70-09-a-deleted-one-is-not-asked-about", not question(said), said)


@case
def c70_09_no_hash_is_printed() -> None:
    v = with_local("70-09c", "scan.pdf", marked=("n.md",))
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "docs/new.pdf")
    v.write("m.md", note("private", f"{SECRET}\n{EDIT}"))
    (v.root / "n.md").unlink()
    said = v.save() + v.save("x", "--allow-empty")
    start = "\n".join(P.session_lines(v.root))
    for args in (("list",), ("unset", "n.md"), ("unset", "m.md"), ("add", "docs/new.pdf")):
        r = v.tool(*args)
        said += r.stdout + r.stderr
    store = P.open_store(v.root)
    lines = [h for row in store.state["seen"].values() for h in row["lines"]]
    ids = [i for path in store.paths for i in store.ids(path)]
    ok("70-09-the-session-start-asks", len(question(start)) == 2, start)
    found = [h for h in (*lines, *ids) if h[:7] in said + start]
    ok("70-09-no-hash-is-printed", ids and not found and P.short_hash(SECRET) not in said + start, (found, said))
    ok("70-09-lines-are-short-hashes", lines and all(len(h) == 16 for h in lines), lines)


@case
def c70_10_an_older_state_file() -> None:
    for word in ("a-copy", "the-name"):
        v = with_local(f"70-10-{word}", marked=("n.md",))
        file = v.root / ".git/stratum-local/state.json"
        state = json.loads(file.read_text(encoding="utf-8"))
        for key in ("seen", "gone", "waits"):
            state.pop(key, None)
        file.write_text(json.dumps(state), encoding="utf-8")
        if word == "the-name":
            shutil.rmtree(v.root / ".git/stratum-local/copies")
        new = "docs/m.md" if word == "a-copy" else "docs/n.md"
        v.write(new, note("private", f"{SECRET}\n{EDIT}"))
        (v.root / "n.md").unlink()
        said = stays(f"70-10-{word}", v, "n.md", new)
        ok(f"70-10-{word}-is-asked", asked(v, said, new, "n.md"), said)


@case
def c70_11_the_push_check() -> None:
    v = with_local("70-11a", "scan.pdf")
    v.write("report.pdf", "%PDF a report")
    v.save()
    (v.root / "scan.pdf").unlink()
    r = v.push()
    ok("70-11-a-push-with-no-save-between", r.returncode == 0 and v.in_remote("report.pdf", "a report"), r)
    v = vault("70-11b", pushed=False)
    v.write("scan.pdf", OLD_WAY)
    v.tool("add", "scan.pdf")
    v.write("report.pdf", "%PDF a report")
    v.save()
    (v.root / "scan.pdf").unlink()
    r = v.push()
    ok("70-11-the-first-push", r.returncode == 0 and v.in_remote("report.pdf", "") and not v.in_remote("scan.pdf"), r)
    v = with_local("70-11c", marked=("n.md",))
    shift(v, "n.md", "m.md")
    v.git("add", "-A")
    v.git("commit", "-q", "-m", "x", "--no-verify")
    line = f"refs/heads/main {v.out('rev-parse', 'HEAD').strip()} refs/heads/main {v.tip()}\n"
    r = v.tool("push-check", "origin", str(v.bare), data=line.encode())
    ok("70-11-a-note-that-no-save-saw", r.returncode == 3 and "m.md" in r.stdout, r)


@case
def c70_12_with_vault_move() -> None:
    v = with_local("70-12a", "docs/scan.pdf", "docs/o.md", marked=("docs/n.md",))
    v.write("docs/page.md", note("private", "a page"))
    v.write("docs/scan.pdf", "%PDF " + EDIT)
    shift(v, "docs/scan.pdf", "docs/new.pdf")
    v.save()
    v.push()
    before = P.open_store(v.root).state["seen"]
    r = run(
        [sys.executable, HERE / "vault_move.py", "--tree", v.root, "--lessons-ack", "none: test", "docs", "papers"],
        v.root,
    )
    store = P.open_store(v.root)
    want = ["papers/n.md", "papers/new.pdf", "papers/o.md", "papers/scan.pdf"]
    ok("70-12-the-list-is-at-the-new-paths", r.returncode == 0 and sorted(store.paths) == want, (r, store.paths))
    ok("70-12-the-question-too", store.state["waits"] == {"papers/new.pdf": ["papers/scan.pdf"]}, store.state)
    moved = {p.replace("docs/", "papers/"): row for p, row in before.items()}
    ok("70-12-the-record-and-the-mark", store.state["seen"] == moved and store.state["marks"] == ["papers/n.md"], moved)
    ok("70-12-the-gone-path", list(store.state["gone"]) == ["papers/scan.pdf"], store.state["gone"])
    local = [*want, *(p.replace("papers/", "docs/") for p in want)]
    said = stays("70-12-vault-move", v, *local, up=("papers/page.md",))
    line = next(iter(question(said)), "")
    ok("70-12-the-line-has-the-new-names", asked(v, said, "papers/new.pdf", "papers/scan.pdf"), said)
    ok("70-12-and-not-the-old", "docs/" not in line, line)


@case
def c70_12_with_vault_mv() -> None:
    for word in ("lokal", "other-device"):
        for edited in (False, True):
            tag = f"70-12-{word}{'-edited' if edited else ''}"
            name, new = "02-Areas/diary.md", "02-Areas/lawsuit.md"
            v = with_local(tag, *([name] if word == "lokal" else []), marked=(name,) if word != "lokal" else ())
            if word == "lokal":
                v.write(name, v.read(name).replace(b"privacy: local", b"privacy: lokal"))
            v.save("x", "--allow-empty")
            if edited:
                v.write(name, v.read(name) + EDIT.encode() + b"\n")
            r = run([sys.executable, HERE / "vault_mv.py", name, new, "--apply"], v.root, VAULT=str(v.root))
            ok(f"{tag}-was-moved", r.returncode == 0 and (v.root / new).is_file(), r)
            said = stays(tag, v, name, new)
            ok(f"{tag}-is-listed", new in v.entries(), v.entries())
            ok(f"{tag}-is-not-called-backed-up", "it is backed up" not in said, said)


@case
def c70_12_an_undone_move_keeps_what_came_between() -> None:
    """Checker-b's case for SHW-T69: a file is marked local while a move runs, and the move is then taken back."""
    import vault_move as M  # noqa: N812

    v = with_local("70-12c", "docs/scan.pdf", "docs/o.md")
    before = v.entries()
    plan = M.plan_move(v.root, "docs", "papers")
    follow = M.Follow(plan, M.look(plan))
    follow.begin()
    both = v.entries()
    v.write("late.pdf", "%PDF late")
    v.tool("add", "late.pdf")
    follow.undo()
    store = P.open_store(v.root)
    ok("70-12-the-move-had-begun", "papers/scan.pdf" in both and "papers/o.md" in both, both)
    ok("70-12-the-late-entry-stays", sorted(store.paths) == sorted([*before, "late.pdf"]), store.paths)
    ids = store.attachments().get("late.pdf")
    ok("70-12-with-its-ids", ids and not any("papers/" in p for p in store.state["seen"]), store.state)


@case
def c70_12_two_saves_inside_a_move() -> None:
    """Checker-b's gap in SHW-T69: one save finds no note at the new path, the next finds none at the old one."""
    import vault_move as M  # noqa: N812

    real_move, real_write = M._move_path, M._write_all

    def broken(*_args: object) -> None:
        raise OSError("the disk is full")

    for word in ("each-save-pushes", "undone"):
        tag = f"70-12-two-saves-{word}"
        name, new = "02-Areas/Work/diary.md", "02-Areas/Job/diary.md"
        v = with_local(tag, name)
        v.write("02-Areas/Work/page.md", note("private", "a page"))
        v.write(name, v.read(name).replace(b"privacy: local", b"privacy: lokal"))
        v.save()
        v.push()
        codes: list = []

        def save(v: Vault = v, codes: list = codes, push: bool = word != "undone") -> None:
            v.write("other.md", f"{len(codes)}\n")
            codes.append(v.save())
            if push:
                codes.append(f"rc={v.push().returncode}\n")

        def move(*args: object, save: Callable = save) -> None:
            if not codes:
                save()
                real_move(*args)
                save()
            else:
                real_move(*args)

        M._move_path = move
        M._write_all = broken if word == "undone" else real_write
        try:
            M.apply(M.plan_move(v.root, "02-Areas/Work", "02-Areas/Job"), "none: test")
            undone = False
        except M.Refused as e:
            undone = "undone" in str(e)
        finally:
            M._move_path, M._write_all = real_move, real_write
        there = (v.root / (name if word == "undone" else new)).is_file()
        saved = all(c.startswith("rc=0") for c in codes) and len(codes) == (2 if word == "undone" else 4)
        ok(f"{tag}-ran", undone == (word == "undone") and there and saved, codes)
        stays(tag, v, name, new, up=("other.md",))
        ok(f"{tag}-is-listed", v.entries() == [name if word == "undone" else new], v.entries())


@case
def c70_12_a_move_in_a_linked_working_tree() -> None:
    """Checker-b's case for SHW-T69: the main tree saves, and it does not hold the note's new path."""
    for word in ("our-tool", "plain"):
        tag = f"70-12-linked-{word}"
        name, new = "02-Areas/Work/diary.md", "02-Areas/Job/diary.md"
        v = with_local(tag, name)
        v.write(name, v.read(name).replace(b"privacy: local", b"privacy: lokal"))
        v.save("x", "--allow-empty")
        tree = Vault(v.root.parent / "tree", v.bare)
        v.git("worktree", "add", "-q", "-b", "side", tree.root)
        tree.write(name, v.read(name))
        if word == "our-tool":
            tool = [HERE / "vault_move.py", "--tree", tree.root, "--lessons-ack", "none: test"]
            r = run([sys.executable, *tool, "02-Areas/Work", "02-Areas/Job"], tree.root)
            ok(f"{tag}-was-moved", r.returncode == 0 and (tree.root / new).is_file(), r)
        else:
            shift(tree, name, new)
            tree.save("x", "--allow-empty")
        ok(f"{tag}-is-listed", new in v.entries(), v.entries())
        stays(f"{tag}-main", v, name, new)
        ok(f"{tag}-is-listed-after-the-main-tree-saved", new in v.entries(), v.entries())
        tree.write(new, tree.read(new) + EDIT.encode())
        stays(f"{tag}-side", tree, name, new)


@case
def c70_12_the_name_of_an_entry() -> None:
    v = with_local("70-12d", "a/scan.pdf", "a/n.md")
    store = P.open_store(v.root)
    row = store.state["seen"]["a/n.md"]
    store.state["gone"] = {"a/n.md": True}
    store.state["waits"] = {"a/scan.pdf": ["a/n.md", "other.md"], "x.pdf": ["a/n.md"]}
    for keep_old in (True, False):
        for name in ("scan.pdf", "n.md"):
            store.rename(f"a/{name}", f"b/{name}", keep_old=keep_old)
        if keep_old:
            both = store.state["waits"]
            good = set(both) == {"a/scan.pdf", "b/scan.pdf", "x.pdf"} and set(both["x.pdf"]) == {"a/n.md", "b/n.md"}
            ok("70-12-both-names-wait", good and set(store.state["gone"]) == {"a/n.md", "b/n.md"}, store.state)
    waits = store.state["waits"]
    ok("70-12-one-name-waits", waits == {"b/scan.pdf": ["b/n.md", "other.md"], "x.pdf": ["b/n.md"]}, waits)
    ok("70-12-one-is-gone", store.state["gone"] == {"b/n.md": True}, store.state["gone"])
    seen = store.state["seen"]
    ok("70-12-one-has-the-record", set(seen) == {"b/n.md", "b/scan.pdf"} and seen["b/n.md"] == row, seen)


@case
def c70_13_the_number_of_git_calls() -> None:
    calls = []
    for n in (4, 40):
        v = with_local(f"70-13-{n}", *(f"n/{i}.md" for i in range(n)))
        shift(v, "n/0.md", "docs/m.md")
        v.write("docs/m.md", note("private", f"{SECRET}\n{EDIT}"))
        for i in range(n):
            v.write(f"new/{i}.md", f"new {i}\n")
        v.git("add", "-A")
        trace = v.root.parent / "trace"
        r = v.git("commit", "-m", "x", GIT_TRACE=str(trace))
        text = trace.read_text(encoding="utf-8", errors="replace")
        calls.append(sum(" trace: built-in: git " in x for x in text.splitlines()))
        ok(f"70-13-{n}-is-held", asked(v, r.stdout + r.stderr, "docs/m.md", "n/0.md"), r)
    ok("70-13-more-files-start-no-more-git", calls[0] == calls[1] > 0, calls)


@case
def c70_14_names_that_git_quotes() -> None:
    names = ['"q.pdf', "tab\there.pdf", "back\\slash.pdf", _U("caf\\u00e9.pdf")] if not WINDOWS else ["a b.pdf"]
    v = with_local("70-14a", *names, "empty.pdf")
    v.write("empty.pdf", "")
    v.save("x", "--allow-empty")
    store = P.open_store(v.root)
    ids = {name: P.content_id(v.root, name) for name in names}
    ok("70-14-each-name-has-its-id", all(ids[n] in store.ids(n) for n in names), (ids, store.attachments()))
    empty = v.out("hash-object", "empty.pdf").strip()
    ok("70-14-an-empty-file-has-none", empty and empty not in store.ids("empty.pdf"), store.ids("empty.pdf"))
    v.write("blank.md", "")
    said = stays("70-14-an-empty-file", v, *names, up=("blank.md",))
    ok("70-14-an-empty-file-is-no-local-one", "blank.md" not in v.entries(), said)


@case
def c70_14_another_case_of_the_name() -> None:
    v = with_local("70-14b", "Scan.pdf")
    v.write("Scan.pdf", "%PDF " + EDIT)
    shift(v, "Scan.pdf", "between.tmp")
    shift(v, "between.tmp", "scan.pdf")
    said = stays("70-14-another-case", v, "scan.pdf", "Scan.pdf")
    ok("70-14-another-case-is-the-same-place", not question(said) and "No new file" not in said, said)


@case
def c70_14_a_search_that_fails() -> None:
    """An error in the search stops the save, and the next save still asks."""
    v = with_local("70-14c", "scan.pdf")
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "docs/new.pdf")
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import privacy_local as P\n"
        "def boom(*a, **k): raise P.Refused('git broke')\n"
        "P.new_files = boom\nsys.exit(P.main(['--root', sys.argv[2], '--staged']))\n"
    )
    v.git("add", "-A")
    r = run([sys.executable, "-c", code, HERE, v.root], v.root)
    ok("70-14-the-step-ends-with-an-error", r.returncode == 1 and "git broke" in r.stderr, r)
    said = stays("70-14-after-the-error", v, "scan.pdf", "docs/new.pdf")
    ok("70-14-the-next-save-asks", asked(v, said, "docs/new.pdf", "scan.pdf"), said)


TEMPLATE = "## Tasks\n- [ ] first\n"


def replaced(v: Vault, rel: str, text: str) -> None:
    """What an editor or an agent does: a new file takes the place, and the old file number is free."""
    v.write("next.tmp", text)
    (v.root / "next.tmp").replace(v.root / rel)


def ordinary(name: str, v: Vault, said: str, *up: str) -> None:
    """These files are in the last commit, off the list, and no line asks about one."""
    out = [p for p in up if p not in v.files() or p in v.entries()]
    ok(f"{name}-goes-up", not out and not question(said), (out, said))


@case
def c70_15_a_freed_file_number() -> None:
    """Linux gives the number of a deleted file to the next new one."""
    v = with_local("70-15a", "o.md", "scan.pdf", "t.csv")
    for name in ("o.md", "scan.pdf", "t.csv"):
        old = (v.root / name).stat().st_ino
        replaced(v, name, note("local", EDIT) if name == "o.md" else "%PDF " + EDIT)
        for i in range(20):
            v.write(f"new-{name}-{i}.md", f"about {i} and nothing else\n")
            if (v.root / f"new-{name}-{i}.md").stat().st_ino == old:
                break
    new = [p.name for p in sorted(v.root.glob("new-*.md"))]
    ordinary(
        "70-15-a-note-after-a-replaced-file", v, stays("70-15-replaced", v, "o.md", "scan.pdf", up=(new[0],)), *new
    )

    v = with_local("70-15b", "docs/o.md")
    v.write("docs/page.md", note("private", "a page"))
    v.write("docs/o.md", note("local", f"{SECRET}, see [[docs/page]]"))
    v.save()
    tool = [sys.executable, HERE / "vault_move.py", "--tree", v.root, "--lessons-ack", "none: test", "docs", "papers"]
    r = run(tool, v.root)
    v.write("after.md", "after the move\n")
    said = stays("70-15-our-mover", v, "docs/o.md", "papers/o.md")
    ok("70-15-our-mover-ran", r.returncode == 0, r)
    ordinary("70-15-the-files-of-our-mover", v, said, "AI-Agent/config/path-map.json", "after.md", "papers/page.md")


@case
def c70_15_a_number_from_an_older_state_file() -> None:
    v = with_local("70-15c", "o.md", "scan.pdf")
    f = v.root / ".git" / P.STORE / "state.json"
    state = json.loads(f.read_text(encoding="utf-8"))
    for row in state["seen"].values():
        row["file"] = ":".join(row["file"].split(":")[:2])
    f.write_text(json.dumps(state), encoding="utf-8")
    v.write("report.pdf", "%PDF a report")
    ordinary("70-15-an-old-number-is-the-same-file", v, v.save(), "report.pdf")
    f.write_text(json.dumps(state), encoding="utf-8")
    v.write("scan.pdf", "%PDF " + EDIT)
    shift(v, "scan.pdf", "far/new.md")
    v.write("scan.pdf", "%PDF another")
    said = stays("70-15-an-old-number", v, "scan.pdf", "far/new.md")
    ok("70-15-an-old-number-still-finds-it", asked(v, said, "far/new.md", "scan.pdf"), said)
    v = with_local("70-15d", "o.md")
    f = v.root / ".git" / P.STORE / "state.json"
    state = json.loads(f.read_text(encoding="utf-8"))
    number = P.file_number(v.root, "o.md")
    state["seen"]["o.md"]["file"] = ":".join(number.split(":")[:2])
    f.write_text(json.dumps(state), encoding="utf-8")
    v.write("o.md", note("local", EDIT))
    shift(v, "o.md", "docs/m.md")
    stays("70-15-an-old-number-and-a-local-header", v, "o.md", "docs/m.md")
    left = ["docs/m.md", "o.md"] if sys.platform.startswith("linux") else ["docs/m.md"]
    ok("70-15-an-old-number-moves-no-entry", v.entries() == left, (number, v.entries()))
    pairs = {("1:2:7", "1:2:7"): True, ("1:2", "1:2:7"): True, ("1:2:7", "1:2:8"): False, ("1:2", "1:3:7"): False}
    pairs |= {("", "1:2"): False, ("", ""): False, ("1:2:7", ""): False}
    got = {p: P.same_file(*p) for p in pairs}
    ok("70-15-two-numbers", got == pairs, got)


@case
def c70_16_a_line_that_the_backup_has() -> None:
    signs = [
        "a.*[b] (c|d)+ $x ^y \\d",
        "-- -e 'x' \"y\"",
        _U("\\u0645\\u0647\\u0627\\u0645 \\u0627\\u0644\\u064a\\u0648\\u0645"),
    ]
    shared = TEMPLATE + "\n".join([*signs, "long " * 2000]) + "\n"
    for word, end in (("lf", "\n"), ("crlf", "\r\n")):
        v = with_local(f"70-16-{word}")
        v.git("config", "core.autocrlf", "true" if word == "crlf" else "false")
        v.git("config", "grep.lineNumber", "true")
        v.write("o.md", note("local", shared + SECRET).replace("\n", end))
        v.write("other.md", note("private", shared + "about other").replace("\n", end))
        v.save()
        (v.root / "o.md").unlink()
        v.write("new.md", note("private", shared + "about new").replace("\n", end))
        v.write("moved.md", note("private", f"{shared}{SECRET}\n{EDIT}").replace("\n", end))
        said = stays(f"70-16-{word}", v, "o.md", "moved.md", up=("new.md",))
        ok(f"70-16-{word}-an-own-line-is-asked", asked(v, said, "moved.md", "o.md"), said)
        ok(f"70-16-{word}-a-shared-one-is-not", "new.md" not in v.entries(), said)


@case
def c70_16_a_line_that_only_the_local_note_has() -> None:
    """The last commit can still hold the note itself, or an old name of it: that is no other file."""
    for word in ("same-path", "former-path"):
        v = with_local(f"70-16-{word}")
        v.write("n.md", note("private", "a line of the note"))
        v.save()
        v.push()
        v.tool("set", "n.md")
        if word == "former-path":
            store = P.open_store(v.root)
            shift(v, "n.md", "b.md")
            store.rename("n.md", "b.md")
            store.save()
        old = "n.md" if word == "same-path" else "b.md"
        shift(v, old, "docs/m.md", copy=True)
        v.write("docs/m.md", note("private", f"a line of the note\n{EDIT}"))
        said = stays(f"70-16-{word}", v, "docs/m.md", "b.md")
        ok(f"70-16-{word}-is-asked", asked(v, said, "docs/m.md", old), said)
        ok(f"70-16-{word}-leaves-the-commit", "n.md" not in v.files(), v.files())
        ok(f"70-16-{word}-is-not-said-to-leave", "No longer in the backup" not in said, said)


@case
def c70_16_a_renamed_folder_with_one_local_note() -> None:
    """Obsidian renames a folder and writes the new links into each note of it; then the other device pulls."""
    v = with_local("70-16f")
    names = ("costs", "builder", "windows")
    for name in names:
        v.write(f"house/{name}.md", note("private", f"{TEMPLATE}about {name}, see [[house/builder]]"))
    v.write("house/dispute.md", note("local", f"{TEMPLATE}{SECRET}\nsee [[house/costs]]"))
    v.save()
    v.push()
    other = clone(v, "other")
    for name in (*names, "dispute"):
        shift(v, f"house/{name}.md", f"home/{name}.md")
        v.write(f"home/{name}.md", v.read(f"home/{name}.md").replace(b"[[house/", b"[[home/"))
    v.write("home/dispute.md", v.read("home/dispute.md") + EDIT.encode() + b"\n")
    new = tuple(f"home/{name}.md" for name in names)
    said = stays("70-16-a-renamed-folder", v, "house/dispute.md", "home/dispute.md", up=new)
    ordinary("70-16-a-renamed-folder", v, said, *new)
    listed = ["home/dispute.md"] if exact(v) else ["home/dispute.md", "house/dispute.md"]
    ok("70-16-the-local-note-took-its-entry", v.entries() == listed, v.entries())
    r = other.git("pull", "-q")
    there = [p for p in other.files() if "/" in p and not p.startswith("AI-Agent/")]
    ok("70-16-the-other-device-has-its-notes", r.returncode == 0 and sorted(there) == sorted(new), (r, there))


@case
def c70_17_a_new_local_note_that_gets_its_name() -> None:
    v = with_local("70-17a")
    v.write("Untitled.md", note("local", ""))
    v.save()
    v.write("Untitled.md", note("local", f"{SECRET}\n{EDIT}"))
    shift(v, "Untitled.md", "02-Areas/diary.md")
    said = stays("70-17-named", v, "02-Areas/diary.md", "Untitled.md")
    if not exact(v):  # a number alone moves no entry, so the old name stays listed
        ok("70-17-both-names-stay", v.entries() == ["02-Areas/diary.md", "Untitled.md"], v.entries())
        return
    ok("70-17-the-entry-moves", v.entries() == ["02-Areas/diary.md"], v.entries())
    ok("70-17-and-nothing-is-asked", not question(said) and "No new file" not in said, said)
    ok("70-17-no-line-at-each-save", "diary.md" not in v.save("x", "--allow-empty"))
    ok("70-17-its-header-still-counts", not P.open_store(v.root).state["marks"], P.open_store(v.root).state)
    for name in ("call", "shopping"):
        v.write("Untitled.md", note("private", ""))
        ordinary(f"70-17-a-new-note-before-{name}", v, v.save(), "Untitled.md")
        v.write("Untitled.md", note("private", f"about {name}"))
        shift(v, "Untitled.md", f"02-Areas/{name}.md")
        ordinary(f"70-17-{name}", v, v.save(), f"02-Areas/{name}.md")
    v.push()
    ok("70-17-the-local-note-is-nowhere", not v.in_remote("02-Areas/diary.md", EDIT), v.files())


@case
def c70_17_what_does_not_take_an_entry_over() -> None:
    v = with_local("70-17b", "o.md")
    shift(v, "o.md", "docs/m.md")
    v.write("docs/m.md", note("private", f"{SECRET}\n{EDIT}"))
    said = stays("70-17-an-ordinary-header", v, "o.md", "docs/m.md")
    ok("70-17-an-ordinary-header-is-asked", asked(v, said, "docs/m.md", "o.md"), said)
    v = with_local("70-17c", "o.md")
    v.write("docs/m.md", note("local", EDIT))
    (v.root / "o.md").unlink()
    said = stays("70-17-another-local-note", v, "o.md", "docs/m.md")
    ok("70-17-both-stay-listed", v.entries() == ["docs/m.md", "o.md"], v.entries())
    v = with_local("70-17d", marked=("n.md",))
    v.write("n.md", note("local", f"{SECRET}\n{EDIT}"))
    shift(v, "n.md", "docs/m.md")
    v.write("n.md", note("private", EDIT))
    said = stays("70-17-the-old-place-is-taken", v, "n.md", "docs/m.md")
    ok("70-17-the-taken-place-stays-listed", v.entries() == ["docs/m.md", "n.md"], (v.entries(), said))


@case
def c70_17_a_used_number_takes_nothing_over() -> None:
    """A Linux disk without generations: the new local note has the number that the listed file left behind."""
    if not sys.platform.startswith("linux"):
        return
    v = with_local("70-17e", "accounts.csv")
    v.write(
        TOOL,
        f"import sys\nsys.path.insert(0, {HERE.as_posix()!r})\nimport privacy_local as P\n"
        "P.generation = lambda file: ''\nsys.exit(P.main(sys.argv[1:]))\n",
    )
    v.save()
    number = P.open_store(v.root).state["seen"]["accounts.csv"]["file"]
    ok("70-17-the-record-has-no-generation", number.count(":") == 1, number)
    shutil.copyfile(v.root / "accounts.csv", v.root / "accounts2.csv")
    v.write("accounts2.csv", v.read("accounts2.csv") + EDIT.encode())
    v.write("accounts.csv", note("local", "a fresh note"))
    shift(v, "accounts.csv", "docs/fresh.md")
    said = stays("70-17-a-used-number", v, "accounts.csv", "accounts2.csv", "docs/fresh.md")
    ok("70-17-a-used-number-is-asked", asked(v, said, "accounts2.csv", "accounts.csv"), said)
    want = ["accounts.csv", "accounts2.csv", "docs/fresh.md"]
    ok("70-17-a-used-number-moves-no-entry", v.entries() == want, v.entries())


@case
def c70_18_a_held_file_and_its_old_path() -> None:
    v = with_local("70-18", "scan.pdf")
    v.write("costs.pdf", "%PDF the costs of the house\n" + "row\n" * 50)
    v.write("plain.md", note("private", "an ordinary note"))
    v.save()
    v.push()
    shift(v, "scan.pdf", "../away")
    shift(v, "costs.pdf", "home/costs-2.pdf")
    v.write("home/costs-2.pdf", v.read("home/costs-2.pdf") + b"one more row\n")
    shift(v, "plain.md", "home/plain.md")
    said = v.save()
    line = [x for x in said.splitlines() if "No longer in the backup" in x]
    ok("70-18-the-save-says-it", len(line) == 1 and "costs.pdf" in line[0] and "home/costs-2.pdf" in line[0], said)
    ok("70-18-no-word-about-the-others", line and "plain.md" not in line[0] and "scan.pdf" not in line[0], line)
    ok("70-18-the-session-start-says-it-too", any("No longer in the backup" in x for x in P.session_lines(v.root)))
    ok("70-18-it-is-said-once", "No longer in the backup" not in v.save("x", "--allow-empty"))
    v.tool("unset", "home/costs-2.pdf")
    said = stays("70-18-after-the-answer", v, "scan.pdf", up=("home/costs-2.pdf", "home/plain.md"))


@case
def c70_18_a_file_that_the_other_device_deleted() -> None:
    """The commit that finishes a merge deletes it too, and that is no rename of this device."""
    text = "%PDF the costs of the house\n" + "row\n" * 50
    v = with_local("70-18b", "scan.pdf")
    v.write("costs.pdf", text)
    v.save()
    v.push()
    other = clone(v, "other")
    (other.root / "costs.pdf").unlink()
    other.write("plan.md", note("private", "the plan of the other device"))
    other.save()
    other.push()
    v.write("plan.md", note("private", "the plan of this device"))
    v.save()
    pull = v.git("pull", "-q")
    v.write("scan.pdf", text + EDIT)
    shift(v, "scan.pdf", "docs/new.pdf")
    v.write("plan.md", note("private", "both plans"))
    said = stays("70-18-a-merge", v, "scan.pdf", "docs/new.pdf")
    ok("70-18-a-merge-is-asked", pull.returncode != 0 and asked(v, said, "docs/new.pdf", "scan.pdf"), (pull, said))
    ok("70-18-a-merge-names-no-old-path", "No longer in the backup" not in said, said)


def exact(v: Vault) -> bool:
    """The file numbers of this disk are never used twice: another system than Linux, or a disk with generations."""
    return not sys.platform.startswith("linux") or P.file_number(v.root, "plan.md").count(":") == 2


@case
def c70_19_a_value_typed_back() -> None:
    """A session start takes a note off the list only when it is the very file that the last save recorded."""
    v = with_local("70-19a", "o.md", "r.md")
    v.write("o.md", note("private", "ordinary now"))
    said = P.session_lines(v.root)
    ok("70-19-the-same-file-leaves", v.entries() == ["r.md"] and any("o.md" in x for x in said), (v.entries(), said))
    shift(v, "r.md", "docs/m.md")
    v.write("docs/m.md", note("private", f"{SECRET}\n{EDIT}"))
    v.write("r.md", note("private", "a new note"))
    said = P.session_lines(v.root)
    ok("70-19-another-file-waits-for-the-save", v.entries() == ["r.md"], (v.entries(), said))
    said = stays("70-19", v, "docs/m.md", up=("o.md", "r.md"))
    ok("70-19-the-moved-note-is-asked", asked(v, said, "docs/m.md", "r.md"), said)


@case
def c70_19_the_file_that_a_command_concerns() -> None:
    """`unset` for the local path is offered only when another file is there, and never for the local file itself."""
    offer = f"{P.COMMAND} unset "
    v = with_local("70-19b", "scan.pdf", "t.csv", "u.csv")
    for name in ("scan.pdf", "t.csv"):
        shift(v, name, "docs/" + name)
        v.write("docs/" + name, "%PDF " + EDIT)
    v.write("scan.pdf", "%PDF another scan")
    v.write("t.csv", OLD_WAY + "t.csv")
    said = stays("70-19-taken", v, "docs/scan.pdf", "docs/t.csv", "scan.pdf", "t.csv")
    lines = {name: next((x for x in question(said) if f"docs/{name}: " in x), "") for name in ("scan.pdf", "t.csv")}
    ok("70-19-another-file-there-is-offered", (offer + "scan.pdf`" in lines["scan.pdf"]) == exact(v), lines)
    ok("70-19-the-local-text-there-is-not", lines["t.csv"] and offer + "t.csv`" not in lines["t.csv"], lines)
    ok("70-19-the-line-says-which", all(f"not {n}, which is still local" in lines[n] for n in lines if n == "t.csv"))
    again = v.save("x", "--allow-empty")
    ok("70-19-the-next-save-says-the-same", all(x in again for x in lines.values()), (lines, again))

    v = with_local("70-19c", "scan.pdf")
    before = v.read("scan.pdf")
    (v.root / "scan.pdf").unlink()
    v.write("report.pdf", "%PDF a report")
    v.save()
    v.write("scan.pdf", before)
    said = stays("70-19-put-back", v, "scan.pdf", "report.pdf")
    ok("70-19-put-back-is-not-offered", question(said) and offer + "scan.pdf`" not in said.split("is back at")[0], said)
    line = next(iter(question(said)), "")
    ok(
        "70-19-put-back-is-named",
        offer + "scan.pdf`" not in line and "not scan.pdf, which is still local" in line,
        line,
    )

    v = with_local("70-19d", marked=("n.md",))
    shift(v, "n.md", "docs/m.md")
    v.write("docs/m.md", note("private", EDIT))
    v.write("n.md", note("local", "another local note"))
    line = next(iter(question(v.save())), "")
    ok("70-19-a-note-that-says-local-is-not-offered", "docs/m.md" in line and offer + "n.md`" not in line, line)

    v = with_local("70-19e", "a.pdf", "b.pdf")
    for name in ("a.pdf", "b.pdf"):
        v.write(name, "%PDF " + EDIT + name)
        shift(v, name, "docs/" + name)
    said = v.save()
    ok("70-19-the-others-still-need-an-answer", "for each of the others" in said, said)

    store = P.open_store(v.root)
    v.write("other.pdf", "%PDF other")
    used, new = P.Place("other.pdf", False, "1:2", frozenset()), P.NewFile("new.pdf", "1:2", frozenset(), False)
    ok("70-19-a-number-that-linux-may-reuse", P.other_file(store, used, new) != sys.platform.startswith("linux"))
    whole = P.other_file(store, used._replace(file="1:2:3"), new._replace(file="1:2:3"))
    ok("70-19-a-whole-number", whole and not P.other_file(store, used._replace(file="1:2:3"), new))
    store.state["taken"] = ["a.pdf", "b.pdf"]
    store.rename("a.pdf", "c.pdf")
    store.leave("b.pdf")
    ok("70-19-the-mark-follows-the-entry", store.state["taken"] == ["c.pdf"], store.state["taken"])


SIGNS = {"le": b"\xff\xfe", "be": b"\xfe\xff"}


def in_utf16(text: str) -> dict:
    """{name: bytes} of the text in both byte orders, with the mark at its start and without it."""
    found = {order: sign + text.encode(f"utf-16-{order}") for order, sign in SIGNS.items()}
    return found | {f"{order}-no-mark": text.encode(f"utf-16-{order}") for order in SIGNS}


def unread_notes() -> dict:
    """{name: bytes} of files that `set` cannot write into: UTF-16 with neither a mark nor properties, UTF-32, a text
    with zero bytes and no properties, and a picture with a note's name."""
    plain = f"# Trip\r\n{SECRET}\r\n"
    found = {f"plain-{order}-no-mark": plain.encode(f"utf-16-{order}") for order in SIGNS}
    for order in SIGNS:
        found[f"utf32-{order}"] = ("\ufeff" + note(None).replace("\n", "\r\n")).encode(f"utf-32-{order}")
    found["zero-bytes"] = plain.encode() + b"\x00" * 4
    return {**found, "picture": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00"}


@case
def c90_set_holds_a_note_it_cannot_read_by_the_list() -> None:
    v = vault("c90a")
    notes = {f"my notes/{name}.md": data for name, data in unread_notes().items()}
    for rel, data in notes.items():
        v.write(rel, data)
    for rel, data in notes.items():
        r, name = v.tool("set", rel), Path(rel).stem
        held = r.returncode == 0 and rel in v.entries()
        ok(f"90-01-set-holds-{name}", held and v.read(rel) == data, (r, v.entries(), v.read(rel)[:60]))
        line = next((x for x in r.stdout.splitlines() if "by the list" in x), "")
        told = all(w in line for w in (rel, "No mark was written", "UTF-8", "VS Code", f"set '{rel}'", "again"))
        ok(f"90-03-the-line-says-so-{name}", told and not r.stderr, r)
    v.write("other.md", "goes up\n")
    said = v.save()
    ok("90-02-the-next-save-leaves-them-out", all(v.kept(rel, data) for rel, data in notes.items()), said)
    r = v.push()
    up = [p for p in v.files() if p.startswith("my notes/")]
    ok("90-02-and-the-rest-goes-up", r.returncode == 0 and "other.md" in v.files() and not up, (up, r))
    rel = "my notes/plain-le-no-mark.md"
    v.write(rel, notes[rel].decode("utf-16-le"))
    r = v.tool("set", rel)
    want = b"---\r\nprivacy: local\r\n---\r\n" + notes[rel].decode("utf-16-le").encode()
    good = r.returncode == 0 and v.read(rel) == want and rel in v.entries() and "by the list" not in r.stdout
    ok("90-06-saved-as-utf-8-it-gets-the-mark", good, (r, v.read(rel)))


def marked(v: Vault, rel: str) -> bool:
    """The state holds the note until a command says otherwise."""
    return rel in P.open_store(v.root).state["marks"]


@case
def c90_saved_as_utf8_it_stays_until_a_command() -> None:
    """The person follows our line, and the backup saves twice before they run `set` again."""
    for tag, last in (("set", "set"), ("unset", "unset")):
        v = vault(f"c90f-{tag}")
        rel, text = "n.md", f"# Trip\n{SECRET}\n"
        v.write(rel, text.encode("utf-16-le"))
        v.tool("set", rel)
        ok(f"90-06-held-by-a-command-{tag}", marked(v, rel), v.entries())
        v.write(rel, text)
        for turn in ("1", "2"):
            v.write("other.md", f"save {turn}\n")
            v.save()
            v.push()
        held = v.entries() == [rel] and marked(v, rel) and "other.md" in v.files() and not v.in_remote()
        ok(f"90-06-two-saves-upload-nothing-{tag}", held, (v.entries(), v.files()))
        r = v.tool(last, rel)
        ok(f"90-06-{tag}-leaves-no-old-answer", r.returncode == 0 and not marked(v, rel), r)
        if last == "set":
            ok("90-06-set-writes-the-mark", b"privacy: local" in v.read(rel) and v.entries() == [rel], v.read(rel))
            v.write(rel, v.read(rel).replace(b"privacy: local", b"privacy: private"))
        for turn in ("3", "4"):  # a changed header frees the note at one save, and it goes up with the next
            v.write("other.md", f"save {turn}\n")
            v.save()
            v.push()
        ok(f"90-06-after-{tag}-the-note-decides", v.entries() == [] and v.in_remote(), v.entries())


@case
def c90_unset_frees_a_note_it_cannot_read() -> None:
    v = vault("c90b")
    notes = {f"{name}.md": data for name, data in unread_notes().items()}
    for rel, data in notes.items():
        v.write(rel, data)
        v.tool("set", rel)
    v.save()
    r = v.tool("unset", *notes)
    same = all(v.read(rel) == data for rel, data in notes.items())
    ok("90-04-unset-writes-nothing", r.returncode == 0 and same and v.entries() == [], (r, v.entries()))
    said = v.save()
    ok("90-04-the-next-save-takes-them-in", set(notes) <= set(v.files()), said)


@case
def c90_unset_frees_a_note_that_says_local_in_utf16() -> None:
    v = vault("c90c")
    for name, wide in in_utf16(note("local")).items():
        for given in (("n.md",), ("good.md", "n.md")):
            for rel, data in {"good.md": note("local"), "n.md": wide}.items():
                v.write(rel, data)
                v.tool("set", rel)
            r, tag = v.tool("unset", *given), f"{name}-{len(given)}"
            freed = v.read("n.md") == in_utf16(note("private"))[name] and "n.md" not in v.entries()
            ok(f"90-04-freed-{tag}", r.returncode == 0 and freed, (r, v.entries(), v.read("n.md")))
            ok(f"90-04-the-other-too-{tag}", ("good.md" in v.entries()) == (len(given) == 1), v.entries())


@case
def c90_zero_bytes_below_readable_properties() -> None:
    v = vault("c90d")
    text = note("private").encode() + b"\x00\x00end\n"
    v.write("n.md", text)
    r = v.tool("set", "n.md")
    want = text.replace(b"privacy: private", b"privacy: local")
    ok("90-05-set-writes-as-before", r.returncode == 0 and v.read("n.md") == want, (r, v.read("n.md")))
    r = v.tool("unset", "n.md")
    ok("90-05-unset-writes-as-before", r.returncode == 0 and v.read("n.md") == text, (r, v.read("n.md")))


@case
def c90_an_odd_byte_is_no_reason_to_refuse() -> None:
    v = vault("c90e")
    data = v.write("n.md", b"# caf\xe9\n")
    r = v.tool("set", "n.md")
    ok("90-05-set-keeps-the-odd-byte", r.returncode == 0 and v.read("n.md") == b"---\nprivacy: local\n---\n" + data, r)
    r = v.tool("unset", "n.md")
    want = b"---\nprivacy: private\n---\n" + data
    ok("90-05-unset-keeps-the-odd-byte", r.returncode == 0 and v.read("n.md") == want, (r, v.read("n.md")))


# ---- SHW-T83: a local note in UTF-16 -------------------------------------------------------------------------------
ARABIC = _U(r"\u0632\u064a\u0627\u0631\u0629 \u0627\u0644\u0637\u0628\u064a\u0628")


def told_wide(said: str, rel: str) -> int:
    """How often `said` tells the person to save this note as UTF-8."""
    words = (f"{rel} is saved as UTF-16", "cannot read its properties", "Save it as UTF-8", "Notepad or VS Code")
    return sum(all(w in line for w in words) for line in said.splitlines())


def save_as_before(v: Vault) -> None:
    """A commit from a vault whose privacy step does not know UTF-16: the step passes without a look."""
    v.write(TOOL, STUB)
    v.save("before the update")
    v.write(TOOL, WAY["text"])


@case
def c83_01_a_utf16_note_stays_out_of_the_commit() -> None:
    v = vault("c83-01")
    v.write(TOOL, START)
    folders = ("my-notes", "00-Inbox")
    notes = {f"{f}/u-{n}.md": b for f in folders for n, b in in_utf16(note("local", f"{SECRET}\n{ARABIC}")).items()}
    for rel, data in notes.items():
        v.write(rel, data)
    v.write("00-Inbox/plan.md", note("private", "an ordinary plan"))
    first = v.save()
    r = v.push()
    for rel, data in notes.items():
        ok(f"83-01-kept-{rel}", v.kept(rel, data) and rel in v.entries() and not v.in_remote(rel), (first, r))
        ok(f"83-07-the-line-comes-with-the-first-save-{rel}", told_wide(first, rel) == 1, first)
    up = "text" in v.in_remote("", "an ordinary plan")
    ok("83-01-the-rest-goes-up", "rc=0" in first and r.returncode == 0 and up, (first, r))
    v.write("00-Inbox/plan.md", note("private", "another plan"))
    v.write("own.md", note("local", "in UTF-8"))
    said = v.save()
    ok("83-07-the-next-save-says-nothing-of-it", "rc=0" in said and "UTF-16" not in said, said)
    ok("83-07-nor-of-a-note-in-utf-8", "own.md stays" in said, said)


@case
def c83_02_the_value_is_read_as_in_utf8() -> None:
    v = vault("c83-02")
    local = {
        "case": note("Local"),
        "list": "---\nprivacy:\n  - local\n---\nx\n",
        "flow-list": note("[private, local]"),
        "bad-yaml": "---\ntitle: a: b: [\nprivacy: my local one\n---\nx\n",
        "not-closed": "---\nprivacy: local\n\ntext\n",
        "old-mac": note("local").replace("\n", "\r"),
    }
    names = {f"{word}-{n}.md": b for word, text in local.items() for n, b in in_utf16(text).items()}
    for rel, data in names.items():
        v.write(rel, data)
    said = v.save()
    for rel, data in names.items():
        ok(f"83-02-{rel}", v.kept(rel, data) and rel in v.entries(), said)


@case
def c83_03_an_unpushed_commit_from_before() -> None:
    for name, data in in_utf16(note("local")).items():
        v, rel = vault(f"c83-03-{name}"), f"u-{name}.md"
        v.write(rel, data)
        save_as_before(v)
        ok(f"83-03-the-old-commit-holds-it-{name}", rel in v.files(), v.files())
        refused_then_clean(f"83-03-{name}", v, rel)
        every = subprocess.run(
            ["git", "cat-file", "--batch", "--batch-all-objects"], cwd=v.bare, capture_output=True, env=ENV, check=True
        ).stdout
        held = [code for code in ("utf-8", "utf-16-le", "utf-16-be") if SECRET.encode(code) in every]
        ok(f"83-03-no-object-of-the-remote-holds-it-{name}", not held and v.read(rel) == data, held)


@case
def c83_04_a_note_that_a_pull_brought() -> None:
    v = vault("c83-04")
    mate, notes = clone(v, "mate"), {f"u-{n}.md": b for n, b in in_utf16(note("local")).items()}
    for rel, data in notes.items():
        mate.write(rel, data)
    mate.save()
    mate.push()
    pulled = v.git("pull", "-q")
    ok("83-04-the-pull-brought-them", set(notes) <= set(v.files()), pulled)
    ok("83-04-the-search-sees-them-in-the-remote", v.in_remote("u-le.md") == ["text", "path"], v.in_remote("u-le.md"))
    v.write("plan.md", "a plan\n")
    said = v.save()
    for rel, data in notes.items():
        ok(f"83-04-out-of-git-and-on-the-disk-{rel}", v.kept(rel, data) and told_wide(said, rel) == 1, said)
    ok("83-04-the-rest-is-saved", "rc=0" in said and "plan.md" in v.files(), said)


@case
def c83_05_set_and_unset_in_the_notes_own_encoding() -> None:
    v = vault("c83-05")
    body = f"# {ARABIC}\r\n{SECRET} \U0001f600\r\n"
    props, bare = f"---\r\ntype: note\r\n{{}}---\r\n{body}", f"---\r\n{{}}---\r\n{body}"
    ways = {f"props-{n}": (n, props.format(""), props) for n in in_utf16("")}
    ways |= {f"plain-{n}": (n, body, bare) for n in SIGNS}
    ways["arabic-one-line"] = ("le", ARABIC, f"---{os.linesep}{{}}---{os.linesep}{ARABIC}")
    for name, (code, before, after) in ways.items():
        rel, end = f"{name}.md", "\r\n" if "\r\n" in before else os.linesep
        v.write(rel, in_utf16(before)[code])
        for command, value in (("set", "local"), ("unset", "private")):
            r = v.tool(command, rel)
            want = in_utf16(after.format(f"privacy: {value}{end}"))[code]
            good = r.returncode == 0 and v.read(rel) == want and (rel in v.entries()) == (command == "set")
            ok(f"83-05-{command}-{name}", good, (r, v.read(rel)))
            ok(f"83-07-the-line-after-{command}-{name}", told_wide(r.stdout, rel) == (command == "set"), r.stdout)


@case
def c83_06_what_stands_at_the_end_stops_nothing() -> None:
    v = vault("c83-06")
    v.write("good.md", note("local"))
    v.tool("set", "good.md")
    ends = {"odd-byte": b"x", "arabic-in-utf-8": f"{ARABIC} 1\n".encode()}
    names = {f"{word}-{order}.md": (order, end) for word, end in ends.items() for order in SIGNS}
    for rel, (order, end) in names.items():
        v.write(rel, in_utf16(note(None))[order] + end)
        r = v.tool("set", rel)
        want = in_utf16(note("x").replace("privacy: x", "privacy: local"))[order] + end
        ok(f"83-06-set-{rel}", r.returncode == 0 and v.read(rel) == want and rel in v.entries(), (r, v.read(rel)))
    r = v.tool("unset", "good.md", *names)
    same = [rel for rel, (order, end) in names.items() if v.read(rel) != in_utf16(note("private"))[order] + end]
    ok("83-06-unset-with-a-second-note", r.returncode == 0 and not same and v.entries() == [], (r, same))
    chance = random.Random(83)
    wrong = []
    for _ in range(3000):
        order, end = chance.choice(list(SIGNS)), chance.randbytes(chance.randrange(40))
        there = P.with_value(in_utf16(note(None))[order] + end, "local")
        if there != in_utf16(note("local"))[order] + end or P.read_header(there).state != "local":
            wrong.append((order, end))
    ok("83-06-any-bytes-at-the-end-come-back", not wrong, wrong[:3])


@case
def c83_08_moved_and_edited_by_hand() -> None:
    text = note(None, f"{SECRET}\n{EDIT}").replace("# A note\n", "")
    for name, first, then in (
        ("utf-8", note("local").encode(), text.encode()),
        ("le", in_utf16(note("local"))["le"], in_utf16(text)["le"]),
        ("be-no-mark", in_utf16(note("local"))["be-no-mark"], in_utf16(text)["be-no-mark"]),
        ("saved-as-utf-8", in_utf16(note("local"))["le"], text.encode()),
    ):
        v = vault(f"c83-08-{name}")
        v.write("plan.md", note("private", PLAN))  # known before the move, so the save does not ask about it
        v.write("n.md", first)
        v.save()
        v.push()
        v.write("docs/m.md", then)
        (v.root / "n.md").unlink()
        said = stays(f"83-08-{name}", v, "n.md", "docs/m.md")
        ok(f"83-08-{name}-is-asked", asked(v, said, "docs/m.md", "n.md"), said)


# Git Bash's own line, not the hook's. All its shells share one /tmp, the temp folder of whichever started first, and
# run_tests.py removes that folder when its suite ends.
GIT_BASH_TMP = "bash.exe: warning: could not find /tmp, please create!"


def telling_words(said: str) -> list:
    """The words of a message in what a save or a push said, without that one line."""
    lines = [x for x in said.splitlines() if x != GIT_BASH_TMP or os.name != "nt"]
    return [w for w in ("GitHub", "UTF-", "privacy", "warning", "error") if w in "\n".join(lines)]


@case
def c83_11_other_files_go_up_without_a_word() -> None:
    v = vault("c83-11")
    files = {f"wide-{n}.md": b for n, b in in_utf16(note(None, "an ordinary text")).items()}
    files |= {f"plain-{n}.md": b for n, b in in_utf16("# Trip\n\nprivacy: local\n").items()}
    files |= {"x.md": unread_notes()["picture"], "empty.md": b"", "utf32.md": unread_notes()["utf32-le"]}
    for rel, data in files.items():
        v.write(rel, data)
    for turn in ("first", "second"):
        v.write("plan.md", f"{turn}\n")
        said = v.save()
        r = v.push()
        words = telling_words(said + r.stdout + r.stderr)
        ok(f"83-11-nothing-is-said-{turn}", "rc=0" in said and r.returncode == 0 and not words, (words, said, r))
    others = (GIT_BASH_TMP.replace("/tmp", "/x"), f"{GIT_BASH_TMP} And more", "warning: LF will be replaced")
    ok("83-11-any-other-warning-counts", all(telling_words(f"{GIT_BASH_TMP}\n{x}\n") == ["warning"] for x in others))
    ok("83-11-all-are-saved", set(files) <= set(v.files()) and v.entries() == [], v.files())
    ok("83-11-the-search-sees-utf-16-in-the-remote", "text" in v.in_remote("", "an ordinary text"))


@case
def c83_12_a_note_is_read_once() -> None:
    v = vault("c83-12")
    v.write("a.md", in_utf16(note(None))["le"])
    v.write("same.md", note(None))
    v.save()
    store, file = P.open_store(v.root), v.root / ".git/stratum-local/searched.json"
    read: list = []

    def counted(root: Path, oids: set) -> list:
        read.append(len(oids))
        return list(P.blobs(root, oids))

    look = types.FunctionType(P.notes_in_utf16.__code__, {**vars(P), "blobs": counted})  # other cases run beside it
    held = len([p for p in v.files() if p.endswith(".md")])
    file.unlink()  # the answer that the save left
    first, again = look(store, ["*.md"]), look(store, ["*.md"])
    ok("83-12-then-only-the-one-in-utf-16", first == again == ["a.md"] and read == [held, 1], (first, again, read))
    v.write("b.md", in_utf16(note("local"))["be-no-mark"])
    v.write("same.md", in_utf16(note("local"))["be"])
    v.git("add", "-f", "b.md", "same.md")
    found = look(store, ["*.md"])
    ok("83-12-another-content-is-read", found == ["a.md", "b.md", "same.md"] and read[-1] == 3, (found, read))
    whole = json.loads(file.read_bytes())
    every = {row.split()[1] for row in v.git("ls-files", "-s").stdout.splitlines()}
    older = json.dumps({"script": "another version", "not in utf-16": sorted(every)}).encode()
    for name, bad in (
        ("no-json", b"{not json"),
        ("a-list", b"[]"),
        ("another-key", b'{"index": 1}'),
        ("no-text", b"\xff"),
        ("too-deep", b"[" * 200_000),
        ("another-version", older),
    ):
        file.write_bytes(bad)
        ok(f"83-12-no-answer-{name}", look(store, ["*.md"]) == found, name)
    file.write_bytes(json.dumps({**whole, "not in utf-16": sorted(every)}).encode())
    ok("83-12-control-the-answer-is-used", look(store, ["*.md"]) == [], file.read_bytes()[:200])
    file.unlink()
    local = v.out("rev-parse", ":b.md").strip()

    def without_one(root: Path, oids: set) -> list:
        return [pair for pair in P.blobs(root, oids) if pair[0] != local]

    lent = {**vars(P), "blobs": without_one}  # git does not hold the object of b.md yet
    ok(
        "83-12-what-git-does-not-return-may-be-one",
        types.FunctionType(look.__code__, lent)(store, ["*.md"]) == found,
        found,
    )
    ok("83-12-and-is-asked-again", look(store, ["*.md"]) == found, found)
    file.unlink()
    file.mkdir()  # nothing can be written there
    ok("83-12-an-answer-that-cannot-be-kept", look(store, ["*.md"]) == found, found)


@case
def c83_15_the_step_is_broken_and_git_alone_answers() -> None:
    broken = "import sys\nprint('ImportError: no module named yaml', file=sys.stderr)\nsys.exit(1)\n"
    folder = f"my notes/{ARABIC}"
    files = {f"{folder} {n}.md": b for n, b in in_utf16(note("local")).items()}
    files |= {
        "U.MARKDOWN": in_utf16(note("local"))["le"],
        "one-return.md": b"# A\rb\n",
        "x.md": unread_notes()["picture"],
    }
    for i, (rel, data) in enumerate(files.items()):
        new, held = vault(f"c83-15-new-{i}"), vault(f"c83-15-held-{i}")
        new.write(TOOL, broken)
        new.write(rel, data)
        said = new.save()
        line = f"{rel}: git does not read this file as plain text"
        fits = line in said and "has, or may have, files" in said and "is marked" not in said
        ok(f"83-15-the-commit-stops-{i}", "rc=1" in said and not new.ever(rel) and fits, said)
        held.write(rel, data)
        save_as_before(held)
        held.write(TOOL, broken)
        r = held.push()
        stopped = r.returncode != 0 and not held.in_remote(rel, "") and line in r.stderr
        ok(f"83-15-the-push-stops-{i}", stopped and rel in held.files(), r)
    v = vault("c83-15-plain")
    v.write(TOOL, broken)
    for rel, text in {f"{folder}.md": note(None), "crlf.md": note(None).replace("\n", "\r\n"), "e.md": ""}.items():
        v.write(rel, text)
    v.write("scan.pdf", b"%PDF\x00")
    said, r = v.save(), v.push()
    ok(
        "83-15-with-plain-notes-both-go-on",
        "rc=0" in said and r.returncode == 0 and "plain text" not in said,
        (said, r),
    )
    library = (HOOKS / "stratum-hooklib.sh").as_posix()
    fails = 'git() { case " $* " in *" ls-files "*) return 128 ;; esac; command git "$@"; }; '
    for word, first, want in (("fails", fails, 0), ("answers", "", 1)):
        for when in ("commit", "push"):
            r = run(["sh", "-c", f'. "{library}"; {first}stratum_has_local {when}'], v.root)
            ok(f"83-15-git-{word}-at-a-{when}", r.returncode == want, r)


# ---- which file is this release's hook (SHW-T61) -------------------------------------------------------------------
CALLING = 'python3 AI-Agent/scripts/privacy_local.py --staged "$@" || exit 1\n'
OF_RELEASE = f"#!/bin/sh\n# this release\n{CALLING}# a later step\n"
OF_OTHER = f"#!/bin/sh\n# another release\n{CALLING}"  # it calls the privacy step and lacks the later one
OF_MEMBER = f"#!/bin/sh\n# my own line\n{CALLING}"
NOT_CALLING = "#!/bin/sh\n# my own hook\nexit 0\n"
LIBRARY_NOW, LIBRARY_BEFORE = (f"{P.LIBRARY_GUARD}() {{ :; }}\n# {word}\n" for word in ("now", "before"))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def tree_61(name: str, own: dict, parked: dict, listed: dict | str | None, record: dict | None) -> Path:
    """A member's vault: its hooks, the files put aside, and the two lists of hashes (a text stands as it is)."""
    root = TMP / f"t61-{name}"
    texts = {f".githooks/{n}": text for n, text in own.items()}
    texts |= {f".vault-release/conflicts/.githooks/{n}.upstream": text for n, text in parked.items()}
    if listed is not None:
        files = {f".githooks/{n}": {"sha256": sha(x)} for n, x in listed.items()} if isinstance(listed, dict) else {}
        texts["release_manifest.json"] = json.dumps({"files": files}) if files else str(listed)
    if record is not None:
        texts[".vault-release/installed.json"] = json.dumps(
            {"files": {f".githooks/{n}": sha(x) for n, x in record.items()}}
        )
    (root / ".githooks").mkdir(parents=True)
    for rel, text in texts.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="")
    return root


# (case, the hook in place, the file put aside, the root's list, the record, what is found)
HOOK_61 = (
    ("an-edited-hook-that-calls-the-step", OF_MEMBER, OF_RELEASE, OF_RELEASE, OF_OTHER, "parked"),
    ("the-doctors-line-at-the-release-before", OF_OTHER, OF_RELEASE, OF_RELEASE, OF_MEMBER, "parked"),
    ("back-to-the-releases-file", OF_RELEASE, OF_OTHER, OF_RELEASE, OF_RELEASE, "in place"),
    ("only-the-record", OF_RELEASE, OF_OTHER, None, OF_RELEASE, "in place"),
    ("only-the-record-and-a-parked-file", OF_MEMBER, OF_RELEASE, None, OF_RELEASE, "parked"),
    ("the-roots-list-wins", OF_OTHER, OF_RELEASE, OF_RELEASE, OF_OTHER, "parked"),
    ("edited-after-the-last-update", OF_MEMBER, None, OF_RELEASE, OF_RELEASE, "unlisted"),
    ("edited-and-no-record", OF_MEMBER, OF_OTHER, OF_RELEASE, None, "unlisted"),
    ("no-list-at-all", OF_MEMBER, OF_RELEASE, None, None, "unlisted"),
    ("edited-and-it-does-not-call-the-step", NOT_CALLING, OF_OTHER, OF_RELEASE, OF_RELEASE, ""),
    ("after-an-undone-update", OF_MEMBER, OF_OTHER, OF_RELEASE, OF_OTHER, ""),
    ("the-parked-file-is-gone", OF_MEMBER, None, OF_RELEASE, OF_OTHER, ""),
    ("the-hook-is-gone", None, OF_RELEASE, OF_RELEASE, OF_RELEASE, "parked"),
    ("both-are-gone", None, None, OF_RELEASE, OF_RELEASE, ""),
)


@case
def t61_the_hook_of_this_release() -> None:
    for name, own, parked, listed, record, want in HOOK_61:
        texts = [{} if text is None else {"pre-commit": text} for text in (own, parked)]
        lists = [None if text is None else {"pre-commit": text} for text in (listed, record)]
        root = tree_61(name, *texts, *lists)
        got = P.release_hook(root, "pre-commit")
        place = {"parked": root / P.PARKED.format("pre-commit"), "": None}.get(want, root / ".githooks/pre-commit")
        ok(f"T61-{name}", (got.file, got.how) == (place, want), got)


@case
def t61_a_list_that_cannot_be_read() -> None:
    texts = ("", "{", "[]", "null", '{"files": []}', '{"files": {".githooks/pre-commit": 7}}', "[" * 100000, "\0\udcff")
    for n, text in enumerate(texts):
        root = tree_61(
            f"list-{n}", {"pre-commit": OF_OTHER}, {"pre-commit": OF_RELEASE}, None, {"pre-commit": OF_RELEASE}
        )
        (root / "release_manifest.json").write_bytes(text.encode("utf-8", "surrogateescape"))
        got = P.release_hook(root, "pre-commit")
        ok(f"T61-a-list-that-cannot-be-read-{n}-leaves-the-record", got.how == "parked", got)
        (root / ".vault-release/installed.json").write_bytes(text.encode("utf-8", "surrogateescape"))
        got = P.release_hook(root, "pre-commit")
        ok(f"T61-two-lists-that-cannot-be-read-{n}-raise-nothing", got.how == "unlisted", got)


@case
def t61_the_library_alone_was_edited() -> None:
    now = {"pre-commit": OF_RELEASE, P.LIBRARY: LIBRARY_NOW}
    own = {"pre-commit": OF_RELEASE, P.LIBRARY: LIBRARY_BEFORE}
    root = tree_61("library", own, {P.LIBRARY: LIBRARY_NOW}, now, now)
    absent, in_place = P.copy_release_hooks(root, root / "copy")
    got = {name: (root / "copy" / name).read_text(encoding="utf-8") for name in now}
    ok("T61-the-parked-library-and-the-hook-in-place", got == now and not in_place, (got, in_place))
    ok("T61-what-is-not-here-is-named", absent == ["pre-push", "commit-msg"], absent)
    ok("T61-a-copied-file-can-run", os.access(root / "copy/pre-commit", os.X_OK))
    (root / P.PARKED.format(P.LIBRARY)).unlink()
    got = P.release_hook(root, P.LIBRARY)
    ok("T61-a-library-is-known-by-its-guard", got.how == "unlisted", got)
    (root / ".githooks" / P.LIBRARY).write_text("own=1\n", encoding="utf-8")
    ok("T61-a-library-without-its-guard-is-none", P.release_hook(root, P.LIBRARY).file is None)


@case
def t61_the_mother_vault() -> None:
    root = tree_61("mother", {"pre-commit": OF_MEMBER}, {"pre-commit": OF_OTHER}, {"pre-commit": OF_MEMBER}, None)
    file = root / P.OVERLAY_HOOKS / "pre-commit"
    file.parent.mkdir(parents=True)
    file.write_text(OF_RELEASE, encoding="utf-8")
    ok("T61-the-mother-vault-has-the-overlays-file", P.release_hook(root, "pre-commit") == (file, "overlay"))
    ok("T61-the-mother-vault-has-no-list", P.release_hash(root, "pre-commit") == "")


# ---- SHW-T71: the ways that a moved local file could still go up ----------------------------------------------------
LONG = "the doctor wants another visit in spring"
MINE = "words that I wrote myself today"


def go(v: Vault, word: str = "") -> str:
    """One save with an ordinary change, and a push that has to pass. What the save said."""
    v.write("plan.md", note("private", f"{PLAN} {word} {len(v.out('log', '--format=%h'))}"))
    said, r = v.save(), v.push()
    ok(f"71-the-save-and-the-push-pass-{v.root.parent.name}", "rc=0" in said and r.returncode == 0, (said, r))
    return said


def waits_for(v: Vault, said: str, held: str) -> bool:
    """The file is listed, and one line of `said` asks about it."""
    lines = [x for x in said.splitlines() if "until you answer" in x and f"privacy_local.py unset {held}" in x]
    return len(lines) == 1 and held in v.entries()


def kept_here(name: str, v: Vault, held: str, text: str, said: str) -> None:
    """Held, asked about, and the text is on the remote neither now nor after another save."""
    ok(f"{name}-is-asked", waits_for(v, said, held), said)
    go(v)
    ok(f"{name}-stays-here", not v.in_remote(held, text), v.in_remote(held, text))


def goes_up(name: str, v: Vault, path: str, text: str, said: str) -> None:
    """The file is in the backup, and no line asks about anything."""
    good = "text" in v.in_remote("", text) and path in v.files() and path not in v.entries()
    ok(f"{name}-goes-up", good and "until you answer" not in said, (v.entries(), said))


def frees(name: str, v: Vault, path: str, text: str) -> None:
    """After one `unset` the file goes up with the next save, and nothing is asked."""
    r = v.tool("unset", path)
    ok(f"{name}-unset", r.returncode == 0, r)
    goes_up(f"{name}-after-unset", v, path, text, go(v))


def no_ids(name: str, v: Vault, said: str) -> None:
    """No line hash and no content id of a listed or freed file is in what was printed."""
    said += v.tool("list").stdout
    store = P.open_store(v.root)
    rows = [*store.state["seen"].values(), *store.state.get("freed", {}).values()]
    ids = [h for row in rows for h in (*row.get("lines", []), *row.get("ids", []))]
    ids += [i for path in store.paths for i in store.ids(path)]
    found = [h for h in ids if h[:9] in said]
    ok(f"{name}-prints-no-hash", ids and not found, (found, said))


SAME_FORM = {
    "nothing": "",
    "a-heading-and-a-checkbox": "## Tasks\n## Links\n- [ ] first\n",
    "a-label": "**What went well today:**\n",
    "a-sentence": "I am thankful for this day\n",
}


@case
def c71_01_the_place_has_another_text() -> None:
    for word, form in SAME_FORM.items():
        for way in ("replaced", "written"):
            tag = f"71-01-{word}-{way}"
            v = with_local(tag, "n.md")
            v.write("n.md", note("local", f"{form}{LONG}\nold"))
            go(v)
            v.write("moved.md", note("private", f"{form}{LONG}\n{EDIT}"))
            new = note("private", f"{form}{MINE}")
            replaced(v, "n.md", new) if way == "replaced" else v.write("n.md", new)
            said = go(v)
            kept_here(tag, v, "moved.md", EDIT, said)
            goes_up(f"{tag}-the-new-note", v, "n.md", MINE, "")
            no_ids(tag, v, said)


@case
def c71_01_a_disk_without_generations() -> None:
    v = with_local("71-01-g", "n.md")
    v.write("n.md", note("local", f"{LONG}\nold"))
    go(v)
    v.write("moved.md", note("private", f"{LONG}\n{EDIT}"))
    v.write("n.md", note("private", MINE))
    v.git("add", "-A")
    r = run([sys.executable, "-c", NO_COUNT, HERE, v.root], v.root)
    ok("71-01-with-no-count-it-is-held", r.returncode == 0 and "moved.md" in v.entries(), r)
    ok("71-01-with-no-count-it-is-out-of-the-commit", "moved.md" not in v.out("ls-files"), v.out("ls-files"))


NO_COUNT = (
    "import sys; sys.path.insert(0, sys.argv[1]); import privacy_local as P\n"
    "P.generation = lambda file: ''\nsys.exit(P.main(['--root', sys.argv[2], '--staged']))\n"
)


@case
def c71_01_a_part_is_cut_out() -> None:
    v = with_local("71-01-cut", "n.md")
    v.write("n.md", note("local", f"a first line stays here\n{LONG}"))
    go(v)
    v.write("n.md", note("local", "a first line stays here\n[[part]]"))
    v.write("part.md", f"{LONG}\n")
    said = go(v)
    ok("71-01-cut-says-where-the-lines-were", "lines that left n.md" in said, said)
    kept_here("71-01-cut", v, "part.md", LONG, said)
    frees("71-01-cut", v, "part.md", LONG)


@case
def c71_01_what_asks_nothing() -> None:
    bodies = {"long": f"## Notes\n{LONG}", "short": "## Notes\n- [ ] first\n- Sara"}
    for word, body in bodies.items():
        v = with_local(f"71-01-out-{word}", "n.md")
        v.write("n.md", note("local", body))
        go(v)
        v.write("n.md", note("private", body))
        v.write("b.md", note("private", f"## Notes\n{MINE}"))
        said = go(v) + go(v)  # a note that leaves the list goes up with the next backup
        goes_up(f"71-01-the-line-taken-out-{word}", v, "n.md", body, said)
        goes_up(f"71-01-beside-it-{word}", v, "b.md", MINE, said)
    v = with_local("71-01-new-text", "n.md")
    v.write("n.md", note("private", MINE))
    goes_up("71-01-a-wholly-new-text", v, "n.md", MINE, go(v) + go(v))
    v = with_local("71-01-days", "n.md")
    for day in range(1, 4):
        v.write("n.md", note("local", f"## Notes\nthe long private line of day {day}"))
        v.write(f"o{day}.md", note("private", f"## Notes\n{MINE} {day}"))
        goes_up(f"71-01-day-{day}", v, f"o{day}.md", f"{MINE} {day}", go(v))


@case
def c71_02_a_state_that_is_lost() -> None:
    file, texts = ".git/stratum-local/state.json", {"held.md": note("private", f"{LONG}\n{EDIT}")}
    texts |= {"a.txt": note("private", EDIT), "b.csv": f"{EDIT},1\n"}
    for name, text in texts.items():
        v = with_local(f"71-02-{name}", *(["n.md"] if name == "held.md" else []))
        if name == "held.md":
            v.write("n.md", note("local", LONG))
            go(v)
            (v.root / "n.md").unlink()
            v.write(name, text)
            ok("71-02-a-question-first", waits_for(v, go(v), name))
        else:
            v.write(name, text)
            v.tool("add", name)
            go(v)
        (v.root / file).unlink()
        said = go(v) + go(v)
        ok(f"71-02-{name}-stays-here", not v.in_remote(name, EDIT) and name in v.entries(), (v.entries(), said))
        no_ids(f"71-02-{name}", v, said)
        judged = "whatever its header says" in said
        ok(f"71-02-{name}-only-a-note-has-a-header", judged == P.is_note(name), said)
        frees(f"71-02-{name}", v, name, EDIT)


HABITS = {
    "a-template": "## What went well\n- [ ] Exercise\n- [ ] Pills",
    "a-label": "**What went well today:**\n- **The mood of the day**:",
    "a-table": "| Exercise | Minutes today |\n| :--- | :--- |",
    "an-open-table": "Exercise | Minutes today\n--- | ---",
    "a-callout": "> [!important]\n> [!question]-",
    "a-picture": "![[banner of my daily notes.png]]\n![the banner](pictures/banner-of-notes.png)",
    "a-fence": "```dataview-of-my-days\n```",
}


@case
def c71_03_a_habit_is_no_sign() -> None:
    for word, habit in HABITS.items():
        v = with_local(f"71-03-{word}", "d0.md")
        v.write("d0.md", note("local", f"{habit}\n{LONG}"))
        go(v)
        (v.root / "d0.md").unlink()
        go(v)
        for day in range(1, 6):
            v.write(f"d{day}.md", note("private", f"{habit}\n{MINE} {day}"))
        said = go(v)
        out = [f"d{day}.md" for day in range(1, 6) if f"d{day}.md" not in v.files()]
        ok(f"71-03-{word}-asks-nothing", not out and "until you answer" not in said, (out, said))
        v = with_local(f"71-03-{word}-there", "n.md")
        v.write("n.md", note("local", f"{habit}\n{LONG}"))
        go(v)
        v.write("n.md", note("local", LONG))
        v.write("d.md", note("private", f"{habit}\n{MINE}"))
        goes_up(f"71-03-{word}-that-left-a-note", v, "d.md", MINE, go(v))


@case
def c71_04_an_attachment_comes_back_later() -> None:
    v = with_local("71-04a", "scan.pdf")
    shift(v, "scan.pdf", "../away")
    said = go(v)
    ok("71-04-how-to-end-the-search", "If you deleted it for good, run" in said and "unset <file>" in said, said)
    v.write("report.pdf", f"%PDF {MINE}")
    goes_up("71-04-another-pdf", v, "report.pdf", MINE, go(v))
    v.write("../away", "%PDF " + EDIT)
    shift(v, "../away", "docs/back.pdf")
    said = go(v)
    if exact(v):
        kept_here("71-04-the-attachment", v, "docs/back.pdf", EDIT, said)
    ok("71-04-gone-is-said-once", "gone from the place" not in said, said)


@case
def c71_04_an_attachment_with_no_count() -> None:
    v = with_local("71-04-g", "scan.pdf")
    if not sys.platform.startswith("linux"):
        return
    shift(v, "scan.pdf", "../away")
    v.git("add", "-A")
    run([sys.executable, "-c", NO_COUNT, HERE, v.root], v.root)
    v.git("commit", "--allow-empty", "-m", "x")
    v.write("../away", "%PDF " + EDIT)
    shift(v, "../away", "back.pdf")
    v.git("add", "-A")
    r = run([sys.executable, "-c", NO_COUNT, HERE, v.root], v.root)
    ok("71-04-a-number-alone-holds-nothing", r.returncode == 0 and "back.pdf" not in v.entries(), r)


@case
def c71_04_a_note_comes_back_later() -> None:
    v = with_local("71-04b", "n.md")
    v.write("n.md", note("local", f"## Tasks\n{LONG}\nan ordinary line in both"))
    v.write("ord.md", note("private", "an ordinary line in both"))
    go(v)
    (v.root / "n.md").unlink()
    go(v)
    v.write("other.md", note("private", f"## Tasks\nan ordinary line in both\n{MINE}"))
    goes_up("71-04-lines-of-an-ordinary-note", v, "other.md", MINE, go(v))
    v.write("copy.md", note("private", f"- {LONG}\n{LONG}\n{EDIT}"))
    kept_here("71-04-one-line-of-text", v, "copy.md", EDIT, go(v))
    frees("71-04-the-copy", v, "copy.md", EDIT)


@case
def c71_04_a_local_note_with_the_gone_number() -> None:
    v = with_local("71-04c", "n.md")
    shift(v, "n.md", "../away")
    go(v)
    v.write("../away", note("local", EDIT))
    shift(v, "../away", "back.md")
    said = go(v) + go(v)
    listed = ["back.md"] if exact(v) else ["back.md", "n.md"]  # a number alone moves no entry
    ok("71-04-the-entry-moves", v.entries() == listed and "until you answer" not in said, (v.entries(), said))
    ok("71-04-and-is-not-called-back", "is back at its place" not in said, said)


@case
def c71_05_over_an_ordinary_file() -> None:
    for word, name in (("note", "n.md"), ("attachment", "a.csv")):
        for early in (True, False):  # the edit comes before the move, or after it and a save
            tag, target = f"71-05-{word}-{'before' if early else 'after'}", f"target{Path(name).suffix}"
            v = with_local(tag, *([name] if word == "attachment" else []), marked=("n.md",) if word == "note" else ())
            v.write(target, note("private", MINE) if word == "note" else f"{MINE},1\n")
            go(v)
            new = note("private", EDIT) if word == "note" else f"{EDIT},1\n"
            if early:
                v.write(name, new)
            else:
                shift(v, name, "../away")
                go(v)
                v.write("../away", new)
            shift(v, name if early else "../away", target)
            said = go(v)
            if not exact(v):  # the limit of such a disk: a number alone is no sign, and nothing else is left
                ok(f"{tag}-a-number-alone-is-no-sign", target not in v.entries(), said)
                continue
            ok(f"{tag}-names-the-ordinary-file", f"{target}: an ordinary file was at this place" in said, said)
            ok(f"{tag}-is-asked", waits_for(v, said, target), said)
            go(v)
            ok(f"{tag}-stays-here", not v.in_remote("", EDIT) and target not in v.files(), said)
            no_ids(tag, v, said)
            frees(tag, v, target, EDIT)


@case
def c71_05_a_line_typed_into_an_ordinary_note() -> None:
    v = with_local("71-05-typed", "n.md")
    v.write("n.md", note("local", LONG))
    v.write("ord.md", note("private", "ordinary"))
    go(v)
    (v.root / "n.md").unlink()
    v.write("ord.md", note("private", f"ordinary\n{LONG}"))
    goes_up("71-05-typed-by-the-person", v, "ord.md", LONG, go(v))
    v.write("ord.md", note("private", f"ordinary\n{LONG}\n{MINE}"))
    goes_up("71-05-and-later", v, "ord.md", MINE, go(v))
    v = with_local("71-05-kind", "scan.pdf")
    v.write("report.pdf", "%PDF a report")
    go(v)
    (v.root / "scan.pdf").unlink()
    v.write("report.pdf", f"%PDF {MINE}")
    goes_up("71-05-a-changed-file-of-the-same-kind", v, "report.pdf", MINE, go(v))


@case
def c71_06_what_a_save_let_through_stays() -> None:
    for pushed in (True, False):
        v = with_local(f"71-06-{pushed}", "n.md")
        if not pushed:
            v.git("remote", "remove", "origin")
        v.write("n.md", note("local", f"{LONG}\nmore of the private text"))
        v.save()
        v.write("shared.md", note("private", f"{LONG}\n{MINE}"))
        said = v.save()
        (v.root / "n.md").unlink()
        v.write("shared.md", note("private", f"{LONG}\n{MINE} again"))
        said += v.save("x", "--allow-empty") + v.save("x", "--allow-empty")
        good = "shared.md" in v.files() and "shared.md" not in v.entries() and "until you answer" not in said
        ok(f"71-06-it-stays-in-git-{pushed}", good, (v.entries(), said))


@case
def c71_08_the_answer_for_a_copy() -> None:
    v = with_local("71-08a", "form.csv")
    v.write("form.csv", f"{EDIT}\n")
    go(v)
    v.write("copy.csv", f"{EDIT}\n")
    said = go(v)
    told = [x for x in said.splitlines() if "has the content of the local file form.csv" in x and "unset copy.csv" in x]
    ok("71-08-the-line-names-both", len(told) == 1 and "copy.csv" in v.entries(), said)
    r = v.tool("unset", "copy.csv")
    ok("71-08-the-answer-names-the-local-file", "by your word" in r.stdout and "form.csv" in r.stdout, r)
    goes_up("71-08-the-copy", v, "copy.csv", EDIT, said := said + r.stdout + go(v))
    v.write("second.csv", f"{EDIT}\n")
    said += go(v)
    ok("71-08-a-second-copy-is-listed", "second.csv" in v.entries() and "second.csv" not in v.files(), said)
    no_ids("71-08", v, said)
    v.write("form.csv", f"{EDIT}\n{MINE}\n")
    go(v)
    v.write("copy.csv", f"{EDIT}\n{MINE}\n")  # the person brings the ordinary copy up to date
    goes_up("71-08-the-new-text-of-the-copy", v, "copy.csv", MINE, go(v))
    v.write("form.csv", f"{EDIT}\n{MINE}\n{PLAN} 77\n")
    go(v)
    replaced(v, "copy.csv", f"{EDIT}\n{MINE}\n{PLAN} 77\n")
    goes_up("71-08-the-same-by-a-program", v, "copy.csv", f"{PLAN} 77", go(v))


@case
def c71_08_the_answer_for_a_line() -> None:
    v = with_local("71-08b", "n.md")
    v.write("n.md", note("local", LONG))
    go(v)
    (v.root / "n.md").unlink()
    go(v)
    v.write("o.md", note("private", f"{LONG}\nmine"))
    ok("71-08-a-line-is-asked", waits_for(v, go(v), "o.md"))
    v.tool("unset", "o.md")
    v.write("o.md", note("private", f"{LONG}\n{MINE}"))
    goes_up("71-08-edited-before-the-save", v, "o.md", MINE, go(v))
    v = with_local("71-08c", "set.json")
    v.write("set.json", "{}")
    go(v)
    v.write("board.canvas", "{}")
    go(v)
    ok("71-08-an-empty-canvas-is-listed", "board.canvas" in v.entries(), v.entries())
    frees("71-08-an-empty-canvas", v, "board.canvas", "{}")


def with_freed(tag: str, saved: bool = True, more: bool = False) -> Vault:
    """`w/copy.csv` has the content of the local `form.csv` and is ordinary by the person's word."""
    v = with_local(tag, "form.csv")
    v.write("form.csv", "a form\n")
    go(v)
    v.write("w/page.md", note("private", "a page of work"))
    v.write("w/copy.csv", "a form\n")
    if more:
        v.write("w/own.csv", OLD_WAY)
        v.tool("add", "w/own.csv")
    go(v)
    r = v.tool("unset", "w/copy.csv")
    ok(f"{tag}-is-freed", r.returncode == 0 and "w/copy.csv" not in v.entries(), r)
    if saved:
        go(v)
    return v


def mover(v: Vault, *flags: str) -> subprocess.CompletedProcess:
    """Our move tool: `w` becomes `z`."""
    tool = [sys.executable, HERE / "vault_move.py", "--tree", v.root, *flags, "--lessons-ack", "none: test", "w", "z"]
    return run(tool, v.root)


@case
def c71_08_a_freed_copy_that_is_moved() -> None:
    for saved in (True, False):
        v = with_freed(f"71-08-hand-{saved}", saved)
        shift(v, "w/copy.csv", "z/copy.csv")
        said = go(v)
        if not exact(v):  # a number alone does not carry the answer: the copy is listed again, with the way out
            again = "z/copy.csv stays on this machine: it has the content of the local file form.csv" in said
            ok(f"71-08-by-hand-{saved}-is-listed-again", again and "unset z/copy.csv" in said, said)
            continue
        goes_up(f"71-08-by-hand-{saved}", v, "z/copy.csv", "a form", said)
        for name in ("w/copy.csv", "z/copy.csv"):  # the local file comes to the old name, then to the new one
            v.write("form.csv" if name[0] == "w" else "w/copy.csv", f"a form\n{EDIT}\n")
            shift(v, "form.csv" if name[0] == "w" else "w/copy.csv", name)
            said = go(v) + go(v)
            ok(f"71-08-the-local-file-at-{name[0]}-{saved}", not v.in_remote("", EDIT), (v.entries(), said))
    for commit in (True, False):
        for more in (True, False):
            tag = f"71-08-tool-{commit}-{more}"
            v = with_freed(tag, True, more)
            r = mover(v, *(["--commit"] if commit else []))
            ok(f"{tag}-moved", r.returncode == 0 and v.push().returncode == 0, r)
            goes_up(tag, v, "z/copy.csv", "a form", go(v))
            ok(f"{tag}-the-local-file", not v.in_remote("", SECRET) and ("z/own.csv" in v.entries()) == more)
            v.write("form.csv", f"a form\n{EDIT}\n")
            shift(v, "form.csv", "w/copy.csv")
            said = go(v)
            ok(f"{tag}-the-local-file-at-w", not v.in_remote("", EDIT), (v.entries(), said))


@case
def c71_08_a_move_that_is_undone() -> None:
    v = with_freed("71-08-undone", True, True)
    lists = [v.root / ".git/info/exclude", v.root / ".git/stratum-local/state.json"]
    before = [f.read_bytes() for f in lists]
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import vault_move as M\n"
        "def boom(*a, **k): raise OSError('the disk is full')\n"
        "M._move_path = boom\nsys.exit(M.main(sys.argv[2:]))\n"
    )
    r = run([sys.executable, "-c", code, HERE, "--tree", v.root, "--lessons-ack", "none: test", "w", "z"], v.root)
    ok("71-08-the-move-fails", r.returncode != 0 and (v.root / "w/copy.csv").exists(), r)
    ok("71-08-an-undone-move-leaves-all-as-it-was", [f.read_bytes() for f in lists] == before, r)


@case
def c71_09_the_path_alone_frees_nothing() -> None:
    v = with_freed("71-09a")
    (v.root / "w/copy.csv").unlink()
    v.write("form.csv", f"a form\n{EDIT}\n")
    go(v)
    shift(v, "form.csv", "w/copy.csv")
    said = go(v)
    ok("71-09-a-local-file-at-the-freed-path", "w/copy.csv" in v.entries() and not v.in_remote("", EDIT), said)
    v = with_freed("71-09b", saved=False)
    v.write("h.csv", "a form\n")
    v.git("add", "h.csv")
    commit = v.out("commit-tree", v.out("write-tree").strip(), "-p", "HEAD", "-m", "x").strip()
    v.git("update-ref", "HEAD", commit)
    r = v.push()
    ok("71-09-the-content-at-another-path-is-refused", r.returncode != 0 and not v.in_remote("h.csv", "a form"), r)
    v = with_freed("71-09-e")
    v.write("form.csv", f"a form\n{EDIT}\n")
    go(v)
    v.write("w/copy.csv", f"a form\n{EDIT}\n")  # the new text at the freed path, in a commit that no save saw
    v.git("add", "w/copy.csv")
    commit = v.out("commit-tree", v.out("write-tree").strip(), "-p", "HEAD", "-m", "x").strip()
    v.git("update-ref", "HEAD", commit)
    r = v.push()
    ok("71-09-new-text-that-no-save-saw-is-refused", r.returncode != 0 and not v.in_remote("", EDIT), r)
    v = with_local("71-09c", "n.md")
    v.tool("unset", "n.md")
    v.write("n.md", note("local", EDIT))
    go(v)
    v.write("n.md", note("lokal", EDIT))
    said = go(v) + go(v)
    ok("71-09-a-local-line-ends-the-word", "n.md" in v.entries() and not v.in_remote("", EDIT), said)
    v = with_local("71-09-again", "a.csv")
    v.tool("unset", "a.csv")
    v.tool("add", "a.csv")
    shift(v, "a.csv", "b.csv")
    said = go(v)
    ok("71-09-add-ends-the-word", v.entries() == ["b.csv"] and not v.in_remote("b.csv"), (v.entries(), said))


TOOL_WITHOUT_COUNT = f"""import sys
sys.path.insert(0, {str(HERE)!r})
import privacy_local as P
P.generation = lambda file: ""
if __name__ == "__main__":
    sys.exit(P.main(sys.argv[1:]))
"""


def freed_vault(tag: str, count: bool, *names: str) -> tuple[Vault, Callable]:
    """A vault with these local files, `x.csv` freed and saved, and what runs its tool. Without `count` the tool works
    as on a disk that has no file generations."""
    v = with_local(tag, *names)
    if not count:
        v.write(TOOL, TOOL_WITHOUT_COUNT)

    def tool(*args: str) -> None:
        r = v.tool(*args) if count else run([sys.executable, v.root / TOOL, "--root", v.root, *args], v.root)
        ok(f"{tag}-{args[0]}", r.returncode == 0, r)

    tool("unset", "x.csv")
    go(v)
    row = P.open_store(v.root).state["freed"]["x.csv"]["file"]
    ok(f"{tag}-the-kind-of-disk", bool(row) and (count or row.count(":") == 1), row)
    return v, tool


@case
def c71_09_listed_again_under_another_name() -> None:
    """`unset x`, a rename by hand to y, `add y`: x's row had the number of the file and freed it at its next name."""
    for count, last, late in itertools.product((True, False), ("x.csv", "z.csv", "sub/z.csv"), (True, False)):
        tag = f"71-09f-{count}-{last.replace('/', '-')}-{late}"
        v, tool = freed_vault(tag, count, "x.csv")
        shift(v, "x.csv", "y.csv")
        go(v)
        tool("add", "y.csv")
        if not late:  # a save sees the new text before the rename
            v.write("y.csv", EDIT)
            go(v)
        shift(v, "y.csv", last)
        v.write(last, EDIT)
        said = go(v) + go(v)
        ok(f"{tag}-stays-here", last in v.entries() and not v.in_remote("", EDIT), (v.entries(), said))


@case
def c71_09_a_freed_file_at_a_listed_path() -> None:
    """The ordinary file is moved over a local one: what is typed there after a save is local under every name."""
    for count, last in itertools.product((True, False), ("x.csv", "z.csv")):
        tag = f"71-09g-{count}-{last}"
        v, _tool = freed_vault(tag, count, "x.csv", "y.csv")
        shift(v, "x.csv", "y.csv")
        go(v)
        v.write("y.csv", EDIT)
        shift(v, "y.csv", last)
        said = go(v) + go(v)
        ok(f"{tag}-stays-here", last in v.entries() and not v.in_remote("", EDIT), (v.entries(), said))


@case
def c71_09_the_word_needs_a_sure_number() -> None:
    """A deleted freed file leaves its number to the next new file. Without a generation that number is no sign."""
    v = with_freed("71-09h")
    store = P.open_store(v.root)
    v.write("other.csv", "another file\n")
    (v.root / "w/copy.csv").unlink()
    number = ":".join(P.file_number(v.root, "other.csv").split(":")[:2])
    store.state["freed"]["w/copy.csv"]["file"] = number
    P.follow_freed(store, ["other.csv"])
    sure = not sys.platform.startswith("linux")
    ok("71-09-the-word-needs-a-sure-number", ("other.csv" in store.state["freed"]) == sure, store.state["freed"])
    row = store.state["freed"]["w/copy.csv"]
    ids = list(row["ids"])
    row["file"] = P.file_number(v.root, "other.csv")
    store.enter("other.csv")
    ok("71-09-listing-a-file-ends-its-number-alone", row["file"] == "" and ids and row["ids"] == ids, row)


@case
def c71_09_over_a_freed_file() -> None:
    for early in (True, False):
        v = with_freed(f"71-09d-{early}")
        if early:
            v.write("form.csv", f"a form\n{EDIT}\n")
        shift(v, "form.csv", "w/copy.csv")
        if not early:
            go(v)
            v.write("w/copy.csv", f"a form\n{EDIT}\n")
        said = go(v)
        if not exact(v):  # a number alone is no sign
            ok(f"71-09-over-it-with-no-count-{early}", "w/copy.csv" not in v.entries(), said)
            continue
        ok(f"71-09-over-it-is-asked-{early}", waits_for(v, said, "w/copy.csv"), said)
        go(v)
        ok(f"71-09-over-it-stays-here-{early}", not v.in_remote("", EDIT), said)
    for gone in (True, False):
        for way in ("replaced", "written"):
            v = with_freed(f"71-09e-{gone}-{way}")
            if gone:
                (v.root / "form.csv").unlink()
                go(v)
            text = f"a form\n{MINE}\n"
            replaced(v, "w/copy.csv", text) if way == "replaced" else v.write("w/copy.csv", text)
            goes_up(f"71-09-the-persons-own-edit-{gone}-{way}", v, "w/copy.csv", MINE, go(v))


OTHER_FORMS = {"attachments": [], "former": [], "waits": [], "seen": [], "gone": [], "freed": []}
OTHER_FORMS |= dict.fromkeys(("copied", "dropped", "leftover", "marks", "notices", "taken"), {})


@case
def c71_10_the_form_of_the_state() -> None:
    v = with_local("71-10", "n.md", "a.csv")
    file = v.root / ".git/stratum-local/state.json"
    good = json.loads(file.read_text(encoding="utf-8"))
    rows = {"seen": {"n.md": {"file": 1}}, "gone": {"n.md": "yes"}, "waits": {"n.md": "x"}, "freed": {"n.md": {}}}
    bad = {f"key-{k}": (k, json.dumps({**good, k: other})) for k, other in OTHER_FORMS.items()}
    bad |= {f"row-{k}": (k, json.dumps({**good, k: other})) for k, other in rows.items()}
    bad |= {"empty": ("no JSON", ""), "half": ("no JSON", '{"marks": ['), "deep": ("no JSON", "[" * 99999)}
    bad |= {"list": ("another form", "[1]")}
    push = f"refs/heads/main {v.out('rev-parse', 'HEAD').strip()} refs/heads/main {'0' * 40}\n".encode()
    calls = [(("--staged",), None), (("list",), None), (("set", "n.md"), None)]
    calls += [(("push-check", "origin", str(v.bare)), push)]
    v.write("n.md", note("private", EDIT))
    for word, (key, text) in bad.items():
        file.write_text(text, encoding="utf-8")
        for args, data in calls:
            r = v.tool(*args, data=data)
            said = (r.stdout + r.stderr).strip().splitlines()
            lines = [x for x in said if "state.json" in x and key in x and "state.json.old" in x]
            fits = r.returncode not in (0, 2) and len(lines) == 1 and "Traceback" not in r.stderr
            ok(f"71-10-{word}-{args[0]}", fits, r)
        start = P.session_lines(v.root) if word != "deep" else [f"WARN state.json {key}"]
        ok(f"71-10-{word}-session", len(start) == 1 and "WARN" in start[0] and "state.json" in start[0], start)
    said = v.save()
    ok("71-10-the-save-stops", "rc=1" in said and "state.json" in said and "n.md" not in v.files(), said)
    file.rename(file.with_name("state.json.old"))
    said = go(v) + go(v)
    ok("71-10-after-the-renaming-both-stay", set(v.entries()) == {"n.md", "a.csv"}, (v.entries(), said))
    ok("71-10-and-nothing-went-up", not v.in_remote("", EDIT), said)


@case
def c71_10_a_key_of_a_newer_version() -> None:
    v = with_local("71-10-new", "n.md")
    file = v.root / ".git/stratum-local/state.json"
    state = {**json.loads(file.read_text(encoding="utf-8")), "from_later": {"a": [1]}}
    file.write_text(json.dumps(state), encoding="utf-8")
    go(v)
    codes = [v.tool(*args).returncode for args in (("list",), ("set", "n.md"), ("unset", "n.md"))]
    ok("71-10-every-command-works", codes == [0, 0, 0], codes)
    ok("71-10-the-key-stays", json.loads(file.read_text(encoding="utf-8")).get("from_later") == {"a": [1]})


def beside(name: str) -> list:
    """What Vim, Emacs, Kate, nano, LibreOffice and Word leave beside a file of this name."""
    names = [name + end for end in ("~", ".~1~", ".bak", ".bak2", ".old", ".orig", ".save", ".tmp1", ".swp", ".swo")]
    names += [f".{name}{end}" for end in (".swp", ".un~", ".kate-swp")] + [f"#{name}#", f".#{name}", f".~lock.{name}#"]
    if name.endswith(".docx"):
        names += [f"~${name}", f"~${name[2:]}"]
    return [n for n in names if not (WINDOWS and set(n) & set('*?"<>|:'))]


@case
def c71_17_what_a_program_leaves() -> None:
    for word, name in (("note", "n.md"), ("attachment", "my budget [1].csv"), ("word", "A long letter.docx")):
        v = with_local(f"71-17-{word}", f"docs/{name}")
        files = [f"docs/{n}" for n in beside(name)]
        for n in files:
            v.write(n, f"{EDIT} {word}\n")
        v.git("add", "-A")
        tree = v.out("write-tree").strip()
        v.git("update-ref", "HEAD", v.out("commit-tree", tree, "-p", "HEAD", "-m", "x").strip())
        said = go(v)
        up = [n for n in files if v.in_remote(n, "")]
        ok(f"71-17-{word}-stay-here", not up and not v.in_remote("", EDIT), up)
        ok(f"71-17-{word}-ask-nothing", "until you answer" not in said and v.entries() == [f"docs/{name}"], said)
        for n in files:
            (v.root / n).unlink()
        said = go(v)
        ok(f"71-17-{word}-are-not-missed", not [n for n in files if n in said], said)
        shows = v.tool("list").stdout
        ok(f"71-17-{word}-no-pattern-in-the-list", "swp" not in shows and "~" not in shows, shows)


@case
def c71_17_another_version_of_a_sync_program() -> None:
    names = ("budget (conflicted copy).csv", "budget (Sara's conflicted copy 2026-12-24).csv")
    names += ("budget (conflicted copy 2026-12-24 101010).csv", "budget.sync-conflict-20261224-101010-ABCDEFG.csv")
    for i, name in enumerate(names):
        v = with_local(f"71-17-sync-{i}", "docs/budget.csv")
        v.write(f"docs/{name}", f"{EDIT},1\n")
        said = go(v)
        path = f"docs/{name}"
        lines = [x for x in said.splitlines() if "until you answer" in x and "another version of docs/budget.csv" in x]
        ok(f"71-17-sync-{i}-is-asked", len(lines) == 1 and path in v.entries() and P.quoted(path) in lines[0], said)
        go(v)
        ok(f"71-17-sync-{i}-stays-here", not v.in_remote(path, EDIT), v.in_remote(path, EDIT))
        frees(f"71-17-sync-{i}", v, path, EDIT)


@case
def c71_17_names_that_only_look_alike() -> None:
    v = with_local("71-17-alike", "a.csv", "n.md", "budget.csv")
    names = ("data.csv", "plan2.md", "n2.md", "n.md.txt", "budget conference.csv", "other/budget (conflicted copy).csv")
    for name in names:
        v.write(name, f"{MINE} {name}\n")
    said = go(v)
    for name in names:
        goes_up(f"71-17-alike-{name}", v, name, f"{MINE} {name}", said)


@case
def c71_17_the_backup_file_is_still_there() -> None:
    def line_out(v: Vault) -> None:
        v.write("w/n.md", note("private", LONG))

    def by_hand(v: Vault) -> None:
        shift(v, "w/n.md", "y/n.md")

    def deleted(v: Vault) -> None:
        (v.root / "w/n.md").unlink()
        go(v)
        v.tool("unset", "w/n.md")

    for way in (line_out, by_hand, mover, deleted):
        tag = f"71-17-{way.__name__}"
        v = with_local(tag, "w/n.md")
        v.write("w/n.md", note("local", LONG))
        v.write("w/n.md.bak", f"{EDIT} of an older text\n")
        go(v)
        way(v)
        go(v)
        go(v)
        ok(f"{tag}-the-old-text-stays-here", not v.in_remote("", EDIT), v.files())


@case
def c71_17_unset_on_a_backup_file() -> None:
    v = with_local("71-17-told", "n.md")
    v.write("n.md.bak", EDIT)
    no = v.tool("unset", "n.md.bak")
    ok("71-17-not-listed-it-says-why", no.returncode == 1 and "backup or swap file" in no.stderr, no)
    added = v.tool("add", "n.md.bak")
    ok("71-17-add-names-what-lies-beside", "leaves beside it stay here too" in added.stdout, added)
    r = v.tool("unset", "n.md.bak")
    ok("71-17-listed-it-says-why", r.returncode == 0 and "still stays" in r.stdout and "another name" in r.stdout, r)
    go(v)
    ok("71-17-and-it-stays", not v.in_remote("n.md.bak", EDIT), v.files())
    v.write(".gitignore", "*.log\n")
    v.write("a.log", MINE)
    v.tool("add", "a.log")
    r = v.tool("unset", "a.log")
    ok("71-17-another-rule-is-named", ".gitignore" in r.stdout and "backup or swap" not in r.stdout, r)


# ---- the settings of plugins (SHW-T75): a key stays out of git or is named, and a listed file has a copy ------------
IGNORE = "**/.obsidian*/plugins/*/data.json\n"
TENTH = ".obsidian/plugins/a-tenth/data.json"
KEYED = ".obsidian/plugins/obsidian-excalidraw-plugin/data.json"
TASKS = ".obsidian/plugins/obsidian-tasks-plugin/data.json"


def made_up(n: int, signs: str = "", seed: int = 75) -> str:
    """A key that nobody has: letters and digits from a fixed seed."""
    signs = signs or "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(random.Random(seed).choices(signs, k=n))


KEY = made_up(40)


def settings(key: str = KEY, **more: object) -> str:
    return json.dumps({"folder": "Drawings", "apiKey": key, **more}, indent=2)


def as_from_an_older_version(v: Vault, pushed: bool) -> None:
    """The commit goes through the hooks like every other; then what this version of the tool noted at it is taken away,
    so that the next save is the first one after an update."""
    v.git("commit", "-q", "-m", "the vault as it was")
    if pushed:
        v.git("push", "-q")
    (v.root / ".git/stratum-local/state.json").unlink(missing_ok=True)


def with_settings(tag: str, *forced: str, key: str = "", pushed: bool = True) -> Vault:
    """A vault with the release's ignore line, and these settings files in git by force, as the release has its own."""
    v = vault(tag, pushed)
    v.write(".gitignore", IGNORE)
    for path in forced:
        v.write(path, settings(key))
        v.git("add", "-f", path)
    v.git("add", ".gitignore")
    as_from_an_older_version(v, pushed)
    return v


def named(said: str, path: str, word: str = "looks like a key") -> list:
    return [x for x in said.splitlines() if x.startswith(f"{path}: ") and word in x]


def hidden(v: Vault, *said: str, key: str = KEY) -> bool:
    """The key is in nothing that was printed or kept as text; a copy inside .git may hold it."""
    kept = [v.root / ".git/stratum-local/state.json", v.root / ".git/info/exclude"]
    texts = [*said, v.out("log", "--all", "--format=%B"), *(P.raw_text(f) for f in kept if f.is_file())]
    return not any(key in text for text in texts)


@case
def c75_01_a_plugin_of_the_members_own() -> None:
    v = with_settings("75-01")
    paths = (TENTH, "my-notes/.obsidian/plugins/x/data.json", ".obsidian-mobile/plugins/x/data.json")
    for path in paths:
        v.write(path, settings())
    said = go(v)
    ok("75-01-the-note-is-up-and-no-key", "plan.md" in v.files("origin/main") and not v.in_remote("", KEY), said)
    ok("75-01-and-nothing-is-said", "plugin" not in said, said)
    v.git("add", "-f", TENTH)
    said = go(v)
    ok("75-01-by-force-it-goes-up-and-is-named", v.in_remote("", KEY) == ["text"] and named(said, TENTH), said)


@case
def c75_03_a_key_before_the_first_upload() -> None:
    v = with_settings("75-03", TASKS, pushed=False)
    v.write(KEYED, settings())
    v.write("plan.md", note("private", PLAN))
    said, r = v.save(), v.push()
    ok("75-03-the-first-push-passes", "rc=0" in said and r.returncode == 0 and not v.in_remote("", KEY), (said, r))
    w = with_settings("75-03-b", KEYED, pushed=False)
    w.write(KEYED, settings())
    said, r = w.save(), w.push()
    ok("75-03-by-force-the-key-is-up-and-was-named", w.in_remote("", KEY) and named(said, KEYED), (said, r))


@case
def c75_04_a_key_in_a_file_that_git_holds() -> None:
    odd = ".obsidian/plugins/an odd's $(name)/data.json"
    v = with_settings("75-04", odd)
    ok("75-04-an-empty-field-is-no-key", not named(go(v), odd))
    data = v.write(odd, settings())
    said = go(v)
    line = (named(said, odd) or [""])[0]
    ok("75-04-one-line-with-the-field", len(named(said, odd)) == 1 and "(apiKey)" in line, said)
    ok("75-04-the-command-is-quoted", f"privacy_local.py add {P.quoted(odd)}." in line and "'\"'\"'" in line, line)
    ok("75-04-the-choice-is-the-owners", "other devices" in line and "an agent asks before" in line, line)
    held = v.git("show", f"HEAD:{odd}").stdout.encode()
    ok("75-04-the-commit-and-the-disk-are-as-staged", held == v.read(odd) == data and odd not in v.entries(), held)
    start = P.session_lines(v.root)
    ok("75-04-it-is-kept-for-the-session-start", sum("looks like a key" in x for x in start) == 1, start)
    again = go(v)
    ok("75-04-the-second-save-is-silent", not named(again, odd), again)
    v.write(odd, settings(theme="dark"))
    third = go(v)
    ok("75-04-also-when-another-setting-changed", not named(third, odd), third)
    v.write(odd, settings(ai={"token": made_up(40, seed=4)}))
    more = go(v)
    ok("75-04-another-field-is-named", len(named(more, odd)) == 1 and "ai.token" in more, more)
    ok("75-04-the-key-is-printed-nowhere", hidden(v, said, again, third, more, *start), said)
    v.write(odd, settings("", openaiKey=KEY, hotkey="CommandOrControl+Shift+Alt+F12"))
    other = go(v)
    ok("75-04-a-name-that-ends-in-key", len(named(other, odd)) == 1 and "(openaiKey)" in other, other)
    ok("75-04-its-value-is-printed-nowhere", hidden(v, other), other)
    store = P.open_store(v.root)
    held = P.settings_in_git(store)
    store.state["keyed"] = {}
    ok("75-04-a-version-is-read-once", odd in held and not P.new_keys(store, held), held)
    store.paths.append(odd)
    ok("75-04-a-listed-file-is-not-judged", odd not in P.settings_in_git(store))


@case
def c75_05_the_command_on_two_devices() -> None:
    for word in ("nothing", "a-setting", "a-key-of-its-own"):
        v = with_settings(f"75-05-{word}", KEYED)
        b = clone(v, "b", hooks=True)
        mine = v.write(KEYED, settings())
        added = v.tool("add", KEYED)
        go(v)
        theirs = settings(made_up(40, seed=9)) if "own" in word else settings("", theme="dark")
        if word != "nothing":
            b.write(KEYED, theirs)
            b.save()
        pulled = b.git("pull", "-q", "--no-edit")
        if word == "nothing":
            ok("75-05-b-loses-the-file", pulled.returncode == 0 and b.read(KEYED) == b"<no file>", pulled)
            ok("75-05-a-keeps-it", v.kept(KEYED, mine) and added.returncode == 0, added)
            continue
        ok(f"75-05-{word}-the-pull-stops", pulled.returncode != 0 and "CONFLICT" in pulled.stdout, pulled)
        ended = b.save("merged")  # as a backup plugin does: everything is added, so the file is in git again
        b.push()
        back = v.git("pull", "-q", "--no-edit")
        said = v.save("after the pull")
        there = v.read(KEYED)
        go(v)
        ok(f"75-05-{word}-a-is-told", "restore-copy" in said and there != mine, (ended, back, said))
        r = v.tool("restore-copy", KEYED, "--force")
        ok(f"75-05-{word}-and-gets-its-file-back", r.returncode == 0 and v.kept(KEYED, mine), r)
        ok(f"75-05-{word}-its-key-never-went-up", not v.in_remote("", KEY))


@case
def c75_06_a_copy_of_every_listed_file() -> None:
    v = with_settings("75-06")
    first = {"scan.pdf": b"%PDF " + SECRET.encode(), TENTH: settings().encode()}
    for path, data in first.items():
        v.write(path, data)
        v.git("add", "-f", path)
    v.save()
    v.push()
    b = clone(v, "b")
    for path in first:
        v.tool("add", path)
    store = P.open_store(v.root)
    ends = [[c.suffix for c in P.copies_of(store, path)] for path in first]
    ok("75-06-each-has-one-with-its-own-ending", ends == [[".pdf"], [".json"]], ends)
    go(v)
    mine = {path: v.write(path, data + b" changed") for path, data in first.items()}
    go(v)
    go(v)
    for path in first:
        os.utime(v.root / path)  # the same content with another time
    go(v)
    count = [len(P.copies_of(store, path)) for path in first]
    ok("75-06-a-save-adds-one-only-for-new-content", count == [2, 2], count)
    b.git("pull", "-q")
    for path in first:
        b.write(path, "the other device's")
        b.git("add", "-f", path)
    b.git("commit", "-q", "-m", "from b")
    b.push()
    v.git("pull", "-q", "--no-edit")
    ok("75-06-the-pull-replaced-both", all(v.read(p) == b"the other device's" for p in first))
    said = go(v)
    v.write(TENTH, "the plugin wrote it again")
    said += go(v)
    for path in first:
        ok(f"75-06-told-once-{path[-9:]}", len(named(said, path, "restore-copy")) == 1, said)
        no = v.tool("restore-copy", path)
        r = v.tool("restore-copy", path, "--force")
        good = no.returncode == 1 and r.returncode == 0 and v.kept(path, mine[path]) and path in v.entries()
        ok(f"75-06-the-bytes-are-back-{path[-9:]}", good, (no, r))
        newer = v.write(path, mine[path] + b" and more")
        go(v)
        ok(f"75-06-then-copies-go-on-{path[-9:]}", P.newest_copy(store, path) == newer)


@case
def c75_06_a_switch_of_branch_removes_it() -> None:
    v = with_settings("75-06-switch", TENTH)
    v.git("branch", "old")
    mine = {p: v.write(p, settings() + p) for p in (TENTH, "a.csv")}
    for path in mine:
        v.tool("add", path)
    go(v)
    v.git("switch", "-q", "old")
    v.git("switch", "-q", "main")
    (v.root / "a.csv").unlink()
    said = go(v) + go(v)
    ok("75-06-gone-and-named-once", v.read(TENTH) == b"<no file>" and said.count(f"restore-copy {TENTH}") == 1, said)
    ok("75-06-another-file-too", "restore-copy <file>" in said, said)
    v.write(TENTH, "{}")  # the plugin starts with its defaults
    said = go(v)
    ok("75-06-defaults-are-not-the-members-copy", "is not your last copy" in said, said)
    for path, data in mine.items():
        r = v.tool("restore-copy", path, "--force")
        ok(f"75-06-it-comes-back-{path[-9:]}", r.returncode == 0 and v.kept(path, data), r)


@case
def c75_06_a_large_file() -> None:
    v = vault("75-06-large")
    v.write("film.bin", b"0" * (P.COPY_MAX + 1))
    r = v.tool("add", "film.bin")
    ok("75-06-over-5-MB-add-says-so", r.returncode == 0 and "no dated copy" in r.stdout, r)
    ok("75-06-and-list-too", "no dated copy" in v.tool("list").stdout)
    ok("75-06-and-there-is-none", not P.copies_of(P.open_store(v.root), "film.bin"))


@case
def c75_07_the_first_save_after_an_update() -> None:
    nine = [f".obsidian/plugins/{name}/data.json" for name in (*P.SHIPPED, "obsidian-excalidraw-plugin")]
    v = with_settings("75-07", *nine, TENTH)
    b = clone(v, "b")
    said = go(v)
    line = [x for x in said.splitlines() if x.startswith("git backs up the settings of 2 plugins: ")]
    good = (
        len(line) == 1 and KEYED in line[0] and TENTH in line[0] and TASKS not in line[0] and " add <file>" in line[0]
    )
    ok("75-07-one-line-names-the-two", good, said)
    again = go(v)
    ok("75-07-the-second-save-is-silent", "backs up" not in again, again)
    for path in (*nine, TENTH):
        v.write(path, settings("", theme="dark"))
    go(v)
    b.git("pull", "-q")
    ok("75-07-every-change-still-travels", all(b"dark" in b.read(path) for path in (*nine, TENTH)))
    overlay = HERE.parent / "release-overlay/.obsidian/plugins"
    if overlay.is_dir():
        names = {f.parent.name for f in overlay.glob("*/data.json")}
        ok("75-07-the-list-is-what-the-release-ships", names == {p.split("/")[2] for p in nine}, names)


@case
def c75_09_a_key_that_went_up_before() -> None:
    v = with_settings("75-09", TENTH, key=KEY)
    first, second = go(v), go(v)
    lines = named(first, TENTH, "already pushed")
    ok("75-09-both-lines", len(lines) == 1 and "provider" in lines[0] and named(first, TENTH), first)
    ok("75-09-then-neither", not named(second, TENTH, ""), second)
    w = with_settings("75-09-emptied", TENTH, key=KEY)
    w.write(TENTH, settings(""))
    first, second = go(w), go(w)
    good = len(named(first, TENTH, "already pushed")) == 1 and not named(first, TENTH)
    ok("75-09-an-emptied-key-is-told-once", good and not named(second, TENTH, ""), (first, second))
    x = with_settings("75-09-later", TENTH)
    go(x)
    x.write(TENTH, settings())
    said, more = x.save(), x.save("again", "--allow-empty")
    ok("75-09-not-pushed-no-provider", named(said, TENTH) and "provider" not in said + more, (said, more))
    x.push()
    x.tool("add", TENTH)
    third, fourth = go(x), go(x)
    ok("75-09-after-the-push-the-next-save-says-it", len(named(third, TENTH, "already pushed")) == 1, third)
    ok("75-09-and-only-that-one", not named(fourth, TENTH, "already pushed"), fourth)
    y = with_settings("75-09-again", TENTH, key=KEY)
    go(y)
    y.write(TENTH, settings(theme="dark"))
    more = go(y) + go(y)
    ok("75-09-another-pushed-version-is-not-told-again", "already pushed" not in more, more)
    ok("75-09-the-key-is-printed-nowhere", hidden(v, first, second, said, more, third, fourth) and hidden(x), said)


@case
def c75_17_another_key_in_the_same_field() -> None:
    """Whoever follows the advice types the new key into the same field: it is named, and so is its upload."""
    v = with_settings("75-17", TENTH)
    go(v)
    keys = [made_up(40, seed=n) for n in (171, 172, 173)]
    v.write(TENTH, settings(keys[0]))
    first, told = go(v), go(v)
    ok("75-17-the-first-key", named(first, TENTH) and named(told, TENTH, "already pushed"), (first, told))
    v.write(TENTH, settings(keys[0], theme="dark"))  # a version with the first key that no save has looked up yet
    go(v)
    v.write(TENTH, settings(keys[1]))
    second = v.save("the new key")
    ok("75-17-the-new-key-is-named", len(named(second, TENTH)) == 1, second)
    ok("75-17-not-as-pushed-before-it-is", not named(second, TENTH, "already pushed"), second)
    v.push()
    after, quiet = go(v), go(v)
    ok("75-17-after-its-push-it-is-told", len(named(after, TENTH, "already pushed")) == 1, after)
    ok("75-17-once", not named(quiet, TENTH, ""), quiet)
    v.write(TENTH, settings(""))
    empty = go(v)
    v.write(TENTH, settings(keys[2]))
    third, last = go(v), go(v)
    ok("75-17-an-emptied-field-is-silent", not named(empty, TENTH, ""), empty)
    ok("75-17-a-third-key-after-it", named(third, TENTH) and named(last, TENTH, "already pushed"), (third, last))
    ok("75-17-no-key-is-printed", all(hidden(v, first, told, second, after, third, last, key=k) for k in keys))
    w = with_settings("75-17-quick", TENTH)
    go(w)
    w.write(TENTH, settings(keys[0]))
    go(w)
    w.write(TENTH, settings(keys[1]))  # before a save has told the upload of the first one
    second = w.save("the new key")
    ok("75-17-the-old-upload-is-told", named(second, TENTH) and named(second, TENTH, "already pushed"), second)
    w.push()
    after = go(w)
    ok("75-17-and-the-new-ones-too", len(named(after, TENTH, "already pushed")) == 1, after)


@case
def c75_18_a_key_that_another_device_sends() -> None:
    """The file is listed here, and a phone, which runs no hook, sends its own key: this device is the one to say so."""
    for word in ("a-key", "a-setting"):
        v = with_settings(f"75-18-{word}", TENTH)
        b = clone(v, "b")
        go(v)
        mine = v.write(TENTH, settings())
        v.tool("add", TENTH)
        go(v)
        theirs = made_up(40, seed=18)
        b.git("pull", "-q")
        b.write(TENTH, settings(theirs if word == "a-key" else "", theme="dark"))
        b.git("add", "-f", TENTH)
        b.git("commit", "-q", "-m", "from the phone")
        b.push()
        v.git("pull", "-q", "--no-edit")
        said, more = go(v), go(v)
        lines = named(said, TENTH, "already pushed")
        ok(f"75-18-{word}", len(lines) == (word == "a-key") and "restore-copy" in said, said)
        ok(f"75-18-{word}-once", not named(more, TENTH, "already pushed"), more)
        ok(f"75-18-{word}-is-printed-nowhere", hidden(v, said, more) and hidden(v, said, more, key=theirs), said)
        r = v.tool("restore-copy", TENTH, "--force")
        ok(f"75-18-{word}-the-own-file-is-back", r.returncode == 0 and v.kept(TENTH, mine), r)


HEXA = "0123456789abcdef"
API = "apiKey"  # by a name of its own: the scan of the shipped files takes a quoted name beside it for a key
FOUND = {
    "nested": {"a": {"b": {"apiKey": KEY}}},
    "a-longer-name": {"openAIAPIToken": KEY},
    "github": {"githubAccessToken": KEY},
    "in-a-list": {"ai": {"providers": [{"name": "one"}, {"apiKey": KEY}]}},
    "a-password": {"password": "8signs!x"},
    "bearer": {"authorization": f"Bearer {KEY}"},
    "basic": {"headers": {"Authorization": f"Basic {made_up(32)}"}},
    "hexadecimal-24": {"apiKey": made_up(24, HEXA)},
    "hexadecimal-32": {"apiKey": made_up(32, HEXA)},
    "a-uuid": {"apiKey": "-".join(made_up(n, HEXA, n) for n in (8, 4, 4, 4, 12))},
    "a-map": {"apiKeys": {"openai": KEY}},
    "a-known-shape": {"k": "ghp_" + made_up(36)},
    "openai-key": {"openaiKey": KEY},
    "license-key": {"licenseKey": "-".join(made_up(5, "ABCDEFGHJKLMNPQRSTUVWXYZ23456789", n) for n in range(5))},
    "encryption-key": {"encryption_key": made_up(32, HEXA)},
    "a-name-with-a-space": {"License Key": KEY},
    "key-alone": {"key": KEY},
    "key-in-a-list": {"providers": [{"name": "one", "key": KEY}]},
    "a-tilde": {API: made_up(20) + "~" + made_up(19)},
    "a-vertical-bar": {"token": made_up(20) + "|" + made_up(19)},
}
NOT_FOUND = {
    "a-stored-name": {API: "quickadd-ai-openrouter"},
    "a-stored-name-with-a-number": {API: "quickadd-provider-openai-1"},
    "a-long-stored-name": {API: "excalidraw-openai-api-key-2"},
    "a-script-secret": {"Token": {"secretRef": "quickadd-user-script-todoist-token-1a2b3c4d"}},
    "an-address": {"tokenUrl": "https://oauth2.googleapis.com/v2/token"},
    "a-level": {"rememberPasswordLevel": "vault"},
    "a-path": {"passwordNote": "02-Areas/how I keep passwords.md"},
    "a-number": {"maxTokens": 4096},
    "an-encoding": {"tokenEncoding": "cl100k_base"},
    "empty": {API: "", "password": ""},
    "a-placeholder": {API: "your-api-key-goes-here-1234"},
    "a-hotkey": {"hotkey": "Ctrl+Shift+K"},
    "a-shortcut": {"shortcutKey": "Ctrl+Shift+K"},
    "a-long-shortcut": {"shortcutKey": "CommandOrControl+Shift+Alt+F12"},
    "a-command": {"key": "obsidian-tasks-plugin:toggle-done"},
    "a-sort-key": {"sortKey": "file.frontmatter.dateModified_2|descending"},
    "a-storage-key": {"storageKey": "recent_files_of_the_vault_v2"},
    "a-name-with-key-inside": {"keyboardLayout": KEY},
}


@case
def c75_10_the_rule_by_a_table() -> None:
    for word, data in FOUND.items():
        ok(f"75-10-found-{word}", len(P.keys_in(json.dumps(data))) == 1, P.keys_in(json.dumps(data)))
    for word, data in NOT_FOUND.items():
        ok(f"75-10-not-found-{word}", not P.keys_in(json.dumps(data)), P.keys_in(json.dumps(data)))
    ok("75-10-a-known-shape-gives-the-field", P.keys_in(json.dumps(FOUND["a-known-shape"])) == ["k"])
    ok("75-10-no-JSON-is-read-as-text", P.keys_in("token = ghp_" + made_up(36)) == [P.NO_NAME])
    start = time.monotonic()
    P.keys_in(json.dumps({"key": "aA1-" * 50000 + "!", "hotkey": "a" * 200000 + "1234"}))
    ok("75-10-a-long-value-takes-no-time", time.monotonic() - start < 20)
    broken = json.dumps({"folder": "Drawings", API: KEY}, indent=2)[:-1] + ",\n}"  # one comma too many
    ok("75-10-no-JSON-and-no-known-shape", P.keys_in(broken) == [P.NO_NAME], P.keys_in(broken))
    ok("75-10-no-JSON-and-an-empty-field", not P.keys_in(broken.replace(KEY, "")))
    deep = "[" * 99999
    for sign in ("\ud83d", "\ude00", "\udcff"):  # half of a sign, as a name and in values: nothing raises
        names = [{f"api{sign}": {API: KEY}}, {"password": f"my{sign}pass"}, {API: KEY, "x": sign}]
        found = [P.keys_in(json.dumps(data)) for data in names]
        ok(f"75-10-half-a-sign-{ord(sign):x}", found == [[P.NO_NAME], ["password"], [API]], ascii(found))
    ok("75-10-a-broken-file-stops-nothing", P.keys_in(deep) == P.keys_in("") == [])
    overlay = HERE.parent / "release-overlay/.obsidian/plugins"
    shipped = {f.parent.name: P.keys_in(f.read_text(encoding="utf-8")) for f in overlay.glob("*/data.json")}
    ok("75-10-none-in-the-shipped-files", not any(shipped.values()), shipped)


@case
def c75_11_a_merge() -> None:
    v = with_settings("75-11", TENTH, TASKS)
    go(v)
    b = clone(v, "b")
    b.write(TASKS, settings(made_up(40, seed=11)))
    b.write("plan.md", "the other device's\n")
    b.git("commit", "-q", "-a", "-m", "from b")
    b.push()
    v.write("plan.md", "mine\n")
    v.save()
    pulled = v.git("pull", "-q", "--no-edit")
    v.write("plan.md", "both\n")
    v.write(TENTH, settings())
    said = v.save("merged")
    good = pulled.returncode != 0 and named(said, TENTH) and not named(said, TASKS)
    ok("75-11-the-merge-names-this-sides-key-alone", good and len(v.out("log", "-1", "--format=%P").split()) == 2, said)
    after = go(v)
    ok("75-11-the-next-save-names-the-others", named(after, TASKS) and not named(after, TENTH), after)
    ok("75-11-nothing-left-git", {TENTH, TASKS} <= set(v.files()) and not v.entries(), v.files())


@case
def c75_12_a_token_as_a_name() -> None:
    v = with_settings("75-12", TENTH)
    v.write(TENTH, json.dumps({"accounts": {KEY: {"token": made_up(40, seed=12)}}}))
    said = go(v)
    good = any("(a field)" in x for x in named(said, TENTH))
    ok("75-12-a-field", good and hidden(v, said) and hidden(v, said, key=made_up(40, seed=12)), said)


def half_an_emoji(key: str = KEY) -> str:
    """Settings as a plugin writes them that cut a name in the middle of an emoji: no UTF-8 holds such a name."""
    return json.dumps({"keys": {"work \ud83d": {"apiKey": key}}})


@case
def c75_19_half_a_sign_in_a_name() -> None:
    for word in ("a-local-note", "no-local-note"):
        v = with_settings(f"75-19-{word}", TENTH)
        if word == "a-local-note":
            v.write("mine.md", note("local", MINE))
        go(v)
        v.write(TENTH, half_an_emoji())
        said = go(v)
        line = (named(said, TENTH) or [""])[0]
        ok(f"75-19-{word}-is-named", "(a field)" in line and "Error" not in said, said)
        later = go(v)
        ok(f"75-19-{word}-its-upload-is-told", len(named(later, TENTH, "already pushed")) == 1, later)
        v.write(TENTH, settings(""))
        sound = go(v)
        ok(f"75-19-{word}-a-sound-file-is-silent", not named(sound, TENTH) and "Error" not in sound, sound)
        ok(f"75-19-{word}-the-note-stays-here", not v.in_remote("", MINE), sound)
        ok(f"75-19-{word}-is-printed-nowhere", hidden(v, said, later, sound), said)
        ok(f"75-19-{word}-the-state-is-read", TENTH in P.open_store(v.root).state["keyed"])


@case
def c75_20_a_listed_file_that_moves() -> None:
    folder = Path(TENTH).parent
    ways = {
        "a-folder": (lambda r: shutil.move(r / folder, r / "backup/a-tenth"), "backup/a-tenth/data.json"),
        "all-settings": (lambda r: shutil.move(r / ".obsidian", r / "config"), "config/plugins/a-tenth/data.json"),
        "a-copy": (lambda r: shutil.copy(r / TENTH, r / "backup/data.json"), "backup/data.json"),
    }
    for word, (act, place) in ways.items():
        for changed in (False, True) if word != "a-copy" else (False,):
            tag = f"75-20-{word}{'-and-changes' if changed else ''}"
            v = with_settings(tag)
            v.write("backup/old.txt", "a file of mine")
            v.write(TENTH, settings())
            r = v.tool("add", TENTH)
            first = go(v)
            act(v.root)
            if changed:
                v.write(place, settings(theme="dark"))  # written in place, as a plugin does
            said = go(v)
            if word != "a-copy":
                v.write(TENTH, settings(""))  # Obsidian starts, and the plugin writes its defaults
            later = go(v)
            ok(f"{tag}-stays-here", not v.in_remote("", KEY) and place not in v.files(), (r, said))
            ok(f"{tag}-is-on-the-list", place in v.entries(), (v.entries(), said))
            ok(f"{tag}-asks-nothing", "until you answer" not in said + later, said + later)
            ok(f"{tag}-is-printed-nowhere", hidden(v, first, said, later), said)
            ok(f"{tag}-the-others-go-up", "backup/old.txt" in v.files())


@case
def c75_20_settings_that_hold_nothing() -> None:
    v = with_settings("75-20-nothing")
    empty = '{"enabled": true, "items": [], "count": 3, "path": ""}'
    v.write(TENTH, empty)
    v.tool("add", TENTH)
    go(v)
    v.write("a.json", empty)
    said = go(v)
    ok("75-20-another-file-with-the-same-goes-up", "a.json" in v.files() and v.entries() == [TENTH], said)
    v.write(TENTH, settings())
    go(v)
    v.write("b.json", settings())
    v.write("c.json", empty)
    said = go(v)
    ok("75-20-from-the-first-text-on-it-is-followed", "b.json" in v.entries() and "c.json" in v.files(), said)
    ok("75-20-the-key-stays-here", not v.in_remote("", KEY), said)
    store = P.open_store(v.root)
    v.write("d.json", "{}")
    store.attachments()[TENTH].append(P.content_id(v.root, "d.json"))  # beta.14 recorded it, and the file has text now
    store.save()
    said = go(v)
    ok("75-20-an-older-record-of-nothing-ends", "d.json" in v.files() and "b.json" in v.entries(), said)
    bare = {'{"a": ""}': True, "": True, "[]": True, '{"a": "x"}': False, '{"a": ["x"]}': False, "{a": False}
    bare |= {f'{{"a": "{KEY}", "a": ""}}': False, f'{{"{KEY}": 1}}': False}
    found = {text: P.holds_nothing(text.encode()) for text in bare}
    ok("75-20-what-holds-nothing", found == bare, found)


@case
def c75_21_a_key_inside_a_name() -> None:
    short = KEY[:19]
    names = {
        "a-word-before": f"main {KEY}",
        "an-address": f"https://api.host/?token={KEY}",
        "a-sign-behind": f"{KEY}!",
        "a-login": f"me:{KEY}@host",
        "quoted": f'"{KEY}"',
        "nineteen-signs": short,
        "in-groups": "-".join(KEY[i : i + 5] for i in range(0, 20, 5)),
        "a-key-alone": KEY,
        "in-a-name": f"apiKey_{KEY}_token",
    }
    v = with_settings("75-21", TENTH)
    for n, (word, name) in enumerate(names.items()):
        v.write(TENTH, json.dumps({"accounts": {name: {"token": made_up(40, seed=2100 + n)}}}))
        said, later = go(v), go(v)
        ok(f"75-21-{word}-is-a-field", len(named(said, TENTH)) == 1 and "(a field)" in said, said)
        told = len(named(later, TENTH, "already pushed")) == 1 and "(a field)" in later
        ok(f"75-21-{word}-its-upload-too", told and v.in_remote("", name[:19] if word == "quoted" else name), later)
        parts = {short, KEY[5:10] + "-" + KEY[10:15]}
        ok(f"75-21-{word}-is-nowhere", all(hidden(v, said, later, *P.session_lines(v.root), key=k) for k in parts))
    clear = ("apiKey", "openAIAPIToken", "githubAccessToken", "License Key", "OPENAI_API_KEY", "oauth2Token", "clé")
    clear += ("rememberPasswordLevel", "readwiseToken", "pinecone_api_key", "elevenlabsApiKey")
    ok("75-21-a-plain-name-is-shown", all(map(P.plain_name, clear)), [n for n in clear if not P.plain_name(n)])
    signs = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    chance = [made_up(n, few, 7500 + i) for i in range(500) for n in (19, 24, 40) for few in ("", signs, signs[26:])]
    ok("75-21-no-key-by-chance", not any(map(P.plain_name, chance)), [n for n in chance if P.plain_name(n)])


@case
def c75_19_from_another_device() -> None:
    v = with_settings("75-19-pull", TENTH)
    v.write("mine.md", note("local", MINE))
    go(v)
    b = clone(v, "b")
    for text in (half_an_emoji(), settings("")):  # the later version is sound, the pushed one is still read
        b.write(TENTH, text)
        b.git("add", "-f", TENTH)
        b.git("commit", "-q", "-m", "from the phone")
    ok("75-19-the-phone-pushes", b.push().returncode == 0)
    v.git("pull", "-q", "--no-edit")
    v.write(TENTH, half_an_emoji(made_up(40, seed=19)))
    said = go(v)
    ok("75-19-a-pushed-version-stops-nothing", len(named(said, TENTH)) == 1 and "Error" not in said, said)


@case
def c75_19_a_folder_that_is_not_utf8() -> None:
    v = with_settings("75-19-folder")
    try:
        odd = os.fsdecode(b".obsidian/plugins/an-\xff-odd/data.json")
        (v.root / odd).parent.mkdir(parents=True)
    except (OSError, UnicodeError):
        return  # macOS and Windows make no such name
    v.write(odd, half_an_emoji())
    v.git("add", "-f", odd)
    said = go(v)
    ok("75-19-the-folder-is-named", "an-\ufffd-odd" in said and "looks like a key" in said, said)
    ok("75-19-the-folder-is-in-the-state", odd in P.open_store(v.root).state["keyed"])
    ok("75-19-the-folder-is-silent-later", "looks like a key" not in go(v))


@case
def c75_13_small_files_and_an_empty_place() -> None:
    v = with_settings("75-13")
    v.write(TENTH, "{}")
    v.tool("add", TENTH)
    for path in ("new.canvas", ".obsidian/app.json"):
        v.write(path, "{}")
    said = go(v)
    ok("75-13-others-with-the-same-content-go-up", {"new.canvas", ".obsidian/app.json"} <= set(v.files()), said)
    store = P.open_store(v.root)
    ok("75-13-no-content-is-recorded", store.attachments() == {TENTH: []}, store.attachments())
    store.attachments()[TENTH] = [P.content_id(v.root, TENTH)]  # as an older version recorded it
    store.save()
    v.write("older.canvas", "{}")
    said = go(v)
    ok("75-13-also-with-the-record-of-an-older-version", "older.canvas" in v.files(), said)
    (v.root / TENTH).unlink()
    v.write("table.json", '{"rows": []}')
    said = go(v)
    v.write(".obsidian/bookmarks.json", '{"items": []}')
    said += go(v)
    good = (
        {".obsidian/bookmarks.json", "table.json"} <= set(v.files())
        and "until you answer" not in said
        and v.entries() == [TENTH]
    )
    ok("75-13-an-empty-place-asks-nothing", good, said)


@case
def c75_14_unset() -> None:
    v = with_settings("75-14")
    v.write(TENTH, settings())
    v.write("a.csv", "1\n")
    v.tool("add", TENTH)
    v.tool("add", "a.csv")
    r, other = v.tool("unset", TENTH), v.tool("unset", "a.csv")
    words = (f"git add -f {TENTH}.", "A key in the file then goes up", "your choice; an agent", "run the same there")
    ok("75-14-the-new-sentence", r.returncode == 0 and all(w in r.stdout for w in words), r)
    said = go(v)
    ok("75-14-neither-in-git-nor-listed", TENTH not in v.files() and not v.entries(), said)
    ok("75-14-an-ordinary-file-as-before", "goes up with the next backup" in other.stdout, other)
    v.git("add", "-f", TENTH)
    said = go(v)
    ok("75-14-by-force-the-key-is-named", named(said, TENTH) and TENTH in v.files(), said)
    v.tool("add", TENTH)
    go(v)
    v.tool("unset", TENTH)
    v.git("add", "-f", TENTH)
    said = go(v)
    ok("75-14-and-named-again-after-another-unset", named(said, TENTH), said)


@case
def c75_15_no_remote() -> None:
    v = with_settings("75-15", TENTH, pushed=False)
    v.git("remote", "remove", "origin")
    v.write(TENTH, settings())
    said = v.save()
    ok("75-15-named-with-no-provider", "rc=0" in said and named(said, TENTH) and "provider" not in said, said)


@case
def c75_16_the_form_of_the_new_keys() -> None:
    v = with_settings("75-16", TENTH)
    v.write(TENTH, settings())
    go(v)
    file = v.root / ".git/stratum-local/state.json"
    good = json.loads(file.read_text(encoding="utf-8"))
    for key in ("replaced", "missing", "told", "uploaded", "judged", "keyed", "looked"):
        for other in ("x", {"a": "x"}, [1]):
            file.write_text(json.dumps({**good, key: other}), encoding="utf-8")
            r = v.tool("list")
            ok(f"75-16-{key}-{type(other).__name__}", r.returncode == 1 and f"`{key}` has another form" in r.stderr, r)


# ---- the message step without the shared library (SSR-T01, M) ------------------------------------------------------
def both_ways(v: Vault, text: str | None, at: Path | None = None) -> list:
    """`message <file>`, and the same through the parser: (exit code, output, errors, the file after) of each."""
    found = []
    for form in ([], ["--root="]):  # an empty --root goes to VAULT and then to the script's place, as no --root does
        file = v.root.parent / "message.txt"
        file.unlink(missing_ok=True)
        if text is not None:
            file.write_text(text, encoding="utf-8")
        before = file.read_bytes() if file.exists() else None  # with this system's line ends
        r = run([sys.executable, FILE, *form, "message", file], v.root, VAULT=str(at or v.root))
        found.append((r.returncode, r.stdout, r.stderr, file.read_bytes() if file.exists() else None, before))
    return found


@case
def c80_the_short_message_form_does_what_the_long_one_does() -> None:
    v, other = vault("c80"), vault("c80-other")
    v.write("mine.md", note("local"))
    v.save()
    other.write("theirs.md", note("local"))
    other.save()
    said = "a save of mine.md and theirs.md\n"
    short, long = both_ways(v, said)
    ok("80-a-local-name-as-the-long-way", short == long and short[0] == 0 and b"mine.md" not in short[3], (short, long))
    short, long = both_ways(v, said, other.root)
    named = b"mine.md" in short[3] and b"theirs.md" not in short[3]
    ok("80-VAULT-names-another-vault", short == long and short[0] == 0 and named, (short, long))
    short, long = both_ways(v, None)
    ok("80-a-missing-file-as-the-long-way", short == long and short[0] == 1, (short, long))
    (v.root / ".git/stratum-local/state.json").write_text("{", encoding="utf-8")
    short, long = both_ways(v, said)
    refused = short[0] == 1 and short[3] == short[4]  # the file as it was written, byte for byte
    ok("80-a-damaged-list-as-the-long-way", short == long and refused, (short, long))


@case
def c80_the_message_is_cleaned_without_the_shared_library() -> None:
    v = vault("c80-lib")
    v.write("mine.md", note("local"))
    v.save()
    scripts = v.root.parent / "tool"
    scripts.mkdir()
    for name in ("privacy_local.py", "owner_settings.py"):
        shutil.copy2(HERE / name, scripts / name)
    (scripts / "_vaultlib.py").write_text("def broken(:\n", encoding="utf-8")
    file = v.root.parent / "message.txt"
    file.write_text("a save of mine.md\n", encoding="utf-8")
    r = run([sys.executable, scripts / "privacy_local.py", "message", file], v.root, VAULT=str(v.root))
    ok("80-a-damaged-library-still-cleans", r.returncode == 0 and "mine.md" not in file.read_text("utf-8"), r)


def attempt(fn: Callable, results: list) -> None:
    """One case, with a list of its own for its results."""
    OWN.results = results
    fn()


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the cases of the local files.")
    ap.add_argument("word", nargs="?", default="", help="only the cases whose name holds this word")
    ap.add_argument("--part", default="1/1", metavar="m/M", help="only the m-th of M shares of the cases")
    ap.add_argument("--names", action="store_true", help="print the names of the chosen cases and run none")
    args = ap.parse_args()
    part = re.fullmatch(r"([1-9][0-9]?)/([1-9][0-9]?)", args.part)
    if not part or int(part[1]) > int(part[2]):
        shutil.rmtree(TMP, ignore_errors=True)
        ap.error(f"{args.part!r} is not a part such as 1/2")
    mine, many = int(part[1]), int(part[2])
    shares = [CASES[m::many] for m in range(many)]
    whole = sorted(c.__name__ for share in shares for c in share) == sorted({c.__name__ for c in CASES})
    chosen = [c for c in shares[mine - 1] if args.word in c.__name__]
    if args.names or not whole or (many > 1 and not chosen):
        shutil.rmtree(TMP, ignore_errors=True)
        print("\n".join(c.__name__ for c in chosen) if args.names and whole else "no case to run, or a case lost")
        return 0 if whole and chosen else 1
    if ABSENT:  # every case commits or pushes through the hooks
        shutil.rmtree(TMP, ignore_errors=True)
        print(
            "".join(f"SKIP {c.__name__}: this vault has no copy of the release's {', '.join(ABSENT)}\n" for c in chosen)
        )
        return 77
    if IN_PLACE:
        print(P.NOT_OF_RELEASE)
    close_the_door = open_the_door()
    ended = 0
    try:
        make_base()
        with ThreadPoolExecutor(4) as pool:
            jobs = [(c, own, pool.submit(attempt, c, own)) for c in chosen for own in [[]]]
            for fn, own, job in jobs:
                e = job.exception()  # whatever stopped a case is a failure with its name, and the others go on
                R.extend([*own, (f"{fn.__name__}-ran-to-its-end", False, repr(e))] if e else own)
                ended += 1
    finally:
        close_the_door()
        shutil.rmtree(TMP, ignore_errors=True)
    failed = [(n, g) for n, c, g in R if not c]
    for name, got in failed:
        print(f"FAIL {name} :: {got}")
    if many > 1:
        print(f"PART {mine}/{many}: {ended} of {len(CASES)} cases")
    way = "copies of a ready process" if WAY["text"] == CLIENT else "a new Python for each start"
    first = f", first failed: {failed[0][0]}" if failed else ""
    print(f"PRIVACY-LOCAL-TESTS {len(R) - len(failed)}/{len(R)}, WAY {way}{first}")
    return 1 if failed or ended != len(chosen) else 0


if __name__ == "__main__":
    sys.exit(main())
