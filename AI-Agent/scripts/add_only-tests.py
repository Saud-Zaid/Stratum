#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests of add_only.py on a fixture repository with one commit per case, and of its pure text rule (no git).

The cases are the ADDONLY fault of phase 5 (ledger 10637): names with a space or a quote, which git's diff headers
mangle, must be judged like any other name. ADD_ONLY_UNDER_TEST=<script> runs the suite against another checker (the
red run against a shim of the frozen phase-5 loop).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from _vaultlib import run_git, scrub_git_env

HERE = Path(__file__).resolve().parent
TOOL = Path(os.environ.get("ADD_ONLY_UNDER_TEST") or HERE / "add_only.py")
IDENT = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")
R: list[tuple[str, bool, str]] = []

scrub_git_env()  # a pre-commit run of this suite must not point the fixture repository at the vault's index
TMP = Path(tempfile.mkdtemp(prefix="add-only-tests-"))

FM = "---\ntitle: x\n---\nbody line\n"
FM_PLUS = "---\ntitle: x\ntype: note\n---\nbody line\n"
# (case, file name, text before, text after, expected breach)
CASES = [
    ("T1-spaced-name-frontmatter-line", "Deluge Cheatsheet.md", FM, FM_PLUS, False),
    ("T2-line-after-closing-fence", "a.md", FM, "---\ntitle: x\n---\nnew line\nbody line\n", True),
    ("T3-line-lost", "b.md", "---\ntitle: x\n---\nl1\nl2\n", "---\ntitle: x\n---\nl1\n", True),
    ("T4-spaced-name-new-block-at-top", "new block.md", "body only\n", "---\ntype: note\n---\nbody only\n", False),
    # Windows forbids '"' in file names; «» also makes git quote the path, the case T5 covers.
    ("T5-quoted-name-frontmatter-line", 'say "hi".md' if os.name != "nt" else "say «hi».md", FM, FM_PLUS, False),
    ("T6-bracket-name-literal-path", "[x].md", FM, FM_PLUS, False),
]


def ok(name: str, cond: bool, got: str) -> None:
    """Record one test result."""
    R.append((name, cond, got))


def git(d: Path, *args: str) -> str:
    """Stdout of a git command in the fixture repository (identity and hooks pinned)."""
    return run_git(d, *IDENT, *args, check=True).stdout


def fixture() -> tuple[Path, str, dict]:
    """A repository holding every case's 'before' text, then one commit per case; (repo, base, case -> commit)."""
    d = TMP / "repo"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    for _, name, before, _, _ in CASES:
        (d / name).write_text(before, encoding="utf-8")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "base")
    base = git(d, "rev-parse", "HEAD").strip()
    commits = {}
    for case, name, _, after, _ in CASES:
        (d / name).write_text(after, encoding="utf-8")
        git(d, "add", "--", f":(literal){name}")
        git(d, "commit", "-q", "-m", case)
        commits[case] = git(d, "rev-parse", "--short=8", "HEAD").strip()
    return d, base, commits


def git_tests() -> None:
    """The tool over the fixture range: exactly the breach cases breach, each in its own commit and by its name."""
    d, base, commits = fixture()
    r = subprocess.run(
        [sys.executable, str(TOOL), "--repo", str(d), "--range", f"{base}..HEAD", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    out = r.stdout + r.stderr
    try:
        res = json.loads(r.stdout)
    except ValueError:
        res = {"commits": -1, "breaches": []}
    ok("T0-range-reads-every-commit", res.get("commits") == len(CASES), out)
    for case, name, _, _, breach in CASES:
        mine = [b for b in res["breaches"] if b["commit"] == commits[case]]
        if breach:
            ok(case, bool(mine) and all(b["path"] == name for b in mine), out)
        else:
            ok(case, not mine, out)
    ok("T7-exit-code-1-on-breach", r.returncode == 1, out)
    r = subprocess.run(
        [sys.executable, str(TOOL), "--repo", str(d), "--range", f"{commits[CASES[3][0]]}..HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok("T8-exit-code-0-on-a-clean-range", r.returncode == 0 and "PASS" in r.stdout, r.stdout + r.stderr)


def text_tests() -> None:
    """The pure rule on the same texts, with no git."""
    spec = importlib.util.spec_from_file_location("add_only_under_test", TOOL)
    if spec is None or spec.loader is None:
        raise ImportError(TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(HERE))
    spec.loader.exec_module(mod)
    for case, _, before, after, breach in CASES:
        why = mod.check_text(before, after)
        ok(f"P-{case}", bool(why) == breach, repr(why))
    ok("P7-unchanged-text-passes", mod.check_text(FM, FM) == "", "")
    ok("P8-frontmatter-removed-breaches", bool(mod.check_text(FM, "body line\n")), "")
    probe = f"import sys; sys.path.insert(0, {str(TOOL.parent)!r}); import add_only; add_only.check_text('a', 'a')"
    r = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok("P9-the-text-rule-imports-on-the-standard-library-alone", r.returncode == 0, r.stderr)


try:
    git_tests()
    text_tests()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

failed = [r for r in R if not r[1]]
print(f"ADD-ONLY-TESTS {len(R) - len(failed)}/{len(R)}")
for name, _, got in failed:
    print(f"FAIL {name} :: {got.strip()[-400:]}")
sys.exit(1 if failed else 0)
