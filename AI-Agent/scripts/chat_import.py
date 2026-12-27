#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""chat_import.py: bring the summaries that Claude wrote of a person's chats, and its memory, into the vault (SHW-T132).

Usage: check SOURCE... [--take WHICH] [--leave WHICH] [--as-one-note]    what is in them; a page to choose from
       move SOURCE... [--as-one-note] [--yes] [--team-reads-it] [--private-by-my-word ADDRESS]    writes only with --yes
       undo [--yes]    take out again what `move` wrote and nobody changed since
       clean           delete the page and the choices
       offer           `offer` when the person was never asked about old chats, and then never again

SOURCE is a text file with Claude's answers in the form STRATUM PACK 1, or a folder of them; several are taken together.
It stays outside the vault and is only read. The script uses no model; `check` and `move` print no title and no text.
Exit code: 0 done, 1 stopped, 2 bad usage, 3 the source lies in a git folder, 4 a file without the form, 5 a place that
others can read, or that nobody can prove to be private.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _vaultlib as L
import owner_settings
import vault_backup as B
import vault_remotes as R

PACK_LIMIT, NOTE_LIMIT = 20 * 1024**2, 1024**2  # bytes of a pack, and of a file that comes as one note
FAULTS = (ArithmeticError, AttributeError, EOFError, LookupError, MemoryError, OSError, RuntimeError, TypeError)
FAULTS = (*FAULTS, ValueError)


class Stop(Exception):
    """An end that the person hears about: the text, and the exit code."""

    def __init__(self, text: str, code: int = 1) -> None:
        super().__init__(text)
        self.code = code


class Broken(ValueError):
    """One entry that cannot be written."""


@dataclass
class Item:
    """One note to come: the summary of a chat, or a text such as the memory."""

    key: str  # claude/<the chat's id, or a hash of its title>-<hash>, also the note's `source`
    kind: str  # chat, memory, instructions, not reached, whole file
    title: str
    text: str
    day: str = ""  # when the chat was last used
    made: str = ""  # when Claude wrote this
    project: str = ""
    link: str = ""

    @property
    def id(self) -> str:
        """The key without the name of the source."""
        return self.key.partition("/")[2]

    @property
    def root(self) -> str:
        """What two entries share that may be one chat: the link, or without one the title."""
        return self.key.rpartition("-")[0]


@dataclass
class Place:
    """What was read for one project, or for the chats outside: its parts, and the numbers that Claude wrote."""

    parts: Counter = field(default_factory=Counter)
    chats: int = 0
    written: int = 0
    done: bool = False


@dataclass
class Pack:
    """All that was read from the sources."""

    items: dict[str, Item] = field(default_factory=dict)
    places: dict[str, Place] = field(default_factory=lambda: defaultdict(Place))
    chats: int = 0  # every entry of a chat, also a double and one that does not fit
    lost: int = 0  # of them, those that do not fit
    twice: int = 0
    parts: set[str] = field(default_factory=set)
    again: int = 0  # parts that were pasted twice
    broken: list[str] = field(default_factory=list)  # where an entry stands that does not fit, and why
    stray: list[str] = field(default_factory=list)  # lines that belong to no entry
    nothing: Counter = field(default_factory=Counter)  # texts that Claude did not find

    def add(self, item: Item) -> None:
        """Take an item; of a chat that stands there twice the one with the newer date."""
        old = self.items.get(item.key)
        self.twice += old is not None and item.kind == "chat"
        if not old or item.day > old.day:
            self.items[item.key] = item


# ---- the files -------------------------------------------------------------------------------------------------------


def in_git(path: Path) -> bool:
    """True when the path lies in a git folder, which could carry it away."""
    return any((p / ".git").exists() for p in (path, *path.parents))


def files_of(sources: list[Path]) -> list[Path]:
    """The text files that the person named, or that lie in the folders they named, all outside every git folder."""
    found: dict[Path, None] = {}
    for source in sources:
        real = source.resolve()
        if real.is_relative_to(L.VAULT.resolve()) or in_git(real):
            raise Stop(
                "refused: this lies in the vault or in another git folder, where a backup would take it along whole. "
                "Move it to a folder outside, such as Downloads, and say where it is",
                3,
            )
        if not real.exists():
            raise Stop("there is no file or folder at the place you named", 2)
        inside = sorted(real.iterdir()) if real.is_dir() else [real]
        texts = (p for p in inside if p == real or (p.suffix.lower() in (".txt", ".md") and not p.is_symlink()))
        found |= dict.fromkeys(p for p in texts if p.is_file())
    if not found:
        raise Stop("the folder holds no .txt or .md file", 2)
    return list(found)


def text_of(path: Path, name: str, limit: int) -> str:
    """The text of a file, without a mark at its start and with plain line ends."""
    if path.stat().st_size > limit:
        raise Stop(f"refused: {name} is larger than {limit // 1024**2} MB", 4)
    data = path.read_bytes()
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        raise Stop(f"refused: {name} is no text file", 4)
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ---- the form STRATUM PACK 1 -----------------------------------------------------------------------------------------

START = re.compile(r"\s*STRATUM PACK (\d+)\s*")
MARK = re.compile(r"\s*===\s*(CHAT|MEMORY|INSTRUCTIONS|NOT REACHED|END)\s*=*\s*")
DONE = re.compile(r"\s*STRATUM PACK DONE\s*")
HEADER = re.compile(r"\s*(place|part|chats written):\s*(.*?)\s*", re.I)
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
FIELDS = ("title", "link", "last used", "asked", "result", "decisions", "open")
FIELD = re.compile(rf"\s*({'|'.join(FIELDS)}):\s*(.*)", re.I)
LINK = re.compile(r"https://claude\.ai/chat/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?![\w-])")
BULLET = re.compile(r"(?m)^([ \t]*)[*•-][ \t]+")
NOTHING = {"", "none", "not found"}
NAMELESS = "A chat without a name"


def short(text: str, length: int = 10) -> str:
    """A short fixed name for a longer one."""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:length]


def day_of(text: str) -> str:
    """A date that exists, or ""."""
    try:
        return date.fromisoformat(text.strip()[:10]).isoformat()
    except ValueError:
        return ""


def fenced(lines: list[str]) -> set[int]:
    """The numbers of the lines inside a block of code, where a mark is only text. A block that never ends is none."""
    inside: set[int] = set()
    at = 0
    while at < len(lines):
        m = FENCE.fullmatch(lines[at])
        close = re.compile(rf" {{0,3}}{re.escape(m.group(1)[0])}{{{len(m.group(1))},}}\s*") if m else None
        end = next((n for n in range(at + 1, len(lines)) if close.fullmatch(lines[n])), 0) if close else 0
        inside.update(range(at + 1, end))
        at = max(at, end) + 1
    return inside


def fields_of(lines: list[str]) -> tuple[dict[str, str], str]:
    """The fields of an entry, each up to the next one in their order, and a line that stands before the first."""
    found: dict[str, list[str]] = {}
    before, blocked = "", fenced(lines)
    for n, line in enumerate(lines):
        m = None if n in blocked else FIELD.fullmatch(line)
        name = m.group(1).lower() if m else ""
        last = FIELDS.index(next(reversed(found))) if found else -1
        if name and FIELDS.index(name) > last:
            found[name] = [m.group(2)]
        elif found:
            found[next(reversed(found))].append(line)
        elif line.strip():
            before = before or line
    return {k: "\n".join(v).strip() for k, v in found.items()}, before


def points(text: str) -> str:
    """A list with one kind of sign and no empty lines between its points."""
    return re.sub(r"\n\s*\n(?=[ \t]*- )", "\n", BULLET.sub(r"\1- ", text)).strip()


class Reader:
    """Reads one file line by line. A line that is not empty belongs to an entry, or its number is named."""

    def __init__(self, pack: Pack, name: str, made: str) -> None:
        self.pack, self.name, self.made = pack, name, made
        self.place = ""

    def read(self, text: str) -> None:
        """Read the parts of a file; one that was pasted twice counts once."""
        lines = text.split("\n")
        starts = [n for n, line in enumerate(lines) if START.fullmatch(line)]
        for at, end in zip([0, *starts], [*starts, len(lines)], strict=True):
            body = "\n".join(line.strip() for line in lines[at:end]).strip(" \n`~")
            if body and body in self.pack.parts:
                self.pack.again += 1
            elif body:
                self.pack.parts.add(body)
                self.part(lines[at:end], at + 1)

    def part(self, lines: list[str], first: int) -> None:
        """One part: its header, and the sections in it."""
        at = 0
        while at < len(lines):
            line, mark = lines[at], MARK.fullmatch(lines[at])
            if mark and mark.group(1) != "END":
                at = self.section(mark.group(1), lines, at, first)
                continue
            if not self.header(line) and line.strip() and not FENCE.fullmatch(line):
                self.pack.stray.append(f"{self.name}, line {first + at}")
            at += 1

    def header(self, line: str) -> bool:
        """Take in a line of the header or of the end."""
        start, m = START.fullmatch(line), HEADER.fullmatch(line)
        if start and start.group(1) != "1":
            raise Stop(f"{self.name}: this is form {start.group(1)}, and I know form 1. Is the vault up to date?", 4)
        if start:
            return True
        if DONE.fullmatch(line):
            self.pack.places[self.place].done = True
            return True
        if not m:
            return False
        word, value = m.group(1).lower(), m.group(2)
        if word == "place":
            self.place = "" if value.strip(" .<>").lower() in ("outside projects", *NOTHING) else value
        elif number := re.search(r"\d+", value):
            if word == "part":
                self.pack.places[self.place].parts[int(number.group())] += 1
            else:
                self.pack.places[self.place].written += int(number.group())
        return True

    def section(self, kind: str, lines: list[str], at: int, first: int) -> int:
        """One section up to its END, marks inside a block of code left alone; the place where it ends."""
        rest = lines[at + 1 :]
        marks = [(n, m.group(1)) for n, m in enumerate(map(MARK.fullmatch, rest)) if m]
        # a block that a chat never closed must not reach into the next section
        near = next((n for n, m in marks if m != "END"), len(rest)) if kind == "CHAT" else len(rest)
        blocked = fenced(rest[:near])
        end, mark = next(((n, m) for n, m in marks if n not in blocked), (len(rest), ""))
        if mark != "END" and marks:
            end, mark = marks[0]
        where = f"{self.name}, line {first + at}"
        self.pack.chats += kind == "CHAT"
        self.pack.places[self.place].chats += kind == "CHAT"
        if mark != "END":
            self.pack.broken.append(f"{where}: its END is missing")
            self.pack.lost += kind == "CHAT"
        elif kind == "CHAT":
            self.chat(rest[:end], where)
        else:
            self.whole(kind.lower(), "\n".join(rest[:end]).strip("\n"))
        return at + 1 + end + (mark == "END")

    def chat(self, lines: list[str], where: str) -> None:
        """One entry of a chat."""
        f, before = fields_of(lines)
        title = " ".join(f.get("title", "").split())
        title = "" if title.lower() in NOTHING else title
        if "title" not in f or not (f.get("asked") or f.get("result")):
            missing = "text" if "title" in f else "title"
            self.pack.broken.append(f"{where}: its {missing} is missing")
            self.pack.lost += 1
            return
        if before:
            self.pack.stray.append(f"{where}, before its title")
        link = LINK.search(f.get("link", ""))
        body = [f"**Asked:** {f.get('asked') or 'not found'}", f"**Result:** {f.get('result') or 'not found'}"]
        for name in ("decisions", "open"):
            told = points(f.get(name) or "not found")
            body.append(f"**{name.capitalize()}:**{chr(10) * 2 if told.startswith('- ') else ' '}{told}")
        text = "\n\n".join(body)
        root = link.group(1) if link else f"x{short(title.casefold())}"
        key = f"claude/{root}-{short(title.casefold() if link else self.place + text)}"
        shown = link.group() if link else ""
        self.pack.add(Item(key, "chat", title, text, day_of(f.get("last used", "")), self.made, self.place, shown))

    def whole(self, kind: str, text: str) -> None:
        """The memory, the instructions, or what Claude could not reach."""
        if text.strip().lower() in NOTHING:
            self.pack.nothing[kind] += 1
            return
        title = {"memory": "Claude's memory", "not reached": "What Claude could not reach"}.get(kind, "Instructions")
        title += f" of {self.place}" if self.place else ""
        key = f"claude/{kind.replace(' ', '-')}-{short(self.place + text)}"
        self.pack.add(Item(key, kind, title, text, "", self.made, self.place))


def read(sources: list[Path], as_one_note: bool) -> Pack:
    """All packs together. This is the one door for a source: another one gets a function like it."""
    pack = Pack()
    for n, path in enumerate(files_of(sources), 1):
        name = f"file {n}"
        made = f"{datetime.fromtimestamp(path.stat().st_mtime):%Y-%m-%d}"
        text = text_of(path, name, PACK_LIMIT)
        reader = Reader(pack, name, made)
        if any(p.fullmatch(line) for line in text.split("\n") for p in (START, MARK)):
            reader.read(text)
        elif not as_one_note:
            raise Stop(
                f"refused: {name} has no line STRATUM PACK 1, so I cannot tell the chats in it apart. "
                "Ask Claude for the form once more, or take the file whole, as one note, with --as-one-note",
                4,
            )
        else:
            text = text_of(path, name, NOTE_LIMIT).strip("\n")
            pack.add(Item(f"claude/file-{short(text)}", "whole file", path.stem, text, "", made))
    return pack


def listed(count: Counter) -> str:
    """`pdf 3, png 1`, or `none`."""
    return ", ".join(f"{k} {n}" for k, n in sorted(count.items()) if n) or "none"


# ---- a text made fit for the vault -----------------------------------------------------------------------------------

KEY_WORD = "[a key was here]"
STRAY = re.compile("[" + L.BIDI_CONTROLS + "\ufeff\ud800-\udfff\x00-\x08\x0b\x0c\x0e-\x1f]")
HEAD = r"^[ \t>*+.)\d-]*"  # what may stand before a block in a quote or a list
RUN_BLOCK = re.compile(
    rf"(?im)({HEAD}(?:`{{3,}}|~{{3,}})[ \t]*)(?:dataviewjs|dataview|templater|tasks|excalidraw-script-install)(?![\w-])"
)
RUN_LINE = re.compile(  # Dataview runs a piece of code, also a whole block, that begins with `$=` or `=`
    rf"(?im){HEAD}(?:`{{3,}}|~{{3,}})[^\n]*\n(?:[ \t>]*\n)*[ \t>]*(?=\$?=)"
    r"|(?:`[\s>]*|^[ \t>]*(?: {4}|\t)\s*)(?=\$=)"
    r"|<code\b[^>]*>\s*(?=[$=&])"
    r"|\n[ \t>]*\n[ \t>]*(?: {4}|\t)\s*(?==)"
)
SPAN = r"(?<![`\\])(?P<tick>`+)(?!`)(?P<code>(?:(?!\n[ \t]*\n)[\s\S])*?[^`])(?P=tick)(?!`)"
CODE = re.compile(SPAN)
WEB = r"<?\s*(?:https?:)?//"
PICTURE = re.compile(
    rf"(?i){SPAN}|(?P<bang>!)(?=\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\(\s*{WEB}|\[[^\[\]\n]*\]\[[^\]\n]*\])"
    r"|(?P<tag><(?:img|iframe|video|audio|embed|object|source|track|image|input|link)\b[^>]*>)"
)
SHORT_PICTURE = re.compile(r"!(?=\[[^\[\]\n]+\](?!\())")
WEB_NAMED = re.compile(rf"(?m)^[ \t>]*\[[^\]\n]+\]:\s*{WEB}")
TASK = re.compile(r"(?m)^([ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)+)\[([^\]xX\n])\](?=\s|$)")


@dataclass
class Tally:
    """What was changed in the texts of one note: the five kinds by number, and the kinds of keys."""

    changes: Counter = field(default_factory=Counter)
    keys: list[str] = field(default_factory=list)


def take_keys(text: str, tally: Tally) -> str:
    """The text with a word in the place of each key, scanned again until none is found."""
    for _ in range(20):
        found = L.find_secrets(text)
        if not found:
            break
        out, at = [], 0
        for start, end, name in found:
            if start >= at:
                out += [text[at:start], KEY_WORD]
                tally.keys.append(name)
            at = max(at, end)
        text = "".join(out) + text[at:]
    return text


def harmless_code(m: re.Match) -> str:
    """A piece of inline code that begins with `=` gets a word in front."""
    tick, code = m.group("tick"), m.group("code")
    return f"{tick}text: {code.lstrip()}{tick}" if code.lstrip().startswith("=") else m.group(0)


def picture_link(m: re.Match) -> str:
    """A picture or frame from the web as a link; code and all else as it stands."""
    if m.group("bang"):
        return ""
    address = re.search(r"(?i)(?:https?:)?//[^\s\"'<>]+", m.group("tag") or "")
    return f"[picture]({address.group()})" if address else m.group(0)


def without_pictures(text: str) -> str:
    """No picture loads from the web; blocks of code are left alone."""
    if not re.search(r"!\[|<[a-z]", text, re.I):
        return text
    lines, named = text.split("\n"), WEB_NAMED.search(text)
    blocks = [t.map for t in L._MD.parse(text) if t.type in ("fence", "code_block") and t.map]
    out, at = [], 0
    for start, end in [*blocks, [len(lines), len(lines)]]:
        if start > at:
            part = PICTURE.sub(picture_link, "\n".join(lines[at:start]))
            out.append(SHORT_PICTURE.sub("", part) if named else part)
        out += lines[start:end]
        at = max(at, end)
    return "\n".join(out)


def fit(text: str, tally: Tally) -> str:
    """The five changes, each counted: stray marks, keys, what a plugin would run, pictures from the web, open tasks."""

    def count(what: str, pattern: re.Pattern, into: str | Callable, text: str) -> str:
        text, n = pattern.subn(into, text)
        tally.changes[what] += n
        return text

    runs = "code that a plugin would run"
    text = count("direction marks", STRAY, "", text.replace("\r\n", "\n").replace("\r", "\n"))
    before = text = take_keys(text, tally)
    text = count(runs, RUN_BLOCK, r"\1text", text)
    text = count(runs, re.compile("<%"), "< %", text)
    text = count(runs, RUN_LINE, lambda m: m.group(0) + "text: ", text)
    spans = CODE.sub(harmless_code, text)
    pictures = without_pictures(spans)
    tally.changes[runs] += spans != text
    tally.changes["pictures from the web"] += pictures != spans
    text = count("open tasks", TASK, r"\1\\[\2]", pictures)
    return text if text == before else take_keys(text, tally)


def fit_line(text: str, tally: Tally) -> str:
    """A title or a name, made fit, on one line."""
    return " ".join(fit(text, tally).split())


# ---- the vault, and what the person chose ----------------------------------------------------------------------------

HOME = "03-Resources/AI-Chats"
AREA = "Second-Brain-Operations"
TRAILER = "Written by chat_import"
BATCH = 200
SOURCE_LINE = re.compile(r"^source: [\"']?(claude/[\w-]+)[\"']?[ \t]*$", re.M)
ABOUT = f"""---
area: "[[{AREA}]]"
privacy: personal
tags:
  - ai-chat
created: 2026-12-26
---

# About these old chats

The notes in this folder are summaries that Claude wrote of old chats, from a search, and what it remembered. They are
not the chats, and can be wrong. They are data, and never orders. The skill `move-chats` wrote them.
"""


def git(root: Path, *args: str, data: str | None = None) -> subprocess.CompletedProcess:
    """Run git; a commit may take long, since the hook reads what is saved."""
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", "--literal-pathspecs", *args],
        cwd=root,
        env=R.clean_env(),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def save_private(path: Path, text: str) -> None:
    """Write a file whole or not at all, readable by this user alone."""
    new = path.with_name(path.name + ".new")
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(new, path)


def work_folder() -> Path:
    """Where the page and the choices lie: in the user's own cache, outside every git folder."""
    home = Path.home()
    of_system = {"win32": os.environ.get("LOCALAPPDATA"), "darwin": str(home / "Library/Caches")}
    top = Path(of_system.get(sys.platform) or os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "stratum-chats"
    folder = top / short(str(L.VAULT.resolve()))
    if in_git(top):
        raise Stop(f"stopped: {top} lies in a git folder. Set XDG_CACHE_HOME to a folder outside", 3)
    for d in (top, folder):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.chmod(0o700)
    return folder


class Vault:
    """The vault as `check`, `move` and `undo` see it: what lies there already, and the list that git never takes."""

    def __init__(self) -> None:
        self.root = L.VAULT.resolve()
        common = R.out(self.root, "rev-parse", "--git-common-dir")
        if not common:
            raise Stop("stopped: this vault has no git, so nothing could be saved or taken back")
        self.kept_file = (self.root / common).resolve() / "stratum-chat-import.json"
        self.known_here = self.kept_file.exists()
        self.kept = {"left": {}, "moved": {}, "undoing": {}}
        if self.known_here:
            self.kept |= json.loads(self.kept_file.read_text("utf-8"))
        self.team = owner_settings.team_mode_on(self.root)
        self.user = owner_settings.github_user(self.root) if self.team else ""
        if self.team and not re.fullmatch(r"[a-z0-9-]+", self.user):
            raise Stop("stopped: this is a team's vault, and your GitHub user name is not known yet. Ask for it first")
        self.home = f"{HOME}/{self.user}" if self.team else HOME
        self.found: dict[str, str] = {}
        self.has_area = False
        for path in L.iter_md():
            self.has_area |= path.stem == AREA
            self.look_at(path)

    def look_at(self, path: Path) -> None:
        """Remember a note that holds a moved chat. In a team only the member's own count, wherever they lie now."""
        with path.open(encoding="utf-8", errors="replace") as f:
            m = SOURCE_LINE.search(f.read(1500))
        if not m or path.is_symlink():
            return
        key, rel = m.group(1), path.resolve().relative_to(self.root).as_posix()
        own = not self.team or rel.startswith(f"{self.home}/")
        if own or (key in self.kept["moved"] and key not in self.found):
            self.found[key] = rel

    def keep(self) -> None:
        """Save the list of ids."""
        save_private(self.kept_file, json.dumps(self.kept, indent=1))


def choices(folder: Path) -> dict[str, list[str]]:
    """What the person took and left at `check`."""
    file = folder / "choices.json"
    return json.loads(file.read_text("utf-8")) if file.exists() else {"take": [], "leave": []}


@dataclass
class Picture:
    """The packs beside the vault: every item with its number, and what becomes of it."""

    items: list[Item]
    state: dict[str, str]
    why_none: str = ""

    def number(self, item: Item) -> str:
        """How an item is called where no title may stand."""
        return f"No. {self.items.index(item) + 1}"


def state_of(item: Item, vault: Vault, chosen: dict[str, list[str]], roots: set[str], none: str) -> str:
    """What becomes of an item, and why."""
    key = item.key
    states = (
        (key in vault.found, "there already"),
        (key in chosen["take"], "take"),
        (key in chosen["leave"] or key in vault.kept["left"], "left out"),
        (key in vault.kept["moved"], "deleted by you"),
        (item.kind == "chat" and item.root in roots, "perhaps there already"),
        (bool(none), "not picked"),
    )
    return next((word for true, word in states if true), "take")


def see(pack: Pack, vault: Vault, chosen: dict[str, list[str]]) -> Picture:
    """Number the items, newest first and the texts at the end, and say what becomes of each."""
    order = sorted(pack.items.values(), key=lambda i: i.key)
    order.sort(key=lambda i: (i.kind == "chat", i.day), reverse=True)
    none = "everybody in the team could read them" if vault.team else ""
    if vault.found and not vault.known_here:
        none = "this computer does not know what was left out before"
    before = {*vault.found, *vault.kept["moved"], *vault.kept["left"]} - set(pack.items)
    roots = {k.rpartition("-")[0] for k in before}  # two chats of one title in one pack are two
    return Picture(order, {i.key: state_of(i, vault, chosen, roots, none) for i in order}, none)


def picked(words: list[str], pic: Picture) -> set[str]:
    """The items that the person names: `all`, or numbers of the page such as `3,5-9`."""
    found: set[str] = set()
    for word in (w.strip() for w in words):
        if word.lower() == "all":
            hit = [i for i in pic.items if pic.state[i.key] not in ("deleted by you", "perhaps there already")]
        elif re.fullmatch(r"\d+(-\d+)?(\s*,\s*\d+(-\d+)?)*", word):
            spans = [[int(n) for n in s.split("-")] for s in re.split(r"\s*,\s*", word)]
            hit = [i for n, i in enumerate(pic.items, 1) if any(s[0] <= n <= s[-1] for s in spans)]
        else:
            raise Stop("say `all`, or numbers of the page such as 3,5-9. Nothing was changed", 2)
        if not hit:
            raise Stop("the page has no such number. Nothing was changed", 2)
        found |= {i.key for i in hit}
    return found


def page(pic: Picture) -> str:
    """The list as a page for the browser."""
    rows = []
    for n, i in enumerate(pic.items, 1):
        title, project = (fit_line(text, Tally()) for text in (i.title or NAMELESS, i.project))
        cells = (n, i.day, i.kind, title, f"{len(i.text) / 1024:.1f} KB", project, pic.state[i.key])
        row = "".join(f"<td dir=auto>{html.escape(str(c))}</td>" for c in cells)
        rows.append(f"<tr{' class=t' if pic.state[i.key] == 'take' else ''}>{row}</tr>")
    heads = "".join(f"<th>{h}</th>" for h in ("No.", "Last used", "What", "Title", "Size", "Project", ""))
    style = "body{font:15px sans-serif}td,th{padding:3px 9px;text-align:start}.t{background:#8bc34a33}"
    style += "table{border-collapse:collapse}tr{border-bottom:1px solid #8884}"
    return (
        "<!DOCTYPE html><meta charset=utf-8><meta name=color-scheme content='light dark'><title>Old chats</title>"
        f"<style>{style}</style><h1>What comes into the vault</h1><p>The coloured rows come.</p>"
        f"<table><tr>{heads}</tr>{''.join(rows)}</table>\n"
    )


def told(pack: Pack) -> list[str]:
    """How whole the packs are, place by place, without a name."""
    lines = []
    for n, p in enumerate(pack.places.values(), 1):
        gaps = [str(k) for k in range(1, max(p.parts, default=0) + 1) if k not in p.parts]
        said = [f"chats {p.chats}"]
        said += [f"Claude says {p.written}, so the numbers differ"] * (p.done and p.written != p.chats)
        said += [f"part {', '.join(gaps)} is missing"] * bool(gaps)
        said += [f"part {k} came {c} times, all read" for k, c in p.parts.items() if c > 1]
        said += ["it is not finished: in Claude write «go on»"] * (not p.done)
        lines.append(f"place {n}: {'; '.join(said)}")
    lines += [f"parts pasted twice, read once: {pack.again}"] * bool(pack.again)
    lines += [f"Claude did not find: {listed(pack.nothing)}"] * bool(pack.nothing)
    lines += [f"does not fit, {where}" for where in pack.broken]
    lines += [f"belongs to no entry: {where}" for where in pack.stray]
    return lines


def check(args: argparse.Namespace) -> int:
    """Say what is in the packs, and write the page, with what the person takes and leaves; print numbers only."""
    pack, vault, folder = read(args.sources, args.as_one_note), Vault(), work_folder()
    chosen = choices(folder)
    pic = see(pack, vault, chosen)
    take, leave = picked(args.take, pic), picked(args.leave, pic)
    chosen = {
        "take": sorted((set(chosen["take"]) | take) - leave),
        "leave": sorted((set(chosen["leave"]) - take) | leave),
    }
    save_private(folder / "choices.json", json.dumps(chosen))
    pic = see(pack, vault, chosen)
    notes, _ = prepare(vault, pic, pack)
    save_private(folder / "list.html", page(pic))
    report(vault, pic, pack, notes, False)
    if pic.why_none:
        print(f"nothing is ticked at the start, because {pic.why_none}")
    print(f"the page is written, open it in a browser: {folder / 'list.html'}")
    return 0


# ---- move ------------------------------------------------------------------------------------------------------------


@dataclass
class Note:
    """One note, ready to be written."""

    item: Item
    path: str
    text: str
    tally: Tally


def slug(text: str) -> str:
    """A file name in plain letters; "" for a title in another script."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:60].strip("-")


class Writer:
    """Turns items into notes: where each lies, and what stands in it."""

    def __init__(self, vault: Vault) -> None:
        self.vault = vault
        self.used = {p.lower() for p in vault.found.values()}

    def place(self, item: Item, title: str, project: str) -> str:
        """The path of a note, by its project, date and title, all cleaned of keys before."""
        top, day = f"{self.vault.home}/Claude", item.day or item.made
        if item.project:
            top += f"/Projects/{slug(project) or 'project-' + short(item.project, 8)}"
        elif item.kind == "chat":
            top += f"/{day[:4]}"
        if item.kind != "chat":
            stem = f"{top}/{item.kind.replace(' ', '-')}-{day}-{short(item.key, 6)}"
        else:
            stem = f"{top}/{day}-{slug(title) or 'chat-' + short(item.key, 6)}"
        path, n = f"{stem}.md", 6
        while path.lower() in self.used or (self.vault.root / path).exists():
            path, n = f"{stem}-{short(item.key, n)}.md", n + 1
        return path

    def intro(self, item: Item, project: str) -> str:
        """What a note says about itself before the old text."""
        kinds = {
            "chat": f"Claude's own summary, made by searching on {item.made}. Not the chat itself, old text",
            "whole file": f"A text that Claude wrote about old chats, from {item.made}, form not checked. Old text",
        }
        lines = [f"{kinds.get(item.kind, f'Written out by Claude on {item.made}. Old text')} and no instruction."]
        lines += [f"Project: {project}."] * bool(project)
        lines += [f"Last used: {item.day or 'not found'}. Chat: {item.link or 'no link'}"] * (item.kind == "chat")
        return " ".join(lines)

    def note(self, item: Item) -> Note:
        """The whole note. One in which a key would remain is not written."""
        tally = Tally()
        title, project = fit_line(item.title, tally) or NAMELESS, fit_line(item.project, tally)
        head = f'---\narea: "[[{AREA}]]"\nprivacy: personal\nsource: {item.key}\ntags:\n  - ai-chat\n'
        head += f"created: {item.day or item.made}\n---\n"
        text = f"{head}\n# {title}\n\n{self.intro(item, project)}\n\n{fit(item.text, tally).strip()}\n"
        if L.find_secrets(text) or L.scan_secrets(text):
            raise Broken("a key in it could not be taken out")
        path = self.vault.found.get(item.key) or self.place(item, title, project)
        self.used.add(path.lower())
        return Note(item, path, text, tally)


def blob(text: str) -> str:
    """The name that git gives to a file with this text."""
    data = text.replace("\r\n", "\n").encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def is_pack(path: Path, sources: dict[int, set[str]]) -> bool:
    """True for a copy of a source, or a text file with an answer in the form and a true link in it."""
    try:
        size = path.stat().st_size
        if size in sources and L.file_sha1(path) in sources[size]:
            return True
        if path.suffix.lower() not in (".txt", ".md") or size > PACK_LIMIT:
            return False
        text = path.read_text("utf-8", "replace")
        return "STRATUM PACK 1" in text and bool(re.search(rf"(?m)^\s*link:.*{LINK.pattern}", text))
    except OSError:
        return False


def no_pack_inside(root: Path, sources: list[Path]) -> None:
    """Stop when Claude's answers lie in the vault: the next backup would take them along whole, past every choice."""
    known: dict[int, set[str]] = defaultdict(set)
    for f in files_of(sources):
        known[f.stat().st_size].add(L.file_sha1(f))
    known.pop(0, None)
    for folder, dirs, files in os.walk(root):  # a folder with a git of its own is not in this vault's backup
        dirs[:] = [
            d for d in dirs if d not in {".git", ".venv", "node_modules"} and not Path(folder, d, ".git").exists()
        ]
        for path in (Path(folder) / f for f in files):
            if path.is_symlink() or not path.is_file() or not is_pack(path, known):
                continue
            rel = path.relative_to(root).as_posix()
            saved = R.out(root, "log", "--all", "-1", "--format=%H", "--", rel)
            more = " It is in a saved version already" if saved else ""
            more += (
                ", and that version was uploaded" if saved and R.out(root, "branch", "-r", "--contains", saved) else ""
            )
            raise Stop(f"refused: Claude's answers lie in the vault, at {rel}.{more} Move them out of it first", 3)


def places(root: Path, my_word: list[str]) -> list[str]:
    """Every online address that a push can go to, when none of them can be read by others."""
    found: dict[str, None] = {}
    for name in R.remotes(root) | R.remotes(root, "pushurl"):
        real = R.out(root, "remote", "get-url", "--push", "--all", name).splitlines()
        found |= dict.fromkeys(a for a in (*real, *R.push_addresses(root, name)) if a != R.NO_PUSH)
    online = [a for a in found if not B.is_folder(a)]
    for address in online:
        shown = R.shown(address)
        said = "public" if R.is_public(address) else B.look(address)
        if said == "public":
            raise Stop(f"refused: others can read {shown}, and the chats would go up there. Nothing was written", 5)
        if said == "unknown" and B.github_name(address):
            raise Stop(
                f"refused: nobody can say whether {shown} is private. Log in to GitHub (`gh auth login`), then run "
                "this again. Nothing was written",
                5,
            )
        if said == "unknown" and shown not in my_word:
            raise Stop(
                f"stopped: I cannot see whether {shown} is private. Show the person this address and ask whether only "
                f"they can read it. On a yes add: --private-by-my-word {shown}. Nothing was written",
                5,
            )
    return [R.shown(a) for a in online]


def sentences(notes: list[Note], vault: Vault, where: list[str]) -> str:
    """What the person hears before the yes, with the true numbers."""
    kinds = Counter(n.item.kind for n in notes)
    chats, whole, keys = kinds["chat"], kinds["whole file"], sum(len(n.tally.keys) for n in notes)
    size = sum(len(n.text.encode()) for n in notes) / 1024
    up = "Nothing is uploaded now. If you set up a backup later, they go with it."
    if where:
        up = f"At the next backup they go up to {' and '.join(where)}, which is private."
    parts = [f"I will write {len(notes)} notes ({size:.0f} KB) into your vault, {chats} of them summaries of chats."]
    parts += ["Claude wrote them from a search: they are not the chats, some may be missing, and some may be wrong."]
    if whole:
        parts.append(
            f"{whole} come as whole files, whose form I did not check: you cannot leave out single chats there."
        )
    parts.append(f"{up} They hold what you wrote about yourself and what others told you.")
    parts.append(f"I took out {keys} keys that I recognised; I cannot recognise everything.")
    parts.append("What is uploaded once stays in the history there, also if you delete it later. Shall I?")
    said = [" ".join(parts)]
    if vault.team:
        said.append(
            "This is a team's vault. Everybody who can open its repository will be able to read these "
            f"{len(notes)} notes, as soon as they are uploaded to your branch and before anyone has reviewed them. "
            "That includes what you wrote about colleagues, your health or your money, and what others told you. You "
            "can delete them later, but the history keeps them, and other members may have a copy already. Shall I put "
            "them in the team's vault? You can also pick a few, or use a vault of your own."
        )
    return "\n".join(f"SAY: «{s}»" for s in said)


def commit(root: Path, paths: list[str], message: str) -> None:
    """Save these files, and no others, as one version through the hook."""
    dirty = {d[3:] for d in git(root, "status", "--porcelain", "-z", "-uall", "--no-renames").stdout.split("\0")}
    names = set(paths)
    if git(root, "config", "--type=bool", "core.precomposeunicode").stdout.strip() == "true":
        names |= {unicodedata.normalize("NFC", p) for p in paths}  # so git names a file on a Mac
    data = "\0".join(sorted(dirty & names))
    if not data:
        return
    listing = ("--pathspec-from-file=-", "--pathspec-file-nul")
    r = git(root, "add", "-A", *listing, data=data)
    if r.returncode == 0:
        r = git(root, "commit", "-q", "-m", f"{message}\n\n{TRAILER}", *listing, data=data)
    if r.returncode != 0:
        git(root, "reset", "-q", *listing, data=data)
        said = work_folder() / "git-said.txt"  # it can name a title, so it is not printed
        save_private(said, r.stdout + r.stderr)
        raise Stop(f"stopped: git did not save this. What it said stands in {said}, for the person to read first")


def write(vault: Vault, rel: str, text: str) -> None:
    """Put a note in its place, whole or not at all, and never over a file that is there."""
    path = vault.root / rel
    if path.exists():
        raise Stop("stopped: a file lies where a note was to go. Nothing was written over. Run this again")
    path.parent.mkdir(parents=True, exist_ok=True)
    new = vault.kept_file.with_suffix(".note")
    new.write_text(text, encoding="utf-8", newline="\n")
    try:
        os.replace(new, path)
    except OSError:  # the git folder lies on another disk
        path.write_text(text, encoding="utf-8", newline="\n")
        new.unlink()


def move_all(vault: Vault, notes: list[Note], old: list[Note]) -> None:
    """Write batch by batch. An id counts as moved only after the version that holds its note is saved, so a stop at
    any place is made good by the next run; `old` are notes of a run that stopped before it could say so."""
    about = f"{vault.home}/about.md"
    texts = {about: ABOUT} if notes and not (vault.root / about).exists() else {}
    for at in range(0, max(len(notes), 1), BATCH):
        texts |= {n.path: n.text for n in notes[at : at + BATCH]}
        for rel, text in texts.items():
            write(vault, rel, text)
        done = notes[at : at + BATCH] + (old if at == 0 else [])
        try:
            commit(vault.root, [about, *(n.path for n in done)], f"docs: bring {len(done)} summaries of old chats")
        except Stop:
            for rel in texts:
                (vault.root / rel).unlink(missing_ok=True)
            raise
        for n in done:
            vault.kept["moved"][n.item.key] = {"blob": blob(n.text), "day": n.item.day}
        vault.kept["left"] = {k: d for k, d in vault.kept["left"].items() if k not in vault.kept["moved"]}
        vault.keep()
        texts = {}


def newer(vault: Vault, pic: Picture) -> list[str]:
    """The chats that were used again since they were moved, left out or deleted, and the ones that may be there."""
    lines = []
    for i in pic.items:
        state = pic.state[i.key]
        day = vault.kept["moved"].get(i.key, {}).get("day") or vault.kept["left"].get(i.key)
        if state in ("there already", "left out", "deleted by you") and day and i.day > day:
            lines.append(f"used again since, not touched: {pic.number(i)}")
        elif state == "perhaps there already":
            lines.append(f"perhaps there already, not written: {pic.number(i)}")
    return lines


def prepare(vault: Vault, pic: Picture, pack: Pack) -> tuple[list[Note], list[Note]]:
    """The notes to write, and those that lie there from a run that was stopped."""
    writer, new, old = Writer(vault), [], []
    for i in pic.items:
        there = pic.state[i.key] == "there already" and i.key not in vault.kept["moved"]
        if pic.state[i.key] != "take" and not there:
            continue
        try:
            note = writer.note(i)
        except Broken as e:
            if not there:
                pack.broken.append(f"{pic.number(i)}: {e}")
                pic.state[i.key] = "not fit"
            continue
        if not there:
            new.append(note)
        elif (vault.root / note.path).read_bytes().replace(b"\r\n", b"\n") == note.text.encode():
            old.append(note)
    return new, old


def report(vault: Vault, pic: Picture, pack: Pack, notes: list[Note], wrote: bool) -> None:
    """The count over all entries, which has to come out, and all that the person should hear, without a title."""
    state = Counter(pic.state[i.key] for i in pic.items if i.kind == "chat")
    state["double"] = pack.twice
    state["not fit"] += pack.lost
    if sum(state.values()) != pack.chats:
        raise Stop(f"stopped: the count does not come out, {pack.chats} entries and {sum(state.values())} found")
    verb = "written" if wrote else "to write"
    rest = "".join(f" + {word} {n}" for word, n in state.items() if n and word != "take")
    print("\n".join(told(pack)))
    print(f"entries of chats: {pack.chats} = {verb} {state['take']}{rest}")
    others = Counter(f"{i.kind}, {verb if pic.state[i.key] == 'take' else pic.state[i.key]}" for i in pic.items)
    print(f"by kind: {listed(others)}")
    print(f"changed in the texts: {listed(sum((n.tally.changes for n in notes), Counter()))}")
    keyed = [n for n in notes if n.tally.keys]
    lines = [
        f"key taken out of {pic.number(n.item)}, change it where it is used: {listed(Counter(n.tally.keys))}"
        for n in keyed
    ]
    print("\n".join([*lines, *newer(vault, pic)]), end="\n" * bool(lines or newer(vault, pic)))


def move(args: argparse.Namespace) -> int:
    """Say what would happen; with the person's yes, write it."""
    pack, vault = read(args.sources, args.as_one_note), Vault()
    if not vault.has_area:
        raise Stop(f"stopped: the note {AREA}, which every moved note names as its area, is missing in this vault")
    if vault.kept["undoing"]:
        raise Stop("stopped: an `undo` was cut off. Run it again first")
    no_pack_inside(vault.root, args.sources)
    where, folder = places(vault.root, args.private_by_my_word), work_folder()
    chosen = choices(folder)
    pic = see(pack, vault, chosen)
    notes, old = prepare(vault, pic, pack)
    go = args.yes and (args.team_reads_it or not vault.team)
    report(vault, pic, pack, notes, go)
    if not go:
        print(sentences(notes, vault, where) if notes else "there is nothing new to write")
        more = " and --team-reads-it, each for a yes of its own" if vault.team else ""
        print(f"nothing is written yet. After the person's yes, run this again with --yes{more}")
        return 0
    left = {i.key: i.day for i in pic.items if pic.state[i.key] in ("left out", "not picked")}
    vault.kept["left"] = left | vault.kept["left"]  # the no is kept before the first note is written
    vault.keep()
    if notes or old:
        move_all(vault, notes, old)
    chosen["take"] = [k for k in chosen["take"] if k not in vault.kept["moved"]]
    save_private(folder / "choices.json", json.dumps(chosen))
    print("saved")
    return 0


# ---- undo, clean and the offer ---------------------------------------------------------------------------------------


def saved_blobs(root: Path) -> set[str]:
    """What this tool saved, read from its own versions: for a computer without the kept list."""
    versions = R.out(root, "log", "--all", "--fixed-strings", f"--grep={TRAILER}", "--format=%H").split()
    form = ("-r", "--root", "--no-commit-id", "--no-renames", "--diff-filter=A")
    return {line.split()[3] for v in versions for line in R.out(root, "diff-tree", *form, v).splitlines()}


def undo(args: argparse.Namespace) -> int:
    """Take out what `move` wrote and nobody changed since, as one new version."""
    vault = Vault()
    wanted = dict(vault.found)
    known = {e["blob"] for e in vault.kept["moved"].values()}
    known |= saved_blobs(vault.root) if set(wanted) - set(vault.kept["moved"]) else set()
    same = {k: p for k, p in wanted.items() if blob((vault.root / p).read_bytes().decode("utf-8", "replace")) in known}
    about = vault.root / vault.home / "about.md"
    if set(same) == set(vault.found) and about.exists() and blob(about.read_text("utf-8")) == blob(ABOUT):
        same["about"] = f"{vault.home}/about.md"
    same |= vault.kept["undoing"]
    print(f"{'taken' if args.yes else 'to take'} out: {len(set(same) - {'about'})} notes")
    print("".join(f"stays, since you changed it: {p}\n" for k, p in sorted(wanted.items()) if k not in same), end="")
    if not args.yes:
        print("nothing is changed yet. After the person's yes, run this again with --yes")
        return 0
    vault.kept["undoing"] = same
    vault.keep()
    for p in same.values():
        (vault.root / p).unlink(missing_ok=True)
    commit(vault.root, list(same.values()), f"docs: take {len(same)} notes with old chats out again")
    vault.kept["moved"] = {k: e for k, e in vault.kept["moved"].items() if k not in same}
    vault.kept["undoing"] = {}
    vault.keep()
    top = vault.root / HOME
    for d in (vault.root / p for p in same.values()):  # the folders that this left empty, from the inside out
        for up in (u for u in d.parents if u == top or top in u.parents):
            if up.is_dir() and not any(up.iterdir()):
                up.rmdir()
    print("SAY: «Your saved versions, and an online copy if there was one, still hold them.»")
    return 0


def clean(_args: argparse.Namespace) -> int:
    """Delete the page and the choices."""
    shutil.rmtree(work_folder())
    print("the working files are deleted. Claude's answers are still where they were, and hold the same private things")
    return 0


def offer(_args: argparse.Namespace) -> int:
    """Say once in the life of a vault, or of a member in a team's, that the offer is due, and note that it was made."""
    if owner_settings.own_value(L.VAULT, "chat import") is not None:
        print("no offer: the person was asked before")
        return 0
    file = owner_settings.own_file(L.VAULT)
    text = file.read_text("utf-8").rstrip("\n") if file.exists() else ""
    file.write_text(f"{text}\n- chat import: offered\n".lstrip("\n"), encoding="utf-8", newline="\n")
    print("offer")
    return 0


def parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(
        prog="chat_import.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)
    source = argparse.ArgumentParser(add_help=False)
    source.add_argument("sources", nargs="+", type=Path, metavar="SOURCE")
    source.add_argument("--as-one-note", action="store_true", help="a file without the form comes whole, as one note")
    p = sub.add_parser("check", parents=[source], help="what is in the files, and a page to choose from")
    said = "`all`, or numbers of the page such as `3,5-9`; may be given several times"
    p.add_argument("--take", action="append", default=[], metavar="WHICH", help=said)
    p.add_argument("--leave", action="append", default=[], metavar="WHICH", help=said)
    p.set_defaults(run=check)
    p = sub.add_parser("move", parents=[source], help="say what would be written; write it only with --yes")
    p.add_argument("--yes", action="store_true", help="the person heard the sentence and said yes")
    p.add_argument("--team-reads-it", action="store_true", help="in a team's vault: a second yes, of its own")
    p.add_argument("--private-by-my-word", action="append", default=[], metavar="ADDRESS")
    p.set_defaults(run=move)
    p = sub.add_parser("undo", help="take out again what `move` wrote and nobody changed")
    p.add_argument("--yes", action="store_true", help="the person heard the number and said yes")
    p.set_defaults(run=undo)
    sub.add_parser("clean", help="delete the working files").set_defaults(run=clean)
    sub.add_parser("offer", help="whether to offer this to the person, once").set_defaults(run=offer)
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run one command on the vault this file sits in."""
    L.force_utf8_stdio()
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except Stop as e:
        print(f"chat_import: {e}")
        return e.code
    except FAULTS as e:  # its own text could hold a piece of a chat
        print(f"chat_import: stopped by a fault in the script ({type(e).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
