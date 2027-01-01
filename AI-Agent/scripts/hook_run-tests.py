#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""hook_run-tests (SSR-T01): the one runner of the commit hooks decides exactly what the chain of steps decided.

A member vault is built once from the release's own files. Each case copies it twice: twin A has the release's hooks,
twin B the same hooks with the runner block cut out. Both make the same commit; the exit code, the output and the
resulting repository have to be equal, and the trace of twin A says which path decided. The other cases are the guards
of the runner and of git_memo, each with a control that fails when the guard is off. Nothing outside the temporary
folder is read or written, and nothing goes over the network.
Usage: hook_run-tests [word]      only the cases whose name holds the word"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path, PureWindowsPath
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

scrub_git_env()
for _name in ("VAULT", "OBSIDIAN_GIT", "STRATUM_HOOK_TRACE"):
    os.environ.pop(_name, None)

ROOT = HERE.parents[1]
TMP = Path(tempfile.mkdtemp(prefix="hr-tests-")).resolve()
WINDOWS = os.name == "nt"
REAL_GIT = shutil.which("git") or "git"
BASE = TMP / "base"
HOOKS = ("pre-commit", "commit-msg")
LIBRARY = "stratum-hooklib.sh"
FIRST = "# stratum: the fast path"
LAST = "# stratum: the steps one by one"
WARNING = re.compile(r"^warning: AI-Agent/scripts/hook_run\.py failed \(exit -?\d+\); the checks run one by one\.$")
DATE = "2026-01-01T00:00:00+00:00"
SECRET = "AKIA" + "QFAKETESTONLY234"  # put together here, so that this file holds no shape of a key
KEYED = "api_" + 'key = "Zq8vR2nLx7Tb4KmWc9PdHs3J"'
AUTHOR = "Co-Authored-" + "By: Claude <noreply@anthropic.com>"
NOTE = '---\narea: "[[Test]]"\ncreated: 2026-01-01\ntags:\n  - test\n{extra}---\n\n# {title}\n\n{body}\n'
AREA = "---\ntype: area\ncreated: 2026-01-01\ntags:\n  - test\n---\n\n# Test\n\nThe area of the trial.\n"
ARABIC = r"\u0645\u0644\u0627\u062d\u0638\u0629".encode("ascii").decode("unicode_escape")  # no Arabic literal ships
RESULTS: list[tuple[str, bool, str]] = []
LOCK = threading.Lock()
CASES: list[tuple[str, Callable[[], None]]] = []
SITE = os.pathsep.join(
    dict.fromkeys(
        [*os.environ.get("PYTHONPATH", "").split(os.pathsep), *(p for p in sys.path if p.endswith("-packages"))]
    )
).strip(os.pathsep)


def ok(name: str, cond: object, got: object = "") -> None:
    """Record one check."""
    with LOCK:
        RESULTS.append((name, bool(cond), str(got)[-3000:]))


def case(name: str) -> Callable:
    """Register a case."""

    def add(fn: Callable[[], None]) -> Callable[[], None]:
        CASES.append((name, fn))
        return fn

    return add


def note(title: str = "Note", body: str = "Text.", extra: str = "") -> str:
    """A note that the vault's rules accept."""
    return NOTE.format(title=title, body=body, extra=extra)


# ---- a member vault --------------------------------------------------------------------------------------------------
class Twin:
    """One copy of the base vault with a hooks folder of its own."""

    tmp = TMP  # the folder of this run, which Git Bash on Windows knows as /tmp/<name>

    def __init__(self, top: Path) -> None:
        self.top, self.root, self.hooks = top, top / "v", top / "hooks"
        self.trace = top / "trace.txt"
        config = top / "gitconfig"
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_EDITOR": "true",
            "GIT_AUTHOR_DATE": DATE,
            "GIT_COMMITTER_DATE": DATE,
            "PYTHONPATH": SITE,
            "STRATUM_HOOK_TRACE": str(self.trace),
        }
        config.write_text(
            "[user]\n\tname = t\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n[commit]\n"
            "\tgpgsign = false\n[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n[core]\n\tautocrlf = false\n",
            encoding="utf-8",
        )

    def run(self, command: list, cwd: Path | None = None, **env: str) -> tuple[int, str]:
        """(exit code, both streams in the order they were written)."""
        done = subprocess.run(
            [str(c) for c in command],
            cwd=cwd or self.root,
            env={**self.env, **env},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=600,
        )
        return done.returncode, done.stdout.decode("utf-8", "surrogateescape")

    def git(self, *args: str, cwd: Path | None = None, **env: str) -> str:
        """A git command that has to work."""
        code, out = self.run(["git", "-c", "core.quotePath=false", *args], cwd, **env)
        if code:
            raise RuntimeError(f"git {args}: {code}\n{out[-4000:]}")
        return out

    def write(self, rel: str, text: str | bytes) -> Path:
        """Write one file of the vault, byte for byte."""
        file = self.root / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return file

    def add(self, rel: str, text: str | bytes) -> None:
        """Write and stage one file."""
        self.write(rel, text)
        self.git("add", "--", rel)

    def edit(self, rel: str, old: str, new: str) -> None:
        """Replace a text that the file has to hold."""
        file = self.root / rel
        text = file.read_bytes().decode("utf-8")
        if old not in text:
            raise RuntimeError(f"{rel} holds no «{old}»")
        file.write_bytes(text.replace(old, new, 1).encode("utf-8"))

    def hook_edit(self, name: str, old: str, new: str) -> None:
        """The same in this twin's hooks; a hook that does not hold the text stays as it is."""
        file = self.hooks / name
        file.write_bytes(file.read_bytes().replace(old.encode(), new.encode(), 1))

    def traced(self) -> list[tuple[str, str, str]]:
        """(hook, path, exit code) of each run of the runner."""
        if not self.trace.exists():
            return []
        return [tuple(line.split("\t")[:3]) for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def steps(self) -> list[str]:
        """The steps that each run of the runner finished."""
        return [line.split("\t")[3] for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def state(self) -> str:
        """What the repository holds after the commit."""
        code, head = self.run(["git", "rev-parse", "-q", "--verify", "HEAD"])
        log = self.git("log", "-1", "--format=%T%n%B") if not code else ""
        return "\n".join([head, log, self.git("ls-files", "-s"), self.git("status", "--porcelain")])

    def clean(self, text: str) -> str:
        """Output with what differs between the two twins replaced."""
        for found in (str(self.top), self.top.as_posix()):
            text = text.replace(found, "<TWIN>")
        drive = re.match(r"([A-Za-z]):/(.*)", self.top.as_posix())
        if drive:  # Git Bash writes C:/x as /c/x; a token of its own, so that the two forms still differ
            text = text.replace(f"/{drive[1].lower()}/{drive[2]}", "<TWIN-SH>")
            if self.top.is_relative_to(self.tmp):  # under the temporary folder Git Bash writes /tmp/... instead
                rel = self.top.relative_to(self.tmp).as_posix()
                text = text.replace(f"/tmp/{self.tmp.name}/{rel}", "<TWIN-TMP>")
        text = re.sub(r"(?m)^CACHE.*$", "CACHE <...>", text)
        # equal scores come in no fixed order; the CR of a Windows line end stays at the end of the line
        text = re.sub(r"(?m)^PRIORITY ([^\r\n]*)", lambda m: "PRIORITY " + " | ".join(sorted(m[1].split(" | "))), text)
        text = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,64}\b", "<HASH>", text)
        return re.sub(r"\b\d+(\.\d+)?\s?(ms|seconds?|secs?|s)\b", "<TIME>", text)


@case("normaliser")
def c_normaliser() -> None:
    """`clean` on what Windows prints: CR LF, equal scores in any order, and the shell's name of a folder."""
    t = object.__new__(Twin)
    t.top = PureWindowsPath("C:/Users/runner/twin/a")
    t.tmp = PureWindowsPath("C:/Users/runner")
    one, two = "PRIORITY a (2) | b (2)\r\nnext\r\n", "PRIORITY b (2) | a (2)\r\nnext\r\n"
    ok("normaliser-equal-scores", t.clean(one) == t.clean(two), (t.clean(one), t.clean(two)))
    lost = two.replace("\r\n", "\n", 1)
    ok("normaliser-lost-cr-differs", t.clean(one) != t.clean(lost), t.clean(lost))
    short = "PRIORITY a (2)\r\n"
    ok("normaliser-lost-item-differs", t.clean(one) != t.clean(short), t.clean(short))
    sh, win = t.clean("/c/Users/runner/twin/a/v"), t.clean("C:/Users/runner/twin/a/v")
    ok("normaliser-shell-folder", sh == "<TWIN-SH>/v", sh)
    ok("normaliser-two-forms-differ", win == "<TWIN>/v" and sh != win, (sh, win))
    other = t.clean("/c/Users/runner/twin/b/v")
    ok("normaliser-other-folder-stays", other == "/c/Users/runner/twin/b/v", other)
    # Git Bash mounts the temporary folder as /tmp, and then writes a folder under it that way
    tmp = t.clean("/tmp/runner/twin/a/v")
    ok("normaliser-temp-folder", tmp == "<TWIN-TMP>/v", tmp)
    ok("normaliser-temp-form-differs", tmp not in (sh, win), (tmp, sh, win))
    other = t.clean("/tmp/runner/twin/b/v")
    ok("normaliser-other-temp-folder-stays", other == "/tmp/runner/twin/b/v", other)


def without_block(text: str) -> str:
    """A hook with the runner block cut out."""
    lines = text.split("\n")
    if FIRST not in lines or LAST not in lines:
        return text
    return "\n".join(lines[: lines.index(FIRST)] + lines[lines.index(LAST) + 1 :])


def twins(name: str, cut: bool = True) -> tuple[Twin, Twin]:
    """Two copies of the base; B's hooks lose the runner block."""
    made = []
    for side in ("a", "b"):
        top = TMP / name / side
        shutil.copytree(BASE / "v", top / "v", symlinks=True)
        shutil.copytree(top / "v" / ".githooks", top / "hooks")
        twin = Twin(top)
        twin.git("config", "core.hooksPath", twin.hooks.as_posix())
        made.append(twin)
    if cut:
        for hook in HOOKS:
            file = made[1].hooks / hook
            file.write_bytes(without_block(file.read_bytes().decode("utf-8")).encode("utf-8"))
    return made[0], made[1]


# ---- the twins -------------------------------------------------------------------------------------------------------
FAST = [("pre-commit", "fast", "10"), ("commit-msg", "fast", "10")]
REFUSED = [("pre-commit", "fast", "3")]
REFUSED_MESSAGE = [("pre-commit", "fast", "10"), ("commit-msg", "fast", "3")]


def commit(twin: Twin, args: tuple = ("commit", "-m", "a save"), folder: str = ".", **env: str) -> tuple[int, str]:
    """The commit of a case; the trace starts empty."""
    twin.trace.unlink(missing_ok=True)
    return twin.run(["git", "-c", "core.quotePath=false", *args], twin.root / folder, **env)


def compare(name: str, setup: Callable, want: object, **more: Any) -> None:  # noqa: ANN401
    """Twin A and twin B after the same preparation and the same commit.

    want: the trace of A; «broken»: one warning more than B; «decision»: only the exit code and the repository count."""
    a, b = twins(name)
    said = []
    for twin in (a, b):
        run = setup(twin) or {}
        said.append(commit(twin, **run))
    (code_a, out_a), (code_b, out_b) = said
    lines_a, lines_b = a.clean(out_a).split("\n"), b.clean(out_b).split("\n")
    warned = sum(bool(WARNING.match(line)) for line in lines_a)
    if want == "broken":
        lines_a = [line for line in lines_a if not WARNING.match(line)]
        ok(f"{name}-warns", warned >= 1, out_a)
    ok(f"{name}-same-exit", code_a == code_b, (code_a, code_b, out_a, out_b))
    # a runner cut inside a statement prints why it did not load, before the one warning
    if want != "decision" and not name.endswith(("-half", "-before-last-line")):
        ok(f"{name}-same-output", lines_a == lines_b, diff(lines_b, lines_a))
    ok(f"{name}-same-repository", a.state() == b.state(), diff(b.state().split("\n"), a.state().split("\n")))
    if isinstance(want, list):
        ok(f"{name}-path", a.traced() == want and not warned, (a.traced(), out_a))
    if want in ("broken", "decision"):
        broke = "commit-msg" if "git_rules" in name else "pre-commit"
        ok(f"{name}-no-fast-pass", (broke, "fast", "10") not in a.traced(), a.traced())
    ok(f"{name}-twin-b-has-no-runner", b.traced() == [], b.traced())
    if more.get("check"):
        more["check"](name, a, code_a, out_a)
    shutil.rmtree(TMP / name, ignore_errors=True)


def diff(one: list, two: list) -> str:
    """The lines that differ."""
    gone = [f"- {line}" for line in one if line not in two]
    return "\n".join(gone[:20] + [f"+ {line}" for line in two if line not in one][:20])


def scenario(name: str, want: object = FAST, **more: Any) -> Callable:  # noqa: ANN401
    """Register a twin scenario; the function prepares one twin and returns the arguments of the commit."""

    def add(setup: Callable) -> Callable:
        case(name)(lambda: compare(name, setup, want, **more))
        return setup

    return add


def refused(name: str, twin: Twin, code: int, out: str) -> None:
    """The commit did not happen."""
    ok(f"{name}-is-refused", code != 0, out)


def passed(name: str, twin: Twin, code: int, out: str) -> None:
    """The commit happened."""
    ok(f"{name}-passes", code == 0, out)


@scenario("clean-note", check=passed)
def s_clean(t: Twin) -> None:
    t.add("03-Resources/new.md", note())


@scenario("edited-note")
def s_edited(t: Twin) -> None:
    t.add("03-Resources/base.md", note("Base", "Changed."))


@scenario("deletion-only")
def s_deletion(t: Twin) -> None:
    t.git("rm", "-q", "03-Resources/base.md")


@scenario("first-commit")
def s_first(t: Twin) -> None:
    shutil.rmtree(t.root / ".git", onerror=lambda fn, path, _e: (os.chmod(path, 0o700), fn(path)))
    t.git("init", "-q")
    t.git("config", "core.hooksPath", t.hooks.as_posix())
    t.git("add", "-A")


@scenario("commit-a")
def s_commit_a(t: Twin) -> dict:
    t.write("03-Resources/base.md", note("Base", "Changed."))
    return {"args": ("commit", "-a", "-m", "all")}


@scenario("commit-paths")
def s_commit_paths(t: Twin) -> dict:
    t.add("03-Resources/one.md", note("One"))
    t.add("03-Resources/two.md", note("Two"))
    return {"args": ("commit", "-m", "one", "--", "03-Resources/one.md")}


@scenario("merge-commit")
def s_merge(t: Twin) -> None:
    t.git("switch", "-q", "-c", "other")
    t.add("03-Resources/theirs.md", note("Theirs"))
    t.git("commit", "-q", "-m", "theirs")
    t.git("switch", "-q", "main")
    t.add("03-Resources/ours.md", note("Ours"))
    t.git("commit", "-q", "-m", "ours")
    t.git("merge", "-q", "--no-ff", "--no-commit", "other")


@scenario("obsidian-backup")
def s_backup(t: Twin) -> dict:
    t.add(f"03-Resources/{ARABIC}.md", note("Backup"))
    return {"args": ("commit", "-m", "vault backup: 2026-01-01"), "OBSIDIAN_GIT": "1"}


@scenario("rename-non-english")
def s_rename(t: Twin) -> None:
    t.git("mv", "03-Resources/base.md", f"03-Resources/{ARABIC}.md")


@scenario("names-with-space-and-ampersand")
def s_spaces(t: Twin) -> None:
    t.add(f"03-Resources/a b & {ARABIC}.md", note())
    t.add("Attachments/a b & c.pdf", "x\n")


if not WINDOWS:

    @scenario("names-that-git-quotes")
    def s_quoted(t: Twin) -> None:
        for name in ('a"quote', "a\\slash", "a\ttab"):
            t.add(f"03-Resources/{name}.md", note())
            t.add(f"Attachments/{name}.pdf", "x" * (6 * 1024 * 1024))


@scenario("readme-changed")
def s_readme(t: Twin) -> None:
    t.edit("README.md", "\n", "\nOne more line.\n")
    t.git("add", "README.md")


@scenario("large-attachment")
def s_large(t: Twin) -> None:
    t.add("Attachments/big.pdf", "x" * (6 * 1024 * 1024))


@scenario("project-without-progress-line")
def s_progress(t: Twin) -> None:
    file = t.root / "01-Projects/demo/demo.md"
    t.add("01-Projects/demo/demo.md", file.read_bytes() + b"\nA change with no dated line.\n")


@scenario("non-english-in-agent-folder", REFUSED, check=refused)
def s_agent_name(t: Twin) -> None:
    t.add(f"AI-Agent/scratch-notes/{ARABIC}.md", note())


@scenario("folder-check-block", REFUSED, check=refused)
def s_block(t: Twin) -> None:
    file = t.root / "AI-Agent/owner.md"
    file.write_bytes(file.read_bytes() + b"- folder_check: block\n")
    t.add(f"03-Resources/{ARABIC}.md", note())


@scenario("team-mode-rule-file")
def s_team(t: Twin) -> None:
    file = t.root / "AI-Agent/owner.md"
    text = re.sub(rb"(?m)^(- team mode[^:]*:).*$", rb"\1 yes", file.read_bytes())
    file.write_bytes(re.sub(rb"(?m)^(- team lead[^:]*:).*$", rb"\1 someone-else", text))
    t.add(".github/pull_request_template.md", "A changed rule file.\n")


@scenario("bad-frontmatter", REFUSED, check=refused)
def s_frontmatter(t: Twin) -> None:
    t.add("03-Resources/bad.md", "---\narea: [unclosed\ncreated: 2026-01-01\n---\n\n# Bad\n")


@scenario("planted-secret", REFUSED, check=refused)
def s_secret(t: Twin) -> None:
    t.add("03-Resources/leak.md", note("Leak", f"{SECRET}\n\n{KEYED}"))


@scenario("broken-script-staged", REFUSED, check=refused)
def s_suites(t: Twin) -> None:
    t.add("AI-Agent/scripts/zz_planted.py", "def broken(:\n")


def left_out(name: str, twin: Twin, code: int, out: str) -> None:
    """The local note is not in the commit, and the output names it."""
    held = twin.git("log", "--all", "--name-only", "--format=")
    ok(f"{name}-note-stays-out", "mine.md" not in held and "mine.md" in out, (held, out))


@scenario("local-note", check=left_out)
def s_local(t: Twin) -> None:
    t.add("03-Resources/mine.md", note("Mine", "Stays.", "privacy: local\n"))
    t.add("03-Resources/shared.md", note("Shared"))


@scenario("gitignore-hides-notes", REFUSED, check=refused)
def s_ignore(t: Twin) -> None:
    file = t.root / ".gitignore"
    t.add(".gitignore", file.read_bytes() + b"03-Resources/\n")


@scenario("ai-coauthor-line", REFUSED_MESSAGE, check=refused)
def s_coauthor(t: Twin) -> dict:
    t.add("03-Resources/new.md", note())
    return {"args": ("commit", "-m", f"a note\n\n{AUTHOR}")}


@scenario("commit-from-subfolder", check=passed)
def s_subfolder(t: Twin) -> dict:
    t.add("03-Resources/new.md", note())
    return {"folder": "03-Resources"}


@scenario("commit-from-linked-worktree", check=passed)
def s_worktree(t: Twin) -> dict:
    t.git("worktree", "add", "-q", "-b", "side", str(t.top / "wt"))
    make_python(t.top / "wt")
    (t.top / "wt" / "03-Resources" / "new.md").write_text(note(), encoding="utf-8", newline="\n")
    t.git("add", "03-Resources/new.md", cwd=t.top / "wt")
    return {"folder": "../wt"}


# ---- each script replaced --------------------------------------------------------------------------------------------
STUB_SCRIPTS = (
    "privacy_local",
    "progress_check",
    "folder_check",
    "team_mode",
    "large_attachments",
    "readme_check",
    "project_repo",
    "audit",
    "consumer_suites",
    "git_rules",
)
STUBS = {
    "crash": "print('planted out')\nraise RuntimeError('planted crash')\n",
    "exit3": "import sys\nprint('planted refusal')\nsys.exit(3)\n",
    "exit1": "import sys\nsys.exit('planted failure')\n",
    "exit0": "import os\nos._exit(0)\n",
}


def stubbed(script: str, kind: str) -> Callable:
    """Replace one script in the working tree; the commit is a clean note."""

    def setup(t: Twin) -> None:
        t.add("03-Resources/new.md", note())
        if script == "readme_check":
            s_readme(t)
        t.write(f"AI-Agent/scripts/{script}.py", STUBS[kind])

    return setup


for _script in STUB_SCRIPTS:
    for _kind in STUBS:
        # a process that ends inside the runner ends the runner: one warning, then the chain
        _want = "decision" if _kind == "exit0" else None
        case(f"stub-{_script}-{_kind}")(
            lambda s=_script, k=_kind, w=_want: compare(f"stub-{s}-{k}", stubbed(s, k), w or "same")
        )


def taken_out_then_crash(t: Twin) -> None:
    """privacy_local does its whole work, and then fails."""
    t.edit(
        "AI-Agent/scripts/privacy_local.py",
        'if __name__ == "__main__":\n    sys.exit(main())',
        'if __name__ == "__main__":\n    main()\n    if "--staged" in sys.argv:\n        raise RuntimeError("late")\n'
        "    sys.exit(0)",
    )


def privacy_crash(late: bool, other: bool) -> Callable:
    """A local note staged, privacy_local failing at once or late, with or without another local note."""

    def setup(t: Twin) -> None:
        if other:
            t.write("02-Areas/other.md", note("Other", "Here.", "privacy: local\n"))
            exclude = t.root / ".git/info/exclude"
            exclude.write_text(
                "# stratum: local files\n/02-Areas/other.md\n# stratum: end of the local files\n", encoding="utf-8"
            )
        t.add("03-Resources/mine.md", note("Mine", "Stays.", "privacy: local\n"))
        t.add("03-Resources/shared.md", note("Shared"))
        if late:
            taken_out_then_crash(t)
        else:
            t.write("AI-Agent/scripts/privacy_local.py", STUBS["crash"])

    return setup


def told(name: str, twin: Twin, code: int, out: str) -> None:
    """The note left the commit and the member reads its name."""
    ok(f"{name}-told", "mine.md" in out, out)


for _late in (False, True):
    for _other in (False, True):
        _name = f"privacy-crash-{'late' if _late else 'early'}-{'with' if _other else 'without'}-other"
        case(_name)(
            lambda n=_name, la=_late, o=_other: compare(
                n, privacy_crash(la, o), "same", **({"check": told} if la else {})
            )
        )


# ---- the member table ------------------------------------------------------------------------------------------------
def ran_chain(name: str, twin: Twin, code: int, out: str) -> None:
    """Both hooks answered 4 or did not ask the runner: no warning."""
    ok(f"{name}-no-warning", "hook_run.py failed" not in out, out)


def member_check(where: str) -> Callable:
    """A member's own line in pre-commit."""

    def setup(t: Twin) -> None:
        line = "echo member-check >&2\n"
        marks = {"end": "\nexit 0\n", "between": f"\n{LAST}\n", "above": f"\n{FIRST}\n"}
        for twin_hook in ("pre-commit",):
            text = (t.hooks / twin_hook).read_bytes().decode("utf-8")
            mark = marks[where] if marks[where] in text else "\nstratum_privacy "
            place = text.rindex(mark) + 1
            (t.hooks / twin_hook).write_bytes((text[:place] + line + text[place:]).encode("utf-8"))
        t.add("03-Resources/new.md", note())

    return setup


def member_ran(name: str, twin: Twin, code: int, out: str) -> None:
    """The member's line ran, once."""
    ok(f"{name}-member-line-ran", out.count("member-check") == 1, out)


CHAINED = [("pre-commit", "chain", "4"), ("commit-msg", "fast", "10")]
for _where, _want in (("end", CHAINED), ("between", CHAINED), ("above", FAST)):
    case(f"member-check-{_where}")(
        lambda w=_where, t=_want: compare(f"member-check-{w}", member_check(w), t, check=member_ran)
    )


@scenario("member-comments-a-step-out", CHAINED, check=passed)
def s_commented(t: Twin) -> None:
    t.hook_edit("pre-commit", '\n"$PY" AI-Agent/scripts/audit.py', '\n# "$PY" AI-Agent/scripts/audit.py')
    t.add("03-Resources/leak.md", note("Leak", SECRET))


@scenario("member-changes-the-library", [("pre-commit", "chain", "4"), ("commit-msg", "chain", "4")], check=ran_chain)
def s_library(t: Twin) -> None:
    t.hook_edit(LIBRARY, "the commit goes on", "the commit goes on, says my library")
    t.add("03-Resources/new.md", note())


@scenario("comment-and-crlf-keep-the-fast-path")
def s_crlf(t: Twin) -> None:
    for name in (*HOOKS, LIBRARY):
        file = t.hooks / name
        text = file.read_bytes().replace(b"\n" + LAST.encode(), b"\n# my comment\n\n" + LAST.encode())
        if name == LIBRARY:
            text = b"# my comment\n" + text
        file.write_bytes(text.replace(b"\n", b"\r\n") if WINDOWS else text)
    t.add("03-Resources/new.md", note())


@scenario("older-library", [("pre-commit", "chain", "4"), ("commit-msg", "chain", "4")], check=ran_chain)
def s_older(t: Twin) -> None:
    t.hook_edit(LIBRARY, "stratum_rules() {", "stratum_rules_of_an_older_release() {")
    t.add("03-Resources/new.md", note())


@scenario("no-library", [], check=refused)
def s_no_library(t: Twin) -> None:
    (t.hooks / LIBRARY).unlink()
    t.add("03-Resources/new.md", note())


@scenario("library-without-privacy", [], check=refused)
def s_no_privacy(t: Twin) -> None:
    (t.hooks / LIBRARY).write_text("# an old library\n", encoding="utf-8")
    t.add("03-Resources/new.md", note())


@scenario("no-runner-file", [], check=ran_chain)
def s_no_runner(t: Twin) -> None:
    t.add("03-Resources/new.md", note())
    (t.root / "AI-Agent/scripts/hook_run.py").unlink(missing_ok=True)


@scenario("privacy-script-of-before", check=passed)
def s_kept_privacy(t: Twin) -> None:
    file = t.root / "AI-Agent/scripts/privacy_local.py"
    file.write_bytes(file.read_bytes().replace(b'sys.modules.get("git_memo")', b"None"))
    t.add("03-Resources/new.md", note())


@scenario("no-venv")
def s_no_venv(t: Twin) -> None:
    t.add("03-Resources/new.md", note())
    shutil.rmtree(t.root / ".venv")
    text = f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n'
    t.write("AI-Agent/vault-python", text).chmod(0o755)


@case("edited-hook-keeps-the-old-chain")
def c_old_hook() -> None:
    a, _ = twins("old-hook", cut=False)
    for hook in HOOKS:
        file = a.hooks / hook
        file.write_bytes(without_block(file.read_bytes().decode("utf-8")).encode("utf-8"))
    a.add("03-Resources/new.md", note())
    code, out = commit(a)
    ok("old-hook-passes-alone", code == 0 and a.traced() == [], (code, out))


# ---- a dead runner ---------------------------------------------------------------------------------------------------
def cut_after_imports(text: str) -> str:
    """The file up to its first function or class."""
    return text[: re.search(r"(?m)^(class|def|[A-Z_]+ =)", text).start()]


def cut_last_line(text: str) -> str:
    """The file without its last line."""
    return text.rstrip("\n").rsplit("\n", 1)[0] + "\n"


DEAD = {
    "empty": lambda text: "",
    "after-imports": cut_after_imports,
    "before-last-line": cut_last_line,
    "half": lambda text: text[: len(text) // 2],
    "no-git-memo": None,
}


def kill_runner(t: Twin, kind: str) -> None:
    """Make the runner of this twin dead in one way."""
    file = t.root / "AI-Agent/scripts/hook_run.py"
    if kind == "no-git-memo":
        (t.root / "AI-Agent/scripts/git_memo.py").unlink()
    elif file.exists():
        file.write_bytes(DEAD[kind](file.read_bytes().decode("utf-8")).encode("utf-8"))


def dead_refuses(name: str, twin: Twin, code: int, out: str) -> None:
    """The secret is refused and the local note stays out of every commit."""
    held = twin.git("log", "--all", "--name-only", "--format=")
    ok(f"{name}-secret-refused", code != 0 and "leak.md" not in held and "mine.md" not in held, (code, out))
    ok(f"{name}-note-left-the-commit", "mine.md" not in twin.git("diff", "--cached", "--name-only"), out)


def dead(kind: str) -> Callable:
    """A planted secret and a local note under a dead runner."""

    def setup(t: Twin) -> None:
        s_secret(t)
        t.add("03-Resources/mine.md", note("Mine", "Stays.", "privacy: local\n"))
        kill_runner(t, kind)

    return setup


for _kind in DEAD:
    case(f"dead-runner-{_kind}")(lambda k=_kind: compare(f"dead-runner-{k}", dead(k), "broken", check=dead_refuses))


@case("dead-runner-control")
def c_dead_control() -> None:
    """A hook that took exit 0 for success would let the secret through: the exit code is the guard."""
    a, _ = twins("dead-control", cut=False)
    a.hook_edit("pre-commit", '[ "$rc" -eq 10 ] && exit 0', '[ "$rc" -eq 0 ] && exit 0')
    s_secret(a)
    kill_runner(a, "empty")
    code, out = commit(a)
    ok("control-exit-zero-would-pass-the-secret", code == 0, out)


# ---- a bad answer of git ---------------------------------------------------------------------------------------------
RUNNER = "-c core.quotepath=off "  # how the runner, and no step, starts git
RAW = RUNNER + "diff --cached --raw -z --no-abbrev --no-renames"
PROGRESS = RUNNER + "-c core.quotePath=false diff --cached -U0 --no-color -- 01-Projects/"


def git_stub(t: Twin, pattern: str, action: str) -> None:
    """A `git` first on the hook's PATH that answers one command in its own way."""
    home = t.top / "home"
    file = home / ".local/bin/git"
    file.parent.mkdir(parents=True)
    file.write_text(
        f'#!/bin/sh\ncase "$*" in\n  "{pattern}") {action} ;;\nesac\nexec "{REAL_GIT}" "$@"\n', encoding="utf-8"
    )
    file.chmod(0o755)
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    t.env.update(HOME=str(home), XDG_CACHE_HOME=cache)


def bad_git(pattern: str, action: str, setup: Callable) -> Callable:
    """The scenario with a stubbed git."""

    def prepared(t: Twin) -> None:
        setup(t)
        git_stub(t, pattern, action)

    return prepared


def only_privacy_ran(name: str, twin: Twin, code: int, out: str) -> None:
    """Exit 5, and no step was fed after the bad answer."""
    first = twin.traced()[:1]
    ok(f"{name}-exit-5", first == [("pre-commit", "chain", "5")], (twin.traced(), out))


def fed_nothing(*kept: str) -> Callable:
    """Exit 5 after these steps and no more."""

    def check(name: str, twin: Twin, code: int, out: str) -> None:
        only_privacy_ran(name, twin, code, out)
        ok(f"{name}-steps", twin.traced() and twin.steps()[0] == ",".join(kept), twin.traced() and twin.steps())

    return check


if not WINDOWS:  # the stub is a shell script, which Python on Windows does not start as `git`
    for _name, _pattern, _action, _setup, _kept in (
        ("raw-fails", RAW, "exit 128", s_clean, ("privacy_local",)),
        ("raw-half-a-record", RAW, "printf ':100644 100644 abc'; exit 0", s_clean, ("privacy_local",)),
        ("raw-record-without-a-path", RAW, "printf ':bad\\\\0x\\\\0'; exit 0", s_clean, ("privacy_local",)),
        ("name-list-fails", PROGRESS, "exit 128", s_progress, ("privacy_local",)),
    ):
        case(f"bad-git-{_name}")(
            lambda n=_name, p=_pattern, a=_action, s=_setup, k=_kept: compare(
                f"bad-git-{n}", bad_git(p, a, s), "decision", check=fed_nothing(*k)
            )
        )

    @case("bad-git-control")
    def c_git_control() -> None:
        """An empty answer that is taken as good changes what a step says: the answer matters."""
        a, b = twins("git-control")
        for t in (a, b):
            s_team(t)
        git_stub(a, RAW, "exit 0")
        said_a, said_b = commit(a)[1], commit(b)[1]
        ok("control-empty-git-answer-loses-the-team-warning", a.clean(said_a) != b.clean(said_b), said_a)


# ---- the edited hook and the hashes ----------------------------------------------------------------------------------
def runner_module() -> Any:  # noqa: ANN401
    """hook_run as a module, or None where there is none yet."""
    try:
        import hook_run
    except ImportError:
        return None
    return hook_run


@case("hashes-match-the-shipped-files")
def c_hashes() -> None:
    runner = runner_module()
    ok("runner-exists", runner is not None, "no hook_run.py")
    if runner is None:
        return
    folders = [BASE / "v" / ".githooks"]
    if (ROOT / "AI-Agent/release-overlay/.githooks").is_dir():
        folders.append(ROOT / "AI-Agent/release-overlay/.githooks")
    for number, folder in enumerate(folders):
        for hook in HOOKS:
            text = (folder / hook).read_bytes()
            ok(f"hash-{number}-{hook}", runner.hook_digest(text) == runner.HOOK_HASHES[hook], runner.hook_digest(text))
        library = (folder / LIBRARY).read_bytes()
        ok(f"hash-{number}-library", runner.digest(library) == runner.LIBRARY_HASH, runner.digest(library))
    ok("hash-two-markers-is-none", runner.hook_digest(f"{FIRST}\nx\n{FIRST}\n".encode()) is None)
    ok("hash-no-marker-is-none", runner.hook_digest(b"x\n") is None)


def chain_steps(hook: str) -> list[tuple[str, tuple]]:
    """(script, arguments) of each step of the chain, as the shipped hook starts them."""
    text = (BASE / "v" / ".githooks" / hook).read_text(encoding="utf-8")
    text = text.split(f"\n{LAST}\n")[-1]
    found = []
    for line in text.split("\n"):
        if line.lstrip().startswith("#"):
            continue
        m = re.search(r'"\$PY" AI-Agent/scripts/(\w+)\.py((?: +(?:--?[\w-]+|[a-z][\w-]*|"\$1"))*)', line)
        if m:
            found.append((m.group(1), tuple(m.group(2).replace('"$1"', "$1").split())))
    return found


def declared(steps: tuple) -> list[tuple[str, tuple]]:
    """(script, arguments) of the runner's table."""
    return [(s.script, tuple(s.args)) for s in steps]


@case("parity-of-the-table-with-the-chain")
def c_parity() -> None:
    runner = runner_module()
    if runner is None:
        ok("parity", False, "no hook_run.py")
        return
    for hook in HOOKS:
        chain, table = chain_steps(hook), declared(runner.STEPS[hook])
        ok(f"parity-{hook}", chain == table and chain, (chain, table))
        ok(f"parity-control-{hook}", chain != table[1:] and chain != table[:-1])


@case("hash-guard-control")
def c_hash_control() -> None:
    """With the comparison off, a member's added check is skipped: the comparison is the guard."""
    a, _ = twins("hash-control", cut=False)
    file = a.root / "AI-Agent/scripts/hook_run.py"
    if not file.exists():
        ok("control-hash-guard", False, "no hook_run.py")
        return
    a.edit("AI-Agent/scripts/hook_run.py", "    if not release_text(", "    if False and not release_text(")
    member_check("end")(a)
    code, out = commit(a)
    ok("control-without-the-hashes-a-member-line-is-skipped", code == 0 and "member-check" not in out, out)


# ---- each blocking step on the fast path -----------------------------------------------------------------------------
def blocks(script: str) -> Callable:
    """The step answers 3."""

    def setup(t: Twin) -> None:
        t.add("03-Resources/new.md", note())
        t.write(f"AI-Agent/scripts/{script}.py", STUBS["exit3"])

    return setup


for _script in ("team_mode", "project_repo", "audit", "consumer_suites", "folder_check", "privacy_local"):
    case(f"blocks-{_script}")(lambda s=_script: compare(f"blocks-{s}", blocks(s), REFUSED, check=refused))
case("blocks-git_rules")(lambda: compare("blocks-git_rules", blocks("git_rules"), REFUSED_MESSAGE, check=refused))


@scenario("blocks-project-stage", REFUSED, check=refused)
def s_project(t: Twin) -> None:
    file = t.root / "AI-Agent/owner.md"
    file.write_bytes(file.read_bytes() + b"- project_stage_check: block\n")
    t.write("01-Projects/inner/.stratum-project", "level: 1\n")
    t.write("01-Projects/inner/a.md", note())
    t.git("add", "-f", "01-Projects/inner/a.md")


# ---- capture, the console and a broken stderr ------------------------------------------------------------------------
BOTH = (
    "import sys\nprint('out one')\nprint('err one', file=sys.stderr)\nprint('out two')\n"
    "print('err two', file=sys.stderr)\nraise RuntimeError('planted crash')\n"
)


def planted_output(script: str) -> Callable:
    """A captured step that writes to both streams and then raises; a later step still prints."""

    def setup(t: Twin) -> None:
        s_progress(t)
        t.write(f"AI-Agent/scripts/{script}.py", BOTH)

    return setup


def after_capture(name: str, twin: Twin, code: int, out: str) -> None:
    """The streams are back: the warning of a later step is there."""
    ok(f"{name}-streams-restored", "[progress-check] warning" in out, out)


for _script in ("privacy_local", "git_rules"):
    case(f"capture-{_script}")(
        lambda s=_script: compare(f"capture-{s}", planted_output(s), "same", check=after_capture)
    )


@case("no-dup2")
def c_dup2() -> None:
    file = HERE / "hook_run.py"
    if not file.exists():
        ok("no-dup2", False, "no hook_run.py")
        return
    tree = ast.parse(file.read_bytes())
    used = [n.lineno for n in ast.walk(tree) if getattr(n, "attr", getattr(n, "id", "")) == "dup2"]
    ok("no-dup2", not used, used)


def broken_stderr(t: Twin, hook: str, *args: str) -> int:
    """The runner's exit code when every write to stderr fails."""
    read, write = os.pipe()
    os.close(read)
    try:
        done = subprocess.run(
            [sys.executable, "AI-Agent/scripts/hook_run.py", hook, str(t.hooks), *args],
            cwd=t.root,
            env={**t.env, "PYTHONUTF8": "1"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=write,
            check=False,
            timeout=600,
        )
    finally:
        os.close(write)
    return done.returncode


@case("refusal-with-a-broken-stderr")
def c_broken() -> None:
    a, _ = twins("broken-stderr", cut=False)
    a.write("msg.txt", f"a note\n\n{AUTHOR}\n")
    code = broken_stderr(a, "commit-msg", "msg.txt")
    ok("broken-stderr-message-is-3", code == 3, code)
    s_ignore(a)
    code = broken_stderr(a, "pre-commit")
    ok("broken-stderr-privacy-is-3", code == 3, code)


def on_console(t: Twin, message: str) -> tuple[int, str]:
    """`git commit` with its three streams on a terminal of its own."""
    command = ["git", "commit", "-q", "-m", message]
    if WINDOWS:
        flags = subprocess.CREATE_NEW_CONSOLE
        done = subprocess.run(command, cwd=t.root, env=t.env, creationflags=flags, check=False, timeout=600)
        return done.returncode, ""
    import pty

    main, side = pty.openpty()
    said = bytearray()
    with subprocess.Popen(command, cwd=t.root, env=t.env, stdin=side, stdout=side, stderr=side) as running:
        os.close(side)
        while True:
            try:
                piece = os.read(main, 4096)
            except OSError:
                break
            if not piece:
                break
            said += piece
        running.wait(timeout=600)
    os.close(main)
    return running.returncode, said.decode("utf-8", "replace")


@case("console")
def c_console() -> None:
    a, _ = twins("console", cut=False)
    a.add("03-Resources/new.md", note())
    head = a.git("rev-parse", "HEAD")
    a.trace.unlink(missing_ok=True)
    code, out = on_console(a, f"a note\n\n{AUTHOR}")
    lines = a.trace.read_text(encoding="utf-8").splitlines() if a.trace.exists() else []
    ok("console-coauthor-refused", code != 0 and a.git("rev-parse", "HEAD") == head, out)
    ok("console-trace-says-terminal", lines and all(x.endswith("\tterminal") for x in lines), lines)
    ok("console-fast-refusal", a.traced() == REFUSED_MESSAGE, a.traced())
    a.add("03-Resources/mine.md", note("Mine", "Stays.", "privacy: local\n"))
    a.trace.unlink(missing_ok=True)
    code, out = on_console(a, "with a local note")
    held = a.git("log", "--all", "--name-only", "--format=")
    ok("console-local-note-stays-out", code == 0 and "mine.md" not in held and "new.md" in held, (code, out, held))
    ok("console-fast-pass", a.traced() == FAST, a.traced())
    print("RAN console", flush=True)  # the suite prints only failures, so a case that did not run would not show


# ---- git_memo --------------------------------------------------------------------------------------------------------
class Memo:
    """A small repository, git_memo freshly loaded, and a count of the processes it starts."""

    def __init__(self, name: str) -> None:
        import importlib

        import git_memo

        self.m = importlib.reload(git_memo)
        self.root = TMP / name
        self.root.mkdir()
        self.calls: list = []
        self.git("init", "-q")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        (self.root / "a.md").write_text("one\n", encoding="utf-8")
        self.git("add", "a.md")
        self.git("commit", "-q", "--no-gpg-sign", "-m", "a")
        (self.root / "a.md").write_text("two\n", encoding="utf-8")
        self.git("add", "a.md")  # the index keeps its size from here on

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def __enter__(self) -> "Memo":
        self.real = subprocess.run

        def counted(*a: Any, **k: Any) -> Any:  # noqa: ANN401
            self.calls.append(a[0])
            return self.real(*a, **k)

        subprocess.run = counted
        return self

    def __exit__(self, *_: object) -> None:
        subprocess.run = self.real

    def ask(self, *args: str, **kwargs: Any) -> tuple[int, bytes, int]:  # noqa: ANN401
        """(exit code, output, processes started) of one call through the memory."""
        before = len(self.calls)
        kwargs.setdefault("cwd", self.root)
        done = self.m.run(["git", *args], capture_output=True, check=False, **kwargs)
        return done.returncode, done.stdout, len(self.calls) - before

    def swap_index(self) -> None:
        """Replace the index by another file of the same size and time."""
        index = self.root / ".git/index"
        old = index.stat()
        (self.root / "a.md").write_text("six\n", encoding="utf-8")
        self.git("add", "a.md")
        os.utime(index, ns=(old.st_atime_ns, old.st_mtime_ns))
        assert index.stat().st_size == old.st_size


LISTED = ("ls-files", "-s")


def memo_tests() -> None:
    """The rules of git_memo, one after the other: they replace subprocess.run of this process."""
    with Memo("memo-off") as m:
        m.ask(*LISTED)
        ok("memo-off-by-default", m.ask(*LISTED)[2] == 1)
    with Memo("memo-on") as m:
        m.m.start()
        first = m.ask(*LISTED)
        second = m.ask(*LISTED)
        ok("memo-keeps", second[2] == 0 and second[:2] == first[:2], (first, second))
        other = m.root / "other-index"
        shutil.copy(m.root / ".git/index", other)
        m.real(["git", "update-index", "--force-remove", "a.md"], cwd=m.root, check=True, env=index_env(other))
        there = m.ask(*LISTED, env=index_env(other))
        ok("memo-a-other-index", there[1] != first[1] and there[2] >= 1, (first, there))
        m.m.start()
        cached = m.ask(*LISTED)
        m.swap_index()
        after = m.ask(*LISTED)
        ok("memo-b-replaced-index", after[1] != cached[1] and after[2] >= 1, (cached, after))
        bad = ("rev-parse", "--verify", "nothing-here")
        m.ask(*bad)
        ok("memo-c-exit-128-not-kept", m.ask(*bad)[2] >= 1)
        quiet = ("rev-parse", "-q", "--verify", "nothing-here")
        m.ask(*quiet)
        ok("memo-exit-1-kept", m.ask(*quiet)[2] == 0)
        others = ("ls-files", "--others")
        m.ask(*others)
        ok("memo-others-never-kept", m.ask(*others)[2] >= 1)
        m.ask(*LISTED)
        m.ask("update-index", "--refresh")
        ok("memo-a-writing-command-empties", m.ask(*LISTED)[2] >= 1)
        m.ask("config", "--get", "user.name")
        ok("memo-config-get-kept", m.ask("config", "--get", "user.name")[2] == 0)
        ok(
            "memo-input-in-the-key",
            m.ask("cat-file", "--batch-check", input=b"HEAD\n")[1]
            != m.ask("cat-file", "--batch-check", input=b"HEAD:a.md\n")[1],
        )
        m.git("worktree", "add", "-q", "-b", "side", str(TMP / "memo-wt"))
        linked = {"cwd": TMP / "memo-wt"}
        one = m.ask(*LISTED, **linked)
        ok("memo-d-worktree-keeps", m.ask(*LISTED, **linked)[2] == 0, one)
        (TMP / "memo-wt" / "b.md").write_text("b\n", encoding="utf-8")
        m.real(["git", "add", "b.md"], cwd=TMP / "memo-wt", check=True, capture_output=True)
        two = m.ask(*LISTED, **linked)
        ok("memo-d-worktree-sees-its-index", two[1] != one[1], (one, two))
    memo_controls()


def index_env(file: Path) -> dict:
    """The environment of a call on another index."""
    return {**os.environ, "GIT_INDEX_FILE": str(file)}


def memo_controls() -> None:
    """Each memory test fails with its guard switched off."""
    with Memo("memo-control-a") as m:
        m.m.start()
        real_key = m.m.key
        m.m.key = lambda command, kwargs: real_key(command, {**kwargs, "env": None})
        first = m.ask(*LISTED)
        other = m.root / "other-index"
        shutil.copy(m.root / ".git/index", other)
        m.real(["git", "update-index", "--force-remove", "a.md"], cwd=m.root, check=True, env=index_env(other))
        m.m.index_of = lambda command, kwargs: m.root / ".git/index"
        ok("control-a-without-the-environment-in-the-key", m.ask(*LISTED, env=index_env(other))[1] == first[1])
    with Memo("memo-control-b") as m:
        m.m.start()
        m.m.stamp = lambda file: (0,)
        first = m.ask(*LISTED)
        m.swap_index()
        ok("control-b-without-the-index-check", m.ask(*LISTED)[1] == first[1])
    with Memo("memo-control-c") as m:
        m.m.start()
        m.m.KEPT_CODES = (0, 1, 128)
        bad = ("rev-parse", "--verify", "nothing-here")
        m.ask(*bad)
        ok("control-c-exit-128-would-be-kept", m.ask(*bad)[2] == 0)


# ---- the run ---------------------------------------------------------------------------------------------------------
def release_tree(target: Path) -> None:
    """The release's own files: built by the exporter in the mother vault, copied by the list in a member's."""
    if (ROOT / "AI-Agent/release-overlay").is_dir():
        command = [sys.executable, str(HERE / "export_release.py"), "--write", "--out", str(target)]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
        if done.returncode:
            raise RuntimeError(done.stdout.decode("utf-8", "replace")[-3000:])
        shutil.rmtree(target / ".git", ignore_errors=True)
        return
    listed = json.loads((ROOT / "release_manifest.json").read_text(encoding="utf-8"))["files"]
    for rel in (*listed, "release_manifest.json"):
        if (ROOT / rel).is_file():
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, target / rel)


def make_python(vault: Path) -> None:
    """The .venv of a member vault, which finds the libraries through PYTHONPATH."""
    command = [sys.executable, "-m", "venv", "--without-pip", str(vault / ".venv")]
    subprocess.run(command, check=True, capture_output=True)


def few_suites(vault: Path) -> None:
    """A change of a file no rule names asks for one short suite, and the list of the release's files says so."""
    rel = "AI-Agent/schema/consumer-map.yaml"
    file = vault / rel
    text = re.sub(rb"(?m)^  fallback: .*$", b"  fallback: skill_args", file.read_bytes())
    file.write_bytes(text)
    manifest = vault / "release_manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"][rel]["sha256"] = hashlib.sha256(text).hexdigest()
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def make_base() -> None:
    """The vault that every case copies: the release, a python, a project, a note, and a first commit."""
    release_tree(BASE / "v")
    few_suites(BASE / "v")
    make_python(BASE / "v")
    t = Twin(BASE)
    t.write("02-Areas/Test.md", AREA)
    t.write("03-Resources/base.md", note("Base"))
    code, out = t.run([sys.executable, "AI-Agent/scripts/new_project.py", "demo", "--area", "Test"])
    if code:
        raise RuntimeError(out)
    t.git("init", "-q")
    shutil.copytree(t.root / ".githooks", t.hooks)
    t.git("config", "core.hooksPath", t.hooks.as_posix())
    t.git("add", "-A")
    t.git("commit", "-q", "-m", "base")


def report(name: str, done: Future) -> None:
    """A case that broke is a failed check, and the others still run."""
    error = done.exception()
    if error:
        ok(f"{name}-ran", False, "".join(traceback.format_exception(error)))


def main(argv: list[str]) -> int:
    """Run the cases and print the failures."""
    word = argv[0] if argv else ""
    chosen = [c for c in CASES if word in c[0]]
    try:
        with ThreadPoolExecutor(max_workers=1) as alone:
            if not word or "memo".startswith(word):
                report("memo", alone.submit(memo_tests))  # first and alone: it replaces subprocess.run
        if chosen:
            with ThreadPoolExecutor(max_workers=1) as alone:
                base = alone.submit(make_base)
                report("base-vault", base)
            chosen = [] if base.exception() else chosen
            with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
                for name, done in [(name, pool.submit(fn)) for name, fn in chosen]:
                    report(name, done)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    failed = [r for r in RESULTS if not r[1]]
    for name, _, got in sorted(failed):
        print(f"FAIL {name}: {got}")
    print(f"HOOK-RUN-TESTS {len(RESULTS) - len(failed)}/{len(RESULTS)}")
    return 1 if failed or not RESULTS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
