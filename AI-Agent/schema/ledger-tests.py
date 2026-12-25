# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for the decision ledger as per-writer JSONL files (S19a, T-1, ledger row 10790).

The JSONL files under the ledger folder are the source; decision-ledger.sqlite3 is a local cache rebuilt from them.
Every test works in a temp folder: the live ledger is never written.
Usage: ledger-tests"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import decision_ledger as dl
import file_lock as fl

sys.path.insert(0, str(HERE.parent / "scripts"))
import _vaultlib as vaultlib
import state
import validate
from _vaultlib import scrub_git_env

scrub_git_env()  # a hook's GIT_DIR and GIT_INDEX_FILE must not reach the temp repositories

T: list[tuple[str, bool, object]] = []
TMP = Path(tempfile.mkdtemp(prefix="ledger-tests-"))
OLD_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,"
    " session TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,"
    " tokens_billed INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'active', content_hash TEXT NOT NULL)"
)
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
CRASHES = (AttributeError, TypeError, ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError)


def ok(name: str, cond: object, got: object = "") -> None:
    T.append((name, bool(cond), got))


def case_dir(name: str) -> Path:
    d = TMP / name
    d.mkdir(parents=True)
    return d


def ts_at(n: int) -> str:
    return f"2026-12-19T10:{n // 60:02d}:{n % 60:02d}+00:00"


def as_writer(writer: str) -> None:
    os.environ["STRATUM_LEDGER_WRITER"] = writer


def legacy_db(path: Path, rows: list[tuple[int, str, str, str, str, str]]) -> None:
    """An old-format ledger as the code before S19a left it: rows inserted straight into SQLite, no JSONL files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(OLD_SCHEMA)
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT OR REPLACE INTO meta VALUES ('ledger_version', '1.0.0')")
    for rid, ts, session, kind, title, body in rows:
        tok = max(1, len(title + body) // 4)
        h = dl._row_hash(ts, session, kind, title, body, tok, "active")
        con.execute(
            "INSERT INTO decisions (id, ts, session, kind, title, body, tokens_billed, status, content_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (rid, ts, session, kind, title, body, tok, h),
        )
    con.commit()
    con.close()


def meta(db: Path, key: str) -> str | None:
    con = sqlite3.connect(db)
    try:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def jsonl_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=GIT_ENV,
        check=False,
    )


# ---- the folder of a ledger and the writer id
def test_paths_and_writer() -> None:
    ok("P1-default-folder", dl.ledger_dir() == dl.VAULT / "AI-Agent" / "state" / "ledger", dl.ledger_dir())
    ok("P2-vault-shaped-db-uses-ledger", dl.ledger_dir(TMP / "v" / "decision-ledger.sqlite3") == TMP / "v" / "ledger")
    other = dl.ledger_dir(TMP / "decision-ledger-test.sqlite3")
    ok("P3-test-db-has-its-own-folder", other == TMP / "decision-ledger-test.ledger", other)
    as_writer("Saud.Zaid@Box_01")
    ok("P4-writer-env-reduced", dl.writer_id() == "saud-zaid-box-01", dl.writer_id())
    del os.environ["STRATUM_LEDGER_WRITER"]
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull  # the machine's own github.user must not leak into P5
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    repo = case_dir("writer-repo")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "Mona.Ali@example.com")
    host = re.sub(r"[^a-z0-9-]+", "-", __import__("socket").gethostname().split(".")[0].lower()).strip("-")
    ok("P5-writer-from-email", dl.writer_id(repo) == f"mona-ali-{host}", dl.writer_id(repo))
    git(repo, "config", "github.user", "MonaA")
    ok("P6-github-user-wins", dl.writer_id(repo) == f"monaa-{host}", dl.writer_id(repo))
    del os.environ["GIT_CONFIG_GLOBAL"], os.environ["GIT_CONFIG_NOSYSTEM"]


# ---- two machines, one git repository: the files merge with no conflict and both rebuilds agree
def test_two_machines() -> None:
    a = case_dir("machine-a")
    git(a, "init", "-q", "-b", "main")
    (a / ".gitignore").write_text("*.sqlite3*\n*.lock\n", encoding="utf-8")
    db_a = a / "state" / "decision-ledger.sqlite3"
    as_writer("alice-laptop")
    dl.append_decision("base", "shared base row", session="s", ts=ts_at(0), db=db_a)
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "base")
    b = TMP / "machine-b"
    subprocess.run(["git", "clone", "-q", str(a), str(b)], env=GIT_ENV, check=True)
    db_b = b / "state" / "decision-ledger.sqlite3"
    for n in (1, 3, 5):
        dl.append_decision(f"alice {n}", "from a", session="sa", ts=ts_at(n), db=db_a)
    as_writer("bob-desk")
    for n in (2, 4, 6):
        dl.append_decision(f"bob {n}", "from b", session="sb", ts=ts_at(n), db=db_b)
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "alice")
    git(b, "add", "-A")
    git(b, "commit", "-q", "-m", "bob")
    pulled = git(b, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
    ok("M1-git-merge-has-no-conflict", pulled.returncode == 0, pulled.stdout + pulled.stderr)
    git(a, "pull", "-q", "--no-rebase", "--no-edit", str(b), "main")
    rows_a = [(r["id"], r["content_hash"], r["title"]) for r in dl.entries(db=db_a)]
    rows_b = [(r["id"], r["content_hash"], r["title"]) for r in dl.entries(db=db_b)]
    ok("M2-same-rows-and-ids", rows_a == rows_b and len(rows_a) == 7, (rows_a, rows_b))
    ok(
        "M3-ids-follow-ts",
        [t for _, _, t in rows_a][1:]
        == [
            f"{w} {n}"
            for n, w in sorted([(1, "alice"), (3, "alice"), (5, "alice"), (2, "bob"), (4, "bob"), (6, "bob")])
        ],
        rows_a,
    )
    ok("M4-same-ledger-hash", meta(db_a, "ledger_hash") == meta(db_b, "ledger_hash") is not None)
    files = sorted(p.name for p in (a / "state" / "ledger").glob("*.jsonl"))
    ok("M5-one-file-per-writer", files == ["alice-laptop.jsonl", "bob-desk.jsonl"], files)
    keys = sorted((r["ts"], r["content_hash"]) for r in dl.entries(db=db_a))
    want = hashlib.sha256(json.dumps([h for _, h in keys], separators=(",", ":")).encode()).hexdigest()
    ok("M6-ledger-hash-is-sha-over-ts-hash-order", meta(db_a, "ledger_hash") == want)
    ok("M7-verify-ledger", dl.verify_ledger(db=db_a)[0] and dl.verify_ledger(db=db_b)[0], dl.verify_ledger(db=db_a))


APPENDER = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import decision_ledger as dl
tag, db = sys.argv[3], Path(sys.argv[2])
for i in range(int(sys.argv[4])):
    dl.append_decision(f"{tag}-{i}", tag * 2000, session=tag, db=db)
"""


# ---- two processes on one machine, one writer file: 400 whole lines
def test_two_processes() -> None:
    d = case_dir("procs")
    db = d / "decision-ledger.sqlite3"
    env = dict(os.environ, STRATUM_LEDGER_WRITER="same-host")
    procs = [
        subprocess.Popen([sys.executable, "-c", APPENDER, str(HERE), str(db), tag, "200"], env=env)
        for tag in ("p", "q")
    ]
    codes = [p.wait(timeout=600) for p in procs]
    ok("C1-both-appenders-exit-0", codes == [0, 0], codes)
    lines = jsonl_lines(d / "ledger" / "same-host.jsonl")
    parsed = []
    for ln in lines:
        try:
            parsed.append(json.loads(ln))
        except ValueError:
            parsed.append(None)
    ok("C2-400-whole-lines", len(lines) == 400 and None not in parsed, len(lines))
    titles = {p["title"] for p in parsed if p}
    ok("C3-no-row-lost", titles == {f"{t}-{i}" for t in "pq" for i in range(200)}, len(titles))
    rows = dl.entries(db=db)
    ok("C4-cache-holds-400-rows", len(rows) == 400 and sorted(r["id"] for r in rows) == list(range(1, 401)), len(rows))


# Windows' two steps of an append, made slow: to the end of the file first, then the write. It covers the calls of `os`
# and an `open` for appending, so a writer without a lock loses rows in both ways.
TWO_STEPS = """
import builtins, errno, io, os, sys, time, types
sys.path.insert(0, sys.argv[1])
import decision_ledger as dl
import file_lock as fl
real_open, real_write, real_io, appends = os.open, os.write, io.open, set()
def two_step_open(path, flags, *more, **named):
    fd = real_open(path, flags & ~os.O_APPEND, *more, **named)
    (appends.add if flags & os.O_APPEND else appends.discard)(fd)
    return fd
def two_step_write(fd, data):
    if fd in appends:
        os.lseek(fd, 0, os.SEEK_END)
        time.sleep(0.005)
    return real_write(fd, data)
class TwoSteps(io.FileIO):
    def write(self, data):
        self.seek(0, os.SEEK_END)
        time.sleep(0.005)
        return super().write(data)
def two_step_io(file, mode="r", *more, **named):
    if "a" not in mode:
        return real_io(file, mode, *more, **named)
    raw = io.BufferedWriter(TwoSteps(real_open(file, os.O_WRONLY | os.O_CREAT, 0o644), "w"))
    return raw if "b" in mode else io.TextIOWrapper(raw, encoding=named.get("encoding"))
os.open, os.write, io.open, builtins.open = two_step_open, two_step_write, two_step_io, two_step_io
"""

# The same, and where fcntl is there, it is hidden from the lock and a stand-in for msvcrt does what its page says: it
# locks bytes from the current position.
WINDOWS = TWO_STEPS + """
if fl.fcntl is not None:
    unix, fl.fcntl = fl.fcntl, None
    def locking(fd, mode, count):
        at = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            unix.lockf(fd, unix.LOCK_UN if mode == 0 else unix.LOCK_EX | unix.LOCK_NB, count, at)
        except BlockingIOError:
            raise PermissionError(errno.EACCES, "locked by another process") from None
    fl.msvcrt = types.SimpleNamespace(LK_UNLCK=0, LK_LOCK=1, LK_NBLCK=2, locking=locking)
"""


def test_two_processes_on_windows() -> None:
    """The branch without fcntl, on every system: two processes and an append in two steps lose no row."""
    d = case_dir("procs-windows")
    db = d / "decision-ledger.sqlite3"
    env = dict(os.environ, STRATUM_LEDGER_WRITER="same-host")
    procs = [
        subprocess.Popen([sys.executable, "-c", WINDOWS + APPENDER, str(HERE), str(db), tag, "40"], env=env)
        for tag in ("p", "q")
    ]
    codes = [p.wait(timeout=600) for p in procs]
    ok("C5-windows-both-appenders-exit-0", codes == [0, 0], codes)
    lines = jsonl_lines(d / "ledger" / "same-host.jsonl")
    titles = set(re.findall(r'"title":"([pq]-\d+)"', "\n".join(lines)))
    ok("C6-windows-no-row-lost", len(lines) == 80 and len(titles) == 80, (len(lines), len(titles)))


def two_writers(name: str, prelude: str, lines: int = 40) -> tuple[list[int], list[str]]:
    """Two processes that write rows into one ledger file at once: their exit codes and the lines that are there."""
    d = case_dir(name)
    db = d / "decision-ledger.sqlite3"
    env = dict(os.environ, STRATUM_LEDGER_WRITER="same-host")
    args = [sys.executable, "-c", prelude + APPENDER, str(HERE), str(db)]
    procs = [subprocess.Popen([*args, tag, str(lines)], env=env, stderr=subprocess.PIPE) for tag in ("p", "q")]
    for p in procs:
        p.communicate(timeout=600)
    return [p.returncode for p in procs], jsonl_lines(d / "ledger" / "same-host.jsonl")


def test_flock_is_needed() -> None:
    """Linux appends in one step, so no row is lost there without a lock and no test would miss it. With the two steps,
    the lock keeps all 80 rows, and the same run with a flock that does nothing loses some."""
    if fl.fcntl is None:
        return
    codes, lines = two_writers("flock", TWO_STEPS)
    titles = set(re.findall(r'"title":"([pq]-\d+)"', "\n".join(lines)))
    whole = codes == [0, 0] and len(lines) == len(titles) == 80
    ok("C14-two-writers-under-flock-lose-no-row", whole, (codes, len(titles)))
    # the writer's own file is locked too, so the control takes away both locks
    _, lines = two_writers("flock-gone", TWO_STEPS + "fl.fcntl.flock = lambda *_: None\n")
    titles = set(re.findall(r'"title":"([pq]-\d+)"', "\n".join(lines)))
    ok("C15-and-without-flock-rows-are-lost", len(titles) < 80, len(titles))


def add_row(f: Path) -> None:
    fl.write_line(f, '{"b":2}\n')


def hold_only(f: Path) -> None:
    with fl.locked(f):
        pass


def windows_lock(
    name: str, answers: list[int], action: Callable[[Path], None] = add_row
) -> tuple[list[tuple[int, int, int, int]], bytes, OSError | None]:
    """One action with a made-up msvcrt that answers each try to lock with the next errno, 0 for «locked», which is
    also the answer when none is left. Returns its calls (mode, position, bytes, size of the file), the file, and the
    error that came out."""
    f = case_dir(name) / "w.jsonl"
    f.write_bytes(b'{"a":1}\n')
    calls, came_out = [], None

    def locking(fd: int, mode: int, count: int) -> None:
        calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), count, os.fstat(fd).st_size))
        if mode != 0 and answers and (code := answers.pop(0)):
            raise OSError(code, "no lock")

    saved = {k: getattr(fl, k, None) for k in ("fcntl", "msvcrt")}
    fl.fcntl = None
    fl.msvcrt = types.SimpleNamespace(LK_UNLCK=0, LK_LOCK=1, LK_NBLCK=2, locking=locking)
    try:
        action(f)
    except OSError as e:
        came_out = e
    finally:
        for k, v in saved.items():
            setattr(fl, k, v)
    return calls, f.read_bytes(), came_out


def test_windows_lock() -> None:
    calls, got, _ = windows_lock("lock-waits", [errno.EACCES] * 30 + [0])
    both = got == b'{"a":1}\n{"b":2}\n'
    ok("C7-windows-waits-longer-than-ten-tries", both and len(calls) == 32, (len(calls), got))
    ends = calls[-2:]
    ok("C8-windows-unlocks-the-bytes-it-locked", [c[0] for c in ends] == [2, 0] and ends[0][1:3] == ends[1][1:3], ends)
    # the lock keeps other programs from reading its bytes, so it must lie far behind the text
    ok("C9-windows-lock-is-behind-the-text", calls and all(at > size + 10**9 for _, at, _, size in calls), ends)
    calls, got, came_out = windows_lock("lock-fails", [errno.EBADF])
    raised = came_out is not None and came_out.errno == errno.EBADF
    ok("C10-windows-no-lock-no-write", raised and got == b'{"a":1}\n', (came_out, got))
    calls, *_ = windows_lock("lock-file", [0], hold_only)
    ok("C11-windows-locks-the-cache-too", [c[0] for c in calls] == [2, 0], calls)


def test_windows_lock_that_stays_held() -> None:
    """The wait has an end, so the first command of a session can say what is wrong and go on."""
    saved = fl._WINDOWS_LOCK_LIMIT
    fl._WINDOWS_LOCK_LIMIT = 0.05
    try:
        _, got, came_out = windows_lock("lock-held", [errno.EACCES] * 300)
        plain = isinstance(came_out, TimeoutError) and "nothing was written" in str(came_out)
        ok("C12-windows-wait-ends-in-plain-words", plain and got == b'{"a":1}\n', (came_out, got))
        vault, rows = case_dir("lock-held-state"), []
        folder = vault / "AI-Agent" / "state" / "ledger"
        folder.mkdir(parents=True)
        (folder / "w.jsonl").write_text("", encoding="utf-8")
        *_, came_out = windows_lock(
            "lock-held-start", [errno.EACCES] * 300, lambda _: rows.extend(state.ledger_cutover_alert(vault))
        )
        warned = len(rows) == 1 and rows[0].startswith("WARN\tledger\t") and "still locked" in rows[0]
        ok("C13-state-warns-of-a-held-lock-and-goes-on", warned and came_out is None, (rows, came_out))
    finally:
        fl._WINDOWS_LOCK_LIMIT = saved


READER = """
import sqlite3, sys, time
from pathlib import Path
db, old, new, stop = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
bad, reads = [], 0
while time.time() < stop:
    try:
        c = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        n = c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        c.close()
    except sqlite3.OperationalError as e:
        bad.append(str(e)); continue
    reads += 1
    if n not in (old, new):
        bad.append(n)
print(reads, len(bad), bad[:5])
"""
BUILDER = """
import sys
sys.path.insert(0, sys.argv[1])
import decision_ledger as dl
dl.ensure_built(__import__("pathlib").Path(sys.argv[2]))
"""


# ---- ensure_built: two builders at once and a reader in a loop; every read is a whole set
def test_ensure_built_race() -> None:
    d = case_dir("race")
    db = d / "decision-ledger.sqlite3"
    as_writer("w-one")
    for n in range(1500):
        dl.append_decision(f"r{n}", "body " * 200, session="s", ts=ts_at(2000 + n), db=db)
    as_writer("w-two")
    early = d / "ledger" / "w-two.jsonl"
    for n in range(1500):  # earlier ts than the rows above: a full rebuild, not an append to the table
        row = {
            "v": 1,
            "ts": ts_at(n),
            "session": "s",
            "kind": "decision",
            "title": f"e{n}",
            "body": "early " * 200,
            "tokens_billed": 1,
            "status": "active",
            "writer": "w-two",
        }
        row["content_hash"] = dl._row_hash(row["ts"], "s", "decision", row["title"], row["body"], 1, "active")
        with early.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    stop = time.time() + 20
    reader = subprocess.Popen(
        [sys.executable, "-c", READER, str(db), "1500", "3000", str(stop)],
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    time.sleep(0.5)
    builders = [subprocess.Popen([sys.executable, "-c", BUILDER, str(HERE), str(db)]) for _ in range(2)]
    codes = [p.wait(timeout=120) for p in builders]
    out = reader.communicate(timeout=60)[0].split(maxsplit=2)
    ok("R1-builders-exit-0", codes == [0, 0], codes)
    ok("R2-every-read-is-a-whole-set", len(out) == 3 and out[1] == "0" and int(out[0]) > 0, out)
    rows = dl.entries(db=db)
    ok("R3-no-double-insert", len(rows) == 3000 and len({r["id"] for r in rows}) == 3000, len(rows))
    ok("R4-ids-in-ts-order", [r["title"] for r in rows[:2]] == ["e0", "e1"], [r["title"] for r in rows[:2]])


# ---- legacy SQLite: the first open migrates it; legacy.jsonl is frozen; tombstones by hash and by legacy id
def test_legacy_and_tombstones() -> None:
    d = case_dir("legacy")
    db = d / "decision-ledger.sqlite3"
    legacy_db(
        db,
        [
            (1, ts_at(1), "s", "static_childhood", "childhood", "c"),
            (5, ts_at(2), "s", "decision", "five", "b5"),
            (9, ts_at(3), "s", "decision", "nine", "b9"),
            (12, ts_at(4), "s", "tombstone", "tomb", json.dumps({"tombstoned_id": 9, "reason": "old"})),
            (13, ts_at(5), "s", "decision", "thirteen", "b13"),
        ],
    )
    rows = dl.entries(db=db)
    legacy = d / "ledger" / "legacy.jsonl"
    ok(
        "L1-first-open-migrates",
        legacy.is_file() and [r["id"] for r in rows] == [1, 5, 9, 12, 13],
        [r["id"] for r in rows],
    )
    first = json.loads(jsonl_lines(legacy)[0])
    ok(
        "L2-legacy-line-fields",
        set(first)
        == {
            "v",
            "ts",
            "session",
            "kind",
            "title",
            "body",
            "tokens_billed",
            "status",
            "content_hash",
            "writer",
            "legacy_id",
        }
        and first["legacy_id"] == 1,
        first,
    )
    ok("L3-old-tombstoned-id-honoured", 9 not in [r["id"] for r in dl.active_entries(db=db)])
    frozen = legacy.read_bytes()
    as_writer("t-host")
    rid = dl.append_decision("new", "after migration", session="s", ts=ts_at(6), db=db)
    ok("L4-new-id-after-highest-legacy", rid == 14, rid)
    ok("L5-legacy-jsonl-is-frozen", legacy.read_bytes() == frozen)
    ref = dl.append_decision_hash("hashed", "row", session="s", ts=ts_at(7), db=db)
    ok("L6-append-hash-returns-12-hex", re.fullmatch(r"[0-9a-f]{12}", ref or "") is not None, ref)
    dl.tombstone(ref, "by hash", session="s", db=db)
    tomb = json.loads(jsonl_lines(d / "ledger" / "t-host.jsonl")[-1])
    ok("L7-tombstone-writes-tombstoned-hash", "tombstoned_hash" in json.loads(tomb["body"]), tomb["body"])
    active = {r["title"] for r in dl.active_entries(db=db)}
    ok("L8-tombstone-by-prefix", "hashed" not in active and "new" in active, active)
    dl.tombstone(5, "by legacy id", session="s", db=db)
    ok("L9-tombstone-by-legacy-id", "five" not in {r["title"] for r in dl.active_entries(db=db)})
    try:
        dl.tombstone(14, "not legacy", session="s", db=db)
        refused = False
    except ValueError:
        refused = True
    ok("L10-int-that-is-not-a-legacy-id-refused", refused)


# ---- a vault updated from before T-1: its seed rows are in legacy.jsonl, and the update adds release.jsonl beside them
def test_release_seed_beside_legacy() -> None:
    d = case_dir("seedtwice")
    db = d / "decision-ledger.sqlite3"
    legacy_db(
        db,
        [
            (1, ts_at(1), "s", "static_childhood", "childhood", "old seed"),
            (2, ts_at(2), "s", "decision", "a member row", "kept"),
        ],
    )
    folder = d / "ledger"
    folder.mkdir(exist_ok=True)
    seeds = [("static_childhood", "childhood", "new seed"), ("routing", "route", "only in the release")]
    with (folder / "release.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for kind, title, body in seeds:
            h = dl._row_hash(ts_at(3), "release", kind, title, body, 4, "active")
            row = {"v": 1, "ts": ts_at(3), "session": "release", "kind": kind, "title": title, "body": body,
                   "tokens_billed": 4, "status": "active", "content_hash": h, "writer": "release"}
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    titles = [r["title"] for r in dl.entries(db=db)]
    ok("L11-seed-row-in-legacy-is-not-added-twice", titles == ["childhood", "a member row", "route"], titles)
    ok("L12-verify-passes-on-the-merged-rows", dl.verify_ledger(db)[0], dl.verify_ledger(db))


def colliding_rows() -> tuple[str, str, str]:
    """Two titles whose row hashes share their first 6 hex digits (a birthday search over sha256)."""
    seen: dict[str, str] = {}
    n = 0
    while True:
        title = f"c{n}"
        h = dl._row_hash(ts_at(30), "s", "decision", title, "x", 1, "active")
        if h[:6] in seen:
            return seen[h[:6]], title, h[:6]
        seen[h[:6]] = title
        n += 1


def test_ambiguous_prefix() -> None:
    d = case_dir("ambiguous")
    db = d / "decision-ledger.sqlite3"
    as_writer("t-host")
    a, b, prefix = colliding_rows()
    for title in (a, b):
        dl.append_decision(title, "x", session="s", tokens_billed=1, ts=ts_at(30), db=db)
    try:
        dl.tombstone(prefix, "which one", session="s", db=db)
        refused = False
    except ValueError:
        refused = True
    ok("A1-ambiguous-prefix-refused", refused, prefix)
    ok("A2-refusal-wrote-nothing", len(dl.entries(db=db)) == 2)


# ---- the cache: rebuilt when missing, keeps other tables, refuses a newer schema before writing
def test_cache() -> None:
    d = case_dir("cache")
    db = d / "decision-ledger.sqlite3"
    as_writer("t-host")
    for n in range(3):
        dl.append_decision(f"row {n}", "b", session="s", ts=ts_at(n), db=db)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE send_log (id INTEGER PRIMARY KEY, x TEXT)")
    con.execute("INSERT INTO send_log (x) VALUES ('kept')")
    con.commit()
    con.close()
    before = [(r["id"], r["content_hash"]) for r in dl.entries(db=db)]
    lh = meta(db, "ledger_hash")
    dl.append_decision("row 3", "b", session="s", ts=ts_at(3), db=db)
    con = sqlite3.connect(db)
    kept = con.execute("SELECT x FROM send_log").fetchall()
    con.close()
    ok("K1-rebuild-keeps-send-log", kept == [("kept",)], kept)
    for p in d.glob("decision-ledger.sqlite3*"):
        p.unlink()
    after = [(r["id"], r["content_hash"]) for r in dl.entries(db=db)]
    ok("K2-missing-cache-rebuilt", after[:3] == before and len(after) == 4, after)
    ok("K3-ledger-hash-recomputed", meta(db, "ledger_hash") not in (None, lh))
    con = sqlite3.connect(db)
    con.execute("PRAGMA user_version = 2")
    con.commit()
    con.close()
    n_lines = len(jsonl_lines(d / "ledger" / "t-host.jsonl"))
    try:
        dl.append_decision("x", "y", session="s", db=db)
        refused = False
    except dl.LedgerVersionError:
        refused = True
    ok(
        "K4-newer-schema-refused-before-the-line",
        refused and len(jsonl_lines(d / "ledger" / "t-host.jsonl")) == n_lines,
    )


def test_tamper_and_broken_line() -> None:
    d = case_dir("tamper")
    db = d / "decision-ledger.sqlite3"
    as_writer("t-host")
    dl.append_decision("a", "b", session="s", ts=ts_at(1), db=db)
    f = d / "ledger" / "t-host.jsonl"
    f.write_text(f.read_text(encoding="utf-8").replace('"b"', '"changed"'), encoding="utf-8")
    good, msg = dl.verify_ledger(db=db)
    ok("V1-edited-line-detected", not good and "LEDGER-ERR-001" in msg, msg)
    with f.open("a", encoding="utf-8") as fh:
        fh.write("{not json\n")
    try:
        dl.ensure_built(db)
        raised = False
    except dl.LedgerFormatError:
        raised = True
    ok("V2-broken-line-raises-format-error", raised)


# ---- one writer of decisions: no shipped code outside decision_ledger.py inserts rows by hand
def test_single_writer() -> None:
    vault = dl.VAULT
    roots = [vault / "AI-Agent", vault / "src", vault / "Private"]
    skip = ("platform-releases", "release-overlay", "__pycache__", "scratch", "fixtures")
    hits = []
    for root in roots:
        for p in root.rglob("*.py") if root.is_dir() else []:
            rel = p.relative_to(vault).as_posix()
            if p.name == "decision_ledger.py" or p.name.endswith("-tests.py") or any(s in rel for s in skip):
                continue
            if "INSERT INTO decisions" in p.read_text(encoding="utf-8", errors="replace"):
                hits.append(rel)
    ok("W1-no-insert-into-decisions-outside-the-module", hits == [], hits)



def test_vocabulary_check() -> None:
    """SHW-T15: the ledger and validate.py look in the tokenizer's cache as _vaultlib does, and never download."""
    checks = {"vaultlib": vaultlib.o200k_cached}
    checks |= {"ledger": dl._vocabulary_cached, "validate": validate._vocabulary_cached}
    name = hashlib.sha1(vaultlib._O200K_URL.encode()).hexdigest()
    published = {(m._VOCABULARY_FILE, m._VOCABULARY_SHA256) for m in (dl, validate)}
    ok("G1-both-copies-name-the-published-file", published == {(name, vaultlib._O200K_SHA256)}, published)
    real = vaultlib.default_tiktoken_cache_dir() / name
    d, env, sha = case_dir("vocabulary"), dict(os.environ), vaultlib._O200K_SHA256
    try:
        guard = vaultlib.ConnectionGuard()
        os.environ["TIKTOKEN_CACHE_DIR"] = str(d)
        fake = hashlib.sha256(b"ok-vocab").hexdigest()
        vaultlib._O200K_SHA256 = dl._VOCABULARY_SHA256 = validate._VOCABULARY_SHA256 = fake
        for case, content, want in (("missing", None, False), ("damaged", b"x", False), ("present", b"ok-vocab", True)):
            if content is not None:
                (d / name).write_bytes(content)
            got = {who: check() for who, check in checks.items()}
            ok(f"G2-{case}-file-same-answer-in-the-three", set(got.values()) == {want}, got)
        for who, check in checks.items():
            del os.environ["TIKTOKEN_CACHE_DIR"]
            check()
            folder = os.environ.get("TIKTOKEN_CACHE_DIR")
            ok(f"G3-{who}-names-its-folder-for-tiktoken", folder == str(vaultlib.default_tiktoken_cache_dir()), folder)
        os.environ["TIKTOKEN_CACHE_DIR"] = str(case_dir("vocabulary-empty"))
        started = time.perf_counter()
        ok("G4-without-the-vocabulary-the-estimate-comes-at-once",
           dl.tokens_of("x" * 40) == 10 and time.perf_counter() - started < 2, time.perf_counter() - started)
        rc, msg = validate.check_pl()
        ok("G5-validate-says-not-measured", rc == 1 and "not measured" in msg, (rc, msg))
        ok("G6-no-connection-in-any-of-these", guard.requests == [], guard.requests)
        run_count_with_the_variable_unset(real, guard)
    finally:
        vaultlib._O200K_SHA256 = dl._VOCABULARY_SHA256 = validate._VOCABULARY_SHA256 = sha
        os.environ.clear()
        os.environ.update(env)


def run_count_with_the_variable_unset(real: Path, guard: vaultlib.ConnectionGuard) -> None:
    """The file in the default folder and TIKTOKEN_CACHE_DIR unset: tiktoken alone would look elsewhere and download."""
    counts = {   # the program, and the start of what it prints when the count is a real one
        "G7-variable-unset-the-ledger-counts-without-a-connection":
            ("import decision_ledger as dl; print(dl.tokens_of('hello world, hello again'))", "5"),
        "G8-variable-unset-validate-counts-without-a-connection":
            ("import re, validate; print(re.sub('[0-9]+', 'N', validate.check_pl()[1]))", "pl: N tokens"),
    }
    if not real.is_file():
        for case in counts:
            print(f"SKIP {case}: {vaultlib.VOCABULARY_MISSING}")
        return
    home = case_dir("vocabulary-home")
    (home / "tiktoken").mkdir()
    shutil.copy(real, home / "tiktoken" / real.name)
    env = {k: v for k, v in os.environ.items() if k not in ("TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR")}
    env.update(XDG_CACHE_HOME=str(home), LOCALAPPDATA=str(home), TMPDIR=str(home))
    for case, (code, want) in counts.items():
        r = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, check=False, capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        ok(case, r.stdout.startswith(want) and guard.requests == [], (r.stdout, r.stderr[-200:], guard.requests))


# ---- the injection log and its archives
def injection_rows(d: Path) -> dict[str, list[object]]:
    """{file name: the `i` of its rows} for the live log and every archive in this folder."""
    return {f.name: [json.loads(x).get("i") for x in jsonl_lines(f)] for f in sorted(d.glob("injection-log*.jsonl"))}


def append_row(log: Path, i: int, cap: int) -> None:
    """The write of append_injection_log on a log of the test's own."""
    dl.rotate_injection_log(log, cap=cap)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "decision", "i": i}) + "\n")


def with_replace(stand_in: Callable[[Path, Path], object], run: Callable[[], object]) -> object:
    """`run` with another Path.replace; what it raised, or None."""
    real = Path.replace
    Path.replace = stand_in
    try:
        run()
    except CRASHES as e:
        return f"{type(e).__name__}: {e}"
    finally:
        Path.replace = real
    return None


def test_archives_of_one_day() -> None:
    """Three rotations on one day: each has an archive of its own, and every row is in some file."""
    d = case_dir("archives")
    log = d / "injection-log.jsonl"
    for i in range(14):
        append_row(log, i, 4)
    got = injection_rows(d)
    ok("INJ1-three-rotations-leave-every-row-in-a-file", sorted(sum(got.values(), [])) == list(range(14)), got)
    ok("INJ2-each-rotation-has-its-own-archive", sorted(map(len, got.values())) == [2, 4, 4, 4], got)


def test_archive_name_that_is_taken() -> None:
    """Another program makes its archive between this one's choice of a name and its move."""
    d = case_dir("archive-taken")
    log = d / "injection-log.jsonl"
    for i in range(4):
        append_row(log, i, 99)
    theirs: list[Path] = []
    real = Path.replace

    def other_first(source: Path, target: Path) -> object:
        for n in range(1, 9):
            name = f"injection-log.{dl._now()[:10]}{'' if n == 1 else f'-{n}'}.jsonl"
            try:
                with (d / name).open("x", encoding="utf-8") as fh:
                    fh.write('{"i":"theirs"}\n')
            except FileExistsError:
                continue
            theirs.append(d / name)
            break
        return real(source, target)

    raised = with_replace(other_first, lambda: append_row(log, 4, 4))
    got = injection_rows(d)
    ok("INJ3-the-other-archive-is-untouched", theirs and got.get(theirs[0].name) == ["theirs"], (raised, got))
    ours = sorted(i for rows in got.values() for i in rows if i != "theirs")
    ok("INJ4-and-no-row-of-ours-is-lost", ours == [0, 1, 2, 3, 4], (raised, got))


def test_archive_move_that_fails() -> None:
    """Windows refuses to move a file that another program has open: the row is written and the next append rotates."""
    d = case_dir("archive-refused")
    log = d / "injection-log.jsonl"
    for i in range(4):
        append_row(log, i, 99)

    def refused(source: Path, target: Path) -> object:
        raise PermissionError(errno.EACCES, "open in another program", str(source))

    raised = with_replace(refused, lambda: append_row(log, 4, 4))
    got = injection_rows(d)
    ok("INJ5-a-refused-move-stops-no-row", raised is None and got == {log.name: [0, 1, 2, 3, 4]}, (raised, got))
    append_row(log, 5, 4)
    got = injection_rows(d)
    ok("INJ6-the-next-append-rotates", got.pop(log.name) == [5] and list(got.values()) == [[0, 1, 2, 3, 4]], got)


ROTATOR = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import decision_ledger as dl
log, tag, n = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
print("ready", flush=True)
sys.stdin.readline()
for i in range(n):
    dl.rotate_injection_log(log, cap=20)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "decision", "i": f"{tag}-{i}"}) + "\\n")
"""


def test_two_programs_rotate_together() -> None:
    """Two programs that rotate one log at once never take the same archive (without a lock, on Linux and macOS)."""
    if os.name == "nt":  # an append in two steps loses rows there by itself, until the log has its lock
        return
    lost, broken = 0, []
    for n in range(5):
        d = case_dir(f"archive-race-{n}")
        args = [sys.executable, "-c", ROTATOR, str(HERE), str(d / "injection-log.jsonl")]
        pipes = {
            "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "text": True, "encoding": "utf-8", "errors": "replace",
        }
        procs = [subprocess.Popen([*args, tag, "400"], **pipes) for tag in "pq"]
        for p in procs:
            p.stdout.readline()
        for p in procs:
            p.stdin.write("go\n")
            p.stdin.flush()
        broken += [e for p in procs if (e := p.communicate()[1])]
        rows = {i for found in injection_rows(d).values() for i in found}
        lost += len({f"{t}-{i}" for t in "pq" for i in range(400)} - rows)
    ok("INJ7-two-programs-that-rotate-together-lose-no-row", (lost, broken) == (0, []), (lost, broken[:1]))


INJECTOR = """
import json, sys
from pathlib import Path
dl.VAULT, dl.INJECTION_LOG = Path(sys.argv[2]), Path(sys.argv[2]) / "injection-log.jsonl"
print("ready", flush=True)
sys.stdin.readline()
for i in range(40):
    dl.append_injection_log(sys.argv[3], "decision", 1, "declared", i=f"{sys.argv[3]}-{i}")
"""


def injected(d: Path, prelude: str, cap: int) -> tuple[list[object], int, list[str]]:
    """Two processes, 40 rows each through append_injection_log: the rows that are there, how many lines are broken, and
    what the two said on stderr."""
    (d / "AI-Agent").mkdir()
    baseline = json.dumps({"metrics": {"s16_max_log_lines": cap}})
    (d / "AI-Agent" / "g06_baseline.json").write_text(baseline, encoding="utf-8")
    first = json.dumps({"kind": dl.STATIC_CHILDHOOD_KIND, "i": "first"})
    (d / "injection-log.jsonl").write_text(first + "\n", encoding="utf-8")
    pipes = {
        "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
        "text": True, "encoding": "utf-8", "errors": "replace",
    }
    args = [sys.executable, "-c", prelude + INJECTOR, str(HERE), str(d)]
    procs = [subprocess.Popen([*args, tag], **pipes) for tag in "pq"]
    for p in procs:
        p.stdout.readline()
    for p in procs:
        p.stdin.write("go\n")
        p.stdin.flush()
    said = [e for p in procs if (e := p.communicate(timeout=300)[1])]
    rows, broken = [], 0
    for f in d.glob("injection-log*.jsonl"):
        for x in jsonl_lines(f):
            try:
                rows.append(json.loads(x)["i"])
            except ValueError:
                broken += 1
    return [i for i in rows if i != "first"], broken, said


def test_injection_log_with_two_programs() -> None:
    """80 rows from two programs are all there, once each: in one log, and over the archives of a small cap."""
    want = sorted(f"{t}-{i}" for t in "pq" for i in range(40))
    for name, cap in (("INJ8-two-programs-lose-no-row", 999), ("INJ9-nor-while-the-log-rotates", 10)):
        rows, broken, said = injected(case_dir(name), WINDOWS if os.name == "nt" else TWO_STEPS, cap)
        ok(name, sorted(rows) == want and not broken and not said, (len(rows), len(set(rows)), broken, said[:1]))


def test_injection_lock_is_taken_once() -> None:
    """An append that rotates does not wait for the lock that it holds, and the rotation works when called alone."""
    d = case_dir("injection-once")
    (d / "AI-Agent").mkdir()
    (d / "AI-Agent" / "g06_baseline.json").write_text('{"metrics": {"s16_max_log_lines": 2}}', encoding="utf-8")
    saved = {k: getattr(dl, k) for k in ("VAULT", "INJECTION_LOG", "_INJECTION_LOCK_LIMIT")}
    dl.VAULT, dl.INJECTION_LOG, dl._INJECTION_LOCK_LIMIT = d, d / "injection-log.jsonl", 0.2
    raised = None
    try:
        for i in range(3):
            dl.append_injection_log("s", "decision", 1, "declared", i=i)
        alone = dl.rotate_injection_log(dl.INJECTION_LOG, cap=1)
    except OSError as e:
        raised = e
    finally:
        for k, v in saved.items():
            setattr(dl, k, v)
    got = injection_rows(d)
    kept = not raised and sorted(sum(got.values(), [])) == [0, 1, 2]
    ok("INJ10-a-rotating-append-does-not-wait-for-itself", kept, (raised, got))
    ok("INJ11-the-rotation-alone-works", raised is None and got.get(alone.name) == [2], (raised, got))
    ok("INJ12-the-lock-file-stays", (d / "injection-log.jsonl.lock").is_file(), sorted(p.name for p in d.iterdir()))


HELD = """
import errno, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import decision_ledger as dl
import file_lock as fl
dl.INJECTION_LOG, dl._INJECTION_LOCK_LIMIT = Path(sys.argv[2]), 0.3
def cannot_lock(fd):
    raise OSError(errno.ENOLCK, "no locks here")
if sys.argv[3] == "cannot":
    fl._try_lock = cannot_lock
dl.append_injection_log("s", "decision", 1, "declared", i=1)
"""


def test_injection_log_whose_lock_stays_held() -> None:
    """A program that cannot get the lock ends with an error that names the log, and writes nothing. On a drive that
    cannot lock it says so in one line and writes as it did before."""
    d = case_dir("injection-held")
    log = d / "injection-log.jsonl"

    def run(lock: str) -> tuple[int, list[str]]:
        args = [sys.executable, "-c", HELD, str(HERE), str(log), lock]
        r = subprocess.run(args, check=False, capture_output=True, text=True, encoding="utf-8", timeout=120)
        return r.returncode, r.stderr.strip().splitlines() or [""]

    with fl.locked(d / "injection-log.jsonl.lock"):
        code, said = run("held")
    plain = "injection-log.jsonl is still locked" in said[-1] and "nothing was written" in said[-1]
    ok("INJ13-a-held-lock-is-an-error-that-names-the-log", code and plain and not log.exists(), (code, said[-1]))
    code, said = run("cannot")
    one = len(said) == 1 and "without a lock" in said[0] and injection_rows(d) == {log.name: [1]}
    ok("INJ14-a-drive-without-locks-is-said-in-one-line", code == 0 and one, (code, said[-3:]))


def test_no_pread() -> None:
    """Windows has no os.pread: an append to a file without its last newline must still work there."""
    f = case_dir("no-pread") / "w.jsonl"
    f.write_bytes(b'{"a":1}')
    saved = getattr(os, "pread", None)
    if saved is not None:
        del os.pread
    try:
        fl.write_line(f, '{"b":2}\n')
        got = f.read_bytes()
    except AttributeError as e:
        got = repr(e).encode()
    finally:
        if saved is not None:
            os.pread = saved
    ok("N1-append-without-pread", got == b'{"a":1}\n{"b":2}\n', got)

for _t in (
    test_archives_of_one_day,
    test_archive_name_that_is_taken,
    test_archive_move_that_fails,
    test_two_programs_rotate_together,
    test_injection_log_with_two_programs,
    test_injection_lock_is_taken_once,
    test_injection_log_whose_lock_stays_held,
    test_no_pread,
    test_paths_and_writer,
    test_two_machines,
    test_two_processes,
    test_two_processes_on_windows,
    test_flock_is_needed,
    test_windows_lock,
    test_windows_lock_that_stays_held,
    test_ensure_built_race,
    test_legacy_and_tombstones,
    test_release_seed_beside_legacy,
    test_ambiguous_prefix,
    test_cache,
    test_tamper_and_broken_line,
    test_single_writer,
    test_vocabulary_check,
):
    try:
        _t()
    except CRASHES as _e:  # a test that crashes is reported as one failure and the run goes on
        ok(f"{_t.__name__}-crashed", False, f"{type(_e).__name__}: {_e}")

FAILS = [t for t in T if not t[1]]
for name, cond, got in T:
    print(("PASS" if cond else "FAIL") + f" {name}" + (f" [{str(got)[:300]}]" if not cond else ""))
print(f"LEDGER-TESTS {len(T) - len(FAILS)}/{len(T)}")
if FAILS:
    raise SystemExit(1)
