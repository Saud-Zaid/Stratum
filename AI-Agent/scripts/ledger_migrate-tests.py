# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for ledger_migrate.py (S19a, T-1): the old SQLite ledger to legacy.jsonl, --merge, --check, --untrack.

The migration runs on a copy of this vault's own ledger in a temp folder; the live ledger is only read.
Usage: ledger_migrate-tests"""

from __future__ import annotations

import atexit
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VAULT = HERE.parents[1]
TOOL = HERE / "ledger_migrate.py"
sys.path.insert(0, str(VAULT / "AI-Agent" / "schema"))
import decision_ledger as dl

sys.path.insert(0, str(HERE))
from _vaultlib import rmtree_force, scrub_git_env

scrub_git_env()  # a hook's GIT_DIR and GIT_INDEX_FILE must not reach the temp repositories

T: list[tuple[str, bool, object]] = []
TMP = Path(tempfile.mkdtemp(prefix="ledger-migrate-tests-"))
atexit.register(rmtree_force, TMP)  # the copied ledger is about 91 MB; /tmp is a RAM disk on some machines
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
CRASHES = (AttributeError, TypeError, ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError)


def ok(name: str, cond: object, got: object = "") -> None:
    T.append((name, bool(cond), got))


def run(*args: str, writer: str = "merge-host") -> tuple[int, str]:
    env = dict(GIT_ENV, STRATUM_LEDGER_WRITER=writer, PYTHONUTF8="1")
    r = subprocess.run(
        [sys.executable, str(TOOL), *args], capture_output=True, text=True, encoding="utf-8", env=env, check=False
    )
    return r.returncode, r.stdout + r.stderr


def copy_real_ledger(dest: Path) -> None:
    """A copy of this vault's ledger as an old-format file: rows and ids as they are, no JSONL fingerprint."""
    dl.ensure_built()
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(dl.LEDGER_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    out = sqlite3.connect(dest)
    src.backup(out)
    src.close()
    out.execute("DELETE FROM meta WHERE key LIKE 'jsonl%'")
    out.commit()
    out.close()


def sqlite_rows(db: Path) -> list[tuple[int, str]]:
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT id, content_hash FROM decisions ORDER BY id").fetchall()
    finally:
        con.close()


def old_style_insert(db: Path, title: str) -> str:
    """A row another session wrote into the old SQLite during the cutover, with the old code."""
    ts, body = "2026-12-19T12:00:00+00:00", "written by the old code"
    h = dl._row_hash(ts, "old", "decision", title, body, 5, "active")
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO decisions (ts, session, kind, title, body, tokens_billed, status, content_hash)"
        " VALUES (?, 'old', 'decision', ?, ?, 5, 'active', ?)",
        (ts, title, body, h),
    )
    con.commit()
    con.close()
    return h


def test_migrate_real_copy() -> Path:
    db = TMP / "v" / "AI-Agent" / "state" / "decision-ledger.sqlite3"
    copy_real_ledger(db)
    want = sqlite_rows(db)
    rc, out = run("--db", str(db))
    legacy = db.parent / "ledger" / "legacy.jsonl"
    lines = [json.loads(ln) for ln in legacy.read_text(encoding="utf-8").splitlines() if ln.strip()]
    ok("G1-migrate-exit-0", rc == 0, out[-300:])
    ok("G2-same-row-count", len(lines) == len(want) > 0, (len(lines), len(want)))
    ok("G3-same-hash-set", {x["content_hash"] for x in lines} == {h for _, h in want})
    ok("G4-legacy-ids-kept", [x["legacy_id"] for x in lines] == [i for i, _ in want])
    rc, out = run("--db", str(db), "--check")
    ok("G5-check-clean", rc == 0 and "clean" in out, out[-300:])
    rc, out = run("--db", str(db))
    ok("G6-second-run-refuses", rc == 1 and "refused" in out and legacy.is_file(), out[-300:])
    return db


def test_merge(db: Path) -> None:
    h = old_style_insert(db, "late row")
    rc, out = run("--db", str(db), "--check")
    ok("H1-check-sees-the-late-row", rc == 1 and h[:12] in out, out[-300:])
    rc, out = run("--db", str(db), "--merge")
    mine = db.parent / "ledger" / "merge-host.jsonl"
    lines = (
        [json.loads(ln) for ln in mine.read_text(encoding="utf-8").splitlines() if ln.strip()] if mine.is_file() else []
    )
    ok("H2-merge-adds-exactly-that-row", rc == 0 and [x["content_hash"] for x in lines] == [h], (out[-300:], lines))
    ok("H3-merged-row-has-no-legacy-id", lines and "legacy_id" not in lines[0] and lines[0]["writer"] == "merge-host")
    rc, out = run("--db", str(db), "--merge")
    ok("H4-merge-is-idempotent", rc == 0 and len(mine.read_text(encoding="utf-8").splitlines()) == 1, out[-300:])
    rc, out = run("--db", str(db), "--check")
    ok("H5-check-clean-after-merge", rc == 0 and "clean" in out, out[-300:])


def test_untrack() -> None:
    repo = TMP / "repo"
    state = repo / "AI-Agent" / "state"
    state.mkdir(parents=True)
    for name in ("decision-ledger.sqlite3", "operations.sqlite3"):
        (state / name).write_bytes(b"SQLite format 3\x00")
    g = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*g, "init", "-q"], env=GIT_ENV, check=True)
    subprocess.run([*g, "add", "-A"], env=GIT_ENV, check=True)
    subprocess.run([*g, "commit", "-q", "-m", "x"], env=GIT_ENV, check=True)
    rc, out = run("--db", str(state / "decision-ledger.sqlite3"), "--untrack")
    tracked = subprocess.run(
        [*g, "ls-files"], env=GIT_ENV, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    ).stdout
    ok("U1-untrack-exit-0", rc == 0, out[-300:])
    ok("U2-both-files-leave-the-index", "sqlite3" not in tracked, tracked)
    ok(
        "U3-files-stay-on-disk",
        (state / "decision-ledger.sqlite3").is_file() and (state / "operations.sqlite3").is_file(),
    )
    rc, out = run("--db", str(state / "decision-ledger.sqlite3"), "--untrack")
    ok("U4-untrack-is-idempotent", rc == 0, out[-300:])


def test_help() -> None:
    rc, out = run("--help")
    ok("X1-help", rc == 0 and "--merge" in out and "--untrack" in out and "--check" in out, out[:300])
    rc, out = run("--bogus")
    ok("X2-unknown-option-exit-2", rc == 2, out[-200:])


for _t in (test_help, test_untrack):
    try:
        _t()
    except CRASHES as _e:  # a test that crashes is reported as one failure and the run goes on
        ok(f"{_t.__name__}-crashed", False, f"{type(_e).__name__}: {_e}")
try:
    test_merge(test_migrate_real_copy())
except CRASHES as _e:
    ok("test_migrate_and_merge-crashed", False, f"{type(_e).__name__}: {_e}")

FAILS = [t for t in T if not t[1]]
for name, cond, got in T:
    print(("PASS" if cond else "FAIL") + f" {name}" + (f" [{str(got)[:300]}]" if not cond else ""))
print(f"LEDGER-MIGRATE-TESTS {len(T) - len(FAILS)}/{len(T)}")
if FAILS:
    raise SystemExit(1)
