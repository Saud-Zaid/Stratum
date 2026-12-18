#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""large_attachments.py (S13 M27): a warning when a commit adds an attachment over 5 MB.

Warn-only: the exit code is always 0, so it never blocks a commit, and it judges only the files a commit adds. An
attachment is a file under an Attachments/ folder, or a file whose extension is a document, image, audio, video or
archive type (pdf, png, jpg, mp4, zip, docx and the like); notes, code and data stores are not attachments. The size is
the staged blob's (the index), so what is checked is what the commit holds. Git keeps every version of a file for good,
so each warning ends «git keeps every version; keep it outside the vault or link to it if you can; the commit goes on».
AI-Agent/owner.md switches it: a line `- large_attachments: off` silences it; `warn`, or no line at all, keeps it on.

Usage: git -c core.quotePath=false diff --cached --name-only --diff-filter=A --no-renames \\
           | large_attachments.py --staged [--root DIR]          the pre-commit form: warning lines, exit 0
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import VAULT, force_utf8_stdio

LIMIT = 5 * 1024 * 1024
EXT = {
    ".pdf",
    ".epub",
    ".djvu",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".odt",
    ".odp",
    ".ods",
    ".key",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".heic",
    ".svg",
    ".psd",
    ".ico",
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".flac",
    ".aac",
    ".mp4",
    ".mov",
    ".webm",
    ".mkv",
    ".avi",
    ".m4v",
    ".zip",
    ".7z",
    ".rar",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".xz",
    ".iso",
    ".dmg",
}
SWITCH = re.compile(r"^- large_attachments\b[^:\n]*:\s*(\S+)", re.M)
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
WHY = "git keeps every version; keep it outside the vault or link to it if you can; the commit goes on"


def setting(root: Path) -> str:
    """warn | off, from owner.md; warn when the file or the line is absent."""
    try:
        m = SWITCH.search((root / "AI-Agent" / "owner.md").read_text(encoding="utf-8"))
    except OSError:
        return "warn"
    return "off" if m and m.group(1).strip("`").lower() == "off" else "warn"


def is_attachment(path: str) -> bool:
    """Whether a path is an attachment (by folder or by extension)."""
    return "Attachments" in path.split("/")[:-1] or os.path.splitext(path)[1].lower() in EXT


def staged_sizes(root: Path, paths: list) -> dict:
    """{path: size} of the staged blobs (git cat-file --batch-check on :path); a path git cannot read is left out."""
    if not paths:
        return {}
    r = subprocess.run(
        ["git", "-c", "core.quotepath=off", "-C", str(root), "cat-file", "--batch-check=%(objectsize)"],
        input="".join(f":{p}\n" for p in paths),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        check=False,
    )
    out = {}
    for p, ln in zip(paths, r.stdout.splitlines()):
        if ln.strip().isdigit():
            out[p] = int(ln)
    return out


def lines(root: Path, added: list) -> list:
    """One warning line per added attachment over the limit, sorted."""
    cands = sorted({p for p in added if p and is_attachment(p)})
    sizes = staged_sizes(root, cands)
    return [
        f"[large-attachments] warn: {p}: {sizes[p]:,} bytes, over 5 MB ({LIMIT:,}); {WHY}"
        for p in cands
        if sizes.get(p, 0) > LIMIT
    ]


def main(argv: list | None = None) -> int:
    """Entry point; the --staged form always exits 0 (warn-only)."""
    force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] != "--staged":
        print(f"large_attachments: unknown option {argv[0]!r} (see --help)", file=sys.stderr)
        return 2
    root = Path(argv[argv.index("--root") + 1]) if "--root" in argv[:-1] else VAULT
    try:
        if setting(root) == "off":
            return 0
        for ln in lines(root, sys.stdin.read().splitlines()):
            print(ln)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print(f"[large-attachments] skipped: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
