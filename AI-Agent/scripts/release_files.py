# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""release_files.py — the file primitives a release install shares: hashes, versions, safe paths, atomic writes,
the install record and the touched-files backup.

upgrade_core.py (the framework half of an update) and note_migrate.py (the note half) both import them from here, so
neither imports the other's internals; restore_pre_upgrade.py reads the backups make_backup writes. A library with no
command line. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

RELEASE_DIR = ".vault-release"
INSTALLED = f"{RELEASE_DIR}/installed.json"


class UpgradeError(Exception):
    """A release or an argument that must stop the upgrade before anything is written."""


def sha256(data: bytes) -> str:
    """The hex SHA-256 of `data`."""
    return hashlib.sha256(data).hexdigest()


_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*))?$")


def vtuple(v: str) -> tuple:
    """A version as a sortable tuple, by SemVer 2.0 precedence: 1.0.0-beta.1 < 1.0.0-beta.2 < 1.0.0-rc.1 < 1.0.0.
    Build metadata is not accepted."""
    m = _SEMVER.match(v) if isinstance(v, str) else None
    if not m:
        raise UpgradeError(f"bad version {v!r}")
    core = tuple(int(x) for x in m.groups()[:3])
    if m.group(4) is None:
        return (*core, 1)  # a release sorts after every pre-release of the same core
    # numeric identifiers sort below alphanumeric ones
    ids = tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in m.group(4).split("."))
    return (*core, 0, ids)


def safe_rel(name: str) -> str:
    """A release-relative path that can never leave the vault: no absolute path, no `..`, no drive, no backslash."""
    p = PurePosixPath(name)
    if (
        not name
        or name.startswith(("/", "\\"))
        or "\\" in name
        or ":" in name.split("/")[0]
        or ".." in p.parts
        or p.parts[0] == ".git"
    ):
        raise UpgradeError(f"unsafe path in the release: {name!r}")
    return p.as_posix()


def write_atomic(
    dest: Path,
    data: bytes,
    retries: int = 5,
    *,
    mode: int | None = None,
    executable: bool = False,
    sleeper: Callable[[float], None] = time.sleep,
) -> None:
    """Write `data` to `dest` through a temporary file in the same folder and os.replace; the mode is `mode`, else 755
    when `executable`, else the old file's, else 644. A replace refused for a moment (Windows) is retried."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".upgrade-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            os.chmod(tmp, _mode(dest, mode, executable))
        _replace(tmp, dest, retries, sleeper)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _mode(dest: Path, mode: int | None, executable: bool) -> int:
    """The permission bits write_atomic gives the new file."""
    if mode is not None:
        return mode
    if executable:
        return 0o755
    if dest.exists():
        return stat.S_IMODE(dest.stat().st_mode)
    return 0o644


def _replace(tmp: str, dest: Path, retries: int, sleeper: Callable[[float], None]) -> None:
    """os.replace, retried when Windows holds the file for a moment."""
    for n in range(retries):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if n == retries - 1:
                raise
            sleeper(0.2 * (n + 1))


def read_installed(root: Path) -> dict | None:
    """The install record: .vault-release/installed.json, else what a shipped release_manifest.json lists, else None."""
    f = root / INSTALLED
    if not f.is_file():
        return _installed_from_manifest(root)
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        vtuple(d["version"])
    except (ValueError, KeyError, UpgradeError):
        raise UpgradeError(f"{INSTALLED} is unreadable") from None
    return d


def _installed_from_manifest(root: Path) -> dict | None:
    """A `git clone` or zip install has no .vault-release/installed.json but ships release_manifest.json: what the
    manifest lists (minus the keep-policy files) is exactly what was installed, with each file's policy (an update
    never deletes a file the installed release marked add-only or keep). The result carries source=release_manifest
    so callers can say so."""
    f = root / "release_manifest.json"
    if not f.is_file():
        return None
    try:
        man = json.loads(f.read_text(encoding="utf-8"))
        vtuple(man["version"])
        files = {r: e["sha256"] for r, e in man["files"].items() if e.get("policy", "replace") != "keep"}
        policies = {r: e.get("policy", "replace") for r, e in man["files"].items()}
    except (ValueError, KeyError, TypeError, AttributeError, UpgradeError):
        return None
    return {"version": man["version"], "files": files, "policies": policies, "source": "release_manifest"}


def listed_paths(root: Path) -> set[str] | None:
    """Every path the vault's release_manifest.json lists, None when there is none or it does not read. The live
    counters of an installed release count only these (S17 D11): a member's own skill or script is not the release's."""
    try:
        files = json.loads((root / "release_manifest.json").read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return set(files) if isinstance(files, dict) else None


STATE_DIR = "AI-Agent/state"
# the JSONL decision ledger folder (S19a, T-1); a vault without it is from before T-1
LEDGER_DIR = STATE_DIR + "/ledger"


def state_databases(root: Path) -> list[str]:
    """The SQLite files of AI-Agent/state, each flushed to its main file first (a WAL file is never backed up): the
    ledger cache and the operations log are state, outside every release manifest, and an update can rewrite them."""
    import sqlite3

    found = sorted(p.relative_to(root).as_posix() for p in (root / STATE_DIR).glob("*.sqlite3"))
    for rel in found:
        try:
            con = sqlite3.connect(root / rel)
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                con.close()
        except sqlite3.Error:
            pass
    return found


def make_backup(root: Path, paths: list[str], added: list[str], version_before: str) -> Path:
    """A zip in .vault-release/backups/ of the files a run will change (and installed.json), with backup.json: each
    file's SHA-256, the `added` paths a restore removes, and `ledger_folder` (whether the vault had a JSONL ledger
    folder, so a restore knows if the folder is the update's). restore_pre_upgrade.py reads it."""
    bdir = root / RELEASE_DIR / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    z = bdir / f"{version_before}-{time.strftime('%Y%m%dT%H%M%S')}-{os.getpid()}.zip"
    meta = {"format": 1, "version_before": version_before, "files": {}, "added": sorted(added),
            "ledger_folder": (root / LEDGER_DIR).is_dir()}
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(set(paths) | {INSTALLED}):
            f = root / rel
            if f.is_file():
                data = f.read_bytes()
                meta["files"][rel] = sha256(data)
                zf.writestr(f"files/{rel}", data)
        zf.writestr("backup.json", json.dumps(meta, indent=2))
    return z
