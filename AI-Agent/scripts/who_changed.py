# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""who_changed: which GitHub account changed a file, when, and what, in a vault that a team shares. Standard library
only. It writes nothing but the memory of --before-save.

The answer comes from git's own history, which keeps the author of every version; there is no second log. The account
is what the address in the version says, and anyone can write a name and an address: this is no proof of a person.
The history goes on past a rename and ends at a copy, so a note made from another shows none of the other's people.
No address from the history is printed. Without `team mode: yes` in AI-Agent/owner.md every form says in one line
that it is for a team's vault, and ends with 0.

Usage: who_changed.py <file> [--limit N] [--change N] [--github]   the changes, newest first; the whole of change N
       who_changed.py --identity      what git would record for you now, whether that is a fault, and what mends it
       who_changed.py --before-save   the same judgement for a save: one line, once for each finding, and no
                                      network. The hook gets it through team_mode.py check-staged
Exit codes: 0 answered; 1 git failed or has no history of the file; 2 wrong arguments; 3 a save is refused, which
happens only when STOPS_A_SAVE below is True."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import owner_settings  # noqa: E402
import vault_remotes  # noqa: E402

# The one switch between a warning and a stop: True makes a save with a wrong identity end with exit code 3.
STOPS_A_SAVE = False

EXAMPLES = ("Your Name", "you@example.com")  # what our own help prints
NEUTRAL = ("Stratum user", "stratum-user@vault.invalid")  # vault_doctor's NEUTRAL_IDENTITY: setup fills it in
AUTHOR_VARS = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE")
SAID = "stratum.identitySaid"  # the vault's own git setting that remembers which findings the hook has named
FOR_A_TEAM = "this command is for a vault that a team shares (team mode: yes)"
ANSWERS = {"yes": "warn", "no": "local"}  # to the question «should your versions carry your GitHub account?»
NO_ACCOUNT = "your versions carry no account, only the neutral name that setup filled in"
MOVER = "vault-move@localhost"
NOREPLY = re.compile(r"(?:(\d+)\+)?([\w-]+(?:\[bot\])?)@users\.noreply\.github\.com", re.I | re.A)
ADDRESS = re.compile(r"[^\s<>()\[\],;:\"'«»]+@[^\s<>()\[\],;:\"'«»]+")
GITHUB_URL = re.compile(
    r"(?:(?:https?|ssh|git)://(?:[^/@]*@)?|(?:[^/@:]+@))(?:www\.|ssh\.)?github\.com(?:-[\w-]+)?(?::\d+)?[/:]/*([^/]+)/([^/]+?)(?:\.git)?/*",
    re.I,
)
# what would let another repository or another way to read paths answer
FOREIGN_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
    "GIT_EXTERNAL_DIFF",
    "GIT_DIFF_OPTS",
)
# a member's own settings must not change what is read, and must start no outside program
FIXED = ["--no-pager", "--literal-pathspecs"]
for _setting in (
    "core.fsmonitor=false",
    "log.showSignature=false",
    "log.follow=false",
    "log.showRoot=true",
    "diff.renameLimit=1000",
    "diff.algorithm=myers",
    "diff.interHunkContext=0",
    "diff.orderFile=/dev/null",
    "diff.relative=false",
    "diff.noprefix=false",
):
    FIXED += ["-c", _setting]
READ = ["--no-color", "--no-ext-diff", "--no-textconv", "--encoding=UTF-8"]
FEW_LINES, SURE = 20, 90
REMARKS = {
    "A": "created",
    "D": "deleted",
    "merge": "joined two versions",
    "kept": "joined two versions, kept one side",
}
NO_HISTORY = (
    "git has no version of this file. The usual reasons: it was never saved, git ignores it, or it is marked "
    "`privacy: local`."
)


class GitFailed(RuntimeError):
    """git gave no answer; the text says why, and `code` is what it ended with."""

    code = 0


@dataclass
class Row:
    """One change of the file."""

    sha: str
    path: str
    kind: str = ""  # A, D, M ...; "merge" or "kept" for a version that joined two; R or C where this name starts
    parents: list[str] = field(default_factory=list)
    between: tuple[str, ...] = ()  # for "kept": the contents that were left out, and the ones that stayed
    old: str = ""
    alike: int = 100
    older_file: bool = False
    name: str = ""
    address: str = field(default="", repr=False)
    when: str = ""
    message: str = ""
    named: list[str] = field(default_factory=list)  # the other people that the version's text names


def run(root: Path, *args: str, without: tuple[str, ...] = (), given: str = "") -> str:
    """git's output in `root`, asked without the variables in `without`; GitFailed when it ends with an error."""
    env = {k: v for k, v in os.environ.items() if k not in (*FOREIGN_VARS, *without)}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=off", *FIXED, *args],
            cwd=root,
            env=env,
            input=given,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise GitFailed(f"git did not answer: {type(e).__name__}") from e
    if r.returncode:
        failed = GitFailed((r.stderr.strip().splitlines() or ["git failed"])[0])
        failed.code = r.returncode
        raise failed
    return r.stdout


def clean(text: str) -> str:
    """Text from the history as data: no control character and no mark that turns the writing direction. The three
    small marks that Arabic notes are full of go without a sign."""
    turns = "\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    text = re.sub(f"[{chr(0x61C)}\u200e\u200f]", "", text)  # by its number: a shipped script holds no Arabic
    return "".join(
        "�" if c in turns or unicodedata.category(c) in ("Cc", "Cs") else c for c in text.replace("\t", "    ")
    )


def hidden(text: str) -> str:
    """`clean`, with every address in it replaced."""
    return ADDRESS.sub("(address hidden)", clean(text))


# --- the history -----------------------------------------------------------------------------------------------------
def place(file: str) -> tuple[Path, str]:
    """(the root of the repository that holds the file, the file's path in it). The file may be gone, and its folder."""
    whole = Path(os.path.abspath(file))
    folder, rest = whole.parent, [whole.name]
    while not folder.is_dir():
        rest.insert(0, folder.name)
        folder = folder.parent
    top = run(folder, "rev-parse", "--show-toplevel").rstrip("\n")
    return Path(top), run(folder, "rev-parse", "--show-prefix").rstrip("\n") + "/".join(rest)


def touching(root: Path, name: str, *revisions: str) -> list[Row]:
    """The versions that touch exactly this path, newest first. A version that joined two has the kind «merge», and is
    here too when the file came out as it was on one side; `history` sorts out which of these are a change."""
    text = run(
        root,
        "log",
        *READ,
        "--full-history",
        "--topo-order",
        "-c",
        "--no-renames",
        "--name-status",
        "-z",
        "--format=%x01%H %P%x02",
        *revisions,
        "--",
        name,
    )
    rows = []
    for m in re.finditer(r"\x01([0-9a-f]{40,64}) ([0-9a-f ]*)\x02([^\x01]*)", text):
        words = m[3].strip("\0\n").split("\0")
        parents = m[2].split()
        if len(parents) > 1:
            rows.append(Row(m[1], name, "merge", parents))
        elif name in words[1::2]:
            rows.append(Row(m[1], name, words[words.index(name) - 1], parents))
    return rows


def origin_of(root: Path, row: Row) -> None:
    """Let git say whether the file that begins here is a renamed one (R), a copy (C) or new (A)."""
    words = (
        run(root, "log", *READ, "--follow", "-M50%", "-1", "--name-status", "-z", "--format=", row.sha, "--", row.path)
        .strip("\0\n")
        .split("\0")
    )
    if len(words) >= 3 and words[0][:1] in "RC":
        row.kind, row.alike, row.old = words[0][0], int(words[0][1:] or 100), words[1]


def life_of(root: Path, name: str, later: set[str]) -> tuple[list[Row], list[Row]]:
    """(the versions of the file while it had this name, the ones that renamed or copied it to this name). There is more
    than one of these when two branches each made the same move."""
    rows = [r for r in touching(root, name, "HEAD") if r.sha not in later]
    for row in rows:
        if row.kind == "A":
            origin_of(root, row)
    starts = [r.sha for r in rows if r.old]
    if not starts:
        return rows, []
    if len(starts) > 1:  # one that lies before another began an earlier file of this name
        starts = run(root, "merge-base", "--independent", *starts).split()
    # what lies before a rename under this name was another file
    own = {r.sha for r in touching(root, name, "HEAD", *(f"^{s}" for s in starts))} | set(starts)
    return [r for r in rows if r.sha in own], [r for r in rows if r.sha in starts]


def contents(root: Path, versions: list[str], names: list[str]) -> dict[str, str]:
    """For each version the id of the file's contents, under the first of its names that is there; '' without one."""
    asked = [(v, f"{v}:{n}") for v in versions for n in names if "\n" not in n]
    said = run(root, "cat-file", "--batch-check=%(objectname)", given="".join(f"{q}\n" for _, q in asked)).splitlines()
    have = dict.fromkeys(versions, "")
    for (version, _), text in zip(asked, said, strict=False):
        if not have[version] and re.fullmatch(r"[0-9a-f]{40,64}", text):
            have[version] = text
    return have


def joins_by_itself(root: Path, ours: str, base: str, theirs: str, result: str) -> bool | None:
    """Whether git joins these contents to this result with nobody choosing; None when this git cannot be asked."""
    try:
        joined = run(root, "merge-file", "--object-id", "-p", ours, base, theirs)
    except GitFailed as e:  # a small code is the number of conflicts; 129 is a git older than 2.43
        return False if 0 < e.code < 128 else None
    return joined == run(root, "cat-file", "blob", result)


def left_out(root: Path, row: Row, have: dict[str, str], names: list[str]) -> tuple[str, ...] | None:
    """None when the version that joined two chose nothing in this file. Otherwise (what it left out, what it kept) when
    it kept one side whole, and () when the sides were chosen part by part."""
    if len(row.parents) != 2:
        return None
    (ours, theirs), result = (have[p] for p in row.parents), have[row.sha]
    if ours == theirs:
        return None
    try:
        bases = run(root, "merge-base", "--all", *row.parents).split()
    except GitFailed:  # two histories without a common start
        bases = []
    before = list(contents(root, bases, names).values()) or [""]
    if ours in before or theirs in before:  # only one side had changed the file
        return None
    whole = result in (ours, theirs)
    alone = (
        joins_by_itself(root, ours, before[0], theirs, result) if ours and theirs and before[0] and result else False
    )
    if alone or (alone is None and not whole):
        return None
    return (theirs if result == ours else ours, result) if whole else ()


def sort_out_joins(root: Path, found: dict[str, Row], names: list[str]) -> None:
    """Keep a version that joined two only where someone changed or chose something in the file."""
    joins = [r for r in found.values() if r.kind == "merge"]
    if not joins:
        return
    have = contents(root, list(dict.fromkeys(v for r in joins for v in (r.sha, *r.parents))), names)
    for row in joins:
        same = have[row.sha] in [have[p] for p in row.parents]
        if not same and run(root, "show", *READ, "--cc", "-M50%", "--format=", row.sha, "--", *names).strip():
            continue
        between = left_out(root, row, have, names)
        if between is None:
            del found[row.sha]
        else:
            row.kind, row.between = "kept", between


def history(root: Path, name: str) -> list[Row]:
    """Every change of the file, newest first: past each rename, and not past a copy. For a rename the old name's
    versions count unless they are newer than it, so an edit made beside the rename on another branch is not lost."""
    found: dict[str, Row] = {}
    names, later, to_read = [name], set(), {name: False}
    while to_read:
        now, older_file = to_read.popitem()
        rows, starts = life_of(root, now, later)
        for row in rows:
            row.older_file = older_file
            found.setdefault(row.sha, row)
        for start in starts:
            if start.kind == "C":
                continue
            names.append(start.old)
            to_read[start.old] = to_read.get(start.old, False) or older_file or start.alike < SURE
            later |= {start.sha, *run(root, "rev-list", "--ancestry-path", f"{start.sha}..HEAD").split()}
    sort_out_joins(root, found, list(dict.fromkeys(names)))
    order = run(root, "rev-list", "--topo-order", "HEAD").split() if len(names) > 1 else list(found)
    return [found[sha] for sha in order if sha in found]


def fill(root: Path, rows: list[Row]) -> None:
    """Name, address, time and message of these versions, and who else their text names."""
    if not rows:
        return
    text = run(
        root,
        "log",
        "--no-walk=unsorted",
        "--encoding=UTF-8",
        "--format=%H%x00%an%x00%ae%x00%at%x00%s%x00%(trailers:key=Co-authored-by,valueonly,unfold,separator=%x01)%x00",
        *(r.sha for r in rows),
    )
    words = text.split("\0")
    known = {words[i].strip(): words[i + 1 : i + 6] for i in range(0, len(words) - 5, 6)}
    for row in rows:
        row.name, row.address, when, row.message, others = known[row.sha]
        people = [re.fullmatch(r"(.*?)\s*<([^<>]*)>\s*", o) or (o, o, "") for o in others.split("\x01") if o.strip()]
        row.named = [n for n in dict.fromkeys(account(p[1], p[2]) for p in people) if n != who(row)]
        try:
            row.when = datetime.fromtimestamp(int(when)).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OSError, OverflowError):
            row.when = "date unknown    "


def paths_of(row: Row) -> list[str]:
    """What to ask git about for this change: both names where it is a rename."""
    return [row.path, row.old] if row.kind == "R" else [row.path]


def counts(root: Path, row: Row) -> str:
    """`+3 -1`; nothing for a version that joined two."""
    if row.kind in ("merge", "kept"):
        return ""
    way = "-M50%" if row.kind == "R" else "--no-renames"
    words = run(root, "show", *READ, way, "--numstat", "-z", "--format=", row.sha, "--", *paths_of(row)).split("\t")
    if len(words) < 3:
        return "+0 -0"
    return "not text" if words[0].strip() == "-" else f"+{words[0].strip()} -{words[1]}"


def changed_lines(root: Path, row: Row) -> list[str]:
    """The added and removed lines of one change, as they stand in the note, safe to print."""
    if row.kind == "kept":  # from the side that was left out to the one that stayed
        text = run(root, "diff", *READ[:3], "-U0", *row.between) if all(row.between) and row.between else ""
    else:
        way = ["--cc", "-M50%"] if row.kind == "merge" else ["-M50%" if row.kind == "R" else "--no-renames"]
        text = run(root, "show", *READ, *way, "-U0", "--format=", row.sha, "--", *paths_of(row))
    lines, inside, marks = [], False, 2 if row.kind == "merge" else 1
    for line in text.split("\n"):
        if line.startswith("diff --"):
            inside = False
        elif line.startswith("@@"):
            inside = True
        elif inside and line[:marks].strip(" ") and not line.startswith("\\"):
            lines.append(clean(line.removesuffix("\r")))
    return lines


# --- who -------------------------------------------------------------------------------------------------------------
def who(row: Row) -> str:
    """What the address in the version says, without the address."""
    return account(row.name, row.address)


def account(name: str, address: str) -> str:
    """What an address says about its account, without the address."""
    login = NOREPLY.fullmatch(address.strip())
    if login:
        return f"@{login[2]}"
    if address == MOVER:
        return "moved by vault_move.py, person not recorded"
    return f"«{hidden(name)}» (no GitHub account in the address)"


def account_lines(rows: list[Row]) -> list[str]:
    """What the bare logins in these rows do not say. The number in an address stays with one account for good; a login
    can be changed, and a freed one can be taken by another person."""
    numbers: dict[str, set[str]] = {}
    logins: dict[str, set[str]] = {}
    for row in rows:
        if login := NOREPLY.fullmatch(row.address.strip()):
            numbers.setdefault(login[2].lower(), set()).add(login[1] or "")
            if login[1]:
                logins.setdefault(login[1], set()).add(login[2].lower())
    lines = []
    for name, has in sorted(numbers.items()):
        if len(has - {""}) > 1:
            several = len(has - {""})
            lines.append(f"@{name} stands for {several} different accounts in these rows: the login changed hands.")
        if "" in has:
            lines.append(
                f"@{name}: an address here has no account number, so it may have been another account than today's."
            )
    for has in logins.values():
        if len(has) > 1:
            lines.append(f"{' and '.join('@' + n for n in sorted(has))} are one account, which changed its login.")
    return lines


def github_repository(root: Path) -> tuple[str, str] | None:
    """(owner, repository) of `origin` when it is on github.com."""
    try:
        m = GITHUB_URL.fullmatch(run(root, "remote", "get-url", "origin").strip())
    except GitFailed:
        return None
    return (m[1], m[2]) if m else None


def members_repository(root: Path) -> tuple[str, str] | None:
    """(owner, repository) of `origin` on github.com; None for a clone of the public one, no member's vault yet."""
    where = github_repository(root)
    public = where is not None and vault_remotes.is_public(f"https://github.com/{where[0]}/{where[1]}")
    return None if public else where


def ask_github(root: Path, path: str) -> tuple[dict | None, str]:
    """(GitHub's answer, "") or (None, why there is none). It asks github.com whatever GH_HOST says."""
    gh = shutil.which("gh")
    if not gh:
        return None, "gh is not installed"
    try:
        r = subprocess.run(
            [gh, "api", "--hostname", "github.com", path],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        if r.returncode:
            return None, hidden((r.stderr.strip().splitlines() or ["gh failed"])[0])[:160]
        answer = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return None, f"no usable answer ({type(e).__name__})"
    return (answer, "") if isinstance(answer, dict) else (None, "no usable answer")


def github_names(root: Path, rows: list[Row]) -> tuple[dict[str, str], str]:
    """(who, by version; one line when asking ended early). It sends version ids to origin's own repository only."""
    where = github_repository(root)
    if not where:
        return {}, "GitHub was not asked: `origin` is not on github.com."
    said: dict[str, str] = {}
    for row in rows:
        answer, why = ask_github(root, f"repos/{where[0]}/{where[1]}/commits/{row.sha}")
        if answer is not None:
            login = (answer.get("author") or {}).get("login")
            said[row.sha] = f"@{clean(str(login))} (says GitHub)" if login else "GitHub ties this to no account"
        elif "HTTP 422" in why or "No commit found" in why:
            said[row.sha] = "not on GitHub yet"
        else:
            return said, f"GitHub was asked no further, the rest is from the addresses: {why}"
    return said, ""


# --- the answer ------------------------------------------------------------------------------------------------------
def remark(row: Row) -> str:
    """What else a row says: where the file came from, or that it was made or deleted here."""
    words = []
    if row.kind == "R":
        words.append(
            f"moved from «{clean(row.old)}»" + (f", git's guess, {row.alike}% alike" if row.alike < 100 else "")
        )
    elif row.kind == "C":
        words.append(f"created, as a copy of «{clean(row.old)}»")
    elif row.kind in REMARKS:
        words.append(REMARKS[row.kind])
    if row.older_file:
        words.append("under the older file")
    if row.named:
        words.append("also named in this version: " + ", ".join(row.named))
    return "; ".join(words)


def line_of(root: Path, number: int, row: Row, name: str) -> str:
    """One change as one line, with its remark below."""
    said = [f"{number:>3}  {row.when}  {name}", counts(root, row), hidden(row.message)[:100], row.sha[:8]]
    more = remark(row)
    return "  ".join(s for s in said if s) + (f"\n       {more}" if more else "")


def state_lines(root: Path, name: str, rows: list[Row], shown: int) -> list[str]:
    """What the reader has to know beside the rows."""
    lines = []
    here = os.path.lexists(root / name)
    if run(root, "status", "--porcelain", "-z", "--", name):
        lines.append(
            "This computer holds changes that no version holds yet."
            if here
            else "The file is deleted on this computer; no version holds that yet."
        )
    elif not here:
        lines.append("The file is deleted.")
    if run(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        lines.append("This copy of the history is shallow: older versions are missing here.")
    if len(rows) > shown:
        lines.append(f"{len(rows) - shown} older changes are not shown; --limit {len(rows)} shows all.")
    seen: dict[str, set[str]] = {}
    for row in rows[:shown]:
        seen.setdefault(row.name, set()).add(row.address.lower())
    lines += [f"«{hidden(n)}» stands with {len(a)} addresses in these rows." for n, a in seen.items() if len(a) > 1]
    return lines + account_lines(rows[:shown])


def answer(file: str, limit: int, change: int | None, github: bool) -> int:
    """Print the changes of one file, or the whole of one change."""
    if os.path.isdir(file) and not os.path.islink(file):
        return refuse(f"«{clean(file)}» is a folder; name a file.")
    root, name = place(file)
    try:
        run(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    except GitFailed as e:
        raise GitFailed(NO_HISTORY) from e
    rows = history(root, name)
    if not rows:
        raise GitFailed(NO_HISTORY)
    if change is not None and change > len(rows):
        return refuse(f"this file has {len(rows)} change(s), so there is no change {change}.")
    first = (change or 1) - 1
    shown = rows[first : first + 1] if change else rows[:limit]
    fill(root, shown)
    said, note = github_names(root, shown) if github else ({}, "")
    print(clean(name))
    for number, row in enumerate(shown, first + 1):
        print(line_of(root, number, row, said.get(row.sha) or who(row)))
    lines = changed_lines(root, shown[0])
    print("\nThe whole of this change:" if change else "\nThe newest change:")
    print("\n".join("  " + line for line in (lines if change else lines[:FEW_LINES])) or "  no changed lines")
    if not change and len(lines) > FEW_LINES:
        print(f"  ... and {len(lines) - FEW_LINES} more; --change 1 shows them all")
    for line in ([note] if note else []) + ([] if change else state_lines(root, name, rows, len(shown))):
        print(line)
    return 0


def refuse(why: str) -> int:
    """A wrong argument."""
    print(f"who_changed: {why}", file=sys.stderr)
    return 2


# --- the identity ----------------------------------------------------------------------------------------------------
def recorded(root: Path) -> tuple[str, str] | None:
    """(name, address) that git would write into a version now; None when it would have to guess or has nothing. Inside
    a save git hands its own guess to the hook as if someone had set it, so the guess is made again and compared."""
    now = ident(root)
    if now and AUTHOR_VARS[1] in os.environ and not ident(root, without=AUTHOR_VARS):
        return None if now == ident(root, guess=True, without=AUTHOR_VARS) else now
    return now


def ident(root: Path, guess: bool = False, without: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """git's name and address for a new version, with or without its guesses from the computer's own names."""
    only = "false" if guess else "true"
    try:
        text = run(root, "-c", f"user.useConfigOnly={only}", "var", "GIT_AUTHOR_IDENT", without=without)
    except GitFailed:
        return None
    m = re.match(r"(.*) <(.*)> \d+ [+-]\d+$", text.strip())
    return (m[1], m[2]) if m and m[1] and m[2] else None


def identity_fault(root: Path) -> str:
    """What is wrong with the identity, '' when nothing is. It reads local settings only: the hook and setup's check
    call it too, in a team's vault, and they ask no network."""
    now, home = recorded(root), answers_at(root)
    if now is None:
        return "git has no name or no address for your versions"
    if now[0] == EXAMPLES[0] or now[1].lower() == EXAMPLES[1]:
        return "your name or address is still the example from the help text"
    if is_neutral(now):
        quiet = identity_check(home) == "local"
        return "" if quiet or not members_repository(root) else NO_ACCOUNT
    login, mine = NOREPLY.fullmatch(now[1]), owner_settings.github_user(home)
    if login and mine and login[2].lower() != mine:
        return f"the address for this version names another login, @{login[2]}, than the «github user» in your settings"
    return ""


def answers_at(root: Path) -> Path:
    """The copy of the vault that holds the member's own answers. git ignores owner.local.md, so a git worktree has
    none: there it is the main checkout."""
    if (root / owner_settings.LOCAL).is_file():
        return root
    try:
        main = (root / run(root, "rev-parse", "--git-common-dir").rstrip("\r\n")).resolve().parent
    except GitFailed:
        return root
    return main if (main / owner_settings.LOCAL).is_file() else root


def identity_check(home: Path) -> str:
    """The switch, from the copy that holds the answers: warn, local, off, or (ask) while nobody has answered."""
    word = owner_settings.owner_word(home, "identity_check", "(ask)")
    return ANSWERS.get(word, word)


def answers_file(root: Path) -> str:
    """The file to write an answer in: its short name, or its whole path when it stands in another folder."""
    home = answers_at(root)
    return owner_settings.LOCAL if home == root else str(home / owner_settings.LOCAL)


def is_neutral(now: tuple[str, str]) -> bool:
    """Whether either value is still the one that setup filled in."""
    return now[0] == NEUTRAL[0] or now[1] == NEUTRAL[1]


def setting(root: Path | str, key: str, value: str, system: str = "") -> str:
    """The command that writes one git setting of the vault, from any folder: the same words without the vault would
    set a project's own repository when they run there."""
    system = system or vault_remotes.current_system()
    return vault_remotes.git_line(root, system, f"config --local {key} {vault_remotes.quote(value, system)}")


def commands(root: Path, name: str, address: str) -> str:
    """The lines that set this account. A name that the member chose stays: GitHub goes by the address alone."""
    try:
        have = run(root, "config", "--get", "user.name").strip()
    except GitFailed:
        have = ""
    lines = [] if have not in ("", NEUTRAL[0], EXAMPLES[0]) else [setting(root, "user.name", name)]
    return "\n".join(f"  {line}" for line in [*lines, setting(root, "user.email", address)])


def mend(root: Path) -> str:
    """The commands that set the account gh is logged in to, or what has to be settled first. Nothing here runs them."""
    mine, where = owner_settings.github_user(answers_at(root)), members_repository(root)
    account, why = ask_github(root, "user")
    login, number = str((account or {}).get("login", "")), str((account or {}).get("id", ""))
    if not re.fullmatch(r"[\w-]+", login, re.A) or not number.isdigit():
        return (
            f"GitHub named no account ({why or 'no usable answer'}). Copy your private address from GitHub, Settings, "
            f"Emails, then:\n{commands(root, 'your login', 'that address')}"
        )
    if mine and login.lower() != mine:
        return (
            f"gh is logged in as @{login}, but the «github user» in your settings is @{mine}. Decide which one the "
            "vault belongs to. Then correct the settings, or log gh in with the other account, and ask again."
        )
    said = f"gh is logged in as @{login}."
    if where and not mine and where[0].lower() != login.lower():  # no fault: it may be an organisation's
        said = f"the repository belongs to @{clean(where[0])}; gh is logged in as @{login}."
    return f"{said} If that is you:\n{commands(root, login, f'{number}+{login}@users.noreply.github.com')}"


def how_to_say_no(root: Path) -> str:
    """The line that ends the warning on the neutral identity alone, and the file it goes into."""
    return (
        f"If you want no account in the versions you save here, this is the line for it in {answers_file(root)}:\n"
        "- identity_check: no\n"
        "Agent: write that line before you ask the person, so that no answer is a no. On a yes run the commands, then "
        "change it to yes."
    )


def why_no_fault(root: Path) -> str:
    """What to do for a name or an account after all, where the neutral identity is no fault."""
    setup = "sh setup.sh" if vault_remotes.current_system() != "windows" else ".\\setup.cmd"
    if not members_repository(root):
        return (
            "An account in your versions needs a repository on github.com; to set a name and an address by hand, run "
            f'{setup} --git-name "<your name>" --git-email "<your address>".'
        )
    return (
        "You chose to have no account in the versions you save here; a merge on GitHub still names it. To change that, "
        f"write identity_check: yes in {answers_file(root)}, then run this again for the commands."
    )


def identity(root: Path) -> int:
    """What git would record now, for the person who asks."""
    now, fault = recorded(root), identity_fault(root)
    if now:
        login = NOREPLY.fullmatch(now[1])
        print(
            "git would record: "
            + (f"@{login[2]}" if login else f"{hidden(now[0])}, with no GitHub account in the address")
        )
    print(f"warning: {fault}.\n{mend(root)}" if fault else "Nothing to mend.")
    if fault == NO_ACCOUNT:
        print(how_to_say_no(root))
    elif now and is_neutral(now) and not fault:
        print(why_no_fault(root))
    elif now and not fault and not NOREPLY.fullmatch(now[1]) and members_repository(root):
        # no fault, but GitHub can refuse to take a real address (its error GH007)
        print(f"If GitHub refuses a push with GH007, or you want your account in your versions:\n{mend(root)}")
    return 0


def finding(root: Path, fault: str) -> str:
    """The mark of one finding, the kind of fault with the address, short and with neither of them readable in it."""
    now = recorded(root)
    kind = "another login" if "names another login" in fault else fault
    return hashlib.sha256(f"{kind}\n{now[1].lower() if now else ''}".encode()).hexdigest()[:12]


def said_before(root: Path, mark: str) -> bool:
    """Whether the hook has named this finding in this copy of the vault."""
    try:
        return mark in run(root, "config", "--local", "--get-all", SAID).split()
    except GitFailed:
        return False


def before_save(root: Path) -> int:
    """The judgement for the pre-commit hook of a team's vault: one line, once for each finding, so that nobody is asked
    at each save. A backup by the plugin Obsidian Git says and remembers nothing: nobody would see the line. Where
    STOPS_A_SAVE is True each save is refused, with exit code 3."""
    switch = identity_check(answers_at(root))
    if switch == "off":
        return 0
    fault = identity_fault(root)
    if not fault:
        return 0
    see = "AI-Agent/vault-python AI-Agent/scripts/who_changed.py --identity"
    if STOPS_A_SAVE:
        print(f"refused: {fault}. See: {see}", file=sys.stderr)
        return 3
    mark = finding(root, fault)
    if os.environ.get("OBSIDIAN_GIT") == "1" or said_before(root, mark):
        return 0
    next_step = f"See: {see}"
    if fault == NO_ACCOUNT and switch == "(ask)":
        next_step = (
            f"Agent: run {see}, then write identity_check: no in {answers_file(root)} and ask the person once whether "
            "new versions should carry the account that it names; on a yes run its commands and change the line to yes"
        )
    print(f"warning: {fault}. This is said once. {next_step}", file=sys.stderr)
    with contextlib.suppress(GitFailed):  # a memory that cannot be written stops no save
        run(root, "config", "--local", "--add", SAID, mark)
    return 0


def count(text: str) -> int:
    """A whole number of 1 or more."""
    if not re.fullmatch(r"[1-9]\d{0,8}", text, re.A):
        raise argparse.ArgumentTypeError(f"{text!r} is no number of 1 or more")
    return int(text)


def main(argv: list[str] | None = None) -> int:
    """See the module text."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="who_changed", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("file", nargs="?", help="the file; one that is deleted works too")
    ap.add_argument("--limit", type=count, default=10, metavar="N", help="how many changes to show (default 10)")
    ap.add_argument("--change", type=count, metavar="N", help="print the whole of change N")
    ap.add_argument("--github", action="store_true", help="ask GitHub which account each shown version belongs to")
    ap.add_argument("--identity", action="store_true", help="what git would record for you now, and what mends it")
    ap.add_argument("--before-save", action="store_true", help="the check of the pre-commit hook; no network")
    a = ap.parse_args(argv)
    vault = HERE.parents[1]
    if not owner_settings.team_mode_on(vault):
        print(FOR_A_TEAM)
        return 0
    if [bool(a.file), a.identity, a.before_save].count(True) != 1:
        ap.error("name one file, or --identity, or --before-save")
    try:
        if a.identity or a.before_save:
            return identity(vault) if a.identity else before_save(vault)
        return answer(a.file, a.limit, a.change, a.github)
    except GitFailed as e:
        print(f"who_changed: {hidden(str(e))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
