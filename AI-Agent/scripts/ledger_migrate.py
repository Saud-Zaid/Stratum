# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""ledger_migrate.py - move the decision ledger from the old SQLite file to the JSONL files (S19a, T-1).

The ledger's source is AI-Agent/state/ledger/<writer>.jsonl; decision-ledger.sqlite3 is a local cache outside git.

Usage:  ledger_migrate.py [--db PATH] [--merge | --check | --untrack]
  (none)     write every SQLite row to ledger/legacy.jsonl with its old id as legacy_id; refuses when
             legacy.jsonl exists or the SQLite file is already a cache of the JSONL files
  --merge    append to this writer's file the SQLite rows whose content_hash is in no JSONL file (rows another
             session wrote into the old SQLite during the cutover); running it again adds nothing
  --check    report the row counts and the first mismatch between the SQLite rows and the JSONL rows; changes nothing
  --untrack  git rm --cached decision-ledger.sqlite3 and operations.sqlite3 (the files stay on disk) and add their
             ignore lines to .gitignore when missing; running it again changes nothing
  --db PATH  the SQLite ledger (default AI-Agent/state/decision-ledger.sqlite3)
Output: LEDGER-MIGRATE lines. Exit 0 done or clean, 1 refused or a mismatch, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "schema"))
import decision_ledger as dl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import run_git, sqlite_ro_uri

OPERATIONS = "operations.sqlite3"
IGNORE_LINES = ("AI-Agent/state/decision-ledger.sqlite3*", "AI-Agent/state/operations.sqlite3*")


def sqlite_rows(db: Path) -> list[dict]:
    """The decisions rows of a SQLite ledger as it is on disk, in id order (no rebuild first)."""
    if not db.is_file():
        return []
    con = sqlite3.connect(sqlite_ro_uri(db), uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='decisions'").fetchone():
            return []
        cur = con.execute(f"SELECT id, {', '.join(dl.LINE_FIELDS)} FROM decisions ORDER BY id")
        return [dict(zip(("id", *dl.LINE_FIELDS), r)) for r in cur]
    finally:
        con.close()


def jsonl_hashes(folder: Path) -> dict[str, str]:
    """{content_hash: file name} over every JSONL file of the ledger folder."""
    out = {}
    for f in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.setdefault(json.loads(line)["content_hash"], f.name)
    return out


def is_cache(db: Path) -> bool:
    """True when the SQLite file was built from the JSONL files (its meta holds the fingerprint)."""
    con = sqlite3.connect(sqlite_ro_uri(db), uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return False
        return con.execute("SELECT 1 FROM meta WHERE key LIKE 'jsonl%'").fetchone() is not None
    finally:
        con.close()


def migrate(db: Path) -> int:
    """The default mode: SQLite rows to legacy.jsonl, once."""
    legacy = dl.ledger_dir(db) / dl.LEGACY_FILE
    if legacy.exists():
        print(f"LEDGER-MIGRATE refused: {legacy} exists, the legacy rows were migrated already (see --check)")
        return 1
    if not db.is_file() or is_cache(db):
        print(f"LEDGER-MIGRATE refused: {db} is no old-format ledger (missing, or already a cache of the JSONL files)")
        return 1
    n = dl.migrate_legacy(db)
    print(f"LEDGER-MIGRATE migrated {n} rows to {legacy} (legacy ids kept); the cache is rebuilt on the next open")
    return 0


def merge(db: Path) -> int:
    """--merge: SQLite rows whose content_hash is in no JSONL file go to this writer's file."""
    folder = dl.ledger_dir(db)
    if not (folder / dl.LEGACY_FILE).exists() and db.is_file() and not is_cache(db):
        print("LEDGER-MIGRATE refused: no legacy.jsonl yet; run the default migration first")
        return 1
    known = jsonl_hashes(folder)
    late = [r for r in sqlite_rows(db) if r["content_hash"] not in known]  # read before any rebuild drops them
    seen = set()
    for r in late:
        if r["content_hash"] in seen:
            continue
        seen.add(r["content_hash"])
        dl.append_row({k: r[k] for k in dl.LINE_FIELDS}, db=db)
        print(f"LEDGER-MIGRATE merged {r['content_hash'][: dl.REF_LEN]} (old id {r['id']}) {r['title'][:60]}")
    print(f"LEDGER-MIGRATE merge: {len(seen)} rows added to {folder / (dl.writer_id() + '.jsonl')}")
    return 0


def check(db: Path) -> int:
    """--check: counts and the first mismatch; changes nothing."""
    folder = dl.ledger_dir(db)
    rows = sqlite_rows(db)
    known = jsonl_hashes(folder)
    in_sqlite = {r["content_hash"] for r in rows}
    lines = sum(1 for f in folder.glob("*.jsonl") for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
    print(f"LEDGER-MIGRATE check: sqlite rows={len(rows)} jsonl rows={lines} files={len(set(known.values()))}")
    late = [r for r in rows if r["content_hash"] not in known]
    behind = [h for h in known if h not in in_sqlite]
    if late:
        r = late[0]
        print(
            f"LEDGER-MIGRATE mismatch: {len(late)} SQLite rows are in no JSONL file, first "
            f"{r['content_hash'][: dl.REF_LEN]} (id {r['id']}) {r['title'][:60]}; run --merge"
        )
    if behind:
        print(
            f"LEDGER-MIGRATE mismatch: {len(behind)} JSONL rows are not in the SQLite cache, first "
            f"{behind[0][: dl.REF_LEN]} in {known[behind[0]]}; the next open rebuilds the cache"
        )
    if late or behind:
        return 1
    print("LEDGER-MIGRATE check: clean")
    return 0


def untrack(db: Path) -> int:
    """--untrack: both SQLite files leave the git index and get their ignore lines."""
    top = run_git(db.parent, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        print(f"LEDGER-MIGRATE refused: {db.parent} is not in a git repository")
        return 1
    repo = Path(top.stdout.strip())
    files = [p.resolve().relative_to(repo.resolve()).as_posix() for p in (db, db.parent / OPERATIONS)]
    r = run_git(repo, "rm", "--cached", "--ignore-unmatch", "-q", "--", *files)
    if r.returncode != 0:
        print(f"LEDGER-MIGRATE refused: git rm --cached failed: {r.stderr.strip()}")
        return 1
    ignore = repo / ".gitignore"
    have = ignore.read_text(encoding="utf-8").splitlines() if ignore.is_file() else []
    add = [ln for ln in IGNORE_LINES if ln not in have]
    if add:
        text = ignore.read_text(encoding="utf-8") if ignore.is_file() else ""
        sep = "" if not text or text.endswith("\n") else "\n"
        note = "# the decision ledger and the operations store are local caches (S19a, T-1)\n"
        ignore.write_text(text + sep + note + "\n".join(add) + "\n", encoding="utf-8")
    print(f"LEDGER-MIGRATE untracked {', '.join(files)} (files kept on disk); .gitignore +{len(add)} lines; commit it")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parses the mode and runs it."""
    ap = argparse.ArgumentParser(
        prog="ledger_migrate.py",
        description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 2)[2],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", help="add SQLite rows that are in no JSONL file")
    mode.add_argument("--check", action="store_true", help="report counts and the first mismatch; change nothing")
    mode.add_argument("--untrack", action="store_true", help="git rm --cached both SQLite files")
    ap.add_argument("--db", type=Path, default=dl.LEDGER_PATH, help="the SQLite ledger")
    a = ap.parse_args(argv)
    db = a.db.resolve()
    if a.merge:
        return merge(db)
    if a.check:
        return check(db)
    if a.untrack:
        return untrack(db)
    return migrate(db)


if __name__ == "__main__":
    sys.exit(main())
