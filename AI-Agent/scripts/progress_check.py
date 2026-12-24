#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""progress_check.py (S10 M38, RL-0011): a warning when a commit changes a project and logs no progress there.

The pre-commit pipes `git -c core.quotePath=false diff --cached -U0 --no-color -- 01-Projects/` into it; the tool
itself runs no git. Every project folder 01-Projects/<p>/ with a staged change needs one added dated line
(«- YYYY-MM-DD …», the format of AI-Agent/templates/progress-log-line.md) that sits under a progress-log heading of its
note in the working tree (the locale's log headings, or «Progress log»). The projects without one are named in one
warning line. Warn-only: the exit code is always 0, so it never blocks a commit.
AI-Agent/owner.md switches it: `progress_check` warn (the default when the line is absent) or off.

Usage: git -c core.quotePath=false diff --cached -U0 --no-color -- 01-Projects/ | progress_check.py [--root DIR]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import VAULT, force_utf8_stdio, locale_value
from owner_settings import owner_word

HEADINGS = tuple(locale_value("LOG_HEADINGS", ())) + ("progress log",)
DATED = re.compile(r"^\s*[-*] \d{4}-\d{2}-\d{2}\b")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def setting(root: Path) -> str:
    """warn | off, from owner.md; warn when the file or the line is absent."""
    return "off" if owner_word(root, "progress_check", "warn") == "off" else "warn"


def _path(line: str) -> str | None:
    p = line[4:].rstrip("\n").rstrip("\t")  # git ends a path holding a space with a tab
    if p == "/dev/null":
        return None
    p = p.strip('"')
    return p[2:] if p[:2] in ("a/", "b/") else p


def added_lines(diff: str) -> dict:
    """{staged path: [added line texts]} from a unified diff; a deleted file maps to no lines. The ---/+++ lines are
    read only in a file header (between `diff --git` and the first `@@`), so a body line «++ x» is never a path."""
    out, cur, head = {}, None, False
    for ln in diff.splitlines():
        if ln.startswith(("diff --git ", "@@")):
            head = ln.startswith("diff")
        elif head and ln.startswith("--- "):
            cur = _path(ln)
        elif head and ln.startswith("+++ "):
            cur = _path(ln) or cur
            if cur:
                out.setdefault(cur, [])
        elif not head and ln.startswith("+") and cur:
            out[cur].append(ln[1:])
    return out


def project(path: str) -> str | None:
    """The project folder name of a path under 01-Projects/<p>/, else None."""
    parts = path.split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "01-Projects" else None


def log_sections(text: str) -> list:
    """The lines under every progress-log heading, up to the next heading of the same or a higher level."""
    out, level = [], 0
    for ln in text.splitlines():
        m = HEADING.match(ln)
        if m and (not level or len(m.group(1)) <= level):
            level = len(m.group(1)) if any(h in m.group(2).lower() for h in HEADINGS) else 0
            continue
        if level:
            out.append(ln)
    return out


def logged(root: Path, path: str, lines: list) -> bool:
    """True when an added dated line of path sits under a progress-log heading of its working-tree file."""
    dated = {ln.strip() for ln in lines if DATED.match(ln)}
    if not dated:
        return False
    try:
        text = (root / path).read_text(encoding="utf-8")
    except OSError:
        return False
    return any(ln.strip() in dated for ln in log_sections(text))


def unlogged(root: Path, diff: str) -> list:
    """Projects with a staged change and no new dated line under a progress-log heading, sorted."""
    changed, ok = set(), set()
    for path, lines in added_lines(diff).items():
        p = project(path)
        if p is None:
            continue
        changed.add(p)
        if p not in ok and logged(root, path, lines):
            ok.add(p)
    return sorted(changed - ok)


def main(argv: list | None = None) -> int:
    """Entry point; always 0 (warn-only)."""
    force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    root = Path(argv[1]) if argv[:1] == ["--root"] and len(argv) > 1 else VAULT
    if setting(root) == "off":
        return 0
    if hasattr(sys.stdin, "reconfigure"):  # git writes the diff as UTF-8, and Windows reads a pipe as cp1252
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    missing = unlogged(root, sys.stdin.read())
    if missing:
        print(
            f"[progress-check] warning (RL-0011): {len(missing)} project(s) changed with no new dated line under "
            f"their progress-log heading: {', '.join(missing)}. Switch: AI-Agent/owner.md progress_check (warn|off)."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
