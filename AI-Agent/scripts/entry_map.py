# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""AD11 C1-04 D2/D3/D6 -- entry map generator (final, validated v3 logic).

Generates a tree map of the vault by walking the filesystem (not git state):
untracked files appear, gitignored paths are excluded -- they are either
rebuildable indexes or secret-bearing (probe evidence: .gitignore hides
data.json which holds connector tokens). Dot-directories are hard-excluded.

Caps (D6): depth 3, max 200 lines, max 8 KB output; directories above 15
files collapse into one line. Output to stdout only -- never written to
disk (Z9: no shared state, no partial writes, no locking needed).

Usage: python entry_map.py [root] [max_depth]
Fallback path (D5): run directly on the vault root when state.py fails.
"""
from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable

MAX_DEPTH = 3
MAX_LINES = 200
MAX_BYTES = 8192
COLLAPSE = 15
HARD_EXCLUDE = frozenset({".git", ".smart-env", ".obsidian", "node_modules", "__pycache__",
                          ".trash", ".stfolder", "pylib"})
ANCHORS = frozenset({"01-Projects", "02-Areas", "03-Resources", "04-Archive", "AI-Agent"})
PROJECT_MARKER = ".stratum-project"   # S16: a project repository is listed, never entered or counted


def is_dir(entry: os.DirEntry) -> bool:
    """As os.walk: an entry that cannot be read (a link to itself) is a file."""
    try:
        return entry.is_dir()
    except OSError:
        return False


def has_marker(folder: str) -> bool:
    """The marker is a file in folder, as Path.is_file answers it: a folder that cannot be entered raises
    PermissionError before Python 3.14 and holds no marker from 3.14 on."""
    try:
        return (os.stat(folder + "/" + PROJECT_MARKER).st_mode & 0o170000) == 0o100000
    except PermissionError:
        if sys.version_info >= (3, 14):
            return False
        raise
    except OSError:
        return False


def gitignore_patterns(root: str) -> list[str]:
    """The pattern lines of root/.gitignore."""
    try:
        with open(root + "/.gitignore", encoding="utf-8") as handle:
            raw = handle.read()
    except (FileNotFoundError, NotADirectoryError):
        return []
    lines = (line.strip() for line in raw.splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def star_parts(patterns: list[str]) -> tuple[tuple, list, list]:
    """The `*` patterns as (name suffixes, expressions for a name, (fixed beginning, expression) for a path)."""
    normcase = os.path.normcase   # fnmatch folds case and slashes on Windows
    separator = normcase("/")
    suffixes, names, paths = [], [], []
    for p in patterns:
        if p.endswith("/") or "*" not in p:
            continue
        q = normcase(p)
        if q[0] == "*" and separator not in q and not any(c in q[1:] for c in "*?["):
            suffixes.append(q[1:])
            continue
        import fnmatch
        expression = fnmatch.translate(q)
        if separator not in q:
            names.append(expression)                                         # a name holds no separator
        paths.append((re.split(r"[*?\[]", q, maxsplit=1)[0], expression))    # a path starts with the fixed beginning
    return tuple(suffixes), names, paths


def either(expressions: list) -> str:
    """One expression that matches any of them."""
    return "|".join(f"(?:{x})" for x in expressions)


class Ignore:
    """The patterns of .gitignore, compiled. A relative folder is "" or ends in "/"."""

    def __init__(self, patterns: list[str]) -> None:
        folders = [p for p in patterns if p.endswith("/")]   # match every path below the folder
        self.plain = {p for p in patterns if not p.endswith("/") and "*" not in p}   # rel == p, below p, or the name
        self.under = tuple(p + "/" for p in self.plain)
        self.normcase = os.path.normcase
        self.same = self.normcase("aA/") == "aA/"
        self.suffix, names, self.paths = star_parts(patterns)
        self.name_match = re.compile(either(names)).match if names else None
        self.folder_search = re.compile("|".join("(?:^|/)" + re.escape(p) for p in folders)).search if folders else None
        self.compiled: dict = {}

    def inherited(self, rel: str) -> bool:
        """Every path below this folder is ignored."""
        return bool(rel) and (rel.startswith(self.under) or bool(self.folder_search and self.folder_search(rel)))

    def path_match(self, folded: str) -> Callable | None:
        """The match of the patterns that can reach a path in this folder."""
        live = tuple(x for start, x in self.paths if folded.startswith(start) or start.startswith(folded))
        if not live:
            return None
        match = self.compiled.get(live)
        if match is None:
            match = self.compiled[live] = re.compile(either(live)).match
        return match

    def keep(self, found: list[str], rel: str) -> list[str]:
        """The names in folder rel that no rule about the path itself ignores, in their order."""
        folded = rel if self.same else self.normcase(rel)
        path_match = self.path_match(folded)
        out = []
        for name in found:
            if name[0] == "." and name != ".gitignore" or name in HARD_EXCLUDE or name in self.plain:
                continue
            q = name if self.same else self.normcase(name)
            if self.suffix and q.endswith(self.suffix) or self.name_match and self.name_match(q):
                continue
            if rel and rel + name in self.plain or path_match and path_match(folded + q):
                continue
            out.append(name)
        return out


def listing(seen: dict, folder: str) -> tuple:
    """Files and folders in disk order, which folders are links, marked, and the error if any. Each folder is read
    once and kept in seen."""
    hit = seen.get(folder)
    if hit is None:
        files, dirs, links, error = [], [], set(), None
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if is_dir(entry):
                        dirs.append(entry.name)
                        if entry.is_symlink():
                            links.add(entry.name)
                    else:
                        files.append(entry.name)
        except OSError as exc:
            files, dirs, links, error = [], [], set(), exc
        hit = seen[folder] = (files, dirs, links, PROJECT_MARKER in files, error)
    return hit


def count_all(seen: dict, top: str) -> int:
    """Every file below top, ignored ones too; a linked top is entered, links below it are not."""
    count, stack = 0, [top]
    while stack:
        folder = stack.pop()
        files, dirs, links, marked, _error = listing(seen, folder)
        if marked and folder != top:
            continue
        count += len(files)
        stack += [folder + "/" + s for s in dirs if s not in links]
    return count


def map_lines(seen: dict, ignore: Ignore, out: list[str], folder: str, rel: str, depth: int) -> None:
    """Append to out the lines of folder and of what is below it, down to MAX_DEPTH."""
    if depth > MAX_DEPTH:
        return
    files, dirs, _links, _marked, error = listing(seen, folder)
    if error is not None:
        if isinstance(error, PermissionError):
            return
        raise error
    if ignore.inherited(rel):
        return
    indent = "  " * depth
    out.extend(indent + f for f in sorted(ignore.keep(files, rel), key=str.lower))
    subdirs = sorted(ignore.keep(dirs, rel), key=str.lower)
    subdirs.sort(key=lambda s: 0 if s in ANCHORS else 1)
    for name in subdirs:
        path = folder + "/" + name
        if has_marker(path):
            out.append(f"{indent}{name}/ (project repository)")
            continue
        if depth + 1 >= MAX_DEPTH and (count := count_all(seen, path)) > COLLAPSE:
            out.append(f"{indent}{name}/ ({count} files)")
            continue
        out.append(f"{indent}{name}/")
        map_lines(seen, ignore, out, path, rel + name + "/", depth + 1)


def total_files(seen: dict, ignore: Ignore, root: str) -> int:
    """The files of the map's total: none that is ignored, none behind a link or a dot folder."""
    total, stack = 0, [(root, "")]
    while stack:
        folder, rel = stack.pop()
        files, dirs, links, marked, _error = listing(seen, folder)
        if rel and (marked or ignore.inherited(rel)):
            continue
        total += len(ignore.keep(files, rel))
        stack += [(folder + "/" + s, rel + s + "/") for s in dirs
                  if s not in links and s not in HARD_EXCLUDE and (s[0] != "." or s == ".gitignore")]
    return total


def entry_map(root: str) -> str:
    """The map of root, with its footer."""
    ignore = Ignore(gitignore_patterns(root))
    seen: dict = {}
    out: list[str] = []
    map_lines(seen, ignore, out, root, "", 0)
    total = total_files(seen, ignore, root)
    out.insert(0, f"# Entry Map -- {total} files -- read-only -- {time.strftime('%Y-%m-%d %H:%M')}")
    if len(out) > MAX_LINES - 1:
        out = out[:MAX_LINES - 2] + [f"... truncated at {MAX_LINES} lines (D6 cap)"]
    footer = f"---\nlines={len(out)} files={total} caps: depth={MAX_DEPTH} lines<={MAX_LINES}"
    body = "\n".join(out)
    # byte cap: preserve footer, trim body from the end (D6 fix: 8215 > 8192)
    while len((body + "\n" + footer).encode("utf-8")) > MAX_BYTES and len(body.splitlines()) > 10:
        body = "\n".join(body.splitlines()[:-1])
    return body + "\n" + footer + "\n"


def parsed_root(argv: list[str]) -> str:
    """The root argument. argparse is loaded only for an option or for too many arguments."""
    # D6: caps are architectural decisions (depth 3, 200 lines, 8 KB) -- no CLI
    # override; deepening them requires owner approval recorded in AD11 C1-04.
    if len(argv) <= 2 and not any(a.startswith("-") for a in argv):
        return argv[0] if argv else "."
    # stdlib only: this tool is the fallback when state.py or _vaultlib fail, so it imports nothing from the vault
    import argparse
    ap = argparse.ArgumentParser(prog="entry_map", description=__doc__.strip(),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="directory to map (default: current)")
    ap.add_argument("max_depth", nargs="?", help="accepted for compatibility and ignored: the caps are fixed by D6")
    return ap.parse_args(argv).root


def main() -> None:
    """Print the map of the root argument."""
    root = os.path.realpath(parsed_root(sys.argv[1:]))
    text = entry_map(root)
    encoding = sys.stdout.encoding   # None on a text buffer, which takes any name
    if encoding and encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8")   # a cp1252 pipe would stop at an Arabic name
    sys.stdout.write(text)


if __name__ == "__main__":
    main()
