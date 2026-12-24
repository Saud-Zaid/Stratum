# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for progress_check (S10 M38, RL-0011), through the real entry point fed the real staged diff of a
temporary repository (every git call runs without GIT_*, so a hook's GIT_DIR or GIT_INDEX_FILE never leaks into it):
a project change with no dated line warns and names the project; a dated line under the progress-log heading clears
it; a dated line under another heading does not (negative control); two projects, one logged, name only the other; a
path with spaces and a non-ASCII letter is read; a deleted note counts as a change; a body line «++ x» is not taken
for a path; owner.md `progress_check: off` silences it; a change outside 01-Projects/<p>/ is ignored; exit is always 0.
Usage: progress_check-tests"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import progress_check as P  # noqa: E402

R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
LOG = P.HEADINGS[0]


def ok(name: str, cond: object, got: object = "") -> None:
    """Record one test result."""
    R.append((name, bool(cond), got))


def git(root: Path, *a: str) -> subprocess.CompletedProcess:
    """Run git in root with no GIT_* variable and no hooks."""
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        check=True,
    )


def note(title: str, extra: str = "") -> str:
    """A project note with a progress-log section; extra lines go at its end."""
    return f"# {title}\n\n## Plan\n\nwork\n\n## {LOG}\n\n- 2026-12-01 — start\n{extra}\n## After\n\ntext\n"


def repo(files: dict) -> Path:
    """A temporary repository holding files, committed once."""
    root = Path(tempfile.mkdtemp(prefix="pc-"))
    git(root, "init", "-q")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def check(root: Path, writes: dict, owner: str | None = None, **extra: str) -> tuple:
    """Stage writes (and an owner.md), pipe the staged diff into the tool: (exit code, stdout).

    extra: more environment."""
    for rel, text in writes.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    if owner is not None:
        (root / "AI-Agent").mkdir(exist_ok=True)
        (root / "AI-Agent" / "owner.md").write_text(owner, encoding="utf-8")
    git(root, "add", "-A")
    diff = git(root, "-c", "core.quotePath=false", "diff", "--cached", "-U0", "--no-color", "--", "01-Projects/").stdout
    r = subprocess.run(
        [sys.executable, str(HERE / "progress_check.py"), "--root", str(root)],
        input=diff,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV | extra,
        check=False,
    )
    return r.returncode, r.stdout


BASE = {
    "01-Projects/Alpha/Alpha.md": note("Alpha"),
    "01-Projects/Beta/Beta.md": note("Beta"),
    "01-Projects/Beta/sub/part.md": "# Part\n\nx\n",
    "00-Inbox/n.md": "# n\n",
}

rc, out = check(repo(BASE), {"01-Projects/Alpha/Alpha.md": note("Alpha").replace("work", "more work")})
ok("T1-change-without-log-line-warns", rc == 0 and "1 project(s)" in out and "Alpha" in out, (rc, out))
rc, out = check(repo(BASE), {"01-Projects/Alpha/Alpha.md": note("Alpha", "- 2026-12-16 — step done\n")})
ok("T2-dated-line-under-log-heading-clears", rc == 0 and out == "", (rc, out))
moved = note("Alpha").replace("## Plan\n\nwork\n", "## Plan\n\nwork\n- 2026-12-16 — not in the log\n")
rc, out = check(repo(BASE), {"01-Projects/Alpha/Alpha.md": moved})
ok("T3-dated-line-under-another-heading-warns", rc == 0 and "Alpha" in out, (rc, out))
rc, out = check(
    repo(BASE),
    {
        "01-Projects/Alpha/Alpha.md": note("Alpha", "- 2026-12-16 — done\n"),
        "01-Projects/Beta/sub/part.md": "# Part\n\ny\n",
    },
)
ok("T4-two-projects-one-logged-names-the-other", rc == 0 and "Beta" in out and "Alpha" not in out, (rc, out))
odd = "01-Projects/Gamma Café/Gamma Café.md"
rc, out = check(
    repo(BASE | {odd: note("Gamma")}),
    {odd: note("Gamma", "- 2026-12-16 — done\n"), "01-Projects/Alpha/x y é.md": "new\n"},
)
ok("T5-space-and-non-ascii-paths-read", rc == 0 and "Alpha" in out and "Gamma" not in out, (rc, out))
root = repo(BASE)
git(root, "rm", "-q", "01-Projects/Beta/sub/part.md")
rc, out = check(root, {})
ok("T6-deleted-note-counts-as-change", rc == 0 and "Beta" in out, (rc, out))
rc, out = check(
    repo(BASE), {"01-Projects/Alpha/Alpha.md": note("Alpha", "- 2026-12-16 — done\n++ b/01-Projects/Zeta/z.md\n")}
)
ok("T7-body-line-is-not-a-path", rc == 0 and out == "", (rc, out))
rc, out = check(
    repo(BASE), {"01-Projects/Alpha/Alpha.md": "changed\n"}, owner="# Owner\n\n- progress_check (warn or off): off\n"
)
ok("T8-owner-switch-off-silences", rc == 0 and out == "", (rc, out))
rc, out = check(
    repo(BASE), {"01-Projects/Alpha/Alpha.md": "changed\n"}, owner="# Owner\n\n- progress_check (warn or off): warn\n"
)
ok("T9-owner-switch-warn-warns", rc == 0 and "Alpha" in out, (rc, out))
rc, out = check(repo(BASE), {"00-Inbox/n.md": "# n\nmore\n", "01-Projects/top.md": "x\n"})
ok("T10-outside-a-project-folder-ignored", rc == 0 and out == "", (rc, out))
rc, out = check(
    repo(BASE | {odd: note("Gamma")}),
    {odd: note("Gamma", "- 2026-12-16 — done\n"), "01-Projects/Beta/sub/part.md": "# Part\n\ny\n"},
    PYTHONIOENCODING="cp1252",
    PYTHONUTF8="0",
)
ok("T11-the-diff-is-read-as-utf-8-in-a-cp1252-console", rc == 0 and "Beta" in out and "Gamma" not in out, (rc, out))

F, Pn = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"PROGRESS-CHECK-TESTS {Pn}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
