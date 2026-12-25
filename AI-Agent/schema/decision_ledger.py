# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""decision_ledger.py — the billed decision ledger + the session injection log (AD06 B3, conditions 7 and 11 CF2).

One v1.0.0 unit serves insertion and checking together (the norm_v1 pattern — condition 4):
- The ledger is a folder of append-only JSONL files, AI-Agent/state/ledger/<writer>.jsonl, one per writer
  (S19a, T-1, ledger row 10790): team members merge it in git with no conflict. legacy.jsonl holds the rows of
  the old SQLite ledger with their old ids, and release.jsonl the release seed rows; both are frozen.
- AI-Agent/state/decision-ledger.sqlite3 is a local cache rebuilt from the files (ensure_built), outside git.
  It keeps the opening entry static_childhood (condition 11: it appears in the ledger, the injection log and g06).
- A JSONL session injection log in AI-Agent/state/injection-log.jsonl wired to the g06 check in pre-commit (condition 7).
- enforce_injection(): enforcement at the consumption point — a threshold in tokens, not bytes (condition 9), with the cap on
  the total loaded in the session (condition 17). The frozen simulation: tests/fixtures/injection_fixture.py.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: _exclusive locks with msvcrt there
    fcntl = None
    import msvcrt

LEDGER_VERSION = "1.0.0"
VAULT = Path(__file__).resolve().parents[2]
LEDGER_PATH = VAULT / "AI-Agent" / "state" / "decision-ledger.sqlite3"
INJECTION_LOG = VAULT / "AI-Agent" / "state" / "injection-log.jsonl"
STATIC_CHILDHOOD_KIND = "static_childhood"
DEFAULT_CAP = 1300
SCHEMA_USER_VERSION = 1  # PRAGMA user_version: 0 = created before versioning, 1 = current (U-50)
LINE_VERSION = 1  # the "v" field of a ledger line
LEGACY_FILE = "legacy.jsonl"  # the old SQLite rows, written once by the migration, never appended to
LEGACY_WRITER = "legacy"
RELEASE_SESSION = "release"  # the session of the release seed rows (export_release.py)
REF_LEN = 12  # a reference to a row is the first 12 hex of its content_hash
LINE_FIELDS = ("ts", "session", "kind", "title", "body", "tokens_billed", "status", "content_hash")
_FP_KEY = "jsonl_fingerprint"  # meta keys of the cache; a ledger with neither is an old-format SQLite ledger
_MAX_LEGACY_KEY = "jsonl_max_legacy"
_HEX = re.compile(r"[0-9a-f]{4,64}")
_WRITER_CACHE: dict[str, str] = {}
# The one byte that a Windows lock takes, close to 2 GB. Windows keeps every other program from reading locked bytes, so
# it lies far behind the text of any ledger file; a byte past the end may be locked, and the file does not grow.
_WINDOWS_LOCK_BYTE = 2**31 - 2
_WINDOWS_LOCK_PAUSE = 0.01
_WINDOWS_LOCK_LIMIT = 60.0  # seconds; a write or a rebuild holds the lock for far less


class LedgerVersionError(RuntimeError):
    """The database was written by a newer schema than this code understands."""


class LedgerFormatError(ValueError):
    """A line of a ledger JSONL file does not parse or lacks a field."""


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS decisions ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " ts TEXT NOT NULL,"
    " session TEXT NOT NULL,"
    " kind TEXT NOT NULL,"
    " title TEXT NOT NULL,"
    " body TEXT NOT NULL,"
    " tokens_billed INTEGER NOT NULL,"
    " status TEXT NOT NULL DEFAULT 'active',"
    " content_hash TEXT NOT NULL)"
)
_INDEXES = (
    "CREATE INDEX IF NOT EXISTS decisions_order ON decisions (ts, content_hash)",
    "CREATE INDEX IF NOT EXISTS decisions_hash ON decisions (content_hash)",
)
_INSERT = (
    "INSERT INTO decisions (id, ts, session, kind, title, body, tokens_billed, status, content_hash)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# The tokenizer's vocabulary (o200k_base): the name tiktoken keeps it under and its published hash, as in _vaultlib.py.
_VOCABULARY_FILE = "fb374d419588a4632f3f557e76b4b70aebbca790"
_VOCABULARY_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"


def _vocabulary_cached() -> bool:
    """The answer of _vaultlib.o200k_cached with the standard library alone: True when the vocabulary is in the cache,
    never a connection. Names the folder for tiktoken, which looks elsewhere and downloads when it is unset."""
    env = os.environ
    windows = env.get("LOCALAPPDATA") if os.name == "nt" else ""
    default = Path(windows or env.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "tiktoken"
    env["TIKTOKEN_CACHE_DIR"] = env.get("TIKTOKEN_CACHE_DIR") or str(default)
    try:
        data = (Path(env["TIKTOKEN_CACHE_DIR"]) / _VOCABULARY_FILE).read_bytes()
    except OSError:
        return False
    return hashlib.sha256(data).hexdigest() == _VOCABULARY_SHA256


def tokens_of(text: str) -> int:
    """First-party measurement in tokens, not bytes (condition 9): tiktoken o200k_base, estimated at 4 characters/token
    when tiktoken or its vocabulary is absent."""
    estimate = max(1, len(text) // 4)
    if not _vocabulary_cached():
        return estimate
    try:
        import tiktoken
        return len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:
        return estimate


def _row_hash(ts: str, session: str, kind: str, title: str, body: str, tokens: int, status: str) -> str:
    blob = json.dumps(
        [ts, session, kind, title, body, tokens, status], ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# ---- where a ledger lives and who writes it


def ledger_dir(db: Path = LEDGER_PATH) -> Path:
    """The JSONL folder of a ledger: `ledger/` beside a decision-ledger.sqlite3, else `<stem>.ledger/` beside the db."""
    db = Path(db)
    if db.name == LEDGER_PATH.name:
        return db.parent / "ledger"
    return db.parent / f"{db.stem}.ledger"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")


def _git_config(key: str, repo: Path) -> str:
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-C", str(repo), "config", "--get", key],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _owner_user(repo: Path) -> str:
    """The `github user` of owner.local.md (T-2) in the vault that holds `repo`; '' when it has none."""
    scripts = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)
    from owner_settings import LOCAL, OWNER, github_user

    for folder in (repo, *repo.parents):
        if (folder / LOCAL).is_file() or (folder / OWNER).is_file():
            return _slug(github_user(folder))
    return ""


def _git_user(repo: Path) -> str:
    return (
        _owner_user(repo)
        or _slug(_git_config("github.user", repo))
        or _slug(_git_config("user.email", repo).split("@")[0])
        or "local"
    )


def writer_id(repo: Path | None = None) -> str:
    """The writer id `<github-user>-<host>`, both lowered and reduced to [a-z0-9-].

    The user comes from, in order: the env STRATUM_LEDGER_WRITER (the whole writer id, for tests and the release
    seed), `github user` of AI-Agent/owner.local.md, `git config github.user`, the local part of
    `git config user.email`, then `local`. The host is the short host name.
    """
    env = _slug(os.environ.get("STRATUM_LEDGER_WRITER", ""))
    if env:
        return env
    host = _slug(socket.gethostname().split(".")[0]) or "host"
    return f"{_git_user(Path(repo or VAULT))}-{host}"


def _append_writer(db: Path) -> str:
    """writer_id() for an append, with the git lookups done once a process (an agent appends many rows)."""
    if _slug(os.environ.get("STRATUM_LEDGER_WRITER", "")):
        return writer_id()
    repo = db.parent if db.parent.is_dir() else VAULT
    key = str(repo)
    if key not in _WRITER_CACHE:
        _WRITER_CACHE[key] = writer_id(repo)
    return _WRITER_CACHE[key]


# ---- files, locks and the fingerprint


def _lock_path(db: Path) -> Path:
    return db.with_name(db.name + ".lock")


def _windows_lock(fd: int) -> None:
    """Waits for the lock: msvcrt's own LK_LOCK gives up after ten tries. Only EACCES, a held lock, is waited out, and
    not for ever: state.py, the first command of a session, must get an error that it can show. Any other error is
    raised at once. Without the lock nothing is written."""
    until = time.monotonic() + _WINDOWS_LOCK_LIMIT
    os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)  # msvcrt locks from the current position
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError as e:
            if e.errno != errno.EACCES:
                raise
            if time.monotonic() > until:
                raise TimeoutError(
                    f"the decision ledger is still locked after {_WINDOWS_LOCK_LIMIT:.0f} s, and nothing was written: "
                    "close the other program that uses this vault and try again. If there is none, the drive or the "
                    "network folder of the vault may not be able to lock files."
                ) from e
        time.sleep(_WINDOWS_LOCK_PAUSE)


@contextmanager
def _exclusive(fd: int) -> Iterator[None]:
    """The exclusive lock of an open file: flock, or msvcrt on Windows. Closing the file releases a flock. Windows may
    release a lock late after a close, so there it is given back first."""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
        return
    _windows_lock(fd)
    try:
        yield
    finally:
        os.lseek(fd, _WINDOWS_LOCK_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """The exclusive lock of `path`, which is made when it is missing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        with _exclusive(fd):
            yield
    finally:
        os.close(fd)


def _jsonl_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.jsonl")) if folder.is_dir() else []


def _fingerprint(folder: Path) -> str:
    parts = []
    for p in _jsonl_files(folder):
        st = p.stat()
        parts.append([p.name, st.st_size, st.st_mtime_ns])
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def _byte_at(fd: int, offset: int) -> bytes:
    """One byte at offset. Windows has no os.pread; an O_APPEND write still goes to the end after a seek."""
    if hasattr(os, "pread"):
        return os.pread(fd, 1, offset)
    os.lseek(fd, offset, os.SEEK_SET)
    return os.read(fd, 1)


def _write_line(path: Path, line: str) -> None:
    """Appends one whole line under the exclusive lock, so parallel writers neither mix nor overwrite their lines.
    O_APPEND alone is not enough: on Windows it moves to the end first and writes after that, in two steps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    try:
        with _exclusive(fd):
            data = line.encode("utf-8")
            size = os.fstat(fd).st_size
            if size and _byte_at(fd, size - 1) != b"\n":  # a file edited by hand without its last newline
                data = b"\n" + data
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
    finally:
        os.close(fd)


def _line(row: dict) -> str:
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"


def _read_lines(folder: Path) -> list[dict]:
    rows = []
    for p in _jsonl_files(folder):
        with p.open(encoding="utf-8") as fh:
            for n, text in enumerate(fh, 1):
                if not text.strip():
                    continue
                try:
                    row = json.loads(text)
                    missing = [k for k in LINE_FIELDS if k not in row] if isinstance(row, dict) else ["object"]
                except ValueError as e:
                    raise LedgerFormatError(f"{p.name}:{n}: not JSON ({e})") from None
                if missing:
                    raise LedgerFormatError(f"{p.name}:{n}: missing {', '.join(missing)}")
                rows.append(row)
    return rows


# ---- the SQLite cache


def _connect(db: Path = LEDGER_PATH) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=60)
    conn.row_factory = sqlite3.Row
    uv = conn.execute("PRAGMA user_version").fetchone()[0]
    if uv > SCHEMA_USER_VERSION:
        conn.close()
        raise LedgerVersionError(
            f"{db.name}: user_version {uv} is newer than supported {SCHEMA_USER_VERSION}; upgrade the tools"
        )
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _read_meta(db: Path) -> dict | None:
    """The cache's meta keys, plus `_rows` (the decisions count); None when the file does not exist."""
    if not db.is_file():
        return None
    conn = _connect(db)
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall()) if _has_table(conn, "meta") else {}
        has = _has_table(conn, "decisions")
        meta["_rows"] = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] if has else 0
        return meta
    finally:
        conn.close()


def _order_key(row: dict) -> tuple[str, str]:
    return (row["ts"], row["content_hash"])


def _numbered(rows: list[dict]) -> tuple[list[tuple[int, dict]], int]:
    """Ids for the cache: a legacy row keeps its old id; the other rows follow the highest legacy id in
    (ts, content_hash) order, and a row whose content_hash is already in the ledger is the same row, kept once. A
    release seed row (session "release") is skipped when a legacy row has its kind and title: a vault updated from a
    release before T-1 holds the seeds in legacy.jsonl already, and the update adds release.jsonl beside them."""
    legacy = [r for r in rows if "legacy_id" in r]
    seen = {r["content_hash"] for r in legacy}
    seeded = {(r["kind"], r["title"]) for r in legacy}
    fresh = []
    for r in sorted((r for r in rows if "legacy_id" not in r), key=_order_key):
        if r["session"] == RELEASE_SESSION and (r["kind"], r["title"]) in seeded:
            continue
        if r["content_hash"] not in seen:
            seen.add(r["content_hash"])
            fresh.append(r)
    top = max((int(r["legacy_id"]) for r in legacy), default=0)
    out = [(int(r["legacy_id"]), r) for r in legacy] + [(top + i, r) for i, r in enumerate(fresh, 1)]
    return out, top


def _ledger_hash(conn: sqlite3.Connection) -> str:
    """sha256 over the content_hash list in (ts, content_hash) order: the same on every machine."""
    rows = conn.execute("SELECT content_hash FROM decisions ORDER BY ts, content_hash").fetchall()
    blob = json.dumps([r[0] for r in rows], separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _set_meta(conn: sqlite3.Connection, fingerprint: str, max_legacy: int) -> None:
    pairs = {
        "ledger_version": LEDGER_VERSION,
        "ledger_hash": _ledger_hash(conn),
        _FP_KEY: fingerprint,
        _MAX_LEGACY_KEY: str(max_legacy),
    }
    conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", pairs.items())


def _create(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for sql in _INDEXES:
        conn.execute(sql)
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        conn.execute(f"PRAGMA user_version = {SCHEMA_USER_VERSION}")  # 0 -> 1 on first build; never lowered


@contextmanager
def _transaction(db: Path) -> Iterator[sqlite3.Connection]:
    """One BEGIN IMMEDIATE transaction: a reader sees the rows before it or after it, never a half table."""
    conn = _connect(db)
    conn.isolation_level = None
    conn.execute("PRAGMA synchronous = NORMAL")  # a cache: the JSONL files are the durable copy
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        if conn.in_transaction:  # a body that rolled back on purpose has nothing to commit
            conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _rebuild_locked(db: Path, folder: Path, fingerprint: str) -> None:
    """Replaces the decisions table and the ledger keys of meta from the files; other tables (send_log) stay."""
    numbered, top = _numbered(_read_lines(folder))
    with _transaction(db) as conn:
        _create(conn)
        conn.execute("DELETE FROM decisions")
        conn.executemany(
            _INSERT,
            [
                (i, r["ts"], r["session"], r["kind"], r["title"], r["body"], int(r["tokens_billed"]), r["status"])
                + (r["content_hash"],)
                for i, r in numbered
            ],
        )
        _set_meta(conn, fingerprint, top)


def _is_old_format(meta: dict | None) -> bool:
    return meta is not None and _FP_KEY not in meta and meta["_rows"] > 0


def _migrate_locked(db: Path, folder: Path) -> int:
    legacy = folder / LEGACY_FILE
    if legacy.exists():
        raise FileExistsError(f"{legacy} exists: the legacy rows were migrated already")
    conn = _connect(db)
    try:
        rows = conn.execute(f"SELECT id, {', '.join(LINE_FIELDS)} FROM decisions ORDER BY id").fetchall()
    finally:
        conn.close()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (LEGACY_FILE + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            line = {"v": LINE_VERSION, **{k: r[k] for k in LINE_FIELDS}}
            fh.write(_line({**line, "writer": LEGACY_WRITER, "legacy_id": r["id"]}))
    os.replace(tmp, legacy)
    return len(rows)


def migrate_legacy(db: Path = LEDGER_PATH) -> int:
    """Writes every row of an old-format SQLite ledger to legacy.jsonl with its old id as legacy_id; returns the count.

    Refuses (FileExistsError) when legacy.jsonl exists. The SQLite file and its other tables stay as they are.
    """
    db = Path(db)
    with _locked(_lock_path(db)):
        return _migrate_locked(db, ledger_dir(db))


def restore_old_cache(db: Path = LEDGER_PATH) -> int:
    """Puts the cache back in the format of a release before the JSONL ledger, for an undo of the update that
    introduced it: the rows of legacy.jsonl with their old ids, the total hash over them in id order, and none of the
    JSONL cache keys. Returns the row count. Only restore_pre_upgrade.py calls it, and only for that undo."""
    db = Path(db)
    with _locked(_lock_path(db)):
        with (ledger_dir(db) / LEGACY_FILE).open(encoding="utf-8") as fh:
            rows = sorted((json.loads(ln) for ln in fh if ln.strip()), key=lambda r: int(r["legacy_id"]))
        total = hashlib.sha256(
            json.dumps([r["content_hash"] for r in rows], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        conn = sqlite3.connect(db)
        try:
            with conn:
                conn.execute("DELETE FROM decisions")
                conn.executemany(_INSERT, [(int(r["legacy_id"]), *(r[k] for k in LINE_FIELDS)) for r in rows])
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('ledger_hash', ?)", (total,))
                conn.execute("DELETE FROM meta WHERE key IN (?, ?)", (_FP_KEY, _MAX_LEGACY_KEY))
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'decisions'")
                conn.execute(
                    "INSERT INTO sqlite_sequence (name, seq) SELECT 'decisions', COALESCE(MAX(id), 0) FROM decisions"
                )
        finally:
            conn.close()
    return len(rows)


def ensure_built(db: Path = LEDGER_PATH) -> None:
    """Brings the SQLite cache up to date with the JSONL files; every direct SQLite reader calls it first.

    Returns at once when the stored fingerprint (name, size, mtime of each file) matches. Otherwise, under an
    exclusive lock on `<db>.lock`, it checks again and rebuilds in one transaction. An old-format ledger (rows,
    no fingerprint, no legacy.jsonl) is migrated to legacy.jsonl first. No ledger folder and no old ledger: nothing.
    Raises LedgerFormatError on a line that does not parse and LedgerVersionError on a newer cache.
    """
    db = Path(db)
    folder = ledger_dir(db)
    meta = _read_meta(db)
    if not folder.is_dir() and not _is_old_format(meta):
        return
    if meta is not None and meta.get(_FP_KEY) == _fingerprint(folder):
        return
    with _locked(_lock_path(db)):
        meta = _read_meta(db)
        if _is_old_format(meta) and not (folder / LEGACY_FILE).exists():
            _migrate_locked(db, folder)
        fingerprint = _fingerprint(folder)
        if meta is None or meta.get(_FP_KEY) != fingerprint:
            _rebuild_locked(db, folder, fingerprint)


def open_ledger(db: Path = LEDGER_PATH) -> None:
    """Creates the ledger folder and builds the cache with the ledger version in meta."""
    db = Path(db)
    ledger_dir(db).mkdir(parents=True, exist_ok=True)
    ensure_built(db)


# ---- appending


def _append_cached(db: Path, row: dict, fingerprint: str) -> None:
    """Adds one new row to a current cache in its (ts, content_hash) place: the non-legacy rows that sort after it
    move up one id (usually none; a few when rows share the second of their ts). The ids match a full rebuild."""
    with _transaction(db) as conn:
        top = int(conn.execute("SELECT value FROM meta WHERE key=?", (_MAX_LEGACY_KEY,)).fetchone()[0])
        if conn.execute("SELECT 1 FROM decisions WHERE content_hash=?", (row["content_hash"],)).fetchone() is None:
            q = "SELECT id FROM decisions WHERE id > ? AND (ts, content_hash) > (?, ?) ORDER BY id DESC"
            later = [r[0] for r in conn.execute(q, (top, *_order_key(row)))]
            for rid in later:  # highest first, so no id is taken twice
                conn.execute("UPDATE decisions SET id = id + 1 WHERE id = ?", (rid,))
            high = conn.execute("SELECT MAX(id) FROM decisions").fetchone()[0] or 0
            nid = later[-1] if later else max(top, high) + 1
            conn.execute(_INSERT, (nid, *(row[k] for k in LINE_FIELDS)))
        _set_meta(conn, fingerprint, top)


def _append(row: dict, db: Path) -> tuple[int, str]:
    db = Path(db)
    folder = ledger_dir(db)
    ensure_built(db)  # migrates an old ledger, and refuses a newer cache before any line is written
    writer = _append_writer(db)
    if writer == LEGACY_WRITER:
        raise ValueError("legacy.jsonl is frozen: set another writer id")
    line = {"v": LINE_VERSION, **row, "writer": writer}
    with _locked(_lock_path(db)):
        before = _fingerprint(folder)
        meta = _read_meta(db)
        _write_line(folder / f"{writer}.jsonl", _line(line))
        fingerprint = _fingerprint(folder)
        if meta is not None and meta.get(_FP_KEY) == before:
            _append_cached(db, line, fingerprint)
        else:
            _rebuild_locked(db, folder, fingerprint)
    conn = _connect(db)
    try:
        rid = conn.execute(
            "SELECT id FROM decisions WHERE content_hash=? ORDER BY id DESC LIMIT 1", (row["content_hash"],)
        ).fetchone()[0]
    finally:
        conn.close()
    return int(rid), row["content_hash"]


def _row(
    title: str, body: str, session: str, kind: str, tokens_billed: int | None, status: str, ts: str | None
) -> dict:
    ts = ts or _now()
    tokens = int(tokens_billed) if tokens_billed is not None else tokens_of(f"{title} {body}")
    h = _row_hash(ts, session, kind, title, body, tokens, status)
    return {
        "ts": ts,
        "session": session,
        "kind": kind,
        "title": title,
        "body": body,
        "tokens_billed": tokens,
        "status": status,
        "content_hash": h,
    }


def append_decision(
    title: str,
    body: str,
    session: str,
    kind: str = "decision",
    tokens_billed: int | None = None,
    status: str = "active",
    ts: str | None = None,
    db: Path = LEDGER_PATH,
) -> int:
    """Appends a billed decision to this writer's JSONL file and returns its local id in the cache.

    The id is local: a merge of another writer's earlier rows can move it. References use the hash
    (append_decision_hash, ref_of).
    """
    return _append(_row(title, body, session, kind, tokens_billed, status, ts), db)[0]


def append_decision_hash(
    title: str,
    body: str,
    session: str,
    kind: str = "decision",
    tokens_billed: int | None = None,
    status: str = "active",
    ts: str | None = None,
    db: Path = LEDGER_PATH,
) -> str:
    """append_decision() that returns the row's reference, the first 12 hex of its content_hash."""
    return _append(_row(title, body, session, kind, tokens_billed, status, ts), db)[1][:REF_LEN]


def append_row(row: dict, db: Path = LEDGER_PATH) -> int:
    """Appends a whole row as it is (ts, tokens and status kept, so its content_hash is kept); used by the migration."""
    want = _row_hash(*(row[k] for k in LINE_FIELDS[:-1]))
    if want != row["content_hash"]:
        raise ValueError(f"row {row['content_hash'][:REF_LEN]}: content_hash does not match its fields")
    return _append({k: row[k] for k in LINE_FIELDS}, db)[0]


def ref_of(row_id: int, db: Path = LEDGER_PATH) -> str:
    """The reference (12 hex of content_hash) of a row by its local id."""
    ensure_built(db)
    conn = _connect(Path(db))
    try:
        found = conn.execute("SELECT content_hash FROM decisions WHERE id=?", (int(row_id),)).fetchone()
    finally:
        conn.close()
    if found is None:
        raise ValueError(f"no ledger row {row_id}")
    return found[0][:REF_LEN]


# ---- tombstones and readers


def resolve_ref(target: int | str, db: Path = LEDGER_PATH) -> str:
    """The full content_hash a reference names: a hex prefix (4 to 64), or an int that is a legacy id.

    Raises ValueError for an unknown or ambiguous prefix and for an int that is not a legacy id.
    """
    db = Path(db)
    ensure_built(db)
    if not db.is_file():
        raise ValueError(f"no ledger at {db}")
    conn = _connect(db)
    try:
        if isinstance(target, int) and not isinstance(target, bool):
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            top = int(meta.get(_MAX_LEGACY_KEY, 0))
            q = "SELECT DISTINCT content_hash FROM decisions WHERE id=? AND id<=?"
            found = [r[0] for r in conn.execute(q, (target, top))]
            if not found:
                raise ValueError(f"{target} is not a legacy id (legacy ids end at {top}); use the row's hash")
            return found[0]
        prefix = str(target).strip().lower()
        if not _HEX.fullmatch(prefix):
            raise ValueError(f"{target!r} is not a hash prefix (4 to 64 hex)")
        q = "SELECT DISTINCT content_hash FROM decisions WHERE content_hash >= ? AND content_hash < ?"
        found = [r[0] for r in conn.execute(q, (prefix, prefix + "g"))]
    finally:
        conn.close()
    if len(found) != 1:
        raise ValueError(f"hash prefix {prefix} matches {len(found)} rows; give a longer prefix")
    return found[0]


def tombstone(target: int | str, reason: str, session: str, db: Path = LEDGER_PATH) -> int:
    """Q-B17 (a tombstone is mandatory — declared decision 2026-11-02): real deletion from the ledger is forbidden.

    `target` is a hash prefix, or an int that is a legacy id. Writes a tombstone row (kind='tombstone') whose body
    holds {"tombstoned_hash": <full content_hash>, "reason": ...}; the original row stays. Returns the local id of
    the tombstone row. The only allowed way to take a decision out of circulation.
    """
    full = resolve_ref(target, db)
    body = {"tombstoned_hash": full, "reason": reason}
    if isinstance(target, int):
        body["legacy_id"] = target
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return append_decision(
        f"tombstone: row {full[:REF_LEN]} marked as a tombstone",
        text,
        session=session,
        kind="tombstone",
        status="active",
        db=db,
    )


def _dead(rows: list[dict]) -> tuple[set[int], set[str]]:
    ids, hashes = set(), set()
    for r in rows:
        if r.get("kind") != "tombstone":
            continue
        try:
            b = json.loads(r["body"])
        except ValueError:
            continue
        if isinstance(b, dict) and "tombstoned_id" in b:
            ids.add(int(b["tombstoned_id"]))
        if isinstance(b, dict) and isinstance(b.get("tombstoned_hash"), str):
            hashes.add(b["tombstoned_hash"].lower())
    return ids, hashes


def active_entries(db: Path = LEDGER_PATH) -> list[dict]:
    """Q-B17: the active rows — excludes any row an old tombstone names by id or a new one names by hash.

    The default reader for reports; entries() stays complete for historical review.
    """
    all_rows = entries(db)
    dead_ids, dead_hashes = _dead(all_rows)
    return [
        r
        for r in all_rows
        if r["id"] not in dead_ids and not any(r["content_hash"].startswith(h) for h in dead_hashes)
    ]


def entries(db: Path = LEDGER_PATH) -> list[dict]:
    """Every row of the ledger in id order, from the cache brought up to date."""
    db = Path(db)
    ensure_built(db)
    if not db.is_file():
        return []
    conn = _connect(db)
    try:
        if not _has_table(conn, "decisions"):
            return []
        return [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY id").fetchall()]
    finally:
        conn.close()


def count_decisions(kinds: tuple[str, ...] = ("decision",), db: Path = LEDGER_PATH) -> int:
    """A recorded batch that can be counted (B3 acceptance): the number of standard decisions, not the opening rows."""
    db = Path(db)
    ensure_built(db)
    if not db.is_file():
        return 0
    conn = _connect(db)
    try:
        if not _has_table(conn, "decisions"):
            return 0
        q = ",".join("?" for _ in kinds)
        return int(conn.execute(f"SELECT COUNT(*) FROM decisions WHERE kind IN ({q})", kinds).fetchone()[0])
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> tuple[bool, str]:
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    if meta.get("ledger_version") != LEDGER_VERSION:
        v = meta.get("ledger_version")
        return False, f"ledger: [LEDGER-ERR-002] ledger version {v!r} does not match the unit {LEDGER_VERSION}"
    cols = ", ".join(LINE_FIELDS)
    n = 0
    for r in conn.execute(f"SELECT {cols} FROM decisions ORDER BY ts, content_hash"):
        n += 1
        if _row_hash(*(r[k] for k in LINE_FIELDS[:-1])) != r["content_hash"]:
            return False, (
                f"ledger: [LEDGER-ERR-001] hash mismatch in row {r['content_hash'][:REF_LEN]} - a line was edited "
                "after it was written; rows are appended through append_decision() only"
            )
    if meta.get("ledger_hash") != _ledger_hash(conn):
        return False, "ledger: [LEDGER-ERR-001] ledger_hash mismatch - the cache was written outside append_decision()"
    return True, f"ledger: signed and intact v{LEDGER_VERSION} ({n} rows)"


def verify_ledger(db: Path = LEDGER_PATH) -> tuple[bool, str]:
    """Returns (intact, message): every row's content_hash matches its fields, and the total hash matches the rows."""
    db = Path(db)
    if not ledger_dir(db).is_dir() and not db.is_file():
        return False, "ledger: ledger folder missing"
    try:
        ensure_built(db)
    except LedgerFormatError as e:
        return False, f"ledger: [LEDGER-ERR-003] {e}"
    if not db.is_file():
        return False, "ledger: ledger database missing"
    conn = _connect(db)
    try:
        return _verify_rows(conn)
    finally:
        conn.close()


# ---- the session injection log


def append_injection_log(session: str, kind: str, tokens: int, method: str,
                         ts: str | None = None, **extra) -> Path:
    """One JSONL line per injection: the injection log is wired to the g06 check in pre-commit (condition 7).
    C3 D3 (approved C4 critique): method declares where the value came from — "tiktoken-first-party"
    (measured first-hand) or "declared". The cap is only as trustworthy as its writer.
    C4 D2 (C3 closing critique): method is mandatory with no default — the declared-only era
    must not return through a caller forgetting; every caller states the value's source explicitly.
    C4 D3: automatic rotation when the line cap declared in the baseline is reached."""
    entry = {"ts": ts or _now(), "session": session, "kind": kind, "tokens": int(tokens),
             "method": method}
    entry.update(extra)
    INJECTION_LOG.parent.mkdir(parents=True, exist_ok=True)
    rotate_injection_log()
    with INJECTION_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return INJECTION_LOG


def read_injection_log(path: Path = INJECTION_LOG) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _reserve_archive(path: Path) -> Path:
    """An empty archive for today that this program has just made: injection-log.<day>.jsonl, then -2, -3 and so on.
    An open that fails when the file exists gives two programs two names, on every system and without a lock."""
    day, n = _now()[:10], 1
    while True:
        archive = path.with_name(f"injection-log.{day}{'' if n == 1 else f'-{n}'}.jsonl")
        try:
            os.close(os.open(archive, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
            return archive
        except FileExistsError:
            n += 1


def rotate_injection_log(path: Path = INJECTION_LOG, cap: int | None = None) -> Path | None:
    """C4 D3 (deferred decision #19, C4 critique): injection-log rotation — when the log reaches the line cap
    declared in the baseline (metrics.s16_max_log_lines), it moves to a dated archive
    (injection-log.YYYY-MM-DD.jsonl, with -2, -3 for the next ones of that day) and a new log starts. No magic: the
    cap is declared in the baseline, the move never touches the lines, and the archives keep the full history.
    A move that fails returns None and changes nothing: the caller's row goes into the live log, and the next append
    tries again."""
    if cap is None:
        try:
            _b = json.loads((VAULT / "AI-Agent" / "g06_baseline.json").read_text(encoding="utf-8"))
            cap = int(_b.get("metrics", {}).get("s16_max_log_lines") or 200)
        except Exception:
            cap = 200
    try:
        lines = [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except FileNotFoundError:   # no log yet, or another program has just moved it
        return None
    if len(lines) < cap:
        return None
    first = lines[0]
    archive = None
    try:
        archive = _reserve_archive(path)
        path.replace(archive)   # rename refuses an existing target on Windows; replace behaves the same everywhere
    except OSError:   # the log is open in another program (Windows), or another program has just moved it
        if archive is not None:
            with suppress(OSError):
                archive.unlink()   # the empty file made above, which no other program uses
        return None
    try:
        if json.loads(first).get("kind") == STATIC_CHILDHOOD_KIND:   # self_check() needs it first in the live log: copy it, the archive keeps its own
            path.write_text(first + "\n", encoding="utf-8")
    except ValueError:
        pass
    return archive


def enforce_injection(entries_in: list[dict], cap_tokens: int = DEFAULT_CAP) -> list[dict]:
    """Enforcement at the consumption point (conditions 7 and 17): any item above the cap is a risk, and a loaded total above it is a risk.
    entries_in: dicts carrying tokens or tokens_billed. Returns [] when everything matches."""
    violations: list[dict] = []
    total = 0
    for i, e in enumerate(entries_in):
        t = int(e.get("tokens", e.get("tokens_billed", 0)))
        total += t
        if t > cap_tokens:
            violations.append({"error": True, "entry_index": i, "kind": e.get("kind"),
                               "tokens": t, "rule": "single-entry-over-cap", "cap": cap_tokens})
    if total > cap_tokens:
        violations.append({"error": True, "entry_index": len(entries_in), "kind": "_session_total",
                           "tokens": total, "rule": "loaded-total-over-cap", "cap": cap_tokens})
    return violations


def self_check() -> bool:
    """The static_childhood opening entry exists in the ledger + the ledger is signed + the first injection-log line is static_childhood."""
    es = entries()
    if not es or es[0]["kind"] != STATIC_CHILDHOOD_KIND:
        return False
    ok, _ = verify_ledger()
    log = read_injection_log()
    return ok and bool(log) and log[0].get("kind") == STATIC_CHILDHOOD_KIND
