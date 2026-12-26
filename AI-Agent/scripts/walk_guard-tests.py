#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""walk_guard-tests -- no shipped script walks the vault into a project repository (S16 P5, D9).

A folder holding `.stratum-project` is a project with its own git; the vault's tools do not read it. Every
recursive walk in AI-Agent/scripts (os.walk, Path.rglob, a `**` glob, glob.glob(recursive=True)) whose root is not a
fixed sub-folder must either go through _vaultlib.walk_vault / iter_md, or name the marker in the same function (a
standard-library copy of the
prune), or stand in ALLOW below with the reason it never reaches a project. A new unguarded vault walk fails this test.

The scan reads the scripts' syntax tree only; it runs nothing. T2 plants `os.walk(VAULT)` and shows it is caught.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKS = (".stratum-project", "PROJECT_MARKER", "is_project_dir", "walk_vault", "iter_md", "G.walk")

# (file, function) -> why that walk never enters a project repository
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
    ("stratum_reference.py", "run_lint"): "OPEN (S16 P4): reads a project; the fix waits for its suite, red at HEAD",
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


def walks(tree: ast.AST) -> list[tuple[str, int, str]]:
    """(function, line, kind) of every recursive walk whose root is not a fixed sub-path, outside guarded functions."""
    out = []

    def visit(node: ast.AST, fn: str, src_ok: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn, src_ok = node.name, any(m in ast.unparse(node) for m in MARKS)
        if isinstance(node, ast.Call) and not src_ok:
            f = node.func
            kind, base = None, None
            if (
                isinstance(f, ast.Attribute)
                and f.attr == "walk"
                and isinstance(f.value, ast.Name)
                and f.value.id == "os"
            ):
                kind, base = "os.walk", node.args[0] if node.args else None
            elif isinstance(f, ast.Attribute) and f.attr == "rglob":
                kind, base = "rglob", f.value
            elif (
                isinstance(f, ast.Attribute)
                and f.attr == "glob"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and str(node.args[0].value).startswith("**")
            ):
                kind, base = "glob **", f.value
            elif (
                isinstance(f, ast.Attribute)
                and f.attr == "glob"
                and isinstance(f.value, ast.Name)
                and f.value.id == "glob"
                and any(k.arg == "recursive" for k in node.keywords)
            ):
                kind, base = "glob.glob recursive", None
            if kind and not (base is not None and _fixed_sub(base)):
                out.append((fn, node.lineno, kind))
        for child in ast.iter_child_nodes(node):
            visit(child, fn, src_ok)

    visit(tree, "<module>", False)
    return out


def scan(files: list[Path]) -> list[str]:
    bad = []
    for p in files:
        for fn, line, kind in walks(ast.parse(p.read_text(encoding="utf-8"), filename=str(p))):
            if (p.name, fn) not in ALLOW:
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
stale = sorted(
    f"{f}:{fn}"
    for f, fn in ALLOW
    if not (HERE / f).is_file()
    and not IN_RELEASE
    or (HERE / f).is_file()
    and fn
    not in {
        n.name
        for n in ast.walk(ast.parse((HERE / f).read_text(encoding="utf-8")))
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
)
ok("T5-every-allow-row-names-a-live-function", not stale, stale)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"WALK-GUARD-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
