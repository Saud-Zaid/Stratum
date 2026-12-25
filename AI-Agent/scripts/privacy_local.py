#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""privacy_local.py (SHW-T05): a note marked `privacy: local` stays on this machine; every other note is backed up.

Neither the text nor the name of a local note enters a commit or a push. The commit goes on without the note; only a
push that would carry one is refused. A local note has no copy on GitHub: keep your own copy.

For the owner or an agent (paths are relative to the vault's root):
  set <note>            write `privacy: local` into the note, take it out of git and list it
  add <file>            the same for an attachment; its content is not touched
  unset <path> ...      back to ordinary files (`privacy: private`); they go up with the next backup
  list                  the local files of this vault, and the folder of the dated copies
  restore-copy <note>   put the newest dated copy back; a note that exists is replaced only with --force
  clean-unpushed        after a refused push: one new commit in place of the commits that were never pushed. The old
                        ones stay on a local branch. It asks first; --yes is for an agent that has the owner's yes.
For the git hooks:
  --staged              pre-commit: check the list against the disk, take local files out of the commit, keep copies.
                        Exit 3 refuses a .gitignore that newly hides a note (owner.md hidden_note_check: block|warn|off)
  message <file>        commit-msg: take the names of local files out of the commit message
  push-check <remote> <url>   pre-push, git's lines on stdin: exit 3 refuses the push

A local file that is moved, renamed or deleted without `vault_move.py` stays on the list. The next save knows it at its
new place by its content. Where a new file only could be it (the same file number, kind or name, or a line of its text),
that file stays out of the backup until `set`, `add` or `unset` answers for it, and everything else is saved.

Everything it keeps is inside this clone's git folder and is never shared: the list is a block in info/exclude, which
is what git reads; the rest is in stratum-local/ (state.json, searched.json and the dated copies, ten for each note).
git may overwrite or clean an ignored file without asking, so the copies are the only way back, and text written since
the last commit has none. Exit code: 0 done, 1 an error or a refusal to act, 2 bad arguments, 3 a refused commit or
push.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from owner_settings import owner_word  # noqa: E402

BEGIN = "# stratum: local files (privacy: local), written by privacy_local.py; change them with its set, add and unset"
END = "# stratum: end of the local files"
EXACT = "#= "  # the line above an entry whose name holds a control character: the exact name, as JSON
STORE = "stratum-local"
SEARCHED = "searched.json"  # the notes that need no second look for UTF-16
COMMAND = "AI-Agent/vault-python AI-Agent/scripts/privacy_local.py"
NOTE_EXT = (".md", ".markdown")
NOTE_FOLDERS = ("00-Inbox", "01-Projects", "02-Areas", "03-Resources", "04-Archive")
OTHER_VALUES = {"personal", "private", "shareable"}
KEEP_COPIES = 10
KEEP_NOTICES = 60
REFUSED = 3
SHOWN = 5  # notes named one by one when a .gitignore hides many
# Folders that programs make (SHW-T62), and every folder whose name starts with a dot: nobody keeps notes in them.
PROGRAM_FOLDERS = ("node_modules", "bower_components", "jspm_packages", "web_modules", "site-packages")
PROGRAM_FOLDERS += ("__pycache__", "__pypackages__", "htmlcov")
# Ordinary words that programs use as well. A person may keep notes under them, so what is hidden there is always told.
PROGRAM_WORDS = ("dist", "build", "target", "vendor", "venv", "env", "coverage")
CHUNK = 200  # paths in one git call: a command line has a limit
ZERO = re.compile(r"0+")
KEY_LINE = re.compile(r"""["']?privacy["']?\s*:""", re.IGNORECASE)
LOCAL_LINE = re.compile(r"""["']?privacy["']?\s*:\s*["']?local["']?\s*(#.*)?""", re.IGNORECASE)
BREAK = re.compile(r"\r\n|\n|\r")
CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")  # and the marks that turn text around

NO_COPY = "{0} stays on this machine (privacy: local) and has no copy on GitHub."
HISTORY = "{0}: its earlier versions stay in the history; what was uploaded before is still there."
DEVICES = "{0}: other devices and teammates lose the file at their next pull."
OWN_COPY = "{0}: git may overwrite or clean a file that it ignores, so keep your own copy."
ORDINARY = "{0} is ordinary again: its header no longer says `privacy: local`. It goes up with the next backup."
UNREADABLE = "{0} is still kept off GitHub: its header gives no clear `privacy` value. To back it up: {1} unset {2}"
STILL = "{0} is still kept off GitHub: it is on the list of local files, whatever its header says. "
STILL += "To back it up: {1} unset {2}"
BACK = "{0} is back at its place and stays on this machine. To back it up: {1} unset {2}"
BY_LIST = (
    "{0} is kept on this machine by the list. No mark was written into it, because it is not saved as UTF-8. "
    "To add the mark, save it as UTF-8, for example in Notepad or VS Code, and run `{1}` again."
)
WIDE = "{0} is saved as UTF-16, so the vault's other tools cannot read its properties. Save it as UTF-8 in an editor "
WIDE += "where the encoding can be chosen, such as Notepad or VS Code."
FORGOTTEN = "{0} is no longer on the list of local files, and its file is gone. A file that comes back there is an "
FORGOTTEN += "ordinary one and goes up with the next backup."
OLDER = "{0} is kept off GitHub: a note that is local now was at this path, and this may be an older version of it. "
OLDER += "To back it up: {1} unset {2}"
CHANGED = "{0}: the text on disk is not your last copy. To put your copy back: {1} restore-copy {2} --force"
UNKNOWN = "{0}: `privacy: {1}` is not a value this vault knows (personal, private, shareable, local); it is backed up."
UNPUSHED = (
    "{0}: commits that were never pushed still hold it, so the next push is refused. Then run: {1} clean-unpushed"
)
# Extensions that one file can change between when a program saves it (SHW-T70). Every other one stands for itself.
KINDS = (("csv", "tsv", "xls", "xlsx", "ods"), ("doc", "docx", "odt", "rtf", "txt", "pdf"))
KINDS += (("jpg", "jpeg", "png", "heic", "webp", "gif"),)
UTF16 = (("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"))  # each byte order and the mark that shows it
FS_IOC_GETVERSION = 0x80087601  # Linux: the call that reads the generation of a file
EMPTY = ("e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",)  # git's id of an empty file, with SHA-1 and with SHA-256
EMPTY += ("473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",)
# Files in the git folder that show an operation which is half done.
HALF_DONE = {"MERGE_HEAD": "merge", "rebase-merge": "rebase", "rebase-apply": "rebase", "CHERRY_PICK_HEAD": "pick"}
DOCTOR = "AI-Agent/vault-python AI-Agent/scripts/vault_doctor.py --check"
HIDDEN = "{0}: a .gitignore does not keep it off GitHub: the name goes up in that file, and a rename uploads the note. "
HIDDEN += "To keep it on this machine, run: {1} set {2} and take the line out of .gitignore"
HIDES = "{0} hides {1} files ending in .md, so they are in no backup: {2}. "
HIDES += "If one of them is a note of yours, change the line that hides it."


# The word that follows privacy_local.py in each hook, and the one form of the call that surely stops the hook: at the
# start of a line, run by an interpreter, and with an exit behind it. stratum-hooklib.sh has the same patterns.
HOOKS = {"pre-commit": "--staged", "pre-push": "push-check", "commit-msg": "message"}
CALLS = (
    r"""((printf|echo) [^|;&#]*[|] *)?(stratum_privacy [a-z]+ +)?("[^"]*"|[$][A-Za-z_{}]+|[^ "'|;&#]*py[^ "'|;&#]*) +"""
)
CALLS += r"""("[^"|;&#]*|[^ "'|;&#]*)privacy_local[.]py"? +%s( ([^|;&#]|>&)*)?[|][|] *exit +[1-9]"""
OPENS = re.compile(r"(if|while|until|for|case) |[A-Za-z_][A-Za-z0-9_]* *[(][)]|[{(]")
CLOSED = re.compile(r"[;&] *(fi|done|esac)([^A-Za-z]|$)|[})] *$")
LIBRARY = "stratum-hooklib.sh"
LIBRARY_GUARD = "stratum_guard_old_push"  # the function of the library that checks a push for an old pre-push


class Refused(Exception):
    """The tool stops here; the message is for the person who ran it."""


class Header(NamedTuple):
    """What the first block of a note says about privacy: local, ordinary, absent, empty, unknown, broken or none."""

    state: str
    value: str = ""


class Staged(NamedTuple):
    """One line of `git diff --raw`: the status letter, the new mode, the new object and the path."""

    status: str
    mode: str
    oid: str
    path: str


class Place(NamedTuple):
    """A listed file that left its place, as the last save knew it: its file number and the hashes of its lines. The
    place is empty, or another file has it now."""

    path: str
    empty: bool
    file: str
    lines: frozenset


class NewFile(NamedTuple):
    """A file that a local one could have become. Lines are read from notes and .txt files only."""

    path: str
    file: str
    lines: frozenset
    says_local: bool


class Moved(NamedTuple):
    """What the search of a save found: the files that are local for sure, those that wait for an answer, and the
    listed paths whose turn comes at the next save."""

    sure: set
    held: set
    later: set


class Lost(NamedTuple):
    """A file that a commit deletes (`new` is empty) or changes, with the objects before and after."""

    path: str
    old: str
    new: str


# ---- git and text --------------------------------------------------------------------------------------------------
def git_bytes(root: Path, *args: str, data: bytes | None = None, env: dict | None = None, may: int = 0) -> bytes:
    """git's output, run in the vault. A hook's own GIT_* variables stay, so the index of the commit is the one that
    is read and changed. An exit code over `may` raises."""
    cmd = ["git", "-C", str(root), "-c", "core.quotepath=off", *args]
    done = subprocess.run(cmd, input=data, capture_output=True, env=env, check=False)
    if done.returncode > may or done.returncode < 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Refused(f"git {args[0]} failed: {lines[0] if lines else done.returncode}")
    return done.stdout


def git_text(root: Path, *args: str, data: bytes | None = None, env: dict | None = None, may: int = 0) -> str:
    """git_bytes, decoded so that a file name of any bytes comes back whole."""
    return git_bytes(root, *args, data=data, env=env, may=may).decode("utf-8", "surrogateescape")


def raw(text: str) -> bytes:
    """The bytes git printed for `text`."""
    return text.encode("utf-8", "surrogateescape")


def shown(path: str) -> str:
    """A file name that is safe to print: one line, with no control character."""
    text = CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", path)
    return raw(text).decode("utf-8", "replace")


def quoted(path: str) -> str:
    """A file name inside a printed command."""
    if CONTROL.search(path):
        body = path.replace("\\", "\\\\").replace("'", "\\'")
        return "$'" + shown_escapes(body) + "'"
    return shlex.quote(shown(path))


def shown_escapes(text: str) -> str:
    """Control characters as the escapes that the shell's $'...' form reads back."""
    return CONTROL.sub(lambda m: "".join(f"\\x{b:02x}" for b in m.group().encode("utf-8")), text)


def say(line: str, path: str) -> str:
    """One of the lines above, filled in for a path."""
    return line.format(shown(path), COMMAND, quoted(path))


def chunks(items: list) -> Iterator[list]:
    """The items in groups that fit on a command line."""
    for i in range(0, len(items), CHUNK):
        yield items[i : i + CHUNK]


def is_note(path: str) -> bool:
    """A file whose header is read."""
    return path.lower().endswith(NOTE_EXT)


def write_file(path: Path, data: bytes) -> None:
    """Write beside the file and swap it in, so that a stop half way leaves the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".privacy-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        if path.exists():
            shutil.copymode(path, name)
        os.replace(name, path)
    except OSError:
        Path(name).unlink(missing_ok=True)
        raise


# ---- the value -----------------------------------------------------------------------------------------------------
def encoding_of(data: bytes) -> str:
    """UTF-16 when the note begins with one of its marks, or with `---` written in it; else UTF-8 (SHW-T83). Nothing is
    guessed from the bytes further on."""
    return next((code for code, mark in UTF16 if data.startswith((mark, "---".encode(code)))), "utf-8")


def odd_end(data: bytes) -> int:
    """1 when a UTF-16 note has half a letter at its end, as after a line that a program added in UTF-8; else 0."""
    return len(data) % 2 if encoding_of(data) != "utf-8" else 0


def decoded(data: bytes) -> str:
    """The text of a note, without a mark at its start. What cannot be read becomes a replacement sign."""
    return data[: len(data) - odd_end(data)].decode(encoding_of(data), "replace").lstrip("\ufeff")


def header_lines(data: bytes) -> tuple[list, bool] | None:
    """(the lines between the first two --- lines, closed); None when the file does not start with one. A block that is
    never closed is read up to its first empty line."""
    lines = BREAK.split(decoded(data))
    if lines[0].rstrip() != "---":
        return None
    for i, line in enumerate(lines[1:], 1):
        if line.rstrip() in ("---", "..."):
            return lines[1:i], True
    empty = next((i for i, line in enumerate(lines) if not line.strip()), len(lines))
    return lines[1:empty], False


def flat(value: Any, depth: int = 0) -> list:
    """The words of a value, a list or a list in a list included, without quotes, spaces or case."""
    if isinstance(value, list):
        return [w for v in value for w in flat(v, depth + 1)] if depth < 4 else []
    return [str(value).strip().strip("\"'").strip().casefold()]


def load_header(lines: list) -> Any:
    """The header as plain strings; None when it is not valid YAML."""
    import yaml

    try:
        return yaml.load("\n".join(lines), Loader=getattr(yaml, "CBaseLoader", yaml.BaseLoader))
    except (yaml.YAMLError, RecursionError):
        return None


def read_header(data: bytes) -> Header:
    """What a note says about privacy. Whatever can be read as local is local."""
    found = header_lines(data)
    if found is None:
        return Header("none")
    lines, closed = found
    if any(LOCAL_LINE.fullmatch(line.rstrip()) for line in lines):
        return Header("local")
    loaded = load_header(lines) if closed else None
    if not isinstance(loaded, dict):
        at_fault = any(KEY_LINE.match(line) and "local" in line.casefold() for line in lines)
        return Header("local" if at_fault else "broken")
    values = [v for k, v in loaded.items() if str(k).strip().casefold() == "privacy"]
    return judge_words([w for v in values for w in flat(v)]) if values else Header("absent")


def judge_words(words: list) -> Header:
    """The state of a `privacy` key from the words of its value."""
    if "local" in words:
        return Header("local")
    given = [w for w in words if w not in ("", "~", "null")]
    if not given:
        return Header("empty")
    odd = [w for w in given if w not in OTHER_VALUES]
    return Header("unknown", odd[0]) if odd else Header("ordinary")


def body_lines(data: bytes) -> set:
    """The lines of a note's text that can tell it from another note."""
    lines = BREAK.split(decoded(data))
    found = header_lines(data)
    if found and found[1]:
        lines = lines[len(found[0]) + 2 :]
    return {line.strip() for line in lines if len(line.strip()) > 2}


def short_hash(line: str) -> str:
    """Sixteen hex signs that stand for a line. They stay in the state file and are never printed."""
    return hashlib.sha256(line.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def line_hashes(data: bytes) -> frozenset:
    """The body lines of a text as hashes."""
    return frozenset(short_hash(line) for line in body_lines(data))


def unreadable(data: bytes) -> bool:
    """No properties can be read, and the text holds a zero character, as a picture, UTF-32 or UTF-16 without a mark
    does. Nothing is ever written into such a file."""
    return header_lines(data) is None and "\0" in decoded(data)


def with_value(data: bytes, value: str) -> bytes:
    """The note with `privacy: <value>`; every other byte stays. A list under the old value goes with it.
    The line is written in the note's own encoding."""
    found, code = header_lines(data), encoding_of(data)
    how = "surrogateescape" if code == "utf-8" else "surrogatepass"  # each gives every byte back as it was
    whole = len(data) - odd_end(data)
    text, odd = data[:whole].decode(code, how), data[whole:]
    mark = "\ufeff" if text.startswith("\ufeff") else ""
    text = text[len(mark) :]
    end = (BREAK.search(text) or [os.linesep])[0]
    if found is None or not found[1]:
        return f"{mark}---{end}privacy: {value}{end}---{end}{text}".encode(code, how) + odd
    rows = re.findall(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+", text)
    head, rest = rows[1 : len(found[0]) + 1], rows[len(found[0]) + 1 :]
    kept, done, skipping = [], False, False
    for row in head:
        if KEY_LINE.match(row):
            kept += [] if done else [f"privacy: {value}{end}"]
            done = skipping = True
        elif not (skipping and re.match(r"\s+\S|-\s", row)):
            skipping = False
            kept.append(row)
    kept += [] if done else [f"privacy: {value}{end}"]
    return "".join([mark, rows[0], *kept, *rest]).encode(code, how) + odd


# ---- what the tool keeps -------------------------------------------------------------------------------------------
def entry_lines(path: str) -> list:
    """The lines of the exclude file that match this one file."""
    line = "/" + CONTROL.sub("?", re.sub(r"([\\*?\[\]#! ])", r"\\\1", path))
    return [EXACT + json.dumps(path), line] if CONTROL.search(path) else [line]


def read_block(text: str) -> list:
    """The listed paths of an exclude file."""
    out: list = []
    exact, inside = None, False
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if line in (BEGIN, END):
            inside = line == BEGIN
        elif inside and line.startswith(EXACT):
            exact = json.loads(line[len(EXACT) :])
        elif inside and line.startswith("/"):
            out.append(exact or re.sub(r"\\(.)", r"\1", line[1:]))
            exact = None
    return list(dict.fromkeys(out))


def write_block(text: str, paths: list) -> str:
    """The exclude file with the listed paths in its block, and everything else as it was."""
    kept, inside = [], False
    for line in text.split("\n"):
        if line.rstrip("\r") in (BEGIN, END):
            inside = line.rstrip("\r") == BEGIN
        elif not inside or not line.startswith(("/", EXACT)):
            kept.append(line)
    body = "\n".join(kept).rstrip("\n")
    block = [BEGIN, *(line for p in sorted(paths) for line in entry_lines(p)), END] if paths else []
    return "\n".join([*([body] if body else []), *block]) + "\n"


def git_folders(root: Path) -> tuple[Path, Path]:
    """(the git folder of this working tree, the one that all working trees of the clone share)."""
    out = git_text(root, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir").splitlines()
    return Path(out[0]), Path(out[1])


def listed(root: Path) -> list:
    """The local files of the vault. Raises OSError, ValueError or Refused when the list cannot be read."""
    exclude = git_folders(root)[1] / "info" / "exclude"
    return read_block(raw_text(exclude)) if exclude.exists() else []


def raw_text(path: Path) -> str:
    """A file's text, any bytes in it kept."""
    return path.read_bytes().decode("utf-8", "surrogateescape")


@dataclass
class Store:
    """The list and what goes with it, read from the git folder and written back by save()."""

    root: Path
    git_dir: Path
    common: Path
    paths: list
    state: dict

    @property
    def main_tree(self) -> bool:
        """False in a linked working tree: it does not hold ignored files, and it shares the list."""
        return self.git_dir == self.common

    @property
    def copies(self) -> Path:
        """The folder of the dated copies."""
        return self.common / STORE / "copies"

    def attachments(self) -> dict:
        """{path: [object ids]} of the listed files that are not notes."""
        return self.state["attachments"]

    def ids(self, path: str) -> list:
        """The object ids of the content that a listed file had at the saves."""
        return self.attachments().get(path, []) or self.state["seen"].get(path, {}).get("ids", [])

    def add_ids(self, path: str, ids: Iterable) -> None:
        """Remember more content of a listed file."""
        known = list(dict.fromkeys([*self.ids(path), *ids]))
        if is_note(path):
            self.state["seen"].setdefault(path, {"file": "", "lines": []})["ids"] = known
        else:
            self.attachments()[path] = known

    def enter(self, path: str) -> None:
        """List a path. The ids that an ordinary period let through at it no longer open it."""
        if path not in self.paths:
            self.paths.append(path)
        if path in self.state["former"]:
            self.state["former"][path] = []

    def leave(self, path: str, former: bool = True) -> None:
        """Take a path off the list; without `former` the push step forgets it (only `unset` does that)."""
        self.paths = [p for p in self.paths if p != path]
        for table in ("attachments", "seen", "gone", "waits"):
            self.state[table].pop(path, None)
        for key in ("marks", "taken"):
            self.state[key] = [p for p in self.state[key] if p != path]
        if former:
            self.was_local(path)

    def rename(self, old: str, new: str, keep_old: bool = False) -> None:
        """Give a listed path a new name, with everything the state holds for it; the old one is remembered as a former
        path. With `keep_old` both are listed: a move calls it so before the files move, and without it afterwards."""
        if old == new or old not in self.paths:
            return
        self.enter(new)
        self._copy_record(old, new, keep_old)
        for key in ("marks", "leftover", "taken"):
            if old in self.state[key] and new not in self.state[key]:
                self.state[key].append(new)
        for path, names in self.state["waits"].items():
            if old in names:
                both = [n for name in names for n in ([old, new] if name == old else [name])]
                self.state["waits"][path] = list(dict.fromkeys(n for n in both if keep_old or n != old))
        if not keep_old:
            self.leave(old)

    def _copy_record(self, old: str, new: str, keep_old: bool) -> None:
        """What the state holds by path. A move calls this twice, and the second call takes nothing back."""
        seen, gone, waits = (self.state[key] for key in ("seen", "gone", "waits"))
        if old in seen and (keep_old or new not in seen):
            seen[new] = {**seen[old], "ids": self.ids(new) if is_note(new) else []}
        if old in seen or not is_note(new):
            self.add_ids(new, self.ids(old))
        if old in gone:
            gone[new] = gone[old]
        if old in waits:
            waits[new] = list(waits[old])

    def was_local(self, path: str) -> None:
        """Remember a path that a local file had."""
        self.state["former"].setdefault(path, [])

    def had_names(self, names: Iterable) -> None:
        """Remember the earlier names of a file. A file that is at such a name now is another one, which came after this
        file had left it, so that one object is ordinary."""
        for name in names:
            if name not in self.paths and name not in self.state["former"]:
                now = content_id(self.root, name) if (self.root / name).is_file() else ""
                self.state["former"][name] = [now] if now else []

    def mark(self, path: str) -> None:
        """From now on nothing in the file takes the path off the list; only a command does."""
        if path not in self.state["marks"]:
            self.state["marks"].append(path)

    def tell(self, lines: list) -> None:
        """Keep lines for the next session start: Obsidian does not show what a hook prints."""
        self.state["notices"] = list(dict.fromkeys([*self.state["notices"], *lines]))[-KEEP_NOTICES:]

    def save(self) -> None:
        """Write the list first: what is listed is safe even when the rest fails."""
        exclude = self.common / "info" / "exclude"
        before = raw_text(exclude) if exclude.exists() else ""
        if self.paths != read_block(before):
            write_file(exclude, raw(write_block(before, self.paths)))
        f = self.common / STORE / "state.json"
        text = json.dumps(self.state, indent=1, sort_keys=True) + "\n"
        if any(self.state.values()) or f.exists():
            if not f.exists() or f.read_text(encoding="utf-8") != text:
                write_file(f, text.encode("utf-8"))


def open_store(root: Path) -> Store:
    """Read the list and the state of a vault."""
    git_dir, common = git_folders(root)
    state = {"attachments": {}, "copied": [], "dropped": [], "former": {}, "leftover": [], "marks": [], "notices": []}
    # seen: {path: what a save remembers of the file}; gone: {path: did its absence set the mark}, for the paths whose
    # file was looked for; waits: {held file: the local files that it could be}; taken: the listed paths that another
    # file has now, while the local one is likely the held one
    state |= {"seen": {}, "gone": {}, "waits": {}, "taken": []}
    f = common / STORE / "state.json"
    if f.exists():
        state.update(json.loads(f.read_text(encoding="utf-8")))
    return Store(root, git_dir, common, listed(root), state)


# ---- the index and the disk ----------------------------------------------------------------------------------------
def rows(out: str) -> list:
    """The Staged rows of a `--raw -z --no-renames` listing."""
    parts = out.split("\0")
    found = []
    for meta, path in zip(parts[0::2], parts[1::2]):
        _old, mode, _oid, oid, status = meta.lstrip(":").split()
        found.append(Staged(status[0], mode, oid, path))
    return found


def staged_raw(root: Path, env: dict | None = None) -> str:
    """git's raw listing of what the commit changes."""
    return git_text(root, "diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", env=env)


def staged(root: Path) -> list:
    """What the commit changes."""
    return rows(staged_raw(root))


def in_index(root: Path, paths: list) -> dict:
    """{path: object id} of those paths that git tracks."""
    found = {}
    for part in chunks(paths):
        for row in git_text(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *part).split("\0"):
            meta, _tab, path = row.partition("\t")
            if path:
                found[path] = meta.split()[1]
    return {p: found[p] for p in paths if p in found}


def in_head(root: Path, paths: list) -> dict:
    """{path: object id} of those paths that the last commit holds."""
    if not git_bytes(root, "rev-parse", "-q", "--verify", "HEAD", may=1):
        return {}
    found = {}
    for part in chunks(paths):
        for row in git_text(root, "--literal-pathspecs", "ls-tree", "-r", "-z", "HEAD", "--", *part).split("\0"):
            meta, _tab, path = row.partition("\t")
            if path:
                found[path] = meta.split()[2]
    return {p: found[p] for p in paths if p in found}


def blobs(root: Path, oids: Iterable) -> Iterator[tuple[str, bytes]]:
    """(id, content) of each object, a few hundred at a time."""
    for part in chunks(list(dict.fromkeys(oids))):
        out = git_bytes(root, "cat-file", "--batch", data="".join(f"{o}\n" for o in part).encode())
        at = 0
        for oid in part:
            end = out.index(b"\n", at)
            fields = out[at:end].split()
            size = int(fields[2]) if len(fields) == 3 else -1
            if size >= 0:
                yield oid, out[end + 1 : end + 1 + size]
            at = end + 1 + (size + 1 if size >= 0 else 0)


def headers(root: Path, oids: Iterable) -> dict:
    """{object id: Header} of notes."""
    return {oid: read_header(data) for oid, data in blobs(root, oids)}


def out_of_index(root: Path, paths: list) -> None:
    """git no longer tracks these paths; the files stay on disk."""
    if paths:
        git_bytes(root, "update-index", "--force-remove", "-z", "--stdin", data=raw("".join(f"{p}\0" for p in paths)))


def on_disk(root: Path, path: str) -> bytes | None:
    """The bytes of a file; None when there is no file at the path or it cannot be read."""
    f = root / path
    try:
        return f.read_bytes() if f.is_file() else None
    except OSError:
        return None


def content_id(root: Path, path: str, write: bool = False) -> str:
    """The object id git gives the file on disk; '' for an empty one, whose id every empty file has."""
    if not (root / path).stat().st_size:
        return ""
    extra = ["-w"] if write else []
    return git_text(root, "hash-object", *extra, f"--path={path}", "--stdin", data=on_disk(root, path) or b"").strip()


def git_quoted(path: str) -> str:
    """A path as one line for git: in git's quoted form when it holds a control sign or starts with a quote mark."""
    if not CONTROL.search(path) and not path.startswith('"'):
        return path
    signs = (chr(b) if 32 <= b < 127 and b not in (34, 92) else f"\\{b:03o}" for b in raw(path))
    return '"' + "".join(signs) + '"'


def disk_ids(root: Path, paths: Iterable) -> dict:
    """{path: object id} of these files on disk, in one git call. An empty or unreadable file has none."""
    full = [p for p in paths if (root / p).is_file() and (root / p).stat().st_size and os.access(root / p, os.R_OK)]
    if not full:
        return {}
    data = raw("".join(f"{git_quoted(p)}\n" for p in full))
    ids = git_text(root, "hash-object", "--stdin-paths", data=data).split()
    if len(ids) != len(full):
        raise Refused("git hash-object gave another number of ids than files")
    return dict(zip(full, ids))


def file_number(root: Path, path: str) -> str:
    """The number that the system gives a file, which a rename does not change; '' when there is none. On Linux the
    file's generation follows it."""
    try:
        found = (root / path).lstat()
    except OSError:
        return ""
    return f"{found.st_dev}:{found.st_ino}{generation(root / path)}" if found.st_ino else ""


def generation(file: Path) -> str:
    """Linux gives the number of a deleted file to the next new one, and this count tells the two apart. '' on another
    system, and on a disk that has no such count."""
    if not sys.platform.startswith("linux") or not file.is_file():
        return ""
    import fcntl

    try:
        with file.open("rb") as f:
            return ":" + str(int.from_bytes(fcntl.ioctl(f, FS_IOC_GETVERSION, bytes(8))[:4], sys.byteorder))
    except OSError:
        return ""


def same_file(one: str, two: str) -> bool:
    """Two file numbers stand for one file. An older record has only the first two parts."""
    return bool(one and two) and all(a == b for a, b in zip(one.split(":"), two.split(":")))


def surely_same_file(one: str, two: str) -> bool:
    """Two file numbers stand for one file beyond doubt: they are equal, and on Linux they have the generation, because
    a number alone can be one that a deleted file left behind."""
    return bool(one) and one == two and (one.count(":") > 1 or not sys.platform.startswith("linux"))


def tree(root: Path, rev: str) -> dict:
    """{path: object id} of every file of a commit; {} when there is no such commit."""
    if not git_bytes(root, "rev-parse", "-q", "--verify", rev, may=1):
        return {}
    pairs = (row.partition("\t") for row in git_text(root, "ls-tree", "-r", "-z", rev).split("\0"))
    return {path: meta.split()[2] for meta, _tab, path in pairs if path}


def copy_folder(store: Store, path: str) -> Path:
    """The folder of one note's copies: its name for a person, and a hash that tells equal names apart."""
    name = re.sub(r"[^\w.-]+", "_", shown(path.rsplit("/", 1)[-1]))[:60]
    return store.copies / f"{name}-{hashlib.sha256(raw(path)).hexdigest()[:10]}"


def copies_of(store: Store, path: str) -> list:
    """The dated copies of a note, oldest first."""
    d = copy_folder(store, path)
    return sorted(d.iterdir()) if d.is_dir() else []


def newest_copy(store: Store, path: str) -> bytes | None:
    """The text of the newest copy, or None."""
    found = copies_of(store, path)
    return found[-1].read_bytes() if found else None


def keep_copy(store: Store, path: str) -> None:
    """A new dated copy when the note's own header says local and its text is not the newest copy's."""
    data = on_disk(store.root, path)
    if data is None or read_header(data).state != "local" or data == newest_copy(store, path):
        return
    folder = copy_folder(store, path)
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
    last = copies_of(store, path)
    if last and last[-1].stem >= stamp:  # the clock went back: stay behind the newest name
        stamp = last[-1].stem + "a"
    write_file(folder / f"{stamp}.md", data)
    for old in copies_of(store, path)[:-KEEP_COPIES]:
        old.unlink()


# ---- the names a note had before -----------------------------------------------------------------------------------
def alike(root: Path, compare: list, path: str, lost: list, env: dict | None = None) -> set:
    """The deleted path that the new file `path` may come from. git's own guess goes down to 1% likeness, because a
    header on a short note hides a rename. One name too many costs a refused push; one too few uploads the text."""
    found = set()
    for part in chunks([row.path for row in lost if row.new == ""]):
        args = [compare[0], "-M1%", "-l0", "--diff-filter=R", "--name-status", "-z", *compare[1:], "--", path, *part]
        out = git_text(root, "--literal-pathspecs", *args, env=env).split("\0")
        found |= {old for status, old in zip(out, out[1:]) if re.fullmatch(r"R\d+", status)}
    return found


def shares_text(root: Path, path_oid: str, lost: list) -> set:
    """The notes that lost a line of text which the new note holds, and the deleted notes that were empty. A changed
    note counts too: a new note may have taken the name before the backup saw the rename."""
    notes = [row for row in lost if is_note(row.path)]
    texts = dict(blobs(root, [path_oid, *(o for row in notes for o in (row.old, row.new) if o)]))
    note = body_lines(texts.get(path_oid, b""))
    found = set()
    for row in notes:
        old = texts.get(row.old, b"")
        moved = note & (body_lines(old) - body_lines(texts.get(row.new, b"")))
        if moved or not (row.new or old.strip()):
            found.add(row.path)
    return found


def losses(out: str) -> list:
    """The deleted and the changed files of a raw listing."""
    parts = out.split("\0")
    found = []
    for meta, path in zip(parts[0::2], parts[1::2]):
        mode, _mode, old, new, status = meta.lstrip(":").split()
        if status[0] in "DM" and mode != "160000":
            found.append(Lost(path, old, "" if status == "D" else new))
    return found


def names_in_index(root: Path, path: str, oid: str, env: dict | None = None) -> set:
    """The old names of a file that the index adds at `path`, among the files that it deletes or changes."""
    lost = losses(staged_raw(root, env))
    if not lost:
        return set()
    same_text = shares_text(root, oid, lost) if is_note(path) else set()
    return alike(root, ["diff", "--cached"], path, lost, env) | same_text


def names_in_history(root: Path, start: Iterable) -> set:
    """Every earlier name of these tracked files in the history of HEAD, one rename after the other."""
    todo, seen = list(start), set()
    while todo:
        path = todo.pop()
        if path in seen or len(seen) > 500:
            continue
        seen.add(path)
        adds = git_text(
            root, "--literal-pathspecs", "log", "--diff-filter=A", "--no-renames", "--format=%H", "HEAD", "--", path
        )
        for commit in adds.split():
            todo += names_in_commit(root, commit, path)
    return seen


def names_in_commit(root: Path, commit: str, path: str) -> set:
    """The old names of a file that `commit` adds at `path`, among the files that it deletes or changes."""
    if not git_bytes(root, "rev-parse", "-q", "--verify", f"{commit}^", may=1):
        return set()
    pair = [f"{commit}^", commit]
    out = git_text(root, "diff-tree", "-r", "--raw", "-z", "--no-abbrev", "--no-renames", *pair)
    lost = losses(out)
    if not lost:
        return set()
    oid = next((r.oid for r in rows(out) if r.path == path and is_note(path)), "")
    return alike(root, ["diff-tree", "-r", *pair], path, lost) | (shares_text(root, oid, lost) if oid else set())


# ---- the hooks that keep the promise -------------------------------------------------------------------------------
def hook_folder(root: Path) -> Path:
    """The folder of the hooks: the one git is told to use, else the vault's .githooks (a copy that was never set up,
    as in CI), else git's own."""
    told = git_text(root, "config", "--get", "core.hooksPath", may=1).strip()
    if not told and (root / ".githooks").is_dir():
        return root / ".githooks"
    return Path(git_text(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())


def hook_runs(file: Path) -> bool:
    """git runs this hook: it is there, and it has the run permission (Windows has none)."""
    return file.is_file() and (os.name == "nt" or os.access(file, os.X_OK))


def surely_reached(text: str, pattern: str) -> bool:
    """A line of a shell script matches, outside every block that starts at the left edge and before an exit there."""
    depth = 0
    for line in text.replace("\r", "").replace("\\\n", " ").split("\n"):
        if OPENS.match(line) and not CLOSED.search(line):
            depth += 1
        elif re.match(r"(fi|done|esac)([^A-Za-z]|$)|[})]", line):
            depth -= 1
        elif depth == 0 and re.match(r"(exit|exec)([^A-Za-z]|$)", line):
            return False
        elif depth == 0 and re.match(pattern, line):
            return True
    return False


def hook_step(root: Path, hook: str) -> str:
    """Does this hook surely call the privacy step? «yes»; «no»; «doubt» when it names the script in a line of code, but
    not in the form that surely stops the hook."""
    file = hook_folder(root) / hook
    if not hook_runs(file):
        return "no"
    text = raw_text(file)
    if surely_reached(text, CALLS % HOOKS[hook]):
        return "yes"
    return "doubt" if any("privacy_local" in re.sub(r"(^|\s)#.*", "", line) for line in text.split("\n")) else "no"


def old_hooks(root: Path) -> dict:
    """{hook: «no» or «doubt»} of the vault's hooks that do not surely call the privacy step. A vault without a
    .githooks folder has no hooks of a release, so it has no old ones."""
    if not (root / ".githooks").is_dir():
        return {}
    found = {hook: hook_step(root, hook) for hook in HOOKS}
    return {hook: state for hook, state in found.items() if state != "yes"}


def keep_command(root: Path, path: str) -> str:
    """The command that keeps one note of git's index on this machine. A note that is gone from the disk only has to
    leave git too."""
    if not os.path.lexists(root / path):
        return f"git add -u -- {quoted(path)}"
    return f"{COMMAND} set {quoted(path)}"


def stopped(root: Path, paths: list, hook: str) -> list:
    """The last lines of a refusal, for a person who does not know git: what happened, why, that nothing is lost, what
    to do, and what this does not undo. Only the line after them is for a technical reader."""
    names = ", ".join(shown(p) for p in paths[:SHOWN]) + (f" and {len(paths) - SHOWN} more" if paths[SHOWN:] else "")
    one = len(paths) == 1
    why = f"{names} {'is' if one else 'are'} marked to stay on this computer, but would have gone up"
    if hook == "pre-commit":
        what, why = "backup", why + "."
        how = "run this in the vault's folder" if one else "run these lines in the vault's folder"
        do = [f"  {keep_command(root, path)}" for path in paths]
    else:
        what, why = "upload", why + " with an earlier backup that is still waiting here."
        how = "run both of these in the vault's folder, in this order"
        do = [
            f"  {COMMAND} clean-unpushed",
            f"  {DOCTOR}",
            "  The second prints the line that puts the new check in place: run that line too. Without it, the old "
            "backups that the first one keeps on this computer can still go up.",
        ]
    return [
        "",
        f"Nothing was saved to GitHub: this {what} was stopped.",
        why,
        "Nothing is lost: your other changes wait on this computer.",
        f'What to do: tell your agent "keep {"this file" if one else "these files"} on this computer, then back up '
        f'again". Without an agent, {how}, then back up again:',
        *do,
        f"If {'it' if one else 'one of them'} went up before, that copy is still on GitHub; this does not remove it.",
        f"For a technical reader: the {hook} hook does not surely call the privacy step (it is older, edited, missing "
        f"or cannot run). {DOCTOR} prints what mends it.",
    ]


# ---- the commit step -----------------------------------------------------------------------------------------------
def warnings(root: Path, path: str, tracked: bool) -> list:
    """What the owner has to know about a file that has just left the backup."""
    data = (on_disk(root, path) or b"") if is_note(path) else b""
    wide = encoding_of(data) != "utf-8" and not unreadable(data)
    lines = [say(NO_COPY, path), *([say(HISTORY, path), say(DEVICES, path)] if tracked else [])]
    return [*lines, say(WIDE, path)] if wide else lines


def came_back(store: Store, path: str, said: list) -> None:
    """A listed path that git tracks again, after a pull or a forced add. The text on disk may be the other device's, so
    nothing in it takes the note off the list any more."""
    data = on_disk(store.root, path)
    if data is None:
        return
    said += warnings(store.root, path, bool(in_head(store.root, [path])))
    if path in store.attachments():
        return
    store.mark(path)
    if newest_copy(store, path) not in (None, data):
        said.append(say(CHANGED, path))
    said.append(say(STILL, path))


def check_note(store: Store, path: str, said: list, saving: bool) -> None:
    """A listed note that git does not track: is it still local? One that is gone stays on the list. At a
    session start only the very file of the last save leaves it: another one could be a new note that has the name now,
    and the save has to look for the first."""
    data = on_disk(store.root, path)
    if path in store.state["waits"] or (data is None and not os.path.lexists(store.root / path)):
        return
    if path in store.state["marks"]:
        said.append(say(STILL, path))
        return
    state = read_header(data or b"").state
    number = store.state["seen"].get(path, {}).get("file")
    if saving or state not in ("ordinary", "absent") or (number and number == file_number(store.root, path)):
        if state in ("ordinary", "absent"):
            store.leave(path)
            said.append(say(ORDINARY, path))
        elif state != "local":
            said.append(say(UNREADABLE, path))


def refresh_id(store: Store, path: str) -> None:
    """An attachment that was edited in place has a new content id; the old ones stay known."""
    if (store.root / path).is_file():
        oid = content_id(store.root, path)
        ids = store.attachments()[path]
        if oid and oid not in ids:
            ids.append(oid)


def check_list(store: Store, saving: bool = False, fresh: Iterable = ()) -> list:
    """The list against the disk and the index; the lines to print. In the main working tree only. `fresh` are the files
    that this save has just listed; they are still in the index."""
    said: list = []
    if not store.main_tree or not store.paths:
        return said
    known = [p for p in store.paths if p not in fresh]
    tracked = in_index(store.root, known)
    for path in known:
        if path in tracked and path not in store.state["leftover"]:
            came_back(store, path, said)
        elif path not in store.attachments():
            check_note(store, path, said, saving)
    store.state["leftover"] = [p for p in store.state["leftover"] if p not in tracked]
    store.save()
    out_of_index(store.root, list(tracked))
    return said


def notes_in_utf16(store: Store, notes: list) -> list:
    """The notes of the index in UTF-16. To read every note takes a while in a big vault, and a save asks twice, here
    and in the audit. So the git folder keeps the ids of the notes that were read and are not in UTF-16, and only
    another content is read. Another version of this script reads them all again: it may know more forms."""
    held = {}
    for row in git_text(store.root, "ls-files", "-s", "-z", "--", *notes).split("\0"):
        meta, _tab, path = row.partition("\t")
        if path and not meta.startswith("160000"):
            held[path] = meta.split()[1]
    file, script = store.common / STORE / SEARCHED, hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    try:
        answer = json.loads(file.read_bytes())
        known = set(answer["not in utf-16"]) if answer["script"] == script else set()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        known = set()  # no answer yet, or a broken one: read them all
    plain = {oid for oid, data in blobs(store.root, set(held.values()) - known) if encoding_of(data) == "utf-8"}
    if plain:
        known = (known | plain) & set(held.values())
        with contextlib.suppress(OSError):  # a git folder that cannot be written: the next one reads them again
            write_file(file, json.dumps({"script": script, "not in utf-16": sorted(known)}).encode())
    return [path for path, oid in held.items() if oid not in known]


def notes_that_say_local(store: Store, changes: list, said: list) -> set:
    """The notes of the index whose header says local: a tracked one (it may have come with a pull) and a staged one.
    git grep finds no word in UTF-16, so each tracked note in it is read too."""
    find = ["grep", "--cached", "-l", "-z", "-i", "-F", "--all-match", "-e", "privacy", "-e", "local"]
    notes = [f":(icase)*{ext}" for ext in NOTE_EXT]
    paths = git_text(store.root, *find, "--", *notes, may=1).split("\0")
    oids = in_index(store.root, sorted({p for p in [*paths, *notes_in_utf16(store, notes)] if p}))
    new = {r.path: r.oid for r in changes if is_note(r.path)}
    found = headers(store.root, [*oids.values(), *new.values()])
    for path, oid in sorted(new.items()):
        head = found.get(oid, Header("none"))
        if head.state == "unknown" and path not in store.paths:
            said.append(UNKNOWN.format(shown(path), shown(head.value)))
    return {p for p, oid in {**oids, **new}.items() if oid in found and found[oid].state == "local"}


# ---- a local file that was moved without our tool (SHW-T70) --------------------------------------------------------
def remember(store: Store, paths: Iterable) -> None:
    """The record of these listed files as they are now: content, file number, and a note's lines as hashes."""
    here = [p for p in paths if (store.root / p).is_file()]
    ids = disk_ids(store.root, here)
    for path in here:
        lines = sorted(line_hashes(on_disk(store.root, path) or b"")) if is_note(path) else []
        row = store.state["seen"].setdefault(path, {"ids": []})
        row |= {"file": file_number(store.root, path), "lines": lines}
        store.add_ids(path, [ids[path]] if path in ids else [])


def settle_mark(store: Store, path: str) -> None:
    """A mark that only the absence of the file had set goes when the note's own header says local."""
    if read_header(on_disk(store.root, path) or b"").state == "local":
        store.state["marks"] = [p for p in store.state["marks"] if p != path]


def same_place(store: Store, path: str) -> str:
    """The name on disk that differs from a missing listed path only in case or Unicode form, or ''. A file that the
    last commit holds is another one."""
    now = as_on_disk(store.root, path)
    if now == path or now in store.paths or not os.path.lexists(store.root / now):
        return ""
    return "" if in_head(store.root, [now]) else now


def left_places(store: Store, said: list) -> list:
    """The listed files that left their place since the last save. One that is back at its place is local again."""
    found = []
    for path in list(store.paths):
        row = store.state["seen"].get(path, {})
        there = os.path.lexists(store.root / path)
        if there and path in store.state["gone"]:
            if store.state["gone"].pop(path):
                settle_mark(store, path)
            said.append(say(BACK, path))
        elif there and row.get("file") and not same_file(row["file"], file_number(store.root, path)):
            found.append(Place(path, False, row["file"], frozenset()))
        elif not there and path not in store.state["gone"]:
            now = same_place(store, path)
            if now:
                store.rename(path, now)
            else:
                found.append(Place(path, True, row.get("file", ""), known_lines(store, path)))
    return found


def known_lines(store: Store, path: str) -> frozenset:
    """The line hashes of a listed note; from its newest dated copy when no save has recorded them."""
    if path in store.state["seen"] or not is_note(path):
        return frozenset(store.state["seen"].get(path, {}).get("lines", []))
    return line_hashes(newest_copy(store, path) or b"")


def merged_files(store: Store) -> set:
    """The files that another device sends with a merge which this commit finishes."""
    file = store.git_dir / "MERGE_HEAD"
    revs = file.read_text(encoding="utf-8").split() if file.exists() else []
    return {path for rev in revs for path in tree(store.root, rev)}


def new_files(store: Store, changes: list) -> dict:
    """{path: object id} of the files that the commit adds, and of those that git neither knows nor ignores."""
    out = git_text(store.root, "ls-files", "-o", "--exclude-standard", "-z")
    others = [p for p in out.split("\0") if p and not p.endswith("/")]  # with a slash: another repository
    ids = disk_ids(store.root, others)
    return {**{p: ids.get(p, "") for p in others}, **{r.path: r.oid for r in changes if r.status == "A"}}


def follow_content(store: Store, files: dict) -> set:
    """The files with the content of a listed one are local for sure. The entry moves to the new path when the old place
    is empty; else both are listed."""
    gone_last = sorted(store.paths, key=lambda p: not os.path.lexists(store.root / p))
    known = {oid: path for path in gone_last for oid in store.ids(path)}
    found = set()
    for path, oid in files.items():
        old = known.get(oid)
        if old is None or path in store.paths:
            continue
        stays = not store.main_tree or os.path.lexists(store.root / old)
        by_absence = store.state["gone"].get(old)
        store.rename(old, path, keep_old=stays)
        store.state["gone"].pop(path, None)
        if by_absence:
            settle_mark(store, path)
        if not stays:
            known |= dict.fromkeys(store.ids(path), path)
        found.add(path)
    return found


def has_lines(path: str) -> bool:
    """The search compares the lines of this file."""
    return is_note(path) or path.lower().endswith(".txt")


def read_new(store: Store, files: dict) -> list:
    """The new files as the search compares them. What the commit would hold is read, not what is on disk."""
    texts = {p: oid for p, oid in files.items() if has_lines(p)}
    staged_texts = dict(blobs(store.root, (oid for oid in texts.values() if oid)))
    out = []
    for path in files:
        data = b""
        if path in texts:
            data = staged_texts.get(texts[path]) or on_disk(store.root, path) or b""
        local = is_note(path) and read_header(data).state == "local"
        out.append(NewFile(path, file_number(store.root, path), line_hashes(data), local))
    return out


def take_over(store: Store, places: list, new: list) -> set:
    """A new note that says local itself and has the file number of a listed one is that note: it was typed in and
    renamed between two saves. The entry moves to it, so the old name is free for an ordinary note."""
    found = set()
    for file in (f for f in new if f.says_local):
        for place in places:
            if place.empty and place.path in store.paths and surely_same_file(place.file, file.file):
                store.rename(place.path, file.path)
                found.add(file.path)
    return found


def own_lines(store: Store, places: list, new: list, head: dict) -> list:
    """The places without the lines that another file of the last commit has too, such as the headings of a template:
    they tell no note from another, and the backup has them. The commit can still hold the local note itself, or an
    earlier name of it, and that does not count."""
    shared = {line for p in places for line in p.lines} & {line for file in new for line in file.lines}
    local = {*store.paths, *store.state["former"]}
    common: set = set()
    for _oid, data in blobs(store.root, (o for p, o in head.items() if shared and has_lines(p) and p not in local)):
        common |= shared & line_hashes(data)
        if common == shared:
            break
    return [p._replace(lines=p.lines - common) for p in places]


def kind(path: str) -> tuple:
    """The extensions that count as this file's own."""
    word = Path(path).suffix[1:].lower()
    return next((group for group in KINDS if word in group), (word,))


def could_be(place: Place, new: NewFile) -> bool:
    """The new file may be the local one that left this place. One yes too many costs a question; one no too many
    uploads the text."""
    if same_file(place.file, new.file):
        return True
    if not place.empty:
        return False
    if not is_note(place.path):
        return not is_note(new.path) and kind(place.path) == kind(new.path)
    names = [plain(p.rsplit("/", 1)[-1]) for p in (place.path, new.path)]
    return names[0] == names[1] or bool(place.lines & new.lines)


def hold(store: Store, path: str, oid: str, places: list) -> None:
    """Keep a new file out of the backup until a person says what it is."""
    store.enter(path)
    store.add_ids(path, [oid] if oid and oid not in EMPTY else [])
    if is_note(path):
        store.mark(path)
    store.state["waits"][path] = [place.path for place in places]


def close_places(store: Store, left: list, new: list, said: list) -> None:
    """The empty places have been looked at once: they stay on the list, and a file that comes back is local. One line
    names those that no new file looks like."""
    lost = []
    for place in (p for p in left if p.empty and p.path in store.paths):
        by_absence = is_note(place.path) and place.path not in store.state["marks"]
        if by_absence:
            store.mark(place.path)
        store.state["gone"][place.path] = by_absence
        store.state["waits"].pop(place.path, None)
        if not any(could_be(place, file) for file in new):
            lost.append(place.path)
    if lost:
        words = sorted({f"`{COMMAND} {'set <note>' if is_note(p) else 'add <file>'}`" for p in lost})
        said.append(
            f"{some_of(lost)}: gone from the place on the list of local files, where it stays listed. No new file here "
            f"looks like it. If you moved it, list its new place with {' or '.join(words)}."
        )


def other_file(store: Store, place: Place, new: NewFile) -> bool:
    """The listed path has another file now, and the local one is at the new place. Only a sure file number shows it.
    A file with the local text, or a note that says local, is no other file."""
    if place.empty or not surely_same_file(place.file, new.file):
        return False
    if is_note(place.path) and read_header(on_disk(store.root, place.path) or b"").state == "local":
        return False
    return disk_ids(store.root, [place.path]).get(place.path) not in store.ids(place.path)


def hold_likely(store: Store, places: list, new: list, ids: dict) -> set:
    """Hold each new file that could be one of these local ones. A note that says local is listed without a question."""
    held = set()
    for file in new:
        likely = [p for p in places if could_be(p, file)]
        if likely and not file.says_local:
            hold(store, file.path, ids[file.path], likely)
            taken = {p.path for p in likely if other_file(store, p, file)}
            store.state["taken"] = sorted({*store.state["taken"], *taken} - ({p.path for p in likely} - taken))
            held.add(file.path)
    return held


def old_paths(store: Store, held: set, merged: set) -> list:
    """One line when an ordinary file was renamed and its new place is held: the commit deletes the old path, so the
    owner has to know that the backup has neither until the answer."""
    gone = {r.path for r in staged(store.root) if r.status == "D"} if held else set()
    gone -= {*store.paths, *store.state["former"]}
    if merged:
        gone &= merged  # the other device deleted the rest
    if not gone:
        return []
    args = ["diff", "--cached", "-M1%", "-l0", "--diff-filter=R", "--name-status", "-z"]
    out = git_text(store.root, *args).split("\0")
    pairs = [(old, new) for old, new in zip(out[1::3], out[2::3]) if old in gone and new in held]
    if not pairs:
        return []
    old, new = (some_of(sorted(names)) for names in zip(*pairs))
    return [
        f"No longer in the backup after this save: {old}. The new place could be {new}, which waits for an answer. "
        "Until then another device loses the file at its next pull; the history on GitHub keeps the last version."
    ]


def find_moved(store: Store, said: list) -> Moved:
    """The local files that were moved since the last save. Nothing is written here: an error ends the step before the
    list or the index has changed."""
    left = left_places(store, said) if store.main_tree else []
    changes, merged = added_or_changed(store.root), merged_files(store)
    files = {r.path: r.oid for r in changes}
    if any((store.git_dir / name).exists() for name in HALF_DONE if name != "MERGE_HEAD"):
        return Moved(follow_content(store, files), set(), {p.path for p in left})
    new = {p: oid for p, oid in new_files(store, changes).items() if p not in store.paths} if left else {}
    sure = follow_content(store, {p: oid for p, oid in {**files, **new}.items() if p not in merged})
    if not left:
        return Moved(sure, set(), set())
    head = tree(store.root, "HEAD")
    saved = set(head.values()) - set(EMPTY)  # content that the backup has already is no secret: a moved tracked file
    new = {p: oid for p, oid in new.items() if p not in {*sure, *head, *merged} and oid not in saved}
    read = read_new(store, new)
    sure |= take_over(store, left, read)
    places = own_lines(store, [p for p in left if p.path in store.paths], read, head)
    held = hold_likely(store, places, read, new)
    close_places(store, places, read, said)
    said += old_paths(store, held, merged)
    return Moved(sure, held, set())


def some_of(paths: list) -> str:
    """Up to five names, and the number of the others."""
    more = f" and {len(paths) - SHOWN} more" if len(paths) > SHOWN else ""
    return ", ".join(shown(p) for p in paths[:SHOWN]) + more


def ask(store: Store, held: list, old: list) -> str:
    """The question about the files that wait for the same local ones, with both commands."""
    it, are = ("it", "it is an ordinary file") if len(held) == 1 else ("one of them", "they are ordinary files")
    keep = [f"`{COMMAND} {'set' if is_note(p) else 'add'} {quoted(p)}`" for p in held[:SHOWN]]
    if len(held) > SHOWN:
        keep = [f"`{COMMAND} add <file>`", f"`{COMMAND} set <note>`"]
    rest = f", and `{COMMAND} unset <file>` for each of the others" if len(held) > 1 else ""
    line = (
        f"{', '.join(shown(p) for p in held)}: kept off GitHub until you answer, because {it} could be a local file "
        f"that left its place ({some_of(old)}). Until then there is no copy on GitHub. The choice is the owner's: an "
        f"agent asks before it answers. If {it} is a local file, run {' or '.join(keep)}{rest}. If {are}, run "
        f"`{COMMAND} unset {' '.join(quoted(p) for p in held)}`."
    )
    for path in (p for p in old if p in store.paths and os.path.lexists(store.root / p)):
        line += f" The answer is about {some_of(held)}, not {shown(path)}, which is still local"
        if path in store.state["taken"]:
            line += f". Another file is at {shown(path)} now. Only if that one is an ordinary file, run "
            line += f"`{COMMAND} unset {quoted(path)}`: it uploads what is at {shown(path)}"
        line += "."
    return line


def waiting(store: Store) -> dict:
    """{held file: the local files that it could be}, of the held files that are there."""
    return {p: old for p, old in store.state["waits"].items() if os.path.lexists(store.root / p)}


def questions(store: Store) -> list:
    """One line for all files that wait for the same local files. A linked working tree does not hold them."""
    groups: dict = {}
    for path, old in sorted(waiting(store).items()) if store.main_tree else []:
        groups.setdefault(tuple(old), []).append(path)
    return [ask(store, held, list(old)) for old, held in groups.items()]


def take_out(store: Store, found: set, changes: list, said: list) -> None:
    """These files leave the commit and enter the list, and every name they had before is remembered."""
    tracked = in_head(store.root, sorted(found))
    new = {r.path: r.oid for r in changes}
    for path in sorted(found):
        names = {path} if path in tracked else names_in_index(store.root, path, new.get(path, ""))
        store.had_names((names | names_in_history(store.root, names)) - {path})
        store.enter(path)
        said += warnings(store.root, path, path in tracked)
    drop(store, found)


def drop(store: Store, found: set) -> None:
    """These listed files leave the index that the commit is made from."""
    store.state["dropped"] = sorted({*store.state["dropped"], *found})
    if os.path.basename(os.environ.get("GIT_INDEX_FILE", "")).startswith("next-index"):
        store.state["leftover"] = sorted({*store.state["leftover"], *found})  # `git commit <paths>`: see check_list
    store.save()
    out_of_index(store.root, sorted(found))


def older_versions(store: Store, now: dict) -> set:
    """Those paths of `now` ({former path: its text}) that still hold a version from before the note left: a commit that
    was never pushed put it there, the commit step did not let it through later, and the text has a line of it. A side
    branch has such a version. An object that git itself merged from two ordinary ones is not one."""
    former = store.state["former"]
    head = {p: oid for p, oid in in_head(store.root, list(now)).items() if oid not in former[p]}
    texts = dict(blobs(store.root, head.values()))
    found = set()
    for path, oid in head.items():
        args = ["log", "-c", "-1", "--format=%P", "HEAD", "--not", "--remotes", "--", path]
        parents = git_text(store.root, "--literal-pathspecs", *args).split()
        ordinary = not parents or (former[path] and len(parents) > 1)
        if not ordinary and body_lines(now[path]) & body_lines(texts[oid]):
            found.add(path)
    return found


def at_former(store: Store, paths: Iterable) -> list:
    """Those paths that a local file had before, and that are not listed now."""
    return [p for p in paths if p in store.state["former"] and p not in store.paths]


def hold_older(store: Store, paths: set, said: list) -> None:
    """Keep the older versions of a local note off GitHub until a person says otherwise."""
    for path in sorted(paths):
        store.enter(path)
        store.mark(path)
        said.append(say(OLDER, path))


def let_through(store: Store) -> None:
    """The objects that this commit brings to a former path are ordinary: the push step lets them pass."""
    former = store.state["former"]
    for row in staged(store.root) if former else []:
        if row.path in former and row.path not in store.paths and row.status != "D":
            former[row.path] = list(dict.fromkeys([*former[row.path], row.oid]))


def ignored(store: Store, folder: str, patterns: bytes) -> set:
    """The notes on disk that a .gitignore with this text, in `folder` ('' or 'a/b/'), would hide. An empty index makes
    git list the tracked ones too; it does not look inside another repository."""
    tree = store.root / folder
    with tempfile.TemporaryDirectory(prefix="privacy-ignore-") as tmp:
        text = Path(tmp) / "patterns"
        text.write_bytes(patterns)
        env = {**os.environ, "GIT_DIR": str(store.git_dir), "GIT_WORK_TREE": str(tree)}
        env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
        where = () if folder else NOTE_FOLDERS
        out = git_text(tree, "ls-files", "-o", "-i", "-z", "-X", str(text), "--", *where, env=env)
        return {folder + p for p in out.split("\0") if is_note(p)}


class Hiding(NamedTuple):
    """One staged .gitignore: its path, its folder ('' or 'a/b/'), the text of its new lines, and the folders that the
    last commit holds."""

    path: str
    folder: str
    added: str
    saved: frozenset

    def names(self, path: str) -> bool:
        """A new line holds the name of the file."""
        return path.rsplit("/", 1)[-1] in self.added


def saved_folders(root: Path) -> frozenset:
    """Every folder of the last commit."""
    return frozenset(git_text(root, "ls-tree", "-r", "-d", "-z", "--name-only", "HEAD").split("\0"))


def has_key(data: bytes) -> bool:
    """The header has a `privacy` key; in one that is not valid YAML, a line that starts with it is enough."""
    state = read_header(data).state
    lines = (header_lines(data) or ([], False))[0] if state == "broken" else []
    return state not in ("none", "absent", "broken") or any(KEY_LINE.match(line) for line in lines)


def judge_hidden(store: Store, hiding: Hiding, path: str) -> str:
    """What a newly hidden file calls for: "stop"; a warning, as "note" when it has a header and "code" when not; or ""
    for nothing. The name of a local note in a new line stops the commit in every folder, so that comes first; only then
    is a program's folder left out unread."""
    root, above = store.root, path.split("/")[:-1]
    program = any(part.startswith(".") or part in PROGRAM_FOLDERS for part in above)
    if any((root / p / ".stratum-project").exists() for p in list(Path(path).parents)[:-1]):
        return ""
    named, listed = hiding.names(path), path in store.paths
    if not named and (listed or program):
        return ""
    data = on_disk(root, path) or b""
    state = read_header(data).state
    if listed or state == "local":
        return "stop" if named else ""
    if program:
        return ""
    code = any(part in PROGRAM_WORDS for part in above) or (hiding.folder and "/".join(above) not in hiding.saved)
    if not code or has_key(data):
        return "stop"
    return "code" if state == "none" else "note"


def newly_hidden(store: Store) -> tuple:
    """(the notes that a staged .gitignore hides and the committed one does not, {that .gitignore: the files that it
    hides and that are most likely code}). A local note counts only when a new line holds its name: that line would
    upload the name."""
    root, found, told = store.root, set(), {}
    files = [r for r in staged(root) if r.status != "D" and r.path.rsplit("/", 1)[-1] == ".gitignore"]
    if not files or not git_bytes(root, "rev-parse", "-q", "--verify", "HEAD", may=1):
        return [], {}
    before, saved = in_head(root, [r.path for r in files]), saved_folders(root)
    texts = dict(blobs(root, [*(r.oid for r in files), *before.values()]))
    for row in files:
        folder, old = row.path[: -len(".gitignore")], texts.get(before.get(row.path, ""), b"")
        if folder and folder.split("/")[0] not in NOTE_FOLDERS:
            continue
        lines = set(texts[row.oid].splitlines()) - set(old.splitlines())
        added = re.sub(r"\\(.)", r"\1", b"\n".join(lines).decode("utf-8", "surrogateescape"))
        hiding = Hiding(row.path, folder, added, saved)
        new = ignored(store, folder, texts[row.oid]) - ignored(store, folder, old)
        word = {path: judge_hidden(store, hiding, path) for path in new}
        found |= {path for path in new if word[path] == "stop"}
        rank = {p: (not hiding.names(p), word[p] == "code", p) for p in new if word[p] in ("note", "code")}
        told[row.path] = sorted(rank, key=rank.get)  # the likeliest note comes first
    return sorted(found), {file: paths for file, paths in told.items() if paths}


def refuses_hidden(store: Store) -> bool:
    """Print a line for each note that a staged .gitignore hides. False when the commit goes on all the same."""
    mode = owner_word(store.root, "hidden_note_check", "block")
    found, told = newly_hidden(store) if mode != "off" else ([], {})
    stop = bool(found) and mode != "warn" and os.environ.get("OBSIDIAN_GIT") != "1"
    for file, paths in told.items():
        names = ", ".join(shown(p) for p in paths[:SHOWN]) + (" and more" if paths[SHOWN:] else "")
        print(f"warning: {HIDES.format(shown(file), len(paths), names)}")
    for path in found[:SHOWN]:
        print(f"{'error: the commit is stopped' if stop else 'warning'}: {say(HIDDEN, path)}")
    if len(found) > SHOWN:
        print(f"and {len(found) - SHOWN} more notes")
    return stop


def added_or_changed(root: Path) -> list:
    """The files that the commit adds or changes, without links to other repositories."""
    return [r for r in staged(root) if r.status != "D" and r.mode != "160000" and not ZERO.fullmatch(r.oid)]


def run_staged(root: Path) -> int:
    """The commit step: nothing on disk changes, and the commit goes on without the local files."""
    store = open_store(root)
    if refuses_hidden(store):
        return REFUSED
    store.state["dropped"] = []
    said: list = []
    moved = find_moved(store, said)
    said += check_list(store, saving=not moved.later, fresh=moved.sure | moved.held)
    changes = added_or_changed(root)
    found = notes_that_say_local(store, changes, said) | {r.path for r in changes if r.path in store.paths}
    found -= moved.held
    said += [line for path in sorted(moved.sure - found) for line in warnings(root, path, False)]
    new = {r.path: r.oid for r in changes if r.path not in {*found, *moved.held}}
    texts = dict(blobs(root, (new[p] for p in at_former(store, new))))
    older = older_versions(store, {p: texts[new[p]] for p in at_former(store, new)})
    if found | older:
        take_out(store, found | older, changes, said)
        hold_older(store, older, said)
    if moved.sure | moved.held:
        drop(store, moved.sure | moved.held)
    let_through(store)
    for path in store.paths:
        if path not in store.attachments():
            keep_copy(store, path)
    if store.main_tree:
        remember(store, [p for p in store.paths if p not in moved.later])
    store.tell(said)
    store.save()
    for line in [*said, *questions(store)]:
        print(line)
    return 0


def session_lines(root: Path) -> list:
    """For state.py: what happened to local files since the last session start, each line once."""
    try:
        store = open_store(root)
        if not store.paths and not store.state["notices"]:
            return []
        store.tell(check_list(store))
        lines, store.state["notices"] = [*store.state["notices"], *questions(store)], []
        store.save()
    except (Refused, OSError, ValueError) as e:
        return [f"WARN\tlocal files\tthe list of local files could not be checked: {shown(str(e))}"]
    return lines


# ---- the message step ----------------------------------------------------------------------------------------------
def forms(path: str) -> set:
    """A path as a message can hold it: as it is, and as git quotes it."""
    octal = "".join(chr(b) if 32 <= b < 127 else f"\\{b:03o}" for b in raw(path))
    return {path, octal}


def names_pattern(paths: Iterable) -> re.Pattern | None:
    """Matches one of the paths, whole: no letter, slash, dot or hyphen before it, and no letter or slash after it."""
    words = sorted({f for p in paths for f in forms(p)}, key=lambda w: (-len(w), w))
    if not words:
        return None
    return re.compile(r"(?<![^\W\d_])(?<![/.\-])(?:" + "|".join(map(re.escape, words)) + r")(?![^\W\d_]|/)")


def local_names(store: Store) -> set:
    """Every path whose name stays out of a message: listed now, dropped by this commit, or local once."""
    return {*store.paths, *store.state["dropped"], *store.state["former"]}


def clean_message(text: str, pattern: re.Pattern) -> str:
    """The message without the local names. A line that is only a path, with or without git's status letters, goes."""
    kept, changed = [], False
    for line in text.split("\n"):
        if pattern.search(line):
            changed = True
            if re.fullmatch(r"[\W_]*[A-Za-z?]{0,2}[\W_]*", pattern.sub("", line)):
                continue
            line = pattern.sub("(local file)", line)
        kept.append(line)
    if changed and not any(line.strip() and not line.startswith("#") for line in kept):
        kept.insert(0, "backup")  # git stops a commit with an empty message, and the backup with it
    return "\n".join(kept)


def run_message(root: Path, file: str) -> int:
    """The message step."""
    pattern = names_pattern(local_names(open_store(root)))
    path = root / file
    if pattern:
        before = raw_text(path)
        after = clean_message(before, pattern)
        if after != before:
            path.write_bytes(raw(after))
    return 0


# ---- the push step -------------------------------------------------------------------------------------------------
def tips_of(root: Path, remote: str, url: str) -> dict:
    """{branch: commit} of the remote's branches, as this clone last saw them. A push by URL finds the remote's name."""
    names = git_text(root, "remote").split()
    if remote not in names:
        remote = next((n for n in names if git_text(root, "config", f"remote.{n}.url", may=1).strip() == url), "")
    if not remote:
        return {}
    prefix = f"refs/remotes/{remote}/"
    out = git_text(root, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    found = dict(line.split(" ") for line in out.splitlines())
    return {name[len(prefix) :]: oid for name, oid in found.items() if name != prefix + "HEAD"}


def asked_tips(root: Path, url: str) -> dict:
    """The remote's branches, asked now; {} when it does not answer."""
    cmd = ["git", "-C", str(root), "ls-remote", "--heads", url]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=30, check=False)
        out = done.stdout.decode("utf-8", "surrogateescape")
    except (OSError, subprocess.SubprocessError):
        return {}
    pairs = [line.split("\t") for line in out.splitlines() if "\t" in line]
    return {name.removeprefix("refs/heads/"): oid for oid, name in pairs if has_commit(root, oid)}


def has_commit(root: Path, oid: str) -> bool:
    """This clone holds the commit."""
    cmd = ["git", "-C", str(root), "-c", "core.quotepath=off", "cat-file", "-e", oid]
    done = subprocess.run(cmd, capture_output=True, check=False)
    return done.returncode == 0


class Push(NamedTuple):
    """The refs of a push that send something, and the commits that the remote has."""

    refs: list
    known: list
    first: bool


def read_push(root: Path, text: str, remote: str, url: str) -> Push:
    """git's lines: <local ref> <local commit> <remote ref> <remote commit>. Raises when the remote is ahead of what
    this clone knows. When the remote reports no branch where this clone saw one, the clone's picture is old (the
    branch was deleted, or the address now leads to another repository), so the remote is asked."""
    refs = [f for f in (line.split(" ") for line in text.splitlines()) if len(f) == 4 and not ZERO.fullmatch(f[1])]
    theirs = [f[3] for f in refs if not ZERO.fullmatch(f[3])]
    if any(not has_commit(root, oid) for oid in theirs):
        raise Refused("the remote has commits that this clone does not have. Pull first (git pull), then push again.")
    tips = tips_of(root, remote, url)
    if any(ZERO.fullmatch(f[3]) and f[2].removeprefix("refs/heads/") in tips for f in refs):
        tips = asked_tips(root, url)
    return Push(refs, [*theirs, *tips.values()], bool(refs) and not theirs and not tips)


def log_of(root: Path, spec: bytes, *args: str) -> str:
    """git log over a set of commits, with no setting of the member's in it."""
    plain = ["-c", "log.showSignature=false", "-c", "log.showRoot=true"]
    return git_text(root, *plain, "log", "--stdin", "-z", "--no-notes", "--no-color", "--no-decorate", *args, data=spec)


def pushed_files(root: Path, spec: bytes) -> list:
    """(commit, Staged) of every file that these commits add or change. The combined form (-c) shows a file that was
    first committed inside a merge, and leaves out what came from the remote's own branch."""
    parts = log_of(root, spec, "-c", "--no-renames", "--raw", "--no-abbrev", "--no-ext-diff", "--format=%x01%H")
    found, commit = [], ""
    tokens = iter(parts.split("\0"))
    for token in tokens:
        token = token.strip("\n")
        if token.startswith("\x01"):
            commit, _nl, token = token[1:].partition("\n")
        if token.startswith(":"):
            colons = len(token) - len(token.lstrip(":"))
            fields = token.lstrip(":").split()
            mode, oid = fields[colons], fields[2 * colons + 1]
            path = next(tokens)
            if not ZERO.fullmatch(oid) and mode != "160000":
                found.append((commit, Staged("M", mode, oid, path)))
    return found


def held_files(store: Store, files: list) -> list:
    """(commit, path) of what may not go up."""
    says_local = headers(store.root, (row.oid for _c, row in files if is_note(row.path)))
    known = {oid for path in store.paths for oid in store.ids(path)}
    former = store.state["former"]
    out = []
    for commit, row in files:
        note = is_note(row.path) and says_local.get(row.oid, Header("none")).state == "local"
        old = row.path in former and row.oid not in former[row.path]
        if row.path in store.paths or old or note or row.oid in known:
            out.append((commit, row.path))
    return out


def held_messages(store: Store, spec: bytes) -> list:
    """(commit, path) of the messages that name a local file."""
    pattern = names_pattern({*store.paths, *store.state["former"]})
    out = []
    for text in log_of(store.root, spec, "--no-patch", "--format=%H %B").split("\0") if pattern else []:
        commit, _space, message = text.partition(" ")
        hit = pattern.search(message)
        if hit:
            out.append((commit, hit.group()))
    return out


def refusal(root: Path, refs: list, files: list, messages: list) -> list:
    """The lines of a refused push."""
    found = [f"commit {c[:10]} holds {shown(p)}" for c, p in files]
    found += [f"the message of commit {c[:10]} names {shown(p)}" for c, p in messages]
    lines = ["push refused: it would upload a file that stays on this machine (privacy: local)."]
    lines += [f"  {line}" for line in dict.fromkeys(found[:8])]
    lines += [f"  and {len(found) - 8} more"] if len(found) > 8 else []
    here = git_text(root, "symbolic-ref", "-q", "HEAD", may=1).strip()
    sent = {f[0] for f in refs}
    other = "" if here in sent else f"switch to {shown(sorted(sent)[0].removeprefix('refs/heads/'))}, then "
    lines.append("  These commits are still only on this machine; nothing was uploaded.")
    return [*lines, f"  To put one clean commit in their place, {other}run: {COMMAND} clean-unpushed"]


def run_push_check(root: Path, remote: str, url: str, text: str) -> int:
    """The push step: exit 3 refuses."""
    try:
        push = read_push(root, text, remote, url)
    except Refused as e:
        print(f"push refused: {e}")
        return REFUSED
    if not push.refs:
        return 0
    if push.first:
        print(
            f"first upload to {shown(url)}: every file of the vault goes there, except the notes marked "
            "`privacy: local`; make sure the repository is private."
        )
    store = open_store(root)
    spec = "".join([*(f"{f[1]}\n" for f in push.refs), *(f"^{oid}\n" for oid in push.known)]).encode()
    if not git_bytes(root, "rev-list", "-1", "--stdin", data=spec).strip():
        return 0  # nothing new: with no commit to name, `git log` would read HEAD
    files, messages = held_files(store, pushed_files(root, spec)), held_messages(store, spec)
    if not files and not messages:
        return 0
    lines = refusal(root, push.refs, files, messages)
    if hook_step(root, "pre-push") != "yes":  # the library runs this step for an older pre-push
        lines += stopped(root, sorted({path for _commit, path in [*files, *messages]}), "pre-push")
    print("\n".join(lines))
    store.tell([lines[0] + f" Way out: {COMMAND} clean-unpushed"])
    store.save()
    return REFUSED


# ---- the way out ---------------------------------------------------------------------------------------------------
def remote_name(root: Path, branch: str) -> str:
    """The remote that a plain push of the branch goes to; '' when there is none."""
    names = git_text(root, "remote").split()
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        value = git_text(root, "config", key, may=1).strip()
        if value in names:
            return value
    return "origin" if "origin" in names else (names[0] if len(names) == 1 else "")


def common_commit(root: Path, branch: str) -> str:
    """The newest commit that both this branch and the remote have; '' when they share none. The branch that the push
    goes to comes first, then the one that a pull follows, then the newest of the others."""
    remote = remote_name(root, branch)
    tips = tips_of(root, remote, "") if remote else {}
    order = []
    for name in ("@{push}", "@{upstream}"):
        order += git_text(root, "rev-parse", "-q", "--verify", name, may=128).split()
    order += [tips[branch]] if branch in tips else []
    first = [b for tip in order if tip in tips.values() for b in merge_base(root, tip)]
    if first:
        return first[0]
    rest = [b for tip in tips.values() for b in merge_base(root, tip)]
    return git_text(root, "rev-list", "--date-order", "--no-walk=sorted", *rest).split()[0] if rest else ""


def merge_base(root: Path, tip: str) -> list:
    """The best common commit of HEAD and `tip`, in a list; empty when they share none."""
    return git_text(root, "merge-base", "HEAD", tip, may=1).split()[:1]


def busy(store: Store) -> str:
    """The git operation that is half done, or ''."""
    return next((word for name, word in HALF_DONE.items() if (store.git_dir / name).exists()), "")


def confirmed(yes: bool) -> bool:
    """The owner's yes, typed or passed on by the agent."""
    if yes:
        return True
    print("Go on? [y/N] ", end="", flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def run_clean(root: Path, yes: bool) -> int:
    """One commit in place of the commits that were never pushed."""
    store = open_store(root)
    branch = git_text(root, "symbolic-ref", "-q", "--short", "HEAD", may=1).strip()
    if not branch or busy(store):
        raise Refused(f"finish the {busy(store)} first" if busy(store) else "switch to a branch first")
    head = git_text(root, "rev-parse", "-q", "--verify", "HEAD", may=1).strip()
    base = common_commit(root, branch) if head else ""
    if head == base:
        print("clean-unpushed: every commit of this branch is on the remote already; nothing to do.")
        return 0
    count = git_text(root, "rev-list", "--count", head, *([f"^{base}"] if base else [])).strip()
    kept = free_name(root, "kept/unpushed-" + time.strftime("%Y%m%d-%H%M%S"))
    start = (
        f"the newest commit that the remote has too ({base[:10]})" if base else "an empty start: the remote has none"
    )
    print(f"clean-unpushed: {count} commit(s) of {shown(branch)} were never pushed.")
    print(f"  They stay on this machine, on the new branch {kept}. Do not push that branch.")
    print(f"  {shown(branch)} goes back to {start}, and one new commit holds every file as it is now.")
    if not confirmed(yes):
        print("clean-unpushed: nothing was changed.")
        return 1
    replace_commits(store, branch, head, base, kept)
    print(f"clean-unpushed: done. The old commits are on {kept}, on this machine only. Now push again (git push).")
    return 0


def free_name(root: Path, name: str) -> str:
    """The branch name, with a number behind it when it is taken."""
    taken = git_text(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/kept/").split()
    return next(n for n in [name, *(f"{name}-{i}" for i in range(2, 999))] if n not in taken)


def replace_commits(store: Store, branch: str, head: str, base: str, kept: str) -> None:
    """Move the branch and make the commit through its hook; when that fails, the branch and the index go back."""
    root, ref = store.root, f"refs/heads/{branch}"
    index = store.git_dir / "index"
    saved, paths, state = index.read_bytes(), list(store.paths), json.dumps(store.state)
    said: list = []
    texts = {p: on_disk(root, p) for p in at_former(store, store.state["former"])}
    hold_older(store, older_versions(store, {p: t for p, t in texts.items() if t is not None}), said)
    store.tell(said)
    store.save()
    git_bytes(root, "branch", "--no-track", kept, head)
    try:
        if base:
            git_bytes(root, "update-ref", "-m", "clean-unpushed", ref, base, head)
        else:
            git_bytes(root, "update-ref", "-d", ref, head)
        git_bytes(root, "add", "-A")
        out_of_index(root, list(in_index(root, store.paths)))
        if staged(root):
            commit(root, "backup: one commit in place of the commits that were not pushed")
    except (Refused, OSError):
        git_bytes(root, "update-ref", "-m", "clean-unpushed: taken back", ref, head)
        index.write_bytes(saved)
        store.paths, store.state = paths, json.loads(state)
        store.save()
        git_bytes(root, "branch", "-D", kept)
        raise
    print("".join(f"{line}\n" for line in said), end="")


def commit(root: Path, message: str) -> None:
    """A commit through the hooks, their lines shown."""
    cmd = ["git", "-C", str(root), "-c", "core.quotepath=off", "commit", "-q", "-m", message]
    done = subprocess.run(cmd, capture_output=True, check=False)
    text = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    if text:
        print(text)
    if done.returncode:
        raise Refused("the new commit was stopped (the lines above say why); the branch is as it was before.")


# ---- the commands --------------------------------------------------------------------------------------------------
def inner_repo(root: Path, path: str) -> str:
    """The folder with its own repository that holds the path, or ''."""
    parts = path.split("/")[:-1]
    folders = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    return next((f for f in folders if os.path.lexists(root / f / ".git")), "")


def as_on_disk(root: Path, rel: str) -> str:
    """The path with each part spelled as on disk: a person may type another case, or another Unicode form."""
    folder, parts = root, []
    for part in rel.split("/"):
        names = os.listdir(folder) if folder.is_dir() else []
        same = [n for n in names if plain(n) == plain(part)]
        parts.append(part if part in names or not same else same[0])
        folder = folder / parts[-1]
    return "/".join(parts)


def plain(name: str) -> str:
    """A file name with no difference of case or of Unicode form."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def vault_path(root: Path, given: str) -> str:
    """The path as git spells it, from a path relative to the vault, to the current folder, or absolute."""
    here = Path(given).expanduser()
    full = here if here.is_absolute() else (root / here if os.path.lexists(root / here) else Path.cwd() / here)
    rel = os.path.relpath(os.path.normpath(full), os.path.normpath(root)).replace(os.sep, "/")
    if rel.startswith("../") and not here.is_absolute():
        rel = os.path.normpath(given).replace(os.sep, "/")  # a missing file, named from the vault's root
    if rel.split("/")[0] in ("..", ".", ".git"):
        raise Refused(f"{shown(given)} is not a file of this vault")
    rel = as_on_disk(root, rel)
    inner = inner_repo(root, rel)
    if inner:
        raise Refused(
            f"{shown(rel)} belongs to another repository, {shown(inner)}. The list of this vault does not work there: "
            "move the file out of that folder first. Nothing was changed."
        )
    return rel


def names_on_disk(store: Store, path: str) -> set:
    """The old names of a file whose rename git has not seen yet: compared in a copy of the index that holds the files
    as they are on disk."""
    index = store.git_dir / "index"
    if not index.exists() or not git_bytes(store.root, "rev-parse", "-q", "--verify", "HEAD", may=1):
        return set()
    with tempfile.TemporaryDirectory(prefix="privacy-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(shutil.copy2(index, tmp))}
        git_bytes(store.root, "add", "-u", env=env)
        oid = content_id(store.root, path, write=True) if losses(staged_raw(store.root, env)) else ""
        if not oid:
            return set()
        row = f"100644 {oid}\t{path}\0"
        git_bytes(store.root, "update-index", "--add", "-z", "--index-info", data=raw(row), env=env)
        return names_in_index(store.root, path, oid, env)


def enter_by_command(store: Store, path: str) -> None:
    """List a file on a person's word: it waits for nothing, and nothing but the file itself is known of it."""
    store.enter(path)
    store.state["marks"] = [p for p in store.state["marks"] if p != path]
    for table in ("gone", "waits"):
        store.state[table].pop(path, None)
    remember(store, [path])
    store.save()


def keep_here(store: Store, path: str) -> None:
    """The part of `set` and `add` after the file itself: git, the list, and what the owner has to know."""
    head = path in in_head(store.root, [path])
    names = {path} if head else names_on_disk(store, path)
    old = (names | names_in_history(store.root, names)) - {path} if names else set()
    store.had_names(old)
    enter_by_command(store, path)
    out_of_index(store.root, list(in_index(store.root, [path])))
    for line in [*warnings(store.root, path, head), say(OWN_COPY, path)]:
        print(line)
    if unpushed(store.root, [path, *old]):
        print(say(UNPUSHED, path))


def unpushed(root: Path, paths: list) -> bool:
    """A commit that no remote has touches one of the paths."""
    if not git_bytes(root, "rev-parse", "-q", "--verify", "HEAD", may=1):
        return False
    args = ["log", "-c", "-1", "--format=%H", "HEAD", "--not", "--remotes", "--"]
    return any(git_text(root, "--literal-pathspecs", *args, *part).strip() for part in chunks(paths))


def run_set(root: Path, given: str) -> int:
    """A note stays on this machine."""
    path = vault_path(root, given)
    data = on_disk(root, path)
    if data is None:
        raise Refused(f"{shown(path)} is not a file that can be read")
    if not is_note(path):
        raise Refused(f"{shown(path)} is not a note, so it has no header: use `add` for it")
    store = open_store(root)
    by_list = unreadable(data)
    new = data if by_list or read_header(data).state == "local" else with_value(data, "local")
    if not by_list and read_header(new).state != "local":
        raise Refused(f"{shown(path)}: the value could not be written; the note is unchanged")
    if new != data:
        write_file(root / path, new)
    keep_here(store, path)
    keep_copy(store, path)
    if by_list:  # saved as UTF-8 later, its header must not free it before the person runs `set` again
        store.mark(path)
        store.save()
        print(BY_LIST.format(shown(path), f"{COMMAND} set {quoted(path)}"))
    return 0


def run_add(root: Path, given: str) -> int:
    """An attachment stays on this machine."""
    path = vault_path(root, given)
    if not (root / path).is_file():
        raise Refused(f"{shown(path)} is not a file that can be read")
    if is_note(path):
        raise Refused(f"{shown(path)} is a note: use `set` for it")
    store = open_store(root)
    oid = content_id(root, path)
    store.attachments()[path] = list(dict.fromkeys([*store.attachments().get(path, []), *([oid] if oid else [])]))
    keep_here(store, path)
    return 0


def ordinary_text(store: Store, path: str, freed: list) -> bytes | None:
    """The text that `unset` writes into the note, or None when it writes nothing: an attachment, a file that waits for
    an answer, a file that is gone, a note that cannot be read. Refused when the path is not local, or when files
    still wait for it."""
    data = on_disk(store.root, path)
    note = data is not None and is_note(path)
    if path not in store.paths and (not note or read_header(data or b"").state != "local"):
        raise Refused(f"{shown(path)} is not a local file")
    held = sorted(p for p, old in waiting(store).items() if path in old and p not in freed)
    if held and store.main_tree and not os.path.lexists(store.root / path):
        lines = " ".join(ask(store, [p], store.state["waits"][p]) for p in held)
        raise Refused(f"{shown(path)}: first answer for what could be this file. Nothing was changed. {lines}")
    if not note or path in store.state["waits"]:
        return None
    if unreadable(data or b""):
        return None
    new = with_value(data or b"", "private")
    if read_header(new).state != "ordinary":
        raise Refused(f"{shown(path)}: the value could not be written; nothing was changed")
    return new


def run_unset(root: Path, given: list) -> int:
    """Back to ordinary files. A file that waited for an answer is not written into."""
    paths = list(dict.fromkeys(vault_path(root, one) for one in given))
    store = open_store(root)
    texts = {path: ordinary_text(store, path, paths) for path in paths}
    for path, text in texts.items():
        if text is not None:
            write_file(root / path, text)
        store.leave(path, former=False)
    store.save()
    for path in paths:
        if store.main_tree and not os.path.lexists(root / path):
            print(FORGOTTEN.format(shown(path)))
        else:
            print(f"{shown(path)} is an ordinary file again: it goes up with the next backup.")
    return 0


def run_list(root: Path) -> int:
    """The local files and the folder of the copies."""
    store = open_store(root)
    paths = [p for p in sorted(store.paths) if not inner_repo(root, p)]
    held = waiting(store)
    for path in paths:
        gone = store.main_tree and not os.path.lexists(root / path)
        note = "  (its file is gone)" if gone else ""
        note = f"  (waits for an answer: it could be {some_of(held[path])})" if path in held else note
        print(shown(path) + note)
    print(f"# {len(paths)} local file(s); none has a copy on GitHub")
    print(f"# dated copies of the notes (delete the folder to remove them): {store.copies}")
    return 0


def run_restore_copy(root: Path, given: str, force: bool) -> int:
    """The newest copy of a note back in its place."""
    path = vault_path(root, given)
    store = open_store(root)
    data = newest_copy(store, path)
    if data is None:
        raise Refused(f"there is no copy of {shown(path)} in {store.copies}")
    if os.path.lexists(root / path) and on_disk(root, path) != data and not force:
        raise Refused(f"{shown(path)} exists; --force puts the copy in its place. Nothing was changed.")
    write_file(root / path, data)
    enter_by_command(store, path)
    out_of_index(root, list(in_index(root, [path])))
    print(f"{shown(path)} is back from its copy {copies_of(store, path)[-1].name}. " + say(NO_COPY, path))
    return 0


def parse_args(argv: list) -> Any:
    """The command line."""
    from _vaultlib import standard_parser

    ap = standard_parser(__doc__, "privacy_local")
    ap.add_argument("--root", default="", help="the vault (default: the one this script is in)")
    ap.add_argument("--staged", action="store_true", help="the pre-commit step")
    sub = ap.add_subparsers(dest="command", metavar="command")
    for name in ("set", "add", "message"):
        sub.add_parser(name).add_argument("path")
    sub.add_parser("unset").add_argument("path", nargs="+")
    sub.add_parser("list")
    copy = sub.add_parser("restore-copy")
    copy.add_argument("path")
    copy.add_argument("--force", action="store_true", help="replace the note that is there")
    sub.add_parser("clean-unpushed").add_argument("--yes", action="store_true", help="the owner said yes")
    push = sub.add_parser("push-check")
    push.add_argument("remote")
    push.add_argument("url")
    ns = ap.parse_args(argv)
    if ns.staged == bool(ns.command):
        ap.error("give one command, or --staged")
    return ns


def run(ns: Any) -> int:
    """One command."""
    root = Path(ns.root or os.environ.get("VAULT") or Path(__file__).resolve().parents[2])
    if ns.staged:
        return run_staged(root)
    simple = {"set": run_set, "add": run_add, "unset": run_unset, "message": run_message}
    if ns.command in simple:
        return simple[ns.command](root, ns.path)
    if ns.command == "restore-copy":
        return run_restore_copy(root, ns.path, ns.force)
    if ns.command == "clean-unpushed":
        return run_clean(root, ns.yes)
    if ns.command == "push-check":
        text = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
        return run_push_check(root, ns.remote, ns.url, text)
    return run_list(root)


def main(argv: list | None = None) -> int:
    """Entry point."""
    from _vaultlib import force_utf8_stdio

    force_utf8_stdio()
    ns = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return run(ns)
    except (Refused, OSError, ValueError) as e:
        print(f"privacy_local: {shown(str(e))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
