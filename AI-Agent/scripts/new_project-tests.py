# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for new_project (S11 M29), through the real entry point on a temporary vault that holds the real project
template: the new project has the project note <name>.md and the four template folders; every note carries the note
contract keys (type, privacy, created, tags, id) with today's date, a fresh uuid7 and the area link, and the project
note and the folder notes carry the project's own name; staged in a repository, the result gives no folder_check
warning; an existing folder, a name with a space, a -vN suffix or a non-ASCII letter, and an area with no note are
refused; the member overlay's template is byte-equal to the owner's.
Usage: new_project-tests"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VAULT = HERE.parents[1]
TEMPLATE = VAULT / "AI-Agent/templates/project-template"
OVERLAY = VAULT / "AI-Agent/release-overlay/AI-Agent/templates/project-template"
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
UUID7 = re.compile(r"^id: [0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.M)
TODAY = datetime.date.today().isoformat()


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def run(root: Path, *a: str) -> tuple:
    r = subprocess.run(
        [sys.executable, str(HERE / "new_project.py"), *a, "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    )
    return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}


def git(root: Path, *a: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=True,
    ).stdout


root = Path(tempfile.mkdtemp(prefix="np-"))
shutil.copytree(TEMPLATE, root / "AI-Agent/templates/project-template")
(root / "02-Areas").mkdir()
(root / "02-Areas/Ops.md").write_text("# Ops\n", encoding="utf-8")
(root / "01-Projects/Existing").mkdir(parents=True)
(root / "01-Projects/Existing/Existing.md").write_text("# Existing\n", encoding="utf-8")
git(root, "init", "-q")
git(root, "add", "-A")
git(root, "commit", "-q", "-m", "base")

rc, out = run(root, "Vault-Rebuild", "--area", "Ops")
p = root / "01-Projects/Vault-Rebuild"
want = ["Vault-Rebuild.md", "decisions/about.md", "notes/about.md", "outputs/about.md", "research/about.md"]
got = sorted(f.relative_to(p).as_posix() for f in p.rglob("*") if f.is_file()) if p.is_dir() else []
ok("T1-project-note-and-four-template-folders", rc == 0 and got == want, (rc, out, got))
notes = {f: (p / f).read_text(encoding="utf-8") for f in got}
keys = ("type: ", "privacy: ", f"created: {TODAY}", "tags:", 'area: "[[Ops]]"')
ok(
    "T2-every-note-carries-the-contract-keys",
    notes and all(all(k in t for k in keys) and UUID7.search(t) for t in notes.values()),
    notes,
)
ids = {UUID7.search(t).group(0) for t in notes.values() if UUID7.search(t)}
ok("T3-five-distinct-fresh-ids", len(ids) == 5, ids)
pn = notes.get("Vault-Rebuild.md", "")
ok(
    "T4-own-name-written",
    pn.count("# Vault-Rebuild\n") == 1
    and "project-name" not in "".join(notes.values())
    and all('project: "[[Vault-Rebuild]]"' in t for f, t in notes.items() if f != "Vault-Rebuild.md")
    and f"- {TODAY} — project made from the template" in pn,
    pn[:400],
)
git(root, "add", "-A")
names = git(root, "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--diff-filter=A", "--no-renames")
r = subprocess.run(
    [sys.executable, str(HERE / "folder_check.py"), "--staged", "--root", str(root)],
    input=names,
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
ok("T5-result-passes-folder-check", r.returncode == 0 and r.stdout == "" and len(names.splitlines()) == 5, r.stdout)
rc, out = run(root, "Existing", "--area", "Ops")
ok("T6-refuses-an-existing-folder", rc == 2 and "already exists" in out.get("refused", ""), out)
bad = [run(root, n, "--area", "Ops") for n in ("New Project", "plan-v2", "Café")]
ok("T7-refuses-bad-names", all(rc == 2 and "kebab-case" in o.get("refused", "") for rc, o in bad), bad)
rc, out = run(root, "Other", "--area", "No-Such-Area")
ok(
    "T8-refuses-an-area-with-no-note",
    rc == 2 and "--area" in out.get("refused", "") and not (root / "01-Projects/Other").exists(),
    out,
)
if OVERLAY.is_dir():  # the owner's vault only: a member vault has no overlay, its template is the overlay copy
    same = sorted(f.relative_to(TEMPLATE).as_posix() for f in TEMPLATE.rglob("*") if f.is_file()) == sorted(
        f.relative_to(OVERLAY).as_posix() for f in OVERLAY.rglob("*") if f.is_file()
    ) and all(
        f.read_bytes() == (OVERLAY / f.relative_to(TEMPLATE)).read_bytes() for f in TEMPLATE.rglob("*") if f.is_file()
    )
    ok("T9-overlay-template-equals-the-owner-template", same, OVERLAY)

(root / "01-Projects/Team").mkdir(parents=True, exist_ok=True)
(root / "01-Projects/Team/.stratum-project").write_text("name: team\n", encoding="utf-8")
rc, out = run(root, "inner", "--area", "Ops", "--parent", "01-Projects/Team/sub")
ok("S16-refuses-a-folder-inside-a-project-repository", rc == 2 and "project repository" in out.get("refused", ""), out)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"NEW-PROJECT-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
