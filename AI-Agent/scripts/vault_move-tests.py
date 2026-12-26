# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for vault_move (S13 M27/M34) on temporary git repositories, every git call without GIT_*:
the dry run counts the links, the path mentions, the files --leave keeps and the untracked targets, and changes nothing;
a move without --lessons-ack (or with a bare «none») is refused; --commit makes the rename commit and the rewrite commit
(lessons named), stages a tracked file under an ignored folder (the M34 spike's rc 2), leaves the --leave prefix and
the untracked file alone, keeps AD1-style boundaries, appends the path table, and `git revert` of both commits gives 0
diff; a folder holding a launched intent run is refused; a failure after the rename commit rolls it back (HEAD, index
and files as before); a file edited after the read stops the move with exit 3 semantics and nothing moved; an existing
target is refused; --help names --lessons-ack.
SHW-T69, cases L01 to L20: a move brings no local file (`privacy: local`) into a commit, a push or the path table. They
run whole, in a vault with the release's hooks and a bare repository as the remote, built by privacy_local-tests.py.
Four of them run at a time (SHW-T91). A case that replaces something in this process is marked `alone` and runs after
the others. A case does not change the current folder or an environment value.
Usage: vault_move-tests [word]     only the L cases whose name holds the word"""

import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_move as vm

R: list = []
OWN = threading.local()  # the results of the case that this thread runs
TOP = Path(tempfile.mkdtemp(prefix="vm-tests-"))
atexit.register(shutil.rmtree, TOP, ignore_errors=True)
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
OLD, NEW = "01-Projects/Proj", "04-Archive/Proj"
FILES = {
    "01-Projects/Proj/Proj.md": "# Proj\nSee [[Note A]] and [b](notes/b.md).\n",
    "01-Projects/Proj/Note A.md": "# A\n",
    "01-Projects/Proj/notes/b.md": "# b\n",
    "01-Projects/Proj12/Proj12.md": "# other\n",
    "00-Inbox/links.md": "[[01-Projects/Proj/Note A|alias]] and [x](../01-Projects/Proj/notes/b.md)\n"
    "path `01-Projects/Proj/notes/b.md` and 01-Projects/Proj12/Proj12.md\n",
    "AI-Agent/scripts/reader.py": 'P = "01-Projects/Proj/notes"\n',
    "AI-Agent/config/path-map.json": '{"version": 1, "entries": []}\n',
    ".gitignore": "AI-Agent/scratch/\n",
    "records/phase0/rec.md": "# rec\nThe path 01-Projects/Proj stays as written.\n",
    "Runs/run-1/contract.json": '{"frozen_files": ["Runs/run-1/x.md"]}\n',
    "Runs/run-1/x.md": "# frozen\n",
}


def ok(name: str, cond: object, got: object = "") -> None:
    getattr(OWN, "results", R).append((name, bool(cond), got))


def git(root: Path, *a: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.quotePath=false", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=True,
    ).stdout


def repo() -> tuple:
    root = Path(tempfile.mkdtemp(prefix="vm-", dir=TOP))
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    (root / "AI-Agent/scratch").mkdir(parents=True)
    (root / "AI-Agent/scratch/plan.md").write_text("plan for 01-Projects/Proj\n", encoding="utf-8")
    git(root, "add", "-f", "AI-Agent/scratch/plan.md")
    git(root, "commit", "-q", "-m", "base")
    (root / "untracked").mkdir()
    (root / "untracked/u.md").write_text("see 01-Projects/Proj\n", encoding="utf-8")
    return root, git(root, "rev-parse", "HEAD").strip()


def cli(root: Path, *a: str, env: dict | None = None) -> tuple:
    r = subprocess.run(
        [sys.executable, str(HERE / "vault_move.py"), "--tree", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env or ENV,
        check=False,
    )
    try:
        return r.returncode, json.loads(r.stdout)
    except ValueError:
        return r.returncode, {"raw": r.stdout + r.stderr}


root, base = repo()
status0 = git(root, "status", "--porcelain")
rc, rep = cli(root, "--dry-run", "--leave", "records/phase0", OLD, NEW)
ok(
    "T1-dry-run-counts",
    rc == 0
    and rep.get("files") == 4
    and rep.get("links") == 2
    and rep.get("left", {}).get("files") == ["records/phase0/rec.md"]
    and rep.get("stage", {}).get("untracked") == ["untracked/u.md"]
    and rep.get("stage", {}).get("tracked") == 3,
    rep,
)
ok("T2-dry-run-changes-nothing", git(root, "status", "--porcelain") == status0 and (root / OLD).is_dir(), status0)
rc, rep = cli(root, "--commit", OLD, NEW)
rc2, rep2 = cli(root, "--commit", "--lessons-ack", "none", OLD, NEW)
rc3, rep3 = cli(root, "--commit", "--lessons-ack", "03-Resources/missing.md", OLD, NEW)
ok(
    "T3-lessons-ack-required",
    rc == rc2 == rc3 == 2 and "lessons-ack" in rep.get("refused", "") and (root / OLD).is_dir(),
    (rep, rep2, rep3),
)
rc, rep = cli(root, "--commit", "--lessons-ack", "none: test fixture", "--leave", "records/phase0", OLD, NEW)
log = git(root, "log", "--format=%s%n%b", f"{base}..HEAD")
ok(
    "T4-commit-gives-two-commits-with-lessons",
    rc == 0
    and len(rep.get("commits", [])) == 2
    and log.startswith(f"rewrite links and paths after {OLD} -> {NEW}\nlessons: none: test fixture")
    and f"move (rename only): {OLD} -> {NEW}" in log,
    (rep, log),
)
ok(
    "T5-tracked-file-under-ignored-folder-is-committed",
    "04-Archive/Proj" in git(root, "show", "HEAD:AI-Agent/scratch/plan.md"),
    git(root, "show", "--stat", "HEAD"),
)
links = (root / "00-Inbox/links.md").read_text(encoding="utf-8")
ok(
    "T6-links-and-mentions-rewritten-with-boundaries",
    "[[Note A|alias]]" in links
    and "(../04-Archive/Proj/notes/b.md)" in links
    and "`04-Archive/Proj/notes/b.md`" in links
    and "01-Projects/Proj12/Proj12.md" in links
    and '"04-Archive/Proj/notes"' in (root / "AI-Agent/scripts/reader.py").read_text(encoding="utf-8"),
    links,
)
ok(
    "T7-left-and-untracked-files-unchanged",
    (root / "records/phase0/rec.md").read_text(encoding="utf-8") == FILES["records/phase0/rec.md"]
    and (root / "untracked/u.md").read_text(encoding="utf-8") == "see 01-Projects/Proj\n"
    and rep.get("untracked_not_written") == ["untracked/u.md"]
    and git(root, "status", "--porcelain") == "?? untracked/\n",
    (rep, git(root, "status", "--porcelain")),
)
table = json.loads((root / "AI-Agent/config/path-map.json").read_text(encoding="utf-8"))
ok("T8-path-table-appended", [(e["old"], e["new"]) for e in table["entries"]] == [(OLD, NEW)], table)
c1, c2 = rep["commits"] if rc == 0 else ("HEAD", "HEAD")
git(root, "revert", "--no-edit", c2, c1)
ok("T9-revert-gives-zero-diff", git(root, "diff", base, "HEAD", "--stat") == "", git(root, "diff", base, "--stat"))

root, base = repo()
rc, rep = cli(root, "--dry-run", "Runs/run-1", "04-Archive/run-1")
ok("T10-intent-run-refused", rc == 2 and "intent runs" in rep.get("refused", ""), rep)
rc, rep = cli(root, "--dry-run", OLD, "01-Projects/Proj12")
ok("T11-existing-target-refused", rc == 2 and "already exists" in rep.get("refused", ""), rep)


def who_moved(name: str, settings: dict, wanted: tuple, mode: str = "yes", **env: str) -> None:
    """SHW-T95: in a team the two commits of a move carry the member's identity, or the tool's own where git has none.
    In a vault of one person they carry the tool's own."""
    root, _ = repo()
    if mode:
        (root / "AI-Agent/owner.md").write_text(f"- team mode: {mode}\n", encoding="utf-8")
        git(root, "add", "-f", "AI-Agent/owner.md")
        git(root, "commit", "-q", "-m", "the owner's settings")
    home = Path(tempfile.mkdtemp(prefix="home-", dir=TOP))  # no identity from this computer's own git settings
    for key, value in settings.items():
        git(root, "config", key, value)
    clean = {k: v for k, v in ENV.items() if k not in ("EMAIL", "XDG_CONFIG_HOME")}
    clean |= {"HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    rc, rep = cli(root, "--commit", "--lessons-ack", "none: test fixture", OLD, NEW, env=clean | env)
    got = git(root, "log", "-2", "--format=%an|%ae|%cn|%ce").split()
    ok(f"T-who-moved-{name}", rc == 0 and got == ["|".join(wanted)] * 2, (rc, rep, got))


TOOL, DEE = ("vault_move.py", "vault-move@localhost"), ("Dee", "77+dee-ash@users.noreply.github.com")
who_moved("the-member", {"user.name": DEE[0], "user.email": DEE[1]}, DEE * 2)
who_moved("the-member-alone", {"user.name": DEE[0], "user.email": DEE[1]}, TOOL * 2, mode="no")
who_moved("the-member-without-the-line", {"user.name": DEE[0], "user.email": DEE[1]}, TOOL * 2, mode="")
who_moved("nobody", {}, TOOL * 2)


def who_moved_elsewhere(name: str, here: str, there: str, wanted: tuple) -> None:
    """A move that starts from one vault's script, with --tree on another: the vault in which it moves decides."""
    home = Path(tempfile.mkdtemp(prefix="other-", dir=TOP))
    scripts = home / "AI-Agent/scripts"
    scripts.mkdir(parents=True)
    for file in HERE.glob("*.py"):
        if not file.stem.endswith("-tests"):
            shutil.copy(file, scripts)
    (home / "AI-Agent/owner.md").write_text(f"- team mode: {here}\n", encoding="utf-8")
    root, _ = repo()
    (root / "AI-Agent/owner.md").write_text(f"- team mode: {there}\n", encoding="utf-8")
    git(root, "config", "user.name", DEE[0])
    git(root, "config", "user.email", DEE[1])
    git(root, "add", "-f", "AI-Agent/owner.md")
    git(root, "commit", "-q", "-m", "the owner's settings")
    clean = ENV | {"PYTHONDONTWRITEBYTECODE": "1"}
    ask = ["--tree", str(root), "--commit", "--lessons-ack", "none: test fixture", OLD, NEW]
    r = subprocess.run([sys.executable, str(scripts / "vault_move.py"), *ask], env=clean, cwd=home,
                       capture_output=True, text=True, encoding="utf-8", check=False)  # fmt: skip
    got = git(root, "log", "-2", "--format=%an|%ae|%cn|%ce").split()
    ok(f"T-who-moved-{name}", r.returncode == 0 and got == ["|".join(wanted)] * 2, (r, got))


who_moved_elsewhere("from-a-persons-vault-in-a-teams", "no", "yes", DEE * 2)
who_moved_elsewhere("from-a-teams-vault-in-a-persons", "yes", "no", TOOL * 2)
who_moved("a-guess-from-the-computer", {}, TOOL * 2, EMAIL="guess@laptop.example.invalid")
who_moved("a-name-alone", {"user.name": DEE[0]}, TOOL * 2, EMAIL="guess@laptop.example.invalid")
who_moved("the-author-alone", {}, TOOL * 2, GIT_AUTHOR_NAME=DEE[0], GIT_AUTHOR_EMAIL=DEE[1],
          EMAIL="guess@laptop.example.invalid")  # fmt: skip
who_moved("the-author-alone-in-the-settings", {"author.name": DEE[0], "author.email": DEE[1]}, DEE + TOOL,
          EMAIL="guess@laptop.example.invalid")  # fmt: skip

root, base = repo()
status0 = git(root, "status", "--porcelain")
real_git = vm.git


def failing_git(r: Path, *a: str, check: bool = True) -> subprocess.CompletedProcess:
    if "commit" in a and any(str(x).startswith("rewrite links") for x in a):
        raise vm.Refused("git commit failed: simulated")
    return real_git(r, *a, check=check)


vm.git = failing_git
try:
    vm.apply(vm.plan_move(root, OLD, NEW), "none: test", commit=True)
    rolled = "no refusal"
except vm.Refused as e:
    rolled = str(e)
vm.git = real_git
ok(
    "T12-failure-after-rename-commit-rolls-back",
    "rolled back" in rolled
    and git(root, "rev-parse", "HEAD").strip() == base
    and git(root, "status", "--porcelain") == status0
    and (root / OLD).is_dir()
    and not (root / NEW).exists()
    and git(root, "diff", "HEAD") == "",
    (rolled, git(root, "status", "--porcelain")),
)

plan = vm.plan_move(root, OLD, NEW)
first = sorted(plan.writes)[0]
with open(root / first, "a", encoding="utf-8") as fh:
    fh.write("an edit while the tool runs\n")
try:
    vm.apply(plan, "none: test")
    changed = "no refusal"
except vm.ChangedAfterRead as e:
    changed = str(e)
ok(
    "T13-changed-after-read-moves-nothing",
    "changed after it was read" in changed and (root / OLD).is_dir() and not (root / NEW).exists(),
    changed,
)
r = subprocess.run(
    [sys.executable, str(HERE / "vault_move.py"), "--help"],
    capture_output=True,
    text=True,
    encoding="utf-8",
    errors="replace",
    env=ENV,
    check=False,
)
ok("T14-help-names-lessons-ack", r.returncode == 0 and "--lessons-ack" in r.stdout, r.stdout[:200])

# T14b: the report is UTF-8 where Python's own output is a code page, as on Windows
# decoded at run time: a shipped file holds no Arabic text
ARABIC = r"\u0627\u0644\u0639\u0645\u0644".encode("ascii").decode("unicode_escape")
for word, folder in (("accented", "caf\u00e9"), ("arabic", ARABIC)):
    root = TOP / f"t14b-{word}"
    (root / folder).mkdir(parents=True)
    (root / folder / "a.md").write_text("# a\n", encoding="utf-8")
    r = subprocess.run(
        [sys.executable, str(HERE / "vault_move.py"), "--tree", str(root), "--lessons-ack", "none: t", folder, "new"],
        capture_output=True,
        env={**ENV, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
        check=False,
    )
    good = r.returncode == 0 and f'"old": "{folder}"'.encode() in r.stdout and (root / "new/a.md").is_file()
    ok(f"T14b-the-report-of-a-move-is-utf-8-{word}", good, (r.returncode, r.stdout[:120], r.stderr[-200:]))

root, base = repo()
(root / ".vault-release/base/01-Projects").mkdir(parents=True)
(root / ".vault-release/base/01-Projects/n.md").write_text("see 01-Projects/Proj/a.md\n", encoding="utf-8")
(root / "release_manifest.json").write_text('{"files": ["01-Projects/Proj/a.md"]}\n', encoding="utf-8")
git(root, "add", "-A")
git(root, "commit", "-q", "-m", "member update records")
rc, rep = cli(root, "--dry-run", "--leave", "records/phase0", OLD, NEW)
ok("T15-member-update-records-never-rewritten", rc == 0 and rep.get("files") == 4, rep)

# S16 P3: a marked project folder is never read or edited by a move; its links into the move are counted
root, _ = repo()
(root / "team").mkdir()
(root / "team/.stratum-project").write_text("name: team\n", encoding="utf-8")
(root / "team/n.md").write_text(f"[p](../{OLD}/x.md) and [[{OLD}/x]]\n", encoding="utf-8")
rc, rep = cli(root, "--dry-run", OLD, NEW)
ok(
    "S16-project-not-edited-and-counted",
    rc == 0
    and rep.get("projects_not_edited") == ["2 link(s) in project team not edited (its own repository)"]
    and "team/n.md" not in json.dumps({k: v for k, v in rep.items() if k != "projects_not_edited"}),
    rep,
)

# S16c N3: a move whose target lies in a project repository is refused, nothing written
root, _ = repo()
(root / "team").mkdir()
(root / "team/.stratum-project").write_text("name: team\n", encoding="utf-8")
before = git(root, "status", "--porcelain")
rc, rep = cli(root, "--dry-run", "--lessons-ack", "none: test fixture", OLD, "team/Proj")
ok(
    "T16-a-target-in-a-project-repository-is-refused",
    rc == 2
    and "project repository team" in rep.get("refused", "")
    and not (root / "team/Proj").exists()
    and git(root, "status", "--porcelain") == before,
    rep,
)


# ---- local files (SHW-T69) -------------------------------------------------------------------------------------------
def privacy_suite() -> Any:
    """privacy_local-tests.py as a module: its vault with the release's hooks and its search of the remote."""
    spec = importlib.util.spec_from_file_location("privacy_suite", HERE / "privacy_local-tests.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PT = privacy_suite()
WORK, JOB = "02-Areas/Work", "02-Areas/Job"
DIARY, SHEET = "diary.md", "accounts.csv"
SECRET = "zebra striped secret"
MAP = "AI-Agent/config/path-map.json"
LOCAL_CASES: list = []
ALONE: set = set()


def local_case(fn: Callable) -> Callable:
    LOCAL_CASES.append(fn)
    return fn


def alone(fn: Callable) -> Callable:
    """For a case that replaces something in this process, which a case beside it would meet."""
    ALONE.add(fn)
    return fn


def both(v: Any, name: str, *words: str) -> None:
    """Save and push through the hooks, twice, because a path that the first save takes off the list goes up with the
    second. None of the words is anywhere in the remote then, and an ordinary word is."""
    sent, said = True, ""
    for n in (1, 2):
        v.write("after.md", f"{name} {n}\n")  # there is always something to save
        said, r = v.save(name), v.push()
        sent = sent and "rc=0" in said and r.returncode == 0
    held = [w for w in (SECRET, *words) if v.in_remote("", w)]
    ok(f"{name}-nothing-local-in-the-remote", sent and not held, (held, said, r.stdout + r.stderr))
    ok(f"{name}-the-search-finds-an-ordinary-word", v.in_remote("", "an ordinary plan") and v.in_remote("", "plan.md"))


def make_prepared() -> None:
    """The vault that every case starts from: ordinary notes, saved and pushed. No local file yet: the list keeps the
    number of a file on the disk, and a copy has another one."""
    v = PT.vault("prepared")
    v.write(f"{WORK}/plan.md", PT.note("private", "an ordinary plan"))
    v.write("02-Areas/Bank/open.md", PT.note("private", "opening hours of the bank, and nothing else"))
    v.write("02-Areas/outside.md", PT.note("private", "a page of links: [[plan]]"))
    v.save("base")
    v.push()


def local_vault(tag: str, listed: bool = True) -> Any:
    """Work holds an ordinary note and, when listed, a local note and a local table that name their own folder."""
    top = PT.TMP / tag
    shutil.copytree(PT.TMP / "prepared", top, symlinks=True)
    v = PT.Vault(top / "v", top / "r.git")
    v.git("remote", "set-url", "origin", v.bare)
    if listed:
        v.write(f"{WORK}/{DIARY}", PT.note("local", f"{SECRET}, written in {WORK}/{DIARY}"))
        v.write(f"{WORK}/{SHEET}", f"{SECRET},see {WORK}/plan.md and 02-Areas/Bank/open.md\n")
        v.tool("set", f"{WORK}/{DIARY}")
        v.tool("add", f"{WORK}/{SHEET}")
        v.save("local")
        v.push()
    return v


def move(v: Any, old: str, new: str, *flags: str) -> tuple:
    """(exit code, report) of the tool, run as a person runs it."""
    ack = () if "--lessons-ack" in flags or "--dry-run" in flags else ("--lessons-ack", "none: test")
    return cli(v.root, *flags, *ack, old, new)


def state(v: Any) -> tuple:
    """Everything a refused or undone move must leave alone: files, index, commits and the list."""
    kept = [p for p in v.root.rglob("*") if p.is_file() and ".git" not in p.relative_to(v.root).parts]
    lists = [v.root / ".git/info/exclude", v.root / ".git/stratum-local/state.json"]
    left = sorted(str(p) for p in v.root.rglob("*.move-tmp*"))
    data = {str(p): p.read_bytes() for p in [*kept, *lists] if p.is_file()}
    return data, v.out("ls-files", "-s"), v.out("rev-parse", "HEAD"), left


def same_refusal(v: Any, name: str, old: str, new: str, *words: str, flags: tuple = ("--commit",)) -> None:
    """Refused with exit 2 and one JSON line that holds the words, with and without --dry-run, and nothing changed."""
    before = state(v)
    for dry in ((), ("--dry-run",)):
        rc, rep = move(v, old, new, *flags, *dry)
        said = str(rep.get("refused", ""))
        good = rc == 2 and all(w in said for w in words)
        ok(f"{name}-refused{'-dry' if dry else ''}", good and state(v) == before, (rc, rep))


def in_process(v: Any, hook: Callable | None = None, **k: Any) -> str:
    """apply() in this process, for a failure that a command line cannot bring about; the refusal's text."""
    try:
        vm.apply(vm.plan_move(v.root, WORK, JOB), "none: test", hook, **k)
    except vm.Refused as e:
        return str(e)
    except OSError as e:
        return f"not in the tool's form: {e!r}"
    return "no refusal"


@local_case
def l01_a_folder_with_a_note_and_an_attachment() -> None:
    v = local_vault("l01")
    sheet, before = v.read(f"{WORK}/{SHEET}"), state(v)
    rc, rep = move(v, WORK, JOB, "--dry-run")
    named = rep.get("local", {}).get("not_rewritten")
    ok("L01-dry-run-names-the-attachment", rc == 0 and named == [f"{WORK}/{SHEET}"] and state(v) == before, rep)
    rc, rep = move(v, WORK, JOB)
    named = rep.get("local", {}).get("not_rewritten")
    ok("L01-the-report-names-the-attachment", rc == 0 and named == [f"{JOB}/{SHEET}"], rep)
    ok("L01-the-list-followed", v.entries() == [f"{JOB}/{SHEET}", f"{JOB}/{DIARY}"], v.entries())
    ok("L01-the-attachment-is-unchanged", v.read(f"{JOB}/{SHEET}") == sheet)
    ok("L01-the-note-is-rewritten", f"{JOB}/{DIARY}" in v.read(f"{JOB}/{DIARY}").decode())
    ok("L01-an-ordinary-folder-gets-its-row", f'"{JOB}"' in v.read(MAP).decode(), v.read(MAP))
    both(v, "L01", DIARY, SHEET)
    ok("L01-the-list-stays", v.entries() == [f"{JOB}/{SHEET}", f"{JOB}/{DIARY}"], v.entries())


@local_case
def l02_an_attachment_that_was_edited_before_the_move() -> None:
    v = local_vault("l02before")
    with (v.root / WORK / SHEET).open("a", encoding="utf-8") as f:
        f.write(f"{SECRET},a new row\n")
    move(v, WORK, JOB)
    ids = PT.P.open_store(v.root).attachments()
    now = PT.P.content_id(v.root, f"{JOB}/{SHEET}")
    ok("L02-the-list-knows-its-content", now in ids.get(f"{JOB}/{SHEET}", []) and len(ids) == 1, ids)
    both(v, "L02-edited-before-the-move", SHEET, DIARY)


@local_case
def l02_an_attachment_that_was_edited_after_the_move() -> None:
    v = local_vault("l02after")
    move(v, WORK, JOB)
    with (v.root / JOB / SHEET).open("a", encoding="utf-8") as f:
        f.write(f"{SECRET},a new row\n")
    both(v, "L02-edited-after-the-move", SHEET, DIARY)


@local_case
def l03_two_moves_before_the_save() -> None:
    v = local_vault("l03")
    move(v, WORK, JOB)
    rc, rep = move(v, "02-Areas/Bank", "02-Areas/Money")
    ok("L03-the-second-move-names-it-too", rep.get("local", {}).get("not_rewritten") == [f"{JOB}/{SHEET}"], (rc, rep))
    both(v, "L03", SHEET, DIARY)


@local_case
def l04_a_listed_note_with_an_unclear_header() -> None:
    v = local_vault("l04")
    text = v.read(f"{WORK}/{DIARY}").decode().replace("privacy: local", "privacy: lokal")
    v.write(f"{WORK}/{DIARY}", text)
    v.save("lokal")
    move(v, WORK, JOB)
    both(v, "L04", DIARY)


def pulled_over(tag: str) -> Any:
    """W3: another device's ordinary note came over the local one with a pull, and the person typed into it."""
    v = local_vault(tag)
    other = PT.clone(v, "other")
    other.write(f"{WORK}/{DIARY}", PT.note("private", f"the other device, in {WORK}"))
    other.save("other")
    other.push()
    v.git("pull", "-q", "--no-rebase", "--no-edit")
    v.write(f"{WORK}/{DIARY}", v.read(f"{WORK}/{DIARY}") + f"{SECRET} typed later\n".encode())
    return v


@local_case
def l05_another_devices_note_over_the_local_one() -> None:
    v = pulled_over("l05")
    ok("L05-git-tracks-it-again", f"{WORK}/{DIARY}" in v.files(), v.files())
    same_refusal(v, "L05-W3", WORK, JOB, f"{WORK}/{DIARY}", "save the vault first")
    v.save("as the refusal asks")
    rc, rep = move(v, WORK, JOB)
    ok("L05-moves-after-the-save", rc == 0 and f"{JOB}/{DIARY}" in v.entries(), (rep, v.entries()))
    both(v, "L05-moved-after-a-save")


@local_case
def l05_the_same_and_the_move_comes_before_a_save() -> None:
    v = pulled_over("l05b")
    move(v, WORK, JOB)
    both(v, "L05-moved-before-a-save")


@local_case
def l06_a_tracked_note_marked_local_and_not_saved() -> None:
    v = local_vault("l06", listed=False)
    v.write(f"{WORK}/{DIARY}", PT.note("private", "first words"))
    v.write("02-Areas/log.md", PT.note("private", f"first words on {WORK}"))
    v.save("tracked")
    v.push()
    for name, rel, text in (
        ("W1", f"{WORK}/{DIARY}", f"{SECRET} in {WORK}"),
        ("W1-outside", "02-Areas/log.md", f"{SECRET} on {WORK}"),
        ("W2", f"{WORK}/{DIARY}", SECRET),
    ):
        old = v.read(rel)
        v.write(rel, PT.note("local", text))
        same_refusal(v, f"L06-{name}", WORK, JOB, rel, "save the vault first")
        v.write(rel, old)
    v.write(f"{WORK}/{DIARY}", PT.note("local", f"{SECRET} in {WORK}"))
    v.save("as the refusal asks")
    rc, rep = move(v, WORK, JOB, "--commit")
    ok("L06-commits-after-the-save", rc == 0 and len(rep.get("commits", [])) == 2, rep)
    ok("L06-no-commit-has-the-new-name", not v.ever(f"{JOB}/{DIARY}") and f"{JOB}/plan.md" in v.files(), v.files())
    both(v, "L06", f"{JOB}/{DIARY}")


@local_case
def l07_a_local_note_moved_by_itself() -> None:
    v = local_vault("l07")
    table = v.read(MAP)
    rc, rep = move(v, f"{WORK}/{DIARY}", f"{WORK}/lawsuit.md")
    ok("L07-listed-no-row", rc == 0 and v.read(MAP) == table and rep.get("local", {}).get("no_table_row"), rep)
    ok("L07-nothing-else-to-tell", list(rep.get("local", {})) == ["no_table_row"], rep)
    both(v, "L07-listed", DIARY, "lawsuit")
    v.write("02-Areas/fresh.md", PT.note("local", SECRET))
    rc, rep = move(v, "02-Areas/fresh.md", "02-Areas/divorce.md")
    ok("L07-new-no-row", rc == 0 and v.read(MAP) == table and rep.get("local", {}).get("no_table_row"), rep)
    both(v, "L07-new", "fresh.md", "divorce")
    move(v, f"{WORK}/plan.md", f"{WORK}/scheme.md")
    ok("L07-an-ordinary-note-gets-its-row", "scheme.md" in v.read(MAP).decode(), v.read(MAP))


@local_case
def l07_a_local_note_in_utf16() -> None:
    """SHW-T83: one that is on the list, and one that no save has seen yet."""
    v = local_vault("l07-wide", listed=False)
    text = PT.note("local", f"{SECRET}, written in {WORK}")
    notes = {"listed.md": PT.in_utf16(text)["le"], "fresh.md": PT.in_utf16(text)["be-no-mark"]}
    v.write(f"{WORK}/listed.md", notes["listed.md"])
    v.save("wide")
    v.write(f"{WORK}/fresh.md", notes["fresh.md"])
    rc, rep = move(v, WORK, JOB)
    same = all(v.read(f"{JOB}/{name}") == data for name, data in notes.items())
    ok("L07-utf16-moved-and-unchanged", rc == 0 and same and f"{JOB}/listed.md" in v.entries(), (rep, v.entries()))
    both(v, "L07-utf16", *notes)
    ok("L07-utf16-both-are-listed", {f"{JOB}/{name}" for name in notes} <= set(v.entries()), v.entries())


@local_case
def l08_a_folder_with_only_local_files() -> None:
    v = local_vault("l08")
    v.write("02-Areas/Clinic/visit.md", PT.note("local", SECRET))
    v.save("clinic")
    rc, rep = move(v, "02-Areas/Clinic", "02-Areas/Oncology")
    ok("L08-no-row", rc == 0 and rep.get("local", {}).get("no_table_row"), rep)
    both(v, "L08", "Clinic", "Oncology")


@local_case
def l09_ordinary_notes_that_name_the_local_one() -> None:
    v = local_vault("l09")
    v.write("02-Areas/outside.md", PT.note("private", f"[[plan]] and [[diary]], figures in {WORK}/{SHEET}"))
    v.save("links")
    for old, new in ((DIARY, "lawsuit.md"), (SHEET, "divorce.csv")):
        for flags in (("--dry-run",), ()):
            rc, rep = move(v, f"{WORK}/{old}", f"{WORK}/{new}", *flags)
            told = rep.get("local", {}).get("new_name_now_in")
            ok(f"L09-{new}-names-the-ordinary-note{len(flags)}", rc == 0 and told == ["02-Areas/outside.md"], rep)
    rc, rep = move(v, f"{WORK}/plan.md", f"{WORK}/scheme.md")
    ok("L09-an-ordinary-name-is-not-told", rc == 0 and "new_name_now_in" not in rep.get("local", {}), rep)


@local_case
@alone
def l10_a_write_that_fails() -> None:
    v = local_vault("l10")
    before, real, used = state(v), os.replace, []

    def held(a: Any, b: Any, *args: Any, **k: Any) -> None:
        if str(b).endswith(DIARY):
            used.append(Path(a))
            raise PermissionError(13, "another program holds the file", str(b))
        real(a, b, *args, **k)

    os.replace = held
    try:
        said = in_process(v)
    finally:
        os.replace = real
    ok("L10-undone-in-the-tools-form", "undone" in said and state(v) == before, (said, state(v)[3]))
    ok("L10-the-copy-lies-in-the-git-folder", used and used[0].parent == v.root / ".git", used)
    both(v, "L10", SHEET, DIARY)


@local_case
@alone
def l11_every_undone_move_leaves_the_list() -> None:
    v = local_vault("l11")
    own = v.root / ".git/info/exclude"
    own.write_bytes(b"my-own-line\n" + own.read_bytes())  # not write_text: on Windows it changes the line ends
    before, edited, during = state(v), [], []

    def edit(rel: str) -> None:
        during.append(set(v.entries()))
        if rel == f"{JOB}/{DIARY}" and not edited:
            edited.append((v.root / rel).read_bytes())
            (v.root / rel).write_bytes(edited[0] + b"typed while the tool ran\n")

    said = in_process(v, edit)
    both_places = {f"{d}/{n}" for d in (WORK, JOB) for n in (DIARY, SHEET)}
    ok("L11-a-stop-half-way-leaves-both-listed", during and all(d == both_places for d in during), during)
    v.write(f"{WORK}/{DIARY}", edited[0] if edited else b"")
    ok("L11-a-changed-file", "changed after it was read" in said and state(v) == before, said)
    for name, word, commit in (("a-rename", "mv", False), ("a-second-commit", "rewrite links", True)):
        real_git = vm.git

        def failing(r: Path, *a: str, check: bool = True, _w: str = word, _g: Callable = real_git) -> Any:
            if any(str(x).startswith(_w) for x in a):
                raise vm.Refused("simulated")
            return _g(r, *a, check=check)

        vm.git = failing
        try:
            said = in_process(v, commit=commit)
        finally:
            vm.git = real_git
        ok(f"L11-{name}-that-fails", "simulated" in said and state(v) == before, said)
    v.write(MAP, "not json")
    before = state(v)
    ok("L11-a-table-that-cannot-be-read", "undone" in in_process(v) and state(v) == before)


@local_case
@alone
def l11_a_list_with_windows_line_ends() -> None:
    """A list that an editor on Windows saved: an undone move gives the lines of the tool new ends and loses nothing."""
    v = local_vault("l11w")
    own = v.root / ".git/info/exclude"
    own.write_bytes(b"my-own-line\r\n" + own.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    before, listed, text = state(v), v.entries(), own.read_bytes()
    v.write(MAP, "not json")
    said = in_process(v)
    (v.root / MAP).unlink()
    ok("L11-windows-line-ends-every-entry-is-back", "undone" in said and v.entries() == listed and listed, said)
    mine = text[: text.index(b"# stratum: local files")]
    ok("L11-windows-line-ends-the-members-lines-are-as-they-were", own.read_bytes().startswith(mine), own.read_bytes())
    own.write_bytes(text)
    ok("L11-windows-line-ends-nothing-else-changed", state(v) == before)


@local_case
def l12_the_list_has_another_unicode_form() -> None:
    v = local_vault("l12")
    name = "caf\u00e9.csv"
    v.write(f"{WORK}/{name}", f"{SECRET},in {WORK}\n")
    v.tool("add", f"{WORK}/{name}")
    store = PT.P.open_store(v.root)
    was, now = f"{WORK}/{name}", unicodedata.normalize("NFD", f"{WORK}/{name}")
    store.paths = [now if p == was else p for p in store.paths]
    store.attachments()[now] = store.attachments().pop(was)
    store.save()
    data = v.read(was)
    rc, rep = move(v, WORK, JOB)
    ok("L12-recognised", rc == 0 and f"{JOB}/{name}" in v.entries() and now not in v.entries(), (rep, v.entries()))
    ok("L12-not-rewritten", v.read(f"{JOB}/{name}") == data)
    v.write(f"{JOB}/{name}", data + b"one more row\n")
    both(v, "L12", SHEET)


@local_case
def l13_no_list_and_no_git() -> None:
    v = local_vault("l13", listed=False)
    rc, rep = move(v, WORK, JOB)
    ok("L13-no-list", rc == 0 and "local" not in rep and f'"{JOB}"' in v.read(MAP).decode(), rep)
    plain = PT.TMP / "l13-plain"
    (plain / WORK).mkdir(parents=True)
    (plain / WORK / "a.md").write_text(PT.note("local", f"in {WORK}"), encoding="utf-8")
    rc, rep = cli(plain, "--lessons-ack", "none: test", WORK, JOB)
    text = (plain / JOB / "a.md").read_text(encoding="utf-8") if rc == 0 else ""
    ok("L13-no-git", "local" not in rep and f"in {JOB}" in text, rep)


OTHER_FORMS = (
    b'{"attachments": []}',
    b'{"seen": []}',
    b'{"waits": {"a": 1}}',
    b'{"gone": {"a": "x"}}',
    b'{"freed": []}',
)


@local_case
def l14_what_cannot_be_read_stops_the_move() -> None:
    v = local_vault("l14")
    states = v.root / ".git/stratum-local/state.json"
    good = states.read_bytes()
    for n, bad in enumerate((b"{not json", b"[1]", b"", *OTHER_FORMS)):
        states.write_bytes(bad)
        same_refusal(v, f"L14-state-{n}", WORK, JOB, "state.json", "privacy_local.py list", flags=())
    states.write_bytes(good)
    exclude = v.root / ".git/info/exclude"
    exclude.rename(exclude.with_name("aside"))
    exclude.mkdir()
    same_refusal(v, "L14-exclude", WORK, JOB, "info/exclude", "privacy_local.py list", flags=())
    exclude.rmdir()
    exclude.with_name("aside").rename(exclude)
    head = v.root / ".git/HEAD"
    ref = head.read_bytes()
    head.write_bytes(b"broken\n")
    files = sorted(str(p) for p in (v.root / "02-Areas").rglob("*"))
    for dry in ((), ("--dry-run",)):
        rc, rep = move(v, WORK, JOB, *dry)
        kept = files == sorted(str(p) for p in (v.root / "02-Areas").rglob("*"))
        ok(f"L14-git-fails{len(dry)}", rc == 2 and "git status" in rep.get("refused", "") and kept, (rc, rep))
    head.write_bytes(ref)
    ok("L14-and-moves-again", move(v, WORK, JOB)[0] == 0)


@local_case
def l15_a_local_lessons_note() -> None:
    v = local_vault("l15")
    v.write("02-Areas/fresh.md", PT.note("local", SECRET))
    for n, rel in enumerate((f"{WORK}/{DIARY}", "02-Areas/fresh.md", f"02-Areas/../{WORK}/{DIARY}")):
        flags = ("--commit", "--lessons-ack", rel)
        same_refusal(v, f"L15-{n}", "02-Areas/Bank", "02-Areas/Money", "--lessons-ack", flags=flags)
    rc, rep = move(v, "02-Areas/Bank", "02-Areas/Money", "--commit", "--lessons-ack", f"{WORK}/plan.md")
    ok("L15-an-ordinary-one-is-taken", rc == 0, rep)


@local_case
def l16_a_vault_inside_a_bigger_repository() -> None:
    v = local_vault("l16", listed=False)
    inner = v.root / "inner"
    for rel, text in (
        ("Work/a.txt", "in Work\n"),
        ("Work/b.md", "b\n"),
        ("Work/keys.csv", "see Work/a.txt\n"),
        ("Own/n.md", PT.note("local")),
    ):
        v.write(f"inner/{rel}", text)
    v.tool("add", "inner/Work/keys.csv")
    for old in ("Work", "Own"):
        rc, rep = cli(inner, "--lessons-ack", "none: test", old, "Else")
        held = (inner / old).is_dir() and not (inner / "Else").exists()
        ok(f"L16-{old}-refused", rc == 2 and "bigger repository" in rep.get("refused", "") and held, (rc, rep))
    (inner / "Work/keys.csv").unlink()
    rc, rep = cli(inner, "--lessons-ack", "none: test", "Work", "Else")
    ok("L16-an-ordinary-folder-moves", rc == 0, rep)


@local_case
def l17_a_linked_working_tree() -> None:
    v = local_vault("l17")
    tree = v.root.parent / "tree"
    v.git("worktree", "add", "-q", "-b", "side", tree)
    for name in (DIARY, SHEET):
        shutil.copy2(v.root / WORK / name, tree / WORK / name)
    rc, rep = cli(tree, "--lessons-ack", "none: test", WORK, JOB)
    want = {f"{d}/{n}" for d in (WORK, JOB) for n in (DIARY, SHEET)}
    ok("L17-both-places-are-listed", rc == 0 and set(v.entries()) == want, (rep, v.entries()))


@local_case
@alone
def l18_a_python_without_yaml() -> None:
    v = local_vault("l18")
    v.write("02-Areas/fresh.md", PT.note("[private, local]", SECRET))
    before, real = state(v), sys.modules.get("yaml")
    sys.modules["yaml"] = None
    try:
        vm.apply(vm.plan_move(v.root, "02-Areas/fresh.md", "02-Areas/x.md"), "none: test")
        said = "no refusal"
    except vm.Refused as e:
        said = str(e)
    finally:
        sys.modules["yaml"] = real
    ok("L18-refused-and-names-the-launcher", "vault-python" in said and state(v) == before, said)


def carried(v: Any) -> dict:
    """Everything the list and the state hold for the paths that a move of Work to Job carries."""
    store = PT.P.open_store(v.root)
    held = {}
    for path in (f"{d}/{n}" for d in (WORK, JOB) for n in (DIARY, SHEET)):
        lists = [path in store.paths, *(path in store.state[k] for k in ("marks", "leftover"))]
        held[path] = (lists, *(store.state[k].get(path) for k in ("attachments", "former")))
    return held


def undone_while(v: Any, second: Callable) -> str:
    """A move during which a second program runs, and which is then undone because a file changed."""
    done: list = []

    def hook(rel: str) -> None:
        if not done:
            done.append(second())
        with (v.root / rel).open("a", encoding="utf-8") as f:
            f.write("typed while the tool ran\n")

    return in_process(v, hook)


def unclear_vault(tag: str) -> Any:
    """A local vault whose listed note has lost the clear mark in its header."""
    v = local_vault(tag)
    v.write(f"{WORK}/{DIARY}", v.read(f"{WORK}/{DIARY}").decode().replace("privacy: local", "privacy: lokal"))
    v.save("lokal")
    return v


def entries_stay(v: Any, name: str, second: Callable) -> None:
    """The list and the state are as before when the second program ran during a move that was undone."""
    before = carried(v)
    said = undone_while(v, second)
    ok(f"{name}-the-entries-are-as-before", "undone" in said and carried(v) == before, (said, carried(v)))
    both(v, name, DIARY, SHEET)


@local_case
def l19_a_save_during_an_undone_move() -> None:
    v = unclear_vault("l19save")

    def save() -> None:
        v.write("auto.md", "auto\n")
        v.save("auto")

    entries_stay(v, "L19-a-save", save)


@local_case
def l19_a_session_start_during_an_undone_move() -> None:
    v = unclear_vault("l19start")
    entries_stay(v, "L19-a-session-start", lambda: PT.P.session_lines(v.root))


@local_case
def l19_an_entry_of_another_program_during_an_undone_move() -> None:
    v = local_vault("l19add")
    v.write("02-Areas/other.csv", f"{SECRET}, of another program\n")
    before = carried(v)
    said = undone_while(v, lambda: v.tool("add", "02-Areas/other.csv"))
    ids = PT.P.open_store(v.root).attachments().get("02-Areas/other.csv")
    ok("L19-an-entry-of-another-program-stays", "undone" in said and "02-Areas/other.csv" in v.entries() and ids, said)
    ok("L19-and-the-carried-ones-are-as-before", carried(v) == before, carried(v))
    both(v, "L19-add", "other.csv", DIARY, SHEET)


@local_case
@alone
def l20_other_programs_during_a_move_that_succeeds() -> None:
    """A session start before the rename finds no file at the new path, and one after it finds none at the old path. The
    list keeps both (SHW-T70). When something takes them off all the same, the move puts them back."""
    v = unclear_vault("l20")
    real, seen = vm._move_path, []

    def between_two_sessions(*args: Any) -> None:
        PT.P.session_lines(v.root)
        real(*args)
        PT.P.session_lines(v.root)
        seen.append(set(v.entries()))

    vm._move_path = between_two_sessions
    try:
        said = in_process(v)
    finally:
        vm._move_path = real
    kept = seen and {f"{WORK}/{DIARY}", f"{JOB}/{DIARY}"} <= seen[0]
    ok("L20-the-two-sessions-keep-both-paths", kept, seen)
    ok("L20-the-move-lists-the-new-paths", v.entries() == [f"{JOB}/{SHEET}", f"{JOB}/{DIARY}"], (said, v.entries()))
    both(v, "L20", DIARY, SHEET)


@local_case
def l20_a_session_start_while_a_linked_tree_moves() -> None:
    v = local_vault("l20tree")
    tree = v.root.parent / "tree"
    v.git("worktree", "add", "-q", "-b", "side", tree)
    shutil.copy2(v.root / WORK / DIARY, tree / WORK / DIARY)
    seen: list = []

    def session(_rel: str) -> None:
        PT.P.session_lines(v.root)
        seen.append(v.entries())

    vm.apply(vm.plan_move(tree, WORK, JOB), "none: test", session)
    ok("L20-the-main-tree-keeps-the-new-path", seen and f"{JOB}/{DIARY}" in seen[0], seen)
    ok("L20-a-linked-tree-lists-both", {f"{JOB}/{DIARY}", f"{WORK}/{DIARY}"} <= set(v.entries()), v.entries())


def taken_off(undone: bool) -> None:
    """An older version of the tool, or another program, takes all of them off the list during a move."""
    name = f"L20-taken-off-{'undone' if undone else 'moved'}"
    v = unclear_vault(name)
    before, left = carried(v), []

    def take_off(_rel: str = "") -> None:
        store = PT.P.open_store(v.root)
        for path in (f"{d}/{n}" for d in (WORK, JOB) for n in (DIARY, SHEET)):
            store.leave(path)
        store.save()
        left.append(v.entries())

    said = undone_while(v, take_off) if undone else in_process(v, take_off)
    ok(f"{name}-ran", left and not left[0] and ("undone" in said) == undone, (said, left))
    now, home = carried(v), WORK if undone else JOB
    ids = now[f"{home}/{SHEET}"][1]
    ok(f"{name}-is-listed-again", set(v.entries()) == {f"{home}/{DIARY}", f"{home}/{SHEET}"} and ids, now)
    ok(f"{name}-as-before", not undone or now == before, (before, now))
    both(v, name, DIARY, SHEET)


@local_case
def l20_taken_off_during_a_move() -> None:
    taken_off(False)


@local_case
def l20_taken_off_during_an_undone_move() -> None:
    taken_off(True)


def attempt(fn: Callable) -> list:
    """The results of one case. One that ends with an exception is a failure with its name."""
    OWN.results = results = []
    try:
        fn()
    except (
        *(OSError, ValueError, LookupError, TypeError, AttributeError, NameError, ImportError, RuntimeError),
        *(AssertionError, subprocess.SubprocessError, vm.Refused, PT.P.Refused),
    ) as e:
        ok(f"{fn.__name__}-ran-to-its-end", False, repr(e))
    finally:
        del OWN.results
    return results


def run_local_cases() -> None:
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    if PT.ABSENT:
        print(f"SKIP L01 to L20: this vault has no copy of the release's {', '.join(PT.ABSENT)}")
        shutil.rmtree(PT.TMP, ignore_errors=True)
        return
    try:
        PT.make_base()
        make_prepared()
        cases = [fn for fn in LOCAL_CASES if word in fn.__name__]
        beside = [fn for fn in cases if fn not in ALONE]
        with ThreadPoolExecutor(4) as pool:
            done = dict(zip(beside, pool.map(attempt, beside), strict=True))
        done |= {fn: attempt(fn) for fn in cases if fn in ALONE}
        R.extend(row for fn in cases for row in done[fn])
    finally:
        shutil.rmtree(PT.TMP, ignore_errors=True)


run_local_cases()

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"VAULT-MOVE-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
