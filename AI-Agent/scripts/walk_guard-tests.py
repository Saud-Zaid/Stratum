#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""walk_guard-tests -- no shipped script walks the vault into a project repository or a worktree (S16 P5, D9; SSR-T02).

A folder holding `.stratum-project` is a project with its own git, and `.claude/worktrees/` holds other branches of the
same vault; the vault's tools read neither. Every recursive walk in AI-Agent/scripts (os.walk, os.scandir, the same
names imported from os, Path.walk, Path.rglob, a `**` glob, glob.glob(recursive=True), vault_graph.walk as G.walk)
whose root is not a fixed sub-folder is judged from the syntax tree of its function, docstrings left out:
  rule 1: the function prunes the marker (the string, PROJECT_MARKER or is_project_dir);
  rule 2: it also leaves the worktrees out (the marker, and "worktrees" inside a comparison).
A call of _vaultlib.walk_vault or iter_md is no walk of its own and clears nothing beside it. A walk that fails a rule
stands in ALLOW (both rules) or WORKTREES (rule 2 only) with its reason, or this test fails.

The scan reads the scripts' syntax tree only; it runs nothing. T2 plants `os.walk(VAULT)` and shows it is caught.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# (file, function) -> why that walk never enters a project repository or a worktree
ALLOW = {
    ("_vaultlib.py", "walk_vault"): "the helper itself",
    ("_vaultlib.py", "derive_obsidian"): "walks the vault's .obsidian settings folder only",
    ("_vaultlib.py", "scan_tree"): "walks a release export tree (the exporter and its --check), not a vault",
    ("arch_contract.py", "system_files"): "walks one architecture's own ADnn-* system folder, found by name",
    ("arch_rules.py", "_skill_texts"): "walks the skills folder",
    ("arch_rules.py", "_wide_texts"): "walks the overlay folder",
    ("archexport.py", "real_files"): "walks one skill folder",
    ("archive_candidates.py", "lesson_files"): "walks the lessons and traps folders (LESSONS)",
    ("archops.py", "existing"): "walks the library and lessons registry folders",
    (
        "chat_import.py",
        "no_pack_inside",
    ): "looks for Claude's answers in all that the vault's backup takes; prunes a folder with a git of its own",
    ("content_radar.py", "_scan_zettelkasten"): "walks the zettelkasten folder",
    ("datastore.py", "files_of"): "walks one datastore unit path",
    ("datastore.py", "_texts"): "walks one datastore unit path",
    ("export_release.py", "overlay_files"): "walks the overlay folder",
    ("export_release.py", "check_tree"): "walks the export output tree",
    ("export_release.py", "tree_files"): "walks a release tree",
    (
        "export_release.py",
        "_work_bytes",
    ): "reads project repositories on purpose, to hash their files and stop one of them from shipping; writes nothing",
    ("fx01_session_analyzer.py", "claude_sessions"): "walks a session log folder outside the vault",
    ("golden_eval.py", "session"): "walks one session log folder",
    ("golden_eval.py", "_corpus"): "OPEN (S16 P4): reads a project; the fix waits for golden_eval-tests, red at HEAD",
    ("stratum_reference.py", "run_lint"): (
        "OPEN (S16 P4): reads a project and the worktrees; the fix waits for its suite, red at HEAD"
    ),
    ("impact.py", "_consumer_files"): "walks the script and hook folders that consume a schema",
    ("state_tree.py", "discover_files_tree"): "walks the one vault project its caller names; main refuses a marked one",
    ("project_repo.py", "project_files"): "walks one project repository on purpose: the tool that manages it",
    ("repo_guard.py", "unignored_children"): "walks one repository for child repositories and prunes each one it finds",
    ("stratum_reference.py", "guard_problems"): "walks the Stratum-Harness folder",
    ("stratum_sync.py", "export_files"): "walks the export output tree",
    ("tokmeter.py", "iter_claude"): "walks a session log folder outside the vault",
    (
        "vault_graph.py",
        "project_links",
    ): "reads one project to count its links into a moved path (P3 report, read-only)",
    ("new_project.py", "make"): "walks the one project folder it has just made",
    ("vault_graph.py", "main"): "its g.walk follows links between notes and opens no folder",
}

# (file, function) -> why that walk enters the worktrees (rule 2 only; rule 1 still holds)
WORKTREES = {
    ("project_repo.py", "unmarked_repos"): "on purpose: it exists to find nested repositories, a worktree among them",
    ("project_repo.py", "projects"): "on purpose: the only warning for a project inside a worktree",
    ("note_migrate.py", "notes"): "walks the prefixes its caller names",
    ("entry_map.py", "listing"): "the total skips dot folders; the counts at depth 3 include everything on purpose",
    ("vault_graph.py", "walk"): "OPEN (SSR-T02): walks the worktrees, not in that task's list",
    ("vault_move.py", "all_files"): "OPEN (SSR-T02): walks the worktrees, not in that task's list",
    ("report_issue.py", "own_names"): "OPEN (SSR-T02): walks the worktrees, not in that task's list",
    ("vault_mv.py", "other_references"): "OPEN (SSR-T02): walks the worktrees, not in that task's list",
}

R: list = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def _fixed_sub(node: ast.AST) -> bool:
    """`root / "AI-Agent/skills"`-like: a walk rooted at a constant sub-path is not vault-wide."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return isinstance(node.right, ast.Constant) or _fixed_sub(node.left)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Path" and node.args:
        return _fixed_sub(node.args[0])
    return False


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _facts(fn: ast.AST) -> tuple[bool, bool]:
    """(prunes the marker, leaves the worktrees out) as the code of fn says it; docstrings are not code."""
    docs = {
        id(n.body[0].value)
        for n in ast.walk(fn)
        if isinstance(n, (*FUNCTIONS, ast.ClassDef))
        and n.body
        and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    nodes = [n for n in ast.walk(fn) if id(n) not in docs]
    calls = [n.func for n in nodes if isinstance(n, ast.Call)]
    marker = (
        any(isinstance(n, ast.Constant) and n.value == ".stratum-project" for n in nodes)
        or any(getattr(n, "id", getattr(n, "attr", None)) == "PROJECT_MARKER" for n in nodes)
        or any(getattr(f, "id", getattr(f, "attr", None)) == "is_project_dir" for f in calls)
    )
    compared = any(
        isinstance(c, ast.Constant) and c.value == "worktrees"
        for n in nodes
        if isinstance(n, ast.Compare)
        for c in ast.walk(n)
    )
    return marker, marker and compared


def _kind(node: ast.Call, modules: set, from_os: dict) -> tuple:
    """(kind, root expression) of a recursive walk, else (None, None)."""
    f, first = node.func, node.args[0] if node.args else None
    if isinstance(f, ast.Name):
        return (f"os.{from_os[f.id]}", first) if f.id in from_os else (None, None)
    if not isinstance(f, ast.Attribute):
        return None, None
    own = f.value.id if isinstance(f.value, ast.Name) else ""
    if own == "os" and f.attr in ("walk", "scandir"):
        return f"os.{f.attr}", first
    if own == "G" and f.attr == "walk":
        return "G.walk", first
    if f.attr == "walk" and own not in modules:
        return "Path.walk", f.value
    if f.attr == "rglob":
        return "rglob", f.value
    if f.attr == "glob" and isinstance(first, ast.Constant) and str(first.value).startswith("**"):
        return "glob **", f.value
    if f.attr == "glob" and own == "glob" and any(k.arg == "recursive" for k in node.keywords):
        return "glob.glob recursive", None
    return None, None


def _judge(tree: ast.AST) -> list[tuple[str, int, str, int]]:
    """(function, line, kind, rule) of every walk with no fixed sub-path as root that misses a rule."""
    modules = {a.asname or a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    from_os = {
        a.asname or a.name: a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module == "os"
        for a in n.names
        if a.name in ("walk", "scandir")
    }
    out = []

    def visit(node: ast.AST, fn: str, facts: tuple) -> None:
        if isinstance(node, FUNCTIONS):
            fn, facts = node.name, _facts(node)
        if isinstance(node, ast.Call):
            kind, base = _kind(node, modules, from_os)
            if kind and not (base is not None and _fixed_sub(base)):
                if not facts[0] and kind != "G.walk":  # vault_graph.walk prunes the marker itself
                    out.append((fn, node.lineno, kind, 1))
                if not facts[1]:
                    out.append((fn, node.lineno, kind, 2))
        for child in ast.iter_child_nodes(node):
            visit(child, fn, facts)

    visit(tree, "<module>", (False, False))
    return out


def walks(tree: ast.AST, rule: int = 1) -> list[tuple[str, int, str]]:
    """(function, line, kind) of the walks that miss the rule."""
    return [(fn, line, kind) for fn, line, kind, r in _judge(tree) if r == rule]


def scan(files: list[Path], rule: int = 1) -> list[str]:
    allowed = set(ALLOW) | (set(WORKTREES) if rule == 2 else set())
    bad = []
    for p in files:
        for fn, line, kind in walks(ast.parse(p.read_text(encoding="utf-8"), filename=str(p)), rule):
            if (p.name, fn) not in allowed:
                bad.append(f"{p.name}:{line} {fn} {kind}")
    return bad


SCRIPTS = sorted(p for p in HERE.glob("*.py") if not p.name.endswith("-tests.py"))
bad = scan(SCRIPTS)
ok("T1-no-unguarded-vault-walk", not bad, "\n  " + "\n  ".join(bad))

planted = ast.parse("import os\nfrom _vaultlib import VAULT\n\ndef notes():\n    return list(os.walk(VAULT))\n")
ok("T2-a-planted-os-walk-of-the-vault-is-caught", walks(planted) == [("notes", 5, "os.walk")], walks(planted))
guarded = ast.parse(
    "import os\n\ndef notes(root):\n    for d, ds, fs in os.walk(root):\n"
    "        if '.stratum-project' in fs:\n            ds[:] = []\n"
)
ok("T3-a-walk-that-prunes-the-marker-passes", walks(guarded) == [], walks(guarded))
scoped = ast.parse("def skills(root):\n    return list((root / 'AI-Agent/skills').rglob('*.md'))\n")
ok("T4-a-walk-of-a-fixed-sub-folder-passes", walks(scoped) == [], walks(scoped))
# a release tree drops the mother-vault scripts, so their allow rows have no file there
IN_RELEASE = not (HERE.parent / "release-overlay").is_dir()


def _functions(path: Path) -> set:
    return {n.name for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, FUNCTIONS)}


def _stale(rows: dict) -> list[str]:
    return sorted(
        f"{f}:{fn}"
        for f, fn in rows
        if not (HERE / f).is_file()
        and not IN_RELEASE
        or (HERE / f).is_file()
        and fn not in _functions(HERE / f)
    )


ok("T5-every-allow-row-names-a-live-function", not _stale(ALLOW), _stale(ALLOW))
ok("G3-every-worktrees-row-names-a-live-function", not _stale(WORKTREES), _stale(WORKTREES))
bad = scan(SCRIPTS, 2)
ok("G0-no-unguarded-walk-of-the-worktrees", not bad, "\n  " + "\n  ".join(bad))

PRUNES_MARKER = "if '.stratum-project' in fs:\n            ds[:] = []"
BOTH = PRUNES_MARKER + "\n        ds[:] = [x for x in ds if x != 'worktrees']"
WALK = "import os\n\ndef notes(root):\n    %s\n    for d, ds, fs in os.walk(root):\n        %s\n"


def rules(source: str) -> list[int]:
    return sorted({r for _fn, _line, _kind, r in _judge(ast.parse(source))})


got = rules(WALK % ("pass", PRUNES_MARKER))
ok("G1-a-walk-that-names-the-marker-and-not-the-worktrees-is-refused", got == [2], got)
got = [rules("import os\n\ndef notes():\n    return list(os.%s(VAULT))\n" % w) for w in ("walk", "scandir")]
ok("G2-a-direct-walk-or-scandir-of-the-vault-is-refused", got == [[1, 2], [1, 2]], got)
got = [
    rules(WALK % ('"""Not walk_vault."""', "pass")),
    rules(WALK % ('"""a .stratum-project folder is skipped"""', "pass")),
    rules(WALK % ('"""leaves worktrees out"""', PRUNES_MARKER)),
]
ok("G4-a-docstring-clears-nothing", got == [[1, 2], [1, 2], [2]], got)
got = [
    rules(WALK % ("pass", BOTH)),
    rules("import _vaultlib as V\n\ndef notes(root):\n    return list(V.walk_vault(root))\n"),
    rules("import ast\n\ndef names(tree):\n    return list(ast.walk(tree))\n"),
]
ok("G5-a-guarded-walk-the-shared-helper-and-ast-walk-pass", got == [[], [], []], got)
got = walks(ast.parse((HERE / "entry_map.py").read_text(encoding="utf-8")))
ok("G5-the-entry-map-passes-the-marker-rule", got == [], got)
got = [
    rules("import os\n\ndef notes():\n    walk_vault(VAULT, 'AI-Agent')\n    return list(os.walk(VAULT))\n"),
    rules(WALK % ("print('worktrees')", PRUNES_MARKER)),
    rules("from os import walk\n\ndef notes(root):\n    return list(walk(root))\n"),
    rules("from pathlib import Path\n\ndef notes(root):\n    return list(Path(root).walk())\n"),
]
ok("G6-a-shared-call-a-bare-word-an-imported-walk-and-Path-walk-are-refused", got == [[1, 2], [2], [1, 2], [1, 2]], got)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"WALK-GUARD-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
