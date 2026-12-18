# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for folder_check (S11 M29), through the real entry point fed the real staged names of a temporary
repository (every git call runs without GIT_*): the five planted cases give the 7 warnings and exit 0, each line ending
«keep it if the project needs it; nothing needs to move»; a clean commit (a file in an existing folder, a template
folder in a project) gives none; a folder that exists already is never named; a project note clears NEWP; the store
and the scratch folder are skipped; owner.md `folder_check: off` silences it and `warn` keeps it; the history form
counts the warned commits; --help names the default.
Usage: folder_check-tests"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
KEEP = "keep it if the project needs it; nothing needs to move"


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def git(root: Path, *a: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=True,
    ).stdout


def write(root: Path, files: dict) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


BASE = {
    "01-Projects/Stratum-Harness/Stratum-Harness.md": "# SH\n",
    "01-Projects/Stratum-Harness/release/s11/plan.md": "# plan\n",
    "01-Projects/Old Folder/old.md": "# old\n",
    "AI-Agent/handoff.md": "# h\n",
}


def repo(files: dict | None = None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="fc-"))
    git(root, "init", "-q")
    write(root, BASE if files is None else files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def staged(root: Path, files: dict, owner: str | None = None) -> tuple:
    write(root, files)
    if owner is not None:
        write(root, {"AI-Agent/owner.md": owner})
    git(root, "add", "-A")
    names = git(
        root, "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--diff-filter=A", "--no-renames"
    )
    r = subprocess.run(
        [sys.executable, str(HERE / "folder_check.py"), "--staged", "--root", str(root)],
        input=names,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    )
    return r.returncode, r.stdout.splitlines()


PLANTED = {
    "01-Projects/New Project/n.md": "x\n",
    "01-Projects/Stratum-Harness/misc-stuff/a.md": "x\n",
    "01-Projects/Stratum-Harness/notes-v2/a.md": "x\n",
    "Downloads-tmp/page.html": "x\n",
    "01-Projects/Stratum-Harness/release/s11/plan-v3.md": "x\n",
}
rc, out = staged(repo(), PLANTED)
rules = sorted(ln.split(" warn ", 1)[1].split(":", 1)[0] for ln in out)
ok(
    "T1-five-planted-cases-give-seven-warnings",
    rc == 0 and len(out) == 7 and rules == ["NAME", "NEWP", "PROJ", "PROJ", "TOP", "VN", "VN"],
    (rc, out),
)
ok("T2-every-line-says-nothing-needs-to-move", out and all(ln.endswith(KEEP) for ln in out), out)
rc, out = staged(
    repo(),
    {
        "01-Projects/Stratum-Harness/release/s11/next.md": "x\n",
        "01-Projects/Stratum-Harness/notes/n.md": "x\n",
        "01-Projects/Old Folder/new.md": "x\n",
    },
)
ok("T3-clean-commit-and-existing-folders-give-none", rc == 0 and out == [], out)
rc, out = staged(repo(), {"01-Projects/Alpha/Alpha.md": "x\n", "01-Projects/Beta/project.md": "x\n"})
ok("T4-a-project-note-clears-newp", rc == 0 and out == [], out)
rc, out = staged(repo(), {"stratum-data/downloads/x.html": "x\n", "AI-Agent/scratch/run-v2/x": "x\n"})
ok("T5-store-and-scratch-are-skipped", rc == 0 and out == [], out)
rc, out = staged(repo(), PLANTED, owner="# Owner\n\n- folder_check (warn or off): off\n")
ok("T6-owner-switch-off-silences", rc == 0 and out == [], out)
rc, out = staged(repo(), PLANTED, owner="# Owner\n\n- folder_check: warn\n")
ok("T7-owner-switch-warn-warns", rc == 0 and len(out) == 7, out)
fresh = Path(tempfile.mkdtemp(prefix="fc-root-"))
git(fresh, "init", "-q")
rc, out = staged(fresh, BASE | PLANTED)
ok("T7b-a-root-commit-has-no-parent-to-judge-and-gives-none", rc == 0 and out == [], out)

h = repo()
pre = git(h, "rev-parse", "HEAD").strip()
for i, files in enumerate(
    ({"01-Projects/Stratum-Harness/misc/a.md": "x\n"}, {"AI-Agent/b.md": "x\n"}, {"cm9-v2.html": "x\n"})
):
    write(h, files)
    git(h, "add", "-A")
    git(h, "commit", "-q", "-m", f"c{i}")
r = subprocess.run(
    [sys.executable, str(HERE / "folder_check.py"), "--range", f"{pre}..HEAD", "--root", str(h)],
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
rep = json.loads(r.stdout) if r.returncode == 0 else {}
ok(
    "T8-history-form-counts-warned-commits",
    rep.get("commits") == 3
    and rep.get("commits_warned") == 2
    and rep.get("commits_by_rule") == {"PROJ": 1, "TOP": 1, "VN": 1},
    rep,
)
r = subprocess.run(
    [sys.executable, str(HERE / "folder_check.py"), "--help"],
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
ok("T9-help-names-the-default", r.returncode == 0 and "warn (the default" in r.stdout, r.stdout[:200])

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"FOLDER-CHECK-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
