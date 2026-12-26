#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""vault_move.py (S13 M27/M34): move a file or folder of a vault and rewrite every link and path that pointed into it.

Promoted from the frozen phase-0 record 01-Projects/Stratum-Harness/phase0/step09/move.py (which stays byte-identical);
its link resolver and path rewriter are folded in. It needs the standard library, and privacy_local.py beside it where
git holds the vault.

Usage: vault_move.py --tree <vault> --dry-run [--runs-closed] [--leave PREFIX]... <old> <new>
       vault_move.py --tree <vault> --lessons-ack <note | "none: reason"> [--commit] [--runs-closed]
                     [--leave PREFIX]... [--no-git] [--table <rel>] [--expires YYYY-MM-DD] <old> <new>

<old> and <new> are paths relative to the tree. The tool
  1. reads every text file of the tree (outside .git, .trash, .venv, node_modules, intent-run folders, the path
     table, and a member's update records .vault-release/ and release_manifest.json, which the next upgrade compares)
     and plans the new text: wikilinks and markdown links that resolved to a moved file are rewritten so they resolve
     to it at its new path (by name when the name still resolves, else by path); every mention of the old path is
     rewritten at path boundaries, so 'AD1' never matches inside 'AD12';
  2. refuses (exit 2) when <old> is missing, <new> exists, or <old> holds or lies in an intent-run folder (a
     contract.json with frozen_files), names a frozen file, or would break a link written in a run's records, unless
     --runs-closed;
  3. --leave PREFIX (repeatable): files under PREFIX are not rewritten (frozen records); their old paths resolve through
     the path table. The report counts what was left;
  4. --dry-run changes nothing and reports the counts, the files left, and the staging check: with --commit only the
     files git tracks are written (`git add -u` stages them, so a tracked file under an ignored folder is staged too);
     an untracked target is listed and left alone, so `git revert` undoes the whole move;
  5. refuses without --lessons-ack: a note of the tree that holds the lessons of what moves, or "none: <reason>";
  6. checks, before the move and before each write, that every file it rewrites still has the sha256 it read; if one
     changed it puts back what it wrote, moves the path back and exits 3;
  7. moves (git mv in a git tree, else a rename), writes the planned files and appends {old, new, moved, expires} to the
     tree's path table (default AI-Agent/config/path-map.json);
  8. with --commit makes two commits, the rename only and then the rewrite (whose message names the lessons). A failure
     after the rename commit rolls that commit back (soft reset, files and path restored), so a move is never half done;
  9. keeps local files (`privacy: local`, or listed with privacy_local.py) on this machine (SHW-T69): the list takes the
     new paths before the move and drops the old ones after it; a listed attachment is never rewritten; a move whose own
     name is local gets no row in the path table. --commit is refused while git still tracks a local file that the move
     touches, or when the lessons note is local. The report's `local` says what was left and which ordinary files now
     hold the new name of a local file.
Prints a JSON report. Exit 0 moved (or dry run), 2 refused, 3 a file changed after it was read.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

TEXT_EXT = {
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".py",
    ".sh",
    ".toml",
    ".txt",
    ".base",
    ".canvas",
    ".cfg",
    ".ini",
    ".js",
    ".ts",
    ".ps1",
    ".csv",
    ".html",
    ".css",
    ".service",
    ".timer",
    ".jsonl",
    ".conf",
    "",
}
NO_REWRITE_DIRS = {".git", ".trash", ".venv", "node_modules", "__pycache__", ".vault-release"}
NO_REWRITE_FILES = {"release_manifest.json"}
SKIP_DIRS = {".git", ".trash"}
PROJECT_MARKER = ".stratum-project"  # S16: _vaultlib.PROJECT_MARKER (this tool is standard library only)
NOTE_SKIP = {".git", ".trash", ".obsidian", ".venv", "node_modules"}
MAX_BYTES = 2_000_000
TABLE = "AI-Agent/config/path-map.json"
EXPIRES = "2027-06-30"
NAME = r"[\w.\-]"
WIKI = r"!?\[\[([^\[\]\n]+?)\]\]"
MDLINK = r"!?\[[^\]\n]*\]\(([^)\n]+)\)"
FENCE = r"(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*$"
INLINE = r"`[^`\n]*`"
ACK_NONE = re.compile(r"^none:\s*\S")
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
# the identity of a move's two commits where git has none for the member
IDENT = ["-c", "user.name=vault_move.py", "-c", "user.email=vault-move@localhost"]


class Refused(Exception):
    """The move is refused; nothing was changed (or every change was rolled back)."""


class ChangedAfterRead(Refused):
    """A file changed between the read and the write; every write was put back."""


# ---------------------------------------------------------------------------------------------- links (Obsidian rules)
def pct_decode(s: str) -> str:
    """Decode %XX escapes (UTF-8) of a markdown link target."""
    return re.sub(
        r"(?:%[0-9A-Fa-f]{2})+", lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"), s
    )


def all_files(root: str, projects: list | None = None) -> list:
    """Every file under root (outside .git and .trash) as a relative posix path. A folder holding the project marker is
    its own git repository (S16): not entered (a move never reads or edits it), its path appended to `projects`."""
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        if PROJECT_MARKER in fns and dp != root:
            dns[:] = []
            if projects is not None:
                projects.append(os.path.relpath(dp, root).replace(os.sep, "/"))
            continue
        rel = os.path.relpath(dp, root).replace(os.sep, "/")
        out.extend(f if rel == "." else f"{rel}/{f}" for f in fns)
    return sorted(out)


class Index:
    """Lookup tables over a list of relative file paths (and the folders that hold them)."""

    def __init__(self, files: list) -> None:
        self.files = set(files)
        self.lower, self.by_name, self.dirs = {}, {}, set()
        for f in files:
            self.lower.setdefault(f.lower(), f)
            self.by_name.setdefault(f.rsplit("/", 1)[-1].lower(), []).append(f)
            parts = f.split("/")
            self.dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
        for v in self.by_name.values():
            v.sort(key=lambda p: (p.count("/"), len(p), p))

    def exists(self, p: str) -> bool:
        """Whether p is a file or a folder of the tree."""
        return p in self.files or p in self.dirs

    def _exact(self, p: str) -> str | None:
        p = posixpath.normpath(p).lstrip("/") if p else p
        if not p or p.startswith(".."):
            return None
        for c in (p, p + ".md"):
            if c in self.files:
                return c
            if c.lower() in self.lower:
                return self.lower[c.lower()]
        return None

    def _by_path(self, here: str, t: str) -> str | None:
        r = self._exact(t) or self._exact(posixpath.join(here, t))
        if r:
            return r
        tl = t.strip("/").lower()
        for cand in (tl, tl + ".md"):
            for f in self.by_name.get(cand.rsplit("/", 1)[-1], []):
                if f.lower().endswith("/" + cand) or f.lower() == cand:
                    return f
        return None

    def wikilink(self, src: str, target: str) -> str | None:
        """The file a wikilink target resolves to from note src, or None (an empty target resolves to src)."""
        t = target.split("|", 1)[0].split("#", 1)[0].strip().rstrip("\\").strip()
        if not t:
            return src
        here = posixpath.dirname(src)
        if "/" in t.strip("/"):
            return self._by_path(here, t)
        name = t.lower()
        cands = self.by_name.get(name, []) + (self.by_name.get(name + ".md", []) if not name.endswith(".md") else [])
        same = [c for c in cands if posixpath.dirname(c) == here]
        return (same or cands or [None])[0]

    def mdlink(self, src: str, target: str) -> str | None:
        """The file or folder a markdown target resolves to from src, None if it does not, '' if not a vault link."""
        t = target.strip()
        t = t[1 : t.index(">")] if t.startswith("<") and ">" in t else t.split(" ", 1)[0]
        if not t or t.startswith("#") or re.search(r"^[A-Za-z][A-Za-z0-9+.-]*:", t):
            return ""
        t = pct_decode(t.split("#", 1)[0].split("?", 1)[0])
        if not t:
            return src
        for c in (posixpath.join(posixpath.dirname(src), t), t):
            c = posixpath.normpath(c)
            if not c.startswith("..") and (c in self.files or c in self.dirs):
                return c
        return None


def strip_code(text: str) -> str:
    """The text with fenced code blocks and inline code blanked (same length, so offsets stay valid)."""

    def blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    return re.sub(INLINE, blank, re.sub(FENCE, blank, text))


def links(text: str) -> list:
    """[(kind, start, end, target)] of every wikilink and markdown link outside code, in text order."""
    clean = strip_code(text)
    out = [("wiki", m.start(1), m.end(1), text[m.start(1) : m.end(1)]) for m in re.finditer(WIKI, clean)]
    out += [("md", m.start(1), m.end(1), text[m.start(1) : m.end(1)]) for m in re.finditer(MDLINK, clean)]
    return sorted(out, key=lambda x: x[1])


def resolve(index: Index, src: str, kind: str, target: str) -> str | None:
    """Resolve one link of either kind."""
    return index.wikilink(src, target) if kind == "wiki" else index.mdlink(src, target)


# ------------------------------------------------------------------------------------------------------- path helpers
def mapper(old: str, new: str) -> Callable[[str], str]:
    """The function that maps a path of the old tree to its path after the move."""

    def m(p: str) -> str:
        if p == old:
            return new
        return new + p[len(old) :] if p.startswith(old + "/") else p

    return m


def under(p: str, top: str) -> bool:
    """Whether p is top or lies inside it."""
    return p == top or p.startswith(top + "/")


def _frozen_values(ff: object, tops: set) -> set:
    vals = list(ff.keys()) + [v for v in ff.values() if isinstance(v, str)] if isinstance(ff, dict) else ff
    out = set()
    for v in vals if isinstance(vals, list) else []:
        if not isinstance(v, str):
            continue
        v = v.replace("\\", "/")
        if v.startswith("/"):
            hit = next((v.index("/" + t + "/") + 1 for t in sorted(tops) if "/" + t + "/" in v), None)
            v = v[hit:] if hit is not None else ""
        if v:
            out.add(v.strip("/"))
    return out


def run_folders(root: Path, files: list) -> tuple:
    """(run folders, frozen files): every folder holding a contract.json with frozen_files, and the paths it freezes."""
    tops = {f.split("/", 1)[0] for f in files if "/" in f}
    runs, frozen = [], set()
    for f in files:
        if not f.endswith("contract.json"):
            continue
        try:
            txt = (Path(root) / f).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "frozen_files" not in txt:
            continue
        runs.append(posixpath.dirname(f))
        try:
            frozen |= _frozen_values(json.loads(txt).get("frozen_files"), tops)
        except (ValueError, AttributeError):
            continue
    return sorted(set(runs)), frozen


def is_text(rel: str) -> bool:
    """Whether the tool reads and may rewrite this file."""
    ext = os.path.splitext(rel.rsplit("/", 1)[-1])[1].lower()
    return ext in TEXT_EXT and rel not in NO_REWRITE_FILES and not (set(rel.split("/")[:-1]) & NO_REWRITE_DIRS)


def _at_boundary(text: str, s: int, e: int, short: bool, dirs: set) -> bool:
    """Whether the match text[s:e] is a whole path mention (not part of a longer name or of another folder's path)."""
    prev, nxt = (text[s - 1] if s else ""), text[e : e + 2]
    if prev and re.match(NAME, prev):
        return False
    if nxt[:1] and (re.match(r"[\w\-]", nxt[:1]) or (nxt[:1] == "." and re.match(r"\w", nxt[1:2] or ""))):
        return False
    if short and nxt[:1] == ".":
        return False
    if prev == "/":
        tok = re.split(r"[\s\"'`(\[<=,]", text[max(0, s - 300) : s - 1])[-1]
        if not tok.startswith(("/", "~", "$", "%")) and tok.strip("/") in dirs:
            return False
    return True


def rewrite_paths(text: str, old: str, new: str, dirs: set) -> tuple:
    """(text, count): every mention of old at path boundaries replaced by new."""
    forms = [(old, new)] + ([(old[:-3], new[:-3])] if old.endswith(".md") and new.endswith(".md") else [])
    count = 0
    for o, n in forms:
        if o not in text:
            continue
        out, last = [], 0
        for mt in re.finditer(re.escape(o), text):
            if not _at_boundary(text, mt.start(), mt.end(), o != old, dirs):
                continue
            out += [text[last : mt.start()], n]
            last = mt.end()
            count += 1
        text = "".join(out) + text[last:]
    return text, count


def sha(b: bytes) -> str:
    """sha256 hex of bytes."""
    return hashlib.sha256(b).hexdigest()


def norm(p: str) -> str:
    """A tree-relative posix path, or Refused."""
    p = posixpath.normpath(p.replace("\\", "/")).strip("/")
    if p in ("", ".") or p.startswith(".."):
        raise Refused(f"not a path inside the tree: {p!r}")
    return p


# ------------------------------------------------------------------------------------------------------------ planning
def _wiki_target(target: str, want: str, src_new: str, idx: Index) -> str:
    cut = min([i for i in (target.find("#"), target.find("|")) if i >= 0] or [len(target)])
    base, rest = target[:cut], target[cut:]
    esc = "\\" if base.endswith("\\") else ""
    name = want.rsplit("/", 1)[-1]
    cands = (
        [name[:-3], want[:-3]]
        if want.endswith(".md") and not base.rstrip("\\").lower().endswith(".md")
        else [name, want]
    )
    return next((c + esc + rest for c in cands if idx.wikilink(src_new, c + rest) == want), "")


def new_target(kind: str, target: str, want: str, src_new: str, idx: Index) -> str:
    """A link target that resolves to want from src_new in the new tree, keeping the heading and alias; '' if none."""
    if kind == "wiki":
        return _wiki_target(target, want, src_new, idx)
    t = target.strip()
    angle = t.startswith("<")
    core = t[1 : t.index(">")] if angle and ">" in t else t.split(" ", 1)[0]
    tail = t[len(core) + (2 if angle else 0) :]
    frag = "#" + core.split("#", 1)[1] if "#" in core else ""
    rel = posixpath.relpath(want, posixpath.dirname(src_new) or ".")
    enc = rel if angle else rel.replace(" ", "%20")
    cand = (f"<{enc}{frag}>" if angle else enc + frag) + tail
    return cand if idx.mdlink(src_new, cand) == want else ""


class Plan:
    """What a move reads and writes."""

    def __init__(self, root: Path, old: str, new: str) -> None:
        self.root, self.old, self.new = root, old, new
        self.reads, self.writes = {}, {}  # old path -> sha256 read / new text
        self.links = self.paths = 0
        self.runs, self.frozen_breaks = [], []
        self.left = {"files": [], "links": 0, "paths": 0}
        self.counts = {}  # old path -> (links, path mentions) planned in it
        self.files: list = []  # every file of the tree before the move
        self.after = Index([])  # the tree after the move
        self.projects = []  # marked project folders (S16): never read or edited, their links to the move counted


def _relink(text: str, f: str, m: Callable[[str], str], idx_old: Index, idx_new: Index) -> tuple:
    """(text, n): the note's links that resolved into the move, rewritten to resolve to the same file afterwards."""
    src_new, reps = m(f), []
    for kind, s, e, target in links(text):
        r = resolve(idx_old, f, kind, target)
        if not r or resolve(idx_new, src_new, kind, target) == m(r):
            continue
        nt = new_target(kind, target, m(r), src_new, idx_new)
        if nt:
            reps.append((s, e, nt))
    for s, e, nt in sorted(reps, reverse=True):
        text = text[:s] + nt + text[e:]
    return text, len(reps)


def _read_text(p: Path) -> tuple:
    """(raw, text) of a text file under the size cap, else (None, None)."""
    try:
        if p.stat().st_size > MAX_BYTES:
            return None, None
        raw = p.read_bytes()
        return raw, raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None


def _check_paths(idx_old: Index, root: Path, old: str, new: str) -> None:
    if not idx_old.exists(old):
        raise Refused(f"{old} does not exist in the tree")
    if (root / new).exists() or idx_old.exists(new):
        raise Refused(f"{new} already exists in the tree")
    if under(new, old):
        raise Refused(f"{new} lies inside {old}")


def _run_breaks(root: Path, f: str, m: Callable[[str], str], idx_old: Index, idx_new: Index) -> list:
    """The links of one frozen run record that the move would break."""
    try:
        text = (root / f).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for kind, _s, _e, target in links(text):
        r = resolve(idx_old, f, kind, target)
        if r and resolve(idx_new, m(f), kind, target) != m(r):
            out.append((f, target))
    return out


def _plan_file(plan: Plan, f: str, m: Callable[[str], str], idx_old: Index, idx_new: Index, leave: tuple) -> None:
    raw, text = _read_text(plan.root / f)
    if text is None:
        return
    new_text, nl = text, 0
    if f.endswith(".md") and not (set(f.split("/")[:-1]) & NOTE_SKIP):
        new_text, nl = _relink(text, f, m, idx_old, idx_new)
    new_text, npaths = rewrite_paths(new_text, plan.old, plan.new, idx_old.dirs)
    if new_text == text:
        return
    if any(under(f, p) for p in leave):
        plan.left["files"].append(f)
        plan.left["links"] += nl
        plan.left["paths"] += npaths
        return
    plan.links += nl
    plan.paths += npaths
    plan.reads[f], plan.writes[f], plan.counts[f] = sha(raw), new_text, (nl, npaths)


def plan_move(root: Path, old: str, new: str, runs_closed: bool = False, table: str = TABLE, leave: tuple = ()) -> Plan:
    """The plan of a move, or Refused."""
    root = Path(root).resolve()
    old, new = norm(old), norm(new)
    leave = tuple(norm(p) for p in leave)
    projects: list = []
    files = all_files(str(root), projects)
    hit = [p for p in projects if under(old, p) or under(new, p) or under(p, old)]
    if hit:  # S16c N3: a project repository is its own git; a move never reaches into it or carries it
        raise Refused(f"{old} -> {new} reaches the project repository {hit[0]} (its own git): move inside it there")
    idx_old = Index(files)
    _check_paths(idx_old, root, old, new)
    runs, frozen = run_folders(root, files)
    touched = [r for r in runs if under(r, old) or under(old, r)]
    frozen_hit = sorted(f for f in frozen if under(f, old))
    if (touched or frozen_hit) and not runs_closed:
        raise Refused(
            f"{old} holds or lies in launched intent runs {touched[:3]} (frozen files {frozen_hit[:3]}); "
            "their contracts are frozen: declare the runs closed with --runs-closed or leave them in place"
        )
    m = mapper(old, new)
    idx_new = Index([m(f) for f in files])
    plan = Plan(root, old, new)
    plan.files, plan.after = files, idx_new
    plan.runs = touched
    plan.projects = projects
    for f in files:
        in_run = any(under(f, r) for r in runs)
        if in_run and f.endswith(".md") and not runs_closed:
            plan.frozen_breaks += _run_breaks(root, f, m, idx_old, idx_new)
        elif is_text(f) and not in_run and f != table:
            _plan_file(plan, f, m, idx_old, idx_new, leave)
    if plan.frozen_breaks:
        raise Refused(
            f"the move would break {len(plan.frozen_breaks)} link(s) written in frozen intent-run records, "
            f"e.g. {plan.frozen_breaks[:2]}; those records are never rewritten: keep the target in place, or "
            "declare the runs closed with --runs-closed (their links then resolve through the path table)"
        )
    return plan


# ----------------------------------------------------------------------------------------------------------------- git
def git(root: Path, *a: str, check: bool = True) -> subprocess.CompletedProcess:
    """git in root, with no GIT_* variable; Refused when it fails and check is set."""
    cmd = ["git", "-c", "core.quotepath=off", "-C", str(root), *a]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=ENV,
            timeout=120,
            check=False,
        )
    except FileNotFoundError as e:
        r = subprocess.CompletedProcess(cmd, 127, "", f"git was not found: {e}")
    if check and r.returncode != 0:
        raise Refused(f"git {' '.join(a[:3])} failed: {r.stderr.strip()[-300:]}")
    return r


def is_repo(root: Path) -> bool:
    """Whether root is the top of a git work tree."""
    r = git(root, "rev-parse", "--show-toplevel", check=False)
    return r.returncode == 0 and Path(r.stdout.strip()).resolve() == Path(root).resolve()


def tracked_set(root: Path) -> set:
    """Every path git tracks in the tree."""
    return set(git(root, "ls-files", "-z").stdout.split("\0")) - {""}


def stage_check(plan: Plan) -> dict:
    """Which planned writes git tracks (staged with `git add -u` at --commit) and which it does not (left alone)."""
    if not is_repo(plan.root):
        return {"git": False, "tracked": 0, "untracked": sorted(plan.writes)}
    tr = tracked_set(plan.root)
    return {
        "git": True,
        "tracked": sum(f in tr for f in plan.writes),
        "untracked": sorted(f for f in plan.writes if f not in tr),
    }


def check_ack(root: Path, ack: str | None) -> str:
    """The lessons acknowledgement: a note of the tree, or 'none: <reason>'; Refused otherwise."""
    a = (ack or "").strip()
    if ACK_NONE.match(a) or (a and not a.startswith("..") and (Path(root) / a).is_file()):
        return a
    raise Refused(
        "--lessons-ack is required: the note that holds the lessons of what moves (a file of the tree), "
        'or "none: <reason>" (D14: a lessons row, or a written none, before every archive move)'
    )


# ---------------------------------------------------------------------------------------- local files (privacy: local)
PRIVACY = "AI-Agent/vault-python AI-Agent/scripts/privacy_local.py"


class Seen:
    """What a move meets of the files that stay on this machine. Without a store no git repository holds the tree."""

    def __init__(self, store: Any = None) -> None:
        self.store = store
        self.listed: dict = {}  # path as on the disk -> path as on the list
        self.private: set = set()  # planned writes whose text must not lie about under another name
        self.left: list = []  # listed attachments that mention the old path; they are not rewritten
        self.told: list = []  # ordinary files that get the new name of a local file
        self.row = True  # the path table gets a row

    def report(self, plan: Plan, m: Callable[[str], str]) -> dict:
        """The report's part about local files; nothing when there is nothing to say."""
        out: dict = {}
        if self.left:
            out["not_rewritten"] = [m(f) for f in self.left]
        told = [m(f) for f in self.told if f in plan.writes]
        if told:
            out["new_name_now_in"] = told
        if not self.row:
            out["no_table_row"] = "what moves is local, so its name is not written into the path table"
        return {"local": out} if out else {}


def _privacy() -> ModuleType:
    try:
        import privacy_local  # noqa: PLC0415 (only where git holds the vault)
    except ImportError as e:
        raise Refused(f"privacy_local.py cannot be loaded, so local files cannot be told apart: {e}") from e
    return privacy_local


def git_top(root: Path) -> str:
    """The top folder of the repository that holds root, '' when none does. Refused when git gives no answer although a
    .git is there: a move without the look at local files could upload one."""
    r = git(root, "rev-parse", "--show-toplevel", check=False)
    if r.returncode == 0:
        return r.stdout.rstrip("\r\n")
    if any(os.path.lexists(p / ".git") for p in (root, *root.parents)):
        raise Refused(
            f"a .git is there, but git gives no answer, so local files cannot be told apart: {r.stderr.strip()[-300:]}"
            "; run `git status` in the vault, mend what it names, then move"
        )
    return ""


def open_list(root: Path) -> Any:
    """The list of local files as privacy_local holds it, or Refused with the file that cannot be read."""
    local, name = _privacy(), "info/exclude"
    try:
        local.listed(root)
        name = "stratum-local/state.json"
        store = local.open_store(root)
    except (local.Refused, OSError, ValueError, TypeError, AttributeError) as e:
        raise Refused(
            f"the list of local files cannot be read, {name} in the git folder: {e}; nothing was moved. "
            f"Run `{PRIVACY} list`, mend that file, then move"
        ) from e
    return store


def says_local(path: str, data: bytes) -> bool:
    """The note's own header says local. A header without that word is not parsed, so an ordinary note needs no YAML."""
    local = _privacy()
    head = local.header_lines(data) if local.is_note(path) else None
    if head is None or "local" not in "\n".join(head[0]).casefold():
        return False
    try:
        return local.read_header(data).state == "local"
    except ImportError as e:
        raise Refused(f"the header of {path} cannot be read ({e}); start the tool with AI-Agent/vault-python") from e


def is_local(plan: Plan, seen: Seen, path: str) -> bool:
    """A file of the tree is on the list, or its header says local."""
    return path in seen.listed or says_local(path, _privacy().on_disk(plan.root, path) or b"")


def _still_tracked(plan: Plan, seen: Seen, tracked: set) -> str:
    """A local file that git tracks and that the move renames or rewrites, or ''. Git's spelling of a name can differ
    from the disk's in case or Unicode form."""
    plain = _privacy().plain
    listed, writes, old = {plain(p) for p in seen.listed}, {plain(f) for f in plan.writes}, plain(plan.old)
    for f in sorted(tracked):
        if (under(plain(f), old) or plain(f) in writes) and (plain(f) in listed or is_local(plan, seen, f)):
            return f
    return ""


def _check_commit(plan: Plan, seen: Seen, tracked: set, ack: str) -> None:
    """--commit makes its two commits without a hook, so nothing local may reach them."""
    f = _still_tracked(plan, seen, tracked)
    if f:
        raise Refused(f"{f} is local (privacy: local) and git still tracks it: save the vault first, then move")
    note = Path(os.path.normpath(plan.root / ack))
    if ack and not ACK_NONE.match(ack) and note.is_file() and note.is_relative_to(plan.root):
        rel = _privacy().as_on_disk(plan.root, note.relative_to(plan.root).as_posix())
        if is_local(plan, seen, rel):
            raise Refused(
                f"--lessons-ack names {rel}, which is local, and --commit writes that name into a commit message: "
                'name another note, or give "none: <reason>"'
            )


def _gets_name(plan: Plan, f: str, names: set) -> bool:
    """The planned text of f holds one of these new names, as a path or as a link, and its text of today does not."""
    before = (_privacy().on_disk(plan.root, f) or b"").decode("utf-8", "replace")
    after, src = plan.writes[f], mapper(plan.old, plan.new)(f)
    if any(after.count(form) > before.count(form) for n in names for form in {n, n.removesuffix(".md")}):
        return True
    known = {target for _k, _s, _e, target in links(before)}
    return any(t not in known and resolve(plan.after, src, kind, t) in names for kind, _s, _e, t in links(after))


def look(plan: Plan, commit: bool = False, ack: str = "") -> Seen:
    """The local files among what moves and what is rewritten. Refused, before anything changes, when the move would
    bring one of them into a commit. A listed attachment leaves the plan: it is known by its content alone."""
    top = git_top(plan.root)
    if not top:
        return Seen()
    local, seen, m = _privacy(), Seen(open_list(plan.root)), mapper(plan.old, plan.new)
    inner = os.path.relpath(plan.root, Path(top).resolve()).replace(os.sep, "/")
    for p in seen.store.paths:
        seen.listed[local.as_on_disk(plan.root, p.removeprefix(f"{inner}/"))] = p
    moved = {f for f in plan.files if under(f, plan.old) and is_local(plan, seen, f)}
    seen.left = sorted(f for f in plan.writes if f in seen.listed and not local.is_note(f))
    if inner != "." and (moved or seen.left):
        raise Refused(
            f"{sorted(moved | set(seen.left))[0]} is local, and the list of local files does not work in a vault "
            "inside a bigger repository: give the vault a repository of its own, then move"
        )
    tracked = tracked_set(plan.root)
    if commit:
        _check_commit(plan, seen, tracked, ack)
    old, own = local.plain(plan.old), {local.plain(f) for f in moved}
    held = any(under(local.plain(f), old) and local.plain(f) not in own for f in tracked)
    seen.row = not moved or (held and plan.old not in moved)
    _drop_untracked(plan, seen.left)
    seen.private = {f for f, text in plan.writes.items() if f in seen.listed or says_local(f, text.encode("utf-8"))}
    names = {m(f) for f in moved} | (set() if seen.row else {plan.new})
    seen.told = sorted(f for f in plan.writes if names and f not in seen.private and _gets_name(plan, f, names))
    return seen


class Follow:
    """The list goes with the files: `begin` adds the new paths before the move, `end` drops the old ones after it, so a
    stop between the two leaves a file listed. `undo` takes back what `begin` changed and nothing else. What belongs to
    a path is known to `Store.rename` alone. A file that `unset` made ordinary takes that word along. A save or a
    session start may run in between: it finds no file at a path and drops it, so `end` and `undo` go by the entries
    that `begin` saw and wrote."""

    def __init__(self, plan: Plan, seen: Seen) -> None:
        m = mapper(plan.old, plan.new)
        self.root, self.old, self.map, self.has_list = plan.root, plan.old, m, seen.store is not None
        self.freed: list = []
        self.unused: list = []
        self.moves = [(p, m(disk)) for disk, p in seen.listed.items() if under(disk, plan.old)]
        self.before: dict = {}
        self.after: dict = {}

    def begin(self) -> None:
        """List the new paths beside the old ones. An attachment's content of today is taken along."""
        if not self.has_list:  # no git repository holds this tree
            return
        local, store = _privacy(), open_list(self.root)
        freed = store.state["freed"]
        self.freed = [(path, self.map(path)) for path in freed if under(path, self.old)]
        if not self.moves and not self.freed:
            return
        self.before = self._entries(store)
        exclude = store.common / "info" / "exclude"
        there = local.beside_lines(local.raw_text(exclude)) if exclude.exists() else []
        self.unused = [x for _was, now in self.moves for x in local.leftover_lines(now) if x not in there]
        try:
            for was, now in self.moves:
                if was in store.attachments():
                    local.refresh_id(store, was)
                store.rename(was, now, keep_old=True)
            freed.update({now: copy.deepcopy(freed[was]) for was, now in self.freed})  # the commit's hook asks for it
            self.after = self._entries(store)
            store.save()
        except (local.Refused, OSError) as e:
            self.undo()
            raise Refused(f"the list of local files could not be written: {e}; nothing was moved") from e

    def end(self) -> str:
        """Drop the old paths; what to say when that fails. A linked working tree shares the list with the main one,
        where the files may still be at their old paths, so there they stay."""
        if not self.moves:
            return ""
        try:
            store = open_list(self.root)
            self._put_back(store, self.after, {now for _was, now in self.moves if now not in store.paths})
            if store.main_tree:
                for was, now in self.moves:
                    store.rename(was, now)
            store.save()
        except (Refused, OSError) as e:
            return f"the old paths are still on the list: {e}"
        return ""

    def undo(self) -> None:
        """The entries of the moved paths as they were, whatever ran in between; what others added stays. When the files
        could not go back, both paths stay listed."""
        if not self.after or not os.path.lexists(self.root / self.old):
            return
        store = open_list(self.root)
        now = {"paths": store.paths, **store.state}
        for key, after in self.after.items():
            _take_back(self.before[key], after, now[key])
        self._put_back(store, self.before, {path for pair in self.moves for path in pair})
        store.save(self.unused)

    @staticmethod
    def _put_back(store: Any, then: dict, paths: set) -> None:
        """These paths get exactly what they had `then`, in every part of the list and the state."""
        now = {"paths": store.paths, **store.state}
        for key, held in then.items():
            if isinstance(held, dict):
                for path in paths:
                    now[key].pop(path, None)
                now[key].update({p: held[p] for p in paths if p in held})
            elif isinstance(held, list):
                now[key][:] = [p for p in now[key] if p not in paths] + [p for p in held if p in paths]

    @staticmethod
    def _entries(store: Any) -> dict:
        return copy.deepcopy({"paths": store.paths, **store.state})


def _take_back(before: Any, after: Any, now: Any) -> None:
    """Undo in `now` the change from before to after, in a list of paths or in a table by path."""
    if isinstance(now, dict):
        for path in [p for p in {**before, **after} if before.get(p) != after.get(p)]:
            now.pop(path, None)
            if path in before:
                now[path] = before[path]
    elif isinstance(now, list):
        now[:] = [p for p in now if p in before or p not in after] + [p for p in before if p not in after]


# ----------------------------------------------------------------------------------------------------------- applying
def _drop_untracked(plan: Plan, untracked: list) -> None:
    for f in untracked:
        plan.writes.pop(f, None)
        plan.reads.pop(f, None)
        nl, npaths = plan.counts.pop(f, (0, 0))
        plan.links -= nl
        plan.paths -= npaths


def _move_path(root: Path, a: str, b: str, by_git: bool) -> None:
    (root / b).parent.mkdir(parents=True, exist_ok=True)
    if by_git:
        git(root, "mv", "--", a, b)
    else:
        os.rename(root / a, root / b)


def _beside(target: Path, git_dir: Path | None) -> Path:
    """Where the new text waits before it takes the file's place. For a local file that is the git folder: beside it, a
    killed run would leave the copy to the next save. On another disk it cannot be swapped in from there, so it lies
    beside the file under a note's ending, and the save reads its header."""
    if git_dir is None:
        return target.with_name(target.name + ".move-tmp")
    if git_dir.stat().st_dev == target.parent.stat().st_dev:
        return git_dir / f"{sha(os.fsencode(target))[:16]}.move-tmp"
    return target.with_name(target.stem + ".move-tmp" + target.suffix)


def _write_all(
    plan: Plan, seen: Seen, m: Callable[[str], str], before_write: Callable[[str], None] | None, written: list
) -> None:
    """Write the planned files; each one done is added to written as (target, bytes before)."""
    for f, text in plan.writes.items():
        target = plan.root / m(f)
        if before_write:
            before_write(m(f))
        cur = target.read_bytes()
        if sha(cur) != plan.reads[f]:
            raise ChangedAfterRead(f"{m(f)} changed after it was read; the move was undone and nothing was written")
        tmp = _beside(target, seen.store.git_dir if f in seen.private else None)
        try:
            tmp.write_bytes(text.encode("utf-8"))
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        written.append((target, cur))


class Row(NamedTuple):
    """Whether the path table got a row, and its bytes before (None when there was no table)."""

    added: bool = False
    before: bytes | None = None


def _append_table(root: Path, table: str, old: str, new: str, expires: str) -> Row:
    """Append the move to the path table. A table that cannot be written is put back."""
    tp = root / table
    row = Row(True, tp.read_bytes() if tp.is_file() else None)
    tab = json.loads(row.before.decode("utf-8")) if row.before is not None else {"version": 1, "entries": []}
    tab.setdefault("entries", []).append(
        {"old": old, "new": new, "moved": dt.date.today().isoformat(), "expires": expires}
    )
    tp.parent.mkdir(parents=True, exist_ok=True)
    try:
        tp.write_text(json.dumps(tab, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except OSError:
        _table_back(tp, row)
        raise
    return row


def _table_back(tp: Path, row: Row) -> None:
    if row.added and row.before is None:
        tp.unlink(missing_ok=True)
    elif row.added:
        tp.write_bytes(row.before)


def _restore(plan: Plan, written: list, table: str, row: Row) -> None:
    for target, cur in reversed(written):
        target.write_bytes(cur)
    _table_back(plan.root / table, row)


def _rollback(plan: Plan, pre: str, written: list, table: str, row: Row) -> None:
    """Undo a move whose rename commit landed: files and table restored, branch reset (soft), path renamed back."""
    _restore(plan, written, table, row)
    git(plan.root, "reset", "-q", "--soft", pre)
    os.rename(plan.root / plan.new, plan.root / plan.old)
    git(plan.root, "reset", "-q", "--", plan.old, plan.new, table, *[str(t.relative_to(plan.root)) for t, _ in written])


def _identity(root: Path) -> list:
    """The options that name who moves: IDENT, and in a team's vault none where git has the member's own name and
    address for the author and for the committer. Without `useConfigOnly` git would guess an address from EMAIL or the
    computer's name."""
    from owner_settings import team_mode_on  # noqa: PLC0415 (privacy_local.py, loaded by now, needs it too)

    if not team_mode_on(root):
        return IDENT
    ask = ("-c", "user.useConfigOnly=true", "var")
    known = [git(root, *ask, f"GIT_{who}_IDENT", check=False).returncode == 0 for who in ("AUTHOR", "COMMITTER")]
    return [] if all(known) else IDENT


def _commit_two(plan: Plan, written: list, table: str, row: Row, ack: str) -> list:
    root, old, new = plan.root, plan.old, plan.new
    pre = git(root, "rev-parse", "HEAD").stdout.strip()
    ident = _identity(root)
    git(root, *ident, "commit", "-q", "--no-verify", "-m", f"move (rename only): {old} -> {new}")
    try:
        paths = [str(t.relative_to(root)) for t, _ in written]
        if paths:
            git(root, "add", "-u", "--", *paths)
        if row.added:
            git(root, "add", "-f", "--", table)
        git(
            root,
            *ident,
            "commit",
            "-q",
            "--no-verify",
            "-m",
            f"rewrite links and paths after {old} -> {new}",
            "-m",
            f"lessons: {ack}",
        )
    except Refused as e:
        _rollback(plan, pre, written, table, row)
        raise Refused(f"{e}; the rename commit was rolled back, nothing is left half done") from e
    return [git(root, "rev-parse", "HEAD~1").stdout.strip(), git(root, "rev-parse", "HEAD").stdout.strip()]


def _precheck(plan: Plan, commit: bool, by_git: bool) -> None:
    for f, h in plan.reads.items():
        if sha((plan.root / f).read_bytes()) != h:
            raise ChangedAfterRead(f"{f} changed after it was read; nothing was moved or written")
    if not commit:
        return
    if not by_git:
        raise Refused("--commit needs a git repository in which the old path is tracked")
    if git(plan.root, "diff", "--cached", "--quiet", check=False).returncode != 0:
        raise Refused("the git index already holds staged changes; commit or unstage them first")


def _carry_out(
    plan: Plan,
    seen: Seen,
    follow: Follow,
    by_git: bool,
    before_write: Callable[[str], None] | None,
    table: str,
    expires: str,
) -> tuple:
    """Move and write; (what was written, the table's row). A failure puts the texts, the path and the list back."""
    root, old, new, written, moved = plan.root, plan.old, plan.new, [], False
    follow.begin()
    try:
        _move_path(root, old, new, by_git)
        moved = True
        _write_all(plan, seen, mapper(old, new), before_write, written)
        return written, _append_table(root, table, old, new, expires) if seen.row else Row()
    except BaseException as e:
        try:
            for target, cur in reversed(written):
                target.write_bytes(cur)
            if moved:
                _move_path(root, new, old, by_git)
        except (OSError, Refused) as again:
            raise Refused(f"the move failed ({e}) and could not be undone ({again}): look at {old} and {new}") from e
        finally:
            follow.undo()
        if isinstance(e, (OSError, ValueError)):
            raise Refused(f"the move was undone, a file could not be read or written: {e}") from e
        raise


def apply(
    plan: Plan,
    ack: str,
    before_write: Callable[[str], None] | None = None,
    commit: bool = False,
    use_git: bool = True,
    table: str = TABLE,
    expires: str = EXPIRES,
) -> dict:
    """Carry out a plan; the JSON report."""
    root, old, new, m = plan.root, plan.old, plan.new, mapper(plan.old, plan.new)
    seen = look(plan, commit, ack)
    by_git = use_git and is_repo(root) and bool(git(root, "ls-files", "--", old).stdout.strip())
    stage = stage_check(plan) if by_git else {"git": False, "tracked": 0, "untracked": []}
    if commit:
        _drop_untracked(plan, stage["untracked"])
    _precheck(plan, commit, by_git)
    follow = Follow(plan, seen)
    written, row = _carry_out(plan, seen, follow, by_git, before_write, table, expires)
    try:
        commits = _commit_two(plan, written, table, row, ack) if commit else []
    except BaseException:
        follow.undo()
        raise
    late = follow.end()
    return {
        "moved": {"old": old, "new": new},
        "by_git_mv": by_git,
        "files_rewritten": len(written),
        "links_rewritten": plan.links,
        "path_mentions_rewritten": plan.paths,
        "runs_declared_closed": plan.runs,
        "left": {"files": len(plan.left["files"]), "links": plan.left["links"], "paths": plan.left["paths"]},
        "untracked_not_written": stage["untracked"] if commit else [],
        "lessons": ack,
        "table": table,
        "commits": commits,
        "written": [str(t.relative_to(root)) for t, _ in written],
        **seen.report(plan, m),
        **({"warning": late} if late else {}),
    }


def dry_report(plan: Plan, commit: bool = False, ack: str = "") -> dict:
    """The dry-run report: counts, the files to rewrite, what is left, local files, and the staging check. What the move
    would refuse because of a local file is refused here too."""
    seen = look(plan, commit, ack)
    return {
        "dry_run": True,
        "files_to_rewrite": sorted(plan.writes),
        "files": len(plan.writes),
        "links": plan.links,
        "paths": plan.paths,
        "left": {"files": plan.left["files"], "links": plan.left["links"], "paths": plan.left["paths"]},
        "stage": stage_check(plan),
        **seen.report(plan, str),
    }


def parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(
        description=__doc__.strip().split("\n", 1)[0],
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--tree", required=True)
    ap.add_argument("--runs-closed", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--table", default=TABLE)
    ap.add_argument("--expires", default=EXPIRES)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--leave", action="append", default=[], metavar="PREFIX")
    ap.add_argument("--lessons-ack", metavar='NOTE|"none: reason"')
    ap.add_argument("old")
    ap.add_argument("new")
    return ap


def main(argv: list | None = None) -> int:
    """Entry point: 0 moved or dry run, 2 refused, 3 changed after read."""
    for stream in (sys.stdout, sys.stderr):  # Windows may give a code page that has no Arabic: the move, then a crash
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = parser().parse_args(argv)
    try:
        ack = None if a.dry_run else check_ack(Path(a.tree), a.lessons_ack)
        plan = plan_move(Path(a.tree), a.old, a.new, a.runs_closed, a.table, tuple(a.leave))
        if a.dry_run:
            rep = dry_report(plan, a.commit, (a.lessons_ack or "").strip())
        else:
            rep = apply(plan, ack, commit=a.commit, use_git=not a.no_git, table=a.table, expires=a.expires)
    except ChangedAfterRead as e:
        print(json.dumps({"refused": "changed after read", "why": str(e)}, ensure_ascii=False))
        return 3
    except Refused as e:
        print(json.dumps({"refused": str(e)}, ensure_ascii=False))
        return 2
    rep.update(projects_not_edited(plan))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


def projects_not_edited(plan: Plan) -> dict:
    """S16: one warning line per marked project whose notes link into the move (warn-only; the move still runs)."""
    if not plan.projects:
        return {}
    import vault_graph  # noqa: PLC0415 (only when a project folder is present)

    counts = {p: vault_graph.project_links(plan.root, p, plan.old) for p in plan.projects}
    lines = [f"{n} link(s) in project {p} not edited (its own repository)" for p, n in sorted(counts.items()) if n]
    return {"projects_not_edited": lines} if lines else {}


if __name__ == "__main__":
    sys.exit(main())
