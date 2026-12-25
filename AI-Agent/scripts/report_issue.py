#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""report_issue.py - a problem report that you see first and that is sent only after your yes.

Usage:
  report_issue.py --what "WORDS" [--command "TEXT"] [--log FILE] [--leave-out "WORDS"]
      builds the report, saves it in AI-Agent/scratch/ and prints all of it with a code; sends nothing
      (--log - reads the error text from standard input)
  report_issue.py --from CODE --leave-out "WORDS" [--leave-out "MORE"]
      takes these words out of the saved report and shows it again with a new code
  report_issue.py --send CODE   after the user's yes: sends the saved report as a public issue with gh
  report_issue.py --link CODE   after the user's yes: prints a link that carries the report

It gathers the version, the system and the error, and leaves private things out. The default is to leave out: a line
of the error stays only in one of five known forms, and what stays is cleaned of names, paths, addresses and keys. It
opens no note, runs the failing command never again, and reads five of the owner's settings only to take them out.
Exit: 0 done; 2 a wrong call; 3 a save, a link or a send was refused, and nothing was sent; 4 gh failed.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import collections
import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from _vaultlib import PROJECT_MARKER, force_utf8_stdio, scan_secrets
from owner_settings import owner_value
from update_check import REPO

SCRATCH = "AI-Agent/scratch"
FORM = ".github/ISSUE_TEMPLATE/bug.yml"
FORM_IDS = ("version", "os", "what", "steps", "state")
SERVER = "github.com"
REPOSITORY = f"{SERVER}/{REPO.split(SERVER + '/', 1)[1]}"
SYSTEMS = {"Darwin": "macOS", "Linux": "Linux", "Windows": "Windows"}
RUN = "AI-Agent/vault-python AI-Agent/scripts/report_issue.py"
NOT_MINE = (".git", ".venv", ".vault-release", SCRATCH)  # folders whose names are nobody's notes
LOG_LINES, LOG_CHARS, LINK_CHARS = 40, 4000, 6000
SETTINGS = ("name", "github user", "team lead", "employer systems", "backup remote")
NO_VALUE = ("", "none", "(ask)")

# what stands in the place of something that was taken out
FILE, VAULT, HOME, USER, HOST = "<your-file>", "<vault>", "~", "<user>", "<host>"
NAME, EMAIL, SYSTEM, ADDRESS, RUNTIME = "<name>", "<email>", "<system>", "<address>", "<runtime>"
KEY, OUT = "<removed: it looked like a key>", "<left out>"
PUT = (FILE, VAULT, USER, HOST, NAME, EMAIL, SYSTEM, ADDRESS, RUNTIME, KEY, OUT)

# the kinds of the count at the end
K_FILE, K_WORD = "the name or path of one of your files", "a word that is also the name of one of your files"
K_PLACE, K_USER, K_HOST = "a place on this computer", "a user name", "the name of this computer"
K_NAME, K_EMAIL, K_SYSTEM = "a person's name", "an email address", "the name of one of your employer's systems"
K_ADDRESS, K_KEY = "an address", "something that looked like a key"
K_ASKED, K_LINES = "words you asked to leave out", "a line of the error text of no known form"
KINDS = (K_FILE, K_WORD, K_PLACE, K_USER, K_HOST, K_NAME, K_EMAIL, K_SYSTEM, K_ADDRESS, K_KEY, K_ASKED, K_LINES)

# the tool's own text in a report
TITLE = "Problem report: Stratum"
L_VERSION, L_SYSTEM, L_RELEASE = "Stratum version: ", "System: ", "Release and machine: "
L_TOOLS, L_ORIGIN = "Python, git and uv: ", "The folder came from: "
L_WHAT, L_COMMAND = "What happened:", "The command that failed:"
L_LOG, L_DOCTOR = "The error text, only the lines that may stay:", "The findings of the install check:"
L_COUNT = "Taken out of this report: "
ORIGINS = ("a git clone", "a ZIP file", "not known")
NONE_GIVEN = "Nothing was given."
NOT_FOUND = "not found"
FIXED = (TITLE, L_VERSION, L_SYSTEM, L_RELEASE, L_TOOLS, L_ORIGIN, L_WHAT, L_COMMAND, L_LOG, L_DOCTOR, L_COUNT)
LEVELS = ("error", "warn", "info", "BLOCK", "BLOCKED", "entered", "STOP", "WARN", "NOTE", "GATE", "CLEAR", "blocking")
TRACE = "Traceback (most recent call last):"
PROGRAMS = tuple(
    "git gh uv python python3 py sh bash zsh pwsh powershell sudo vault-python stratum-state setup.sh setup.cmd "
    "python.exe git.exe".split()
)
SUBCOMMANDS = tuple(
    "commit add push pull status log diff clone init merge fetch restore checkout switch run sync issue create && || |"
    " ;".split()
)
OPTIONS = tuple(
    "-am -An --all --amend --apply --cached --check --dry-run --finish --force --help --json --message --no-edit"
    " --no-pager --porcelain --prepare --ratchet --rebase --repair --report --staged --summary --update --version"
    " --write".split()
)
SPACES = "-_ \n\t\u00a0"
# Arabic: vowel signs, the hamza and the long stroke do not count in comparing, and these letters are written joined to
# a name: and, so; with, as, to; the (escaped, because the product's scripts hold no Arabic letter)
MARKS = re.compile(r"[\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed]")
JOINED = re.compile(r"[\u0648\u0641]?(?:[\u0628\u0644\u0643]?(?:\u0627\u0644)?|\u0644\u0644)")
ALEF_WASLA, ALEF, LAM = chr(0x671), chr(0x627), chr(0x644)
# letters that people write for each other at the end of a word: the round ta and ha, the undotted alef and ya
SAME = {ord(ALEF_WASLA): ALEF, 0x629: chr(0x647), 0x649: chr(0x64A)}
SERVANT = re.compile(r"\u0639\u0628\u062f ?(?=\u0627\u0644)")  # the first word of many names, with and without a space
ESCAPED = re.compile(r"(?:\\u[0-9a-fA-F]{4})+|(?:%[0-9a-fA-F]{2})+|(?:\\[0-3][0-7]{2})+")
LEFT = r"<left out: \d+ lines?>"  # what stands for a run of lines
OPAQUE = re.compile("\ue000\\d+\ue001|" + LEFT + "|" + "|".join(map(re.escape, PUT)))
# a full path: in a home, in some user's folder, or anywhere else but in the folders of the system
SEP = r"(?:[/\\]|%2f|%5c)+"
OWN = (
    r"(?:home(?:drive|path)?|userprofile|onedrive\w*|(?:local)?appdata|programdata|public|te?mp|tmpdir|(?:old)?pwd|cd"
    r"|xdg_\w+)"
)
NAMED = r"(?<![\w~/\\.])~(?=[^\W\d])[\w.-]+"  # `~sami`: a home that holds the login name
# at most three variables in a row: a long line of them must not cost seconds
HOMES = rf"~|<user>|(?:\$(?:env:)?{OWN}|\$\{{(?:env:)?{OWN}\}}|%{OWN}%){{1,3}}"
FULL_PATH = re.compile(
    rf"(?i)(?P<named>{NAMED}{SEP})|(?P<home>(?:{HOMES}){SEP})"
    r"|(?P<user>(?<![\w/\\.~<>-])(?:file:/+|[a-z]:|(?:/mnt)?/[a-z])?[/\\]+(?:home|users)[/\\]+)(?!<user>)"
    r"|(?<!\w)(?:file:/+|[a-z]:[/\\]+)(?=\S)"
    r"|(?<![\w:/\\>])\\{2,}[\w.$-]+[/\\]+"
    r"|(?<![\w/\\.~<>-])(?:\.\.[/\\]+)+(?=[^\s/\\])(?!\.\.?(?:[\s/\\]|$))"
    r"|(?<![\w/\\.~<>-])/(?!/)(?!(?:usr|bin|sbin|lib\d*|etc|dev|proc|sys)/)[^\s/\"'<>]+/"
)
DONE_PATH = re.compile(r"(?i)[^\s\"'<>]*(?:home|users)[/\\]+<user>")  # a full path that was cut before
QUOTES = {'"': '"', "'": "'", "`": "`", "\u201c": "\u201d", "\u2018": "\u2019", "\u00ab": "\u00bb"}
# only an ending of this list tells where a path with spaces stops
ENDING = re.compile(
    r"(?i)\.(?:pdf|docx?|xlsx?|pptx?|od[tsp]|rtf|txt|md|csv|tsv|json|ya?ml|toml|ini|log|html?|xml|png|jpe?g|gif|webp|heic"
    r"|svg|mp[34]|m4a|wav|mov|zip|gz|tar|7z|rar|py|sh|js|ts|exe|cmd|bat|ps1|db|sqlite|key|pem)(?![\w/\\]|[.-]\w)"
)
COLOUR = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b.")


class Item(NamedTuple):
    """A value that has to go: its form for comparing, what stands in its place, its kind, and whether it is a bare
    word that stays where the text writes it exactly as the product does."""

    form: str
    put: str
    kind: str
    bare: bool


class Product(NamedTuple):
    """What the product's own programs can print: rule names, finding ids and whole sentences."""

    rules: frozenset
    ids: frozenset
    sentences: frozenset


class Facts(NamedTuple):
    """What the cleaning knows: the shipped files with their hashes, the words that may stay, and what has to go."""

    root: Path
    shipped: dict
    folders: frozenset
    words: frozenset
    items: tuple
    tops: tuple
    vaults: tuple
    product: Product


# ---- one form for comparing -----------------------------------------------------------------------------------------
def decoded(token: str) -> list[tuple[str, int]]:
    """The characters behind an escaped run, each with the number of signs it took; [] when it is no text."""
    try:
        if token.startswith("\\u"):
            units = [int(x, 16) for x in token.split("\\u")[1:]]
            text = b"".join(u.to_bytes(2, "big") for u in units).decode("utf-16-be")
            return [(c, 6 * (1 + (ord(c) > 0xFFFF))) for c in text]
        size, base = (3, 16) if token[0] == "%" else (4, 8)
        raw = bytes(int(token[i + 1 : i + size], base) for i in range(0, len(token), size))
        return [(c, size * len(c.encode())) for c in raw.decode("utf-8")]
    except (UnicodeDecodeError, ValueError):
        return []


def characters(text: str) -> Iterable[tuple[str, int, int]]:
    """Each character of the text, read back from its escaped form, with its place; an opaque part is one sign."""
    i = 0
    while i < len(text):
        if m := OPAQUE.match(text, i):
            yield "\ufffc", i, m.end()
            i = m.end()
        elif (m := ESCAPED.match(text, i)) and (found := decoded(m.group())):
            for c, n in found:
                yield c, i, i + n
                i += n
        else:
            yield text[i], i, i + 1
            i += 1


def fold(text: str) -> tuple[str, list[tuple[int, int]]]:
    """The one form for comparing, and for each of its signs the place in the text: composed letters in small case, one
    sign for a run of spaces, `-`, `_` and line breaks, `/` for a run of slashes, no hidden character, one kind of
    digits, and an Arabic letter without its vowel signs and its hamza."""
    clusters: list[list] = []
    for c, a, b in characters(text):
        if unicodedata.category(c) == "Cf":
            continue
        if clusters and unicodedata.combining(c):
            clusters[-1][0] += c
            clusters[-1][2] = b
        else:
            clusters.append([c, a, b])
    out: list[str] = []
    places: list[tuple[int, int]] = []
    for c, a, b in clusters:
        letters = MARKS.sub("", unicodedata.normalize("NFD", c)).translate(SAME)
        for sign in unicodedata.normalize("NFC", letters).casefold():
            sign = " " if sign in SPACES else "/" if sign in "/\\" else str(unicodedata.decimal(sign, sign))
            if out and sign == out[-1] and sign in " /":
                places[-1] = (places[-1][0], b)
                continue
            out.append(sign)
            places.append((a, b))
    return "".join(out), places


def form_of(value: str) -> str:
    """A value in the one form for comparing."""
    return fold(value)[0].strip(" ")


def joined_forms(form: str) -> list[str]:
    """The form, with and without the space after the first word of names such as Abd Allah, and for an Arabic one with
    the article how it is written after the letter for «to»."""
    forms = dict.fromkeys(
        (form, SERVANT.sub(lambda m: m[0].strip(), form), SERVANT.sub(lambda m: m[0].strip() + " ", form))
    )
    if form.startswith(ALEF + LAM):
        forms.update(dict.fromkeys((LAM + form[1:], *([form[1:]] if form[2:3] == LAM else []))))
    return list(forms)


def stands_alone(folded: str, at: int, end: int) -> bool:
    """Is the value here a word of its own, or an Arabic one with only joined letters such as «and» before it?"""
    if is_letter(folded[end : end + 1]):
        return False
    begin = at
    while begin and at - begin < 5 and is_letter(folded[begin - 1]):  # one more than the longest joined letters
        begin -= 1
    arabic = 0x600 <= ord(folded[at]) <= 0x6FF
    return begin == at or (arabic and JOINED.fullmatch(folded, begin, at) is not None)


def cut(text: str, items: Iterable[Item], words: frozenset, count: collections.Counter, whole: bool = True) -> str:
    """The text without the items; the longest goes first. `whole`: only where no letter stands beside the value."""
    folded, places = fold(text)
    taken = bytearray(len(folded))
    spans = []
    looked = [(form, item) for item in items for form in joined_forms(item.form) if form]
    for form, item in sorted(looked, key=lambda x: -len(x[0])):
        at = folded.find(form)
        while at >= 0:
            end = at + len(form)
            a, b = places[at][0], places[end - 1][1]
            beside = whole and not stands_alone(folded, at, end)
            if beside or any(taken[at:end]) or (item.bare and text[a:b] in words):
                at = folded.find(form, at + 1)
                continue
            taken[at:end] = b"\1" * len(form)
            spans.append((a, b, item))
            at = folded.find(form, end)
    for a, b, item in sorted(spans, key=lambda s: -s[0]):
        text = text[:a] + item.put + text[b:]
        count[item.kind] += 1
    return text


def is_letter(sign: str) -> bool:
    """Would this sign beside a value make it a part of a longer word?"""
    return bool(sign) and sign.isalnum()


# ---- what the tool knows --------------------------------------------------------------------------------------------
def read_text(path: Path) -> str:
    """The text of a file of the product; '' when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def shipped_files(root: Path) -> dict:
    """{path: hash} of the release's manifest; {} when it cannot be read."""
    try:
        files = json.loads(read_text(root / "release_manifest.json"))["files"]
        return {str(k): str(v["sha256"]) for k, v in files.items()}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def unchanged(root: Path, shipped: dict, rel: str) -> bool:
    """Is this file of the release as it was shipped?"""
    try:
        return hashlib.sha256((root / rel).read_bytes()).hexdigest() == shipped.get(rel)
    except OSError:
        return False


def own_names(root: Path, shipped: dict, folders: frozenset) -> list[str]:
    """The paths of the files and folders in the vault that the release does not ship. Names only; nothing is opened. A
    project with its own git gives its folder's name; what is in it stays unread, as for every tool of the vault."""
    out = []
    for at, dirs, files in os.walk(root):
        if PROJECT_MARKER in files:
            dirs[:] = []
            continue
        base = Path(at).relative_to(root)
        dirs[:] = [d for d in dirs if (base / d).as_posix() not in NOT_MINE]
        rels = [(base / name).as_posix() for name in (*dirs, *files)]
        out += [rel for rel in rels if rel not in shipped and rel not in folders and rel not in NOT_MINE]
    return out


def name_items(rels: Iterable[str]) -> list[Item]:
    """Path, name and name without its ending of each file. One of under three letters goes only as part of its path."""
    out = {}
    for rel in rels:
        path = PurePosixPath(rel)
        for value in (path.stem, path.name, rel):
            form = form_of(value)
            if len(form) < 3:
                continue
            bare = "/" not in rel or value != rel
            out[form] = Item(form, FILE, K_WORD if bare and re.fullmatch(r"\w+", form) else K_FILE, bare)
    return list(out.values())


def spellings(path: str) -> list[str]:
    """A folder in the forms that the three systems write; case, slashes and %20 are the comparing's matter."""
    form = form_of(path).rstrip("/")
    out = [form]
    if m := re.fullmatch(r"([a-z]):(/.*)", form) or re.fullmatch(r"(?:/mnt)?/([a-z])(/.*)", form):
        out = [f"{m[1]}:{m[2]}", f"/{m[1]}{m[2]}", f"/mnt/{m[1]}{m[2]}"]
    return [x for x in out if len(x) > 2]


def person_items(value: str | None, put: str = NAME, kind: str = K_NAME) -> list[Item]:
    """A name, whole and each of its words of three letters or more."""
    value = (value or "").strip().strip("`").strip()
    if value.lower() in NO_VALUE:
        return []
    parts = [w for w in re.split(r"[\s_.,-]+", value) if len(w) > 2]
    return [Item(form_of(x), put, kind, True) for x in dict.fromkeys((value, *parts)) if len(form_of(x)) > 1]


def setting_items(settings: dict) -> list[Item]:
    """What the five settings say, as values to take out."""
    out = [i for key in SETTINGS[:3] for i in person_items(settings.get(key))]
    for part in re.split(r"[,;\u060c]|\band\b", settings.get("employer systems") or ""):
        if part.strip().strip("`").lower() not in NO_VALUE:
            out.append(Item(form_of(part.strip().strip("`")), SYSTEM, K_SYSTEM, True))
    backup = (settings.get("backup remote") or "").strip().strip("`")
    if backup.lower() not in NO_VALUE:
        out.append(Item(form_of(backup), ADDRESS, K_ADDRESS, False))
        pair = re.split(r"[/:]", backup.removesuffix(".git").rstrip("/"))[-2:]
        out += [Item(form_of("/".join(pair) + end), ADDRESS, K_ADDRESS, False) for end in ("", ".git")]
    return out


def product_words(shipped: dict, values: Iterable[str]) -> frozenset:
    """The closed set of words that may stay: the tool's own text, the values of the report, and each part of each path
    of the manifest, with and without its ending."""
    own = " ".join((*FIXED, TRACE, "File line in", *ORIGINS, NONE_GIVEN, NOT_FOUND, *PROGRAMS, *SUBCOMMANDS, *values))
    out = {*re.findall(r"\w+", own), *own.split(), *LEVELS, *OPTIONS}
    for rel in shipped:
        for part in rel.split("/"):
            out |= {part, PurePosixPath(part).stem}
    return frozenset(out)


def gather_facts(
    root: Path, home: str, users: Iterable[str], host: str, git: tuple[str, str], values: Iterable[str]
) -> Facts:
    """Everything the cleaning compares with, built once. The identity comes as arguments, so a test can make one up."""
    shipped = shipped_files(root)
    folders = frozenset(p.as_posix() for rel in shipped for p in PurePosixPath(rel).parents if p.name)
    mine = own_names(root, shipped, folders)
    vaults = tuple(spellings(str(root)))
    items = [Item(x, VAULT, K_PLACE, False) for x in vaults]
    items += [Item(x, HOME, K_PLACE, False) for x in spellings(home)]
    for user in {u for u in users if len(u) > 1}:
        items.append(Item(form_of(user), USER, K_USER, True))
        items.append(Item(form_of(re.sub(r"\W", "", user)[:6] + "~1"), USER, K_USER, False))
    items += [Item(form_of(x), HOST, K_HOST, True) for x in {host, host.split(".")[0]} if len(x) > 1]
    items += person_items(git[0])
    if git[1]:
        items.append(Item(form_of(git[1]), EMAIL, K_EMAIL, False))
    items += setting_items({key: owner_value(root, key) for key in SETTINGS})
    items += name_items(mine)
    tops = {rel.split("/")[0] for rel in (*folders, *(m for m in mine if (root / m).is_dir()))} - {""}
    return Facts(
        root,
        shipped,
        folders,
        product_words(shipped, values),
        tuple(items),
        tuple(sorted(tops)),
        vaults,
        product_texts(root, shipped),
    )


# ---- the cleaning ---------------------------------------------------------------------------------------------------
def plain(text: str) -> str:
    """The text without colour codes, control characters, and hidden characters that change what a line shows."""
    text = COLOUR.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs"))


def sub(pattern: str, put: str, kind: str, text: str, count: collections.Counter) -> str:
    """re.sub that counts what it takes out."""
    text, n = re.subn(pattern, put, text)
    if n:
        count[kind] += n
    return text


def take_keys(text: str, facts: Facts, count: collections.Counter) -> str:
    """Private keys as a block, the value after `password=` and the like, and each line where a key is found, also one
    that is broken over two lines."""
    text = sub(r"(?s)-{2,}BEGIN [^\n]*PRIVATE KEY.*?(?:-{2,}END [^\n]*|\Z)", KEY, K_KEY, text, count)
    words = "password|passwd|passphrase|token|secret|api[ _-]?key|access[ _-]?key"
    named = rf"(?im)((?:(?:{words})[\w-]{{0,40}}|\b(?:(?-i:[Pp]ass)|passcode|pwd|pin)\b)[\"']?\s*[=:]\s*)"
    # a password can have more than one word, so the rest of its line goes; a heading of the report is no password
    headings = "|".join(map(re.escape, (L_COMMAND, L_LOG, L_DOCTOR)))
    done = rf"(?!\s*(?:{re.escape(KEY)}[ \t]*$|(?:{headings})$|{re.escape(L_COUNT)}))"
    text = sub(named + done + r"[^\n]+", r"\1" + KEY, K_KEY, text, count)
    # "Password for the wifi: x". Not after token, secret or key, where a count or a note often follows. No label is: a
    # sentence that ends right behind the word, and git's own line. The colon of `://` and one in a mark end no label.
    # `*+` gives nothing back, so a line of joined addresses is read once and not in every possible way.
    git_line = r"(?!(?<=could not read )password for ['\"]https?://)"
    label = rf"(?:{OPAQUE.pattern}|://[^\s'\"<>:=]*+|(?!{OPAQUE.pattern})[^\n:=]){{0,40}}"
    spoken = rf"(?im)({git_line}\b(?:password|passwd|passphrase)s?\b(?![.!?]\s){label}[:=](?!//)[ \t]*)(?=\S)"
    text = sub(spoken + done + r"[^\n]+", r"\1" + KEY, K_KEY, text, count)
    text = sub(r"(?i)\b(bearer\s+)(?!<)\S{6,}", r"\1" + KEY, K_KEY, text, count)
    lines = text.split("\n")
    bad = {n - 1 for _kind, n, _what in scan_secrets(text)}
    for i in range(len(lines) - 1):
        pair = lines[i].rstrip() + lines[i + 1].lstrip()
        if not bad & {i, i + 1} and lines[i].strip() and scan_secrets(pair, entropy=False):
            bad |= {i, i + 1}
    if bad:
        count[K_KEY] += len(bad)
    return "\n".join(KEY if i in bad else line for i, line in enumerate(lines))


def path_end(text: str, start: int, after: int, tops: tuple[str, ...]) -> int:
    """Where a full path stops: at its closing quote, or at a known ending with no second file name and no more of a
    path behind it, a path in the vault apart. Where neither tells it, a name with spaces may go on, so the rest of the
    line belongs to it."""
    stop = text.find("\n", after)
    stop = len(text) if stop < 0 else stop
    closing = QUOTES.get(text[start - 1 : start])
    if closing and (m := re.compile(re.escape(closing) + r"(?![\w/\\])").search(text, after, stop)):
        return m.start()
    if m := ENDING.search(text, after, stop):
        following = FULL_PATH.search(text, m.end(), stop)
        rest = text[m.end() : following.start() if following else stop]
        known = tuple(f"{top}{sign}" for top in (VAULT, RUNTIME, *tops) for sign in "/\\")
        words = (w.lstrip("\"'`(") for w in rest.split())
        more = [w for w in words if (ENDING.search(w) or re.search(r"[/\\]", w)) and not w.startswith(known)]
        if re.match(r"[.,;:!?)\]]+(?:\s|$)", rest) or not more:
            return m.end()
    return stop


def take_paths(text: str, tops: tuple[str, ...], count: collections.Counter) -> str:
    """The text without full paths; of one in a home or in a user's folder its beginning stays, but never a login
    name."""
    out, at = [], 0
    while m := FULL_PATH.search(text, at):
        end = path_end(text, m.start(), m.end(), tops)
        out.append(text[at : m.start()])
        bare = text.startswith(OUT, m.end()) or not text[m.end() : end].strip()  # nothing behind it has to go
        if m["named"]:
            out.append(f"~{USER}/" + ("" if bare else OUT))
            count[K_USER] += 1
            at = m.end() if bare else end
            continue
        if DONE_PATH.match(text, m.start()) or (m["home"] and bare):
            out.append(m[0])
            at = m.end()
            continue
        put = m["home"] or (f"{m['user']}{USER}/" if m["user"] else "")
        out.append(put + OUT)
        count[K_USER if m["user"] else K_PLACE] += 1
        at = end
    return "".join((*out, text[at:]))


def take_places(text: str, facts: Facts, count: collections.Counter) -> str:
    """The vault, the runtime and the home folder, any other user's folder, and every other full path."""
    text = cut(text, [i for i in facts.items if i.kind == K_PLACE], facts.words, count)
    text = re.sub(r"(?:<vault>[/\\]+|(?<![\w.~/\\-])|(?<=[\s\"'(])[^\s\"'<>]*[/\\])\.venv(?=[/\\])", RUNTIME, text)
    text = take_paths(text, facts.tops, count)
    text = sub(r"(?i)([/\\]+(?:home|users)(?:[/\\]|%2f|%5c)+)[^/\\\s\"'<>:%]+", r"\1" + USER, K_USER, text, count)
    text = take_paths(text, facts.tops, count)
    # a short name of Windows, as SAMI~1; HEAD~2 is git's
    return sub(r"(?<![\w~])(?!HEAD~)[\w-]{1,8}~\d(?!\w)", USER, K_USER, text, count)


def take_addresses(text: str, facts: Facts, count: collections.Counter) -> str:
    """Git addresses, an address with a user in it, the part after `?`, email and IP addresses."""
    backup = [i for i in facts.items if i.kind in (K_ADDRESS, K_EMAIL)]
    text = cut(text, backup, facts.words, count)
    for pattern in (
        r"(?i)\b(?!https?:|file:)[a-z][a-z0-9+.-]{0,20}://[^\s\"'<>]+",
        r"(?i)\bhttps?://[^\s/@\"'<>]+@[^\s\"'<>]+",
        r"(?i)\bhttps?://[^\s\"'<>]+\.git\b[^\s\"'<>]*",
        r"(?<![\w.-])[\w.-]+@[\w.-]+:(?:~/)?(?:<left out>|[\w./~-]+)",
    ):
        text = sub(pattern, ADDRESS, K_ADDRESS, text, count)
    text = sub(r"(?i)(\bhttps?://[^\s?\"'<>]*\?)[^\s\"'<>]+", r"\1" + ADDRESS, K_ADDRESS, text, count)
    text = sub(r"(?<![\w.+-])[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+", EMAIL, K_EMAIL, text, count)
    text = sub(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?!\w|\.\d)", ADDRESS, K_ADDRESS, text, count)
    six = r"(?i)(?<![\w:])(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?::[0-9a-f:]*)"
    return sub(six + r"(?![\w:])", ADDRESS, K_ADDRESS, text, count)


def take_names(text: str, facts: Facts, count: collections.Counter) -> str:
    """The person's names, the employer's systems, this computer, and the names of the member's own files; then what
    still looks like a path in the vault. A path that the release ships stays whole."""
    text, kept = hold(text, facts)
    text = cut(text, [i for i in facts.items if i.kind not in (K_PLACE, K_ADDRESS, K_EMAIL)], facts.words, count)
    tops = "|".join(map(re.escape, facts.tops)) or r"(?!)"
    start = rf"(?:(?:<vault>|<your-file>)[/\\]+|(?<![\w/\\])(?:{tops})[/\\]+)"
    text = sub(start + r"(?:[^\n\"<>|:]*?\.[A-Za-z]\w{0,9}(?!\w)|[^\n\"<>|:]+)", f"{VAULT}/{FILE}", K_FILE, text, count)
    return release(text, kept)


def hold(text: str, facts: Facts) -> tuple[str, list[str]]:
    """The text with each shipped path, each path in the runtime, each rule's name and the tool's own
    lines behind one sign."""
    kept: list[str] = []
    rules = facts.product.rules | facts.product.ids

    def keep(m: re.Match) -> str:
        path = re.sub(r"[/\\]+", "/", m[0].removeprefix(VAULT)).strip("/").rstrip(".")
        if m[0].startswith((RUNTIME, *FIXED)) or path in facts.shipped or path in facts.folders or path in rules:
            kept.append(m[0])
            return f"\ue000{len(kept) - 1}\ue001"
        return m[0]

    kind = rf"(?:{'|'.join(map(re.escape, KINDS))}): \d+"
    own = "|".join((rf"{re.escape(L_COUNT)}{kind}(?:; {kind})*\.$", *map(re.escape, FIXED)))
    path = r"(?<![\w/\\.~-])(?:<vault>[/\\]+)?[\w.-]+(?:[/\\]+[\w.-]+)*[/\\]*"
    text = re.sub(rf"(?m)^(?:{own})", keep, text)
    text = re.sub(r"<runtime>[\w./\\+-]*", keep, text)
    text = re.sub(path + r"(?<![.])", lambda m: keep(m) if re.search(r"[/\\]", m[0]) else m[0], text)
    return re.sub(r"[\w-]+", lambda m: keep(m) if m[0] in rules else m[0], text), kept


def release(text: str, kept: list[str]) -> str:
    """The text with what `hold` put behind a sign."""
    return re.sub("\ue000(\\d+)\ue001", lambda m: kept[int(m[1])], text)


Step = Callable[[str, Facts, collections.Counter], str]
# the keys twice: a label that is too long while it holds a path or an address fits once that is a mark
ALL_STEPS: tuple[Step, ...] = (take_keys, take_places, take_addresses, take_names, take_keys)
STEPS = ALL_STEPS  # the cleaning; the last look always takes ALL_STEPS


def clean(text: str, facts: Facts, count: collections.Counter, steps: Iterable[Step] | None = None) -> str:
    """The text without what is private."""
    text = plain(text)
    for step in STEPS if steps is None else steps:
        text = step(text, facts, count)
    return text


def last_look(texts: Iterable[str], facts: Facts) -> list[str]:
    """The kinds of what must not be in a finished text and still is; [] when it may leave. Never the value."""
    count: collections.Counter = collections.Counter()
    for text in texts:
        clean(text, facts, count, ALL_STEPS)
    return sorted(count)


# ---- the lines that may stay ----------------------------------------------------------------------------------------
def constants(tree: ast.AST) -> tuple[set, set]:
    """(the quoted texts of a script, the beginnings of its texts with a value filled in)."""
    texts, begins = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts.add(node.value.strip())
        elif isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            begins.add(str(node.values[0].value))
    return texts, begins


def product_texts(root: Path, shipped: dict) -> Product:
    """What the shipped, unchanged scripts can print."""
    rules, ids, sentences = set(), set(), set()
    for rel in shipped:
        # a test's sentences are never printed to a user, and they hold made-up notes
        if not rel.endswith(".py") or rel.endswith("-tests.py") or not unchanged(root, shipped, rel):
            continue
        try:
            texts, begins = constants(ast.parse(read_text(root / rel)))
        except (SyntaxError, ValueError):
            continue
        sentences |= {t for t in texts if len(t.split()) >= 4 and "\n" not in t}
        name = PurePosixPath(rel).name
        begins = {b for b in begins if re.fullmatch(r"[A-Za-z][\w-]*-", b)}
        named = texts | {b + t for b in begins for t in texts if re.fullmatch(r"[\w-]+", t)}
        if name in ("audit.py", "folder_check.py"):
            shape = r"[A-Z]+\d*(?:-[\w-]+)+|[A-Z]{4,6}" if name == "folder_check.py" else r"[A-Z]+\d*(?:-[\w-]+)+"
            rules |= {t for t in named if re.fullmatch(shape, t)}
        elif name == "vault_doctor.py":
            ids |= {t for t in named if re.fullmatch(r"[a-z]+(?:-[a-z]+)+", t)}
    return Product(frozenset(rules), frozenset(ids), frozenset(sentences))


def audit_line(line: str, facts: Facts, product: Product) -> str | None:
    """A line of audit.py in its exact form with tabs: level, rule, place and line number. The rest quotes the page,
    also a shipped one: it may speak of the page as it was before the member put it back."""
    parts = line.split("\t")
    cells = parts[1:] if parts[0] == "BLOCK" else parts
    if len(parts) != 5 or cells[0] not in ("error", "warn", "info") or cells[1] not in product.rules:
        return None
    m = re.fullmatch(r"(.+):(\d+)", cells[2])
    if not m:
        return None
    place = m[1] if m[1] in facts.shipped else FILE
    return "\t".join((*parts[: len(parts) - len(cells)], cells[0], cells[1], f"{place}:{m[2]}"))


def loose_line(line: str, facts: Facts, product: Product) -> str | None:
    """A line with a level and a rule of the product in any other shape: these two, and a shipped path with the number
    after it."""
    words = [w.strip("[](),;:\"'`") for w in line.split()]
    level = next((w for w in words if w in ("error", "warn", "info", "BLOCKED", "entered")), None)
    rules = [w for w in words if w in product.rules]
    if not level or not rules:
        return None
    found = (re.fullmatch(r"(.+?)(?::(\d+))?", w) for w in words if w)
    place = next((m[0] for m in found if m and m[1] in facts.shipped), FILE)
    return f"{level} {', '.join(dict.fromkeys(rules))} {place}"


def frame_line(line: str, facts: Facts) -> str | None:
    """A frame of a traceback in a file of the release or of the runtime, with its line and its function."""
    m = re.fullmatch(r"\s*File \"([^\"]+)\", line (\d+)(?:, in (.+))?", line)
    if not m:
        return None
    path = re.sub(r"[/\\]+", "/", m[1])
    where = None
    if inside := re.fullmatch(r"(?:.*/)?\.venv/([\w./+-]+)", path):
        where = f"{RUNTIME}/{inside[1]}"
    parts = path.split("/")
    for k in range(1, len(parts) + 1):
        rel = "/".join(parts[-k:])
        if rel in facts.shipped and form_of("/".join(parts[:-k])) in ("", *facts.vaults):
            where = rel
    if where is None:
        return None
    function = (
        m[3]
        if m[3] and re.fullmatch(r"[^\W\d]\w*|<(?:module|lambda|listcomp|genexpr|dictcomp|setcomp)>", m[3])
        else OUT
    )
    return f'  File "{where}", line {m[2]}, in {function}'


def exception_line(line: str) -> str | None:
    """The name of the exception in the last line of a traceback; its text goes."""
    m = re.fullmatch(r"([^\W\d]\w*(?:\.[^\W\d]\w*)*)(:.*)?", line)
    if not m:
        return None
    kind = getattr(builtins, m[1], None)
    known = isinstance(kind, type) and issubclass(kind, BaseException)
    if not known and not ("." in m[1] and m[1].endswith(("Error", "Exception", "Warning"))):
        return None
    return m[1] + (f": {OUT}" if m[2] else "")


def known_line(line: str, facts: Facts, product: Product) -> str | None:
    """What stays of a line outside a traceback; None when it has none of the known forms."""
    if found := audit_line(line, facts, product) or loose_line(line, facts, product):
        return found
    text = line.strip()
    if (m := re.match(r"(STOP|WARN|NOTE) +\[([a-z-]+)\]", text)) and m[2] in product.ids:
        return f"{m[1]} [{m[2]}]"
    if re.fullmatch(r"GATE (?:CLEAR|BLOCKED) blocking=\d+", text) or text == TRACE or text in product.sentences:
        return text
    return None


def lines_that_stay(log: str, facts: Facts, product: Product, count: collections.Counter) -> list[str]:
    """The log line by line: a known form stays, and a run of others becomes one line that says how many went."""
    out: list[str] = []
    gone, trace = 0, False
    for line in [*plain(log).split("\n"), None]:
        kept = None
        if line is not None:
            if not line.strip():
                continue
            if trace and not line[0].isspace():
                kept, trace = exception_line(line.rstrip()), False
            elif trace:
                kept = frame_line(line.rstrip(), facts)
            kept = kept or known_line(line, facts, product)
            trace = trace or kept == TRACE
        if kept is None and line is not None:
            gone += 1
            continue
        if gone:
            out.append(f"<left out: {gone} line{'s' * (gone > 1)}>")
            count[K_LINES] += gone
            gone = 0
        if kept is not None:
            out.append(kept)
    return out


def command_that_stays(command: str, facts: Facts) -> str:
    """The program, an option without a value, a shipped path and a word of the product; every other word goes, and so
    does all that follows the first line."""
    first, *rest = plain(command).strip().split("\n")
    out: list[str] = []
    for i, word in enumerate(first.split()):
        path = re.sub(r"[/\\]+", "/", word)
        name = word.partition("=")[0]
        if word.startswith("-"):
            stays = word if re.fullmatch(r"-[A-Za-z]", word) or word in OPTIONS else OUT
            stays = f"{name}={OUT}" if name != word and name in OPTIONS else stays
        elif path in facts.shipped or path in facts.folders or word in facts.words:
            stays = word
        else:
            stays = PurePosixPath(path).name if i == 0 and PurePosixPath(path).name in PROGRAMS else OUT
        if stays != OUT or out[-1:] != [OUT]:
            out.append(stays)
    if rest and out[-1:] != [OUT]:
        out.append(OUT)
    return " ".join(out)


def cut_to_size(lines: list[str]) -> str:
    """The last 40 lines and 4,000 characters, by whole lines."""
    lines = lines[-LOG_LINES:]
    while len(lines) > 1 and len("\n".join(lines)) > LOG_CHARS:
        lines = lines[1:]
    return "\n".join(lines)[-LOG_CHARS:]


# ---- the report -----------------------------------------------------------------------------------------------------
def run(argv: list[str], cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess | None:
    """A program's answer; None when it is not there or does not answer."""
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def tool_version(name: str) -> str:
    """The version of a program on this computer."""
    path = shutil.which(name)
    done = run([path, "--version"]) if path else None
    m = re.search(r"\d+(?:\.\d+)+", done.stdout) if done else None
    return m[0] if m else NOT_FOUND


def origin(root: Path) -> str:
    """Was the folder cloned, or did it come from a ZIP file? Read from the first line of git's own log, where only its
    first word is looked at."""
    first = read_text(root / ".git/logs/HEAD").split("\n")[0].partition("\t")[2]
    return (
        ORIGINS[0] if first.startswith("clone:") else ORIGINS[1] if first.startswith("commit (initial)") else ORIGINS[2]
    )


def system_values(root: Path) -> dict:
    """The values of the report's first lines."""
    version = read_text(root / "VERSION").strip()
    return {
        L_VERSION: version if re.fullmatch(r"[\w.+-]{1,40}", version) else NOT_FOUND,
        L_SYSTEM: SYSTEMS.get(platform.system(), "Linux"),
        L_RELEASE: f"{platform.release()}, {platform.machine()}",
        L_TOOLS: f"{platform.python_version()}, {tool_version('git')}, {tool_version('uv')}",
        L_ORIGIN: origin(root),
    }


def facts_here(root: Path, values: dict) -> Facts:
    """The facts of this computer and this user."""
    home = str(Path.home())
    git = shutil.which("git")
    asked = [run([git, "config", "--get", key], root) if git else None for key in ("user.name", "user.email")]
    name, email = (a.stdout.strip() if a else "" for a in asked)
    return gather_facts(
        root, home, (getpass.getuser(), Path(home).name), platform.node(), (name, email), values.values()
    )


def doctor_lines(root: Path) -> str:
    """The findings of the install check, when the vault has it."""
    script = root / "AI-Agent/scripts/vault_doctor.py"
    done = run([sys.executable, str(script), "--check"], root, 120) if script.is_file() else None
    return done.stdout if done else ""


def block(text: str) -> str:
    """The text as a code block whose fence is longer than any row of backticks in it."""
    fence = "`" * max(3, 1 + max((len(x) for x in re.findall(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def counted(count: collections.Counter) -> str:
    """The last line of the report: what was taken out, by kind."""
    return L_COUNT + ("; ".join(f"{kind}: {n}" for kind, n in sorted(count.items())) or "nothing") + "."


def build(values: dict, facts: Facts, what: str, command: str, log: str, doctor: str) -> str:
    """The report's text. Nothing enters it as given."""
    count: collections.Counter = collections.Counter()
    product = facts.product
    parts = ["".join(f"{label}{value}\n" for label, value in values.items())]
    parts.append(f"{L_WHAT}\n\n{own_words(clean(what, facts, count).strip()) or NONE_GIVEN}\n")
    if command.strip():
        parts.append(f"{L_COMMAND}\n\n{block(clean(command_that_stays(command, facts), facts, count))}\n")
    for label, text in ((L_LOG, log), (L_DOCTOR, doctor)):
        if text.strip():
            lines = lines_that_stay(text, facts, product, count)
            kept = clean("\n".join(lines), facts, count)
            parts.append(f"{label}\n\n{block(cut_to_size(kept.split(chr(10))))}\n")
    return "\n".join((*parts, counted(count))) + "\n"


def own_words(text: str) -> str:
    """The user's words, where a line that reads like a heading of the report is marked as a quote. The title, the link
    and `--leave-out` find their places by these headings."""
    return re.sub(rf"(?m)^(?=(?:{'|'.join(map(re.escape, FIXED))}))", "> ", text)


def title_of(body: str) -> str:
    """The fixed title, from the report itself: version, system and the first rule or finding that stayed. The rule is
    looked for below the last headings only, never in the user's own words."""
    value = {
        label: (re.search(rf"(?m)^{re.escape(label)}(.*)$", body) or ["", ""])[1] for label in (L_VERSION, L_SYSTEM)
    }
    found = "\n".join(re.split(rf"(?m)^(?:{re.escape(L_LOG)}|{re.escape(L_DOCTOR)})$", body)[1:])
    rule = re.search(
        r"(?m)^(?:BLOCK\t)?(?:error|warn|info|BLOCKED|entered)[ \t]([A-Z][\w-]+)|^(?:STOP|WARN|NOTE) \[([a-z-]+)\]",
        found,
    )
    return f"{TITLE} {value[L_VERSION]} on {value[L_SYSTEM]}" + (f", {rule[1] or rule[2]}" if rule else "")


def code_of(body: str) -> str:
    """Eight letters made from the report's content."""
    return (
        hashlib.sha256(body.encode()).hexdigest()[:8].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    )


def saved(root: Path, code: str) -> Path:
    """The file of a report. It is no `.md`: the audit in the hook reads those, and would stop the next save."""
    return root / SCRATCH / f"issue-{code}.txt"


class Refused(Exception):
    """The tool does not save, link or send; the message says why."""


def refuse_private(texts: Iterable[str], facts: Facts) -> None:
    """The last look before a text leaves."""
    if hits := last_look(texts, facts):
        raise Refused(
            "Stopped: the finished report still holds something private (" + "; ".join(hits) + "). Nothing was saved, "
            "linked or sent. Try again with other words, or with less of the error text."
        )


def save(root: Path, body: str, facts: Facts) -> str:
    """Write the report and give its code."""
    refuse_private((title_of(body), body), facts)
    code = code_of(body)
    path = saved(root, code)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body.encode())
    return code


def load(root: Path, code: str) -> str:
    """The saved report, only when it is still what was shown."""
    try:
        body = saved(root, code).read_bytes().decode("utf-8") if re.fullmatch(r"[a-p]{8}", code) else None
    except (OSError, UnicodeDecodeError):
        body = None
    if body is None:
        raise Refused("There is no saved report with this code. Nothing was sent. Build the report again.")
    if code_of(body) != code:
        raise Refused("The saved report was changed after it was shown. Nothing was sent. Build the report again.")
    return body


def leave_out(body: str, asked: list[str], words: frozenset = frozenset()) -> tuple[str, int]:
    """The report without the words the user named, and how often they stood there. The first lines and the tool's own
    headings stay."""
    head, sep, rest = body.partition(L_WHAT)
    count: collections.Counter = collections.Counter()
    own = {label: f"\ue000{i}\ue001" for i, label in enumerate((L_COMMAND, L_LOG, L_DOCTOR, L_COUNT))}
    rest, _, last = rest.rpartition(L_COUNT)
    for label, sign in own.items():
        rest = re.sub(rf"(?m)^{re.escape(label)}$", sign, rest)
    items = [Item(form_of(a), OUT, K_ASKED, False) for a in asked if form_of(a)]
    for long in (True, False):  # a very short word only where it stands alone
        rest = cut(rest, [i for i in items if (len(i.form) > 2) == long], words, count, whole=not long)
    for label, sign in own.items():
        rest = rest.replace(sign, label)
    n = count[K_ASKED]
    if n:
        last = f"{'' if last.startswith('nothing') else last.rstrip().rstrip('.') + '; '}{K_ASKED}: {n}.\n"
    return head + sep + rest + L_COUNT + last, n


# ---- showing, sending and the link ----------------------------------------------------------------------------------
def gh_state() -> tuple[str | None, str]:
    """(the gh program, '') when it can send, else (None, why not)."""
    gh = shutil.which("gh")
    if not gh:
        return None, "The GitHub program gh is not installed here"
    done = run([gh, "auth", "status", "--active", "--hostname", SERVER])
    if done is None or done.returncode:
        return None, f"The GitHub program gh is not logged in to {SERVER}"
    return gh, ""


def show(body: str, code: str) -> None:
    """All of the report, and what the user has to know before a yes."""
    print(f"Title: {title_of(body)}\n\n{body}\nCode: {code}   (saved in {SCRATCH}/issue-{code}.txt)\n")
    print("Before you say yes:")
    print("- The report becomes a public issue. Anyone can read it, and it stays.")
    print("- It carries the name of your GitHub account.")
    print("- A security problem does not go here. SECURITY.md names the private channel for it.")
    print("- Nothing has been sent yet.")
    print("- If something here is private, tell me the words and I take them out.")


def offer(root: Path, body: str, code: str) -> int:
    """The end of a build: ask in a terminal, else tell the agent what to do after the user's yes."""
    show(body, code)
    gh, why = gh_state()
    link = f"{RUN} --link {code}"
    if gh and sys.stdin.isatty() and sys.stdout.isatty():
        repository = REPOSITORY.removeprefix(SERVER + "/")
        print(f"\nSend this report as a public issue to {repository}? Type yes to send.")
        if sys.stdin.readline().strip() == "yes":
            return send(root, code, gh)
        print("Nothing was sent.")
        return 0
    print("\nFor the agent: show this whole report to the user, and ask. Do nothing more without the user's yes.")
    print(f'To take words out: {RUN} --from {code} --leave-out "WORDS"')
    if gh:
        print(f"After the user's yes: {RUN} --send {code}")
        print(f"Or, to send it in the browser: {link}")
    else:
        print(f"{why}, so it cannot be sent from here. After the user's yes, {link} prints a link for the browser.")
    return 0


def send(root: Path, code: str, gh: str) -> int:
    """Send the saved report as an issue."""
    body = load(root, code)
    done = run(
        [gh, "issue", "create", "--repo", REPOSITORY, "--title", title_of(body), "--body-file", str(saved(root, code))]
    )
    if done is None or done.returncode:
        print(f"gh could not send the report: {(done.stderr if done else 'no answer').strip()}", file=sys.stderr)
        print(f"Or send it in the browser: {RUN} --link {code}", file=sys.stderr)
        return 4
    print(f"Sent: {done.stdout.strip()}")
    return 0


def link_fields(body: str) -> dict:
    """The form's fields from the report."""
    value = {
        label: (re.search(rf"(?m)^{re.escape(label)}(.*)$", body) or ["", ""])[1] for label in (L_VERSION, L_SYSTEM)
    }
    head, _, rest = body.partition(L_WHAT)
    label = next((x for x in (L_COMMAND, L_LOG, L_DOCTOR, L_COUNT) if f"\n{x}" in rest), L_COUNT)
    what, _, more = rest.partition(f"\n{label}")
    return {
        "version": value[L_VERSION],
        "os": value[L_SYSTEM],
        "what": what.strip(),
        "steps": "See the command and the error text in the report below.",
        # the form shows this field as code already, so the report's own fences go
        "state": re.sub(r"(?m)^`{3,}(?:text)?\n?", "", f"{head.strip()}\n\n{label}{more}").strip(),
    }


def link_of(body: str, name: str, ids: Iterable[str]) -> str:
    """The address of a new issue that carries the report, at most 6,000 characters long."""
    fields = {k: v for k, v in link_fields(body).items() if k in set(ids)}

    def address(changed: dict) -> str:
        asked = {"template": "bug.yml", "title": title_of(body), **fields, **changed}
        return f"{REPO}/issues/new?" + urllib.parse.urlencode(asked, quote_via=urllib.parse.quote)

    if len(address({})) <= LINK_CHARS:
        return address({})
    note = f"\n\nThe text was cut to fit. The full text is in the saved file {name}."
    state = fields.get("state", "")
    low, high = 0, len(state)
    while low < high:
        half = (low + high + 1) // 2
        low, high = (half, high) if len(address({"state": state[:half] + note})) <= LINK_CHARS else (low, half - 1)
    if low and len(address({"state": state[:low] + note})) <= LINK_CHARS:
        return address({"state": state[:low] + note})
    paste = f"The text is too long for a link. Please paste the text of the saved file {name} here."
    return address({k: paste if k == "what" else "See above." for k in ("what", "steps", "state") if k in fields})


def print_link(root: Path, code: str, facts: Facts) -> int:
    """The link, under the same yes as a send."""
    body = load(root, code)
    ids = re.findall(r"(?m)^[ \t]+id:[ \t]*([\w-]+)", read_text(root / FORM)) or FORM_IDS
    refuse_private((title_of(body), body), facts)
    print("Opening this link already sends the text to GitHub, and Submit makes it public:")
    print(link_of(body, f"{SCRATCH}/issue-{code}.txt", ids))
    return 0


def parse(argv: list[str] | None) -> argparse.Namespace:
    """The call; a wrong one ends with exit 2."""
    p = argparse.ArgumentParser(
        prog="report_issue.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--what", help="what happened, in the user's own words")
    p.add_argument("--command", default="", help="the command that failed; it is not run again")
    p.add_argument("--log", help="a file with the error text, or - for standard input")
    p.add_argument("--leave-out", action="append", default=[], metavar="WORDS", help="words to take out of the report")
    p.add_argument("--from", dest="source", metavar="CODE", help="the saved report to take words out of")
    p.add_argument("--send", metavar="CODE", help="send the saved report, after the user's yes")
    p.add_argument("--link", metavar="CODE", help="print a link for the saved report, after the user's yes")
    a = p.parse_args(argv)
    if sum(x is not None for x in (a.what, a.source, a.send, a.link)) != 1:
        p.error("give one of --what, --from, --send and --link")
    if a.source is not None and not a.leave_out:
        p.error("--from needs --leave-out")
    if a.what is None and (a.command or a.log):
        p.error("--command and --log go with --what")
    if (a.send or a.link) and a.leave_out:
        p.error("--leave-out goes with --what or --from")
    return a


def built(root: Path, a: argparse.Namespace) -> int:
    """The build mode."""
    log = ""
    if a.log:
        try:
            log = (sys.stdin.buffer.read() if a.log == "-" else Path(a.log).read_bytes()).decode("utf-8", "replace")
        except OSError:
            print("The file with the error text cannot be read. Nothing was saved or sent.", file=sys.stderr)
            return 2
    values = system_values(root)
    facts = facts_here(root, values)
    body = build(values, facts, a.what, a.command, log, doctor_lines(root))
    body, _ = leave_out(body, a.leave_out)
    return offer(root, body, save(root, body, facts))


def taken_out(root: Path, a: argparse.Namespace) -> int:
    """The mode that takes more out of a saved report."""
    body, n = leave_out(load(root, a.source), a.leave_out)
    if not n:
        print("These words are not in the report, so nothing changed.")
    code = save(root, body, facts_here(root, system_values(root)))
    if code != a.source:
        saved(root, a.source).unlink(missing_ok=True)
    return offer(root, body, code)


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    """The command."""
    force_utf8_stdio()
    a = parse(argv)
    root = root or Path(__file__).resolve().parents[2]
    try:
        if a.what is not None:
            return built(root, a)
        if a.source is not None:
            return taken_out(root, a)
        if a.link is not None:
            return print_link(root, a.link, facts_here(root, system_values(root)))
        gh, why = gh_state()
        body = load(root, a.send)
        if not gh:
            raise Refused(f"{why}. Nothing was sent. To send it in the browser: {RUN} --link {a.send}")
        refuse_private((title_of(body), body), facts_here(root, system_values(root)))
        return send(root, a.send, gh)
    except Refused as e:
        print(e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
