# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""owner_settings: the one reader of the owner's settings (S19b T-2). Standard library only.

A setting is a line `- key (hint): value` of AI-Agent/owner.md, the file the team shares. A member's personal answers
(name, reply language, humanizer, github user) live in AI-Agent/owner.local.md, which git ignores. A key is looked up
in owner.local.md first and then in owner.md; a vault with no owner.local.md reads every key from owner.md, as before.
A switch line may carry its allowed words instead of a hint, `- key warn|off: off`, and still reads the same.

Every script that needs a setting calls this module; none keeps its own parser of owner.md.
Usage: owner_settings.py [--vault DIR] KEY   print KEY's value (nothing and exit 1 when no file has the key)"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

OWNER = "AI-Agent/owner.md"
LOCAL = "AI-Agent/owner.local.md"
LEAD_NONE = ("", "none", "(ask)")
PERSONAL_KEYS = ("name", "reply language", "humanizer", "github user")  # a member's own, in owner.local.md


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _pattern(key: str) -> re.Pattern:
    return re.compile(rf"^- {re.escape(key)}(?=[ \t(:])(?:[ \t]*\(.*?\))?[^:\n]*:[ \t]*(.*?)[ \t\r]*$", re.M)


def owner_value(root: Path | str, key: str) -> str | None:
    """The whole value of the setting `key` (text after the colon, stripped), from owner.local.md first and then from
    owner.md; None when neither file has the line. An «(ask)» value is returned as it stands. In team mode a personal
    key that owner.local.md lacks reads «(ask)»: owner.md holds the lead's own answer there, not the member's."""
    pat = _pattern(key)
    m = pat.search(_read(Path(root) / LOCAL))
    if m:
        return m.group(1)
    if key in PERSONAL_KEYS and team_mode_on(root):
        return "(ask)"
    m = pat.search(_read(Path(root) / OWNER))
    return m.group(1) if m else None


def owner_word(root: Path | str, key: str, default: str = "") -> str:
    """A switch's first word, lowered and without backticks; `default` when the line is absent or has no value."""
    v = owner_value(root, key)
    words = v.split() if v else []
    return words[0].strip("`").lower() if words else default


def team_mode_on(root: Path | str) -> bool:
    """True when `team mode` says yes; a vault without the line is solo."""
    return owner_word(root, "team mode", "no") == "yes"


def own_file(root: Path | str) -> Path:
    """The file that takes a person's own answer: owner.local.md in team mode, else owner.md."""
    return Path(root) / (LOCAL if team_mode_on(root) else OWNER)


def own_value(root: Path | str, key: str) -> str | None:
    """As owner_value, but from own_file alone: in team mode a line in the shared owner.md is nobody's own answer."""
    m = _pattern(key).search(_read(own_file(root)))
    return m.group(1) if m else None


def team_lead(root: Path | str) -> str:
    """The lead's GitHub user, lowered; '' when there is none."""
    v = (owner_value(root, "team lead") or "").strip("`").strip().lower()
    return "" if v in LEAD_NONE else v


def github_user(root: Path | str) -> str:
    """The member's GitHub user from owner.local.md, lowered; '' when it is missing or still «(ask)»."""
    v = (owner_value(root, "github user") or "").strip("`").strip().lower()
    return "" if v in LEAD_NONE else v


def main(argv: list[str] | None = None) -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(prog="owner_settings", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--vault", default=".", help="the vault root (default: the current folder)")
    ap.add_argument("key")
    a = ap.parse_args(argv)
    v = owner_value(a.vault, a.key)
    if v is None:
        return 1
    print(v)
    return 0


if __name__ == "__main__":
    sys.exit(main())
