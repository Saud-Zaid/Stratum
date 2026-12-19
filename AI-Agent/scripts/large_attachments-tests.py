# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for large_attachments (S13 M27). A temporary repository whose pre-commit hook holds the very line of the
release overlay's pre-commit: a commit that adds a 6 MB pdf prints one warning and passes; a 6 MB file under
Attachments/ warns; a 6 MB data file and a 4 MB image do not; a file that is changed, not added, does not; owner.md
`large_attachments: off` silences it and `warn` keeps it; --help names the switch and the default. Every git call runs
without GIT_*.
Usage: large_attachments-tests"""

import os
import shlex
import subprocess
import sys
import atexit
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OVERLAY_HOOK = HERE.parent / "release-overlay" / ".githooks" / "pre-commit"
if not OVERLAY_HOOK.is_file():  # a release tree (S14 F0): the overlay is applied at build time; the hook is at the root
    OVERLAY_HOOK = HERE.parents[1] / ".githooks" / "pre-commit"
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
MB = 1024 * 1024


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def git(root: Path, *a: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=check,
    )


def hook_line() -> str:
    lines = [ln for ln in OVERLAY_HOOK.read_text(encoding="utf-8").splitlines() if "large_attachments.py" in ln]
    lines = [ln for ln in lines if not ln.startswith("#")]
    assert len(lines) == 1, lines
    script = shlex.quote(str(HERE / "large_attachments.py"))
    return lines[0].replace(" AI-Agent/scripts/large_attachments.py", " " + script)


_ROOTS: list[Path] = []


def _cleanup() -> None:
    import shutil
    for r in _ROOTS:
        shutil.rmtree(r, ignore_errors=True)


atexit.register(_cleanup)


def repo(owner: str | None = None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="la-"))
    _ROOTS.append(root)
    git(root, "init", "-q")
    (root / "note.md").write_text("# n\n", encoding="utf-8")
    (root / "AI-Agent").mkdir()
    (root / "AI-Agent" / "owner.md").write_text(owner or "# Owner\n\n- name: x\n", encoding="utf-8")
    (root / "big.pdf").write_bytes(b"0" * (1 * MB))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base", "--no-verify")
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.write_text(
        '#!/bin/sh\ncd "$(git rev-parse --show-toplevel)" || exit 1\nVAULT="$PWD"; export VAULT\n'
        + f'PY="{sys.executable}"\n'
        + hook_line()
        + "\nexit 0\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    return root


def commit(root: Path, files: dict) -> tuple:
    for rel, size in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"1" * size)
    git(root, "add", "-A")
    head = git(root, "rev-parse", "HEAD").stdout.strip()
    r = git(root, "commit", "-q", "-m", "add", check=False)
    moved = git(root, "rev-parse", "HEAD").stdout.strip() != head
    warns = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.startswith("[large-attachments] warn")]
    return r.returncode, moved, warns


rc, moved, warns = commit(repo(), {"Attachments/book.pdf": 6 * MB})
ok("T1-6mb-pdf-warns-and-the-commit-passes", rc == 0 and moved and len(warns) == 1 and "book.pdf" in warns[0], warns)
ok("T2-the-line-says-the-commit-goes-on", warns and warns[0].endswith("the commit goes on"), warns)
rc, moved, warns = commit(repo(), {"Attachments/raw.bin": 6 * MB, "media/clip.mp4": 7 * MB})
ok("T3-attachments-folder-and-video-warn", rc == 0 and moved and len(warns) == 2, warns)
rc, moved, warns = commit(repo(), {"data/store.sqlite3": 6 * MB, "runs/events.jsonl": 6 * MB, "img/a.png": 4 * MB})
ok("T4-data-files-and-a-small-image-do-not-warn", rc == 0 and moved and warns == [], warns)
rc, moved, warns = commit(repo(), {"big.pdf": 6 * MB})
ok("T5-a-changed-file-is-not-judged", rc == 0 and moved and warns == [], warns)
rc, moved, warns = commit(repo("# Owner\n\n- large_attachments: off\n"), {"Attachments/book.pdf": 6 * MB})
ok("T6-owner-switch-off-silences", rc == 0 and moved and warns == [], warns)
rc, moved, warns = commit(repo("# Owner\n\n- large_attachments (warn or off): warn\n"), {"a.pdf": 6 * MB})
ok("T7-owner-switch-warn-warns", rc == 0 and moved and len(warns) == 1, warns)
r = subprocess.run(
    [sys.executable, str(HERE / "large_attachments.py"), "--help"],
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
ok(
    "T8-help-names-the-switch-and-default",
    r.returncode == 0 and "large_attachments: off" in r.stdout and "no line at all, keeps it on" in r.stdout,
    r.stdout[:200],
)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"LARGE-ATTACHMENTS-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
