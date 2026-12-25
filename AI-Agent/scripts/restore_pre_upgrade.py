# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""restore_pre_upgrade.py — put back what an update, a blueprint pack or a note migration changed, from the backup it
made first.

Usage: python AI-Agent/scripts/restore_pre_upgrade.py [--list] [--from BACKUP.zip] [--yes]

Without --from the newest backup in .vault-release/backups/ is used. Every file in the backup is checked against the hash the
backup recorded before it is written back, and files that the run added are removed, with the folders that this leaves
empty. Three kinds of backup are told apart by their own sign:
  a pack's            `version_before` in its backup.json starts with `bp-`
  a note migration's  it lists `.vault-release/note-migrations.json`, as a file or as added
  an update's         every other backup
An update's backup brings the release back: `.vault-release/installed.json`, the record of the installed release, goes
back too. When the backup holds none (a vault installed from a zip has none before its first update), the one the
update wrote is removed before the first file is written back. So the tree is again exactly the release it was.
A pack's backup and a note migration's leave the release as it is: the record stays, and so does the ledger. A pack's
backup never puts `AI-Agent/config/instruction-files.yaml` or `.obsidian/types.json` back whole: only the row of the
pack's skill and the pack's keys change in them, so what an update, another pack or you added stays. The undo of an
install also removes the pack's record under `.vault-release/blueprints/`.
Exit code: 0 restored, 1 refused or stopped (damaged backup, nothing to restore, git could not take the ledger
back, or the undo of a pack did not end), 2 bad arguments. Standard library only, with one exception: the undo of a
pack asks blueprint.py, which needs the vault's installed libraries. Without them it changes nothing and names the
command to run: this script through AI-Agent/vault-python. When the undo of a pack stops halfway, it says what is
undone and what is not, and exits with 1.

The rest is about an update's backup. One made by this engine also holds the SQLite files of AI-Agent/state. When the
vault had no JSONL ledger folder before the upgrade, the restore moves the folder aside to
.vault-release/undone-ledger/ (the rows written since stay there) and removes the ledger lock. A backup from an engine
before that holds no SQLite file: the ledger cache is then rebuilt in its old format from legacy.jsonl, which keeps
every old row with its id.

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
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from note_migrate import LEDGER as NOTE_MIGRATIONS  # noqa: E402
from release_files import INSTALLED, LEDGER_DIR, STATE_DIR, read_installed  # noqa: E402
from upgrade_core import EXECUTABLE_FILES, MANIFEST_NAME, RELEASE_DIR, UpgradeError, safe_rel, write_atomic  # noqa: E402

LEDGER_DB = STATE_DIR + "/decision-ledger.sqlite3"
LEDGER_FILES = (LEDGER_DB, STATE_DIR + "/operations.sqlite3")   # what ledger_migrate.py --untrack takes out of git
PRIVACY_TOOL = "AI-Agent/scripts/privacy_local.py"
LOCAL_FILES = (
    "{} marked privacy: local. The release you are going back to does not know that value. Leave them where they are: "
    "a note that you rename, move or mark after this goes up with the next backup. Or do not push until you update "
    "again."
)
UPDATE, PACK, NOTES = "update", "pack", "notes"   # the kinds of a backup
PACK_SIGN, NO_VERSION = "bp-", "-none"   # blueprint.py names a backup bp-<pack>-<the version before, or none>
LEDGER_COMMIT = "restore: the ledger files back in git (undo of ledger_migrate.py --untrack)"


def backups(root: Path) -> list[Path]:
    d = root / RELEASE_DIR / "backups"
    return sorted(d.glob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name)) if d.is_dir() else []


def kind_of(meta: dict) -> str:
    """What made the backup, by the backup's own sign (SHW-T43). `release_manifest.json` is none: an update backs it up
    only when the vault has it. What is not known goes the way of an update."""
    if str(meta["version_before"]).startswith(PACK_SIGN):
        return PACK
    return NOTES if NOTE_MIGRATIONS in meta["files"] or NOTE_MIGRATIONS in meta["added"] else UPDATE


def executables(root: Path, payload: dict) -> set:
    """The files to restore with their exec bit: the fixed three, and every file the manifest being restored (or else
    the tree's) marks "mode": "755" (S14 M41)."""
    files = manifest_files(root, payload)
    return set(EXECUTABLE_FILES) | {rel for rel, e in files.items() if isinstance(e, dict) and e.get("mode") == "755"}


def manifest_files(root: Path, payload: dict) -> dict:
    """The files that the manifest being restored names, or else the tree's."""
    raw = payload.get(MANIFEST_NAME)
    f = root / MANIFEST_NAME
    try:
        return json.loads(raw if raw is not None else f.read_bytes()).get("files", {})
    except (OSError, ValueError):
        return {}


def local_files_line(root: Path, kind: str, payload: dict) -> str:
    """The warning on local files (SHW-T05), or nothing. Read before the first change: the restore may remove the tool
    that reads the list. Only an update's backup goes back to another release, and a release that has the tool knows the
    value. A list that cannot be read gives the line without a number: one line too many is better than a note that
    goes up."""
    if kind != UPDATE or PRIVACY_TOOL in payload or PRIVACY_TOOL in manifest_files(root, payload):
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
    """What comes before the first file of an update is written back: the ledger's checks and rebuild, its commit, and
    the install record the update wrote. False, with the reason printed, stops the restore."""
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
    """Remove the install record the update wrote, when its backup holds none. Before the first file is written back: a
    restore that stops later may be run again by the older release's copy of this script, without this step."""
    record = root / INSTALLED
    if INSTALLED not in payload and record.is_file():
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
    kind = kind_of(meta)
    if kind == PACK:
        return restore_pack(root, zpath, meta["version_before"], payload, added, out)
    if kind == NOTES:
        keep_record(root, payload, out)
        write_back(root, payload, added, out)
        out(f"RESTORE done: the note migration is undone from {zpath.name}; {release_stays(root)}")
        return 0
    warning = local_files_line(root, kind, payload)
    say_if(warning, out)
    if not before_the_first_file(root, meta, payload, out):
        return 1
    write_back(root, payload, added, out)
    undo_ledger(root, zpath, meta, payload, out)
    out(f"RESTORE done: back to {meta['version_before']} from {zpath.name}")
    say_if(warning, out)
    return 0


def keep_record(root: Path, payload: dict, out: Callable[[str], object]) -> None:
    """Take the release's install record out of what is written back: only an update's backup holds the files that fit
    it. Any other backup has it because make_backup puts it into every one."""
    if payload.pop(INSTALLED, None) is not None and (root / INSTALLED).is_file():
        out(f"  KEPT {INSTALLED} (the record of the release stays)")


def release_stays(root: Path) -> str:
    """The end of the last line, for a backup that is not an update's."""
    try:
        record = read_installed(root)
    except UpgradeError:
        record = None
    return f"the release stays at {record['version']}" if record else "the release stays as it is"


class PackToolError(Exception):
    """blueprint.py could not answer; the message is the last line that it printed."""


# The pack tool needs the vault's installed libraries and this script must run without them, so the tool gets its own
# interpreter, as the ledger module does in rebuild_old_cache. The expressions are the fixed ones below.
ASK_PACK_TOOL = (
    "import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import blueprint; "
    "data = {'root': Path(sys.argv[2]), **json.load(sys.stdin)}; "
    "print(json.dumps(eval(sys.argv[3], {**vars(blueprint), **data}), default=bytes.decode))"
)


def ask_pack_tool(root: Path, expression: str, **data: object) -> Any:
    """The value of `expression` in blueprint.py, with `root` and `data` as names; bytes come back as text."""
    cmd = [sys.executable, "-c", ASK_PACK_TOOL, str(Path(__file__).resolve().parent), str(root), expression]
    done = subprocess.run(cmd, input=json.dumps(data), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False)
    try:
        if done.returncode == 0:
            return json.loads(done.stdout.splitlines()[-1])
    except (IndexError, ValueError):
        pass
    raise PackToolError((done.stderr.strip().splitlines() or ["blueprint.py gave no answer"])[-1])


def pack_name(state: str, pattern: str, before: str, payload: dict) -> str:
    """The pack of a backup: from the path of its record, or for an install, which had none, from `version_before`.
    '' when neither gives a pack's name."""
    head, tail = state + "/", "/installed.json"
    names = [r[len(head):-len(tail)] for r in payload if r.startswith(head) and r.endswith(tail)]
    names = [n for n in names if "/" not in n]   # a base file may be called installed.json too
    if not names and before.endswith(NO_VERSION):
        names = [before[len(PACK_SIGN):-len(NO_VERSION)]]
    return names[0] if len(names) == 1 and re.match(pattern, names[0]) else ""


def restore_pack(
    root: Path, zpath: Path, before: str, payload: dict, added: list, out: Callable[[str], object]
) -> int:
    """Undo the last run of a pack and nothing of the release. Everything that can refuse is asked before the first
    file is written."""
    source = zpath.relative_to(root).as_posix() if zpath.is_relative_to(root) else str(zpath)
    try:
        state, pattern, register, types = ask_pack_tool(root, "STATE, NAME.pattern, REGISTER, TYPES")
    except PackToolError as e:
        out(f"RESTORE refused: the undo of a pack needs the vault's installed libraries ({e}); nothing was changed."
            f" Run:\n  AI-Agent/vault-python AI-Agent/scripts/restore_pre_upgrade.py --from {shlex.quote(source)}")
        return 1
    name = pack_name(state, pattern, before, payload)
    if not name:
        out(f"RESTORE refused: {zpath.name} names no pack; nothing was changed")
        return 1
    record = f"{state}/{name}/installed.json"
    try:
        then = json.loads(payload[record]) if record in payload else {}
        now = ask_pack_tool(root, "state(root, name)", name=name) or {}
    except (ValueError, PackToolError) as e:
        out(f"RESTORE refused: the record of pack {name} cannot be read ({e}); nothing was changed")
        return 1
    keep_record(root, payload, out)
    own = {rel: data for rel, data in payload.items() if rel not in (register, types, record)}
    steps = (   # the pack's record goes last: an undo that stops halfway still finds the record of the run
        ("its files", lambda: write_back(root, own, [a for a in added if a not in (register, types)], out)),
        (f"its row in {register}", lambda: pack_row(root, register, name, out)),
        (f"its keys in {types}", lambda: pack_keys(root, types, now, then, out)),
        ("its record", lambda: pack_record(root, record, payload, out)),
    )
    for n, (_, step) in enumerate(steps):
        try:
            step()
        except (PackToolError, OSError) as e:
            done, left = ([what for what, _ in part] for part in (steps[:n], steps[n:]))
            out(f"RESTORE stopped: the undo of pack {name} is not finished ({e}).\n  Undone: {listed(done)}\n"
                f"  Not undone, or not whole: {listed(left)}\n  When the cause is gone, run the same command again.")
            return 1
    out(f"RESTORE done: the last run of pack {name} is undone from {zpath.name}; {release_stays(root)}")
    return 0


def listed(parts: list) -> str:
    """The parts of an undo in one line."""
    return ", ".join(parts) or "nothing"


def pack_row(root: Path, register: str, name: str, out: Callable[[str], object]) -> None:
    """The register has a row for the pack's skill exactly when the skill is there. Every other row stays."""
    skill = ask_pack_tool(root, "skill_rel(name)", name=name)
    there = (root / skill).is_file()
    text = ask_pack_tool(root, "register_text(root, skill, there)", skill=skill, there=there)
    if text is not None:
        write_atomic(root / register, text.encode("utf-8"))
        out(f"  REGISTER {register}  ({'+' if there else '-'}{skill})")


def pack_keys(root: Path, types: str, now: dict, then: dict, out: Callable[[str], object]) -> None:
    """types.json without the keys that only the undone run of the pack declared, and with those of the pack that is
    installed afterwards. `now` and `then` are the pack's records before and after the undo, {} for none. A key that the
    pack found there, that another pack declares or that has another type by now stays. Without the file there is
    nothing to do, and none is made."""
    if not (root / types).is_file():
        return
    old, new = now.get("obsidian_types", {}), then.get("obsidian_types", {})
    gone = [k for k in now.get("types_added", []) if k in old and k not in new]
    if gone:
        text = ask_pack_tool(root, "plan_remove_types(root, old, ())", old={**now, "types_added": gone})
        if text is not None:
            write_atomic(root / types, text.encode("utf-8"))
            out(f"  TYPES {types}  (without the keys of the undone run)")
    if new:
        plan = {"types_added": [], "write": {}, "lines": []}
        plan = ask_pack_tool(root, "plan_types(root, then, plan) or plan", then=then, plan=plan)
        if types in plan["write"]:
            write_atomic(root / types, plan["write"][types].encode("utf-8"))
            out(*plan["lines"])


def pack_record(root: Path, record: str, payload: dict, out: Callable[[str], object]) -> None:
    """The pack's own record goes back. A backup without one was made by an install: the pack's folder goes."""
    if record in payload:
        write_back(root, {record: payload[record]}, [], out)
        return
    folder = Path(record).parent
    if (root / folder).is_dir():
        shutil.rmtree(root / folder)
        out(f"  REMOVED  {folder.as_posix()}  (the record of the pack)")


def say_if(line: str, out: Callable[[str], object]) -> None:
    """Print the line when there is one."""
    if line:
        out(line)


def write_back(root: Path, payload: dict, added: list, out: Callable[[str], object]) -> None:
    """The files of the backup go back, and the files that the upgrade added go, with the folders they leave empty."""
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
        drop_empty(root, rel)   # also when the file is gone already: an undo that was cut may have left its folder


def drop_empty(root: Path, rel: str) -> None:
    """Remove the folders above `rel` that hold nothing, up to a top-level folder, AI-Agent/skills or AI-Agent/schema.
    The same as `prune` in blueprint.py, which cannot be imported here: it needs the installed libraries."""
    for folder in PurePosixPath(rel).parents:
        if len(folder.parts) < 2 or folder.as_posix() in ("AI-Agent/skills", "AI-Agent/schema"):
            return
        try:
            (root / folder).rmdir()   # refuses a folder that holds anything
        except FileNotFoundError:
            continue
        except OSError:
            return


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
