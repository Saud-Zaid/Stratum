#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""git_memo.py (SSR-T01): git is asked a question once in a run of the commit hooks.

`run` is called as `subprocess.run` is. Until `start` is called, which only hook_run.py does, it is `subprocess.run`.
After that it keeps the answers of commands that only read the repository, and gives one again only while the index
that the call reads is the same file: same time, size and number. Any other git command runs and empties the memory.
Only exit 0 and 1 are kept. It is a library: there is nothing to run here.
Standard library only.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

KEPT_CODES = (0, 1)
PLAIN_LS_FILES = {"-s", "--stage", "-z", "-c", "--cached", "--full-name", "-u", "--unmerged"}  # none reads the disk
TAKEN = {"cwd", "env", "input", "capture_output", "check", "text", "encoding", "errors"}
VALUED = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}  # options before the command that take a value
_memory: dict = {"on": False, "answers": {}, "stamps": {}, "indexes": {}}


def start() -> None:
    """Keep answers from now on, beginning with none."""
    _memory.update(on=True, answers={}, stamps={}, indexes={})


def split(command: list[str]) -> tuple[list[str], str, list[str]]:
    """(the values of -C, the git command, its arguments)."""
    folders, at = [], 1
    while at < len(command) and command[at].startswith("-"):
        if command[at] == "-C" and at + 1 < len(command):
            folders.append(command[at + 1])
        at += 2 if command[at] in VALUED else 1
    return folders, command[at] if at < len(command) else "", command[at + 1 :]


def only_reads(name: str, args: list[str]) -> bool:
    """The command changes nothing, and its answer follows from the index, the objects and the configuration."""
    if name in ("rev-parse", "cat-file"):
        return True
    if name == "config":
        return "--get" in args
    if name in ("diff", "grep"):
        return "--cached" in args
    if name == "ls-files":
        options = args[: args.index("--")] if "--" in args else args
        return all(a in PLAIN_LS_FILES for a in options if a.startswith("-"))
    return False


def folder_of(command: list[str], kwargs: dict) -> Path:
    """The folder that the command works in."""
    folder = Path(kwargs.get("cwd") or os.getcwd())
    for one in split(command)[0]:
        folder = folder / one
    return folder


def git_variables(kwargs: dict) -> tuple:
    """Every GIT_* variable that the call gets."""
    env = kwargs.get("env")
    env = os.environ if env is None else env
    return tuple(sorted((k, v) for k, v in env.items() if k.startswith("GIT_")))


def key(command: list[str], kwargs: dict) -> tuple:
    """What makes two calls the same question."""
    form = tuple(kwargs.get(name) for name in ("input", "check", "text", "encoding", "errors"))
    return (tuple(command), str(kwargs.get("cwd") or os.getcwd()), git_variables(kwargs), form)


def index_of(command: list[str], kwargs: dict) -> Path | None:
    """The index that the call reads; None when git does not say."""
    folder = folder_of(command, kwargs)
    env = kwargs.get("env")
    named = (os.environ if env is None else env).get("GIT_INDEX_FILE")
    if named:
        return folder / named
    asked = (str(folder), git_variables(kwargs))
    if asked not in _memory["indexes"]:
        question = ["git", "-C", str(folder), "rev-parse", "--git-path", "index"]
        done = subprocess.run(question, capture_output=True, env=env, check=False)
        if done.returncode:
            return None
        _memory["indexes"][asked] = folder / os.fsdecode(done.stdout.rstrip(b"\r\n"))
    return _memory["indexes"][asked]


def stamp(file: Path) -> tuple | None:
    """What changes when the index is written; None when it cannot be read."""
    try:
        found = os.stat(file)
    except OSError:
        return None
    return (found.st_mtime_ns, found.st_size, found.st_ino)


def forget() -> None:
    """Drop every answer."""
    _memory["answers"].clear()


def unchanged_index(command: list[str], kwargs: dict) -> bool:
    """The index of the call can be read; every answer is dropped when it is not the one seen before."""
    index = index_of(command, kwargs)
    seen = None if index is None else stamp(index)
    if seen is None:
        return False
    if _memory["stamps"].get(index) != seen:
        forget()
        _memory["stamps"][index] = seen
    return True


def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:  # noqa: ANN401
    """`subprocess.run`, which after `start` answers a repeated question of git from memory."""
    check = kwargs.pop("check", False)
    if not _memory["on"] or not command or command[0] != "git":
        return subprocess.run(command, check=check, **kwargs)
    _, name, args = split(command)
    if not only_reads(name, args):
        try:
            return subprocess.run(command, check=check, **kwargs)
        finally:
            forget()
    asked = {**kwargs, "check": check}
    if not kwargs.get("capture_output") or set(kwargs) - TAKEN or not unchanged_index(command, asked):
        return subprocess.run(command, check=check, **kwargs)
    question = key(command, asked)
    held = _memory["answers"].get(question)
    if held is not None:
        return subprocess.CompletedProcess(command, *held)
    done = subprocess.run(command, check=check, **kwargs)
    if done.returncode in KEPT_CODES:
        _memory["answers"][question] = (done.returncode, done.stdout, done.stderr)
    return done
