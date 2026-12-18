#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""folder_check.py (S11 M29): a warning when a commit adds a new folder outside the vault's folder rules.

Warn-only: the exit code is always 0, so it never blocks a commit, and it judges only what the commit adds: folders
that exist already are never named, so it never asks for a move. Each warning line ends «keep it if the project needs
it; nothing needs to move». The rules, on the folders and names a commit adds on top of its parent's tree:
  TOP   a new top-level entry
  PROJ  a new folder directly under an existing 01-Projects/<p>/ that is not a project-template folder
        (notes, decisions, research, outputs; AI-Agent/templates/project-template/, made by new_project.py)
  NEWP  a new 01-Projects/<p>/ whose commit adds no project note (<p>/<p>.md or <p>/project.md)
  VN    a new file or folder name ending in -vN (a version suffix: git history keeps the versions)
  NAME  a new folder name with a character outside A-Z a-z 0-9 . _ -
AI-Agent/owner.md switches it: `folder_check` warn (the default when the line is absent) or off.

Usage: git -c core.quotePath=false diff --cached --name-only --diff-filter=A --no-renames \\
           | folder_check.py --staged [--root DIR]          the pre-commit form: warning lines, exit 0
       folder_check.py --range A..B [--root DIR]           the history form: a JSON count over the non-merge commits
The pre-commit pipes the added paths in, so the commit's own index is read; the tool's own git calls (the parent tree)
run without GIT_* variables.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import VAULT, force_utf8_stdio

TEMPLATE = {"notes", "decisions", "research", "outputs"}
SKIP = ("AI-Agent/scratch/", "stratum-data/", ".vault-release/blueprints/")
VN = re.compile(r"-v\d+(\.\d+)*$")
OK_NAME = re.compile(r"[A-Za-z0-9._-]+")
SWITCH = re.compile(r"^- folder_check\b[^:\n]*:\s*(\S+)", re.M)
WHY = {
    "TOP": "a new top-level entry",
    "PROJ": "a new project folder outside the template (notes, decisions, research, outputs)",
    "NEWP": "a new project with no project note (<p>/<p>.md or <p>/project.md)",
    "VN": "a version suffix -vN in the name (git history keeps versions)",
    "NAME": "a folder name outside A-Z a-z 0-9 . _ -",
}
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def setting(root: Path) -> str:
    """warn | off, from owner.md; warn when the file or the line is absent."""
    try:
        m = SWITCH.search((root / "AI-Agent" / "owner.md").read_text(encoding="utf-8"))
    except OSError:
        return "warn"
    return "off" if m and m.group(1).strip("`").lower() == "off" else "warn"


def git(root: Path, *a: str) -> str:
    """git in root with no GIT_* variable; stdout ('' when git fails, e.g. no HEAD yet)."""
    r = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        check=False,
    )
    return r.stdout if r.returncode == 0 else ""


def tree(root: Path, rev: str) -> tuple:
    """(every folder path, every top-level name) of a revision's tree."""
    dirs = set(git(root, "ls-tree", "-r", "-d", "--name-only", rev).splitlines())
    return dirs, set(git(root, "ls-tree", "--name-only", rev).splitlines())


def new_dirs(added: list, pdirs: set) -> set:
    """The folders the added paths create (absent from the parent tree)."""
    out = set()
    for f in added:
        parts = f.split("/")
        out.update(d for d in ("/".join(parts[:i]) for i in range(1, len(parts))) if d not in pdirs)
    return out


def dir_hits(d: str, added: list, pdirs: set) -> set:
    """The rules a new folder d breaks."""
    parts, hits = d.split("/"), set()
    name = parts[-1]
    if VN.search(name):
        hits.add(("VN", d))
    if not OK_NAME.fullmatch(name):
        hits.add(("NAME", d))
    if parts[0] == "01-Projects" and len(parts) == 3 and "/".join(parts[:2]) in pdirs and name not in TEMPLATE:
        hits.add(("PROJ", d))
    if parts[0] == "01-Projects" and len(parts) == 2 and not ({f"{d}/project.md", f"{d}/{name}.md"} & set(added)):
        hits.add(("NEWP", d))
    return hits


def check(added: list, pdirs: set, ptop: set) -> set:
    """{(rule, path)} for the paths a commit adds on top of a parent tree (pdirs, ptop)."""
    added = [f for f in added if f and not f.startswith(SKIP)]
    hits = {("TOP", f.split("/")[0]) for f in added if f.split("/")[0] not in ptop}
    hits |= {("VN", f) for f in added if VN.search(os.path.splitext(f.split("/")[-1])[0])}
    for d in new_dirs(added, pdirs):
        hits |= dir_hits(d, added, pdirs)
    return hits


def lines(hits: set) -> list:
    """One warning line per finding, sorted."""
    return [
        f"[folder-check] warn {rule}: {path}: {WHY[rule]}; keep it if the project needs it; nothing needs to move"
        for rule, path in sorted(hits)
    ]


def history(root: Path, rng: str) -> dict:
    """How many non-merge commits of rng the check would have warned on, by rule."""
    commits = git(root, "rev-list", "--no-merges", "--reverse", rng).split()
    by_rule, warned, examples = Counter(), 0, []
    for c in commits:
        parents = git(root, "rev-list", "--parents", "-n1", c).split()[1:]
        if not parents:
            continue
        added = git(root, "diff", "--name-only", "--diff-filter=A", "--no-renames", parents[0], c).splitlines()
        hits = check(added, *tree(root, parents[0])) if added else set()
        if hits:
            warned += 1
            by_rule.update({h[0] for h in hits})
            if len(examples) < 25:
                examples.append([c[:8], sorted(hits)[:4]])
    return {
        "range": rng,
        "commits": len(commits),
        "commits_warned": warned,
        "warn_share": round(warned / len(commits), 3) if commits else 0,
        "commits_by_rule": dict(by_rule),
        "examples": examples,
    }


def main(argv: list | None = None) -> int:
    """Entry point; the --staged form always exits 0 (warn-only)."""
    force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    root = Path(argv[argv.index("--root") + 1]) if "--root" in argv[:-1] else VAULT
    if argv[0] == "--range" and len(argv) > 1:
        print(json.dumps(history(root, argv[1]), ensure_ascii=False, indent=1))
        return 0
    if argv[0] != "--staged":
        print(f"folder_check: unknown option {argv[0]!r} (see --help)", file=sys.stderr)
        return 2
    try:
        # S14 S5: a root commit (a fresh install's first) creates every folder; there is no parent tree to judge
        if setting(root) == "off" or not git(root, "rev-parse", "--verify", "-q", "HEAD"):
            return 0
        for ln in lines(check(sys.stdin.read().splitlines(), *tree(root, "HEAD"))):
            print(ln)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print(f"[folder-check] skipped: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
