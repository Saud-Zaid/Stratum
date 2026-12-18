#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""new_project.py (S11 M29): make a new project folder from the project template.

Usage: new_project.py <name> --area <area note> [--parent 01-Projects] [--root DIR]
  e.g. new_project.py Vault-Rebuild --area Second-Brain-Operations

The template is AI-Agent/templates/project-template/: a project note and the four folders notes/, decisions/,
research/ and outputs/, each holding an about.md. The tool copies it to <parent>/<name>, names the project note
<name>.md, writes <name> where the template says project-name and today's date into created, and adds to each note
the keys a template file under AI-Agent/ may not carry: privacy (private), a new uuid7 id and the area link (with
type, created and tags, the note contract 2.0.0 keys). The result passes folder_check.py (no folder outside the
template) and the frontmatter schema (the area must be an existing note: a link to no note is an FM-area-target
error). <name>: English letters, digits and single hyphens, no -vN suffix. Refuses an existing folder and an area
with no note. Run data does not go in the project: it goes to the data store.
Prints JSON. Exit 0 made, 2 refused.
"""

from __future__ import annotations

import datetime
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import VAULT, force_utf8_stdio, is_project_dir, standard_parser, walk_vault
from review_list import uuid7

TEMPLATE = "AI-Agent/templates/project-template"
NAME = re.compile(r"^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$")
VN = re.compile(r"-v\d+$")
CREATED_LINE = re.compile(r"(?m)^created: \d{4}-\d{2}-\d{2}$")
FIRST_LOG = re.compile(r"(?m)^- \d{4}-\d{2}-\d{2} — project made from the template$")
FM_END = re.compile(r"\A(---\n.*?\n)(---\n)", re.S)


def area_exists(root: Path, area: str) -> bool:
    """True when a note named <area>.md exists in 02-Areas/ or anywhere else in the vault."""
    if (root / "02-Areas" / f"{area}.md").is_file():
        return True
    for top in sorted(p.name for p in root.glob("0[0-6]-*") if p.is_dir()):   # S16: project repositories not walked
        if any(f"{area}.md" in fs and (Path(dp) / f"{area}.md").is_file() for dp, _, fs in walk_vault(root, top)):
            return True
    return False


def fill(text: str, name: str, area: str, today: str) -> str:
    """One template note with the project's name, area, date and a new id written in."""
    text = text.replace("project-name", name)
    text = CREATED_LINE.sub(f"created: {today}", text, count=1)
    text = FIRST_LOG.sub(f"- {today} — project made from the template", text, count=1)
    added = f'privacy: private\nid: {uuid7()}\narea: "[[{area}]]"\n'
    return FM_END.sub(lambda m: m.group(1) + added + m.group(2), text, count=1)


def make(root: Path, name: str, area: str, parent: str) -> dict:
    """Copy the template to root/parent/name and fill every note; the JSON record (or a refusal)."""
    if not NAME.fullmatch(name) or VN.search(name):
        return {"refused": f"{name!r} is not an English kebab-case name (letters, digits, single hyphens, no -vN)"}
    if not area_exists(root, area):
        return {"refused": f"no note named {area}.md: --area must name an existing area note"}
    inside = [d for d in (root / parent, *(root / parent).parents) if root in d.parents and is_project_dir(d)]
    if inside:
        return {"refused": f"{inside[0].relative_to(root).as_posix()} is a project repository (.stratum-project): "
                "a vault project cannot go inside it"}
    src, dest = root / TEMPLATE, root / parent / name
    if not (src / "project.md").is_file():
        return {"refused": f"no template at {TEMPLATE}/"}
    if dest.exists():
        return {"refused": f"{parent}/{name} already exists"}
    shutil.copytree(src, dest)
    (dest / "project.md").rename(dest / f"{name}.md")
    today = datetime.date.today().isoformat()
    for note in sorted(dest.rglob("*.md")):
        note.write_text(fill(note.read_text(encoding="utf-8"), name, area, today), encoding="utf-8")
    files = sorted(p.relative_to(root).as_posix() for p in dest.rglob("*") if p.is_file())
    return {"made": f"{parent}/{name}", "files": files}


def main(argv: list | None = None) -> int:
    """Entry point."""
    force_utf8_stdio()
    ap = standard_parser(__doc__, prog="new_project")
    ap.add_argument("name")
    ap.add_argument("--area", required=True, help="the name of an existing area note (its link goes into area:)")
    ap.add_argument("--parent", default="01-Projects")
    ap.add_argument("--root", type=Path, default=VAULT)
    a = ap.parse_args(argv)
    out = make(a.root, a.name, a.area, a.parent)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 2 if "refused" in out else 0


if __name__ == "__main__":
    sys.exit(main())
