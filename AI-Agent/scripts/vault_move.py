#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""vault_move.py (S13 M27/M34): move a file or folder of a vault and rewrite every link and path that pointed into it.

Promoted from the frozen phase-0 record 01-Projects/Stratum-Harness/phase0/step09/move.py (which stays byte-identical);
its link resolver and path rewriter are folded in, so this tool is one file and needs the standard library only.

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
     after the rename commit rolls that commit back (soft reset, files and path restored), so a move is never half done.
Prints a JSON report. Exit 0 moved (or dry run), 2 refused, 3 a file changed after it was read.
"""

from __future__ import annotations

import argparse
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
    r = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        timeout=120,
        check=False,
    )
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


def _write_all(plan: Plan, m: Callable[[str], str], before_write: Callable[[str], None] | None) -> list:
    """Write the planned files; [(target, bytes before)]. ChangedAfterRead puts back what it wrote."""
    written = []
    try:
        for f, text in plan.writes.items():
            target = plan.root / m(f)
            if before_write:
                before_write(m(f))
            cur = target.read_bytes()
            if sha(cur) != plan.reads[f]:
                raise ChangedAfterRead(f"{m(f)} changed after it was read; the move was undone and nothing was written")
            tmp = target.with_name(target.name + ".move-tmp")
            tmp.write_bytes(text.encode("utf-8"))
            os.replace(tmp, target)
            written.append((target, cur))
    except ChangedAfterRead:
        for target, cur in reversed(written):
            target.write_bytes(cur)
        raise
    return written


def _append_table(root: Path, table: str, old: str, new: str, expires: str) -> bytes | None:
    """Append the move to the path table; the table's bytes before (None when it did not exist)."""
    tp = root / table
    prev = tp.read_bytes() if tp.is_file() else None
    tab = json.loads(prev.decode("utf-8")) if prev is not None else {"version": 1, "entries": []}
    tab.setdefault("entries", []).append(
        {"old": old, "new": new, "moved": dt.date.today().isoformat(), "expires": expires}
    )
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps(tab, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return prev


def _restore(plan: Plan, written: list, table: str, prev_table: bytes | None) -> None:
    for target, cur in reversed(written):
        target.write_bytes(cur)
    tp = plan.root / table
    if prev_table is None:
        tp.unlink(missing_ok=True)
    else:
        tp.write_bytes(prev_table)


def _rollback(plan: Plan, pre: str, written: list, table: str, prev_table: bytes | None) -> None:
    """Undo a move whose rename commit landed: files and table restored, branch reset (soft), path renamed back."""
    _restore(plan, written, table, prev_table)
    git(plan.root, "reset", "-q", "--soft", pre)
    os.rename(plan.root / plan.new, plan.root / plan.old)
    git(plan.root, "reset", "-q", "--", plan.old, plan.new, table, *[str(t.relative_to(plan.root)) for t, _ in written])


def _commit_two(plan: Plan, written: list, table: str, prev_table: bytes | None, ack: str) -> list:
    root, old, new = plan.root, plan.old, plan.new
    pre = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, *IDENT, "commit", "-q", "--no-verify", "-m", f"move (rename only): {old} -> {new}")
    try:
        paths = [str(t.relative_to(root)) for t, _ in written]
        if paths:
            git(root, "add", "-u", "--", *paths)
        git(root, "add", "-f", "--", table)
        git(
            root,
            *IDENT,
            "commit",
            "-q",
            "--no-verify",
            "-m",
            f"rewrite links and paths after {old} -> {new}",
            "-m",
            f"lessons: {ack}",
        )
    except Refused as e:
        _rollback(plan, pre, written, table, prev_table)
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
    root, old, new = plan.root, plan.old, plan.new
    by_git = use_git and is_repo(root) and bool(git(root, "ls-files", "--", old).stdout.strip())
    stage = stage_check(plan) if by_git else {"git": False, "tracked": 0, "untracked": []}
    if commit:
        _drop_untracked(plan, stage["untracked"])
    _precheck(plan, commit, by_git)
    _move_path(root, old, new, by_git)
    try:
        written = _write_all(plan, mapper(old, new), None if before_write is None else before_write)
        prev_table = _append_table(root, table, old, new, expires)
    except ChangedAfterRead:
        _move_path(root, new, old, by_git)
        raise
    commits = _commit_two(plan, written, table, prev_table, ack) if commit else []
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
    }


def dry_report(plan: Plan) -> dict:
    """The dry-run report: counts, the files to rewrite, what is left, and the staging check."""
    return {
        "dry_run": True,
        "files_to_rewrite": sorted(plan.writes),
        "files": len(plan.writes),
        "links": plan.links,
        "paths": plan.paths,
        "left": {"files": plan.left["files"], "links": plan.left["links"], "paths": plan.left["paths"]},
        "stage": stage_check(plan),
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
    a = parser().parse_args(argv)
    try:
        ack = None if a.dry_run else check_ack(Path(a.tree), a.lessons_ack)
        plan = plan_move(Path(a.tree), a.old, a.new, a.runs_closed, a.table, tuple(a.leave))
        if a.dry_run:
            rep = dry_report(plan)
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
