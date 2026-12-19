# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""restore_pre_upgrade.py — put back what upgrade_core.py changed, from the backup it made first.

Usage: python AI-Agent/scripts/restore_pre_upgrade.py [--list] [--from BACKUP.zip] [--yes]

Without --from the newest backup in .vault-release/backups/ is used. Every file in the backup is checked against the hash the
backup recorded before it is written back; files the upgrade added are removed; `installed.json` goes back too, so the tree
is again exactly the release it was. Exit code: 0 restored, 1 refused (damaged backup or nothing to restore), 2 bad arguments.
Standard library only.

A backup made by this engine also holds the SQLite files of AI-Agent/state. When the vault had no JSONL ledger
folder before the upgrade, the restore moves the folder aside to .vault-release/undone-ledger/ (the rows written
since stay there) and removes the ledger lock. A backup from an engine before that holds no SQLite file: the ledger
cache is then rebuilt in its old format from legacy.jsonl, which keeps every old row with its id. If the upgrade's
untrack commit took the SQLite files out of git, the restore stops first and prints the one git revert command that
puts them back.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_files import LEDGER_DIR, STATE_DIR  # noqa: E402
from upgrade_core import EXECUTABLE_FILES, RELEASE_DIR, UpgradeError, safe_rel, write_atomic  # noqa: E402

LEDGER_DB = STATE_DIR + "/decision-ledger.sqlite3"


def backups(root: Path) -> list[Path]:
    d = root / RELEASE_DIR / "backups"
    return sorted(d.glob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name)) if d.is_dir() else []


def executables(root: Path, payload: dict) -> set:
    """The files to restore with their exec bit: the fixed three, and every file the manifest being restored (or else
    the tree's) marks "mode": "755" (S14 M41)."""
    raw = payload.get("release_manifest.json")
    f = root / "release_manifest.json"
    try:
        files = json.loads(raw if raw is not None else f.read_bytes()).get("files", {})
    except (OSError, ValueError):
        files = {}
    return set(EXECUTABLE_FILES) | {rel for rel, e in files.items() if isinstance(e, dict) and e.get("mode") == "755"}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(root), "-c", "core.quotepath=off", *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def ledger_is_new(meta: dict) -> bool:
    """The upgrade introduced the JSONL ledger folder: the backup says the vault had none; a backup that does not say
    has the release seed file among its added files."""
    return not meta.get("ledger_folder", LEDGER_DIR + "/release.jsonl" not in meta["added"])


def untracked_by_git(root: Path) -> str:
    """The short id of the commit that took the ledger SQLite file out of git (ledger_migrate.py --untrack), or ''
    when git still has it, or there is no git or no such commit."""
    if not (root / ".git").exists() or _git(root, "cat-file", "-e", f"HEAD:{LEDGER_DB}").returncode == 0:
        return ""
    return _git(root, "log", "-1", "--format=%h", "--diff-filter=D", "--", LEDGER_DB).stdout.strip()


REBUILD = (
    "import sys; sys.path.insert(0, sys.argv[1]); import decision_ledger; "
    "print(decision_ledger.restore_old_cache(sys.argv[2]))"
)


def rebuild_old_cache(root: Path, meta: dict, payload: dict, out: Callable[[str], object]) -> bool:
    """A backup from an engine before this one holds no ledger file: rebuild the old cache from legacy.jsonl. The ledger
    module is the one writer of decisions, so it runs in its own interpreter (this script stays standard-library only,
    and the restore that follows replaces the module with the old release's copy). False when that failed."""
    if not ledger_is_new(meta) or LEDGER_DB in payload or not (root / LEDGER_DIR / "legacy.jsonl").is_file():
        return True
    schema = Path(__file__).resolve().parents[1] / "schema"
    cmd = [sys.executable, "-c", REBUILD, str(schema), str(root / LEDGER_DB)]
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        why = done.stderr.strip()[-200:]
        out(f"RESTORE refused: the old ledger cache could not be rebuilt ({why}); nothing was changed")
        return False
    out(f"  REBUILT  {LEDGER_DB}  ({done.stdout.strip()} rows, old format, from legacy.jsonl)")
    return True


def ledger_ready(root: Path, meta: dict, payload: dict, out: Callable[[str], object]) -> bool:
    """The ledger checks that come before any write. False, with the reason printed, stops the restore."""
    gone = untracked_by_git(root) if ledger_is_new(meta) else ""
    if gone:  # the release being restored checks the committed ledger file on every commit; it fails with none in HEAD
        out(f"RESTORE stopped: commit {gone} took the ledger files out of git, and {meta['version_before']} needs"
            " them there to commit.\n"
            f"  In a tree with no uncommitted changes, run:  git revert --no-edit {gone}\n"
            "  then run this restore again. Nothing was changed.")
        return False
    return rebuild_old_cache(root, meta, payload, out)


def undo_ledger(root: Path, zpath: Path, meta: dict, payload: dict, out: Callable[[str], object]) -> None:
    """The ledger part of a restore, when the upgrade introduced the JSONL ledger folder."""
    if not ledger_is_new(meta):
        return
    folder, db = root / LEDGER_DIR, root / LEDGER_DB
    for p in sorted((root / STATE_DIR).glob("*.sqlite3*")):
        if p.name.endswith(("-wal", "-shm", ".lock")):
            p.unlink()
    if folder.is_dir():
        dest = root / RELEASE_DIR / "undone-ledger" / f"{zpath.stem}-{time.strftime('%Y%m%dT%H%M%S')}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(dest))
        where = dest.relative_to(root).as_posix()
        out(f"  MOVED    {LEDGER_DIR}  ->  {where}  (rows written since the upgrade stay there)")


def restore(root: Path, zpath: Path, out=print) -> int:
    try:
        with zipfile.ZipFile(zpath) as zf:   # closed before anything is written: Windows cannot replace a file that is still open
            meta = json.loads(zf.read("backup.json").decode("utf-8"))
            assert meta["format"] == 1
            payload = {}
            for rel, h in meta["files"].items():
                data = zf.read(f"files/{safe_rel(rel)}")
                if hashlib.sha256(data).hexdigest() != h:
                    out(f"RESTORE refused: {rel} in the backup does not match its recorded hash; nothing was changed")
                    return 1
                payload[rel] = data
            added = [safe_rel(a) for a in meta["added"]]
    except (OSError, KeyError, ValueError, AssertionError, zipfile.BadZipFile, UpgradeError) as e:
        out(f"RESTORE refused: unreadable backup {zpath.name}: {e.__class__.__name__}: {e}")
        return 1
    if not ledger_ready(root, meta, payload, out):
        return 1
    execs = executables(root, payload)
    for rel, data in payload.items():
        write_atomic(root / rel, data, executable=rel in execs)
        out(f"  RESTORED {rel}")
        if rel.endswith(".sqlite3"):   # a journal left by the upgraded release would be replayed onto the restored file
            for side in ("-wal", "-shm"):
                (root / (rel + side)).unlink(missing_ok=True)
    for rel in added:
        f = root / rel
        if f.is_file():
            f.unlink()
            out(f"  REMOVED  {rel}  (added by the upgrade)")
    undo_ledger(root, zpath, meta, payload, out)
    out(f"RESTORE done: back to {meta['version_before']} from {zpath.name}")
    return 0


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    text = (__doc__ or "").strip()
    ap = argparse.ArgumentParser(prog="restore_pre_upgrade", description=text,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="list the backups, oldest first, and restore nothing")
    ap.add_argument("--from", dest="source", default="", help="the backup zip to restore (default: the newest)")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = ap.parse_args(argv)
    root = Path(os.environ.get("VAULT") or Path(__file__).resolve().parents[2])
    found = backups(root)
    if args.list:
        for b in found:
            print(b.relative_to(root).as_posix())
        print(f"RESTORE {len(found)} backup(s)")
        return 0
    target = Path(args.source) if args.source else (found[-1] if found else None)
    if not target or not target.is_file():
        print("restore_pre_upgrade: no backup to restore", file=sys.stderr)
        return 1
    if not args.yes and sys.stdin.isatty() and input(f"Restore {target.name}? [y/N] ").strip().lower() != "y":
        print("RESTORE cancelled")
        return 1
    return restore(root, target)


if __name__ == "__main__":
    sys.exit(main())
