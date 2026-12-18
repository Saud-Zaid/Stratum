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

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"ARCHIVE-CANDIDATES-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
