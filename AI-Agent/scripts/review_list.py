# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""review_list.py — the notes a human has not reviewed since their last commit (S10 M26, D15 option b).

A note is listed when its last commit is newer than the date in its `reviewed:` frontmatter key, or when it has no
`reviewed:` date at all. Only notes committed within the last `review_cadence_days` days (default 7) and under one of
the `review_scope` folders (default: 00-Inbox 01-Projects 02-Areas 03-Resources) are considered. Both settings are
read from AI-Agent/owner.md, from lines of the form `- review_cadence_days (question): 7` and
`- review_scope (question): 00-Inbox 01-Projects`; an absent line or an «(ask)» value keeps the default.
The commit dates come from one `git log` pass. Dates compare by day: a note reviewed on the day of its last commit
is not listed. Nothing blocks and no hook calls this tool; it only reports.

Usage: review_list [--write]
  (no flag)  print the list: one line per note, `last-commit<TAB>reviewed<TAB>path`, newest first
  --write    also write 00-Inbox/Review-Queue.md, the review view (its `id` and `created` survive a rewrite)
Exit codes: 0 the list was built (an empty list included); 1 git could not read the history; 2 bad arguments.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

from _vaultlib import VAULT, force_utf8_stdio, load_frontmatter, run_git, standard_parser

OWNER = "AI-Agent/owner.md"
QUEUE = "00-Inbox/Review-Queue.md"
DEFAULT_CADENCE = 7
DEFAULT_SCOPE = ("00-Inbox/", "01-Projects/", "02-Areas/", "03-Resources/")
STAMP = "\x1e"  # marks a commit line in the git log output; a path never contains it


def owner_setting(text: str, key: str) -> str | None:
    """The value of one `- key (question): value` line of owner.md, or None when it is absent or still «(ask)»."""
    m = re.search(r"(?m)^-\s+" + re.escape(key) + r"(?:\s+\([^\n]*?\))?\s*:\s*(.*?)\s*$", text)
    if not m or not m.group(1) or m.group(1) == "(ask)":
        return None
    return m.group(1)


def settings(vault: Path = VAULT) -> tuple[int, tuple[str, ...]]:
    """(cadence in days, scope folders ending in '/') from owner.md; a default where a setting is absent or invalid."""
    owner = vault / OWNER
    text = owner.read_text(encoding="utf-8") if owner.is_file() else ""
    raw_days = (owner_setting(text, "review_cadence_days") or "").strip("`")
    days = int(raw_days) if raw_days.isdigit() and int(raw_days) > 0 else DEFAULT_CADENCE
    raw_scope = owner_setting(text, "review_scope") or ""
    folders = tuple(f.strip("`/") + "/" for f in re.split(r"[\s,]+", raw_scope) if f.strip("`/"))
    return days, folders or DEFAULT_SCOPE


def git_env() -> dict:
    """This process's environment without any GIT_* variable, so a hook's GIT_DIR never redirects the read."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def last_commits(vault: Path, since: datetime.date, scope: tuple[str, ...]) -> dict[str, datetime.date]:
    """{path: local date of its newest commit} for every Markdown path committed since `since` under `scope`.
    One `git log` pass, newest commit first, so the first date seen for a path is its last commit."""
    r = run_git(
        vault,
        "log",
        f"--since={since.isoformat()} 00:00",
        "--name-only",
        f"--format={STAMP}%ct",
        "--",
        *scope,
        env=git_env(),
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"git log exited {r.returncode}")
    out: dict[str, datetime.date] = {}
    day = None
    for line in r.stdout.split("\n"):  # not splitlines(): it breaks lines at the \x1e stamp too
        if line.startswith(STAMP):
            day = datetime.date.fromtimestamp(int(line[1:]))
        elif line.endswith(".md") and line not in out:
            out[line] = day
    return out


def note_meta(text: str) -> dict:
    """The frontmatter mapping of a note, read from its leading `---` block only (no Markdown parse);
    {} when there is none or it does not load (audit reports a broken block itself)."""
    m = re.match(r"---\r?\n(.*?)^---[ \t]*$", text, re.S | re.M)
    return load_frontmatter(m.group(1))[0] if m else {}


def reviewed_on(text: str) -> datetime.date | None:
    """The note's `reviewed:` date, None when the key is absent or not a date."""
    value = note_meta(text).get("reviewed")
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value).strip()) if value is not None else None
    except ValueError:
        return None


def review_list(vault: Path = VAULT, today: datetime.date | None = None) -> tuple[list[tuple], int, tuple[str, ...]]:
    """([(path, last commit date, reviewed date or None)] newest first, cadence, scope)."""
    days, scope = settings(vault)
    since = (today or datetime.date.today()) - datetime.timedelta(days=days)
    rows = []
    for path, committed in last_commits(vault, since, scope).items():
        note = vault / path
        if path == QUEUE or not note.is_file():
            continue
        seen = reviewed_on(note.read_text(encoding="utf-8", errors="replace"))
        if seen is None or committed > seen:
            rows.append((path, committed, seen))
    rows.sort(key=lambda r: (-r[1].toordinal(), r[0]))
    return rows, days, scope


def uuid7() -> str:
    """A version-7 UUID (48-bit Unix milliseconds, then random bits), the id format of the note contract."""
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rnd = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | (0x7 << 76) | ((rnd >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rnd & ((1 << 62) - 1))
    return str(uuid.UUID(int=value))


def queue_note(rows: list[tuple], days: int, scope: tuple[str, ...], old: dict, today: datetime.date) -> str:
    """The text of 00-Inbox/Review-Queue.md; `old` is the current file's frontmatter (keeps its id and created)."""
    created = old.get("created") if type(old.get("created")) is datetime.date else today
    summary = (
        f"Review queue: {len(rows)} notes committed in the last {days} days that are newer than their reviewed date. "
        "Written by review_list.py --write."
    )
    lines = [  # written by hand, in the vault's note style: block list indented two spaces, double-quoted strings
        "---",
        "type: dashboard",
        "privacy: private",
        f"id: {json.dumps(str(old.get('id') or uuid7()))}",
        f"created: {created.isoformat()}",
        "tags:",
        "  - inbox",
        f"summary: {json.dumps(summary)}",
        "---",
        "",
        "# Review queue",
        "",
        f"Notes committed in the last {days} days under {' '.join(scope)} whose last commit is newer than their "
        "`reviewed:` date, or that have none. Put today's date in `reviewed:` on a note you have looked at, and it "
        f"leaves the list on the next run. Built {today.isoformat()} by `review_list.py --write`.",
        "",
    ]
    if not rows:
        return "\n".join([*lines, "Nothing to review.", ""])
    for folder in scope:  # one section per scope folder, in the owner's order
        sub = [r for r in rows if r[0].startswith(folder)]
        if sub:
            lines += [
                f"## {folder.rstrip('/')} ({len(sub)})",
                "",
                "| Note | Last commit | Reviewed |",
                "| :--- | :--- | :--- |",
            ]
            lines += [f"| [[{p[:-3]}]] | {c.isoformat()} | {s.isoformat() if s else 'never'} |" for p, c, s in sub]
            lines.append("")
    return "\n".join(lines)


def write_queue(vault: Path, rows: list[tuple], days: int, scope: tuple[str, ...], today: datetime.date) -> None:
    """Write the review view, keeping the id and created date of the file it replaces."""
    target = vault / QUEUE
    old = note_meta(target.read_text(encoding="utf-8")) if target.is_file() else {}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(queue_note(rows, days, scope, old, today), encoding="utf-8")


def main() -> int:
    """Print the review list; with --write also write the review view."""
    force_utf8_stdio()
    ap = standard_parser(__doc__, "review_list")
    ap.add_argument("--write", action="store_true", help=f"also write {QUEUE}")
    ns = ap.parse_args()
    today = datetime.date.today()
    try:
        rows, days, scope = review_list(VAULT, today)
    except (RuntimeError, OSError) as e:
        print(f"review_list: cannot read the git history: {e}", file=sys.stderr)
        return 1
    print(f"REVIEW-LIST {len(rows)} notes (cadence {days} days; scope {' '.join(scope)})")
    for path, committed, seen in rows:
        print(f"{committed.isoformat()}\t{seen.isoformat() if seen else 'never'}\t{path}")
    if ns.write:
        write_queue(VAULT, rows, days, scope, today)
        print(f"wrote {QUEUE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
