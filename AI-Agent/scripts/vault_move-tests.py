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
Usage: vault_move-tests"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_move as vm

R = []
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
    R.append((name, bool(cond), got))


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
    root = Path(tempfile.mkdtemp(prefix="vm-"))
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


def cli(root: Path, *a: str) -> tuple:
    r = subprocess.run(
        [sys.executable, str(HERE / "vault_move.py"), "--tree", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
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
    rc == 2 and "project repository team" in rep.get("refused", "") and not (root / "team/Proj").exists()
    and git(root, "status", "--porcelain") == before,
    rep,
)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"VAULT-MOVE-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
