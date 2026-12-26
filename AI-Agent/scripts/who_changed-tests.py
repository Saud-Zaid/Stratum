# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""who_changed-tests: small repositories with invented people and a made-up `gh`; no network, no hook of ours.

The number in a case's name is the condition of SHW-T95's plan it stands for.
Usage: AI-Agent/vault-python AI-Agent/scripts/who_changed-tests.py"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from _vaultlib import scrub_git_env

scrub_git_env()  # hook variables must not reach the temporary repositories

HERE = Path(__file__).resolve().parent
SETTINGS = next(
    p / "AI-Agent/scripts/owner_settings.py"
    for p in HERE.parents
    if (p / "AI-Agent/scripts/owner_settings.py").is_file()
)
TMP = Path(tempfile.mkdtemp(prefix="who-changed-")).resolve()
R: list[tuple[str, bool, str]] = []
LOCAL = "AI-Agent/owner.local.md"
ANA = ("Ana", "101+ana-oak@users.noreply.github.com")
BEN = ("Ben", "ben-elm@users.noreply.github.com")
CY = ("Cy", "cy.private@example.invalid")
GH = """import json, os, sys
with open(os.environ["GH_RECORD"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
said = json.loads(os.environ["GH_SAYS"])
sha = sys.argv[-1].rsplit("/", 1)[-1]
answer = said.get(sha, said.get("else"))
if isinstance(answer, str):
    sys.exit(answer)
print(json.dumps(answer))
"""


def ok(name: str, condition: object, got: object = "") -> None:
    R.append((name, bool(condition), str(got)))


def make_gh() -> Path:
    """A folder with a program `gh` that records its arguments and answers from GH_SAYS."""
    folder = TMP / "bin"
    folder.mkdir()
    (folder / "gh.py").write_text(GH, encoding="utf-8")
    if os.name == "nt":
        (folder / "gh.cmd").write_text(f'@"{sys.executable}" "%~dp0gh.py" %*\n', encoding="utf-8")
    else:
        (folder / "gh").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder}/gh.py" "$@"\n', encoding="utf-8")
        (folder / "gh").chmod(0o755)
    return folder


BIN = make_gh()
(TMP / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[core]\n\tautocrlf = false\n", encoding="utf-8")
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GH_")) and k not in ("EMAIL", "OBSIDIAN_GIT")}
ENV.update(
    GIT_CONFIG_GLOBAL=str(TMP / "gitconfig"),
    GIT_CONFIG_NOSYSTEM="1",
    GH_SAYS="{}",
    PYTHONDONTWRITEBYTECODE="1",
    PATH=str(BIN) + os.pathsep + os.environ["PATH"],
)
NEUTRAL = ("Stratum user", "stratum-user@vault.invalid")
# a note's name in Arabic by its numbers: a shipped script holds no Arabic
ARABIC = json.loads(r'"\u0645\u0644\u0627\u062d\u0638\u0629 \u0639\u0631\u0628\u064a\u0629"')
JOINER = {f"GIT_{w}_{k}": "x@x" for w in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")}


SAID = "stratum.identitySaid"
TEAM = "- team mode (a team shares this vault, yes or no): yes\n"
ONE_LINE = "this command is for a vault that a team shares (team mode: yes)\n"


class Repo:
    """One repository with the command in its AI-Agent/scripts/, the vault of a team unless `mode` says otherwise."""

    def __init__(self, name: str, script: str = "", mode: str = TEAM) -> None:
        self.root = TMP / name
        self.record = TMP / f"{name}.calls"  # what the made-up gh was asked
        self.clock = 1_700_000_000
        scripts = self.root / "AI-Agent/scripts"
        scripts.mkdir(parents=True)
        shutil.copy(SETTINGS, scripts)
        shutil.copy(SETTINGS.with_name("vault_remotes.py"), scripts)
        text = script or (HERE / "who_changed.py").read_text(encoding="utf-8")
        (scripts / "who_changed.py").write_text(text, encoding="utf-8")
        (self.root / "AI-Agent/owner.md").write_text(mode, encoding="utf-8")
        self.git("init", "-q")
        (self.root / ".git/info/exclude").write_text("AI-Agent/\n", encoding="utf-8")

    def git(self, *args: str, env: dict | None = None, check: bool = True) -> str:
        r = subprocess.run(
            ["git", *args],
            cwd=self.root,
            env={**ENV, **(env or {})},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if check and r.returncode:
            raise RuntimeError(f"git {args}: {r.stderr}")
        return r.stdout.strip()

    def write(self, name: str, text: str) -> None:
        f = self.root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text.encode("utf-8"))

    def save(self, person: tuple[str, str], message: str = "a change", files: dict | None = None) -> str:
        """One version of everything by this person, a minute after the last; its id."""
        for name, text in (files or {}).items():
            self.write(name, text)
        self.clock += 60
        when = f"{self.clock} +0000"
        self.git("add", "-A")
        self.git(
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            message,
            env={
                "GIT_AUTHOR_NAME": person[0],
                "GIT_AUTHOR_EMAIL": person[1],
                "GIT_AUTHOR_DATE": when,
                "GIT_COMMITTER_NAME": "Saver",
                "GIT_COMMITTER_EMAIL": "saver@example.invalid",
                "GIT_COMMITTER_DATE": when,
            },
        )
        return self.git("rev-parse", "HEAD")

    def calls(self) -> list[list[str]]:
        """What the made-up gh was asked since the last look."""
        text = self.record.read_text(encoding="utf-8") if self.record.is_file() else ""
        self.record.unlink(missing_ok=True)
        return [json.loads(line) for line in text.splitlines()]

    def ask(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        """The command's answer."""
        script = self.root / "AI-Agent/scripts/who_changed.py"
        return subprocess.run(
            [sys.executable, str(script), *args],
            cwd=cwd or self.root,
            env={**ENV, "GH_RECORD": str(self.record), **env},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )


def rows(r: subprocess.CompletedProcess) -> list[str]:
    """The numbered lines of an answer, each with the remark below it."""
    return [
        " | ".join(s.strip() for s in m[0].split("\n") if s.strip())
        for m in re.finditer(r"^ *\d+  .*(?:\n {7}\S.*)?", r.stdout.split("\nThe ")[0], re.M)
    ]


def ids(r: subprocess.CompletedProcess) -> list[str]:
    return [m[1] for line in rows(r) if (m := re.search(r"  ([0-9a-f]{8})(?: \||$)", line))]


def body(*words: str) -> str:
    return "".join(f"{w}\n" for w in words)


def two_people() -> None:
    r = Repo("two")
    first = r.save(ANA, "start the note", {"note.md": body("one", "two", "three")})
    second = r.save(BEN, "mend a line", {"note.md": body("one", "2", "three", "four")})
    got = r.ask("note.md")
    lines = rows(got)
    ok("1-both-changes-newest-first", len(lines) == 2 and "@ben-elm" in lines[0] and "@ana-oak" in lines[1], got)
    ok(
        "1-counts-message-id-and-time",
        "+2 -1" in lines[0]
        and "mend a line" in lines[0]
        and second[:8] in lines[0]
        and "+3 -0" in lines[1]
        and first[:8] in lines[1]
        and re.search(r"2023-11-1\d \d\d:\d\d", lines[0]),
        lines,
    )
    ok("1-the-lines-of-the-newest-change", "  -two\n  +2\n  +four" in got.stdout and "+one" not in got.stdout, got)
    got = r.ask("note.md", "--change", "2")
    ok(
        "2-one-older-change-whole",
        "+one\n  +two\n  +three" in got.stdout
        and "four" not in got.stdout
        and "@ana-oak" in got.stdout
        and "@ben-elm" not in got.stdout,
        got,
    )
    ok("2-no-such-change", r.ask("note.md", "--change", "3").returncode == 2)
    ok("9-a-plain-call-never-starts-gh", not r.calls())
    # condition 11
    before = {f: f.read_bytes() for f in r.root.rglob("*") if f.is_file()}
    for args in (["note.md"], ["note.md", "--change", "1"], ["--identity"], ["note.md", "--github"]):
        r.ask(*args)
    ok("11-nothing-is-written", before == {f: f.read_bytes() for f in r.root.rglob("*") if f.is_file()})
    told = r.git("config", "--list", "--local")
    named = r.ask("--before-save").stderr  # this repository has no identity
    after = {f: f.read_bytes() for f in r.root.rglob("*") if f.is_file()}
    changed = [f.name for f in after if after[f] != before.get(f)]
    now = [line for line in r.git("config", "--list", "--local").splitlines() if not line.startswith(SAID.lower())]
    ok("11-the-hook-writes-its-memory-alone", named and changed == ["config"] and now == told.splitlines(), changed)
    r.calls()
    # condition 22
    plain = r.ask("note.md").stdout
    mark = TMP / "outside-was-started"
    tool = TMP / "outside"
    tool.write_text(f'#!/bin/sh\ntouch "{mark}"\n', encoding="utf-8")
    tool.chmod(0o755)
    for key, value in (
        ("color.ui", "always"),
        ("log.showSignature", "true"),
        ("diff.external", str(tool)),
        ("diff.noprefix", "true"),
        ("diff.renames", "false"),
        ("core.quotepath", "true"),
        ("log.date", "raw"),
        ("format.pretty", "oneline"),
        ("core.fsmonitor", str(tool)),
        ("diff.orderFile", str(TMP / "none")),
        ("diff.context", "9"),
        ("log.follow", "true"),
        ("log.showRoot", "false"),
    ):
        r.git("config", key, value)
    ok("22-a-members-settings-change-nothing", r.ask("note.md").stdout == plain and not mark.exists(), r.ask("note.md"))


def addresses() -> None:
    r = Repo("addresses")
    people = (ANA, BEN, ("vault_move.py", "vault-move@localhost"), CY, ("cy.private@example.invalid", CY[1]))
    for i, who in enumerate(people):
        r.save(who, f"change {i} for cy.private@example.invalid", {"n.md": body(*map(str, range(i + 1)))})
    got = r.ask("n.md")
    want = [
        "«(address hidden)» (no GitHub",
        "«Cy» (no GitHub account in the address)",
        "moved by vault_move.py, person not",
        "@ben-elm",
        "@ana-oak",
    ]
    ok("3-each-address-has-its-text", [w in line for w, line in zip(want, rows(got), strict=True)] == [True] * 5, got)
    ok(
        "3-no-address-from-the-history",
        "cy.private" not in got.stdout + got.stderr and "change 3 for (address hidden)" in got.stdout,
        got,
    )
    r.save(CY, "a line", {"n.md": body("write to me@example.invalid")})
    ok("3-the-notes-own-text-stays", "+write to me@example.invalid" in r.ask("n.md").stdout)
    r.save(("Ana", "ana@example.invalid"), "x", {"m.md": "1\n"})
    r.save(("Ana", "other@example.invalid"), "x", {"m.md": "2\n"})
    ok("3-one-name-with-two-addresses", "«Ana» stands with 2 addresses" in r.ask("m.md").stdout)
    # condition 8
    r.save(("Ev\x1b[31mil", CY[1]), "red \x1b[2J and \u202eturned", {"e.md": "a \x1b]0;t\x07 \u2066line\n"})
    got = r.ask("e.md")
    ok(
        "8-nothing-steers-the-terminal",
        not re.search("[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", got.stdout)
        and got.stdout.count("�") >= 6,
        ascii(got.stdout),
    )


def pair(alike: int) -> tuple[str, str]:
    """Two notes from one template of a hundred lines, of which about this many are the same."""
    lines = [f"line {i} of the template, always the same words" for i in range(100)]
    return body(*lines), body(*lines[:alike], *(f"quite other text, number {i * 7919}" for i in range(100 - alike)))


def renames(script: str = "", name: str = "renames") -> Repo:
    r = Repo(name, script)
    r.save(ANA, "made", {"old.md": body(*(f"w{i}" for i in range(30)))})
    r.git("mv", "old.md", "new.md")
    r.save(BEN, "moved")
    r.save(CY, "changed", {"new.md": body(*(f"w{i}" for i in range(31)))})
    r.write("copy.md", (r.root / "new.md").read_text(encoding="utf-8"))
    r.save(CY, "copied")
    return r


def moves() -> None:
    r = renames()
    got = rows(r.ask("new.md"))
    ok(
        "4-the-history-goes-on-past-a-move",
        len(got) == 3 and "moved from «old.md»" in got[1] and "@ana-oak" in got[2],
        got,
    )
    ok(
        "4-a-move-without-a-change-has-no-number",
        "alike" not in " ".join(got) and "older file" not in " ".join(got),
        got,
    )
    got = r.ask("copy.md")
    ok(
        "4-the-history-ends-at-a-copy",
        len(rows(got)) == 1
        and "as a copy of «new.md»" in got.stdout
        and "ana-oak" not in got.stdout
        and "ben-elm" not in got.stdout,
        got,
    )
    text = (HERE / "who_changed.py").read_text(encoding="utf-8")
    broken = text.replace('if start.kind == "C":', "if False:")
    got = renames(broken, "renames-broken").ask("copy.md")
    ok("4-without-the-stop-the-other-person-shows", broken != text and "ana-oak" in got.stdout, got)
    for alike, low, high in ((60, 50, 89), (95, 90, 99)):
        r = Repo(f"template-{alike}")
        one, two = pair(alike)
        r.save(ANA, "first note", {"first.md": one})
        r.git("rm", "-q", "first.md")
        r.save(BEN, "another note", {"second.md": two})
        r.save(BEN, "more", {"second.md": two + "more\n"})
        said = r.git("show", "-M50%", "--name-status", "--format=", "HEAD~1").split("\t")[0]
        got = rows(r.ask("second.md"))
        ok(f"4-git-takes-the-pair-for-a-move-{alike}", said[:1] == "R" and low <= int(said[1:]) <= high, said)
        marked = ["under the older file" in line for line in got]
        ok(
            f"4-the-row-gives-the-number-{alike}",
            len(got) == 3 and f"git's guess, {int(said[1:])}% alike" in got[1] and marked == [False, False, alike < 90],
            got,
        )
    # moved there and back, and a name that another file had before
    r = Repo("back")
    r.save(CY, "another file", {"a.md": "x\n"})
    r.git("rm", "-q", "a.md")
    r.save(CY, "gone")
    r.save(ANA, "made", {"b.md": body(*"abcdefgh")})
    r.git("mv", "b.md", "a.md")
    r.save(BEN, "there")
    got = rows(r.ask("a.md"))
    ok("4-an-earlier-file-of-the-same-name-is-another", len(got) == 2 and "@ana-oak" in got[1], got)
    r.git("mv", "a.md", "b.md")
    r.save(BEN, "back")
    got = rows(r.ask("b.md"))
    ok("4-there-and-back", len(got) == 3 and "@ana-oak" in got[2], got)


def same_move_twice() -> None:
    r = Repo("same-move")
    made = r.save(CY, "made", {"old.md": body(*(f"w{i}" for i in range(12)))})
    r.git("branch", "side")
    moves = []
    for who, branch in ((BEN, "main"), (ANA, "side")):
        r.git("switch", "-q", branch)
        r.git("mv", "old.md", "new.md")
        moves.append(r.save(who, "moved"))
        moves.append(r.save(who, f"by {who[0]}", {f"{who[0]}.md": "x\n"}))
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "--no-edit", "side", env=JOINER)
    got = r.ask("new.md")
    lines = rows(got)
    ok(
        "7-the-same-move-on-two-branches",
        sorted(ids(got)) == sorted(s[:8] for s in (made, moves[0], moves[2]))
        and [("moved from «old.md»" in x, "created" in x) for x in lines] == [(True, False)] * 2 + [(False, True)]
        and "«Cy»" in lines[2],
        got,
    )

    # two notes that two people each moved to one name: neither maker is lost
    r = Repo("one-name")
    text = [f"w{i}" for i in range(12)]
    r.save(CY, "one", {"one.md": body(*text)})
    r.save(ANA, "two", {"two.md": body(*text[:6], *"abcdef")})
    r.git("branch", "side")
    for who, branch, old in ((BEN, "main", "one.md"), (BEN, "side", "two.md")):
        r.git("switch", "-q", branch)
        r.git("mv", old, "new.md")
        r.save(who, "moved")
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "side", env=JOINER, check=False)
    r.save(BEN, "settled", {"new.md": body(*text, *"abcdef")})
    got = r.ask("new.md").stdout
    ok("7-two-notes-moved-to-one-name", all(w in got for w in ("«Cy»", "@ana-oak", "«one.md»", "«two.md»")), got)


def parted(name: str, base: str, his: str | None, hers: str | None, joined: str | None, file: str = "n.md") -> Repo:
    """Ben and Ana each change the file on a branch of their own (None: delete it), and Cy joins the two as `joined`."""
    r = Repo(name)
    r.save(CY, "base", {"n.md": base})
    r.git("branch", "side")
    for who, branch, text in ((ANA, "side", hers), (BEN, "main", his)):
        r.git("switch", "-q", branch)
        if text is None:
            (r.root / "n.md").unlink()
        elif who is BEN and file != "n.md":
            r.git("mv", "n.md", file)
            r.save(who, "moved")
        r.save(who, f"by {who[0]}", {} if text is None else {file if who is BEN else "n.md": text})
    r.git("merge", "-q", "--no-commit", "--no-ff", "side", env=JOINER, check=False)
    for old in {"n.md", file}:
        (r.root / old).unlink(missing_ok=True)
    r.save(CY, "joined", {} if joined is None else {file: joined})
    return r


def one_side_kept() -> None:
    text = [f"line {i}" for i in range(20)]
    base, ben, ana = body(*text), body(*text[:5], "ben", *text[6:]), body(*text[:5], "ana", *text[6:])
    kept = "joined two versions, kept one side"
    for name, joined, gone in (("hers", ana, "ben"), ("his", ben, "ana")):
        got = parted(f"kept-{name}", base, ben, ana, joined).ask("n.md")
        lines = rows(got)
        ok(
            f"7-one-side-kept-{name}",
            len(lines) == 4 and kept in lines[0] and "«Cy»" in lines[0] and f"  -{gone}\n" in got.stdout,
            got,
        )
    # the conflict is one part of the file; beside it each side has a change that joins by itself
    ben2, ana2 = ben.replace("line 1\n", "ben too\n"), ana.replace("line 18\n", "ana too\n")
    both = ana2.replace("line 1\n", "ben too\n")
    got = parted("kept-in-part", base, ben2, ana2, both).ask("n.md")
    ok("7-one-side-kept-in-a-part", len(rows(got)) == 4 and kept in rows(got)[0], got)
    got = parted("moved-and-kept", base, ben, ana, ben, "new.md").ask("new.md")
    ok("7-one-side-kept-beside-a-move", len(rows(got)) == 5 and kept in rows(got)[0] and "@ana-oak" in got.stdout, got)
    got = parted("kept-over-a-deletion", base, None, ana, ana).ask("n.md")
    ok("7-a-changed-file-kept-over-a-deletion", kept in rows(got)[0] and "«Cy»" in rows(got)[0], got)
    # and no row where git joins by itself: nobody chose anything
    for name, his, hers, joined in (
        (
            "both-parts",
            ben,
            body(*text[:15], "ana", *text[16:]),
            body(*text[:5], "ben", *text[6:15], "ana", *text[16:]),
        ),
        ("one-has-the-others-change-too", ben2, ben, ben2),
        ("the-same-change", ben, ben, ben),
        ("a-deletion-beside-no-change", None, base, None),
    ):
        got = parted(f"joined-{name}", base, his, hers, joined).ask("n.md")
        ok(f"7-no-row-when-git-joins-by-itself-{name}", rows(got) and "joined" not in got.stdout, got)

    if os.name != "nt":  # a git older than 2.43 cannot be asked to join contents: the plain rule stands
        old = TMP / "old-git"
        old.mkdir()
        (old / "git").write_text(
            f'#!/bin/sh\ncase " $* " in *" --object-id "*) exit 129 ;; esac\nexec "{shutil.which("git")}" "$@"\n',
            encoding="utf-8",
        )
        (old / "git").chmod(0o755)
        path = str(old) + os.pathsep + ENV["PATH"]
        got = parted("old-git-kept", base, ben, ana, ana).ask("n.md", PATH=path)
        ok("7-an-older-git-one-side-kept", kept in rows(got)[0], got)
        both = body(*text[:5], "ben", *text[6:15], "ana", *text[16:])
        got = parted("old-git-both", base, ben, body(*text[:15], "ana", *text[16:]), both).ask("n.md", PATH=path)
        ok("7-an-older-git-both-sides-joined", rows(got) and "joined" not in got.stdout, got)


def also_named() -> None:
    r = Repo("squash")
    lines = ("Ben <ben-elm@users.noreply.github.com>", f"Cy <{CY[1]}>", "Ana <101+ana-oak@users.noreply.github.com>",
             "Some Tool <tool@example.invalid>", "no address")  # fmt: skip
    r.save(ANA, "squashed (#7)\n\n* one\n\n" + "\n".join(f"Co-authored-by: {x}" for x in lines), {"n.md": "x\n"})
    got = r.ask("n.md")
    want = (
        "also named in this version: @ben-elm, «Cy» (no GitHub account in the address), "
        "«Some Tool» (no GitHub account in the address), «no address» (no GitHub account in the address)"
    )
    ok("1-people-named-in-a-squashed-version", want in rows(got)[0] and got.stdout.count("@ana-oak") == 1, got)
    ok("3-no-address-of-a-named-person", "example.invalid" not in got.stdout, got)


def logins() -> None:
    r = Repo("logins")
    for i, address in enumerate(("303+shared-name", "909+shared-name", "ben-elm", "77+first", "77+second", "5+alone")):
        r.save(("x", f"{address}@users.noreply.github.com"), "v", {"n.md": f"{i}\n"})
    got = r.ask("n.md").stdout
    ok("3-one-login-two-accounts", "@shared-name stands for 2 different accounts" in got, got)
    ok("3-a-login-without-a-number", got.count("no account number") == 1 and "@ben-elm: an address here" in got, got)
    ok("3-one-account-two-logins", "@first and @second are one account" in got, got)
    ok("3-an-ordinary-account-has-no-remark", got.count("@alone") == 1, got)
    r.save(("@ana-oak (says GitHub)", CY[1]), "v", {"m.md": "x\n"})
    ok("3-a-typed-name-stands-in-marks", "«@ana-oak (says GitHub)» (no GitHub" in r.ask("m.md").stdout)


def gits_own_error() -> None:
    """git repeats a value of its settings that it cannot read; an address in it is hidden like any other."""
    r = Repo("git-fails")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("config", "core.repositoryformatversion", CY[1])
    got = r.ask("n.md")
    told = got.stdout + got.stderr
    shown = "cy.private" in told or "(address hidden)" not in told
    ok("3-an-address-in-gits-own-error-is-hidden", got.returncode == 1 and not shown, got)


def in_a_save() -> None:
    """What the check says inside a real `git commit`, where git hands its own guess to the hook as if it were set."""
    r = Repo("in-a-save")
    r.save(CY, "x", {"n.md": "x\n"})
    script = (r.root / "AI-Agent/scripts/who_changed.py").as_posix()
    hook = r.root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "{script}" --before-save\n', encoding="utf-8")
    hook.chmod(0o755)
    guess = {"EMAIL": "member@laptop.example.invalid"}  # what git takes, like the computer's name, when nothing is set

    def said(*args: str, **env: str) -> str:
        done = subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "v", *args],
            cwd=r.root, env={**ENV, **env}, capture_output=True, text=True, encoding="utf-8", check=False,
        )  # fmt: skip
        return f"{done.returncode} {done.stderr}"

    r.git("config", "user.name", "Member")
    got = said(**guess)
    ok("10-a-save-with-gits-own-guess", got.startswith("0 warning: git has no name or no address"), got)
    kept = r.git("log", "-1", "--format=%ae")
    ok("10-the-guess-was-what-git-kept", kept == guess["EMAIL"], kept)
    ok("10-a-save-with-a-named-author", said("--author=Cy <cy.private@example.invalid>", **guess) == "0 ")
    r.git("config", "user.email", CY[1])
    ok("10-a-save-with-a-set-address", said(**guess) == "0 ", said(**guess))


def once() -> None:
    """The hook's line comes once for each finding, in a vault that remembers it in its own git settings."""
    r = Repo("once")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:dee-ash/vault.git")
    own = r.root / LOCAL
    own.write_text("- github user: dee-ash\n", encoding="utf-8")

    def lines(who: tuple[str, str], **env: str) -> int:
        r.git("config", "user.name", who[0])
        r.git("config", "user.email", who[1])
        got = r.ask("--before-save", **env)
        return len(got.stderr.splitlines()) if got.returncode == 0 and not got.stdout else -1

    def memory() -> list[str]:
        return r.git("config", "--local", "--get-all", SAID, check=False).split()

    ok("15-a-backup-of-the-plugin-is-quiet", lines(NEUTRAL, OBSIDIAN_GIT="1") == 0 and not memory(), memory())
    first = r.ask("--before-save")
    ok("15-the-next-save-has-the-line", len(first.stderr.splitlines()) == 1 and "once" in first.stderr, first)
    kept = memory()
    ok("15-the-second-save-is-quiet", lines(NEUTRAL) == 0 and len(kept) == 1 and memory() == kept, memory())
    ok("15-another-name-is-no-new-finding", lines(("Dee", NEUTRAL[1])) == 0)
    ok("15-another-address-is-a-new-finding", [lines(w) for w in (ANA, ANA, BEN, BEN)] == [1, 0, 1, 0], memory())
    ok("15-another-fault-too", [lines(("Your Name", ANA[1])), lines(("Your Name", ANA[1]))] == [1, 0], memory())
    ok("15-back-to-the-first-is-quiet", lines(NEUTRAL) == 0 and len(memory()) == 4, memory())
    ok("15-the-memory-holds-no-address", all(re.fullmatch(r"[0-9a-f]{12}", m) for m in memory()), memory())
    ok("15-a-person-who-asks-still-sees-it", "carry no account" in r.ask("--identity").stdout)
    before = r.git("config", "--list", "--local")
    r.ask("--identity")
    ok("11-only-the-hooks-line-is-remembered", r.git("config", "--list", "--local") == before)
    # git writes its settings through a file beside them: with that name taken nothing can be written
    r.git("config", "--unset-all", SAID)
    lock = r.root / ".git/config.lock"
    lock.mkdir()
    got = [r.ask("--before-save") for _ in range(2)]
    lock.rmdir()
    ok("15-a-memory-that-cannot-be-written-stops-no-save", not memory()
       and [(g.returncode, len(g.stderr.splitlines())) for g in got] == [(0, 1)] * 2, got)  # fmt: skip


def who_is_asked() -> None:
    """The hook's line has the agent put the question only where the neutral identity has no answer yet."""
    r = Repo("asked")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:dee-ash/vault.git")
    for name, who, settings, asks in (
        ("an-older-teams-file", NEUTRAL, "- github user: dee-ash\n", True),
        ("no-file", NEUTRAL, None, True),
        ("a-line-without-an-answer", NEUTRAL, "- identity_check (your account?): (ask)\n", True),
        ("an-answer", NEUTRAL, "- identity_check: warn\n", False),
        ("a-yes-without-the-commands", NEUTRAL, "- identity_check (your account?): yes\n", False),
        ("another-fault", ("Your Name", CY[1]), "- github user: dee-ash\n", False),
    ):
        (r.root / LOCAL).unlink(missing_ok=True)
        if settings is not None:
            (r.root / LOCAL).write_text(settings, encoding="utf-8")
        r.git("config", "user.name", who[0])
        r.git("config", "user.email", who[1])
        r.git("config", "--unset-all", SAID, check=False)
        got = r.ask("--before-save").stderr
        put = all(word in got for word in ("ask the person once", f"write identity_check: no in {LOCAL}", "to yes"))
        ok(f"15-{name}-asks" if asks else f"15-{name}-only-names", put == asks and got.count("\n") == 1
           and "--identity" in got, got)  # fmt: skip


def in_a_worktree() -> None:
    """A git worktree has no owner.local.md: the member's answers are read where they stand, in the main checkout."""
    r = Repo("main-checkout")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:dee-ash/vault.git")
    tree = TMP / "the worktree"
    r.git("worktree", "add", "-q", "--detach", str(tree))
    shutil.copytree(r.root / "AI-Agent", tree / "AI-Agent")
    settle = r.root / LOCAL

    def there(who: tuple[str, str], settings: str, how: str = "--before-save") -> str:
        settle.write_text(settings, encoding="utf-8")
        r.git("config", "user.name", who[0])
        r.git("config", "user.email", who[1])
        r.git("config", "--unset-all", SAID, check=False)
        got = subprocess.run(
            [sys.executable, str(tree / "AI-Agent/scripts/who_changed.py"), how],
            cwd=tree, env={**ENV, "GH_RECORD": str(r.record)}, capture_output=True, text=True, encoding="utf-8",
            check=False,
        )  # fmt: skip
        return got.stdout + got.stderr

    ok("15-a-no-holds-in-a-worktree", there(NEUTRAL, "- identity_check: no\n") == "", settle)
    got = there(NEUTRAL, "- identity_check: (ask)\n")
    ok("15-a-worktree-names-the-file-to-write-in", got.count("\n") == 1 and str(settle) in got, got)
    got = there(BEN, "- github user: dee-ash\n")
    ok("15-the-login-too-is-the-main-checkouts", "names another login, @ben-elm" in got, got)
    got = there(NEUTRAL, "- identity_check: local\n", "--identity")
    ok("15-identity-too-in-a-worktree", "Nothing to mend" in got, got)
    (tree / LOCAL).write_text("- identity_check: warn\n", encoding="utf-8")
    got = there(NEUTRAL, "- identity_check: local\n")
    ok("15-a-worktrees-own-file-comes-first", "carry no account" in got, got)


def a_vault_of_one_person() -> None:
    """Without team mode every form says one line and starts neither git nor gh (condition 24)."""
    calls = TMP / "solo.calls"
    record = TMP / "solo-bin"
    record.mkdir()
    code = f"import sys; open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + chr(10))"
    (record / "say.py").write_text(code, encoding="utf-8")
    for tool in ("git", "gh"):
        if os.name == "nt":
            (record / f"{tool}.cmd").write_text(f'@"{sys.executable}" "%~dp0say.py" {tool} %*\n', encoding="utf-8")
        else:
            script = f'#!/bin/sh\nexec "{sys.executable}" "{record}/say.py" {tool} "$@"\n'
            (record / tool).write_text(script, encoding="utf-8")
            (record / tool).chmod(0o755)
    path = str(record) + os.pathsep + ENV["PATH"]
    forms = (["n.md"], ["n.md", "--limit", "3"], ["n.md", "--change", "1"], ["n.md", "--github"], ["--identity"],
             ["--before-save"], ["no-such-file.md"], [])  # fmt: skip
    for name, mode in (("no", TEAM.replace("yes\n", "no\n")), ("no-line", "- file language: English\n")):
        r = Repo(f"solo-{name}", mode=mode)
        r.save(CY, "x", {"n.md": "x\n"})
        r.git("config", "user.name", NEUTRAL[0])
        r.git("config", "user.email", NEUTRAL[1])
        r.git("remote", "add", "origin", "git@github.com:dee-ash/vault.git")
        before = (r.root / ".git/config").read_bytes()
        got = [r.ask(*form, PATH=path) for form in forms]
        r.git("config", "user.name", CY[0])
        r.git("config", "user.email", CY[1])
        real = r.ask("--identity", GH_SAYS='{"user": {"login": "Dee-Ash", "id": 77}}')  # the real git
        ok(f"2-{name}-one-person-with-a-real-address-gets-the-one-line", real.stdout == got[4].stdout
           and "GH007" not in real.stdout, real)  # fmt: skip
        r.git("config", "user.name", NEUTRAL[0])
        r.git("config", "user.email", NEUTRAL[1])
        ok(f"24-{name}-one-line-from-each-form",
           [(g.returncode, g.stdout, g.stderr) for g in got] == [(0, ONE_LINE, "")] * len(forms), got)  # fmt: skip
        ok(f"24-{name}-neither-git-nor-gh", not calls.exists(), calls)
        ok(f"24-{name}-nothing-remembered", (r.root / ".git/config").read_bytes() == before)
        ok(f"24-{name}-the-help-is-there", "--identity" in r.ask("--help").stdout)
        (r.root / "AI-Agent/owner.md").write_text(TEAM, encoding="utf-8")
        r.ask("--identity", PATH=path)
        ok(f"24-{name}-the-made-up-git-does-record", calls.exists())
        calls.unlink(missing_ok=True)


def two_accounts() -> None:
    """The settings name one login and gh is logged in with another: no command, before the person has decided."""
    r = Repo("two-accounts")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:home-login/vault.git")
    (r.root / LOCAL).write_text("- github user: home-login\n", encoding="utf-8")
    says = json.dumps({"user": {"login": "Work-Login", "id": 5}})
    for name, who in (("work", ("w", "5+Work-Login@users.noreply.github.com")), ("neutral", NEUTRAL)):
        r.git("config", "user.name", who[0])
        r.git("config", "user.email", who[1])
        got = r.ask("--identity", GH_SAYS=says).stdout
        ok(
            f"10-two-accounts-no-command-{name}",
            "git -C" not in got and "@Work-Login" in got and "@home-login" in got,
            got,
        )
    # the printed commands, run in a project with its own repository, mend the vault
    says = json.dumps({"user": {"login": "Home-Login", "id": 6}})
    got = r.ask("--identity", GH_SAYS=says).stdout
    inner = r.root / "01-Projects/code"
    inner.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=inner, env=ENV, check=True)
    commands = [line.strip() for line in got.splitlines() if line.startswith("  git ")]
    for command in commands:
        pasted(command, inner)
    there = subprocess.run(
        ["git", "config", "--local", "user.name"], cwd=inner, env=ENV, capture_output=True, check=False
    )
    mended = len(commands) == 2 and r.git("config", "user.email").startswith("6+Home-Login@")
    ok("10-the-commands-mend-the-vault", mended
       and not there.stdout and "Nothing to mend" in r.ask("--identity", GH_SAYS=says).stdout, got)  # fmt: skip


def pasted(command: str, folder: Path) -> None:
    """Run a printed command as a person would: in PowerShell on Windows, in sh elsewhere."""
    shell = ["powershell", "-NoProfile", "-Command"] if os.name == "nt" else ["sh", "-c"]
    subprocess.run([*shell, command], cwd=folder, env=ENV, capture_output=True, check=False)


def commands_of(answer: str) -> list[str]:
    return [line.strip() for line in answer.splitlines() if line.startswith("  git ")]


def advice() -> None:
    """What `--identity` prints beside the fault: which name it touches, whose repository it is, how to say no."""
    r = Repo("advice")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:Team-Oak/vault.git")
    own, says = r.root / LOCAL, json.dumps({"user": {"login": "Dee-Ash", "id": 77}})
    address = "77+Dee-Ash@users.noreply.github.com"

    def advised(who: tuple[str, str], settings: str = "", gh: str = says) -> str:
        own.write_text(settings, encoding="utf-8")
        for key, value in zip(("user.name", "user.email"), who, strict=True):
            r.git("config", key, value)
            if not value:
                r.git("config", "--unset-all", key)
        return r.ask("--identity", GH_SAYS=gh).stdout

    no_line = advised(NEUTRAL)
    says_no = "If you want no account in the versions you save here, this is the line for it in "
    ok("4-how-to-say-no-speaks-of-the-versions-saved-here", says_no in no_line, no_line)
    after_no = advised(NEUTRAL, "- identity_check: no\n")
    ok("4-after-a-no-it-says-what-a-merge-does",
       "You chose to have no account in the versions you save here; a merge on GitHub still names it. To change that, "
       "write identity_check: yes in " in after_no, after_no)  # fmt: skip
    for name, who, names_it in (
        ("a-chosen-name", ("Dee of the Oaks", NEUTRAL[1]), False),
        ("a-chosen-name-without-an-address", ("Dee of the Oaks", ""), False),
        ("the-neutral-name", NEUTRAL, True),
        ("the-example-name", ("Your Name", CY[1]), True),
        ("no-name", ("", CY[1]), True),
    ):
        for way, gh in (("with-gh", says), ("without", '{"else": "gh: down"}')):
            got = advised(who, gh=gh)
            told = commands_of(got)
            wanted = ["user.name", "user.email"] if names_it else ["user.email"]
            ok(f"10-{name}-{way}", [c.split("--local ")[-1].split()[0] for c in told] == wanted, got)
    got = advised(("Dee of the Oaks", NEUTRAL[1]))
    ok("10-a-chosen-name-with-the-neutral-address-warns", "carry no account" in got and address in got, got)

    # whose repository it is: no fault, since it may be an organisation's
    owner = "the repository belongs to @Team-Oak; gh is logged in as @Dee-Ash"
    got = advised(NEUTRAL)
    ok("10-another-owner-is-named-before-the-command", owner in got and got.index(owner) < got.index("  git "), got)
    got = advised(NEUTRAL, "- github user: dee-ash\n")
    ok("10-the-settings-confirm-the-login", "belongs to" not in got and address in got, got)
    r.git("remote", "set-url", "origin", "https://github.com/dee-ash/vault.git")
    got = advised(NEUTRAL)
    ok("10-the-owner-is-the-login", "belongs to" not in got and address in got, got)

    # how to say no: only for the neutral identity, with the member's own file
    line = "- identity_check: no"
    got = advised(NEUTRAL)
    ok("10-a-no-has-its-line-and-file", line in got and LOCAL in got and "owner.md" not in got, got)
    for no in ("no", "local"):
        got = advised(NEUTRAL, f"- identity_check: {no}\n")
        change = f"identity_check: yes in {LOCAL}" in got
        ok(
            f"15-after-{no}-no-command-but-the-way-back",
            change and "Nothing to mend" in got and not commands_of(got),
            got,
        )
    got = advised(NEUTRAL, "- identity_check: yes\n")
    ok("15-a-later-yes-brings-the-commands", len(commands_of(got)) == 2 and "warning" in got, got)
    by_hand = "needs a repository on github.com"
    ok("10-not-said-for-a-repository-on-github", by_hand not in got, got)
    r.git("remote", "set-url", "origin", "https://git.company.invalid/o/r.git")
    for name, settings in (("elsewhere", ""), ("elsewhere-and-no", "- identity_check: no\n")):
        got = advised(NEUTRAL, settings)
        ok(f"10-{name}-the-way-by-hand", got.count(by_hand) == 1 and "--git-email" in got and "warning" not in got, got)
    ok("10-elsewhere-with-an-own-name", by_hand not in advised(CY), got)
    r.git("remote", "remove", "origin")
    got = advised(NEUTRAL)
    ok("10-without-a-remote-the-way-by-hand", by_hand in got and "Nothing to mend" in got, got)
    r.git("remote", "add", "origin", "https://github.com/dee-ash/vault.git")
    got = advised(("Your Name", CY[1]))
    ok("10-no-such-line-for-another-fault", "warning" in got and "identity_check" not in got, got)


def odd_path() -> None:
    """The printed command, for a vault whose path a shell would read as something else."""
    r = Repo('a $HOME vault\'s "copy"' if os.name != "nt" else "a $HOME vault's copy")
    r.save(CY, "x", {"n.md": "x\n"})
    r.git("remote", "add", "origin", "git@github.com:dee-ash/vault.git")
    r.git("config", "user.name", NEUTRAL[0])
    r.git("config", "user.email", NEUTRAL[1])
    got = r.ask("--identity", GH_SAYS=json.dumps({"user": {"login": "Dee-Ash", "id": 77}})).stdout
    told = commands_of(got)
    if os.name != "nt":
        for command in told:
            pasted(command, TMP)
        have = (r.git("config", "user.name"), r.git("config", "user.email"))
        ok("10-sh-runs-the-command", have == ("Dee-Ash", "77+Dee-Ash@users.noreply.github.com"), (told, have))
    code = "import sys; sys.path.insert(0, sys.argv[1]); import who_changed as w; print(w.setting(*sys.argv[2:]))"
    said = subprocess.run(
        [sys.executable, "-c", code, str(r.root / "AI-Agent/scripts"), "C:\\a $HOME vault's", "user.name", "O'Dee",
         "windows"], env=ENV, capture_output=True, text=True, encoding="utf-8", check=False)  # fmt: skip
    wanted = "git -C 'C:\\a $HOME vault''s' config --local user.name 'O''Dee'\n"
    ok("10-the-powershell-form", said.stdout == wanted, said)


def neutral_is_the_doctors() -> None:
    tree = ast.parse(SETTINGS.with_name("vault_doctor.py").read_text(encoding="utf-8"))
    code = ast.parse((HERE / "who_changed.py").read_text(encoding="utf-8"))

    def value(of: ast.Module, name: str) -> object:
        return next(
            ast.literal_eval(n.value)
            for n in of.body
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == name
        )

    theirs = value(tree, "NEUTRAL_IDENTITY")
    ok("10-one-neutral-identity", tuple(theirs.values()) == value(code, "NEUTRAL") == NEUTRAL, theirs)


def names() -> None:
    r = Repo("names")
    odd = ["a note with spaces.md", ARABIC + ".md", "list [1].md", "-dash.md", "sub/deep.md"]
    if os.name != "nt":
        odd.append("star *.md")
    for name in odd:
        r.save(ANA, "made", {name: f"{name}\n"})
    r.save(BEN, "decoy", {"list 1.md": "x\n", "star x.md": "x\n"})
    for name in odd:
        got = r.ask("--", name)
        ok(f"5-found: {name}", len(rows(got)) == 1 and "@ana-oak" in got.stdout and got.stdout.startswith(name), got)
    ok("5-from-another-folder", "@ana-oak" in r.ask("deep.md", cwd=r.root / "sub").stdout)
    ok("5-by-its-whole-path", "@ana-oak" in r.ask(str(r.root / "sub/deep.md"), cwd=TMP).stdout)
    inner = r.root / "01-Projects/code"
    inner.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=inner, env=ENV, check=True)
    (inner / "main.md").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=inner, env=ENV, check=True)
    subprocess.run(
        ["git", "-c", f"user.name={BEN[0]}", "-c", f"user.email={BEN[1]}", "commit", "-qm", "inner"],
        cwd=inner,
        env=ENV,
        check=True,
    )
    ok("5-a-project-with-its-own-repository", "inner" in r.ask("01-Projects/code/main.md").stdout)
    # as in a hook: another repository in the environment
    got = r.ask("sub/deep.md", GIT_DIR=str(inner / ".git"), GIT_WORK_TREE=str(inner))
    ok("5-the-environment-names-no-other-repository", "@ana-oak" in got.stdout, got)


def states() -> None:
    r = Repo("states")
    got = r.ask("n.md")
    ok("6-a-repository-without-a-version", got.returncode == 1 and "never saved" in got.stderr, got)
    for i in range(12):
        r.save(ANA, f"v{i}", {"n.md": body(*map(str, range(i * 3 + 1)))})
    got = r.ask("n.md")
    ok("6-more-than-the-limit", len(rows(got)) == 10 and "2 older changes are not shown" in got.stdout, got)
    ok("6-all-with-a-limit", len(rows(r.ask("n.md", "--limit", "12"))) == 12)
    r.save(ANA, "long", {"n.md": body(*(f"new {i}" for i in range(30)))})
    got = r.ask("n.md")
    ok(
        "6-twenty-lines-at-most",
        len(re.findall(r"^  [+-]", got.stdout, re.M)) == 20 and "more; --change 1" in got.stdout,
        got,
    )
    r.write("n.md", "changed\n")
    ok("6-unsaved-changes", "no version holds yet" in r.ask("n.md").stdout)
    (r.root / "n.md").unlink()
    ok("6-deleted-here", "deleted on this computer" in r.ask("n.md").stdout)
    r.save(BEN, "deleted")
    got = r.ask("n.md")
    ok(
        "6-deleted",
        "The file is deleted." in got.stdout and "deleted" in rows(got)[0] and "@ben-elm" in rows(got)[0],
        got,
    )
    r.write("new.md", "x\n")
    got = r.ask("new.md")
    ok(
        "6-no-history",
        got.returncode == 1 and all(w in got.stderr for w in ("never saved", "ignores", "privacy: local")),
        got,
    )
    r.save(ANA, "x", {"d/x.md": "x\n"})
    ok("6-a-folder", r.ask("d").returncode == 2)
    ok(
        "6-wrong-arguments",
        [r.ask(*a).returncode for a in (["--no-such"], [], ["n.md", "--limit", "0"], ["n.md", "--identity"])]
        == [2] * 4,
    )
    ok("6-outside-a-repository", r.ask(str(TMP / "gitconfig"), cwd=TMP).returncode == 1)
    (TMP / "shallow").mkdir()
    subprocess.run(["git", "clone", "-q", "--depth", "1", r.root.as_uri(), str(TMP / "shallow/c")], env=ENV, check=True)
    ok("6-a-shallow-copy", "shallow" in r.ask(str(TMP / "shallow/c/d/x.md")).stdout)


def joins() -> None:
    text = [f"line {i}" for i in range(20)]
    r = Repo("conflict")
    r.save(CY, "base", {"n.md": body(*text)})
    r.git("switch", "-qc", "side")
    r.save(ANA, "hers", {"n.md": body("ana", *text[1:])})
    r.git("switch", "-q", "main")
    r.save(BEN, "his", {"n.md": body("ben", *text[1:])})
    r.git(
        "merge",
        "-q",
        "side",
        env={
            "GIT_AUTHOR_NAME": "x",
            "GIT_AUTHOR_EMAIL": "x@x",
            "GIT_COMMITTER_NAME": "x",
            "GIT_COMMITTER_EMAIL": "x@x",
        },
        check=False,
    )
    r.save(CY, "settled", {"n.md": body("ana and ben", *text[1:])})
    got = r.ask("n.md")
    line = rows(got)
    ok(
        "7-a-settled-conflict",
        len(line) == 4
        and "joined two versions" in line[0]
        and not re.search(r"\+\d+ -\d+", line[0])
        and sum("@ana-oak" in x for x in line) == 1
        and sum("@ben-elm" in x for x in line) == 1
        and "++ana and ben" in got.stdout,
        got,
    )
    for newer in ("the-move", "the-edit"):
        r = Repo(f"beside-{newer}")
        base = r.save(CY, "base", {"old.md": body(*text)})
        r.git("branch", "side")
        moved, edit = "", ""
        for step in ("edit", "move") if newer == "the-move" else ("move", "edit"):
            if step == "edit":
                r.git("switch", "-q", "side")
                edit = r.save(BEN, "edit under the old name", {"old.md": body(*text[:-1], "ben")})
            else:
                r.git("switch", "-q", "main")
                r.git("mv", "old.md", "new.md")
                moved = r.save(ANA, "move")
                after = r.save(ANA, "edit under the new name", {"new.md": body("ana", *text[1:])})
        r.git("switch", "-q", "main")
        who = {
            "GIT_AUTHOR_NAME": "x",
            "GIT_AUTHOR_EMAIL": "x@x",
            "GIT_COMMITTER_NAME": "x",
            "GIT_COMMITTER_EMAIL": "x@x",
        }
        r.git("merge", "-q", "--no-edit", "side", env=who)
        got = r.ask("new.md")
        have = ids(got)
        ok(
            f"7-no-one-is-lost-beside-a-move-{newer}-newer",
            sorted(have) == sorted(s[:8] for s in (base, moved, after, edit))
            and have.index(after[:8]) < have.index(moved[:8])
            and have[-1] == base[:8],
            got,
        )
        ok(
            f"7-both-edits-are-in-the-file-{newer}",
            (r.root / "new.md").read_text(encoding="utf-8") == body("ana", *text[1:-1], "ben"),
        )


def github() -> None:
    r = Repo("github")
    shas = [r.save(CY, f"v{i}", {"n.md": f"{i}\n"}) for i in range(4)]
    r.git("remote", "add", "origin", "https://github.com/team-oak/notes.git")
    r.git("remote", "add", "upstream", "https://github.com/Saud-Zaid/Stratum.git")
    says = {
        shas[3]: {"author": {"login": "cy-real"}},
        shas[2]: {"author": None},
        shas[1]: "gh: No commit found for SHA (HTTP 422)",
        shas[0]: "gh: Server Error (HTTP 500)",
    }
    r.calls()
    got = r.ask("n.md", "--github", GH_SAYS=json.dumps(says), GH_HOST="git.company.invalid")
    line = rows(got)
    ok(
        "9-githubs-four-answers",
        "@cy-real" in line[0]
        and "ties this to no account" in line[1]
        and "not on GitHub yet" in line[2]
        and "«Cy» (no GitHub" in line[3]
        and "asked no further" in got.stdout
        and got.returncode == 0,
        got,
    )
    asked = r.calls()
    ok(
        "9-origins-own-repository-on-github-com",
        [c[-1] for c in asked] == [f"repos/team-oak/notes/commits/{s}" for s in shas[::-1]]
        and all(c[c.index("--hostname") + 1] == "github.com" for c in asked),
        asked,
    )
    got = r.ask("n.md", "--github", GH_SAYS='{"else": "gh: down"}')
    ok("9-no-call-after-a-failure", len(r.calls()) == 1 and len(rows(got)) == 4, got)
    for name, form in (("the-rows", ["n.md", "--github"]), ("the-identity", ["--identity"])):
        r.git("config", "user.name", "Your Name")
        got = r.ask(*form, GH_SAYS='{"else": "gh: no access for cy.private@example.invalid"}')
        told = got.stdout + got.stderr
        ok(f"3-an-address-in-ghs-own-error-is-hidden-in-{name}",
           "no access for (address hidden)" in told and "cy.private" not in told, got)  # fmt: skip
    r.calls()
    bare = TMP / "only-git"
    bare.mkdir()
    if os.name != "nt":
        (bare / "git").symlink_to(shutil.which("git"))
        got = r.ask("n.md", "--github", PATH=str(bare))
        ok("9-without-gh-the-answer-stands", len(rows(got)) == 4 and "gh is not installed" in got.stdout, got)
    for url, where in (
        ("git@github.com:o/r.git", "o/r"),
        ("ssh://git@github.com/o/r", "o/r"),
        ("https://u:t@github.com/o/r/", "o/r"),
        ("https://git.company.invalid/o/r", ""),
        ("https://github.com.example.invalid/o/r", ""),
        ("git@github.com-work.example.invalid:o/r.git", ""),
        ("git@github.com-my-work:o/r.git", "o/r"),
    ):
        r.git("remote", "set-url", "origin", url)
        r.ask("n.md", "--github", "--limit", "1", GH_SAYS='{"else": {"author": null}}')
        ok(f"9-origin-{url}", [c[-1].split("/commits")[0] for c in r.calls()] == ([f"repos/{where}"] if where else []))


REFUSED = "If GitHub refuses a push with GH007, or you want your account in your versions:"


def identities() -> None:
    r = Repo("identity")
    r.save(CY, "x", {"n.md": "x\n"})
    account = json.dumps({"user": {"login": "Dee-Ash", "id": 77}})
    own = r.root / LOCAL

    def both(
        name: str,
        warns: str,
        who: tuple[str, str] | None,
        origin: str = "",
        settings: str = "",
        quiet: bool = False,
        way_out: bool = False,
        **env: str,
    ) -> None:
        """The person's call and the hook's call on one identity. With `way_out` the person gets the commands beside
        «Nothing to mend.»: GitHub can refuse a push with GH007 for a real address, which is no fault (SHW-T126)."""
        r.git("config", "--unset-all", "user.name", check=False)
        r.git("config", "--unset-all", "user.email", check=False)
        r.git("remote", "remove", "origin", check=False)
        r.git("config", "--unset-all", SAID, check=False)
        if who:
            r.git("config", "user.name", who[0])
            r.git("config", "user.email", who[1])
        if origin:
            r.git("remote", "add", "origin", origin)
        own.write_text(settings, encoding="utf-8")
        r.calls()
        hook = r.ask("--before-save", GH_SAYS=account, **env)
        silent_gh = not r.calls()
        got = r.ask("--identity", GH_SAYS=account, GH_HOST="git.company.invalid", **env)
        asked = r.calls()
        lines = hook.stderr.strip().splitlines()
        ok(
            f"10-{name}-the-hook",
            hook.returncode == 0
            and silent_gh
            and not hook.stdout
            and (
                len(lines) == 1 and warns in lines[0] and "--identity" in lines[0] if warns and not quiet else not lines
            ),
            hook,
        )
        ok(
            f"10-{name}-the-person",
            got.returncode == 0
            and (
                warns in got.stdout
                and "77+Dee-Ash@users.noreply.github.com" in got.stdout
                and all("github.com" in c for c in asked)
                and asked
                if warns
                else "Nothing to mend." in got.stdout and bool(asked) == way_out
            )
            and (REFUSED in got.stdout) == way_out,
            got,
        )
        if way_out:
            after = got.stdout.partition(f"Nothing to mend.\n{REFUSED}\n")[2]
            ok(
                f"1-{name}-the-commands-below-the-line",
                "git -C" in after
                and "user.email" in after
                and "77+Dee-Ash@users.noreply.github.com" in after
                and all("github.com" in c for c in asked)
                and (who or ("", "?"))[1] not in got.stdout + got.stderr,
                got,
            )

    mine, public = "git@github.com:dee-ash/vault.git", "https://github.com/Saud-Zaid/Stratum.git"
    neutral = ("Stratum user", "stratum-user@vault.invalid")
    dee = ("Dee", "77+Dee-Ash@users.noreply.github.com")
    both("nothing-set", "no name or no address", None, mine)
    both("the-example", "the example from the help", ("Your Name", "you@example.com"), mine)
    both("neutral-with-github", "carry no account", neutral, mine)
    both("neutral-with-an-ssh-alias", "carry no account", neutral, "git@github.com-work:team/vault.git")
    both("neutral-without-a-remote", "", neutral)
    both("neutral-on-the-public-repository", "", neutral, public)
    both("neutral-on-the-public-repository-by-an-alias", "", neutral, "git@github.com-work:saud-zaid/stratum.git")
    both("neutral-elsewhere", "", neutral, "https://git.company.invalid/o/r.git")
    both("neutral-and-local", "", neutral, mine, "- identity_check: local\n")
    both("neutral-and-no", "", neutral, mine, "- identity_check (your account?): no\n")
    both("neutral-and-yes", "carry no account", neutral, mine, "- identity_check (your account?): Yes\n")
    both("another-login-and-no", "names another login", ANA, mine, "- github user: Dee-Ash\n- identity_check: no\n")
    both(
        "another-login", "names another login, @ana-oak", ANA, mine, "- github user: Dee-Ash\n- identity_check: local\n"
    )
    both("nothing-set-and-local", "no name or no address", None, mine, "- identity_check: local\n")
    both("the-same-login", "", dee, mine, "- github user: DEE-ash\n")
    both("no-login-in-the-settings", "", ANA, mine, "- github user: (ask)\n")
    both("a-private-address", "", CY, mine, "- github user: Dee-Ash\n", way_out=True)
    both("a-private-address-and-no", "", CY, mine, "- identity_check: no\n", way_out=True)
    both("a-private-address-elsewhere", "", CY, "https://git.company.invalid/o/r.git", "- github user: Dee-Ash\n")
    both("a-private-address-without-a-remote", "", CY, "", "- github user: Dee-Ash\n")
    both(
        "switched-off", "names another login", ANA, mine, "- github user: Dee-Ash\n- identity_check: off\n", quiet=True
    )
    both(
        "judged-by-the-author-of-the-save",
        "names another login, @ben-elm",
        dee,
        mine,
        "- github user: Dee-Ash\n",
        GIT_AUTHOR_NAME=BEN[0],
        GIT_AUTHOR_EMAIL=BEN[1],
    )
    # the one switch
    script = r.root / "AI-Agent/scripts/who_changed.py"
    text = script.read_text(encoding="utf-8")
    script.write_text(text.replace("\nSTOPS_A_SAVE = False\n", "\nSTOPS_A_SAVE = True\n"), encoding="utf-8")
    r.git("config", "user.name", "Your Name")
    got = [r.ask("--before-save") for _ in range(2)]
    ok(
        "15-one-line-makes-it-a-stop-each-time",
        text.count("\nSTOPS_A_SAVE = False\n") == 1
        and [(g.returncode, g.stderr[:8]) for g in got] == [(3, "refused:")] * 2,
        got,
    )
    r.git("config", "user.name", dee[0])
    ok("15-a-stop-lets-a-right-identity-through", r.ask("--before-save").returncode == 0)


def imports() -> None:
    tree = ast.parse((HERE / "who_changed.py").read_text(encoding="utf-8"))
    used = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    used |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    ok(
        "11-the-standard-library-and-two-scripts",
        used <= set(sys.stdlib_module_names) | {"owner_settings", "vault_remotes"},
        used,
    )


def main() -> int:
    try:
        with ThreadPoolExecutor(4) as pool:  # each case has repositories of its own
            list(
                pool.map(
                    lambda case: case(),
                    (
                        two_people,
                        addresses,
                        moves,
                        names,
                        states,
                        joins,
                        github,
                        identities,
                        same_move_twice,
                        logins,
                        one_side_kept,
                        also_named,
                        in_a_save,
                        gits_own_error,
                        once,
                        who_is_asked,
                        in_a_worktree,
                        a_vault_of_one_person,
                        two_accounts,
                        advice,
                        odd_path,
                        neutral_is_the_doctors,
                        imports,
                    ),
                )
            )
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    failed = [(n, g) for n, c, g in R if not c]
    for name, got in failed:
        print(f"FAIL {name} :: {got[:1500]}")
    print(f"WHO-CHANGED-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
