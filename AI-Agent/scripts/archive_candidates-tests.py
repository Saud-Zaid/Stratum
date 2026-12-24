# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for archive_candidates (S13 M27) on a temporary vault, through the real entry point: done, complete,
killed and deprecated projects are candidates (status alone, D1), an on-hold project is not even when idle, a project
with no status or no project note or an unknown status is reported; the project note is <P>/<P>.md, then project.md,
then README.md; the lessons check names the Lessons-Log and trap files that name the folder, with a bounded match
(AD1 is not named by a file that names only AD12); the text form ends with the summary line; --json, a bad --today
(exit 2) and --help. Nothing in the tree changes. Every git call runs without GIT_*.
Usage: archive_candidates-tests"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def note(status: str | None) -> str:
    return "---\ntags:\n  - p\n" + (f"status: {status}\n" if status else "") + "---\n# x\n"


FILES = {
    "01-Projects/Alpha/Alpha.md": note("done"),
    "01-Projects/Beta/project.md": note("active"),
    "01-Projects/Gamma/README.md": note("complete"),
    "01-Projects/Delta/Delta.md": note(None),
    "01-Projects/Eps/notes/a.md": "# a\n",
    "01-Projects/Zeta/Zeta.md": note("parked-forever"),
    "01-Projects/Eta/Eta.md": note("on-hold"),
    "01-Projects/AD1/AD1.md": note("killed"),
    "01-Projects/Kappa/Kappa.md": note("'deprecated'"),
    "01-Projects/loose-plan.md": note("done"),
    "03-Resources/Lessons-Log/LS01.md": "# lesson\nFrom 01-Projects/Alpha: keep one source.\n",
    "AI-Agent/traps/TR-01.md": "# trap\nSeen in Alpha and in AD12, never elsewhere.\n",
}


def vault(use_git: bool) -> Path:
    root = Path(tempfile.mkdtemp(prefix="ac-"))
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    if use_git:
        for a in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base", "--date", "2026-01-01T00:00:00"]):
            subprocess.run(
                ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                capture_output=True,
                env=ENV,
                check=True,
            )
    return root


def run(root: Path, *a: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HERE / "archive_candidates.py"), "--root", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    )


root = vault(True)
before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if ".git" not in p.parts)
r = run(root, "--json", "--today", "2026-12-17")
rep = json.loads(r.stdout) if r.returncode == 0 else {}
by = {x["project"]: x for x in rep.get("rows", [])}
cands = sorted(k for k, v in by.items() if v["verdict"] == "candidate")
ok("T1-status-alone-gives-the-candidates", cands == ["AD1", "Alpha", "Gamma", "Kappa"], cands)
ok("T2-on-hold-is-not-a-candidate-even-idle", by.get("Eta", {}).get("verdict") == "not", by.get("Eta"))
ok("T3-idle-days-are-read-only", by.get("Eta", {}).get("idle_days", 0) > 300, by.get("Eta"))
ok(
    "T4-reported-reasons",
    by.get("Delta", {}).get("verdict") == "reported: no status"
    and by.get("Eps", {}).get("verdict") == "reported: no project note"
    and by.get("Zeta", {}).get("verdict") == "reported: unmapped status parked-forever",
    [by.get(k) for k in ("Delta", "Eps", "Zeta")],
)
ok(
    "T5-project-note-order",
    by.get("Beta", {}).get("note") == "project.md" and by.get("Gamma", {}).get("note") == "README.md",
    [by.get("Beta"), by.get("Gamma")],
)
ok(
    "T6-lessons-named-with-a-bounded-match",
    by.get("Alpha", {}).get("lessons") == ["03-Resources/Lessons-Log/LS01.md", "AI-Agent/traps/TR-01.md"]
    and by.get("AD1", {}).get("lessons") == [],
    [by.get("Alpha"), by.get("AD1")],
)
ok(
    "T7-summary-and-loose-notes-apart",
    rep.get("projects") == 9 and rep.get("summary") == {"candidate": 4, "not": 2, "reported": 3},
    rep.get("summary"),
)
r = run(root)
out = r.stdout.splitlines()
ok(
    "T8-text-form",
    r.returncode == 0
    and out[-1].startswith("SUMMARY projects=9 candidate=4 reported=3 not=2")
    and any(ln.startswith("candidate\tAD1\t") and ln.endswith("lessons: none yet") for ln in out),
    out,
)
after = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if ".git" not in p.parts)
ok("T9-read-only", before == after, (len(before), len(after)))
r = run(vault(False), "--json")
rep = json.loads(r.stdout) if r.returncode == 0 else {}
ok("T10-no-git-still-reports", rep.get("summary", {}).get("candidate") == 4, rep.get("summary"))
r = run(root, "--today", "17-12-2026")
ok("T11-bad-today-exits-2", r.returncode == 2, (r.returncode, r.stderr[-200:]))
r = run(root, "--help")
ok("T12-help", r.returncode == 0 and "status alone" in r.stdout, r.stdout[:200])

root = vault(False)
(root / "01-Projects/Team").mkdir(parents=True, exist_ok=True)
(root / "01-Projects/Team/.stratum-project").write_text("name: team\n", encoding="utf-8")
(root / "01-Projects/Team/Team.md").write_text("---\nstatus: done\n---\n", encoding="utf-8")
r = run(root, "--json", "--today", "2026-12-17")
row = {x["project"]: x for x in (json.loads(r.stdout) if r.returncode == 0 else {}).get("rows", [])}.get("Team", {})
ok("S16-project-repository-verdict", row.get("verdict") == "project repository: not archived by the vault", row)

sys.path.insert(0, str(HERE))
import datetime as dt  # noqa: E402

import state as S  # noqa: E402

DAY = "2026-12-22"


def hub(status: str, log: str, extra: str = "") -> str:
    return f"---\ntags:\n  - p\n{extra}status: {status}\n---\n# x\n\n## {S.LOG[0]}\n\n{log}\n"


OLD = "- 2026-01-05 - x"
STALE_FILES = {
    "01-Projects/day21.md": hub("active", "- 2026-12-01 - x"),
    "01-Projects/day22.md": hub("active", "- 2026-11-30 - x"),
    "01-Projects/undated.md": hub("active", "- no date"),
    "01-Projects/dated-heading.md": hub("active", "### 2026-12-22\n\n- an undated bullet"),
    "01-Projects/planned.md": hub("planned", OLD),
    "01-Projects/done.md": hub("done", OLD),
    "01-Projects/nostatus.md": "---\ntags:\n  - p\n---\n# x\n",
    "01-Projects/README.md": hub("active", OLD),
    "01-Projects/Old/Old.md": hub("active", OLD),
    "01-Projects/OnlyProject/project.md": hub("active", OLD),
    "01-Projects/Team/.stratum-project": "name: team\n",
    "01-Projects/Team/Team.md": hub("active", OLD),
    "03-Resources/Lessons-Log/LS01.md": "# lesson\nFrom done: keep it.\n",
    "02-Areas/area.md": hub("active", OLD, "type: area\n"),
}


def stale_vault(dangling: tuple = ()) -> Path:
    root = Path(tempfile.mkdtemp(prefix="ac-stale-"))
    for rel, text in STALE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    for rel in dangling:
        (root / rel).symlink_to(root / "nowhere.md")
    return root


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def report_of(root: Path, *a: str) -> dict:
    r = run(root, "--json", "--today", DAY, *a)
    return json.loads(r.stdout) if r.returncode == 0 else {}


root = stale_vault()
before = snapshot(root)
rep = report_of(root)
stale = {x["note"]: x for x in rep.get("stale", [])}
day = dt.date.fromisoformat(DAY)
expected = sorted(
    p.relative_to(root).as_posix()
    for p, nxt, log in S.active_streams(root)
    if p.relative_to(root).as_posix().startswith("01-Projects/")
    and "(stale" in S.active_rows(p.name, nxt, log, day)[0]
)
ok("T13-stale-list-follows-state-by-call", [x["note"] for x in rep.get("stale", [])] == expected, (stale, expected))
ok(
    "T14-boundary-and-filters-match-state",
    sorted(stale)
    == [
        "01-Projects/Old/Old.md",
        "01-Projects/dated-heading.md",
        "01-Projects/day22.md",
        "01-Projects/undated.md",
    ]
    and rep.get("stale_days") == 21
    and stale["01-Projects/day22.md"] == {
        "note": "01-Projects/day22.md", "kind": "file", "last_log": "2026-11-30", "log_idle_days": 22
    }
    and stale["01-Projects/undated.md"]["last_log"] is None
    and stale["01-Projects/Old/Old.md"]["kind"] == "folder",
    stale,
)
files = {x["project"]: x for x in rep.get("files", [])}
lines = run(root, "--files", "--today", DAY).stdout.splitlines()
ok(
    "T15-single-files-read",
    files.get("done", {}).get("verdict") == "candidate"
    and files["done"]["lessons"] == ["03-Resources/Lessons-Log/LS01.md"]
    and files.get("nostatus", {}).get("verdict") == "reported: no status"
    and "README" not in files
    and any(ln.startswith("file-candidate\tdone\t") and ln.endswith("lessons: 1 file(s)") for ln in lines)
    and "file-reported\tnostatus\tno status" in lines
    and lines[-1] == "FILES notes=7 candidate=1 reported=1 not=5",
    (files, lines),
)
folders = {x["project"]: x for x in rep.get("rows", [])}
plain = run(root, "--today", DAY).stdout.splitlines()
lines = run(root, "--stale", "--today", DAY).stdout.splitlines()
ok(
    "T16-staleness-never-a-trigger",
    files["day22"]["verdict"] == "not"
    and folders["Old"]["verdict"] == "not"
    and lines[: len(plain)] == plain
    and sum(ln.startswith("stale\t") for ln in lines) == 4
    and "stale\t01-Projects/day22.md\tlast log 2026-11-30\tlast commit None" in lines
    and lines[-1].startswith("STALE notes=4 files=3 folders=1 stale_days=21 "),
    lines,
)
ok("T17-new-flags-read-only", snapshot(root) == before, len(before))
r = run(root, "--nope")
ok("T18-unknown-flag-exits-2", r.returncode == 2, (r.returncode, r.stderr[-200:]))
root = stale_vault(("01-Projects/dangling.md", "02-Areas/dangling.md"))
codes = [run(root, *a).returncode for a in ((), ("--files",), ("--stale",), ("--json",))]
ok("T19-dangling-link-exits-0", codes == [0, 0, 0, 0], codes)


F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"ARCHIVE-CANDIDATES-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
