# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""One lock for files that two programs may write at once: flock on Linux and macOS, msvcrt on Windows.

The decision ledger and the logs use it. A program that writes one line calls `write_line`, which locks the file itself.
A program that reads a file and writes it back holds `locked` on a lock file beside it, and calls `append_line` inside.
A run log, where a lost line harms nobody, goes through `write_run_line`.
A lock is taken once: a second opening of the same file by the same program would wait for itself. Nobody deletes a lock
file, because a program may be waiting on it.
"""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: exclusive locks with msvcrt there
    fcntl = None
    import msvcrt

# The one byte that a Windows lock takes, close to 2 GB. Windows keeps every other program from reading locked bytes, so
# it lies far behind the text of any file here; a byte past the end may be locked, and the file does not grow.
_WINDOWS_LOCK_BYTE = 2**31 - 2
_PAUSE = 0.01
_WINDOWS_LOCK_LIMIT = 60.0  # seconds, for a caller that names no limit; a write holds the lock for far less
_HELD = (errno.EACCES, errno.EAGAIN)  # what the two systems answer when another program holds the lock
RUN_LOG_LIMIT = 2.0  # seconds; a run log must not hold up a session's start or a commit, so it gives up the line
_given_up: set[str] = set()  # the run logs for which this program has waited in vain: it does not wait for them again


def _guarded(path: Path) -> str:
    """The file that a lock file stands for: a message that names the lock file would invite people to delete it."""
    return str(path).removesuffix(".lock")


def _try_lock(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)  # msvcrt locks from the current position
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


def _take(fd: int, path: Path, limit: float | None) -> None:
    """Waits for the lock. msvcrt's own LK_LOCK gives up after ten tries, and flock waits without an end, so this tries
    again until the limit. Only a lock that another program holds is waited out: any other error is raised at once.
    Without a limit flock waits as long as it takes, and Windows a minute: state.py, the first command of a session,
    must get an error that it can show."""
    if fcntl is not None and limit is None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return
    seconds = _WINDOWS_LOCK_LIMIT if limit is None else limit
    until = time.monotonic() + seconds
    while True:
        try:
            _try_lock(fd)
            return
        except OSError as e:
            if e.errno not in _HELD:
                raise
            if time.monotonic() >= until:
                raise TimeoutError(
                    f"{_guarded(path)} is still locked after {seconds:g} s, and nothing was written: "
                    "close the other program that uses this vault and try again. If there is none, the drive or the "
                    "network folder of the vault may not be able to lock files."
                ) from e
        time.sleep(_PAUSE)


@contextmanager
def exclusive(
    fd: int, path: Path, limit: float | None = None, no_lock: Callable[[str], object] | None = None
) -> Iterator[None]:
    """The exclusive lock of an open file. Closing the file releases a flock. Windows may release a lock late after a
    close, so there it is given back first.
    `no_lock` is for a caller that would sooner write without a lock than not at all, on a drive that cannot lock: it
    gets one line that says so, and the work goes on. A lock that stays held is an error for every caller."""
    taken = True
    try:
        _take(fd, path, limit)
    except TimeoutError:
        raise
    except OSError as e:
        if no_lock is None:
            raise
        taken = False
        no_lock(f"{_guarded(path)} cannot be locked ({e.strerror or e}), so it is written without a lock")
    try:
        yield
    finally:
        if taken and fcntl is None:
            os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def locked(path: Path, limit: float | None = None, no_lock: Callable[[str], object] | None = None) -> Iterator[None]:
    """The exclusive lock of `path`, which is made when it is missing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        with exclusive(fd, path, limit, no_lock):
            yield
    finally:
        os.close(fd)


def _bytes_at(fd: int, offset: int, count: int) -> bytes:
    """Windows has no os.pread; an O_APPEND write still goes to the end after a seek."""
    if hasattr(os, "pread"):
        return os.pread(fd, count, offset)
    os.lseek(fd, offset, os.SEEK_SET)
    return os.read(fd, count)


def _open_to_append(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _append(fd: int, line: str, fsync: bool) -> None:
    data = line.encode("utf-8")
    size = os.fstat(fd).st_size
    if size and _bytes_at(fd, size - 1, 1) != b"\n":  # a file edited by hand without its last newline
        data = (b"\r\n" if b"\r\n" in _bytes_at(fd, 0, 65536) else b"\n") + data
    _write_all(fd, data)
    if fsync:
        os.fsync(fd)


def append_line(path: Path, line: str, *, fsync: bool = True) -> None:
    """Appends one whole line for a caller that already holds the lock which guards `path`."""
    fd = _open_to_append(path)
    try:
        _append(fd, line, fsync)
    finally:
        os.close(fd)


def write_line(
    path: Path,
    line: str,
    *,
    fsync: bool = True,
    limit: float | None = None,
    no_lock: Callable[[str], object] | None = None,
) -> None:
    """Appends one whole line under the exclusive lock, so parallel writers neither mix nor overwrite their lines.
    O_APPEND alone is not enough: on Windows it moves to the end first and writes after that, in two steps."""
    fd = _open_to_append(path)
    try:
        with exclusive(fd, path, limit, no_lock):
            _append(fd, line, fsync)
    finally:
        os.close(fd)


def read_open(fd: int) -> bytes:
    """The whole file through the opening that holds its lock."""
    parts, at = [], 0
    while part := _bytes_at(fd, at, 1 << 20):
        parts.append(part)
        at += len(part)
    return b"".join(parts)


def rewrite_open(fd: int, data: bytes) -> None:
    """Puts `data` in the place of the whole file, through the opening for appending that holds its lock."""
    os.ftruncate(fd, 0)
    _write_all(fd, data)


def write_run_line(path: Path, line: str | Callable[[int], str]) -> bool:
    """One line for a run log, without fsync. True when it was written, False when another program held the lock for the
    whole limit; after that this program does not wait for this log again. `line` may be a function that makes the line
    from the locked opening: what it reads there, or cuts, no other program changes in between. On a drive that cannot
    lock the line is written without a lock, as it was before there was one."""
    key = str(path)
    fd = _open_to_append(path)
    try:
        with exclusive(fd, path, 0 if key in _given_up else RUN_LOG_LIMIT, no_lock=lambda _: None):
            _append(fd, line if isinstance(line, str) else line(fd), fsync=False)
    except TimeoutError:
        _given_up.add(key)
        return False
    finally:
        os.close(fd)
    return True
