# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""The JSON envelope of track 2 decision 4 around one run of a vault tool (frozen command line, cli_version 1).

An envelope is one JSON object with the five keys of decision 4 (schema_version, generated_at, source_fingerprint,
data, warnings) plus tool, cli_version, exit_code and data_format. A tool with a JSON mode gives its own JSON as data,
data_format "<tool>/1"; any other tool gives its stdout lines as data["lines"], data_format "lines/1". Every stderr
line is a warning. schema_version follows SemVer: a new optional key raises the minor number, a removed or changed
key the major number.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

SCHEMA_VERSION = "1.0"
CLI_VERSION = 1
LINES_FORMAT = "lines/1"
SKIP = {".git", ".obsidian", ".trash", "node_modules", ".venv"}


def _git(vault: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # a hook's GIT_DIR/GIT_INDEX_FILE: not ours
    return subprocess.run(
        ["git", "-C", str(vault), "-c", "core.quotepath=off", *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _dirty_hash(vault: Path, status: str) -> str:
    """Hash of `git status -z` plus the size and modification time of each listed path, so a second edit of a file
    that is already modified changes the fingerprint too. Empty for a clean tree."""
    if not status:
        return ""
    h = hashlib.sha256(status.encode("utf-8"))
    for entry in status.split("\0"):
        rel = entry[3:] if len(entry) > 3 and entry[2] == " " else entry  # a rename's second token is a bare path
        try:
            st = (vault / rel).stat()
        except OSError:
            continue
        h.update(f"{rel}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]


def tree_fingerprint(vault: Path) -> dict:
    """A hash of every note's path, size and modification time: the fingerprint of a vault without git."""
    h = hashlib.sha256()
    count = 0
    for root, dirs, files in os.walk(vault):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(files):
            if name.endswith(".md"):
                p = Path(root, name)
                st = p.stat()
                h.update(f"{p.relative_to(vault).as_posix()}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
                count += 1
    return {"kind": "tree", "notes": count, "sha256": h.hexdigest()[:16]}


def source_fingerprint(vault: Path) -> dict:
    """Git HEAD and a hash of the uncommitted changes, or, in a vault without git, tree_fingerprint."""
    head = _git(vault, "rev-parse", "HEAD")
    if head.returncode != 0:
        return tree_fingerprint(vault)
    status = _git(vault, "status", "--porcelain=v1", "-z", "--", ".")
    return {"kind": "git", "head": head.stdout.strip(), "dirty": _dirty_hash(vault, status.stdout)}


def _run(script: Path, vault: Path, argv: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ, VAULT=str(vault), PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


def _parse(text: str) -> object:
    """The JSON object or list that opens `text` (a summary line may follow it), else the one on its last non-empty
    line (a report may come first), else None."""
    s = text.strip()
    for candidate in (s, (s.splitlines() or [""])[-1]):
        try:
            value, _ = json.JSONDecoder().raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, (dict, list)):
            return value
    return None


def _data(
    tool: str, json_mode: str | None, args: list[str], run: Callable[[list[str]], subprocess.CompletedProcess]
) -> tuple:
    """(completed run, data, data_format). json_mode "--json" adds the flag (unless given) and reads stdout; "file"
    gives the tool `--json <temporary file>` and reads that file, unless the caller named a file. Output that is not
    JSON gives the stdout lines."""
    text = ""
    if json_mode == "file" and "--json" not in args:
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "out.json"
            r = run([*args, "--json", str(out)])
            text = out.read_text(encoding="utf-8") if out.is_file() else ""
    elif json_mode not in (None, "file"):
        r = run(args if json_mode in args else [*args, json_mode])
        text = r.stdout
    else:
        r = run(args)
    value = _parse(text) if text.strip() else None
    if value is None:
        return r, {"lines": r.stdout.splitlines()}, LINES_FORMAT
    return r, value, f"{tool}/1"


def wrap(script: Path, vault: Path, tool: str, args: list[str], json_mode: str | None) -> tuple[int, dict]:
    """Run `script` over `vault` with `args` in the tool's JSON mode, if it has one: (exit code, envelope)."""
    r, data, fmt = _data(tool, json_mode, args, lambda argv: _run(script, vault, argv))
    return r.returncode, {
        "schema_version": SCHEMA_VERSION,
        "tool": tool,
        "cli_version": CLI_VERSION,
        "generated_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "source_fingerprint": source_fingerprint(vault),
        "exit_code": r.returncode,
        "data_format": fmt,
        "data": data,
        "warnings": r.stderr.splitlines(),
    }
