# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests for export_release.py (--plan / --check): rule matching, fail-closed coverage, and the real manifest against the real
vault. Fixtures are temporary git repositories. Usage: AI-Agent/vault-python AI-Agent/scripts/export_release-tests.py"""
from __future__ import annotations

import json
import time
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

if os.environ.get("EXPORT_RELEASE_UNDER_TEST"):  # the red run of a new test against another copy of the exporter
    import importlib.util

    _spec = importlib.util.spec_from_file_location("export_release", os.environ["EXPORT_RELEASE_UNDER_TEST"])
    E = importlib.util.module_from_spec(_spec)
    sys.modules["export_release"] = E
    _spec.loader.exec_module(E)
else:
    import export_release as E
from _vaultlib import scrub_git_env
scrub_git_env()   # hook variables must not reach the temporary repositories below

R = []
HERE = Path(__file__).resolve().parent
REAL = HERE.parent.parent


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


tmps = []
NOGUARD = {"work_allow": [], "guarded": ()}  # for the tree gates other than the work folders


# T07: the two rules whose prefixes are the owner's work folders, as the real manifest holds them
GUARD_RULES = [
    {"id": "private-layer", "action": "drop", "prefix": "Private/"},
    {
        "id": "work-folders",
        "action": "drop",
        "prefixes": ["01-Projects/", "02-Areas/", "04-Archive/", "00-Inbox/", "05-Zettelkasten/", "06-MOCs/",
                     "03-Resources/", "Templates/", "Attachments/", "deliverables/", "card-template/", ".agents/"],
    },
]
GUARDED = [p for r in GUARD_RULES for p in ([r["prefix"]] if "prefix" in r else r["prefixes"])]


def entries(same: tuple) -> list:
    """work_file_same from (shipped, work) pairs: one entry for each shipped path."""
    shipped = dict.fromkeys(s for s, _ in same)
    return [{"shipped": s, "work": [w for p, w in same if p == s]} for s in shipped]


def fixture(
    rules: list,
    files: list,
    overlay: tuple | list = (),
    keep: dict | None = None,
    sanitizers: dict | None = None,
    classification: list | None = None,
    allow: tuple = (),
    same: tuple = (),
) -> Path:
    d = Path(tempfile.mkdtemp(prefix="export-"))
    tmps.append(d)
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)
    ids = {r["id"] for r in rules}
    rules = rules + [r for r in GUARD_RULES if r["id"] not in ids]
    no_scripts = {"governance": [], "operations": [], "release_tools": []}
    no_keep = {"scripts": no_scripts, "schema": [], "release_tool_count": 0}
    # the two config files every fixture carries
    own = {"id": "fixture-config", "action": "drop", "prefix": "AI-Agent/config/"}
    man = {
        "version": 1,
        "work_folder_allow": list(allow),
        "work_file_same": entries(same),
        "keep": keep or no_keep,
        "sanitizers": sanitizers or {"implemented": ["obsidian"], "pending": ["scripts-english"]},
        "rules": [*rules, own],
    }
    (d / "AI-Agent/config").mkdir(parents=True)
    (d / E.MANIFEST).write_text(yaml.safe_dump(man, allow_unicode=True), encoding="utf-8")
    (d / "AI-Agent/config/test-classification.yaml").write_text(yaml.safe_dump(classification or {"stratum_core": [], "mother_vault_drop": [], "excluded_duplicates": []}), encoding="utf-8")
    for rel in files:
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{rel}\n", encoding="utf-8")
    for rel in overlay:
        f = d / E.OVERLAY / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"overlay {rel}\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=d, check=True)
    return d


try:
    rules = [{"id": "keep-readme", "action": "copy", "path": "README.md"}, {"id": "drop-work", "action": "drop", "prefixes": ["01-Projects/", "02-Areas/"]},
             {"id": "scripts", "action": "sanitize", "via": "scripts-english", "glob": "AI-Agent/scripts/*.py"}, {"id": "never", "action": "drop", "path": "no/such/file"}]
    d = fixture(rules, ["README.md", "01-Projects/a.md", "02-Areas/b.md", "AI-Agent/scripts/x.py", "mystery.txt"])
    cl = E.classify(d)
    ok("E01-first-matching-rule-wins-and-actions-are-recorded", cl["files"]["README.md"] == ("copy", "keep-readme", "") and cl["files"]["01-Projects/a.md"][0] == "drop" and cl["files"]["AI-Agent/scripts/x.py"] == ("sanitize", "scripts", "scripts-english"), cl["files"])
    ok("E02-a-file-no-rule-names-is-unclassified", cl["unclassified"] == ["mystery.txt"], cl["unclassified"])
    ok("E03-a-rule-that-matches-nothing-is-reported-as-stale", cl["unused_rules"] == ["never"], cl["unused_rules"])
    plan = E.build_plan(d)
    ok("E04-unclassified-is-a-finding-that-stops-the-export", [f[0] for f in plan["findings"]] == ["UNCLASSIFIED"] and plan["pending_sanitizers"] == {"scripts-english": 1}, plan["findings"])

    d2 = fixture(rules[:2] + [{"id": "everything", "action": "drop", "prefix": ""}], ["README.md", "x/y.md"], overlay=["README.md", "NEW.md"])
    cl2 = E.classify(d2)
    ok("E05-an-overlay-path-wins-before-any-rule-is-read", cl2["files"]["README.md"] == ("overlay", "overlay", "") and cl2["overlay_new"] == ["NEW.md"] and cl2["files"]["NEW.md"][0] == "overlay", cl2)
    ok("E06-overlay-only-files-are-counted-and-the-total-is-the-union", E.build_plan(d2)["total"] == 7 and E.build_plan(d2)["overlay_new"] == 1, E.build_plan(d2)["total"])

    d3 = fixture([{"id": "r", "action": "sanitize", "via": "mystery-fixer", "path": "a.py"}, {"id": "d", "action": "drop", "prefix": ""}], ["a.py"])
    ok("E07-an-unknown-sanitizer-is-a-finding", [f[0] for f in E.build_plan(d3)["findings"]] == ["UNKNOWN-SANITIZER"], E.build_plan(d3)["findings"])

    keep = {"scripts": {"governance": ["audit", "gone"], "operations": [], "release_tools": ["enable_mcp"]}, "schema": [], "release_tool_count": 3}
    d4 = fixture([{"id": "s", "action": "copy", "dir": "AI-Agent/scripts", "from_keep": ["governance", "operations", "release_tools"], "ext": ".py"}, {"id": "d", "action": "drop", "prefix": ""}],
                 ["AI-Agent/scripts/audit.py", "AI-Agent/scripts/other.py"], keep=keep)
    p4 = E.build_plan(d4)
    ok("E08-a-kept-tool-missing-from-disk-is-a-finding-except-the-deferred-enable_mcp", [(f[0], f[1]) for f in p4["findings"]] == [("KEEP-MISSING", "AI-Agent/scripts/gone.py")] and any(n[1].endswith("enable_mcp.py") for n in p4["notes"]) and p4["tools"] == {"built": 1, "declared": 3}, (p4["findings"], p4["notes"], p4["tools"]))
    ok("E09-from_keep-selects-only-the-named-tools", E.classify(d4)["files"]["AI-Agent/scripts/audit.py"][0] == "copy" and E.classify(d4)["files"]["AI-Agent/scripts/other.py"][0] == "drop")

    cls = {"stratum_core": [{"path": "AI-Agent/scripts/a-tests.py"}], "mother_vault_drop": [{"path": "AI-Agent/scripts/m-tests.py"}], "excluded_duplicates": ["p/dup-tests.py"]}
    d5 = fixture([{"id": "tc", "action": "copy", "tests": "stratum_core"}, {"id": "tm", "action": "drop", "tests": "mother_vault_drop"}, {"id": "td", "action": "drop", "tests": "excluded_duplicates"}],
                 ["AI-Agent/scripts/a-tests.py", "AI-Agent/scripts/m-tests.py", "p/dup-tests.py"], classification=cls)
    ok("E10-tests-follow-the-test-classification", {p: a for p, (a, _, _) in E.classify(d5)["files"].items() if p.endswith("tests.py")} == {"AI-Agent/scripts/a-tests.py": "copy", "AI-Agent/scripts/m-tests.py": "drop", "p/dup-tests.py": "drop"})

    d6 = fixture([{"id": "c", "action": "copy", "prefix": ""}], ["f" + chr(0x645) + ".md", "ok.md"])
    ok("E11-a-shipped-file-with-an-arabic-path-is-a-finding", [f[0] for f in E.build_plan(d6)["findings"]] == ["ARABIC-PATH"], E.build_plan(d6)["findings"])
    d7 = fixture([{"id": "c", "action": "drop", "prefix": ""}], ["f" + chr(0x645) + ".md"])
    ok("E12-the-same-file-dropped-is-fine", E.build_plan(d7)["findings"] == [])
    d7p = fixture([{"id": "c", "action": "copy", "prefix": ""}], ["team/.stratum-project", "team/notes/n.md", "ok.md"])
    ok("E12b-a-shipped-file-of-a-marked-project-folder-is-a-finding (S16 P10)",
       sorted((f[0], f[1]) for f in E.build_plan(d7p)["findings"])
       == [("PROJECT-PATH", "team/.stratum-project"), ("PROJECT-PATH", "team/notes/n.md")],
       E.build_plan(d7p)["findings"])
    _bp = ["AI-Agent/blueprints/research/blueprint.json", "AI-Agent/blueprints/travel/blueprint.json"]
    d7b = fixture([{"id": "c", "action": "copy", "prefix": ""}], [_bp[0], "ok.md"], overlay=[_bp[1]])
    ok("E12c-a-shipped-blueprint-pack-is-a-finding (S16c BP2: packs are sold one by one, never shipped)",
       sorted((f[0], f[1]) for f in E.build_plan(d7b)["findings"]) == [("BLUEPRINT-SHIPPED", p) for p in _bp],
       E.build_plan(d7b)["findings"])
    _bt = Path(tempfile.mkdtemp(prefix="export-bp-tree-"))
    tmps.append(_bt)
    (_bt / "AI-Agent/blueprints/research").mkdir(parents=True)
    (_bt / "AI-Agent/blueprints/research/blueprint.json").write_text("{}\n", encoding="utf-8")
    _bf = E.check_tree(_bt, **NOGUARD)
    ok("E12d-a-built-tree-holding-a-pack-is-refused (S16c BP2)",
       ("zero-leak", "AI-Agent/blueprints/research/blueprint.json") in [(g, p) for g, p, _ in _bf], _bf)

    for name, body in (("E13-duplicate-ids", [{"id": "a", "action": "drop", "prefix": ""}, {"id": "a", "action": "drop", "path": "x"}]),
                       ("E13b-unknown-action", [{"id": "a", "action": "shred", "prefix": ""}]), ("E13c-sanitize-without-via", [{"id": "a", "action": "sanitize", "prefix": ""}])):
        try:
            E.load_manifest(fixture(body, ["f"]))
            raised = False
        except E.ExportError:
            raised = True
        ok(name + "-are-rejected", raised)
    try:
        E.load_manifest(Path(tempfile.mkdtemp()))
        raised = False
    except E.ExportError:
        raised = True
    ok("E14-a-missing-manifest-is-rejected", raised)
    d8 = Path(tempfile.mkdtemp())
    tmps.append(d8)
    try:
        E.tracked_files(d8)
        raised = False
    except E.ExportError:
        raised = True
    ok("E15-not-a-git-repository-is-rejected", raised)

    def cli(root, *a):
        return subprocess.run([sys.executable, str(HERE / "export_release.py"), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ, VAULT=str(root)), timeout=120)
    import readme_check as RC

    _ov2 = d2 / E.OVERLAY  # S14 R: the plan checks the overlay README, so the complete fixture carries a passing one
    _good2 = "# S\n\nA vault.\n\n" + "\n\n".join(f"## {s}\n\nx" for s in RC.SECTIONS) + "\n"
    (_ov2 / "CITATION.cff").write_text('abstract: "A vault."\n', encoding="utf-8")
    (_ov2 / "README.md").write_text(_good2, encoding="utf-8")
    c1, c2, c3 = cli(d, "--plan"), cli(d2, "--plan"), cli(d, "--plan", "--json")
    ok("E16-cli-exit-1-when-blocked-and-0-when-complete", c1.returncode == 1 and "EXPORT-PLAN blocked" in c1.stdout and c2.returncode == 0 and "EXPORT-PLAN complete" in c2.stdout, (c1.returncode, c2.returncode))
    (_ov2 / "README.md").write_text(_good2.replace("## Maintainer", "## Owner"), encoding="utf-8")
    c16b = cli(d2, "--plan")
    ok("E16b-a-readme-that-fails-readme-check-blocks-the-plan",
       c16b.returncode == 1 and "README" in c16b.stdout and "Maintainer" in c16b.stdout, c16b.stdout[-300:])
    (_ov2 / "README.md").write_text(_good2, encoding="utf-8")
    ok("E17-json-output-is-valid-and-has-the-counts", json.loads(c3.stdout.split("EXPORT-PLAN")[0])["counts"]["drop"] == 4, c3.stdout[:200])
    ok("E18-write-without-out-is-rc2", cli(d2, "--write").returncode == 2)
    o18 = Path(tempfile.mkdtemp(prefix="export-out-"))
    tmps.append(o18)
    (o18 / "stale.txt").write_text("x\n", encoding="utf-8")
    ok("E18b-write-refuses-a-non-empty-target", cli(d2, "--write", "--out", str(o18)).returncode == 1 and (o18 / "stale.txt").is_file())
    ok("E18c-ntfs-flags-reserved-names-case-twins-and-trailing-dots", len(E.ntfs_problems(["a/CON.md", "b/ok.md", "b/OK.md", "c/x.", "d/a:b.md"])) == 4, E.ntfs_problems(["a/CON.md", "b/ok.md", "b/OK.md", "c/x.", "d/a:b.md"]))
    t18 = Path(tempfile.mkdtemp(prefix="export-tree-"))
    tmps.append(t18)
    (t18 / "a.md").write_text("plain\n", encoding="utf-8")
    ok("E18d-check-tree-passes-a-clean-tree", E.check_tree(t18, **NOGUARD) == [], E.check_tree(t18, **NOGUARD))
    (t18 / "b.md").write_text("x" + chr(0x645) + "\n", encoding="utf-8")
    (t18 / "c.py").write_text("s = '" + chr(0x645) + "'\n", encoding="utf-8")
    (t18 / "d.md").write_text("zero\u200bwidth\u202eflip\n", encoding="utf-8")
    g18 = {(g, p) for g, p, _ in E.check_tree(t18, **NOGUARD)}
    ok("E18e-check-tree-finds-arabic-text-arabic-python-and-bidi", {("zero-arabic", "b.md"), ("zero-arabic", "c.py")} <= g18 and any(p == "d.md" for _, p in g18), sorted(g18))
    r44 = Path(tempfile.mkdtemp(prefix="export-rules-"))  # E31 (SHW-T44): the rules registry against the tree
    tmps.append(r44)
    _head44 = "| ID | Rule | Full text | Enforced by | Why | Used by |\n|---|---|---|---|---|---|\n"
    _row44 = "| {} | a \\| b | here | {} | why | all |\n"
    for _p44, _t44 in {
        "AI-Agent/rules.md": _head44 + _row44.format("RL-0004", "prose") + _row44.format("RL-0002", "script (`a.py`)"),
        "AI-Agent/scripts/a.py": "# RL-0004\n",
        "AI-Agent/rules-changelog.md": "RL-0009 was removed\n",
        "AGENTS.md": "RL-0002 and RL-00021\n",
    }.items():
        (r44 / _p44).parent.mkdir(parents=True, exist_ok=True)
        (r44 / _p44).write_text(_t44, encoding="utf-8")
    _all44 = ("AGENTS.md", "AI-Agent/rules.md", "AI-Agent/rules-changelog.md", "AI-Agent/scripts/a.py")
    ok("E31-a-true-registry-passes", E.rule_problems(r44, _all44) == [], E.rule_problems(r44, _all44))
    (r44 / "AGENTS.md").write_text("(RL-0007, RL-0002)\n", encoding="utf-8")
    _f44 = E.rule_problems(r44, _all44)
    ok("E31b-a-number-with-no-row-names-the-file", [(g, p) for g, p, _ in _f44] == [("rules", "AGENTS.md")]
       and "RL-0007" in _f44[0][2], _f44)
    _g44 = [(p, why) for g, p, why in E.check_tree(r44, **NOGUARD) if g == "rules"]
    ok("E31e-the-check-of-a-built-tree-stops-on-it", len(_g44) == 1 and "RL-0007" in _g44[0][1], _g44)
    (r44 / "AGENTS.md").write_text("x\n", encoding="utf-8")
    (r44 / "AI-Agent/scripts/a.py").unlink()
    _f44 = E.rule_problems(r44, _all44[:3])
    ok("E31c-a-script-that-is-not-there-names-the-row", len(_f44) == 1 and "RL-0002" in _f44[0][2]
       and "a.py" in _f44[0][2], _f44)
    _skills44 = [p.relative_to(REAL).as_posix() for p in REAL.glob("AI-Agent/skills/*/SKILL.md")]
    _own44 = ("AGENTS.md", ".goosehints", "03-Resources/Second-Brain-User-Guide.md", *_skills44)
    _own44 += tuple(f"AI-Agent/{n}.md" for n in ("handoff", "rules", "owner", "team-mode"))
    _f44 = E.rule_problems(REAL, [p for p in _own44 if (REAL / p).is_file()])
    ok("E31d-the-owners-registry-is-true", _f44 == [] and len(_skills44) > 5, _f44)
    s27 = Path(tempfile.mkdtemp(prefix="export-skill-"))
    tmps.append(s27)
    for d_, fm_ in (("good-one", "name: good-one\ndescription: fine"), ("Bad_Name", "name: Bad_Name\ndescription: x"), ("other", "name: mismatch\ndescription: x"), ("nodesc", "name: nodesc")):
        (s27 / "AI-Agent/skills" / d_).mkdir(parents=True)
        (s27 / "AI-Agent/skills" / d_ / "SKILL.md").write_text(f"---\n{fm_}\n---\nbody\n", encoding="utf-8")
    ok("E18f-agentskills-flags-bad-name-mismatch-and-missing-description", sorted(Path(p).parent.name for p, _ in E.skill_problems(s27)) == ["Bad_Name", "nodesc", "other"], E.skill_problems(s27))
    ok("E27-spdx-goes-under-a-shebang-and-is-idempotent", E.add_spdx("#!/usr/bin/env python3\n\"\"\"d\"\"\"\n").split("\n")[:3] == ["#!/usr/bin/env python3", *E.SPDX_LINES]
       and E.add_spdx("x = 1\n").startswith(E.SPDX_LINES[0]) and E.add_spdx(E.add_spdx("x = 1\n")) == E.add_spdx("x = 1\n"))
    t27 = Path(tempfile.mkdtemp(prefix="export-spdx-"))
    tmps.append(t27)
    (t27 / "a.py").write_text("x = 1\n", encoding="utf-8")
    _f27 = {(g, p) for g, p, _ in E.check_tree(t27, **NOGUARD)}
    ok("E28-check-tree-flags-a-python-file-without-spdx", ("spdx", "a.py") in _f27)

    t29 = Path(tempfile.mkdtemp(prefix="export-priv-"))
    tmps.append(t29)
    (t29 / "AI-Agent/scripts").mkdir(parents=True)
    (t29 / "AI-Agent/scripts/a.py").write_text("# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\n# SPDX-FileCopyrightText: 2026 PRIVATE_CORP_99\nx = 1\n", encoding="utf-8")
    (t29 / "AI-Agent/scripts/b.py").write_text("# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\nx = 'PRIVATE_CORP_99'\n", encoding="utf-8")
    (t29 / "notes.txt").write_text("leak PRIVATE_CORP_99\n", encoding="utf-8")
    (t29 / "CITATION.cff").write_text("authors:\n  - family-names: PRIVATE_CORP_99\n", encoding="utf-8")
    (t29 / "LICENSE").write_text("Required Notice: PRIVATE_CORP_99\n\nBody text\n", encoding="utf-8")
    _f29 = {(g, p) for g, p, _ in E.check_tree(t29, privacy_patterns=["PRIVATE_CORP_99"], **NOGUARD)}
    ok("E29-check-tree-flags-privacy-denylist-exempting-spdx-and-citation",
       ("privacy", "AI-Agent/scripts/b.py") in _f29 and ("privacy", "notes.txt") in _f29
       and ("privacy", "AI-Agent/scripts/a.py") not in _f29 and ("privacy", "CITATION.cff") not in _f29 and ("privacy", "LICENSE") not in _f29,
       _f29)

    t30 = Path(tempfile.mkdtemp(prefix="export-junk-"))
    tmps.append(t30)
    (t30 / "AI-Agent/schema").mkdir(parents=True)
    shutil.copy(REAL / "AI-Agent/schema/sweep_orphan_writes.py", t30 / "AI-Agent/schema/sweep_orphan_writes.py")
    for jf in (".DS_Store", "sub/._a.md", "Thumbs.db", "desktop.ini", ".git_credentials_input", "AI-Agent/mystery-orphan.txt"):
        jp = t30 / jf
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text("x\n", encoding="utf-8")
    _f30 = {(g, p) for g, p, _ in E.check_tree(t30, **NOGUARD)}
    ok("E30-check-tree-flags-forbidden-os-junk-and-orphans",
       {("zero-leak", j) for j in (".DS_Store", "sub/._a.md", "Thumbs.db", "desktop.ini", ".git_credentials_input")} <= _f30
       and ("orphan", "AI-Agent") in _f30,
       _f30)

    t31 = Path(tempfile.mkdtemp(prefix="export-exec-"))
    tmps.append(t31)
    _execs31 = (*E.EXECUTABLE_FILES, ".githooks/commit-msg")
    for rel in (*_execs31, "notes/plain.sh"):
        ep = t31 / rel
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    E.init_repo(t31)
    _st31 = subprocess.run(["git", "ls-files", "--stage"], cwd=t31, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.splitlines()
    _modes31 = {ln.split("\t", 1)[1]: ln.split(" ", 1)[0] for ln in _st31 if "\t" in ln}
    ok("E31-init-repo-stages-every-755-path-100755-and-nothing-else",
       all(_modes31.get(r) == "100755" for r in _execs31) and _modes31.get("notes/plain.sh") == "100644", _modes31)

    ok("E19-help-rc0-unknown-flag-rc2-and-no-mode-rc2", cli(d2, "--help").returncode == 0 and cli(d2, "--bogus").returncode == 2 and cli(d2).returncode == 2)

    # ---- packaging: policy, manifest, deterministic archives, package mode
    ok("E20-policy-code-is-replaced-notes-merged-state-kept", (E.policy_of("AI-Agent/scripts/audit.py"), E.policy_of("AI-Agent/handoff.md"), E.policy_of("AI-Agent/state/operations.sqlite3"),
       E.policy_of(".obsidian/community-plugins.json"), E.policy_of(".obsidian/app.json"), E.policy_of("Templates/Area.md"), E.policy_of("02-Areas/Mine.md"))
       == ("replace", "merge", "add-only", "union", "json-merge", "merge", "add-only"))
    _own = E.policy_of("AI-Agent/owner.md")
    ok("E20b-owner-settings-merge-by-keys-so-an-update-keeps-the-answers-and-adds-new-questions", _own == "keys", _own)
    p20b = Path(tempfile.mkdtemp(prefix="export-keys-"))
    tmps.append(p20b)
    for rel, body in {"VERSION": "1.2.3\n", "AI-Agent/owner.md": "# Owner\n\n- name (what?): (ask)\n"}.items():
        (p20b / rel).parent.mkdir(parents=True, exist_ok=True)
        (p20b / rel).write_text(body, encoding="utf-8")
    _e20b = E.build_manifest(p20b)["files"]["AI-Agent/owner.md"]
    ok(  # an engine from before S18 reads only policy: add-only, so it leaves the member's file as it is
        "E20d-keys-travels-as-add-only-with-add-keys-and-seeds-as-keys",
        {k: v for k, v in _e20b.items() if k != "sha256"} == {"policy": "add-only", "add_keys": True}
        and E._policy(_e20b) == "keys",
        _e20b,
    )
    _reg = E.policy_of("AI-Agent/config/instruction-files.yaml")
    ok("E20c-the-register-merges-by-lines-so-a-pack-skill-row-survives-an-update", _reg == "lines", _reg)
    p20 = Path(tempfile.mkdtemp(prefix="export-pkg-"))
    tmps.append(p20)
    for rel, body in {"VERSION": "1.2.3\n", "AI-Agent/scripts/audit.py": "x = 1\n", "AI-Agent/handoff.md": "# h\n", "notes/mine.md": "# n\n"}.items():
        (p20 / rel).parent.mkdir(parents=True, exist_ok=True)
        (p20 / rel).write_text(body, encoding="utf-8")
    man = E.write_manifest(p20)
    ok("E21-manifest-lists-every-file-with-hash-and-policy-but-not-itself", man["format_version"] == 2 and man["version"] == "1.2.3" and "release_manifest.json" not in man["files"]
       and set(man["files"]) == {"VERSION", "AI-Agent/scripts/audit.py", "AI-Agent/handoff.md", "notes/mine.md"} and man["critical"] == ["AI-Agent/scripts/audit.py"], sorted(man["files"]))
    ok("the ledger and the lock that it does not start without are critical files",
       {"AI-Agent/schema/decision_ledger.py", "AI-Agent/schema/file_lock.py"} <= set(E.CRITICAL_FILES),
       E.CRITICAL_FILES)
    a1, a2 = Path(tempfile.mkdtemp(prefix="export-dist-")), Path(tempfile.mkdtemp(prefix="export-dist-"))
    tmps += [a1, a2]
    E.build_archives(p20, a1)
    time.sleep(1.1)   # a later clock must not change a byte
    E.build_archives(p20, a2)
    ok("E22-archives-are-deterministic", (a1 / "SHA256SUMS").read_text() == (a2 / "SHA256SUMS").read_text() and (a1 / "base.zip").read_bytes() == (a2 / "base.zip").read_bytes())
    import zipfile as _zf
    with _zf.ZipFile(a1 / "base.zip") as z:
        base_names = z.namelist()
        stamps = {i.date_time for i in z.infolist()}
    root23 = "stratum-1.2.3/"  # S6 D6: one root folder, so an unzip never spills the vault into the folder it runs in
    with _zf.ZipFile(a1 / "full.zip") as z:
        full_names = z.namelist()
    rel23 = [n.removeprefix(root23) for n in base_names]
    ok(
        "E23-base-holds-the-core-and-full-holds-everything",
        "notes/mine.md" not in rel23
        and "AI-Agent/handoff.md" in rel23
        and "release_manifest.json" in rel23
        and stamps == {(1980, 1, 1, 0, 0, 0)},
        base_names,
    )
    ok(
        "E23b-every-member-of-both-zips-is-under-one-stratum-version-root",
        all(n.startswith(root23) for n in base_names + full_names) and root23 + "notes/mine.md" in full_names,
        (base_names[:3], full_names[:3]),
    )
    _seeds23 = sorted(n.removeprefix(root23) for n in full_names if ".vault-release/" in n)
    ok("E23c-full-zip-seeds-the-merge-base-of-every-merge-file-and-base-zip-none",
       _seeds23 == [".vault-release/base/AI-Agent/handoff.md"] and not any(".vault-release/" in n for n in base_names),
       _seeds23)
    # S18 O2: a member the manifest marks 755 (mode_of) is 0755 in the zips even when its tree file is 0644: a hook at
    # 0644 in the overlay made a fresh install show a mode change after setup
    p23 = Path(tempfile.mkdtemp(prefix="export-mode-"))
    tmps.append(p23)
    for rel, body in {"VERSION": "1.2.3\n", ".githooks/stratum-hooklib.sh": "x=1\n", "notes/a.md": "# a\n"}.items():
        (p23 / rel).parent.mkdir(parents=True, exist_ok=True)
        (p23 / rel).write_text(body, encoding="utf-8")
    (p23 / ".githooks/stratum-hooklib.sh").chmod(0o644)
    man23 = E.write_manifest(p23)
    a3 = Path(tempfile.mkdtemp(prefix="export-dist-"))
    tmps.append(a3)
    E.build_archives(p23, a3)
    with _zf.ZipFile(a3 / "full.zip") as z:
        modes23 = {i.filename.removeprefix(root23): i.external_attr >> 16 for i in z.infolist()}
    ok("E23d-zip-modes-follow-the-manifest-for-a-0644-hook",
       man23["files"][".githooks/stratum-hooklib.sh"].get("mode") == "755"
       and modes23.get(".githooks/stratum-hooklib.sh") == 0o755 and modes23.get("notes/a.md") == 0o644, modes23)
    c23 = cli(p20, "--package", "--dist", str(a1 / "again"))
    ok("E24-package-mode-packs-a-matching-tree", c23.returncode == 0 and (a1 / "again" / "base.zip").is_file(), c23.stderr[-200:])
    (p20 / "AI-Agent/handoff.md").write_text("# edited\n", encoding="utf-8")
    v29 = Path(tempfile.mkdtemp(prefix="export-venv-"))
    tmps.append(v29)
    (v29 / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (v29 / "a.md").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=v29, check=True)
    (v29 / ".gitignore").write_text(".venv/\n__pycache__/\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=v29, check=True)
    m29 = E.write_manifest(v29)
    (v29 / ".venv/lib").mkdir(parents=True)
    (v29 / ".venv/lib/x.py").write_text("x\n", encoding="utf-8")
    (v29 / "__pycache__").mkdir()
    (v29 / "__pycache__/c.pyc").write_bytes(b"\0")
    ok("E24b-a-runners-venv-and-caches-are-not-part-of-the-release", E.build_manifest(v29) == m29 and ".venv/lib/x.py" not in E.tree_files(v29), E.tree_files(v29))
    ok("E25-package-mode-refuses-a-tree-that-drifted-from-its-manifest", cli(p20, "--package", "--dist", str(a1 / "drift")).returncode == 1)
    ok("E26-package-needs-dist-rc2", cli(p20, "--package").returncode == 2)

    # ---- M13: a release that carries a note migration is format_version 3 (old engines fail closed), ledger seeded
    def migration_tree(names: list[str]) -> tuple[dict, list[str], Path]:
        """The manifest and the seeded upgrade state of a bare tree whose migrations folder holds `names`."""
        t = Path(tempfile.mkdtemp(prefix="export-m13-"))
        tmps.append(t)
        (t / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        for n in ["AI-Agent/handoff.md", *(f"AI-Agent/scripts/migrations/notes/{x}" for x in names)]:
            (t / n).parent.mkdir(parents=True, exist_ok=True)
            (t / n).write_text("x\n", encoding="utf-8")
        man = E.build_manifest(t)
        return man, E.seed_upgrade_state(t, man), t

    m35, made35, t35 = migration_tree(["0001-add-key.py", ".gitkeep"])
    led35 = (
        json.loads((t35 / ".vault-release/note-migrations.json").read_text(encoding="utf-8"))
        if (t35 / ".vault-release/note-migrations.json").is_file()
        else {}
    )
    ok(
        "E35-a-note-migration-makes-format-3-and-a-seeded-ledger-that-lists-it-as-applied",
        m35["format_version"] == 3
        and ".vault-release/note-migrations.json" in made35
        and led35.get("format") == 1
        and [e["id"] for e in led35.get("applied", [])] == ["0001-add-key"],
        (m35["format_version"], made35, led35),
    )
    m36, made36, t36 = migration_tree([".gitkeep"])
    ok(
        "E36-no-note-migration-stays-format-2-with-no-ledger",
        m36["format_version"] == 2 and not (t36 / ".vault-release/note-migrations.json").exists(),
        (m36["format_version"], made36),
    )

    # ---- plugin settings and lock pins against the community list the release ships (S0-1)
    def plugin_fixture(listed: list[str], folders: list[str], pins: list[str], removed: list[str]) -> list:
        """Findings of a vault whose overlay holds settings for `folders` and a lock pinning `pins`."""
        rules = [
            {"id": "obs", "action": "drop", "prefix": ".obsidian/"},
            {"id": "ov", "action": "drop", "prefix": E.OVERLAY + "/"},
        ]
        d = fixture(
            rules,
            [".obsidian/community-plugins.json"],
            overlay=[f".obsidian/plugins/{n}/data.json" for n in folders] + [".obsidian/plugins.lock.json"],
        )
        (d / ".obsidian/community-plugins.json").write_text(json.dumps(listed), encoding="utf-8")
        lock = {"plugins": {n: {} for n in pins}}
        (d / E.OVERLAY / ".obsidian/plugins.lock.json").write_text(json.dumps(lock), encoding="utf-8")
        patch = d / "AI-Agent/config/release-patches/obsidian-community-plugins.patch.yaml"
        patch.parent.mkdir(parents=True, exist_ok=True)
        ops = [{"op": "remove_match", "path": "", "value": n} for n in removed]
        patch.write_text(yaml.safe_dump({"ops": ops}), encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=d, check=True)
        return E.build_plan(d)["findings"]

    plug = f"{E.OVERLAY}/.obsidian/plugins"
    f32 = plugin_fixture(["kept", "optin"], ["kept", "gone"], ["kept", "gone", "optin"], ["optin"])
    lock32 = f"{E.OVERLAY}/.obsidian/plugins.lock.json"
    ok(
        "E32-settings-and-a-pin-of-a-plugin-the-release-does-not-enable-are-findings-opt-in-is-not",
        [(k, p) for k, p, _ in f32] == [("OVERLAY-PLUGIN-UNLISTED", f"{plug}/gone/"), ("LOCK-PIN-UNLISTED", lock32)]
        and "'gone'" in f32[-1][2],
        f32,
    )
    f33 = plugin_fixture(["kept", "nopin"], ["kept", "nopin"], ["kept"], [])
    ok(
        "E33-settings-of-a-plugin-no-pin-installs-are-a-finding",
        [(k, p) for k, p, _ in f33] == [("OVERLAY-PLUGIN-UNPINNED", f"{plug}/nopin/")],
        f33,
    )
    ok("E34-listed-pinned-plugins-are-clean", plugin_fixture(["kept"], ["kept"], ["kept"], []) == [])

    # ---- S9 R4: the manifest's `core:` key (E-C1..E-C5 on fixtures; E-C6 on the real build below)
    def core_fixture(files: dict, overlay: dict | None = None, core: dict | None = None) -> Path:
        """A fixture vault with a `core` copy rule first, the scripts copied, everything else dropped."""
        rules = [
            {"id": "core", "action": "copy", "from_core": "identical"},
            {"id": "scripts", "action": "copy", "prefix": "AI-Agent/scripts/"},
            {"id": "rest", "action": "drop", "prefix": ""},
        ]
        d = fixture(rules, list(files), overlay=list(overlay or {}))
        man = yaml.safe_load((d / E.MANIFEST).read_text(encoding="utf-8"))
        man["core"] = core or {"identical": ["AGENTS.md"]}
        man["privacy_denylist"] = ["PRIVATE_CORP_99"]
        (d / E.MANIFEST).write_text(yaml.safe_dump(man, allow_unicode=True), encoding="utf-8")
        for rel, body in files.items():
            (d / rel).write_text(body, encoding="utf-8")
        for rel, body in (overlay or {}).items():
            (d / E.OVERLAY / rel).write_text(body, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=d, check=True)
        return d

    def core_gates(d: Path) -> list[tuple[str, str]]:
        """(gate, path) of the plan's CORE-* findings."""
        return [(g, p) for g, p, _ in E.build_plan(d)["findings"] if g.startswith("CORE-")]

    door = "# Door\n\nRun `AI-Agent/scripts/state.py`.\n"
    state = {"AI-Agent/scripts/state.py": "x = 1\n"}
    _c1 = core_fixture({"AGENTS.md": door, **state}, overlay={"AGENTS.md": "o\n"})
    _c1rc = cli(_c1, "--check").returncode
    ok("E-C1-an-identical-core-path-in-the-overlay-blocks-the-check",
       ("CORE-OVERLAY", "AGENTS.md") in core_gates(_c1) and _c1rc == 1, (core_gates(_c1), _c1rc))
    _c1r = core_fixture({"AGENTS.md": door, **state}, overlay={"AGENTS.md": "o\n"},
                        core={"identical": ["AGENTS.md"], "retired_overlay": ["AGENTS.md"]})
    _c1rf = E.classify(_c1r)["files"].get("AGENTS.md")
    ok("E-C1b-a-retired-overlay-copy-stays-on-disk-and-the-owner-file-is-copied",
       _c1rf == ("copy", "core", "") and core_gates(_c1r) == [], (_c1rf, core_gates(_c1r)))
    _c2 = core_fixture({"AGENTS.md": "# Door\n\nAsk the Private_Corp_99 desk.\n"})
    ok("E-C2-an-identical-core-file-with-a-denylist-term-is-CORE-PRIVATE",
       core_gates(_c2) == [("CORE-PRIVATE", "AGENTS.md")], core_gates(_c2))
    _var = {"identical": ["AGENTS.md"], "variant": {"AI-Agent/handoff.md": 2}}
    _c3 = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/handoff.md": "a\nb\nc\nd\n"},
                       overlay={"AI-Agent/handoff.md": "a\nB\nc\nd\n"}, core=_var)
    _c3b = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/handoff.md": "a\nb\nc\nd\n"},
                        overlay={"AI-Agent/handoff.md": "a\nB\nc\nd\ne\n"}, core=_var)
    ok("E-C3-a-variant-at-its-number-passes-and-one-line-over-is-CORE-DRIFT",
       core_gates(_c3) == [] and core_gates(_c3b) == [("CORE-DRIFT", "AI-Agent/handoff.md")],
       (core_gates(_c3), core_gates(_c3b)))
    _own = "# Owner\n\n- name (what should I call you?): Sam\n- reply language: English\n"
    _vo = {"identical": ["AGENTS.md"], "values_only": ["AI-Agent/owner.md"]}
    _c4 = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/owner.md": _own},
                       overlay={"AI-Agent/owner.md": _own.replace("reply language", "answer language")}, core=_vo)
    _asked = _own.replace("Sam", "(ask)").replace("English", "(ask)")
    _c4b = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/owner.md": _own},
                        overlay={"AI-Agent/owner.md": _asked}, core=_vo)
    ok("E-C4-a-renamed-owner-key-is-CORE-KEYS-and-values-alone-are-not",
       core_gates(_c4) == [("CORE-KEYS", "AI-Agent/owner.md")] and core_gates(_c4b) == [],
       (core_gates(_c4), core_gates(_c4b)))
    _c4c = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/owner.md": _own},
                        overlay={"AI-Agent/owner.md": _own.replace("call you?", "call you, or your team?")}, core=_vo)
    _c4d = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/owner.md": _own},
                        overlay={"AI-Agent/owner.md": _own.replace("- reply language: English\n", "")}, core=_vo)
    _c4e = core_fixture({"AGENTS.md": "# Door\n", "AI-Agent/owner.md": _own},
                        overlay={"AI-Agent/owner.md": _own + "- file language: English\n"}, core=_vo)
    ok("E-C4b-another-hint-is-no-CORE-KEYS", core_gates(_c4c) == [], core_gates(_c4c))
    ok("E-C4c-a-dropped-key-is-CORE-KEYS", core_gates(_c4d) == [("CORE-KEYS", "AI-Agent/owner.md")], core_gates(_c4d))
    ok("E-C4d-an-added-key-is-CORE-KEYS", core_gates(_c4e) == [("CORE-KEYS", "AI-Agent/owner.md")], core_gates(_c4e))
    _c5 = core_fixture({"AGENTS.md": door, **state})
    _c5rc = cli(_c5, "--check").returncode
    _c5t = core_fixture({"AGENTS.md": door + "Then `AI-Agent/scripts/fetcher.py <url>`.\n", **state})
    ok("E-C5-a-clean-fixture-has-no-core-finding-and-exits-0", core_gates(_c5) == [] and _c5rc == 0,
       (core_gates(_c5), _c5rc))
    ok("E-C5b-a-door-naming-a-path-the-release-does-not-ship-is-CORE-TOOL",
       core_gates(_c5t) == [("CORE-TOOL", "AGENTS.md")], core_gates(_c5t))

    # ---- T07: the manifest says what may ship from the owner's work folders
    def manifest_error(change: object) -> str:
        d = fixture([{"id": "readme", "action": "copy", "path": "README.md"}], ["README.md"])
        man = yaml.safe_load((d / E.MANIFEST).read_text(encoding="utf-8"))
        change(man)
        (d / E.MANIFEST).write_text(yaml.safe_dump(man), encoding="utf-8")
        try:
            E.load_manifest(d)
        except E.ExportError as e:
            return str(e)
        return ""

    for key in ("work_folder_allow", "work_file_same"):
        err = manifest_error(lambda m, k=key: m.pop(k))
        ok(f"W4-a-manifest-without-{key}-is-refused", key in err, err)
        err = manifest_error(lambda m, k=key: m.update({k: [""]}))
        ok(f"W4-an-empty-entry-of-{key}-is-refused", key in err, err)
    for rid in ("work-folders", "private-layer"):
        err = manifest_error(lambda m, r=rid: m.update(rules=[x for x in m["rules"] if x["id"] != r]))
        ok(f"W4-a-manifest-without-the-rule-{rid}-is-refused", rid in err, err)

    # ---- T07 conditions 1 to 5: a file under a work folder ships only when the list names it
    keep_readme = {"id": "readme", "action": "copy", "path": "README.md"}
    rest = {"id": "rest", "action": "drop", "prefix": ""}

    def planted(overlay: tuple = (), rules: tuple = (), files: tuple = (), **kw: object) -> Path:
        return fixture([*rules, keep_readme, rest], ["README.md", *files], overlay=overlay, **kw)

    def found(d: Path, *kinds: str) -> list:
        try:
            findings = E.build_plan(d)["findings"]
        except E.ExportError as e:
            return [("EXPORT-ERROR", str(e))]
        return [(g, p) for g, p, _ in findings if g in kinds]

    wf = "WORK-FOLDER"
    r = found(planted(overlay=("01-Projects/a.md",)), wf)
    ok("W1-an-unnamed-file-under-a-work-folder-is-a-finding", r == [(wf, "01-Projects/a.md")], r)
    r = found(planted(overlay=("01-Projects/a.md",), allow=("01-Projects/a.md",)), wf, "WORK-FOLDER-ALLOW")
    ok("W1b-the-same-file-on-the-list-is-none", r == [], r)
    for folder in GUARDED:
        r = found(planted(overlay=(folder + "planted.md",)), wf)
        ok(f"W2-{folder}-is-guarded", r == [(wf, folder + "planted.md")], r)
    r = found(planted(overlay=("Templates/x.md",)), wf)
    ok("W3-in-by-the-overlay", r == [(wf, "Templates/x.md")], r)
    up = {"id": "up", "action": "copy", "path": "02-Areas/a.md"}
    r = found(planted(files=("02-Areas/a.md",), rules=(up,)), wf)
    ok("W3-in-by-a-copy-rule-above-the-drop-rule", r == [(wf, "02-Areas/a.md")], r)
    core = {"identical": ["AGENTS.md", "01-Projects/a.md"]}
    r = found(core_fixture({"AGENTS.md": "# Door\n", "01-Projects/a.md": "work\n"}, core=core), wf)
    ok("W3-in-by-an-identical-core-file", r == [(wf, "01-Projects/a.md")], r)
    r = found(planted(allow=("Templates/gone.md",)), "WORK-FOLDER-ALLOW")
    ok("W4-an-entry-no-file-ships-is-a-finding", r == [("WORK-FOLDER-ALLOW", "Templates/gone.md")], r)
    r = found(planted(overlay=("01-projects/x.md",)), wf)
    ok("W5-the-folder-in-another-case-is-guarded", r == [(wf, "01-projects/x.md")], r)
    r = found(planted(overlay=("01-Projects/a b.md",)), wf)
    ok("W5-a-name-with-a-space-is-reported", r == [(wf, "01-Projects/a b.md")], r)
    arabic = "01-Projects/" + chr(0x645) + chr(0x644) + ".md"
    r = found(planted(overlay=(arabic,)), wf, "ARABIC-PATH")
    ok("W5-an-arabic-name-gets-both-findings", sorted(r) == [("ARABIC-PATH", arabic), (wf, arabic)], r)
    more = {"id": "work-folders", "action": "drop", "prefixes": ["01-Projects/", "Diary/"]}
    r = found(planted(overlay=("Diary/x.md",), rules=(more,)), wf)
    ok("W5-a-prefix-added-to-the-rule-is-guarded", r == [(wf, "Diary/x.md")], r)

    # ---- T07 condition 6: the same bytes as a work file, wherever they land
    note = b"the plan of the owner\nsecond line\n"

    def put(base: Path, rel: str, data: bytes) -> None:
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_bytes(data)

    def work(rel: str = "01-Projects/note.md", data: bytes = note, track: bool = True, **kw: object) -> Path:
        d = planted(**kw)
        put(d, rel, data)
        if track:
            subprocess.run(["git", "add", "-A"], cwd=d, check=True)
        return d

    def ship(d: Path, rel: str, data: bytes = note) -> None:
        put(d / E.OVERLAY, rel, data)

    def copies(d: Path) -> list:
        try:
            findings = E.build_plan(d)["findings"]
        except E.ExportError as e:
            return [("EXPORT-ERROR", str(e))]
        return [(p, why) for g, p, why in findings if g == "WORK-FILE-COPY"]

    def both(d: Path, shipped: str, source: str = "01-Projects/note.md") -> None:
        r = copies(d)
        ok(f"W6-{label}", [p for p, _ in r] == [shipped] and source in r[0][1], r)

    for label, rel in (
        ("a-copy-under-docs", "docs/x.md"),
        ("a-copy-in-a-new-top-folder", "Daily/x.md"),
        ("a-copy-in-a-skill-folder", "AI-Agent/skills/s/SKILL.md"),
    ):
        d = work()
        ship(d, rel)
        both(d, rel)
    page = "03-Resources/Idea-Garden.md"
    d = work(allow=(page,))
    ship(d, page)
    label = "a-copy-over-an-allowed-path"
    both(d, page)
    d = work()
    ship(d, "docs/x.md", note.replace(b"\n", b"\r\n"))
    label = "a-copy-with-crlf-line-ends"
    both(d, "docs/x.md")
    blob = bytes(range(256))
    d = work("Attachments/pic.png", blob)
    ship(d, "docs/pic.png", blob)
    label = "a-binary-file"
    both(d, "docs/pic.png", "Attachments/pic.png")
    d = work(track=False)
    ship(d, "docs/x.md")
    label = "a-copy-of-a-work-file-that-is-not-committed"
    both(d, "docs/x.md")
    d = work("02-Areas/x.secret.md", track=False)
    put(d, ".gitignore", b"*.secret.md\n")
    ship(d, "docs/x.md")
    label = "a-copy-of-a-note-that-git-ignores"
    both(d, "docs/x.md", "02-Areas/x.secret.md")
    d = work("01-Projects/p/note.md", track=False)
    subprocess.run(["git", "init", "-q"], cwd=d / "01-Projects/p", check=True)
    ship(d, "docs/x.md")
    label = "a-copy-of-a-note-of-a-nested-repository"
    both(d, "docs/x.md", "01-Projects/p/note.md")
    d = work("01-Projects/empty.md", b"")
    ship(d, "docs/x.md", b"")
    ok("W6-an-empty-file-gives-none", copies(d) == [], copies(d))
    d = planted()
    ship(d, "docs/a.md", b"a shared page\n")
    (d / "01-Projects").mkdir()
    (d / "01-Projects/link.md").symlink_to(d / E.OVERLAY / "docs/a.md")
    ok("W6-a-link-under-a-work-folder-at-a-shipped-file-gives-none", copies(d) == [], copies(d))

    def installed(files: dict) -> Path:
        """A work project that is a release install: its manifest lists `files` with the hash of the bytes given."""
        d = planted()
        app = d / "01-Projects/app"
        app.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=app, check=True)
        listed = {rel: {"sha256": hashlib.sha256(data).hexdigest()} for rel, data in files.items()}
        put(app, "release_manifest.json", json.dumps({"files": listed}).encode())
        return d

    page_bytes = b"a published page\n"
    d = installed({"docs/page.md": page_bytes})
    put(d, "01-Projects/app/docs/page.md", page_bytes)
    put(d, "01-Projects/app/.vault-release/base/docs/page.md", page_bytes)
    ship(d, "docs/page.md", page_bytes)
    ok("W6-a-file-the-installs-own-manifest-lists-gives-none", copies(d) == [], copies(d))
    put(d, "01-Projects/app/docs/page.md", page_bytes + b"!")
    ship(d, "docs/page.md", page_bytes + b"!")
    label = "the-same-installed-file-with-one-byte-changed"
    both(d, "docs/page.md", "01-Projects/app/docs/page.md")
    lines, bom = b"one\ntwo", b"\xef\xbb\xbf"
    listed_as = {"newline": lines + b"\n", "bare": lines, "crlf": b"one\r\ntwo\r\n", "bom": bom + lines + b"\n"}
    for name, listed in listed_as.items():
        for end, now in {**listed_as, "more-newlines": lines + b"\n\n", "a-space": lines + b" "}.items():
            d = installed({"docs/page.md": listed})
            put(d, "01-Projects/app/docs/page.md", now)
            ship(d, "docs/page.md", listed)
            ok(f"W6-an-installed-file-listed-as-{name}-that-ends-as-{end}-gives-none", copies(d) == [], copies(d))
    d = installed({"docs/page.md": lines + b"\n"})
    put(d, "01-Projects/app/docs/page.md", b"one\ntwO")
    ship(d, "docs/page.md", b"one\ntwO\n")
    label = "an-installed-file-with-a-letter-and-its-end-changed"
    both(d, "docs/page.md", "01-Projects/app/docs/page.md")
    own = (("docs/x.md", "01-Projects/note.md"),)
    d = work(same=own)
    ship(d, "docs/x.md")
    ok("W6-a-named-shipped-path-gives-none", copies(d) == [], copies(d))
    d = work(same=own)
    ship(d, "docs/x.md", b"no longer equal\n")
    r = found(d, "WORK-FILE-COPY", "WORK-FILE-SAME-STALE")
    ok("W6-a-named-path-that-stopped-being-equal-gives-none", r == [], r)
    r = found(work(same=(("docs/gone.md", "01-Projects/note.md"),)), "WORK-FILE-SAME-STALE")
    ok("W6-an-entry-the-release-no-longer-ships-is-stale", r == [("WORK-FILE-SAME-STALE", "docs/gone.md")], r)

    # ---- T07 after the test: a pair names the one work file a shipped path may equal
    def names(r: list, shipped: str, *sources: str) -> bool:
        return [p for p, _ in r] == [shipped] and all(s in r[0][1] for s in sources)

    d = work(same=(("docs/x.md", "01-Projects/other.md"),))
    put(d, "01-Projects/other.md", b"another page\n")
    ship(d, "docs/x.md")
    r = copies(d)
    ok("W9-a-named-path-holding-another-notes-bytes", names(r, "docs/x.md", "01-Projects/note.md"), r)
    twins = ("01-Projects/note.md", "02-Areas/second.md")
    for named, other in (twins, twins[::-1]):
        d = work(same=(("docs/x.md", named),))
        put(d, "02-Areas/second.md", note)
        ship(d, "docs/x.md")
        r = copies(d)
        ok(f"W9-every-work-file-with-the-bytes-counts-{other}", names(r, "docs/x.md", other), r)
    d = work(same=(("docs/x.md", twins[0]), ("docs/x.md", twins[1])))
    put(d, twins[1], note)
    ship(d, "docs/x.md")
    ok("W9-one-entry-names-both-work-files", copies(d) == [], copies(d))
    d = work(same=(("docs/x.md", "01-Projects/gone.md"), ("docs/x.md", twins[0])))
    ship(d, "docs/x.md")
    ok("W9-a-named-work-file-that-is-not-on-disk-is-no-finding", copies(d) == [], copies(d))
    one = {"shipped": "docs/x.md", "work": [twins[0]]}
    for label, bad in (
        ("a-path-alone", ["docs/x.md"]),
        ("no-work-files", [{"shipped": "docs/x.md"}]),
        ("an-empty-list", [{"shipped": "docs/x.md", "work": []}]),
        ("an-empty-work-file", [{"shipped": "docs/x.md", "work": [""]}]),
        ("a-work-file-outside-a-list", [{"shipped": "docs/x.md", "work": twins[0]}]),
        ("no-shipped-path", [{"work": [twins[0]]}]),
        ("one-shipped-path-twice", [one, one]),
    ):
        err = manifest_error(lambda m, e=bad: m.update(work_file_same=e))
        ok(f"W9-a-bad-entry-is-refused-{label}", "work_file_same" in err, err)

    # ---- T07 after the test: an install sets a file aside for its own path only
    d = installed({"docs/page.md": page_bytes})
    put(d, "01-Projects/app/docs/page.md", page_bytes)
    ship(d, "docs/x.md", page_bytes)
    r = copies(d)
    ok("W10-a-listed-file-under-another-shipped-path", names(r, "docs/x.md", "01-Projects/app/docs/page.md"), r)
    d = installed({"docs/page.md": page_bytes})
    put(d, "01-Projects/app/.vault-release/base/docs/page.md", page_bytes)
    ship(d, "docs/page.md", page_bytes)
    ok("W10-a-merge-base-counts-as-its-own-path", copies(d) == [], copies(d))
    ship(d, "docs/x.md", page_bytes)
    r = copies(d)
    ok("W10-a-merge-base-under-another-shipped-path", names(r, "docs/x.md", ".vault-release/base/docs/page.md"), r)

    # ---- T07 after the test: rules that had no test, and a file that cannot be read
    d = work("01-projects/note.md")
    ship(d, "docs/x.md")
    r = copies(d)
    ok("W11-a-work-folder-on-disk-in-another-case", names(r, "docs/x.md", "01-projects/note.md"), r)
    d = planted(files=("docs/a.md",), rules=({"id": "a", "action": "copy", "path": "docs/a.md"},))
    (d / "01-Projects").mkdir()
    shutil.move(d / "docs", d / "01-Projects/d")
    (d / "docs").symlink_to(d / "01-Projects/d")
    r = found(d, "LINK-SHIPPED")
    ok("W11-a-link-in-a-parent-folder-of-a-shipped-file", r == [("LINK-SHIPPED", "docs/a.md")], r)
    d = planted()
    listed = {"docs/page.md": {"sha256": hashlib.sha256(page_bytes).hexdigest()}}
    put(d, "01-Projects/app/release_manifest.json", json.dumps({"files": listed}).encode())
    put(d, "01-Projects/app/docs/page.md", page_bytes)
    ship(d, "docs/page.md", page_bytes)
    r = copies(d)
    ok("W11-a-folder-without-git-sets-nothing-aside", names(r, "docs/page.md", "01-Projects/app/docs/page.md"), r)

    def refused(d: Path, owner: object, attr: str, target: Path) -> str:
        """The export's message when `owner.attr` is denied on `target`, as the system denies it."""
        real = getattr(owner, attr)

        def denied(path: object = ".", *a: object, **kw: object) -> object:
            if Path(path) == target:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *a, **kw)

        setattr(owner, attr, denied)
        try:
            E.build_plan(d)
        except (E.ExportError, OSError) as e:
            return f"{type(e).__name__}: {e}"
        finally:
            setattr(owner, attr, real)
        return ""

    d = work("01-Projects/locked/note.md")
    err = refused(d, os, "scandir", d / "01-Projects/locked")
    ok("W11-a-work-folder-that-cannot-be-read", err.startswith("ExportError") and "locked" in err, err)
    d = work("01-Projects/locked.md")
    err = refused(d, Path, "read_bytes", d / "01-Projects/locked.md")
    ok("W11-a-work-file-that-cannot-be-read", err.startswith("ExportError") and "01-Projects/locked.md" in err, err)

    # ---- T07 after the test: a byte-order mark and white space at the end change nothing
    bom = b"\xef\xbb\xbf"
    for label, mine, shipped_bytes in (
        ("a-blank-line-added", note, note + b"\n"),
        ("spaces-added-at-the-end", note, note + b"  \t\n"),
        ("the-last-line-break-removed", note, note.rstrip()),
        ("a-byte-order-mark-added", note, bom + note),
        ("a-byte-order-mark-removed", bom + note, note),
    ):
        d = work(data=mine)
        ship(d, "docs/x.md", shipped_bytes)
        r = copies(d)
        ok(f"W12-{label}", names(r, "docs/x.md", "01-Projects/note.md"), r)

    # ---- T07 condition 7: a link among the files that ship
    d = work()
    (d / E.OVERLAY / "docs").mkdir(parents=True, exist_ok=True)
    (d / E.OVERLAY / "docs/link.md").symlink_to(d / "01-Projects/note.md")
    f7 = found(d, "LINK-SHIPPED")
    holder = Path(tempfile.mkdtemp(prefix="export-out-"))
    tmps.append(holder)
    try:
        E.write_release(d, holder / "tree")
        raised = False
    except E.ExportError:
        raised = True
    leaked = [p for p in holder.rglob("*") if p.is_file() and note in p.read_bytes()]
    ok("W7-a-link-that-ships-is-a-finding-and-nothing-is-written",
       f7 == [("LINK-SHIPPED", "docs/link.md")] and raised and not leaked, (f7, raised, leaked))

    # ---- T07 condition 8: the second gate is connected to the build
    d = planted(
        overlay=("AI-Agent/scripts/derive_live_arch.py", "VERSION", "CHANGELOG.md", "01-Projects/planted.md")
    )
    put(d / E.OVERLAY, "AI-Agent/scripts/derive_live_arch.py", b"print('ok')\n")
    put(d / E.OVERLAY, "VERSION", b"1.0.0\n")
    put(d / E.OVERLAY, "CHANGELOG.md", b"## [1.0.0] - 2026-01-01\n")
    ready = ("AI-Agent/scripts/derive_live_arch.py", "VERSION", "01-Projects/planted.md")
    holder = Path(tempfile.mkdtemp(prefix="export-out-"))
    tmps.append(holder)
    seed, E.seed_tree = E.seed_tree, lambda root, out, date: []  # the state files need a real release tree
    try:
        plan = {"findings": [], "files": {p: ("overlay", "overlay", "") for p in ready}}
        res = E.write_release(d, holder / "tree", plan)
    finally:
        E.seed_tree = seed
    r = [(g, p) for g, p, _ in res["findings"] if g == "work-folder"]
    ok("W8-write_release-reports-a-work-folder-file-in-the-tree", r == [("work-folder", "01-Projects/planted.md")],
       res["findings"])
    try:
        E.check_tree(holder / "tree")
        refused = False
    except TypeError:
        refused = True
    ok("W8-check_tree-cannot-be-called-without-the-two-lists", refused)

    # ---- the real manifest against the real vault
    if not (REAL / E.MANIFEST).is_file():
        print("EXPORT-RELEASE-TESTS SKIP: no export manifest here (this is not the mother vault)")
        sys.exit(77)
    real = E.build_plan(REAL)
    ok("R01-every-tracked-file-of-the-vault-is-classified", real["findings"] == [] and not [f for f in real["findings"] if f[0] == "UNCLASSIFIED"], real["findings"][:3])
    ok("R02-the-counts-add-up-to-the-total", sum(real["counts"].values()) == real["total"] and set(real["counts"]) <= set(E.ACTIONS))
    ok("R03-nothing-private-ships-by-copy", not [p for p, (a, rid, _) in real["files"].items() if a == "copy" and (p.startswith(("01-Projects/", "02-Areas/", "04-Archive/", "04-Archive/agent-research-2026-10/", "AI-Agent/state/")) or 0x600 <= ord(max(p)) <= 0x6FF)])
    man = E.load_manifest(REAL)
    folders = E.guarded_folders(man)
    shipped = {p: a for p, (a, _, _) in real["files"].items() if a != "drop"}
    under = sorted(p for p in shipped if E.under_guard(p, folders))
    ok("R03b-the-list-is-the-shipped-paths-under-the-work-folders", under == sorted(man["work_folder_allow"]),
       sorted(set(under) ^ set(man["work_folder_allow"])))
    twins = E.unnamed_twins(REAL, man, real["files"])
    ok("R03c-every-shipped-file-equal-to-a-work-file-is-named", twins == {}, twins)
    ok("R03d-the-fixtures-guard-the-folders-of-the-real-manifest", sorted(GUARDED) == sorted(folders), folders)
    ok("R04-no-stale-rule-remains", E.classify(REAL)["unused_rules"] == [], E.classify(REAL)["unused_rules"])
    copied = {p for p, (a, _, _) in real["files"].items() if a == "copy"}
    ok("R05-the-packaging-files-are-copied", {"pyproject.toml", "uv.lock", "setup.sh", "src/stratum_cli/main.py"} <= copied)
    sanitized = {p for p, (a, _, _) in real["files"].items() if a in ("sanitize", "derive")}
    import re as _r6
    _ov = int(_r6.search(r"^\s*tools:\s+(\d+)", (REAL / "AI-Agent" / "release-overlay" / "AI-Agent" / "schema" / "consumer-map.yaml").read_text(encoding="utf-8"), _r6.M).group(1))
    ok("R06-the-release-tool-scripts-are-all-present-except-the-deferred-one", real["tools"]["built"] == real["tools"]["declared"] == _ov >= 32, (real["tools"], _ov))
    kept = {p for p, (a, rid, _) in real["files"].items() if rid in ("scripts-keep", "schema-keep")}
    ok("R07-no-mother-only-tool-is-kept", not [p for p in kept if p.rsplit("/", 1)[1][:-3] in ("arch_rules", "club_rules", "impact", "radar_state", "cost", "norm_v1", "claim_gate", "system_architect_engine")])
    ok("R08-the-dropped-skills-are-dropped", all(real["files"][p][0] == "drop" for p in real["files"] if p.startswith(("AI-Agent/skills/arch-", "AI-Agent/skills/card-forge", "AI-Agent/skills/club-radar", "AI-Agent/skills/contest-sprint")) and not p.startswith(E.OVERLAY)))
    _ov_skills = [p for p, (a, _, _) in real["files"].items()
                  if a == "overlay" and p.startswith("AI-Agent/skills/") and p.endswith("SKILL.md")]
    ok("R09-the-twenty-skills-ship-from-the-overlay", len(_ov_skills) == 20, len(_ov_skills))
    ok("R10-secrets-and-local-state-never-ship", not [p for p, (a, _, _) in real["files"].items() if a != "drop" and any(x in p for x in ("workspace", "diagnostic.log", "mcp-tools-istefox/data.json", "vault-index.sqlite3", "askpass", ".trash"))
                                                      and a not in ("derive",)])
    # ---- the whole build, end to end (mother vault only)
    e2e = Path(tempfile.mkdtemp(prefix="export-e2e-"))
    tmps.append(e2e)
    shutil.rmtree(e2e)
    _cwd11 = os.getcwd()
    os.chdir(e2e.parent)  # M14: the build goes to a relative out, as `--write --out rel/dir` passes it
    try:
        res = E.write_release(REAL, Path(e2e.name) / "tree")
    except E.ExportError as exc:
        res = {"findings": [("ExportError", "", str(exc)[-300:])]}
    finally:
        os.chdir(_cwd11)
    ok("R11-a-full-build-passes-every-tree-gate", res["findings"] == [], res["findings"][:3])
    ok("R11b-a-relative-out-builds-the-whole-tree", (e2e / "tree/release_manifest.json").is_file(), res["findings"][:1])
    man = json.loads((e2e / "tree/release_manifest.json").read_text(encoding="utf-8"))
    ok("R12-the-manifest-hashes-match-the-built-files", all(hashlib.sha256((e2e / "tree" / r).read_bytes()).hexdigest() == m["sha256"] for r, m in man["files"].items()), len(man["files"]))
    _state12 = {f.name for f in (e2e / "tree/AI-Agent/state").iterdir()}
    _rows12 = (e2e / "tree/AI-Agent/state/injection-log.jsonl").read_text(encoding="utf-8").splitlines()
    ok("R12b-the-injection-log-has-its-two-opening-rows-and-no-lock-file-ships",
       [json.loads(r)["kind"] for r in _rows12] == ["static_childhood", "decision_batch"]
       and not [n for n in _state12 if n.endswith(".jsonl.lock")], (len(_rows12), sorted(_state12)))
    _man_real = E.load_manifest(REAL)
    _ident = E.core_lists(_man_real)["identical"]
    _tampered = e2e / "tampered"
    _tampered.mkdir()
    (_tampered / _ident[0]).write_text("not the owner's door\n", encoding="utf-8")
    _same = [p for p in _ident if (e2e / "tree" / p).read_bytes() == (REAL / p).read_bytes().replace(b"\r\n", b"\n")]
    ok("E-C6-every-identical-core-file-is-built-byte-equal-to-the-owner-file",
       _ident and _same == _ident and E.core_differs(REAL, e2e / "tree", _man_real) == []
       and [g for g, _, _ in E.core_differs(REAL, _tampered, _man_real)][:1] == ["CORE-DIFFERS"],
       (_ident, _same))
    ok("R13-the-tree-is-a-git-repo-with-the-hook-wired-and-nothing-committed", subprocess.run(["git", "config", "core.hooksPath"], cwd=e2e / "tree", capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip() == ".githooks"
       and subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=e2e / "tree", capture_output=True).returncode != 0)
    crlf = [f.relative_to(e2e / "tree").as_posix() for f in (e2e / "tree").rglob("*") if f.is_file() and ".git" not in f.relative_to(e2e / "tree").parts
            and (f.suffix.lower() in (E.TEXT_EXT | {".cmd", ".bat", ".ps1", ".toml"}) or f.name in E.TEXT_NAMES) and b"\r\n" in f.read_bytes()]
    ok("R15-the-release-is-LF-everywhere", crlf == [], crlf[:5])
    gate = subprocess.run([str(e2e / "tree/AI-Agent/vault-python"), str(e2e / "tree/AI-Agent/scripts/audit.py"), "--ratchet"], cwd=e2e / "tree", capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={k: v for k, v in os.environ.items() if k != "VAULT"})
    ok("R14-the-built-tree-passes-its-own-commit-gate", gate.returncode == 0 and "GATE CLEAR blocking=0" in gate.stdout, "\n".join(l for l in (gate.stdout + gate.stderr).splitlines() if l.startswith(("error", "GATE")))[-400:])

    _arc17 = E.build_archives(e2e / "tree", e2e / "dist")
    _pkg17 = cli(e2e / "tree", "--package", "--dist", str(e2e / "dist2"))
    ok("R17-package-succeeds-under-the-base-zip-cap-with-budget-breakdown",
       _arc17["bytes"]["base.zip"] <= E.BASE_ZIP_MAX_BYTES and _arc17["dir_bytes"]["AI-Agent/state"] <= 256 * 1024
       and "AI-Agent/scripts" in _arc17["dir_bytes"] and _pkg17.returncode == 0,
       (_arc17, _pkg17.returncode, _pkg17.stderr[-200:]))
    _cap17, _said17 = E.BASE_ZIP_MAX_BYTES, []
    for _cap in (_arc17["bytes"]["base.zip"], _arc17["bytes"]["base.zip"] - 1):   # exactly at the cap, one byte over
        E.BASE_ZIP_MAX_BYTES = _cap
        try:
            E.build_archives(e2e / "tree", e2e / "dist17")
            _said17.append("built")
        except E.ExportError as _e17:
            _said17.append(str(_e17))
    E.BASE_ZIP_MAX_BYTES = _cap17
    ok("R17b-a-base-zip-one-byte-over-the-cap-is-refused-and-one-at-the-cap-is-built",
       _said17[0] == "built" and _said17[1].startswith("base.zip is ") and " over the " in _said17[1], _said17)

    import upgrade_core as _UC
    _inst18 = _UC.read_installed(e2e / "tree")
    _ops18 = (e2e / "tree/AI-Agent/operations.md").read_text(encoding="utf-8")
    _runs18 = (e2e / "tree/AI-Agent/last-runs.md").read_text(encoding="utf-8")
    shutil.copytree(e2e / "tree", e2e / "v1")
    shutil.copytree(e2e / "tree", e2e / "v2")
    _hf1 = e2e / "v1/AI-Agent/handoff.md"
    _hf1.write_text(_hf1.read_text(encoding="utf-8") + "\nLocal owner note line\n", encoding="utf-8")
    _hf2 = e2e / "v2/AI-Agent/handoff.md"
    _hf2.write_text(_hf2.read_text(encoding="utf-8").replace("\n# ", "\nUpstream Banner Line\n\n# ", 1), encoding="utf-8")
    (e2e / "v2/VERSION").write_text("9.9.9\n", encoding="utf-8")
    E.write_manifest(e2e / "v2")
    _p18 = _UC.plan(e2e / "v1", _UC.Source.from_dir(e2e / "v2"), _UC.read_installed(e2e / "v1"))
    ok("R18-upgrade-state-and-clean-seeds-enable-three-way-merge",
       _inst18 is not None and _inst18["version"] == man["version"]
       and (e2e / "tree/.vault-release/base/AI-Agent/handoff.md").is_file()
       and _ops18.count("`") % 2 == 0 and "## Operations" in _ops18 and "## Runs" in _runs18
       and not _p18["conflicts"]
       and any(k == "update" and r == "AI-Agent/handoff.md" and "merged" in info for k, r, _, info in _p18["acts"]),
       (_inst18 and _inst18["version"], _p18["conflicts"], [x[:2] + (x[3],) for x in _p18["acts"] if x[1] == "AI-Agent/handoff.md"]))

    _st19 = subprocess.run(["git", "ls-files", "--stage"], cwd=e2e / "tree", capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.splitlines()
    _m19 = {ln.split("\t", 1)[1]: ln.split(" ", 1)[0] for ln in _st19 if "\t" in ln}
    _x19 = sorted(r for r, e in man["files"].items() if e.get("mode") == "755")
    ok("R19-every-manifest-755-file-is-100755-in-the-index-and-the-hook-is-among-them",
       ".githooks/pre-commit" in _x19 and set(_x19) >= set(E.EXECUTABLE_FILES)
       and all(_m19.get(r) == "100755" for r in _x19),
       {r: _m19.get(r) for r in _x19})
    _ins19 = json.loads((e2e / "tree/.vault-release/installed.json").read_text(encoding="utf-8"))
    ok("R19b-gitignore-ships-as-a-lines-merge-with-its-policy-recorded-and-a-base-copy",
       {k: man["files"][".gitignore"].get(k) for k in ("policy", "merge")} == {"policy": "merge", "merge": "lines"}
       and _ins19["policies"].get(".gitignore") == "lines" and (e2e / "tree/.vault-release/base/.gitignore").is_file(),
       (man["files"].get(".gitignore"), _ins19.get("policies", {}).get(".gitignore")))
    _gi19 = (e2e / "tree/.gitignore").read_text(encoding="utf-8").splitlines()
    # team_mode.py then adds only the two device logs
    ok("R19d-the-shipped-gitignore-holds-the-local-settings-and-the-watch-state",
       {"AI-Agent/owner.local.md", "AI-Agent/state/team-watch.json"} <= set(_gi19), _gi19[-6:])
    _tracked19 = set(_m19)
    ok("R19c-the-release-repository-tracks-installed-json-and-every-base-copy-though-gitignore-ignores-them",
       ".vault-release/installed.json" in _tracked19
       and all(f".vault-release/base/{r}" in _tracked19
               for r, p in _ins19["policies"].items() if p in ("merge", "lines")),
       sorted(r for r in _tracked19 if r.startswith(".vault-release/"))[:5])

    # SHW-T75: .gitignore hides the settings of plugins, and the release holds its nine all the same: in its repository,
    # in full.zip, and when a checkout of the tracked files is packed as ci.yml does
    _set75 = sorted(r for r in man["files"] if r.startswith(".obsidian/plugins/") and r.endswith("/data.json"))
    ok("R19e-the-release-repository-tracks-its-nine-plugin-settings-though-gitignore-ignores-them",
       len(_set75) == 9 and set(_set75) <= _tracked19 and "**/.obsidian*/plugins/*/data.json" in _gi19,
       sorted(set(_set75) - _tracked19))
    _co75 = e2e / "checkout75"
    for _rel75 in sorted(_tracked19):
        (_co75 / _rel75).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(e2e / "tree" / _rel75, _co75 / _rel75)
    subprocess.run(["git", "init", "-q"], cwd=_co75, check=True)
    subprocess.run(["git", "add", "-A", "-f"], cwd=_co75, check=True)
    _pk75 = cli(_co75, "--package", "--dist", str(e2e / "dist75"))
    _in75 = []
    if _pk75.returncode == 0:
        with _zf.ZipFile(e2e / "dist75/full.zip") as z:
            _in75 = sorted(n[n.index(".obsidian/"):] for n in z.namelist() if n.endswith("/data.json"))
    ok("R19f-a-checkout-of-the-release-packs-and-full-zip-has-the-nine", _in75 == _set75,
       (_pk75.returncode, _pk75.stderr[-300:], _in75))

    _deny20 = E.load_manifest(REAL).get("privacy_denylist") or []
    _p20d = Path(tempfile.mkdtemp(prefix="export-deny-"))
    tmps.append(_p20d)
    (_p20d / "leak.txt").write_text(f"leaked {_deny20[0]}\n", encoding="utf-8")
    _f20 = E.check_tree(_p20d, privacy_patterns=_deny20, **NOGUARD)
    ok("R20-manifest-privacy-denylist-catches-planted-leak", bool(_deny20) and any(g == "privacy" for g, _, _ in _f20), (_deny20[:3], _f20))

    # S14 F0: a member's first commit stages every file and passes the built tree's own hook (R14 above runs the audit
    # alone). A file that is still the release's asks for no suite. Those that the manifest does not list, itself and
    # the update's own records, ask for the broad set of the map. One changed tool brings its own suite back, and the
    # one that the map asks of every tool. That every suite passes on a built tree is shown elsewhere: run_tests.py in
    # the release's ci.yml runs them all, and the trial of used vaults runs them all in a hook.
    # On a copy, so the tree the other rows read stays uncommitted.
    _c14 = e2e / "first-commit"
    shutil.copytree(e2e / "tree", _c14, symlinks=True)
    _env14 = {k: v for k, v in os.environ.items() if k != "VAULT" and not k.startswith("GIT_")}

    def _commit14() -> tuple[int, set[str], list[str], list[str]]:
        """(exit code, suites that passed, lines of a failure, the LEFT OUT and MIXED lines) of a commit in the copy."""
        r = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "a save"],
            cwd=_c14, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env14, check=False,
        )
        out = (r.stdout + r.stderr).splitlines()
        bad = [ln[:160] for ln in out if ln.startswith(("FAIL ", "MISSING ", "TIMEOUT ", "COMPILE FAIL ", "BLOCK"))]
        words = [ln.split() for ln in out if ln.startswith("PASS ")]
        passed = {w[1].removesuffix("-tests") for w in words if len(w) > 1}
        return r.returncode, passed, bad, [ln[:160] for ln in out if ln.startswith(("LEFT OUT ", "MIXED "))]

    _docs14 = yaml.safe_load_all((_c14 / "AI-Agent/schema/consumer-map.yaml").read_text(encoding="utf-8"))
    _map14 = next(d["suites"] for d in _docs14 if d and "suites" in d)
    _broad14 = {s.strip().removesuffix("-tests") for s in _map14["fallback"].split(",")}
    _got14 = _commit14()
    ok("R14b-the-built-tree-first-commit-passes-and-runs-the-broad-set-alone",
       _got14[0] == 0 and len(_broad14) >= 3 and _got14[1] == _broad14 and not _got14[2]
       and len(_got14[3]) == 1 and _got14[3][0].startswith("LEFT OUT "), (_got14, sorted(_broad14)))
    _tool14 = "AI-Agent/scripts/large_attachments.py"
    with (_c14 / _tool14).open("a", encoding="utf-8", newline="") as _f14:
        _f14.write("# a member's own line\n")
    subprocess.run(["git", "add", _tool14], cwd=_c14, env=_env14, check=True)
    _got14 = _commit14()
    ok("R14c-a-changed-file-of-the-release-brings-its-suites-back",
       _got14[0] == 0 and _got14[1] == {"large_attachments", "cli_contract"} and _got14[2:] == ([], []), _got14)

finally:
    for t in tmps:
        shutil.rmtree(t, ignore_errors=True)

# the git commands on a built tree must not inherit a hook's GIT_INDEX_FILE (a hook sets it; the tree's own `git add -A` wrote into the commit's index)
_it = Path(tempfile.mkdtemp(prefix="exp-env-"))
try:
    (_it / "out").mkdir()
    (_it / "out" / "a.txt").write_text("x\n", encoding="utf-8")
    _idx = _it / "hook-index"
    os.environ["GIT_INDEX_FILE"] = str(_idx)
    try:
        E.init_repo(_it / "out")
        _names = E.tree_files(_it / "out")
    finally:
        del os.environ["GIT_INDEX_FILE"]
    _staged = subprocess.run(["git", "ls-files"], cwd=_it / "out", capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.split()
    ok("R16-init_repo-and-tree_files-ignore-an-inherited-GIT_INDEX_FILE", not _idx.exists() and _staged == ["a.txt"] and _names == ["a.txt"], (_idx.exists(), _staged, _names))
finally:
    shutil.rmtree(_it, ignore_errors=True)

failed = [r for r in R if not r[1]]
for name, passed, got in R:
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
print(f"EXPORT-RELEASE-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
