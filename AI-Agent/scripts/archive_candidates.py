#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""archive_candidates.py (S13 M27): which project folders are ready for the archive. Read-only: it never moves a file.

A project is a folder directly under 01-Projects/. Its project note is <P>/<P>.md, else <P>/project.md, else
<P>/README.md. The note's `status:` maps to five values (the status map below):
  active      active, planned, proposed, draft, locked (and their spellings in the vault's own language)
  on-hold     on-hold, onhold, someday, pending-saud
  done        done, complete, closed
  stopped     killed, stopped
  superseded  superseded, deprecated
Trigger (D1, status alone): done, stopped or superseded -> candidate; no project note or no status -> reported;
a status outside the map -> reported; anything else -> not. The last commit date and the idle days are printed for
reading only: bulk move and rewrite commits touch every folder, so idle time is not a trigger yet.
Lessons first (D14): for each candidate the files of 03-Resources/Lessons-Log/ and AI-Agent/traps/ that name the folder.
This is a name proxy: a project may hold lessons under another name, so «none yet» asks for a lessons row or a written
none before the move (vault_move.py --lessons-ack), not a count of missing lessons.

Single files: every 01-Projects/*.md except README.md gets the same verdict as a folder (--files).
Stale list: the active project notes of 01-Projects/ that state.py marks stale (--stale). The rule is state.py's, read
from the log dates alone. Staleness is information, not a trigger: it never changes a verdict.

Usage: archive_candidates.py [--root DIR] [--json] [--today YYYY-MM-DD] [--files] [--stale]
Prints one line per candidate and per reported project, then a summary line (or one JSON object with --json).
--files adds the file-candidate and file-reported lines and a FILES line; --stale adds the stale lines and a STALE line
last. --json always carries the files, files_summary, stale and stale_days keys.
Exit 0 (a report), 2 bad usage.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state
from _vaultlib import VAULT, force_utf8_stdio, is_project_dir, locale_value, standard_parser

STATUS = {
    **{k: "active" for k in ("active", "planned", "proposed", "draft", "locked")},
    **{k: "on-hold" for k in ("on-hold", "onhold", "someday", "pending-saud")},
    **{k: "done" for k in ("done", "complete", "closed")},
    **{k: "stopped" for k in ("killed", "stopped")},
    **{k: "superseded" for k in ("superseded", "deprecated")},
    **locale_value("STATUS_MAP", {}),
}
TRIGGER = {"done", "stopped", "superseded"}
LESSONS = ("03-Resources/Lessons-Log", "AI-Agent/traps")
PROJECT_VERDICT = "project repository: not archived by the vault"
FM = re.compile(r"\A---\n(.*?)\n---", re.S)
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def status_of(path: Path) -> str | None:
    """The raw `status:` value of a note's frontmatter, or None."""
    try:
        m = FM.match(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    s = re.search(r"^status:\s*(.*?)\s*$", m.group(1), re.M) if m else None
    v = s.group(1).strip("\"' ") if s else ""
    return v or None


def last_commit(root: Path, rel: str) -> dt.date | None:
    """The date of the last commit that touched rel, or None (not a git tree, or never committed)."""
    r = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(root), "log", "-1", "--format=%ad", "--date=short", "--", rel],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        check=False,
    )
    out = r.stdout.strip() if r.returncode == 0 else ""
    return dt.date.fromisoformat(out) if out else None


def lesson_files(root: Path, name: str) -> list:
    """The lessons and trap files that name the project folder (bounded: AD1 never matches inside AD12)."""
    pat = re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])")
    hits = []
    for top in LESSONS:
        for p in sorted((root / top).rglob("*.md")) if (root / top).is_dir() else []:
            try:
                if pat.search(p.read_text(encoding="utf-8")):
                    hits.append(p.relative_to(root).as_posix())
            except (OSError, UnicodeDecodeError):
                continue
    return hits


def verdict(note: str | None, raw: str | None, mapped: str | None) -> str:
    """candidate, not, or reported with the reason."""
    if note is None:
        return "reported: no project note"
    if raw is None:
        return "reported: no status"
    if mapped is None:
        return f"reported: unmapped status {raw}"
    return "candidate" if mapped in TRIGGER else "not"


def project_row(root: Path, name: str, today: dt.date) -> dict:
    """One project folder's row (a marked project repository gets PROJECT_VERDICT and is not read, S16)."""
    p = root / "01-Projects" / name
    if is_project_dir(p):
        keys = ("note", "status", "mapped", "last_commit", "idle_days")
        return {"project": name, **dict.fromkeys(keys), "verdict": PROJECT_VERDICT}
    note = next((c for c in (f"{name}.md", "project.md", "README.md") if (p / c).is_file()), None)
    return note_row(root, name, note, f"01-Projects/{name}", today)


def note_row(root: Path, name: str, note: str | None, rel: str, today: dt.date) -> dict:
    """The row of one project: `rel` is its folder or its single file, `note` the project note's file name."""
    path = root / rel
    raw = status_of(path / note if path.is_dir() else path) if note else None
    mapped = STATUS.get(raw.lower(), STATUS.get(raw)) if raw else None
    last = last_commit(root, rel)
    row = {
        "project": name,
        "note": note,
        "status": raw,
        "mapped": mapped,
        "last_commit": str(last) if last else None,
        "idle_days": (today - last).days if last else None,
        "verdict": verdict(note, raw, mapped),
    }
    if row["verdict"] == "candidate":
        row["lessons"] = lesson_files(root, name)
    return row


def file_rows(root: Path, today: dt.date) -> list:
    """One row per single-file project note: 01-Projects/*.md except README.md."""
    paths = sorted(p for p in (root / "01-Projects").glob("*.md") if p.name != "README.md" and not p.is_dir())
    return [note_row(root, p.stem, p.name, f"01-Projects/{p.name}", today) for p in paths]


def stale_list(root: Path, today: dt.date) -> list:
    """The active project notes of 01-Projects/ that state.py marks stale on `today`, sorted by note."""
    out = []
    for p, _, log in state.active_streams(root):
        note = p.relative_to(root).as_posix()
        last, stale = state.stale_state(log, today)
        if stale and note.startswith("01-Projects/"):
            out.append(
                {
                    "note": note,
                    "kind": "file" if p.parent == root / "01-Projects" else "folder",
                    "last_log": str(last) if last else None,
                    "log_idle_days": (today - last).days if last else None,
                }
            )
    return sorted(out, key=lambda r: r["note"])


def counts(rows: list) -> dict:
    """How many rows per verdict kind (candidate, not, reported, ...)."""
    out = {}
    for r in rows:
        k = r["verdict"].split(":")[0]
        out[k] = out.get(k, 0) + 1
    return out


def report(root: Path, today: dt.date) -> dict:
    """The whole report."""
    base = root / "01-Projects"
    names = sorted(n for n in os.listdir(base) if (base / n).is_dir()) if base.is_dir() else []
    rows = [project_row(root, n, today) for n in names]
    return {
        "root": str(root),
        "today": str(today),
        "projects": len(rows),
        "summary": counts(rows),
        "rows": rows,
        "unmapped_values": sorted({r["status"] for r in rows if r["status"] and r["mapped"] is None}),
    }


def row_lines(rows: list, prefix: str = "") -> list:
    """The candidate and reported lines of the rows, each line's first field led by `prefix`."""
    out = []
    for r in rows:
        if r["verdict"] == "candidate":
            les = f"lessons: {len(r['lessons'])} file(s)" if r["lessons"] else "lessons: none yet"
            out.append(
                f"{prefix}candidate\t{r['project']}\tstatus {r['status']} ({r['mapped']})"
                f"\tlast commit {r['last_commit']}\t{les}"
            )
        elif r["verdict"].startswith("reported"):
            out.append(f"{prefix}reported\t{r['project']}\t{r['verdict'].split(': ', 1)[1]}")
    return out


def file_lines(rep: dict) -> list:
    """The --files block: the single-file candidates and reports, then the FILES line."""
    s = rep["files_summary"]
    return row_lines(rep["files"], "file-") + [
        f"FILES notes={len(rep['files'])} candidate={s.get('candidate', 0)} reported={s.get('reported', 0)} "
        f"not={s.get('not', 0)}"
    ]


def stale_lines(rep: dict, root: Path) -> list:
    """The --stale block: one line per stale note (its project's last commit), then the STALE line."""
    out = []
    for r in rep["stale"]:
        project = r["note"] if r["kind"] == "file" else r["note"].rsplit("/", 1)[0]
        out.append(
            f"stale\t{r['note']}\tlast log {r['last_log'] or 'none'}\tlast commit {last_commit(root, project)}"
        )
    files = sum(1 for r in rep["stale"] if r["kind"] == "file")
    out.append(
        f"STALE notes={len(rep['stale'])} files={files} folders={len(rep['stale']) - files} "
        f"stale_days={rep['stale_days']} (log dates alone, the state.py rule; information, not an archive trigger)"
    )
    return out


def text_lines(rep: dict) -> list:
    """The plain report: candidates and reported projects, then the summary."""
    out = row_lines(rep["rows"])
    s = rep["summary"]
    out.append(
        f"SUMMARY projects={rep['projects']} candidate={s.get('candidate', 0)} reported={s.get('reported', 0)} "
        f"not={s.get('not', 0)} (status alone; nothing was moved)"
    )
    return out


def main(argv: list | None = None) -> int:
    """Entry point."""
    force_utf8_stdio()
    ap = standard_parser(__doc__, "archive_candidates.py")
    ap.add_argument("--root", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--today", default=None)
    ap.add_argument("--files", action="store_true", help="also list the single-file projects")
    ap.add_argument("--stale", action="store_true", help="also list the stale active project notes")
    a = ap.parse_args(argv)
    try:
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    except ValueError:
        print(f"archive_candidates: bad --today {a.today!r} (YYYY-MM-DD)", file=sys.stderr)
        return 2
    root = Path(a.root).resolve() if a.root else VAULT
    rep = report(root, today)
    if a.files or a.json:   # without a flag, no file is opened that was not opened before
        rep["files"] = file_rows(root, today)
        rep["files_summary"] = counts(rep["files"])
    if a.stale or a.json:
        rep["stale_days"] = state.STALE_DAYS
        rep["stale"] = stale_list(root, today)
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    out = text_lines(rep) + (file_lines(rep) if a.files else []) + (stale_lines(rep, root) if a.stale else [])
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
