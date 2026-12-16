#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Add-only checker: a note may only gain lines inside its frontmatter, or one new frontmatter block at the top.

Stratum-Harness S0 (fault ADDONLY, ledger 10637; plan release/s0/s0-plan.md D2). The frozen phase-5 checker read
`+++ b/` lines of `git diff -U0`, so a name with a space (git adds a tab) or a quoted name lost its frontmatter and
every hunk counted as outside. This tool never parses diff headers: names come from `--numstat -z` and each file is
judged by comparing the two whole texts, so any name works. The text rule is a pure function (`check_text`) for the
S3 update step, which runs on vaults that may have no git.

Usage:
  add_only.py --repo <repo> --range <base>..<head> [--json]   every first-parent commit of the range
  add_only.py --old <file> --new <file>                        one text pair, no git
Exit 0 when every change is add-only, 1 on a breach, 2 on a usage or git error.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

FENCE = "---"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def fm_close(lines: list[str]) -> int | None:
    """Index of the closing --- of a frontmatter block that opens at line 0, or None."""
    if not lines or lines[0].strip() != FENCE:
        return None
    return next((i for i in range(1, len(lines)) if lines[i].strip() == FENCE), None)


def _insert_ok(j1: int, j2: int, close: int, had: bool) -> bool:
    """True when new lines j1..j2 sit inside the frontmatter (had) or inside the new top block (not had)."""
    return 0 < j1 and j2 <= close if had else j2 <= close + 1


def check_text(old: str, new: str) -> str:
    """'' when `new` is `old` plus lines inside its frontmatter (or one new block at the top); else the reason."""
    if old == new:
        return ""
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    close = fm_close(b)
    if close is None:
        return "no frontmatter block after the change"
    had = fm_close(a) is not None
    for op, i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op != "insert":
            return f"{op} at old line {i1 + 1}"
        if not _insert_ok(j1, j2, close, had):
            return f"lines {j1 + 1}-{j2} added outside the frontmatter"
    return ""


def _git(repo: Path, *args: str) -> str:
    """Stdout of a git command in `repo`; raises RuntimeError on a non-zero exit."""
    from _vaultlib import run_git  # noqa: PLC0415  (check_text must import on the standard library alone)

    r = run_git(repo, *args)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def _blob(repo: Path, rev: str, path: str) -> str:
    """Text of `path` at `rev` ('' when the path does not exist there); the path is taken literally."""
    from _vaultlib import run_git  # noqa: PLC0415  (check_text must import on the standard library alone)

    r = run_git(repo, "cat-file", "blob", f"{rev}:{path}")
    return r.stdout if r.returncode == 0 else ""


def _changes(repo: Path, parent: str, commit: str) -> list[tuple[str, str]]:
    """(added-count, path) of every file the commit changes against `parent`, from NUL-separated numstat."""
    rows = []
    for row in _git(repo, "diff", "--no-renames", "--numstat", "-z", parent, commit).split("\0"):
        if row.strip():
            plus, _minus, path = row.split("\t", 2)
            rows.append((plus, path))
    return rows


def check_commit(repo: Path, commit: str) -> tuple[int, list[dict]]:
    """(files changed, breaches) of one commit against its first parent (the empty tree for a root commit)."""
    from _vaultlib import run_git  # noqa: PLC0415  (check_text must import on the standard library alone)

    r = run_git(repo, "rev-parse", "--verify", "--quiet", f"{commit}^1")
    parent = r.stdout.strip() if r.returncode == 0 else EMPTY_TREE
    rows = _changes(repo, parent, commit)
    breaches = []
    for plus, path in rows:
        why = "binary file changed" if plus == "-" else check_text(_blob(repo, parent, path), _blob(repo, commit, path))
        if why:
            breaches.append({"commit": commit[:8], "path": path, "why": why})
    return len(rows), breaches


def check_range(repo: Path, rev_range: str) -> dict:
    """Every first-parent commit of `rev_range`, oldest first: commits, files, breaches, ok."""
    commits = _git(repo, "rev-list", "--first-parent", "--reverse", rev_range).split()
    files, breaches = 0, []
    for c in commits:
        n, bad = check_commit(repo, c)
        files += n
        breaches += bad
    return {"commits": len(commits), "files": files, "breaches": breaches, "ok": not breaches}


def main(argv: list[str]) -> int:
    """Parse the arguments, run one mode, print the verdict."""
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--repo", type=Path)
    p.add_argument("--range", dest="rev_range")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.add_argument("--old", type=Path)
    p.add_argument("--new", type=Path)
    a = p.parse_args(argv)
    if a.old and a.new:
        why = check_text(a.old.read_text(encoding="utf-8"), a.new.read_text(encoding="utf-8"))
        print(f"ADD-ONLY FAIL {why}" if why else "ADD-ONLY PASS")
        return 1 if why else 0
    if not (a.repo and a.rev_range):
        p.error("give --repo and --range, or --old and --new")
    try:
        res = check_range(a.repo, a.rev_range)
    except RuntimeError as e:
        print(f"ADD-ONLY ERROR {e}")
        return 2
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(
            f"ADD-ONLY {'PASS' if res['ok'] else 'FAIL'} commits={res['commits']} files={res['files']} "
            f"breaches={len(res['breaches'])}"
        )
        for b in res["breaches"]:
            print(f"BREACH {b['commit']} {b['path']}: {b['why']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
