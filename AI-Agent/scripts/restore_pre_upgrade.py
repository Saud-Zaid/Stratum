# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""restore_pre_upgrade.py — put back what upgrade_core.py changed, from the backup it made first.

Usage: python AI-Agent/scripts/restore_pre_upgrade.py [--list] [--from BACKUP.zip] [--yes]

Without --from the newest backup in .vault-release/backups/ is used. Every file in the backup is checked against the hash the
backup recorded before it is written back; files the upgrade added are removed; `installed.json` goes back too. When
an update's backup holds no `.vault-release/installed.json` (a vault installed from a zip has none before its first
update), the one the update wrote is removed before the first file is written back. So the tree is again exactly the
release it was. An update's backup is one that holds `release_manifest.json`; a blueprint's does not, and restoring it
leaves the record alone.
Exit code: 0 restored, 1 refused (damaged backup, nothing to restore, or git could not take the ledger back), 2 bad
arguments. Standard library only.

A backup made by this engine also holds the SQLite files of AI-Agent/state. When the vault had no JSONL ledger
folder before the upgrade, the restore moves the folder aside to .vault-release/undone-ledger/ (the rows written
since stay there) and removes the ledger lock. A backup from an engine before that holds no SQLite file: the ledger
cache is then rebuilt in its old format from legacy.jsonl, which keeps every old row with its id.

If `ledger_migrate.py --untrack` took the SQLite files out of git, the same call puts them back, with one commit that
holds only those files and runs no hook. It is made before any other file is written, so when git cannot make it,
nothing is restored and the call can be run again. An untrack that was never committed needs no commit: the two entries
go back into the index. What you staged or edited is left as it is. Git needs a name and an email for the commit.

When the vault has local files (`privacy: local`) and the release it goes back to does not know that value, one line
says so before anything changes and again at the end. It stops nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_files import INSTALLED, LEDGER_DIR, STATE_DIR  # noqa: E402
from upgrade_core import EXECUTABLE_FILES, MANIFEST_NAME, RELEASE_DIR, UpgradeError, safe_rel, write_atomic  # noqa: E402

LEDGER_DB = STATE_DIR + "/decision-ledger.sqlite3"
LEDGER_FILES = (LEDGER_DB, STATE_DIR + "/operations.sqlite3")   # what ledger_migrate.py --untrack takes out of git
PRIVACY_TOOL = "AI-Agent/scripts/privacy_local.py"
LOCAL_FILES = (
    "{} marked privacy: local. The release you are going back to does not know that value. Leave them where they are: "
    "a note that you rename, move or mark after this goes up with the next backup. Or do not push until you update "
    "again."
)
LEDGER_COMMIT = "restore: the ledger files back in git (undo of ledger_migrate.py --untrack)"


def backups(root: Path) -> list[Path]:
    d = root / RELEASE_DIR / "backups"
    return sorted(d.glob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name)) if d.is_dir() else []


def executables(root: Path, payload: dict) -> set:
    """The files to restore with their exec bit: the fixed three, and every file the manifest being restored (or else
    the tree's) marks "mode": "755" (S14 M41)."""
    files = manifest_files(root, payload)
    return set(EXECUTABLE_FILES) | {rel for rel, e in files.items() if isinstance(e, dict) and e.get("mode") == "755"}


def manifest_files(root: Path, payload: dict) -> dict:
    """The files that the manifest being restored names, or else the tree's."""
    raw = payload.get("release_manifest.json")
    f = root / "release_manifest.json"
    try:
        return json.loads(raw if raw is not None else f.read_bytes()).get("files", {})
    except (OSError, ValueError):
        return {}


def local_files_line(root: Path, payload: dict) -> str:
    """The warning on local files (SHW-T05), or nothing. Read before the first change: the restore may remove the tool
    that reads the list. Only an update's backup goes back to another release, and a release that has the tool knows the
    value. A list that cannot be read gives the line without a number: one line too many is better than a note that
    goes up."""
    if MANIFEST_NAME not in payload or PRIVACY_TOOL in payload or PRIVACY_TOOL in manifest_files(root, payload):
        return ""
    count = local_file_count(root)
    if count is None:
        return LOCAL_FILES.format("Some notes here may be")
    if not count:
        return ""
    return LOCAL_FILES.format("1 note here is" if count == 1 else f"{count} notes here are")


class GitError(Exception):
    """A git step of the ledger failed; the message is the first line git printed."""


def _git(root: Path, *args: str, env: dict | None = None, data: bytes | None = None) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(root), "-c", "core.quotepath=off", *args]
    done = subprocess.run(cmd, capture_output=True, input=data, env=env, check=False)
    out, err = (b.decode("utf-8", errors="replace") for b in (done.stdout, done.stderr))
    return subprocess.CompletedProcess(cmd, done.returncode, out, err)


def _need(root: Path, *args: str, env: dict | None = None, data: bytes | None = None) -> str:
    """The stripped output of a git command that must work."""
    done = _git(root, *args, env=env, data=data)
    if done.returncode:
        raise GitError((done.stderr.strip().splitlines() or [f"git {args[0]} failed"])[0])
    return done.stdout.strip()


def ledger_is_new(meta: dict) -> bool:
    """The upgrade introduced the JSONL ledger folder: the backup says the vault had none; a backup that does not say
    has the release seed file among its added files."""
    return not meta.get("ledger_folder", LEDGER_DIR + "/release.jsonl" not in meta["added"])


def _tree_entries(root: Path, rev: str, paths: list[str]) -> dict:
    """{path: (mode, blob)} of those of `paths` that the commit `rev` holds."""
    found = {}
    for line in _git(root, "ls-tree", rev, "--", *paths).stdout.splitlines() if paths else []:
        info, path = line.split("\t", 1)
        mode, _kind, blob = info.split()
        found[path] = (mode, blob)
    return found


def untracked_ledger(root: Path) -> tuple[bool, dict]:
    """(committed, {path: (mode, blob)}): the ledger files that `ledger_migrate.py --untrack` took out of git, as git
    had them before. Empty when git still has them, or there is no git. committed is False while the removal is only
    staged."""
    if not (root / ".git").exists():
        return False, {}
    if _git(root, "cat-file", "-e", f"HEAD:{LEDGER_DB}").returncode == 0:
        staged = _git(root, "diff", "--cached", "--name-only", "--diff-filter=D", "--", *LEDGER_FILES)
        return False, _tree_entries(root, "HEAD", staged.stdout.split())
    commit = _git(root, "log", "-1", "--format=%H", "--diff-filter=D", "--", LEDGER_DB).stdout.strip()
    return True, _tree_entries(root, f"{commit}^", list(LEDGER_FILES)) if commit else {}


def git_can_commit(root: Path, out: Callable[[str], object]) -> bool:
    """The two things the ledger commit needs, asked before anything is written."""
    if _git(root, "var", "GIT_COMMITTER_IDENT").returncode:
        out('RESTORE refused: git has no name and email to commit the ledger files with. Set them:\n'
            '  git config user.name "Your Name"\n  git config user.email "you@example.com"\n'
            "  nothing was changed; run this again.")
        return False
    lock = root / _git(root, "rev-parse", "--git-path", "index.lock").stdout.strip()
    if lock.exists():
        out(f"RESTORE refused: another git program is at work ({lock} exists); nothing was changed; run this again"
            " when it has ended.")
        return False
    return True


def _put_entries(root: Path, entries: dict, env: dict | None = None) -> None:
    args = [a for path, (mode, blob) in entries.items() for a in ("--cacheinfo", f"{mode},{blob},{path}")]
    _need(root, "update-index", "--add", *args, env=env)


def _commit_on(root: Path, parent: str, entries: dict) -> str:
    """A commit object whose tree is the parent's plus `entries`, built in a temporary index. HEAD does not move, and
    neither the index nor a file of the vault is touched."""
    with tempfile.TemporaryDirectory(prefix="restore-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmp, "index")}
        _need(root, "read-tree", parent, env=env)
        _put_entries(root, entries, env=env)
        tree = _need(root, "write-tree", env=env)
    return _need(root, "commit-tree", tree, "-p", parent, "-m", LEDGER_COMMIT)


def _as_left_on_disk(root: Path, payload: dict, before: dict) -> dict:
    """`before` with the blob of the bytes the restore leaves on disk: the backup's copy, or the file that is there."""
    entries = {}
    for path, (mode, _blob) in before.items():
        data = payload.get(path)
        if data is None and (root / path).is_file():
            data = (root / path).read_bytes()
        if data is not None:
            entries[path] = (mode, _need(root, "hash-object", "-w", f"--path={path}", "--stdin", data=data))
    return entries


def ledger_back_in_git(root: Path, payload: dict, committed: bool, before: dict, out: Callable[[str], object]) -> bool:
    """Undo `--untrack` in git. A committed removal gets one commit of the ledger files on top of HEAD; a staged one
    gets its index entries back. The index is written before HEAD moves: with a locked index nothing moves. No file of
    the working tree is touched. False, with the reason printed, stops the restore."""
    try:
        parent = _need(root, "rev-parse", "HEAD")
        entries = _as_left_on_disk(root, payload, before) if committed else before
        if not entries:
            return True
        commit = _commit_on(root, parent, entries) if committed else ""
        _put_entries(root, entries)
        if commit:
            _need(root, "update-ref", "-m", LEDGER_COMMIT, "HEAD", commit, parent)
    except (GitError, OSError) as e:
        out(f"RESTORE stopped: git could not take the ledger files back ({e}); nothing was restored; run this again.")
        return False
    how = "one new commit" if committed else "back in the index; the untrack was never committed"
    out(f"  IN GIT   {', '.join(entries)}  ({how})")
    return True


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


def before_the_first_file(root: Path, meta: dict, payload: dict, out: Callable[[str], object]) -> bool:
    """What comes before the first file is written back: the ledger's checks and rebuild, its commit, and the install
    record the update wrote. False, with the reason printed, stops the restore."""
    committed, untracked = untracked_ledger(root) if ledger_is_new(meta) else (False, {})
    if untracked and not git_can_commit(root, out):
        return False
    if not rebuild_old_cache(root, meta, payload, out):
        return False
    if untracked and not ledger_back_in_git(root, payload, committed, untracked, out):
        return False
    drop_update_record(root, payload, out)
    return True


def drop_update_record(root: Path, payload: dict, out: Callable[[str], object]) -> None:
    """Remove the install record the update wrote, when an update's backup holds none: every update changes
    release_manifest.json, so its backup holds that file, and a blueprint's does not. Before the first file is written
    back: a restore that stops later may be run again by the older release's copy of this script, without this step."""
    record = root / INSTALLED
    if INSTALLED not in payload and MANIFEST_NAME in payload and record.is_file():
        record.unlink()
        out(f"  REMOVED  {INSTALLED}  (written by the upgrade)")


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


def local_file_count(root: Path) -> int | None:
    """How many local files the vault lists; None when that cannot be read. Whatever fails here, the undo goes on."""
    try:
        import privacy_local  # here: the undo must run without it too
    except (ImportError, SyntaxError):
        return None
    try:
        return len(privacy_local.listed(root))
    except (privacy_local.Refused, OSError, ValueError):
        return None


def restore(root: Path, zpath: Path, out: Callable[[str], object] = print) -> int:
    """Put the backup back: 0 restored, 1 refused, with the reason printed."""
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
    warning = local_files_line(root, payload)
    say_if(warning, out)
    if not before_the_first_file(root, meta, payload, out):
        return 1
    write_back(root, payload, added, out)
    undo_ledger(root, zpath, meta, payload, out)
    out(f"RESTORE done: back to {meta['version_before']} from {zpath.name}")
    say_if(warning, out)
    return 0


def say_if(line: str, out: Callable[[str], object]) -> None:
    """Print the line when there is one."""
    if line:
        out(line)


def write_back(root: Path, payload: dict, added: list, out: Callable[[str], object]) -> None:
    """The files of the backup go back, and the files that the upgrade added go."""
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
