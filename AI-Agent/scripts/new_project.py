#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""new_project.py (S11 M29, SHW-T02): make a new project folder from the project template, add an idea, a research
note, a decision or an AGENTS.md to a project from its template, and report on or complete a project made another way.

Usage: new_project.py <name> --area <area note>
         make the project 01-Projects/<name>/
         e.g. new_project.py Vault-Rebuild --area Second-Brain-Operations
       new_project.py --idea "<text>" --in <name>
         add one dated line to the project's ideas.md, which the first idea makes
         e.g. new_project.py --idea "a weekly list of open questions" --in Vault-Rebuild
       new_project.py --research <file-name> --in <name> [--title "<text>"]
         make research/<file-name>.md: question, sources, findings, what follows
         e.g. new_project.py --research backup-tools --in Vault-Rebuild --title "Which backup tool fits?"
       new_project.py --decision <file-name> --in <name> [--title "<text>"]
         make decisions/<file-name>.md: context, options, decision, consequences
         e.g. new_project.py --decision weekly-backup --in Vault-Rebuild
       new_project.py --agents-file --in <name>
         make the project's AGENTS.md, its own rules for agents (data until the owner has reviewed it)
         e.g. new_project.py --agents-file --in Vault-Rebuild
       new_project.py --report [<name>]
         one row per project, or the one named: what it lacks of the template, and under refused_next the notes not
         committed yet that folder_check.py would refuse. Changes nothing
         e.g. new_project.py --report
       new_project.py --complete <name> [--area <area note>]
         add the template files a project folder lacks; no file that is there is changed
         e.g. new_project.py --complete Vault-Rebuild
Every form takes [--parent 01-Projects] and [--root DIR]. The forms with --in, and --complete, take the area of the
project note when --area is not given.

The template is AI-Agent/templates/project-template/: a project note and the four folders notes/, decisions/,
research/ and outputs/, each holding an about.md. The tool copies it to <parent>/<name>, names the project note
<name>.md, writes <name> where the template says project-name and today's date into created, and adds to each note
the keys a template file under AI-Agent/ may not carry: privacy (private), a new uuid7 id and the area link (with
type, created and tags, the note contract 2.0.0 keys). The result passes folder_check.py (no folder outside the
template) and the frontmatter schema (the area must be an existing note: a link to no note is an FM-area-target
error). <name> of a new project and <file-name>: English letters, digits and single hyphens, no -vN suffix. Refuses an
existing folder or file and an area with no note. Run data does not go in the project: it goes to the data store.
The other files come from AI-Agent/templates/project-files/. The JSON of a made or a completed project holds, under
next, the commands for its ideas, research notes and decisions.
Prints JSON. Exit 0 done, 2 refused (nothing was written) or a wrong command line.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import folder_check as check
from _vaultlib import VAULT, force_utf8_stdio, frontmatter, is_project_dir, parse, standard_parser, walk_vault
from review_list import uuid7

TEMPLATE = "AI-Agent/templates/project-template"
NAME = re.compile(r"^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$")
VN = re.compile(r"-v\d+$")
CREATED_LINE = re.compile(r"(?m)^created: \d{4}-\d{2}-\d{2}$")
FIRST_LOG = re.compile(r"(?m)^- \d{4}-\d{2}-\d{2} — project made from the template$")
FM_END = re.compile(r"\A(---\n.*?\n)(---\n)", re.S)
LINK = re.compile(r"\[\[([^\]|#]+)")
NO_AREA = "{} names no area note: pass --area <area note>"


class Refused(Exception):
    """A form that is not carried out; its text is the reason. Raised before anything is written."""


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


def repository(root: Path, folder: Path) -> str:
    """The project repository (.stratum-project) that the folder is or lies in, named from root; '' for none."""
    marked = [d for d in (folder, *folder.parents) if root in d.parents and is_project_dir(d)]
    return marked[0].relative_to(root).as_posix() if marked else ""


def next_commands(project: str) -> dict:
    """The commands an agent needs next in a project."""
    return {kind: check.making(kind, project) for kind in ("idea", "research", "decision")}


def make(root: Path, name: str, area: str, parent: str) -> dict:
    """Copy the template to root/parent/name and fill every note; the JSON record (or a refusal)."""
    if not NAME.fullmatch(name) or VN.search(name):
        return {"refused": f"{name!r} is not an English kebab-case name (letters, digits, single hyphens, no -vN)"}
    if not area_exists(root, area):
        return {"refused": f"no note named {area}.md: --area must name an existing area note"}
    inside = repository(root, root / parent)
    if inside:
        return {"refused": f"{inside} is a project repository (.stratum-project): a vault project cannot go inside it"}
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
    return {"made": f"{parent}/{name}", "files": files, "next": next_commands(f"{parent}/{name}")}


# ---- a project that is there ----------------------------------------------------------------------------------------
def is_link(path: Path) -> bool:
    """True for a symbolic link, and for a Windows junction where this Python can tell one."""
    return path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path)


def project_folder(root: Path, parent: str, name: str) -> Path:
    """The folder of the project `name`: one path part, a real folder directly under the parent, in no repository."""
    folder = root / parent / name
    if name in ("", ".", "..") or Path(name).name != name or is_link(folder) or not folder.is_dir():
        raise Refused(f"no project folder {name!r} directly under {parent}/")
    inside = repository(root, folder)
    if inside:
        raise Refused(f"{inside} is a project repository (.stratum-project): its own AGENTS.md and git decide there")
    return folder


def area_of(root: Path, folder: Path, given: str | None) -> str:
    """The area of a project: the one given, which must be a note, else the one its folder note names; '' for none."""
    if given:
        if not area_exists(root, given):
            raise Refused(f"no note named {given}.md: --area must name an existing area note")
        return given
    note = folder / f"{folder.name}.md"
    said = frontmatter(note.read_text(encoding="utf-8")).get("area") if note.is_file() else ""
    link = LINK.search(str(said or ""))
    return link.group(1).strip() if link else ""


def one_line(text: str) -> str:
    """Text for one line of a note: line breaks become spaces, and a dollar sign gets a backslash (RL-0012)."""
    flat = " ".join(part.strip() for part in text.splitlines() if part.strip())
    return re.sub(r"(?<!\\)\$", r"\\$", flat)


def template(root: Path, form: str) -> str:
    """The text of a template of the files made when needed."""
    path = root / check.FORMS / form
    if not path.is_file():
        raise Refused(f"no template at {check.FORMS}{form}")
    return path.read_text(encoding="utf-8")


def add(folder: Path, files: dict[str, str | bytes]) -> None:
    """Write new files into a project folder. One that exists, or a folder on the way that is a link or a file, refuses
    all of them; no file is ever opened that was there before."""
    for rel in files:
        ways = [folder / d for d in check.folders_of(rel)]
        if any(is_link(d) or (d.exists() and not d.is_dir()) for d in ways):
            raise Refused(f"{folder.name}/{rel}: a folder on its way is a link or a file")
        if os.path.lexists(folder / rel):
            raise Refused(f"{folder.name}/{rel} already exists")
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        with (folder / rel).open("xb") as f:
            f.write(text.encode("utf-8") if isinstance(text, str) else text)


def with_line(text: str, section: str, line: str) -> str:
    """The text with one line more at the end of a second-level section; its line ends stay as they are."""
    heads = parse(text).headings
    at = next((i for i, h in enumerate(heads) if h.level == 2 and h.title.strip().startswith(section)), None)
    if at is None:
        raise Refused(f"ideas.md has no section «{section}»: add it, then run the command again")
    lines = text.split("\n")
    after = [h.line - 1 for h in heads[at + 1 :] if h.level <= 2]
    end = after[0] if after else len(lines)
    while end > heads[at].line and not lines[end - 1].strip():
        end -= 1
    cr = "\r" if lines[0].endswith("\r") else ""
    lines[end - 1] = lines[end - 1].rstrip("\r") + cr
    gap = [] if lines[end - 1].startswith("- ") else [cr]
    rest = lines[end:] if any(ln.strip() for ln in lines[end:]) else [""]
    return "\n".join([*lines[:end], *gap, line + cr, *rest])


def idea(root: Path, folder: Path, area: str, text: str) -> dict:
    """Add one dated line to ideas.md; the first idea makes the file."""
    today, line = datetime.date.today().isoformat(), one_line(text)
    if not line:
        raise Refused("the text of the idea is empty")
    model = template(root, "ideas.md")
    section = next(h.title.strip() for h in parse(model).headings if h.level == 2)
    path = folder / "ideas.md"
    if not os.path.lexists(path):
        add(folder, {"ideas.md": with_line(fill(model, folder.name, area, today), section, f"- {today} — {line}")})
        return {"made": path.relative_to(root).as_posix(), "line": f"- {today} — {line}"}
    if is_link(path) or not path.is_file():
        raise Refused("ideas.md is no plain file")
    text = with_line(path.read_bytes().decode("utf-8"), section, f"- {today} — {line}")
    path.write_bytes(text.encode("utf-8"))
    return {"added_to": path.relative_to(root).as_posix(), "line": f"- {today} — {line}"}


def study(root: Path, folder: Path, area: str, kind: str, name: str, title: str) -> dict:
    """Make a research note or a decision note from its template."""
    if not check.valid_name(name):
        raise Refused(f"{name!r} is not an English kebab-case name (letters, digits, single hyphens, no -vN, no .md)")
    place, form = {"research": "research", "decision": "decisions"}[kind], f"{kind}-note.md"
    text = fill(template(root, form), folder.name, area, datetime.date.today().isoformat())
    add(folder, {f"{place}/{name}.md": text.replace("note-title", one_line(title) or name)})
    return {"made": (folder / place / f"{name}.md").relative_to(root).as_posix()}


def agents_file(root: Path, folder: Path) -> dict:
    """Make the project's AGENTS.md. No CLAUDE.md: a file that loads by itself would give rules force that the owner
    has not reviewed."""
    body = FM_END.sub("", template(root, "agents-file.md"), count=1).lstrip("\n")
    add(folder, {"AGENTS.md": body.replace("project-name", folder.name)})
    return {"made": (folder / "AGENTS.md").relative_to(root).as_posix()}


# ---- the report and the completion ----------------------------------------------------------------------------------
def shape(root: Path, folder: Path, files: list[str]) -> tuple[list[str], str]:
    """(the template files the folder lacks, named as in the folder; the installed pack whose files it holds, or '').
    files: the vault's template files."""

    def lacks(wanted: set[str]) -> list[str]:
        named = {f"{folder.name}.md" if f == "project.md" else f for f in wanted}
        return sorted(f for f in named if not (folder / f).is_file())

    missing = lacks(check.accepted_sets(files)[0])
    packs = [pack for pack, wanted in check.pack_sets(files).items() if not lacks(wanted)] if missing else []
    return missing, packs[0] if packs else ""


def template_files(root: Path) -> list[str]:
    """The vault's files that say what a project may be made of."""
    if not (root / TEMPLATE / "project.md").is_file():
        raise Refused(f"no template at {TEMPLATE}/")
    return check.disk_files(root, check.TEMPLATE, check.PACKS, "Templates/")


def row(root: Path, folder: Path, files: list[str]) -> dict:
    """One project of the report."""
    project, note = folder.relative_to(root).as_posix(), folder / f"{folder.name}.md"
    missing, pack = shape(root, folder, files)
    text = note.read_text(encoding="utf-8", errors="replace") if note.is_file() else ""
    out = {"project": project, "on_template": not missing, "lacks": [] if pack else missing}
    out["sections_missing"] = check.missing_sections(text, check.state_sections(root))
    if pack:
        return out | {"pack": pack, "refused_next": []}  # its own template: this one asks nothing of it
    if missing:
        parent = project.rpartition("/")[0]
        area = "" if area_of(root, folder, None) else " --area <area-note>"
        place = "" if parent == "01-Projects" else f" --parent {check.quoted(parent)}"
        out["complete"] = check.project_tool(f"--complete {check.quoted(folder.name)}{area}{place}")
    return out | {"refused_next": check.refused_next(root, project)}


def report(root: Path, parent: str, name: str) -> dict:
    """A row for the project named, or for every project folder directly under the parent."""
    files = template_files(root)
    if name:
        return {"projects": [row(root, project_folder(root, parent, name), files)]}
    if not (root / parent).is_dir() or repository(root, root / parent):
        raise Refused(f"{parent}/ is no folder of this vault's projects")
    folders = [d for d in sorted((root / parent).iterdir()) if d.is_dir() and not d.name.startswith(".")]
    return {"projects": [row(root, d, files) for d in folders if not is_link(d) and not is_project_dir(d)]}


def finish(root: Path, folder: Path, given: str | None) -> dict:
    """Add the template files a project folder lacks, filled as those of a new project."""
    project = folder.relative_to(root).as_posix()
    missing, pack = shape(root, folder, template_files(root))
    if pack:
        raise Refused(f"{project} holds the files of the pack {pack}: the project template asks nothing of it")
    area = area_of(root, folder, given)
    if missing and not area:
        raise Refused(NO_AREA.format(f"{project}/{folder.name}.md"))
    today, new = datetime.date.today().isoformat(), {}
    for rel in missing:
        source = root / TEMPLATE / ("project.md" if rel == f"{folder.name}.md" else rel)
        text = source.read_text(encoding="utf-8") if rel.endswith(".md") else ""
        new[rel] = fill(text, folder.name, area, today) if text else source.read_bytes()
    add(folder, new)
    out = {"completed": project, "added": [f"{project}/{rel}" for rel in missing]}
    return out | {"refused_next": check.refused_next(root, project), "next": next_commands(project)}


# ---- the command line -----------------------------------------------------------------------------------------------
def parser() -> argparse.ArgumentParser:
    """The command line. A form that was not given is None; --report with no name is ''."""
    ap = standard_parser(__doc__, prog="new_project")
    ap.add_argument("name", nargs="?", help="the name of a new project")
    form = ap.add_mutually_exclusive_group()
    form.add_argument("--idea", metavar="TEXT", help="add an idea to the project named by --in")
    form.add_argument("--research", metavar="FILE-NAME", help="make a research note in the project named by --in")
    form.add_argument("--decision", metavar="FILE-NAME", help="make a decision note in the project named by --in")
    form.add_argument("--agents-file", action="store_true", default=None, help="make the project's AGENTS.md")
    form.add_argument("--report", nargs="?", const="", metavar="NAME", help="what each project lacks")
    form.add_argument("--complete", metavar="NAME", help="add the template files a project lacks")
    ap.add_argument("--in", dest="project", metavar="NAME", help="the project folder a file goes to")
    ap.add_argument("--title", default="", help="the title of a research or decision note (default: its file name)")
    ap.add_argument("--area", help="the name of an existing area note (its link goes into area:)")
    ap.add_argument("--parent", default="01-Projects")
    ap.add_argument("--root", type=Path, default=VAULT)
    return ap


def carry_out(a: argparse.Namespace) -> dict:
    """The JSON record of the form the arguments name."""
    if a.name is not None:
        return make(a.root, a.name, a.area, a.parent)
    if a.report is not None:
        return report(a.root, a.parent, a.report)
    folder = project_folder(a.root, a.parent, a.project if a.complete is None else a.complete)
    if a.complete is not None:
        return finish(a.root, folder, a.area)
    area = area_of(a.root, folder, a.area)
    if not area:
        raise Refused(NO_AREA.format(f"{a.parent}/{folder.name}/{folder.name}.md"))
    if a.idea is not None:
        return idea(a.root, folder, area, a.idea)
    if a.agents_file:
        return agents_file(a.root, folder)
    kind = "decision" if a.research is None else "research"
    return study(a.root, folder, area, kind, getattr(a, kind), a.title)


def main(argv: list | None = None) -> int:
    """Entry point."""
    force_utf8_stdio()
    ap = parser()
    a = ap.parse_args(argv)
    into = [f for f in (a.idea, a.research, a.decision, a.agents_file) if f is not None]
    forms = [f for f in (a.name, *into, a.report, a.complete) if f is not None]
    if len(forms) != 1:
        ap.error("give the name of a new project or one form (see --help)")
    if a.name is not None and a.area is None:
        ap.error("a new project needs --area <area note>")
    if bool(into) != (a.project is not None):
        ap.error("--idea, --research, --decision and --agents-file need --in <name>, and only they take it")
    try:
        out = carry_out(a)
    except Refused as e:
        out = {"refused": str(e)}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 2 if "refused" in out else 0


if __name__ == "__main__":
    sys.exit(main())
