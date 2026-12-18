#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""readme_check.py (S14 step R): the README checks a release build runs; no network, standard library only.

README.md must have: its one-line description on line 3, under 120 characters and equal to CITATION.cff `abstract`;
the sections in SECTIONS, in that order; relative links, images and `#anchors` that resolve; alt text on every image
and an <img> fallback in every <picture>; a language on every code block, and every repository path a shell block
names present; at most 12 KB; badges that point to this repository or into it. External links are never fetched here.
A relative path resolves against the README's folder, then each --also folder (the vault root, when the README is the
release overlay's).

Usage: python AI-Agent/scripts/readme_check.py [--root DIR] [--also DIR ...] [--warn]
Exit: 0 clean, 1 findings (always 0 with --warn, the commit-hook form), 2 bad arguments.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SECTIONS = (
    "Why Stratum",
    "What you will see",
    "Quickstart",
    "What is inside",
    "Plugins",
    "Using it with an agent",
    "Getting help",
    "Contributing and security",
    "Maintainer",
    "License",
)
MAX_BYTES = 12 * 1024
MAX_ONE_LINER = 120
REPO = "github.com/Saud-Zaid/Stratum"
MD_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)\)")
HTML_REF = re.compile(r'\b(?:src|srcset|href)="([^"]+)"')
REPO_PATH = re.compile(r"(?<![\w/.-])(?:\./)?((?:AI-Agent|\.githooks)/[\w./-]*\w|setup\.(?:sh|ps1|cmd))")
SHELLS = {"sh", "bash", "powershell", "ps1", "pwsh", "cmd"}


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces as hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def resolve(ref: str, dirs: list[Path]) -> bool:
    """Whether a relative path exists under one of `dirs` (an anchor or query after it is ignored)."""
    rel = ref.split("#", 1)[0].split("?", 1)[0]
    return any((d / rel).exists() for d in dirs)


def one_liner(lines: list[str], dirs: list[Path]) -> list[str]:
    """Line 3 is the description: one line, short, the same sentence as CITATION.cff's abstract."""
    line = lines[2].strip() if len(lines) > 2 else ""
    out = (
        []
        if line and len(line) < MAX_ONE_LINER
        else [f"one-liner: line 3 must hold the description, under {MAX_ONE_LINER} characters"]
    )
    cff = next((d / "CITATION.cff" for d in dirs if (d / "CITATION.cff").is_file()), None)
    m = re.search(r'(?m)^abstract:\s*"(.*)"\s*$', cff.read_text(encoding="utf-8")) if cff else None
    if not m or m.group(1) != line:
        out.append("one-liner: CITATION.cff abstract must equal line 3 of the README")
    return out


def section_order(text: str) -> list[str]:
    """The required ## sections, all present and in order."""
    found = [h.strip() for h in re.findall(r"(?m)^## (.+)$", text)]
    missing = [s for s in SECTIONS if s not in found]
    order = [s for s in found if s in SECTIONS]
    out = [f"section missing: ## {s}" for s in missing]
    if not missing and order != list(SECTIONS):
        out.append(f"sections out of order: {order}")
    return out


def links(text: str, dirs: list[Path]) -> list[str]:
    """Every relative link and image resolves; every #anchor names a heading of this README."""
    anchors = {slug(h) for h in re.findall(r"(?m)^#+ (.+)$", text)}
    refs = [m.group(3) for m in MD_LINK.finditer(text)] + HTML_REF.findall(text)
    out = []
    for ref in refs:
        if ref.startswith(("http://", "https://", "mailto:")):
            continue
        if ref.startswith("#"):
            ok = ref[1:] in anchors
        else:
            ok = resolve(ref, dirs)
        if not ok:
            out.append(f"link does not resolve: {ref}")
    return out


def images(text: str) -> list[str]:
    """Alt text on every image; an <img> fallback inside every <picture>."""
    out = [f"image without alt text: {m.group(3)}" for m in MD_LINK.finditer(text) if m.group(1) and not m.group(2)]
    out += [
        f"<img> without alt text: {t[:60]}"
        for t in re.findall(r"<img\b[^>]*>", text)
        if not re.search(r'\balt="[^"]+"', t)
    ]
    out += [
        "<picture> without an <img> fallback"
        for p in re.findall(r"(?s)<picture>.*?</picture>", text)
        if "<img" not in p
    ]
    return out


def fences(lines: list[str], dirs: list[Path]) -> list[str]:
    """Every code block names its language; every repository path in a shell block exists."""
    out, lang, start = [], None, 0
    for n, line in enumerate(lines, 1):
        m = re.match(r"\s*```(\S*)\s*$", line)
        if m and lang is None:
            lang, start = m.group(1), n
            if not lang:
                out.append(f"code block at line {n} names no language")
        elif m:
            lang = None
        elif lang in SHELLS:
            out += [f"line {n}: {p} does not exist" for p in REPO_PATH.findall(line) if not resolve(p, dirs)]
    if lang is not None:
        out.append(f"code block at line {start} is never closed")
    return out


def badges(text: str) -> list[str]:
    """A badge (a linked image at the top) points to this repository or to a file in it."""
    out = []
    for img, href in re.findall(r"\[!\[[^\]]*\]\(([^)\s]+)\)\]\(([^)\s]+)\)", text):
        if not (REPO in img or REPO in href or not href.startswith(("http://", "https://"))):
            out.append(f"badge does not point to this repository: {href}")
    return out


def check(root: Path, also: list[Path] | None = None) -> list[str]:
    """Every finding for root/README.md; [] when it passes."""
    readme = root / "README.md"
    if not readme.is_file():
        return ["README.md is missing"]
    dirs = [root, *(also or [])]
    raw = readme.read_bytes()
    text = raw.decode("utf-8")
    lines = text.splitlines()
    out = [] if len(raw) <= MAX_BYTES else [f"README.md is {len(raw)} bytes, over the {MAX_BYTES} B limit"]
    out += one_liner(lines, dirs) + section_order(text) + links(text, dirs) + images(text) + fences(lines, dirs)
    return out + badges(text)


def main(argv: list[str] | None = None) -> int:
    """Print one line per finding and a summary line."""
    ap = argparse.ArgumentParser(description="The README checks a release build runs.")
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="the folder that holds README.md (default: .)")
    ap.add_argument("--also", type=Path, action="append", default=[], help="another folder relative links may name")
    ap.add_argument("--warn", action="store_true", help="print the findings but exit 0 (the commit-hook form)")
    args = ap.parse_args(argv)
    found = check(args.root, args.also)
    for f in found:
        print(f"[readme-check] {'warn' if args.warn else 'FAIL'} {f}")
    print(f"README-CHECK {'clean' if not found else f'{len(found)} finding(s)'}")
    return 1 if found and not args.warn else 0


if __name__ == "__main__":
    sys.exit(main())
