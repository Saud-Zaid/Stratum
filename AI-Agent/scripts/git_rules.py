#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""git_rules.py (SHW-T44): written rules about git that a hook can hold.

  message <file>   commit-msg: exit 3 refuses a message that names an AI tool as co-author (RL-0032)

The message is read as git will keep it: up to the scissors line of `git commit -v`, and without the lines that start
with the repository's comment character. Two forms are refused, at the start of a line only:
  - a `Co-authored-by:` trailer with a tool's address, or with a tool's name followed by a product word or a version
  - a «Generated with» line that names a tool and says nothing after it, with or without the emoji and the link
The address decides. A person who has a tool's name, with an address of their own, passes. So does a sentence about a
model, and a file name in the list that Obsidian Git writes into the message of an automatic save.

Exit code: 0 the message passes, 3 it is refused, 2 bad arguments, 1 any other failure. A hook refuses the commit at 3
only: a broken check must not stop a save.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

REFUSED = 3
SCISSORS = "------------------------ >8 ------------------------"
AUTO = "#;@!$%^&|:"  # the characters git picks from when core.commentChar is «auto»


class Tool(NamedTuple):
    """An AI tool, with the lines it writes into a commit message."""

    addresses: tuple[str, ...]
    name: str  # a pattern: the tool's name with a product word or a version
    links: tuple[str, ...]  # the hosts that a «Generated with» line links to


# A tool enters this list with a source that shows its line. Nothing is added from memory.
TOOLS = (
    # Source: the 383 trailers in the history of the vault that Stratum comes from, counted on 2026-12-23.
    Tool(
        ("noreply@anthropic.com",),
        r"claude[\s-]+(?:(?:sonnet|opus|haiku|fable|code)\b|v?\d+(?:\.\d+)*(?![\w.]))",
        ("claude.com", "claude.ai"),
    ),
)
TRAILER = re.compile(r"co-authored-by\s*:(?P<name>[^<]*)(?:<(?P<address>[^>]*)>?)?", re.IGNORECASE)
GENERATED = re.compile(r"(?:[^\w\s]{1,4}\s*)?generated\s+with\s+(?P<rest>.*)", re.IGNORECASE)
LINK = re.compile(r"\[[^\]]*\]\(\s*https?://(?:www\.)?(?P<host>[^/)\s]+)[^)]*\)", re.IGNORECASE)
VERSION = r"(?:\s+v?\d+(?:\.\d+)*)?"


def comment_marks(root: Path) -> tuple[str, ...]:
    """What a comment line of a message starts with in this repository."""
    for key in ("core.commentString", "core.commentChar"):
        said = subprocess.run(
            ["git", "-c", "core.quotepath=off", "config", "--get", key],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        value = said.stdout.rstrip("\r\n")
        if value:
            return tuple(AUTO) if value == "auto" else (value,)
    return ("#",)


def kept_lines(text: str, marks: tuple[str, ...]) -> list[tuple[int, str]]:
    """(number, line) of each line that git keeps in the commit."""
    kept = []
    for number, line in enumerate(re.split(r"\r\n|\n|\r", text), 1):
        if any(line.rstrip() == f"{mark} {SCISSORS}" for mark in marks):
            break
        if not line.startswith(marks):
            kept.append((number, line))
    return kept


def names_tool(line: str) -> bool:
    """The line credits an AI tool, in one of the two forms."""
    trailer, generated = TRAILER.match(line), GENERATED.match(line)
    if trailer:
        name, address = trailer["name"].strip(), (trailer["address"] or "").strip().lower()
        return any(address in tool.addresses or re.match(tool.name, name, re.IGNORECASE) for tool in TOOLS)
    if generated:
        rest = generated["rest"].strip().removesuffix(".")  # text after the name makes it a sentence or a file name
        link = LINK.fullmatch(rest)
        host = link["host"].lower() if link else ""
        plain = (rf"\[?{tool.name}{VERSION}\]?" for tool in TOOLS)
        return any(host in tool.links for tool in TOOLS) or any(re.fullmatch(p, rest, re.IGNORECASE) for p in plain)
    return False


def run_message(root: Path, file: Path) -> int:
    """Refuse a commit message that credits an AI tool."""
    text = file.read_text(encoding="utf-8", errors="replace").removeprefix("\ufeff")
    bad = [number for number, line in kept_lines(text, comment_marks(root)) if names_tool(line)]
    if not bad:
        return 0
    which = f"line {bad[0]}" if len(bad) == 1 else f"lines {bad[0]} and {len(bad) - 1} more"
    verb, those = ("names", "that line") if len(bad) == 1 else ("name", "those lines")
    print(
        f"stratum: {which} of this message {verb} an AI tool as co-author. Remove {those} and save again; nothing is "
        "lost.\n"
        "The rule is RL-0032 in AI-Agent/rules.md: the commits of this vault carry the names of people only.",
        file=sys.stderr,
    )
    return REFUSED


def main(argv: list[str] | None = None) -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(prog="git_rules", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    steps = ap.add_subparsers(dest="step", required=True)
    message = steps.add_parser("message", help="commit-msg: refuse a message that names an AI tool as co-author")
    message.add_argument("file", type=Path, help="the message file that git gives the hook")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return run_message(Path.cwd(), args.file)
    except OSError as e:
        print(f"git_rules: the message was not read: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
