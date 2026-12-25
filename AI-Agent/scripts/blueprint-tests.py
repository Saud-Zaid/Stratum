# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for blueprint.py (Stratum-Harness S17 B0/B1): the conflict rules C1 to C24 of release/s17/s17-plan.md §3
that a unit test can reach, on throwaway vaults in a temporary folder (no network, no git, no owner path). The folder
is left in place (no deletion, stage rule): it lives under TMPDIR.
Usage: blueprint-tests"""

import datetime
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blueprint as B  # after the path insert: the engine is a sibling script

R = []
SEQ = []
TMP = Path(tempfile.mkdtemp(prefix="blueprint-tests-"))
SCHEMA = (
    "strict: true\nkeys:\n  status: {type: enum}\n  tags: {type: list}\n  type: {type: enum}\n"
    "  area: {type: string}\n  created: {type: date}\nclasses:\n  para: {optional: [status]}\n"
)
TEMPLATE = '---\ntype: note\narea: "[[{area}]]"\ntags:\n  - {tag}\n---\n\n# <% tp.file.title %>\n\n'
TEMPLATE += "## Question\n\n## Findings\n"
START = "---\ntype: area\ntags:\n  - area\ncreated: 2026-12-17\n---\n\n# {title}\n\nStart here.\n\n![[{view}]]\n"
VIEW = 'filters:\n  and:\n    - file.inFolder("{folder}")\nviews:\n  - type: table\n    name: All\n'
BP_SKILL = (
    "---\nname: bp-{name}\ndescription: The {name} pack.\ntags:\n  - ai-agent\n  - skill\n"
    "args:\n  input: a request\n  output: a note\n  consumer: the agent\n---\n\n# bp-{name}\n"
)
CORE = {"Templates/Project.md": "---\ntype: project\n---\n# Project\n", "AGENTS.md": "# Agents\n"}


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), str(got)[:300]))


def vault(name: str) -> Path:
    """A throwaway installed vault: the core files with a release manifest, a schema, a types.json and a core note."""
    v = TMP / name
    files = {}
    for rel, text in CORE.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text(text, encoding="utf-8", newline="")
        files[rel] = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "policy": "merge"}
    man = {"format_version": 1, "version": "1.0.0-beta.10", "files": files}
    (v / "release_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    (v / "AI-Agent/schema").mkdir(parents=True)
    (v / "AI-Agent/schema/frontmatter.yaml").write_text(SCHEMA, encoding="utf-8")
    (v / ".obsidian").mkdir()
    (v / ".obsidian/types.json").write_text(json.dumps({"types": {"zeta": "text", "tags": "tags"}}, indent=2) + "\n")
    (v / "00-Inbox").mkdir()
    (v / "00-Inbox/core-note.md").write_text("---\ntype: note\ntags:\n  - skill\n---\n# Core\n", encoding="utf-8")
    return v


def pack(
    name: str, version: str = "1.0.0", files: dict | None = None, keys: dict | None = None, **extra: object
) -> Path:
    """A pack folder under TMP/packs, its hashes sealed by the engine."""
    t = name.capitalize()
    if files is None:
        files = {
            f"Templates/{t}/Paper.md": TEMPLATE.format(area=t, tag=name),
            f"02-Areas/{t}/{t}.md": START.format(title=t, view=f"{t}s.base"),
            f"02-Areas/{t}/{t}s.base": VIEW.format(folder=f"03-Resources/{t}/Papers"),
            f"AI-Agent/skills/bp-{name}/SKILL.md": BP_SKILL.format(name=name),
        }
    keys = {"doi": "string", "language": "string"} if keys is None else keys
    SEQ.append(name)
    d = TMP / "packs" / f"{name}-{version}-{len(SEQ)}"
    for rel, text in files.items():
        (d / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / "files" / rel).write_text(text, encoding="utf-8", newline="")
    man = {
        "format": 1,
        "name": name,
        "version": version,
        "requires": ">=1.0.0-beta.10",
        "title": {"en": t},
        "summary": {"en": f"The {name} pack"},
        "license": "MIT",
        "folders": [f"02-Areas/{t}", f"03-Resources/{t}/Papers"],
        "files": {rel: {"policy": "replace" if "/skills/" in rel else "merge"} for rel in files},
        "schema": {"keys": {k: {"type": v} for k, v in keys.items()}, "classes": {"para": sorted(keys)}}
        if keys
        else {},
        "obsidian_types": {k: "multitext" if v == "list" else "text" for k, v in keys.items()},
    } | extra
    (d / "blueprint.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    B.seal(d)
    return d


def run(fn: object, *args: object, **kw: object) -> tuple[int, str]:
    lines = []
    rc = fn(*args, out=lambda s: lines.append(str(s)), **kw)
    return rc, "\n".join(lines)


def snap(v: Path) -> dict:
    return {
        p.relative_to(v).as_posix(): p.read_bytes()
        for p in sorted(v.rglob("*"))
        if p.is_file() and not p.relative_to(v).as_posix().startswith(".vault-release/backups/")
    }


def rec(v: Path, name: str) -> dict:
    return json.loads((v / f".vault-release/blueprints/{name}/installed.json").read_text(encoding="utf-8"))


def text(v: Path, rel: str) -> str:
    return (v / rel).read_text(encoding="utf-8") if (v / rel).is_file() else ""


def edit(d: Path, rel: str, old: str, new: str) -> None:
    f = d / "files" / rel
    f.write_text(f.read_text(encoding="utf-8").replace(old, new), encoding="utf-8", newline="")


def next_version(src: Path, version: str, change: object = None) -> Path:
    """A copy of a pack folder at another version, with a change applied, resealed."""
    d = TMP / "packs" / f"{src.name}-{version}"
    shutil.copytree(src, d)
    m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    m["version"] = version
    (d / "blueprint.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    if change:
        change(d)
    B.seal(d)
    return d


def t_c1_skip_exists() -> None:
    v = vault("c1")
    mine = "---\ntype: area\n---\n# My research\n"
    (v / "02-Areas/Research").mkdir(parents=True)
    (v / "02-Areas/Research/Research.md").write_text(mine, encoding="utf-8")
    rc, out = run(B.install, v, str(pack("research")))
    ok("C1-skip-exists-reported", rc == 0 and "SKIP-EXISTS 02-Areas/Research/Research.md" in out, out)
    ok("C1-member-file-unchanged", text(v, "02-Areas/Research/Research.md") == mine)
    ok("C1-not-recorded", "02-Areas/Research/Research.md" not in rec(v, "research")["files"])
    run(B.remove, v, "research")
    ok("C1-never-removed", text(v, "02-Areas/Research/Research.md") == mine)


def t_c2_core_path() -> None:
    v = vault("c2")
    CORE_PAPER = "Templates/Research/Paper.md"
    man = json.loads((v / "release_manifest.json").read_text())
    man["files"][CORE_PAPER] = {"sha256": "0" * 64, "policy": "merge"}
    (v / "release_manifest.json").write_text(json.dumps(man))
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research")))
    ok("C2-core-path-refused", rc == 1 and f"path-owned-by-core {CORE_PAPER}" in out, out)
    ok("C2-nothing-written", snap(v) == before)


def t_c3_other_pack() -> None:
    v = vault("c3")
    st = v / ".vault-release/blueprints/other"
    st.mkdir(parents=True)
    (st / "installed.json").write_text(
        json.dumps(
            {
                "name": "other",
                "version": "1.0.0",
                "files": {"Templates/Research/Paper.md": "x"},
                "skipped": [],
                "folders": [],
            }
        )
    )
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research")))
    ok("C3-other-pack-path-refused", rc == 1 and "path-owned-by-pack Templates/Research/Paper.md (other)" in out, out)
    ok("C3-nothing-written", snap(v) == before)


def t_c5_same_template_name() -> None:
    v = vault("c5")
    rc1, _ = run(B.install, v, str(pack("research")))
    rc2, out = run(B.install, v, str(pack("travel", keys={"destination": "string"})))
    ok(
        "C5-two-packs-same-template-name",
        rc1 == rc2 == 0
        and (v / "Templates/Research/Paper.md").is_file()
        and (v / "Templates/Travel/Paper.md").is_file(),
        out,
    )


def t_c6_shared_key() -> None:
    v = vault("c6")
    run(B.install, v, str(pack("research")))
    rc, out = run(B.install, v, str(pack("programming", keys={"language": "string", "repo": "string"})))
    ok("C6-same-type-shared", rc == 0, out)
    before = snap(v)
    rc, out = run(B.install, v, str(pack("langlist", keys={"language": "list"})))
    ok("C6-other-type-refused", rc == 1 and "schema-key-type language: list here, string already" in out, out)
    ok("C6-nothing-written", snap(v) == before)


def t_c7_core_key() -> None:
    v = vault("c7")
    before = snap(v)
    rc, out = run(B.install, v, str(pack("corekey", keys={"status": "list"})))
    ok(
        "C7-core-key-other-type-refused",
        rc == 1 and "schema-key-type status: list here, enum already (core)" in out,
        out,
    )
    ok("C7-nothing-written", snap(v) == before)
    rc, out = run(B.install, v, str(pack("tagged", keys={"tags": "list"})))
    ok("C7-core-key-same-type-shared", rc == 0, out)


def t_c9_no_core_write() -> None:
    v = vault("c9")
    core = (v / "AI-Agent/schema/frontmatter.yaml").read_bytes()
    run(B.install, v, str(pack("research")))
    ok("C9-core-schema-untouched", (v / "AI-Agent/schema/frontmatter.yaml").read_bytes() == core)
    ext = text(v, "AI-Agent/schema/blueprints/research.yaml")
    ok("C8-extension-file-written", "doi:\n    type: string" in ext and "para:" in ext, ext)


def t_c12_folder_exists() -> None:
    v = vault("c12")
    (v / "03-Resources/Research/Papers").mkdir(parents=True)
    (v / "03-Resources/Research/Papers/mine.md").write_text("---\ntype: note\n---\n# Mine\n", encoding="utf-8")
    run(B.install, v, str(pack("research")))
    ok("C12-existing-folder-not-recorded", "03-Resources/Research/Papers" not in rec(v, "research")["folders"])
    run(B.remove, v, "research")
    ok("C12-existing-folder-kept", (v / "03-Resources/Research/Papers/mine.md").is_file())


def t_c15_types_sorted() -> None:
    a, b = vault("c15a"), vault("c15b")
    r, p = pack("research"), pack("programming", keys={"language": "string", "repo": "string"})
    for v, order in ((a, (r, p)), (b, (p, r))):
        for d in order:
            run(B.install, v, str(d))
    ta, tb = [(v / ".obsidian/types.json").read_bytes() for v in (a, b)]
    keys = list(json.loads(ta)["types"])
    ok("C15-types-equal-in-both-orders", ta == tb, (ta[:200], tb[:200]))
    ok("C15-types-sorted", keys == sorted(keys), keys)


def t_c16_deleted_stays() -> None:
    v = vault("c16")
    r = pack("research")
    run(B.install, v, str(r))
    (TMP / "aside").mkdir(exist_ok=True)  # the member's delete, simulated by a move (no deletion, stage rule)
    shutil.move(str(v / "Templates/Research/Paper.md"), str(TMP / "aside/c16-Paper.md"))
    r2 = next_version(
        r, "1.1.0", lambda d: edit(d, "Templates/Research/Paper.md", "## Question\n", "## Citation\n\n## Question\n")
    )
    rc, out = run(B.install, v, str(r2))
    ok(
        "C16-deleted-file-stays-deleted",
        rc == 0 and not (v / "Templates/Research/Paper.md").exists() and "STAYS-DELETED" in out,
        out,
    )
    ok("C16-state-records-deleted", "Templates/Research/Paper.md" in rec(v, "research")["deleted"])


def t_c17_conflict() -> None:
    v = vault("c17")
    r = pack("research")
    run(B.install, v, str(r))
    with (v / "Templates/Research/Paper.md").open("a", encoding="utf-8") as fh:
        fh.write("Member line.\n")
    r2 = next_version(r, "1.2.0", lambda d: edit(d, "Templates/Research/Paper.md", "## Findings\n", "## Results\n"))
    before = snap(v)
    rc, out = run(B.install, v, str(r2))
    ok("C17-overlap-stops", rc == 1 and "CONFLICT Templates/Research/Paper.md" in out and "nothing written" in out, out)
    ok("C17-nothing-written", snap(v) == before)
    rc, out = run(B.install, v, str(r2), keep={"Templates/Research/Paper.md"})
    ok(
        "C17-keep-lets-the-file-go",
        rc == 0
        and "KEPT-YOURS" in out
        and snap(v)["Templates/Research/Paper.md"] == before["Templates/Research/Paper.md"],
        out,
    )
    ok("C17-kept-file-not-recorded", "Templates/Research/Paper.md" not in rec(v, "research")["files"])


def t_c18_remove_keeps() -> None:
    v = vault("c18")
    run(B.install, v, str(pack("research")))
    note = '---\ntype: note\narea: "[[Research]]"\ndoi: "10.1/x"\n---\n# A paper\n'
    (v / "03-Resources/Research/Papers/A.md").write_text(note, encoding="utf-8")
    rc, out = run(B.remove, v, "research")
    ok("C18-linked-start-note-kept", rc == 0 and "KEPT-LINKED 02-Areas/Research/Research.md" in out, out)
    ok("C18-view-embedded-by-a-kept-note-kept", (v / "02-Areas/Research/Researchs.base").is_file(), out)
    ok(
        "C18-used-keys-kept",
        "KEPT-KEYS AI-Agent/schema/blueprints/research.yaml" in out
        and "doi" in text(v, "AI-Agent/schema/blueprints/research.yaml")
        and "language" not in text(v, "AI-Agent/schema/blueprints/research.yaml"),
        out,
    )
    ok("C18-unlinked-template-deleted", not (v / "Templates/Research/Paper.md").exists(), out)
    ok("C18-member-note-kept", (v / "03-Resources/Research/Papers/A.md").read_text(encoding="utf-8") == note)
    ok("C18-state-removed", not (v / ".vault-release/blueprints/research").exists())
    w = vault("c18dv")
    run(B.install, w, str(pack("research")))
    (w / "00-Inbox/query.md").write_text(
        "---\ntype: note\n---\n# Q\n\n```dataview\nLIST FROM [[Research]]\n```\n", encoding="utf-8"
    )
    rc, out = run(B.remove, w, "research")
    ok("C18-dataview-from-link-keeps-the-note", "KEPT-LINKED 02-Areas/Research/Research.md" in out, out)


def t_c19_marker() -> None:
    v = vault("c19")
    (v / "02-Areas/Research").mkdir(parents=True)
    (v / "02-Areas/Research/.stratum-project").write_text("links: warn\n")
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research")))
    ok("C19-project-folder-refused", rc == 1 and "path-in-project-folder 02-Areas/Research/Research.md" in out, out)
    ok("C19-nothing-written", snap(v) == before)


def t_c23_kept_key_clash() -> None:
    v = vault("c23")
    run(B.install, v, str(pack("research")))
    (v / "00-Inbox/a.md").write_text('---\ntype: note\ndoi: "x"\n---\n# A\n', encoding="utf-8")
    run(B.remove, v, "research")
    rc, out = run(B.install, v, str(pack("biblio", keys={"doi": "list"})))
    ok(
        "C23-kept-schema-file-key-clash-refused",
        rc == 1 and "schema-key-type doi: list here, string already (AI-Agent/schema/blueprints/research.yaml)" in out,
        out,
    )


def t_c24_reinstall() -> None:
    v = vault("c24")
    r = pack("research")
    run(B.install, v, str(r))
    (v / "00-Inbox/a.md").write_text('---\ntype: note\narea: "[[Research]]"\ndoi: "x"\n---\n# A\n', encoding="utf-8")
    with (v / "Templates/Research/Paper.md").open("a", encoding="utf-8") as fh:
        fh.write("Member line.\n")
    (v / "00-Inbox/b.md").write_text("---\ntype: note\n---\nSee [[Paper]].\n", encoding="utf-8")
    run(B.remove, v, "research")
    kept_schema = text(v, "AI-Agent/schema/blueprints/research.yaml")
    paper = text(v, "Templates/Research/Paper.md")
    rc, out = run(B.install, v, str(r))
    ok(
        "C24-unedited-kept-file-adopted",
        rc == 0
        and "ADOPT 02-Areas/Research/Research.md" in out
        and "02-Areas/Research/Research.md" in rec(v, "research")["files"],
        out,
    )
    ok(
        "C24-edited-kept-file-skipped",
        "SKIP-EXISTS Templates/Research/Paper.md" in out and text(v, "Templates/Research/Paper.md") == paper,
        out,
    )
    ok(
        "C24-kept-schema-adopted-as-superset",
        "doi" in text(v, "AI-Agent/schema/blueprints/research.yaml") and kept_schema != "",
        out,
    )
    w = vault("c24b")
    (w / "AI-Agent/schema/blueprints").mkdir(parents=True)
    (w / "AI-Agent/schema/blueprints/research.yaml").write_text("keys:\n  mykey:\n    type: string\n", encoding="utf-8")
    before = snap(w)
    rc, out = run(B.install, w, str(r))
    ok("C24-member-schema-file-refused", rc == 1 and "schema-file-yours" in out and snap(w) == before, out)


def t_requires_format() -> None:
    v = vault("req")
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research", requires=">=1.0.0")))
    ok(
        "requires-newer-than-vault-refused",
        rc == 1 and "requires >=1.0.0: this vault is 1.0.0-beta.10" in out and snap(v) == before,
        out,
    )
    rc, out = run(B.install, v, str(pack("research", format=2)))
    ok("format-unknown-refused", rc == 1 and "format 2" in out, out)
    d = pack("research")
    (d / "files/Templates/Research/Paper.md").write_text("tampered\n", encoding="utf-8")
    rc, out = run(B.install, v, str(d))
    ok("damaged-pack-refused", rc == 1 and "damaged pack" in out and snap(v) == before, out)
    run(B.install, v, str(pack("research", "1.1.0")))
    rc, out = run(B.install, v, str(pack("research", "1.0.0")))
    ok("downgrade-refused", rc == 1 and "downgrade" in out, out)
    rc, out = run(B.install, v, str(pack("research", "1.1.0")))
    ok("same-version-nothing-to-do", rc == 0 and "nothing to do" in out, out)


def t_namespace_depends() -> None:
    v = vault("ns")
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research", files={"Templates/Project-X.md": "---\ntype: note\n---\nx\n"})))
    ok(
        "namespace-outside-refused",
        rc == 1 and "path-outside-namespace Templates/Project-X.md" in out and snap(v) == before,
        out,
    )
    rc, out = run(B.install, v, str(pack("research", depends=["missing"])))
    ok("depends-missing-refused", rc == 1 and "depends-missing missing" in out, out)


def t_backup_dry_run() -> None:
    v = vault("bk")
    before = snap(v)
    rc, out = run(B.install, v, str(pack("research")), dry_run=True)
    ok("dry-run-writes-nothing", rc == 0 and "planned" in out and snap(v) == before, out)
    run(B.install, v, str(pack("research")))
    zips = sorted((v / ".vault-release/backups").glob("bp-research-*.zip"))
    names = zipfile.ZipFile(zips[0]).namelist() if zips else []
    ok("backup-before-write", zips and "backup.json" in names and "files/.obsidian/types.json" in names, names)


def t_update_merge_drop() -> None:
    v = vault("upd")
    files = {
        "Templates/Research/Paper.md": TEMPLATE.format(area="Research", tag="research"),
        "Templates/Research/Old.md": TEMPLATE.format(area="Research", tag="research"),
        "Templates/Research/Kept.md": TEMPLATE.format(area="Research", tag="research"),
        "02-Areas/Research/Research.md": START.format(title="Research", view="Researchs.base"),
    }
    r = pack("research", files=files)
    run(B.install, v, str(r))
    with (v / "Templates/Research/Paper.md").open("a", encoding="utf-8") as fh:
        fh.write("Member line.\n")
    with (v / "Templates/Research/Kept.md").open("a", encoding="utf-8") as fh:
        fh.write("Member line.\n")

    def change(d: Path) -> None:
        edit(d, "Templates/Research/Paper.md", "## Question\n", "## Citation\n\n## Question\n")
        m = json.loads((d / "blueprint.json").read_text())
        for rel in ("Templates/Research/Old.md", "Templates/Research/Kept.md"):
            del m["files"][rel]
        (d / "blueprint.json").write_text(json.dumps(m))

    rc, out = run(B.install, v, str(next_version(r, "1.1.0", change)))
    paper = text(v, "Templates/Research/Paper.md")
    ok("update-merges-pack-and-member-lines", rc == 0 and "## Citation" in paper and "Member line." in paper, out)
    ok(
        "update-drops-unedited-file",
        not (v / "Templates/Research/Old.md").exists() and "DELETE Templates/Research/Old.md" in out,
        out,
    )
    ok(
        "update-keeps-edited-dropped-file",
        (v / "Templates/Research/Kept.md").is_file() and "KEPT-EDITED Templates/Research/Kept.md" in out,
        out,
    )
    rc, out = run(B.update, v, "nosuch")
    ok("update-of-a-pack-not-installed-refused", rc == 1 and "not installed" in out, out)


def t_c20_migration_hint() -> None:
    v = vault("c20")
    run(B.install, v, str(pack("research")))
    f = v / "02-Areas/Research/Research.md"
    f.write_text(
        f.read_text(encoding="utf-8").replace("type: area\n", "type: area\nreviewed: false\n"), encoding="utf-8"
    )
    rc, out = run(B.remove, v, "research")
    ok(
        "C20-frontmatter-only-change-named",
        "KEPT-EDITED 02-Areas/Research/Research.md" in out and "note migration" in out,
        out,
    )
    v = vault("c20crlf")  # Windows: the same frontmatter-only change, saved with CRLF line endings
    run(B.install, v, str(pack("research")))
    f = v / "02-Areas/Research/Research.md"
    t = f.read_text(encoding="utf-8").replace("type: area\n", "type: area\nreviewed: false\n")
    f.write_bytes(t.replace("\n", "\r\n").encode("utf-8"))
    rc, out = run(B.remove, v, "research")
    ok("C20b-crlf-frontmatter-only-change-named", "note migration" in out, out)


def t_lint() -> None:
    v = vault("lint")
    good = [pack("research"), pack("programming", keys={"language": "string", "repo": "string"})]
    bad = B.lint(v, good)
    ok("lint-clean-packs-give-0", bad == [], bad)
    skill = "---\nname: bp-badpack\ndescription: x\ntags:\n  - skills\n---\n# x\n"
    files = {
        "Templates/Badpack/Trip.md": "---\ntype: trip\n---\nx\n",
        "Templates/Badpack/Ünï.md": "---\ntype: note\n---\nx\n",
        "AI-Agent/skills/bp-badpack/SKILL.md": skill,
        "Templates/Project.md": "x\n",
    }
    d = pack("badpack", files=files, keys={"status": "list", "language": "list"})
    found = "\n".join(B.lint(v, [good[0], d], core={"Templates/Project.md", "Templates/Research/Paper.md"}))
    for want in (
        "note-type Templates/Badpack/Trip.md",
        "ascii-name",
        "skill-args",
        "tag-variant",
        "schema-key-type status",
        "key language typed",
        "namespace Templates/Project.md",
        "core-under-pack Templates/Research/Paper.md",
    ):
        ok(f"lint-finds-{want.split()[0]}", want in found, found)


def t_status_list() -> None:
    v = vault("st")
    run(B.install, v, str(pack("research")))
    with (v / "Templates/Research/Paper.md").open("a", encoding="utf-8") as fh:
        fh.write("x\n")
    rc, out = run(B.status, v)
    ok(
        "status-names-the-edited-file",
        rc == 0 and "research 1.0.0" in out and "edited  Templates/Research/Paper.md" in out,
        out,
    )


# ---- pack files (S16c BP1): one file per pack, sold one by one; a strict reader for files from other people -------
AUTHOR = []


def pack_file(src: Path, tag: str) -> tuple[int, str, Path]:
    """blueprint.py pack <src> --out TMP/packfiles/<tag>, run in an author vault: (rc, output, the out folder)."""
    if not AUTHOR:
        AUTHOR.append(vault("author"))
    o = TMP / "packfiles" / tag
    lines = []
    rc = B.pack_file(AUTHOR[0], src, o, out=lambda s: lines.append(str(s)))
    return rc, "\n".join(lines), o


def the_zip(o: Path) -> Path:
    """The one pack file in an out folder."""
    found = sorted(o.glob("*.stratum-pack.zip"))
    if len(found) != 1:
        raise LookupError(f"{len(found)} pack files in {o}")
    return found[0]


def crafted(tag: str, base: Path, extra: list) -> Path:
    """A pack file made by hand: the entries of `base` (a good pack file), then `extra` [(name, bytes, mode)]."""
    d = TMP / "crafted" / tag
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{tag}-1.0.0.stratum-pack.zip"
    with zipfile.ZipFile(base) as good, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for info in good.infolist():
            z.writestr(info, good.read(info))
        for name, data, mode in extra:
            zi = zipfile.ZipInfo(name)
            zi.external_attr = mode << 16
            z.writestr(zi, data, zipfile.ZIP_DEFLATED)
    return f


def t_file_pack_deterministic() -> None:
    src = pack("research")
    rc1, out1, o1 = pack_file(src, "det-1")
    rc2, _, o2 = pack_file(src, "det-2")
    ok("file-pack-rc-0", rc1 == 0 and rc2 == 0, out1)
    z1, z2 = the_zip(o1), the_zip(o2)
    ok("file-pack-name", z1.name == "research-1.0.0.stratum-pack.zip", z1.name)
    ok("file-pack-same-bytes", z1.read_bytes() == z2.read_bytes())
    side = o1 / "research-1.0.0.sha256"
    want = hashlib.sha256(z1.read_bytes()).hexdigest()
    ok("file-pack-sha256-beside", side.is_file() and side.read_text(encoding="utf-8").split()[0] == want)
    with zipfile.ZipFile(z1) as z:
        names = [i.filename for i in z.infolist()]
        stamps = {i.date_time for i in z.infolist()}
    listed = json.loads((src / "blueprint.json").read_text(encoding="utf-8"))["files"]
    ok("file-pack-sorted-entries", names == sorted(names), names)
    ok("file-pack-fixed-timestamps", stamps == {(1980, 1, 1, 0, 0, 0)}, stamps)
    ok("file-pack-layout", set(names) == {"blueprint.json"} | {f"files/{r}" for r in listed}, names)


def t_file_pack_seals_an_edited_folder() -> None:
    src = pack("sealme")
    edit(src, "Templates/Sealme/Paper.md", "## Findings\n", "## Findings\n\nAn author's new line.\n")
    rc, out, o = pack_file(src, "seal")
    v = vault("file-seal")
    rc2, out2 = run(B.install, v, str(the_zip(o)))
    new = "author's new line" in text(v, "Templates/Sealme/Paper.md")
    ok("file-pack-seals-an-edited-folder", rc == 0 and rc2 == 0 and new, (out, out2))


def t_file_pack_lints_first() -> None:
    bad = pack("badtype", files={"Templates/Badtype/Trip.md": "---\ntype: trip\n---\n# Trip\n"}, keys={})
    rc, out, o = pack_file(bad, "lint")
    ok("file-pack-lint-refuses", rc == 1 and "note-type" in out and not (o.is_dir() and any(o.iterdir())), out)


def t_file_optional_fields() -> None:
    src = pack("authored", author="A. Author", license="CC-BY-4.0", homepage="https://example.invalid/packs")
    rc, out, o = pack_file(src, "authored")
    with zipfile.ZipFile(the_zip(o)) as z:
        m = json.loads(z.read("blueprint.json"))
    ok("file-optional-fields-kept", rc == 0 and m.get("license") == "CC-BY-4.0" and m.get("author"), out)
    try:
        B.load_pack(pack("wrongauthor", author=5))
        ok("file-optional-field-typed", False, "author 5 accepted")
    except B.Refused as e:
        ok("file-optional-field-typed", "author" in str(e), e)


def t_file_install_update_remove() -> None:
    v = vault("file-life")
    src = pack("research")
    _, _, o1 = pack_file(src, "life-1")
    rc, out = run(B.install, v, str(the_zip(o1)))
    ok("file-install-rc-0", rc == 0 and rec(v, "research")["version"] == "1.0.0", out)
    staging = v / ".vault-release/staging"
    ok("file-install-scratch-gone", not staging.exists() or not any(staging.iterdir()))
    with (v / "Templates/Research/Paper.md").open("a", encoding="utf-8") as fh:
        fh.write("My own line.\n")
    nxt = next_version(
        src, "1.1.0", lambda d: edit(d, "Templates/Research/Paper.md", "## Question\n", "## Citation\n\n## Question\n")
    )
    _, _, o2 = pack_file(nxt, "life-2")
    rc, out = run(B.update, v, str(the_zip(o2)))
    t = text(v, "Templates/Research/Paper.md")
    merged = "My own line." in t and "## Citation" in t
    ok("file-update-merges", rc == 0 and merged and rec(v, "research")["version"] == "1.1.0", out)
    rc, out = run(B.remove, v, "research")
    kept = "My own line." in text(v, "Templates/Research/Paper.md")
    ok("file-remove-keeps-edits", rc == 0 and "KEPT-EDITED Templates/Research/Paper.md" in out and kept, out)


# ---- the instruction-file register (S18 T2, s16d critique 3): a pack's bp-<name> skill is an instruction file -------
REG = "AI-Agent/config/instruction-files.yaml"
REG_TEXT = (
    "# The instruction-file register: one row per file on the closed list.\n"
    "files:\n  - {path: AGENTS.md, owner: owner, review_by: 2027-06-16}\n"
    "  - {path: AI-Agent/skills/blueprints/SKILL.md, owner: owner, review_by: 2027-06-16}\n"
)
SKILL = "AI-Agent/skills/bp-research/SKILL.md"
SKILL_TEXT = "---\nname: bp-research\ndescription: The research pack.\n---\n\n# bp-research\n"


def skill_pack(version: str = "1.0.0", name: str = "research") -> Path:
    """A pack (research unless named) with its bp-<name> skill."""
    t = name.capitalize()
    return pack(
        name,
        version,
        {
            f"Templates/{t}/Paper.md": TEMPLATE.format(area=t, tag=name),
            f"02-Areas/{t}/{t}.md": START.format(title=t, view=f"{t}s.base"),
            f"02-Areas/{t}/{t}s.base": VIEW.format(folder=f"03-Resources/{t}/Papers"),
            f"AI-Agent/skills/bp-{name}/SKILL.md": SKILL_TEXT.replace("research", name),
        },
        keys={f"{name}_key": "string"},
    )


def reg_vault(name: str) -> Path:
    v = vault(name)
    (v / REG).parent.mkdir(parents=True)
    (v / REG).write_text(REG_TEXT, encoding="utf-8", newline="")
    return v


def skill_rows(v: Path) -> list[str]:
    return [ln for ln in text(v, REG).splitlines() if "bp-research/SKILL.md" in ln]


def t_register_install_remove() -> None:
    v = reg_vault("reg")
    src = skill_pack()
    before = snap(v)
    rc, out = run(B.install, v, str(src), dry_run=True)
    ok("register-dry-run-plans-the-row", rc == 0 and f"REGISTER {REG}" in out and snap(v) == before, out)
    rc, out = run(B.install, v, str(src))
    rows = skill_rows(v)
    ok("register-install-adds-one-row", rc == 0 and len(rows) == 1 and f"REGISTER {REG}" in out, (out, text(v, REG)))
    row = rows[0] if rows else ""
    review = row.split("review_by:")[-1].strip(" }")
    ok(
        "register-row-in-the-register-style",
        row.startswith(f"  - {{path: {SKILL}, owner: owner, review_by: ") and review > str(datetime.date.today()),
        row,
    )
    ok("register-keeps-the-other-rows", text(v, REG).startswith(REG_TEXT), text(v, REG))
    zips = sorted((v / ".vault-release/backups").glob("bp-research-*.zip"))
    names = zipfile.ZipFile(zips[-1]).namelist() if zips else []
    ok("register-in-the-backup", f"files/{REG}" in names, names)
    rc, out = run(B.install, v, str(skill_pack("1.1.0")))
    ok("register-update-keeps-one-row", rc == 0 and len(skill_rows(v)) == 1, (out, text(v, REG)))
    rc, out = run(B.remove, v, "research")
    ok("register-remove-drops-the-row", rc == 0 and text(v, REG) == REG_TEXT and f"REGISTER {REG}" in out, out)


def t_register_owner_edits() -> None:
    v = reg_vault("reg-edit")
    run(B.install, v, str(skill_pack()))
    t = text(v, REG)
    old = skill_rows(v)[0]
    (v / REG).write_text(t.replace(old, f"  - {{path: {SKILL}, owner: saud, review_by: 2028-01-01}}"), encoding="utf-8")
    rc, out = run(B.remove, v, "research")
    ok("register-remove-after-an-owner-edit-drops-the-row", rc == 0 and text(v, REG) == REG_TEXT, (out, text(v, REG)))
    w = reg_vault("reg-block")
    run(B.install, w, str(skill_pack()))
    block = f"  - path: {SKILL}\n    owner: saud\n    review_by: 2028-01-01\n"
    (w / REG).write_text(text(w, REG).replace(skill_rows(w)[0] + "\n", block), encoding="utf-8")
    rc, out = run(B.remove, w, "research")
    ok("register-remove-drops-a-block-row", rc == 0 and text(w, REG) == REG_TEXT, (out, text(w, REG)))
    x = reg_vault("reg-kept")
    run(B.install, x, str(skill_pack()))
    with (x / SKILL).open("a", encoding="utf-8") as fh:
        fh.write("My own rule.\n")
    rc, out = run(B.remove, x, "research")
    ok("register-row-stays-with-an-edited-skill", f"KEPT-EDITED {SKILL}" in out and len(skill_rows(x)) == 1, out)
    y = reg_vault("reg-own-row")
    (y / REG).write_text(REG_TEXT + f"  - {{path: {SKILL}, owner: me, review_by: 2028-01-01}}\n", encoding="utf-8")
    run(B.install, y, str(skill_pack()))
    own = f"  - {{path: {SKILL}, owner: me, review_by: 2028-01-01}}"
    ok("register-an-existing-row-is-kept-as-is", skill_rows(y) == [own], text(y, REG))


def t_register_order() -> None:
    a, b = reg_vault("reg-ab"), reg_vault("reg-ba")
    for v, order in ((a, ("research", "travel")), (b, ("travel", "research"))):
        for n in order:
            run(B.install, v, str(skill_pack(name=n)))
    ok("register-same-rows-in-either-install-order", text(a, REG) == text(b, REG), (text(a, REG), text(b, REG)))
    ok("register-pack-rows-after-the-rows-that-sort-before", text(a, REG).startswith(REG_TEXT), text(a, REG))


def t_register_absent_or_member_skill() -> None:
    v = vault("reg-none")
    rc, out = run(B.install, v, str(skill_pack()))
    ok("register-absent-not-created", rc == 0 and not (v / REG).exists(), out)
    w = reg_vault("reg-mine")
    (w / SKILL).parent.mkdir(parents=True)
    (w / SKILL).write_text("# my own skill\n", encoding="utf-8")
    rc, out = run(B.install, w, str(skill_pack()))
    mine = f"SKIP-EXISTS {SKILL}" in out and text(w, REG) == REG_TEXT
    ok("register-untouched-when-the-skill-is-the-members", mine, out)
    x = reg_vault("reg-plain")
    run(
        B.install,
        x,
        str(pack("research", files={"Templates/Research/Paper.md": TEMPLATE.format(area="Research", tag="r")})),
    )
    ok("register-untouched-by-a-pack-without-a-skill", text(x, REG) == REG_TEXT)


def t_file_refusals() -> None:
    src = pack("research")
    _, _, o = pack_file(src, "refuse-base")
    good = the_zip(o)
    cases = {
        "absolute": [("/abs/evil.md", b"x", 0o644)],
        "dotdot": [("files/../../evil.md", b"x", 0o644)],
        "dotdot-top": [("../evil.md", b"x", 0o644)],
        "link": [("files/Templates/Research/link.md", b"/etc/passwd", 0o120777)],
        "outside": [("other/readme.txt", b"x", 0o644)],
        "unlisted": [("files/Templates/Research/extra.md", b"x", 0o644)],
        "too-many": [(f"files/Templates/Research/n{i}.md", b"x", 0o644) for i in range(B.MAX_ENTRIES + 1)],
        "too-big": [("files/Templates/Research/big.md", b"\0" * (B.MAX_UNPACKED + 1), 0o644)],
    }
    for tag, extra in cases.items():
        v = vault(f"file-refuse-{tag}")
        before = snap(v)
        rc, out = run(B.install, v, str(crafted(tag, good, extra)))
        ok(f"file-refuses-{tag}", rc == 1 and "REFUSED" in out and snap(v) == before, out)
    v = vault("file-refuse-sha")
    before = snap(v)
    rc, out = run(B.install, v, str(good), sha="0" * 64)
    ok("file-refuses-sha256-mismatch", rc == 1 and "REFUSED" in out and snap(v) == before, out)
    d = TMP / "crafted" / "tampered"
    shutil.copytree(o, d)
    z = d / good.name
    b = bytearray(z.read_bytes())
    b[len(b) // 2] ^= 0x01
    z.write_bytes(bytes(b))
    v = vault("file-refuse-tampered")
    before = snap(v)
    rc, out = run(B.install, v, str(z))
    ok("file-refuses-tampered-by-sidecar", rc == 1 and "sha256" in out and snap(v) == before, out)
    (TMP / "aside-sidecar").mkdir(exist_ok=True)
    (d / "research-1.0.0.sha256").rename(TMP / "aside-sidecar" / "research-1.0.0.sha256")
    rc, out = run(B.install, v, str(z))
    ok("file-refuses-tampered-without-sidecar", rc == 1 and "REFUSED" in out and snap(v) == before, out)


# ---- S19d P-1: lint checks the required parts ----------------------------------------------------------------------
def without(d: Path, rel: str) -> Path:
    """A copy of a pack folder with one file gone from files/ and from blueprint.json."""
    out = TMP / "packs" / f"{d.name}-no-{rel.replace('/', '_')}"
    shutil.copytree(d, out)
    (out / "files" / rel).unlink()
    m = json.loads((out / "blueprint.json").read_text(encoding="utf-8"))
    del m["files"][rel]
    (out / "blueprint.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    return out


def t_p1_required_parts() -> None:
    v = vault("p1")
    ok("P1-a-complete-base-pack-is-clean", B.lint(v, [pack("research")]) == [])
    area, tmpl, skill = (
        "02-Areas/Research/Research.md",
        "Templates/Research/Paper.md",
        "AI-Agent/skills/bp-research/SKILL.md",
    )
    for rel in (area, tmpl, skill):
        d = without(pack("research"), rel)
        found = "\n".join(B.lint(v, [d]))
        ok(
            f"P1-base-without-{rel.split('/')[-1]}-names-part-and-path",
            "missing-part" in found and rel.rsplit("/", 1)[0] in found,
            found,
        )
    d = pack("research", license="")
    found = "\n".join(B.lint(v, [d]))
    ok("P1-base-without-license-is-an-error", "missing-part license" in found and "blueprint.json" in found, found)
    m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    del m["license"]
    (d / "blueprint.json").write_text(json.dumps(m), encoding="utf-8")
    ok("P1-base-with-no-license-key-is-an-error", "missing-part license" in "\n".join(B.lint(v, [d])))
    base = pack("research")
    only_skill = {"AI-Agent/skills/bp-extra/SKILL.md": BP_SKILL.format(name="extra")}
    add = pack("extra", files=only_skill, keys={}, depends=["research"], license="")
    ok("P1-add-on-needs-only-the-skill", B.lint(v, [base, add]) == [], B.lint(v, [base, add]))
    only_tmpl = {"Templates/Extra/N.md": TEMPLATE.format(area="Extra", tag="extra")}
    add2 = pack("extra", files=only_tmpl, keys={}, depends=["research"])
    found = "\n".join(B.lint(v, [base, add2]))
    ok(
        "P1-add-on-without-skill-names-it",
        "missing-part skill" in found and "AI-Agent/skills/bp-extra/SKILL.md" in found,
        found,
    )


# ---- S19d P-3: the project scaffold --------------------------------------------------------------------------------
HEAD = '---\ntype: {t}\nid: <% tp.user.uuid7() %>\ncreated: <% tp.date.now("YYYY-MM-DD") %>\n---\n\n'
PROJ = {
    "project.md": HEAD.format(t="project") + "# <% tp.file.title %>\n\nMembers: {names}.\n",
    "done.md": HEAD.format(t="note") + "# Done\n",
}


def proj_pack(version: str = "1.0.0", extra: dict | None = None) -> Path:
    t = "Research"
    files = {
        f"Templates/{t}/Paper.md": TEMPLATE.format(area=t, tag="research"),
        f"02-Areas/{t}/{t}.md": START.format(title=t, view="x.base"),
        "AI-Agent/skills/bp-research/SKILL.md": BP_SKILL.format(name="research"),
    }
    files |= {f"Templates/{t}/Project/{n}": body for n, body in PROJ.items()}
    return pack("research", version, files | (extra or {}), keys={})


def t_p3_project() -> None:
    v = vault("p3")
    run(B.install, v, str(proj_pack()))
    before = rec(v, "research")
    dst = v / "01-Projects/Team-Test"
    rc, out = run(B.project, v, "research", "Team Test", dry_run=True)
    ok("P3-dry-run-writes-nothing", rc == 0 and not dst.exists() and "01-Projects/Team-Test/Team-Test.md" in out, out)
    rc, out = run(B.project, v, "research", "Team Test")
    today = datetime.date.today().isoformat()
    t = text(v, "01-Projects/Team-Test/Team-Test.md")
    ok("P3-copies-the-scaffold", rc == 0 and (dst / "done.md").is_file(), out)
    ok(
        "P3-fills-title-and-date",
        "# Team Test\n" in t and f"created: {today}" in t and "<%" not in t and "{names}" in t,
        t,
    )
    folder_note = text(v, "01-Projects/Team-Test/Team-Test.md")
    ok("P3-project-md-becomes-the-folder-note", folder_note and not (dst / "project.md").exists(), out)
    ids = {text(v, f"01-Projects/Team-Test/{n}").split("id: ")[1].split("\n")[0] for n in ("Team-Test.md", "done.md")}
    ok("P3-each-file-gets-its-own-uuid7", len(ids) == 2 and all(len(i) == 36 and i[14] == "7" for i in ids), ids)
    ok(
        "P3-not-recorded-in-installed-json",
        rec(v, "research") == before and not any(f.startswith("01-Projects") for f in before["files"]),
    )
    (dst / "done.md").write_text("mine\n", encoding="utf-8")
    (dst / "Team-Test.md").unlink()
    rc, out = run(B.project, v, "research", "Team Test")
    ok(
        "P3-never-overwrites-and-lists-skipped",
        rc == 0
        and text(v, "01-Projects/Team-Test/done.md") == "mine\n"
        and "SKIP-EXISTS 01-Projects/Team-Test/done.md" in out
        and (dst / "Team-Test.md").is_file(),
        out,
    )
    mine = snap(v)
    members = {k: b for k, b in mine.items() if k.startswith("01-Projects/")}
    nxt = next_version(
        proj_pack(), "1.1.0", lambda d: edit(d, "Templates/Research/Project/done.md", "# Done", "# Done so far")
    )
    rc, out = run(B.update, v, str(nxt))
    ok(
        "P3-update-leaves-the-project-alone",
        rc == 0 and {k: b for k, b in snap(v).items() if k.startswith("01-Projects/")} == members,
        out,
    )
    rc, out = run(B.remove, v, "research")
    ok(
        "P3-remove-leaves-the-project-alone",
        rc == 0 and {k: b for k, b in snap(v).items() if k.startswith("01-Projects/")} == members,
        out,
    )
    rc, out = run(B.project, v, "research", "Again")
    ok("P3-not-installed-refused", rc == 1 and "not installed" in out and not (v / "01-Projects/Again").exists(), out)
    v2 = vault("p3b")
    run(B.install, v2, str(pack("research")))
    rc, out = run(B.project, v2, "research", "No Scaffold")
    ok(
        "P3-pack-without-scaffold-says-so",
        rc == 1 and "no Project scaffold" in out and not (v2 / "01-Projects").exists(),
        out,
    )
    v3 = vault("p3c")
    rc, out = run(B.install, v3, str(proj_pack()), project="Via Install")
    ok(
        "P3-install-project-runs-after-install",
        rc == 0 and (v3 / "01-Projects/Via-Install/Via-Install.md").is_file(),
        out,
    )
    v4 = vault("p3d")
    rc, out = run(B.install, v4, str(proj_pack()), dry_run=True, project="Dry")
    ok("P3-install-dry-run-makes-no-project", rc == 0 and not (v4 / "01-Projects").exists(), out)
    v6 = vault("p3f")
    run(B.install, v6, str(proj_pack()))
    (v6 / "01-Projects/Team-Test").mkdir(parents=True)
    (v6 / "01-Projects/Team-Test/.stratum-project").write_text("name: Team-Test\n", encoding="utf-8")
    rc, out = run(B.project, v6, "research", "Team Test")
    ok(
        "P3-refuses-a-folder-that-is-another-repository",
        rc == 1 and "project" in out and not (v6 / "01-Projects/Team-Test/done.md").exists(),
        out,
    )
    v5 = vault("p3e")
    run(B.install, v5, str(proj_pack()))
    outs = [run(B.project, v5, "research", b) for b in ("", "..", "a/b")]
    ok("P3-bad-titles-refused", all(rc == 1 for rc, _ in outs) and not (v5 / "01-Projects").exists(), outs)


# ---- S19d P-4: remove protects dependents ---------------------------------------------------------------------------
def addon(name: str = "extra", dep: object = "research") -> Path:
    return pack(name, files={f"AI-Agent/skills/bp-{name}/SKILL.md": BP_SKILL.format(name=name)}, keys={}, depends=[dep])


def t_p4_remove_dependents() -> None:
    v = vault("p4")
    run(B.install, v, str(pack("research")))
    rc, out = run(B.install, v, str(addon()))
    ok("P4-add-on-installs-on-its-base", rc == 0 and rec(v, "extra")["depends"] == ["research"], out)
    before = snap(v)
    for dry in (False, True):
        rc, out = run(B.remove, v, "research", dry_run=dry)
        ok(
            f"P4-refuses-with-a-dependent-dry{dry}",
            rc == 1 and "extra" in out and "remove" in out and "first" in out and snap(v) == before,
            out,
        )
    rc, out = run(B.remove, v, "extra")
    ok("P4-dependent-removes", rc == 0, out)
    rc, out = run(B.remove, v, "research")
    ok(
        "P4-base-removes-after-the-dependent-went",
        rc == 0 and not (v / ".vault-release/blueprints/research").exists(),
        out,
    )


# ---- S19d P-5: depends is a name with an optional version range -----------------------------------------------------
def t_p5_depends() -> None:
    for spec, base_v, good in (
        ("research", "1.0.0", True),
        ("research>=1.2", "1.2.0", True),
        ("research>=1.2", "1.1.9", False),
        ("research>=1.2,<2", "1.9.0", True),
        ("research>=1.2,<2", "2.0.0", False),
        ("research>=1.2.0, <2.0.0", "1.5.1", True),
    ):
        v = vault(f"p5-{len(SEQ)}")
        run(B.install, v, str(pack("research", base_v)))
        rc, out = run(B.install, v, str(addon(dep=spec)))
        tag = f"{spec}-vs-{base_v}"
        ok(
            f"P5-installed-dependency-{tag}",
            (rc == 0) == good and (good or ("depends-version" in out and spec in out and base_v in out)),
            out,
        )
    v = vault("p5-missing")
    before = snap(v)
    rc, out = run(B.install, v, str(addon(dep="research>=1.0")))
    ok(
        "P5-missing-dependency-refused-and-named",
        rc == 1 and "depends-missing research>=1.0" in out and snap(v) == before,
        out,
    )
    # update refuses when the new version asks for a newer base
    v = vault("p5-update")
    run(B.install, v, str(pack("research", "1.0.0")))
    run(B.install, v, str(addon("extra", "research")))
    nxt = next_version(addon("extra", "research"), "1.1.0", lambda d: edit_manifest(d, depends=["research>=2"]))
    rc, out = run(B.update, v, str(nxt))
    ok(
        "P5-update-refuses-out-of-range",
        rc == 1 and "depends-version research>=2" in out and rec(v, "extra")["version"] == "1.0.0",
        out,
    )
    # a plain list of names (format 1 today) still works
    v = vault("p5-plain")
    run(B.install, v, str(pack("research")))
    run(B.install, v, str(pack("travel", keys={"destination": "string"})))
    rc, out = run(
        B.install,
        v,
        str(
            pack(
                "combo",
                files={"AI-Agent/skills/bp-combo/SKILL.md": BP_SKILL.format(name="combo")},
                keys={},
                depends=["research", "travel"],
            )
        ),
    )
    ok("P5-plain-name-list-works", rc == 0, out)
    # lint and pack: sibling folder, installed, missing, out of range
    v = vault("p5-lint")
    base = pack("research", "1.3.0")
    add = addon(dep="research>=1.2,<2")
    sib = TMP / "sib"
    for d in (base, add):
        shutil.copytree(d, sib / d.name)
    ok("P5-lint-sibling-folder-in-range", B.lint(v, [sib / add.name]) == [], B.lint(v, [sib / add.name]))
    lone = TMP / "lone"
    shutil.copytree(add, lone / add.name)
    found = "\n".join(B.lint(v, [lone / add.name]))
    ok("P5-lint-missing-dependency-named", "depends-missing research>=1.2,<2" in found, found)
    run(B.install, v, str(pack("research", "1.3.0")))
    ok("P5-lint-installed-dependency-in-range", B.lint(v, [lone / add.name]) == [], B.lint(v, [lone / add.name]))
    v2 = vault("p5-lint2")
    run(B.install, v2, str(pack("research", "2.1.0")))
    found = "\n".join(B.lint(v2, [lone / add.name]))
    ok("P5-lint-out-of-range-named", "depends-version research>=1.2,<2" in found and "2.1.0" in found, found)
    rc, _, o = pack_file(sib / add.name, "p5-pack-sibling")
    ok("P5-pack-accepts-sibling-dependency", rc == 0 and the_zip(o).is_file())
    rc, out, _ = pack_file(lone / add.name, "p5-pack-lone")
    ok("P5-pack-refuses-missing-dependency", rc == 1 and "depends-missing" in out)
    bad = pack("research", depends=["Not A Name"])
    rc, out = run(B.install, vault("p5-bad"), str(bad))
    ok("P5-bad-depends-text-refused", rc == 1 and "depends" in out, out)


def edit_manifest(d: Path, **kv: object) -> None:
    m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    m.update(kv)
    (d / "blueprint.json").write_text(json.dumps(m, indent=2), encoding="utf-8")


# ---- S19d P-6: a pack file with no sha256 refuses --------------------------------------------------------------------
def t_p6_missing_sha256() -> None:
    _, _, o = pack_file(pack("research"), "p6")
    z = the_zip(o)
    lone = TMP / "p6-lone"
    lone.mkdir(exist_ok=True)
    bare = lone / z.name
    shutil.copy(z, bare)
    sha = hashlib.sha256(z.read_bytes()).hexdigest()
    v = vault("p6a")
    before = snap(v)
    rc, out = run(B.install, v, str(bare))
    ok(
        "P6-no-sha256-refuses-and-names-the-file",
        rc == 1 and "research-1.0.0.sha256" in out and "REFUSED" in out and snap(v) == before,
        out,
    )
    rc, out = run(B.update, v, str(bare))
    ok("P6-update-refuses-too", rc == 1 and "research-1.0.0.sha256" in out, out)
    rc, out = run(B.install, v, str(bare), sha=sha)
    ok(
        "P6-sha256-argument-installs-verified",
        rc == 0 and "UNVERIFIED" not in out and "unverified" not in rec(v, "research"),
        out,
    )
    v = vault("p6b")
    rc, out = run(B.install, v, str(z))
    ok("P6-sibling-sha256-file-installs", rc == 0 and "UNVERIFIED" not in out, out)
    v = vault("p6c")
    rc, out = run(B.install, v, str(bare), unverified=True)
    ok(
        "P6-unverified-installs-and-says-so",
        rc == 0 and "UNVERIFIED" in out.splitlines()[-1] and rec(v, "research").get("unverified") is True,
        out,
    )
    v = vault("p6d")
    rc, out = run(B.install, v, str(bare), sha="0" * 64, unverified=True)
    ok("P6-unverified-never-skips-a-wrong-sha256", rc == 1 and "does not match" in out, out)
    v = vault("p6e")
    rc, out = run(B.install, v, str(pack("research")))
    ok(
        "P6-pack-folder-needs-no-sha256",
        rc == 0 and "UNVERIFIED" not in out and "unverified" not in rec(v, "research"),
        out,
    )
    rc, out = run(B.install, v, "research")
    ok("P6-installed-name-needs-no-sha256", rc in (0, 1) and "sha256" not in out, out)
    ok("P6-help-says-so", "--unverified" in B.__doc__ and "UNVERIFIED" in B.__doc__)


# ---- S19d: the ExampleSchool packs (ExampleSchool_PACKS: the folder with the two pack files and their .sha256) ---------
def append(f: Path, more: str) -> None:
    with f.open("a", encoding="utf-8") as fh:
        fh.write(more)


def t_exampleschool_packs() -> None:
    if not os.environ.get("ExampleSchool_PACKS"):
        return
    src = Path(os.environ["ExampleSchool_PACKS"])
    for name in ("capstone", "capstone-en"):
        scratch = TMP / "hb-zips"
        scratch.mkdir(exist_ok=True)
        for ext in (".stratum-pack.zip", ".sha256"):  # the owner's files are only read: tests use copies
            shutil.copy(src / f"{name}-0.1.0{ext}", scratch / f"{name}-0.1.0{ext}")
        z = scratch / f"{name}-0.1.0.stratum-pack.zip"
        v = vault(f"hb-{name}")
        folder = TMP / "hb" / name
        with zipfile.ZipFile(z) as zf:
            zf.extractall(folder)
        found = B.lint(v, [folder])
        ok(f"HB-{name}-lints-clean", found == [], found)
        rc, out = run(B.install, v, str(z))
        ok(f"HB-{name}-installs-with-its-sha256-file", rc == 0 and "UNVERIFIED" not in out, out)
        rc, out = run(B.project, v, name, "Team Test")
        ok(
            f"HB-{name}-project-builds",
            rc == 0
            and (v / "01-Projects/Team-Test/Team-Test.md").is_file()
            and not any("<%" in p.read_text(encoding="utf-8") for p in (v / "01-Projects/Team-Test").glob("*.md")),
            out,
        )
        standup = f"Templates/{B.title(name)}/Standup.md"
        nxt = next_version(folder, "0.1.1", lambda d: append(d / "files" / standup, "\nA new line.\n"))
        rc, _, o = pack_file(nxt, f"hb-{name}")
        rc2, out = run(B.update, v, str(the_zip(o)))
        ok(f"HB-{name}-updates", rc == 0 and rc2 == 0 and rec(v, name)["version"] == "0.1.1", out)
        rc, out = run(B.remove, v, name)
        ok(f"HB-{name}-removes", rc == 0 and not (v / f".vault-release/blueprints/{name}").exists(), out)


# ---- SHW-T86: whose links count, every form of a link, what is left in the skill's folder ----------------------------
START_REL, VIEW_REL, PAPER_REL, EXT_REL = (
    "02-Areas/Research/Research.md",
    "02-Areas/Research/Researchs.base",
    "Templates/Research/Paper.md",
    "AI-Agent/schema/blueprints/research.yaml",
)
OTHER_SKILL = "# Rules\n\n| RL-0030 | [[AI-Agent/skills/agent-launch/SKILL.md]] |\n"
LINK_FORMS = {  # what a member writes in 00-Inbox/mine.md: the file it keeps
    "whole-path": (f"[[{SKILL}]]", SKILL),
    "relative-markdown": ("[s](../AI-Agent/skills/bp-research/SKILL.md)", SKILL),
    "from-the-root": ("[[/02-Areas/Research/Research]]", START_REL),
    "from-the-root-markdown": ("[s](/02-Areas/Research/Research.md)", START_REL),
    "vault-folder-in-front": ("[[Vault/02-Areas/Research/Research]]", START_REL),
    "dots-in-the-middle": ("[s](../02-Areas/Travel/../Research/Research.md)", START_REL),
    "table-alias-bare": ("| a |\n|---|\n| [[Research\\|R]] |", START_REL),
    "table-alias-path": ("| a |\n|---|\n| [[02-Areas/Research/Research\\|R]] |", START_REL),
    "small-letters-bare": ("[[research]]", START_REL),
    "small-letters-path": ("[[02-areas/research/research]]", START_REL),
    "markdown-heading": ("[s](../02-Areas/Research/Research.md#Start)", START_REL),
    "markdown-angle": ("[s](<../02-Areas/Research/Research.md>)", START_REL),
    "markdown-title": ('[s](../02-Areas/Research/Research.md "my start")', START_REL),
    "markdown-percent": ("[s](../Templates/Research/Paper%2Emd)", PAPER_REL),
    "folder-view": ('LIST FROM "02-Areas/Research"', START_REL),
    "folder-view-slash": ('LIST FROM "02-Areas/Research/"', START_REL),
    # beyond the plan's list: a folder above the vault with a space or a bracket in its name
    "angle-with-a-space": ("[s](<../../My Vault/02-Areas/Research/Research.md>)", START_REL),
    "brackets-in-a-folder": ("[s](../../Vault(2)/02-Areas/Research/Research.md)", START_REL),
}


def with_pack(name: str) -> Path:
    """A vault with a register, a release file that links another skill, and the research pack with its skill."""
    v = reg_vault(name)
    (v / "AI-Agent/rules.md").write_text(OTHER_SKILL, encoding="utf-8", newline="")
    man = json.loads((v / "release_manifest.json").read_text(encoding="utf-8"))
    man["files"]["AI-Agent/rules.md"] = {
        "sha256": hashlib.sha256(OTHER_SKILL.encode()).hexdigest(),
        "policy": "replace",
    }
    (v / "release_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    run(B.install, v, str(skill_pack()))
    return v


def member_note(v: Path, body: str) -> None:
    (v / "00-Inbox/mine.md").write_text(f"---\ntype: note\n---\n# Mine\n\n{body}\n", encoding="utf-8")


def t_t86_release_links() -> None:
    v = with_pack("t86-goes")
    rc, out = run(B.remove, v, "research")
    ok("T86-1-skill-deleted", rc == 0 and f"DELETE {SKILL}" in out, out)
    ok("T86-1-folder-and-row-gone", not (v / SKILL).parent.exists() and text(v, REG) == REG_TEXT, text(v, REG))
    for name, change in (
        ("member-note", lambda w: member_note(w, "[[AI-Agent/skills/agent-launch/SKILL.md]]")),
        ("changed-release-file", lambda w: append(w / "AI-Agent/rules.md", "\nA line of mine.\n")),
        ("bare-name", lambda w: member_note(w, "[[SKILL]]")),
    ):
        w = with_pack(f"t86-{name}")
        change(w)
        rc, out = run(B.remove, w, "research")
        kept = rc == 0 and f"KEPT-LINKED {SKILL}" in out and (w / SKILL).is_file()
        ok(f"T86-2-{name}-keeps-the-skill-and-its-row", kept and len(skill_rows(w)) == 1, out)


def t_t86_link_forms() -> None:
    for name, (body, rel) in LINK_FORMS.items():
        v = with_pack(f"t86-form-{name}")
        member_note(v, body)
        rc, out = run(B.remove, v, "research")
        ok(f"T86-4-{name}", rc == 0 and f"KEPT-LINKED {rel}" in out and (v / rel).is_file(), out)
    v = with_pack("t86-form-top-folder")
    member_note(v, 'LIST FROM "02-Areas"')
    rc, out = run(B.remove, v, "research")
    ok("T86-4-top-folder-view-keeps-nothing", rc == 0 and "KEPT" not in out, out)


def t_t86_changed_pack_note() -> None:
    def prop(line: str) -> object:
        def change(f: Path) -> None:
            f.write_text(f.read_text(encoding="utf-8").replace("---\n\n# ", f"{line}\n---\n\n# ", 1), encoding="utf-8")

        return change

    every = {START_REL, PAPER_REL, VIEW_REL, EXT_REL}
    for name, change, kept, says in (
        (
            "a-line-with-a-link",
            lambda f: append(f, "\nMade with [[Templates/Research/Paper]].\n"),
            {START_REL, PAPER_REL, VIEW_REL},
            "",
        ),
        ("the-packs-key", prop("research_key: x"), {START_REL, EXT_REL}, "KEPT-KEYS"),
        ("another-property", prop("schema_fill: 2"), {START_REL}, "only its frontmatter differs"),
        ("nothing", lambda f: None, set(), ""),
    ):
        v = with_pack(f"t86-changed-{name}")
        change(v / START_REL)
        rc, out = run(B.remove, v, "research")
        left = {r for r in every if (v / r).is_file()}
        ok(f"T86-5-{name}", rc == 0 and left == kept and says in out, (sorted(left), out))
        if says == "KEPT-KEYS":
            ok("T86-5-the-schema-keeps-the-key", "research_key" in text(v, EXT_REL), text(v, EXT_REL))


def t_t86_left_in_the_folder() -> None:
    folder = "AI-Agent/skills/bp-research"
    for name, inside in (("ds-store", ".DS_Store"), ("member-file", "notes.md")):
        v = with_pack(f"t86-left-{name}")
        (v / folder / inside).write_text("x\n", encoding="utf-8")
        line = f"  LEFT {folder}/  (it still holds: {inside})"
        before = snap(v)
        rc, out = run(B.remove, v, "research", dry_run=True)
        ok(f"T86-6-{name}-dry-run", rc == 0 and out.splitlines().count(line) == 1 and snap(v) == before, out)
        rc, out = run(B.remove, v, "research")
        good = rc == 0 and out.splitlines().count(line) == 1 and not (v / SKILL).exists()
        ok(f"T86-6-{name}-stays-and-is-named", good and (v / folder / inside).is_file(), out)
    v = with_pack("t86-left-many")
    windows = os.name == "nt"  # it refuses a line break in a file's name
    first, printed = ("a b.txt", "a b.txt") if windows else ("a\nb.txt", "a\\x0ab.txt")
    for n in (first, "c.txt", "d.txt", "e.txt"):
        (v / folder / n).write_text("x\n", encoding="utf-8")
    rc, out = run(B.remove, v, "research")
    ok("T86-6-three-names-and-the-rest-counted", f"holds: {printed}, c.txt, d.txt and 1 more)" in out, out)
    v = with_pack("t86-left-none")
    rc, out = run(B.remove, v, "research")
    ok("T86-6-an-empty-folder-has-no-line", rc == 0 and "LEFT" not in out, out)


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("t_")]
for t in TESTS:
    try:
        t()
    except (OSError, LookupError, ValueError, TypeError, AttributeError, RuntimeError) as e:  # one broken test
        ok(t.__name__[2:] + "-raised", False, f"{e.__class__.__name__}: {e}")
F = [r for r in R if not r[1]]
print(f"BLUEPRINT-TESTS {len(R) - len(F)}/{len(R)}")
for name, _, got in F:
    print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
