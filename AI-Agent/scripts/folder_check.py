#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""folder_check.py (S11 M29, SHW-T01, SHW-T02): refuse a commit that adds a name that is not English, a project outside
the accepted templates or a project note outside its template or place, and warn about a new folder outside the vault's
folder rules.

It judges only what the commit adds. A name the vault has already, a name a move carries along, and a name that a
merged or replayed commit brings are old and never named. The rules:
  NAME  a new folder name with a non-English (non-ASCII) character                                       refused
  FNAME a new file name with one                                                                         refused
        (for both, another character outside A-Z a-z 0-9 . _ - prints a warning only.
        Where the profile says `faults_in_notes: warn`, as in every member's vault, a non-English name is a warning
        too, and no finding of --report. Two things stay refused there: a name in AI-Agent/ or in a top-level folder
        that starts with a dot, .obsidian/ excepted, and in every place a name with a hidden direction mark.
        A profile that cannot be read counts as one without that line)
  NEWP  a new 01-Projects/<p>/ that holds the files of no accepted set: the project template
        (AI-Agent/templates/project-template/, made by new_project.py) or the scaffold of an installed
        blueprint pack (made by blueprint.py project)                                                    refused
  TMPL  a new project note without a next-steps and a log section, or a new ideas.md, research note or
        decision note without the sections, tags and project link of its template
        (AI-Agent/templates/project-files/), in a project that holds every file of the project template;
        and one of these four that starts with a byte order mark (BOM)                                   refused
  PLACE a new note directly in such a project, or directly under 01-Projects/                            refused
        (TMPL and PLACE do not judge a drawing, *.excalidraw.md)
  TOP   a new top-level entry                                                                            warned
  PROJ  a new folder directly under an existing 01-Projects/<p>/ that is not a project-template folder   warned
  VN    a new file or folder name ending in -vN (git history keeps the versions)                         warned
A refused finding prints a BLOCKED line and `fix:` lines for a POSIX shell (Git Bash on Windows).
AI-Agent/owner.md switches it: `folder_check` block (the default when the line is absent), warn or off. An explicit
block refuses a non-English name in a member's vault too; warn refuses nothing.
A backup by the Obsidian Git plugin (it sets OBSIDIAN_GIT=1) is warned and never refused; --report lists what entered
that way or in a commit no hook saw (names and projects; TMPL and PLACE judge a commit in progress only).

Usage: git diff --cached --name-status -z -M --diff-filter=AR | folder_check.py --staged [--root DIR]
           the pre-commit form (a plain list of added paths, one per line, is read too).
           Exit 0 go on, 3 refused; any other exit is a broken check, and the hook lets the commit go on
       folder_check.py --report [--since REV] [--json] [--root DIR]
           the names and projects that entered since REV (default: the commit that brought this check) and are still
           there, each with its commit and its fix lines. Exit 0
       folder_check.py --range A..B [--root DIR]
           the history form: a JSON count over the non-merge commits. Exit 0
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import (
    BIDI_CONTROLS,
    VAULT,
    force_utf8_stdio,
    is_readme,
    load_profile,
    locale_value,
    parse,
    run_git,
    run_utf8,
    walk_vault,
)
from owner_settings import owner_word

SCRIPT = "AI-Agent/scripts/folder_check.py"
MARKER = "folder-check-refuses-since-SHW-T01"  # --report starts at the first commit whose copy of SCRIPT holds this
PROJECTS = "01-Projects/"
TEMPLATE = "AI-Agent/templates/project-template/"
FORMS = "AI-Agent/templates/project-files/"  # the templates of the files new_project.py makes when they are needed
NOTE_FORMS = {"research": "research-note.md", "decisions": "decision-note.md"}  # by the folder the note is in
ROOT_NOTES = {"AGENTS.md", "README.md", "CHANGELOG.md", "CLAUDE.md", "GEMINI.md"}  # each has a reader of its own
DRAWING = ".excalidraw.md"  # a drawing has no sections, and the audit asks it for the key of its plugin
FOLDER_PAGES = {"readme.md", "index.md"}  # what people call the page of a folder; the template calls it about.md
NUMBER = re.compile(r"\d+[.):\s-]+")  # before the name of a section
PACKS = ".vault-release/blueprints/"  # one folder per installed pack, with its installed.json
TEMPLATE_DIRS = {"notes", "decisions", "research", "outputs"}  # for PROJ, when the template folder is absent
SKIP = ("AI-Agent/scratch/", "stratum-data/", PACKS, "AI-Agent/due/")  # archprep.py writes Arabic names in due/
OS_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}  # never part of a template
JOINING = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REBASE_HEAD")
REBASING = ("rebase-merge", "rebase-apply")  # one of these folders is there while a rebase runs
FEW = 60  # up to this many paths go to git as arguments; more, and the whole tree is listed
VN = re.compile(r"-v\d+(\.\d+)*$")
OK_CHARS = re.compile(r"[A-Za-z0-9._-]+")
PROJECT_NAME = re.compile(r"[A-Za-z0-9]+(-[A-Za-z0-9]+)*")  # what new_project.py takes, without a -vN suffix
ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13}
KEEP = "keep it if the project needs it; nothing needs to move"
PASSES = "this name does not stop the save"
NAME_LINES = 20  # the most lines that one save prints about names that do not stop it
ADVICE = (
    "[folder-check] an English name is safer: some tools break on others. Rename in Obsidian, so that the links to a "
    "note can follow; `git mv` and a file manager break them. To refuse such names, write `- folder_check: block` "
    "in AI-Agent/owner.md"
)
WHY = {
    "TOP": "a new top-level entry",
    "PROJ": "a new project folder outside the template",
    "VN": "a version suffix -vN in the name (git history keeps versions)",
    "NAME": "a new folder name with a non-English character",
    "FNAME": "a new file name with a non-English character",
    "PLACE": "a new note directly in a project folder, which is no place for one",
    "LOOSE": "a new note directly under 01-Projects/, where a project is a folder",
    "BOM": "it starts with a byte order mark (BOM), so no tool of the vault reads its properties and the audit would "
    "refuse it next",
}
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
INDEX = {k: os.path.abspath(v) for k, v in os.environ.items() if k == "GIT_INDEX_FILE"}  # the commit's own index


class Change(NamedTuple):
    """One path a commit adds, or renames from `old`."""

    path: str
    old: str = ""


class Finding(NamedTuple):
    """One broken rule. moved: the path sits in a folder that a move of the same commit made. clean: for a name with
    a hidden direction mark, the path without it, where that is all the mending it needs."""

    rule: str
    path: str
    why: str
    refuses: bool = False
    moved: bool = False
    clean: str = ""


class Past(NamedTuple):
    """A finding that is in the history already: its commit and that commit's time."""

    finding: Finding
    commit: str
    when: int


# ---- git and its output ---------------------------------------------------------------------------------------------
def setting(root: Path) -> str:
    """block | warn | off, from owner.md; block when the file or the line is absent."""
    word = owner_word(root, "folder_check", "block")
    return word if word in ("warn", "off") else "block"


def profile(root: Path) -> dict:
    """The vault's profile, or the defaults, which are those of the owner's vault, where it cannot be read. Its own
    fault is the audit's finding; an error here would let the whole commit go on unchecked."""
    try:
        return load_profile(root)
    except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError):
        return load_profile(root / "__no_profile__")


def names_pass(root: Path) -> bool:
    """True where a non-English name is only a warning: the owner's line says warn, or there is no line and the
    profile is a member's."""
    word = owner_word(root, "folder_check")
    return word == "warn" if word else profile(root)["markdown"]["faults_in_notes"] == "warn"


def git(root: Path, *a: str, index: bool = False) -> str:
    """git's output in root; a failure raises. Names come C-quoted (see unquote), so no byte of a name is lost.
    index: read the index of the commit in progress; every other call runs with no GIT_* variable."""
    env = ENV | INDEX if index else ENV
    return run_git(root, "-c", "core.quotepath=on", *a, env=env, check=True).stdout


def unquote(name: str) -> str:
    """A path as git prints it without -z: the C-quoted form decoded, any other text as it is."""
    if len(name) < 2 or name[0] != '"' or name[-1] != '"':
        return name

    def one(m: re.Match) -> bytes:
        code = m.group(1).decode("ascii", "replace")
        return bytes([int(code, 8) if code.isdigit() else ESCAPES.get(code, ord(code))])

    raw = name[1:-1].encode("utf-8", "surrogateescape")
    return re.sub(rb"\\([0-3][0-7]{2}|.)", one, raw).decode("utf-8", "surrogateescape")


def read_changes(raw: bytes) -> list[Change]:
    """The hook's input: `--name-status -z` records, or the old form, one added path per line."""
    text = raw.decode("utf-8", "surrogateescape")
    if "\0" not in text:
        return [Change(unquote(p)) for p in (ln.rstrip("\r") for ln in text.split("\n")) if p]
    parts, out = iter(text.split("\0")), []
    for status in parts:
        if status.startswith("R"):
            old = next(parts, "")
            out.append(Change(next(parts, ""), old))
        elif status:
            out.append(Change(next(parts, "")))
    return out


def read_rows(text: str) -> list[Change]:
    """`--name-status` lines without -z."""
    rows = [ln.split("\t") for ln in text.splitlines() if "\t" in ln]
    return [Change(unquote(r[-1]), unquote(r[1]) if len(r) == 3 else "") for r in rows]


def has_commit(root: Path) -> bool:
    """False in a repository with no commit yet, the one failure that is expected; any other failure raises."""
    r = run_git(root, "rev-parse", "--verify", "-q", "HEAD", env=ENV)
    if r.returncode not in (0, 1):
        r.check_returncode()
    return r.returncode == 0


def names(root: Path, rev: str) -> set[str]:
    """Every file and folder of a revision's tree."""
    return {unquote(ln.partition("\t")[2]) for ln in git(root, "ls-tree", "-r", "-t", rev).splitlines()}


def known(root: Path, rev: str, paths: set[str]) -> set[str]:
    """Those of `paths`, files and folders, that a revision's tree holds."""
    if len(paths) > FEW:
        return paths & names(root, rev)
    if not paths:
        return set()
    rows = git(root, "ls-tree", "-t", rev, "--", *sorted(paths)).splitlines()
    return paths & {unquote(ln.partition("\t")[2]) for ln in rows}


def joining(root: Path) -> list[str]:
    """The commits a merge, a cherry-pick or a rebase in progress brings in. Git leaves REBASE_HEAD behind when a rebase
    that stopped on a conflict has ended, so it counts only while the folder of a running rebase is there."""
    asked = [x for name in (*JOINING, *REBASING) for x in ("--git-path", name)]
    at = dict(zip((*JOINING, *REBASING), git(root, "rev-parse", *asked).splitlines(), strict=True))
    if not any((root / at[name]).is_dir() for name in REBASING):
        del at["REBASE_HEAD"]
    files = [root / at[name] for name in JOINING if name in at]
    return [rev for f in files if f.is_file() for rev in f.read_text(encoding="utf-8").split()]


# ---- what a new project may be made of ------------------------------------------------------------------------------
def below(files: Iterable[str], folder: str) -> set[str]:
    """The files under folder (with its slash), named from it."""
    return {f[len(folder) :] for f in files if f.startswith(folder) and f.rsplit("/", 1)[-1] not in OS_FILES}


def pack_sets(files: list[str]) -> dict[str, set[str]]:
    """The scaffold of each installed pack, by the pack's name."""
    packs = sorted(f.split("/")[2] for f in files if f.startswith(PACKS) and f.split("/")[3:] == ["installed.json"])
    if not packs:
        return {}
    from blueprint import title  # only where a pack is installed: the import is not free

    return {p: files_ for p in packs if (files_ := below(files, f"Templates/{title(p)}/Project/"))}


def accepted_sets(files: list[str]) -> list[set[str]]:
    """The file sets a new project may be made of, from the vault's own files: the project template first (the note
    alone when there is no template), then the scaffold of each installed pack. `project.md` stands for the note named
    after the project."""
    return [below(files, TEMPLATE) or {"project.md"}, *pack_sets(files).values()]


def disk_files(root: Path, *folders: str) -> list[str]:
    """The files under the folders as they are on disk now, named from root."""
    walks = (walk for folder in folders for walk in walk_vault(root, folder))
    return [(Path(top) / f).relative_to(root).as_posix() for top, _, files in walks for f in files]


def project_files(files: Iterable[str], project: str) -> set[str]:
    """The files of a project, named from its folder, with its note as project.md."""
    note = project.rsplit("/", 1)[-1] + ".md"
    return {"project.md" if f == note else f for f in below(files, project + "/")}


def complete(files: set[str], sets: list[set[str]]) -> bool:
    """True when the project files hold every file of one accepted set."""
    return any(s <= files for s in sets)


class View:
    """What a commit is judged against: the trees whose names are old, and the tree it leaves ('' for the index)."""

    def __init__(self, root: Path, trees: list[str], after: str = "") -> None:
        self.root, self.trees, self.after = root, trees, after

    @cached_property
    def sets(self) -> list[set[str]]:
        """The accepted sets: from the disk for a commit in progress, as the project tools read them; from the
        commit's own tree for one in the history."""
        folders = (TEMPLATE, PACKS, "Templates/")
        if not self.after:
            return accepted_sets(disk_files(self.root, *folders))
        rows = git(self.root, "ls-tree", "-r", "--name-only", self.after, "--", *folders).splitlines()
        return accepted_sets([unquote(r) for r in rows])

    @cached_property
    def names_pass(self) -> bool:
        """names_pass of the vault, read once, and only when a commit holds such a name."""
        return names_pass(self.root)

    def old(self, paths: set[str]) -> set[str]:
        """Those of `paths` that one of the trees holds."""
        return {p for rev in self.trees for p in known(self.root, rev, paths)}

    def emptied(self, folder: str) -> bool:
        """True when the commit leaves no file in the folder."""
        if self.after:
            return not known(self.root, self.after, {folder})
        return not git(self.root, "--literal-pathspecs", "ls-files", "--", folder, index=True)


# ---- the rules ------------------------------------------------------------------------------------------------------
def folders_of(path: str) -> list[str]:
    """Every folder above a path, the top one first."""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def last(path: str) -> str:
    """The last part of a path."""
    return path.rsplit("/", 1)[-1]


def carried(changes: list[Change]) -> set[str]:
    """The folders that the renames carry along: the same name at the same place, counted from the file."""
    out = set()
    for c in changes:
        new, old = folders_of(c.path)[::-1], folders_of(c.old)[::-1]
        out |= {a for a, b in zip(new, old, strict=False) if last(a) == last(b)}
    return out


def moved_project(changes: list[Change], project: str, view: View) -> bool:
    """True when a new project folder is an old one that moved: every rename into it comes from inside one old
    project folder, and the commit leaves that folder with no file."""
    olds = [c.old for c in changes if c.old and c.path.startswith(project + "/")]
    sources = {"/".join(o.split("/")[:2]) if o.startswith(PROJECTS) and o.count("/") > 1 else "" for o in olds}
    return len(sources) == 1 and "" not in sources and view.emptied(sources.pop())


def agents_place(rule: str, path: str) -> bool:
    """True in the folders that hold an agent's files: AI-Agent/ and the top-level ones that start with a dot. The
    settings of Obsidian are the member's own."""
    top, below_it, _ = path.partition("/")
    return top == "AI-Agent" or (top[:1] == "." and top != ".obsidian" and bool(below_it or rule == "NAME"))


def unmarked(path: str) -> str:
    """The path with no hidden direction mark in its last part; as it is when nothing would be left of the name."""
    parent, slash, name = path.rpartition("/")
    clean = "".join(c for c in name if c not in BIDI_CONTROLS)
    return parent + slash + clean if clean.partition(".")[0] else path


def name_finding(rule: str, path: str, moved: bool, view: View) -> Finding | None:
    """NAME or FNAME for a new name. With a non-ASCII character it is refused, or a warning where names pass; with a
    hidden direction mark always refused; with another odd character a warning."""
    name = last(path)
    if not name.isascii():
        strict = agents_place(rule, path) or not view.names_pass
        marks = [f"U+{ord(c):04X}" for c in BIDI_CONTROLS if c in name]
        if not marks:
            return Finding(rule, path, WHY[rule], strict, moved)
        why = f"{WHY[rule]}: the hidden direction mark {', '.join(marks)}, which can make it read as another name"
        clean = unmarked(path)
        enough = clean != path and (last(clean).isascii() or not strict)
        return Finding(rule, path, why, True, moved, clean if enough else "")
    odd = ["a space" if c == " " else f"«{shown(c)}»" for c in sorted(set(OK_CHARS.sub("", name)))]
    return Finding(rule, path, f"the name holds {', '.join(odd)}, outside A-Z a-z 0-9 . _ -") if odd else None


def project_finding(project: str, changes: list[Change], view: View) -> Finding | None:
    """NEWP for a new project folder, None when it moved or holds every file of an accepted set."""
    have = project_files((c.path for c in changes), project)
    if complete(have, view.sets) or moved_project(changes, project, view):
        return None
    note = last(project) + ".md"
    missing = sorted(note if f == "project.md" else f for f in min((s - have for s in view.sets), key=len))
    return Finding("NEWP", project, f"a new project outside the accepted sets; it lacks {', '.join(missing)}", True)


def folder_findings(folders: set[str], old: set[str], view: View) -> Iterator[Finding]:
    """PROJ for the new folders directly under an old project."""
    inner = [d for d in folders if d.startswith(PROJECTS) and d.count("/") == 2 and d.rsplit("/", 1)[0] in old]
    allowed = {f.split("/")[0] for f in view.sets[0] if "/" in f} or TEMPLATE_DIRS if inner else set()
    for d in inner:
        if last(d) not in allowed:
            yield Finding("PROJ", d, f"{WHY['PROJ']} ({', '.join(sorted(allowed))})")


def judge(changes: list[Change], view: View) -> list[Finding]:
    """Every finding of a commit, sorted by rule and path."""
    changes = [c for c in changes if c.path and not c.path.startswith(SKIP)]
    folders = {d for c in changes for d in folders_of(c.path)}
    old = view.old(folders | {c.path for c in changes})
    moved_into = {d for c in changes if c.old for d in folders_of(c.path)} - old
    new_folders = folders - old - carried(changes)
    new_files = {c.path for c in changes if c.path not in old and last(c.path) != last(c.old)}
    out: list[Finding | None] = [Finding("TOP", t, WHY["TOP"]) for t in {c.path.split("/")[0] for c in changes} - old]
    out += [Finding("VN", d, WHY["VN"]) for d in new_folders if VN.search(last(d))]
    out += [Finding("VN", f, WHY["VN"]) for f in new_files if VN.search(os.path.splitext(last(f))[0])]
    out += [name_finding("NAME", d, not moved_into.isdisjoint(folders_of(d)), view) for d in new_folders]
    out += [name_finding("FNAME", f, not moved_into.isdisjoint(folders_of(f)), view) for f in new_files]
    projects = {d for d in folders - old if d.startswith(PROJECTS) and d.count("/") == 1}
    out += [project_finding(p, changes, view) for p in projects]
    out += folder_findings(new_folders, old, view)
    return sorted(f for f in out if f)


# ---- the notes of a project ------------------------------------------------------------------------------------------
def judged_by(path: str) -> str:
    """How a new file is judged by its place: the name of its template, PLACE where no note belongs, '' for free."""
    folder, _, name = path.rpartition("/")
    parts = folder.split("/")
    if parts[0] + "/" != PROJECTS or len(parts) > 3 or not name.endswith(".md") or name.endswith(DRAWING):
        return ""
    if len(parts) == 3:
        return "" if name == "about.md" else NOTE_FORMS.get(parts[2], "")
    if len(parts) == 2 and (name in (parts[1] + ".md", "ideas.md", *ROOT_NOTES) or is_readme(name)):
        return {parts[1] + ".md": "project.md", "ideas.md": "ideas.md"}.get(name, "")
    return "PLACE"


def state_sections(root: Path) -> list[tuple[str, ...]]:
    """The names of the two sections state.py reads in a project note, next steps and log, taken as it takes them."""
    names_ = profile(root)["headings"]
    return [
        tuple(names_["next_steps"]) or tuple(locale_value("NEXT_HEADINGS", ("Next Steps",))),
        tuple(names_["progress_log"]) or tuple(locale_value("LOG_HEADINGS", ("Progress Log", "Changelog"))),
    ]


def missing_sections(text: str, wanted: list[tuple[str, ...]], loose: bool = False) -> list[str]:
    """The wanted sections, each under any of its names, that no second-level heading of the text starts with. loose:
    in any case, with bold marks or after a number too; only for a note that no program reads by its headings."""
    titles = [h.title.strip() for h in parse(text).headings if h.level == 2]
    if loose:
        plain = [t.replace("**", "").replace("__", "").strip().casefold() for t in titles]
        titles += plain + [NUMBER.sub("", t, count=1) for t in plain if NUMBER.match(t)]

    def there(names_: tuple[str, ...]) -> bool:
        asked = names_ + tuple(n.casefold() for n in names_) if loose else names_
        return any(t.startswith(asked) for t in titles)

    return [" or ".join(f"«{n}»" for n in names_) for names_ in wanted if not there(names_)]


def lacking(root: Path, form: str, text: str) -> list[str]:
    """What a note lacks of its template, in words. A template the vault does not hold asks for nothing."""
    if form == "project.md":
        return [f"the section {s}" for s in missing_sections(text, state_sections(root))]
    if not (root / FORMS / form).is_file():
        return []
    model, note = parse((root / FORMS / form).read_text(encoding="utf-8")), parse(text)
    tags = note.fm.get("tags") or []
    tags = tags.replace(",", " ").split() if isinstance(tags, str) else [str(t) for t in tags]
    wanted = [(h.title.strip(),) for h in model.headings if h.level == 2]
    out = [f"the section {s}" for s in missing_sections(text, wanted, loose=form in NOTE_FORMS.values())]
    out += [f"the tag {t}" for t in model.fm.get("tags") or [] if t not in {x.lstrip("#") for x in tags}]
    return out + ([] if "project" in note.fm else ["the key project"])


def note_finding(root: Path, path: str, text: Callable[[str], str]) -> Finding | None:
    """TMPL or PLACE for one new note, None when it is in a place of its own and holds what its template asks."""
    form = judged_by(path)
    if form == "PLACE":
        return Finding("PLACE", path, WHY["PLACE" if path.count("/") > 1 else "LOOSE"], True)
    body = text(path)
    if body.startswith("\ufeff"):
        return Finding("TMPL", path, WHY["BOM"], True)
    missing = lacking(root, form, body)
    if not missing:
        return None
    template = (TEMPLATE if form == "project.md" else FORMS) + form
    return Finding("TMPL", path, f"it lacks {', '.join(missing)} of its template {template}", True)


def on_template(view: View, projects: set[str]) -> set[str]:
    """Those of the projects that hold every file of the project template, in the commit's index or in its parent."""
    template = below(disk_files(view.root, TEMPLATE), TEMPLATE)
    if not template or not projects:
        return set()
    want = {p: {f"{p}/{last(p)}.md" if f == "project.md" else f"{p}/{f}" for f in template} for p in projects}
    paths = set().union(*want.values())
    asked = sorted(paths) if len(paths) <= FEW else [PROJECTS]
    rows = git(view.root, "--literal-pathspecs", "ls-files", "--", *asked, index=True).splitlines()
    now = {unquote(r) for r in rows}
    left = {p: files for p, files in want.items() if not files <= now}
    before = known(view.root, view.trees[0], set().union(*left.values()))
    return {p for p, files in want.items() if p not in left or files <= before}


def came_along(changes: list[Change], view: View) -> set[str]:
    """The notes that came with a whole project: each keeps its path below the project folder (the folder note, the
    name of its folder), the old folder held its own folder note, and the commit leaves that folder with no file."""
    homes = {}
    for c in changes:
        project, inside = "/".join(c.path.split("/")[:2]), "/".join(c.path.split("/")[2:])
        home = c.old.rpartition("/")[0]
        if inside == last(project) + ".md" and last(c.old) == last(home) + ".md":
            homes[c.path] = home
        elif inside and c.old.endswith("/" + inside):
            homes[c.path] = c.old[: -len(inside) - 1]
    notes = {h: f"{h}/{last(h)}.md" for h in homes.values()}
    held = view.old(set(notes.values()))
    left = {h for h, note in notes.items() if note in held and view.emptied(h)}
    return {path for path, home in homes.items() if home in left}


def note_findings(changes: list[Change], view: View) -> list[Finding]:
    """TMPL and PLACE of a commit in progress. A note that one of the trees holds, that only got another name in its
    folder or that came with its project is not new; one in a project that is not on the template is not judged."""
    new = [c for c in changes if judged_by(c.path) and c.old.rpartition("/")[0] != c.path.rpartition("/")[0]]
    old = view.old({c.path for c in new})
    new = [c for c in new if c.path not in old]
    projects = {"/".join(c.path.split("/")[:2]) for c in new if c.path.count("/") > 1}
    on = on_template(view, projects)
    new = [c for c in new if c.path.count("/") == 1 or "/".join(c.path.split("/")[:2]) in on]
    along = came_along(new, view)

    def text(path: str) -> str:
        return git(view.root, "cat-file", "blob", ":0:" + path, index=True)

    return [f for c in new if c.path not in along and (f := note_finding(view.root, c.path, text))]


def refused_next(root: Path, project: str) -> list[dict]:
    """The notes of a project folder that HEAD does not hold and that TMPL and PLACE would refuse if they were added
    now and the project were on the template: read from the disk, for new_project.py. Empty where the hook would judge
    nothing: folder_check is off, or there is no commit to add to."""
    if setting(root) == "off":
        return []
    places = [root / project, *(root / project / d for d in NOTE_FORMS)]
    notes = {f.relative_to(root).as_posix() for d in places if d.is_dir() for f in d.glob("*.md") if f.is_file()}
    notes = {n for n in notes if judged_by(n)}
    try:
        new = notes - known(root, "HEAD", notes) if has_commit(root) else set()
    except (OSError, subprocess.CalledProcessError):  # no repository here
        new = set()
    found = [note_finding(root, n, lambda p: (root / p).read_text(encoding="utf-8", errors="replace")) for n in new]
    rows = sorted((f for f in found if f), key=mending_order)
    return [{"rule": f.rule, "path": shown(f.path), "why": f.why, "fix": note_fix(f)} for f in rows]


# ---- printing -------------------------------------------------------------------------------------------------------
def shown(text: str) -> str:
    """Text safe to print on one line: control characters and undecodable bytes are escaped."""

    def escaped(c: str) -> str:
        if "\udc80" <= c <= "\udcff":
            return f"\\x{ord(c) - 0xDC00:02x}"
        return c.encode("unicode_escape").decode("ascii")

    return "".join(c if c.isprintable() else escaped(c) for c in text)


def quoted(path: str) -> str:
    """A path as one argument of a POSIX shell command, with no raw control character."""
    if path.isprintable():
        return shlex.quote(path)
    plain = (c if c.isprintable() and c not in "\\'" else None for c in path)
    raw = (c.encode("utf-8", "surrogateescape") for c in path)
    return "$'" + "".join(p or "".join(f"\\x{b:02x}" for b in r) for p, r in zip(plain, raw, strict=True)) + "'"


def suggestion(path: str, folder: bool) -> str:
    """The same path with an English last part, or a placeholder when the name has no English word to keep."""
    parent, slash, name = path.rpartition("/")
    stem, ext = (name, "") if folder else os.path.splitext(name)
    if ext and name.endswith(DRAWING):  # the whole ending is what makes it a drawing
        stem, ext = name.removesuffix(DRAWING), DRAWING
    stem = re.sub(r"[^A-Za-z0-9._]+", "-", stem).strip("-._")
    ext = re.sub(r"[^A-Za-z0-9._]+", "", ext)
    return parent + slash + (stem if re.search(r"[A-Za-z]{2}", stem) else "<english-name>") + ext


def project_tool(form: str) -> str:
    """A command line of the project tool, to print: this script never runs it."""
    return f"AI-Agent/vault-python AI-Agent/scripts/new_project.py {form}"


def making(kind: str, project: str) -> str:
    """The command that adds an idea, a research note or a decision to a project folder."""
    parent, _, name = project.rpartition("/")
    what = '"<text>"' if kind == "idea" else "<file-name>"
    where = f" --parent {quoted(parent)}" if parent + "/" != PROJECTS else ""
    return project_tool(f"--{kind} {what} --in {quoted(name)}{where}")


def owner_line(path: str) -> str:
    """The last fix line of a file: what to do when the owner wrote it."""
    return (
        f"If the owner wrote this file, leave it out of the commit (git restore --staged -- {path}) and tell the owner"
    )


def note_fix(f: Finding) -> list[str]:
    """The fix lines of TMPL and PLACE."""
    path, parts = quoted(f.path), f.path.split("/")
    project = "/".join(parts[:2])
    if f.why == WHY["BOM"]:
        new = quoted(f.path + ".new")
        bom = f"""[ "$(head -c 3 {path})" = "$(printf '\\357\\273\\277')" ]"""  # the file on disk may be clean already
        cut = f"if {bom}; then tail -c +4 {path} > {new} && mv -- {new} {path}; fi && git add -- {path}"
        return [f"{cut}  # it takes the BOM off", owner_line(path)]
    if f.rule == "TMPL":
        kind = {"research": "research", "decisions": "decision"}.get(parts[2])
        if not kind:
            return ["Add what is missing to this file", owner_line(path)]
        out = [making(kind, project), "Move your text under its sections, or add what is missing to this file"]
        if parts[-1].lower() in FOLDER_PAGES:
            page = quoted(f"{project}/{parts[2]}/about.md")
            out.insert(0, f"If this text is about the folder itself, put it in {page}, the page of this folder")
        return [*out, owner_line(path)]
    file = parts[-1] if parts[-1].isascii() else last(suggestion(f.path, False))
    if len(parts) > 2:
        ways = "; ".join(making(kind, project) for kind in ("idea", "research", "decision"))
        return [
            f"git mv -- {path} {quoted(f'{project}/notes/{file}')}",
            "An idea is a line in ideas.md, a research note goes to research/ and a decision to decisions/, each made "
            f"by its command: {ways}",
            owner_line(path),
        ]
    stem = os.path.splitext(file)[0]
    name = stem if valid_name(stem) else "<English-Name>"
    folder = quoted(PROJECTS + name)
    completing = project_tool(f"--complete {name} --area <area-note>")
    return [
        f"git mv -- {path} {quoted(f'{PROJECTS}<project>/notes/{file}')}  # it belongs to an existing project",
        f"mkdir -p {folder} && git mv -- {path} {quoted(f'{PROJECTS}{name}/{name}.md')} && "
        f"{completing} && git add -A -- {folder}  # it starts a project",
        f"git mv -- {path} {quoted(f'00-Inbox/{file}')}  # it belongs to no project",
        owner_line(path),
    ]


def name_fix(f: Finding, past: bool) -> list[str]:
    """The fix lines of NAME and FNAME."""
    path = quoted(f.path)
    out = [f"git mv -- {path} {quoted(f.clean or suggestion(unmarked(f.path), f.rule == 'NAME'))}"]
    if past:
        return [*out, "If the owner wrote this file, leave it as it is and tell the owner"]
    out.append(owner_line(path))
    out.append("If this is a move, stage the old path too")
    if f.moved:
        out.append("If you moved and edited this file in one commit, commit the move alone first, then the edit")
    return out


def valid_name(name: str) -> bool:
    """True for a name new_project.py takes for a new project."""
    return bool(PROJECT_NAME.fullmatch(name)) and not VN.search(name)


def project_fix(root: Path, project: str, sets: list[set[str]]) -> list[str]:
    """The fix lines of NEWP, by what is on disk. No file of the project is moved out of it."""
    path, name = quoted(project), last(project)
    if complete(project_files(disk_files(root, project), project), sets):
        return [f"git add -- {path}"]
    rename, staging = [], path
    if not valid_name(name):
        name, new = "<English-Name>", quoted(PROJECTS + "<English-Name>")
        rename, staging = [f"mv -- {path} {new}"], f"{new} {path}"
    return [
        *rename,
        project_tool(f"--complete {name} --area <area-note>"),
        f"git add -A -- {staging}",
        "The notes of this project are judged at the next commit: --complete has listed, under refused_next, what "
        "would be refused and how to mend each",
    ]


def fixes(root: Path, f: Finding, sets: list[set[str]], projects: set[str], past: bool = False) -> list[str]:
    """The `fix:` lines of a refused finding; projects are the paths that have a NEWP or a PLACE finding too."""
    if f.rule == "NEWP":
        lines = project_fix(root, f.path, sets)
        if past:
            lines.append("If the owner made this project, leave it as it is and tell the owner")
    elif f.rule in ("TMPL", "PLACE"):
        lines = note_fix(f)
    elif f.path in projects:
        by_place = "the first line under PLACE gives this file its English name too"
        lines = ["the lines under NEWP give this project its English name" if f.rule == "NAME" else by_place]
    else:
        lines = name_fix(f, past)
    return [f"  fix: {ln}" for ln in lines]


def mending_order(f: Finding) -> tuple:
    """The deepest path first and a project last, and the text of a note before its name, so each fix line still finds
    its path after the ones above it."""
    return f.rule == "NEWP", -f.path.count("/"), f.path, f.rule != "TMPL"


def warning(f: Finding, tail: str = KEEP) -> str:
    """One warning line."""
    return f"[folder-check] warn {f.rule}: {shown(f.path)}: {f.why}; {tail}"


def name_lines(found: list[Finding]) -> list[str]:
    """The lines on the names that do not stop the save: NAME_LINES at most, the number of the rest, the advice."""
    out = [warning(f, KEEP if last(f.path).isascii() else PASSES) for f in found[:NAME_LINES]]
    if len(found) > NAME_LINES:
        out.append(f"[folder-check] {len(found) - NAME_LINES} more new names like these; none of them stops the save")
    return out if all(last(f.path).isascii() for f in found) else [*out, ADVICE]


def render(root: Path, found: list[Finding], view: View, mode: str) -> list[str]:
    """The lines of a commit in progress; the refused findings come last."""
    passed = [f for f in found if not f.refuses]
    out = [warning(f) for f in passed if f.rule not in ("NAME", "FNAME")]
    out += name_lines([f for f in passed if f.rule in ("NAME", "FNAME")])
    refused = sorted((f for f in found if f.refuses), key=mending_order)
    if os.environ.get("OBSIDIAN_GIT") == "1":
        return out + [warning(f, "Obsidian backup, not refused") for f in refused]
    if mode == "warn":
        return out + [warning(f, "not refused: folder_check is warn") for f in refused]
    projects = {f.path for f in refused if f.rule in ("NEWP", "PLACE")}
    for f in refused:
        out += [f"[folder-check] BLOCKED {f.rule}: {shown(f.path)}: {f.why}", *fixes(root, f, view.sets, projects)]
    if refused:
        out.append(
            "[folder-check] only what this commit adds is judged, never an old name. The fix lines are for a "
            "POSIX shell (Git Bash on Windows)."
        )
    return out


# ---- what entered already -------------------------------------------------------------------------------------------
def suspects(path: str) -> list[str]:
    """The path and the folders above it that a refusing rule could name."""
    if path.startswith(SKIP):
        return []
    projects = [d for d in folders_of(path) if d.startswith(PROJECTS) and d.count("/") == 1]
    return [p for p in (*folders_of(path), path) if p in projects or not last(p).isascii()]


def baseline(root: Path) -> str:
    """The first commit whose copy of this script holds MARKER; '' when there is none."""
    return "".join(git(root, "log", "--topo-order", f"-S{MARKER}", "--format=%H", "--", SCRIPT).splitlines()[-1:])


def absent(root: Path, asked: list[tuple[str, str]]) -> set[tuple[str, str]]:
    """Those of the (revision, path) pairs whose tree lacks the path, by one git process. A name that does not fit on
    one input line, or that git cannot be asked about, counts as absent: the full check of its commit decides."""
    lines = [(rev, p) for rev, p in asked if "\n" not in p]
    said = run_utf8(
        ["git", "-C", str(root), "cat-file", "--batch-check=%(objecttype)"],
        env=ENV,
        input="".join(f"{rev}:{p}\n" for rev, p in lines),
        check=True,
    ).stdout.splitlines()
    return set(asked) - {pair for pair, kind in zip(lines, said, strict=False) if kind in ("tree", "blob", "commit")}


def candidates(root: Path, since: str, fresh: set[str], scope: list[str]) -> Iterator[tuple[str, int, list[str]]]:
    """(commit, time, parents) of each commit since the baseline that brings in one of the suspect paths in `fresh`,
    the newest first. A rename shows as an added path in this pass; the full check of the commit sees it as a rename."""
    pass_ = ("log", "--topo-order", "-c", "--no-renames", "--no-show-signature", "--name-status", "--diff-filter=A")
    text = git(root, "--literal-pathspecs", *pass_, "--format=@%H %ct %P", f"{since}..HEAD", "--", *scope)
    commits = []
    for block in ("\n" + text).split("\n@")[1:]:
        head, _, rows = block.partition("\n")
        commit, when, *parents = head.split()
        paths = {p for c in read_rows(rows) for p in suspects(c.path)} & fresh if parents else set()
        commits.append((commit, int(when), parents, paths))
    new = absent(root, [(parents[0], p) for _, _, parents, paths in commits for p in sorted(paths)])
    for commit, when, parents, paths in commits:
        if any((parents[0], p) in new for p in paths):
            yield commit, when, parents


def judge_commit(root: Path, commit: str, parents: list[str]) -> list[Finding]:
    """The findings of a commit in the history, judged as the hook judges one."""
    rows = git(root, "diff-tree", "-r", "-M", "--name-status", "--diff-filter=AR", parents[0], commit)
    return judge(read_rows(rows), View(root, parents, commit)) if rows else []


def report(root: Path, since: str = "", scope: list[str] | None = None) -> list[Past]:
    """The refusing findings of the commits since the baseline whose path is still there and was not there at the
    baseline, the newest first. scope: only the commits that touch these paths."""
    since = since or baseline(root)
    if not since:
        return []
    now = names(root, "HEAD")
    fresh = now - names(root, since)
    today = View(root, ["HEAD"]).sets
    found: dict[tuple, Past] = {}
    for commit, when, parents in candidates(root, since, fresh, scope or []):
        for f in judge_commit(root, commit, parents):
            done = f.rule == "NEWP" and complete(project_files(now, f.path), today)
            if f.refuses and f.path in fresh and not done:
                found.setdefault((f.rule, f.path), Past(f, commit, when))
    return list(found.values())


def entered(root: Path) -> list[str]:
    """One warning line for each path of the report that this commit touches or adds to."""
    rows = git(root, "diff", "--cached", "-M", "--name-status", "--diff-filter=AMR", index=True)
    touched = [c.path for c in read_rows(rows)]
    scope = sorted({s[0] for s in map(suspects, touched) if s})
    if not scope:
        return []
    rules: dict[tuple, list] = {}
    for past in report(root, scope=scope if len(scope) <= FEW else None):
        if any(t == past.finding.path or t.startswith(past.finding.path + "/") for t in touched):
            rules.setdefault((past.finding.path, past.commit), []).append(past.finding.rule)
    return [
        f"[folder-check] warn {', '.join(sorted(r))}: {shown(path)}: already committed in {commit[:8]}; tell the "
        "owner, and change it only if the owner agrees or you made it in this session"
        for (path, commit), r in sorted(rules.items())
    ]


# ---- the three forms ------------------------------------------------------------------------------------------------
def staged(root: Path, raw: bytes) -> int:
    """The pre-commit form: print the findings; 3 when one of them refuses the commit."""
    mode = setting(root)
    # S14 S5: a root commit (a fresh install's first) creates every folder; there is no parent tree to judge
    if mode == "off" or not has_commit(root):
        return 0
    view = View(root, ["HEAD", *joining(root)])
    changes = read_changes(raw)
    lines = render(root, judge(changes, view) + note_findings(changes, view), view, mode)
    for ln in entered(root) + lines:
        print(ln)
    return 3 if any(ln.startswith("[folder-check] BLOCKED") for ln in lines) else 0


def print_report(root: Path, since: str, as_json: bool) -> int:
    """The report form."""
    found = report(root, since) if has_commit(root) else []
    sets = View(root, ["HEAD"]).sets if found else []
    projects = {p.finding.path for p in found if p.finding.rule == "NEWP"}
    rows = []
    for f, commit, when in sorted(found, key=lambda p: mending_order(p.finding)):
        day = datetime.datetime.fromtimestamp(when).date().isoformat()
        rows.append(
            {
                "rule": f.rule,
                "path": shown(f.path),
                "why": f.why,
                "commit": commit,
                "date": day,
                "fix": [ln.removeprefix("  fix: ") for ln in fixes(root, f, sets, projects, past=True)],
            }
        )
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    for r in rows:
        print(f"[folder-check] entered {r['rule']}: {r['path']}: {r['why']}; commit {r['commit'][:8]} of {r['date']}")
        print("".join(f"  fix: {ln}\n" for ln in r["fix"]), end="")
    return 0


def history(root: Path, rng: str) -> dict:
    """How many non-merge commits of rng the check would have named, by rule."""
    rows = [ln.split() for ln in git(root, "rev-list", "--no-merges", "--reverse", "--parents", rng).splitlines()]
    by_rule, warned, examples = Counter(), 0, []
    for commit, *parents in rows:
        hits = judge_commit(root, commit, parents) if parents else []
        if hits:
            warned += 1
            by_rule.update({h.rule for h in hits})
            if len(examples) < 25:
                examples.append([commit[:8], [[h.rule, shown(h.path)] for h in hits[:4]]])
    return {
        "range": rng,
        "commits": len(rows),
        "commits_warned": warned,
        "warn_share": round(warned / len(rows), 3) if rows else 0,
        "commits_by_rule": dict(by_rule),
        "examples": examples,
    }


def run(argv: list[str]) -> int:
    """The form the arguments name; 2 for an unknown one."""

    def value(name: str) -> str:
        return argv[argv.index(name) + 1] if name in argv[:-1] else ""

    root = Path(value("--root") or VAULT)
    if argv[0] == "--staged":
        return staged(root, sys.stdin.buffer.read())
    if argv[0] == "--report":
        return print_report(root, value("--since"), "--json" in argv)
    if argv[0] == "--range" and len(argv) > 1:
        print(json.dumps(history(root, argv[1]), ensure_ascii=False, indent=1))
        return 0
    print(f"folder_check: unknown option {argv[0]!r} (see --help)", file=sys.stderr)
    return 2


def main(argv: list | None = None) -> int:
    """Entry point. A git call that fails ends it with one line and exit 1, which never refuses a commit."""
    force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    try:
        return run(argv)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        said = (getattr(e, "stderr", None) or str(e)).strip().splitlines() or [""]
        print(f"[folder-check] nothing was checked: {type(e).__name__}: {shown(said[0])}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
