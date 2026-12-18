# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for release_files (the shared file primitives of a release install), in temporary folders only:
vtuple orders versions by SemVer precedence (pre-releases before the release, numeric identifiers below alphanumeric
ones, numbers compared as numbers) and refuses anything that is not MAJOR.MINOR.PATCH[-pre]; safe_rel refuses every
path that could leave the vault or reach .git and normalises the rest; write_atomic writes the bytes with the right
mode (new 644, executable 755, an existing file keeps its mode, an explicit mode wins) and leaves no temporary file;
a replace refused for a moment is retried with growing waits, and one refused every time raises and keeps the old file;
read_installed reads installed.json, refuses a broken one, falls back to release_manifest.json without the keep-policy
files, and gives None when neither is usable; make_backup zips the files a run will change plus installed.json with a
backup.json that records each file's SHA-256 and the sorted added paths.
Usage: release_files-tests"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import release_files as rf

R = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def refused(fn: Callable[[], object]) -> bool:
    try:
        fn()
    except rf.UpgradeError:
        return True
    return False


def tmp() -> Path:
    return Path(tempfile.mkdtemp(prefix="rf-"))


def mode_of(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


# vtuple
shuffled = ["1.0.0", "1.0.0-rc.1", "1.0.0-beta.10", "0.9.9", "1.0.0-beta", "1.0.0-alpha", "1.0.0-beta.2", "1.0.0-1"]
want = ["0.9.9", "1.0.0-1", "1.0.0-alpha", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.10", "1.0.0-rc.1", "1.0.0"]
got = sorted(shuffled, key=rf.vtuple)
ok(
    "T1-versions-sort-by-semver-precedence",
    got == want and rf.vtuple("1.10.0") > rf.vtuple("1.9.0") and rf.vtuple("2.0.0-rc.1") > rf.vtuple("1.99.99"),
    got,
)
bad = ["1.0", "v1.0.0", "1.0.0+build.5", "1.0.0-", "1.0.0-beta..1", "01.0.0x", "", None]
ok("T2-malformed-versions-are-refused", all(refused(lambda v=v: rf.vtuple(v)) for v in bad), bad)

# safe_rel
unsafe = ["", "/etc/passwd", "\\share\\x", "a\\b.md", "C:/Windows/x", "c:x", "a/../b", "..", "../x", ".git/config"]
let_through = [n for n in unsafe if not refused(lambda n=n: rf.safe_rel(n))]
ok("T3-paths-that-could-leave-the-vault-are-refused", let_through == [], let_through)
norm = [rf.safe_rel(n) for n in ("AI-Agent/scripts/x.py", "./a/b.md", "a//b.md", ".gitignore", ".github/w.yml")]
ok(
    "T4-safe-paths-pass-normalised",
    norm == ["AI-Agent/scripts/x.py", "a/b.md", "a/b.md", ".gitignore", ".github/w.yml"],
    norm,
)

# write_atomic: modes and no leftovers
d = tmp()
new, exe, kept, forced = d / "sub" / "new.txt", d / "run.sh", d / "kept.txt", d / "forced.txt"
kept.write_bytes(b"old")
os.chmod(kept, 0o600)
forced.write_bytes(b"old")
os.chmod(forced, 0o600)
rf.write_atomic(new, b"hello\n")
rf.write_atomic(exe, b"#!/bin/sh\n", executable=True)
rf.write_atomic(kept, b"new")
rf.write_atomic(forced, b"new", mode=0o640)
modes = {p.name: oct(mode_of(p)) for p in (new, exe, kept, forced)}
WANT_MODES = {"new.txt": "0o644", "run.sh": "0o755", "kept.txt": "0o600", "forced.txt": "0o640"}
ok(
    "T5-write-atomic-writes-bytes-with-the-right-mode",
    new.read_bytes() == b"hello\n"
    and kept.read_bytes() == b"new"
    # Windows keeps no POSIX modes (every file reads 0o666), so only the bytes are checked there
    and (os.name == "nt" or modes == WANT_MODES),
    modes,
)
left = sorted(p.name for p in d.rglob(".upgrade-*"))
ok("T6-write-atomic-leaves-no-temporary-file", left == [], left)

# write_atomic: a refused replace is retried, a permanent refusal raises and keeps the old file
real_replace = os.replace


def flaky(fails: int) -> Callable[[str, Path], None]:
    calls = []

    def replace(src: str, dst: Path) -> None:
        calls.append(dst)
        if len(calls) <= fails:
            raise PermissionError("held by another process")
        real_replace(src, dst)

    return replace


d = tmp()
target = d / "busy.txt"
target.write_bytes(b"old")
waits: list[float] = []
rf.os.replace = flaky(2)
try:
    rf.write_atomic(target, b"new", retries=5, sleeper=waits.append)
finally:
    rf.os.replace = real_replace
ok(
    "T7-a-briefly-refused-replace-is-retried",
    target.read_bytes() == b"new" and [round(w, 3) for w in waits] == [0.2, 0.4],
    (target.read_bytes(), waits),
)
waits = []
rf.os.replace = flaky(99)
try:
    raised = False
    try:
        rf.write_atomic(target, b"newer", retries=3, sleeper=waits.append)
    except PermissionError:
        raised = True
finally:
    rf.os.replace = real_replace
left = sorted(p.name for p in d.iterdir())
ok(
    "T8-a-refused-replace-raises-and-keeps-the-old-file",
    raised and target.read_bytes() == b"new" and len(waits) == 2 and left == ["busy.txt"],
    (raised, target.read_bytes(), waits, left),
)

# read_installed
d = tmp()
none_yet = rf.read_installed(d)
(d / ".vault-release").mkdir()
inst = d / rf.INSTALLED
inst.write_text(json.dumps({"version": "1.2.0", "files": {"a.md": "00"}}), encoding="utf-8")
rec = rf.read_installed(d)
broken = []
for text in ("{not json", json.dumps({"files": {}}), json.dumps({"version": "one", "files": {}})):
    inst.write_text(text, encoding="utf-8")
    broken.append(refused(lambda: rf.read_installed(d)))
ok(
    "T9-installed-json-is-read-and-a-broken-one-refused",
    none_yet is None and rec == {"version": "1.2.0", "files": {"a.md": "00"}} and broken == [True, True, True],
    (none_yet, rec, broken),
)

d = tmp()
manifest = {
    "version": "2.0.0",
    "files": {
        "AI-Agent/scripts/x.py": {"sha256": "aa", "policy": "replace"},
        "README.md": {"sha256": "bb"},
        "AI-Agent/owner.md": {"sha256": "cc", "policy": "keep"},
    },
}
(d / "release_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
from_manifest = rf.read_installed(d)
(d / ".vault-release").mkdir()
(d / rf.INSTALLED).write_text(json.dumps({"version": "2.1.0", "files": {}}), encoding="utf-8")
record_wins = rf.read_installed(d)
ok(
    "T10-a-clone-install-is-read-from-the-manifest-without-keep-files-and-with-every-policy",
    from_manifest
    == {"version": "2.0.0", "files": {"AI-Agent/scripts/x.py": "aa", "README.md": "bb"}, "source": "release_manifest",
        "policies": {"AI-Agent/scripts/x.py": "replace", "README.md": "replace", "AI-Agent/owner.md": "keep"}}
    and record_wins.get("version") == "2.1.0",
    (from_manifest, record_wins),
)
unusable = []
for man in ({"version": "2.0.0", "files": []}, {"version": "x", "files": {}}, {"files": {}}):
    d = tmp()
    (d / "release_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    unusable.append(rf.read_installed(d))
d = tmp()
(d / "release_manifest.json").write_text("{oops", encoding="utf-8")
unusable.append(rf.read_installed(d))
ok("T11-an-unusable-manifest-gives-no-record", unusable == [None, None, None, None], unusable)

# make_backup
d = tmp()
content = {"AI-Agent/scripts/x.py": b"print(1)\n", "notes/a.md": b"# a\n", rf.INSTALLED: b'{"version": "1.0.0"}'}
for rel, data in content.items():
    (d / rel).parent.mkdir(parents=True, exist_ok=True)
    (d / rel).write_bytes(data)
z = rf.make_backup(d, ["notes/a.md", "AI-Agent/scripts/x.py", "gone.md"], ["new/z.md", "new/b.md"], "1.0.0")
with zipfile.ZipFile(z) as zf:
    meta = json.loads(zf.read("backup.json"))
    stored = {n[len("files/") :]: zf.read(n) for n in zf.namelist() if n.startswith("files/")}
ok(
    "T12-backup-holds-the-changed-files-and-installed-json",
    stored == content and z.parent == d / ".vault-release" / "backups" and z.name.startswith("1.0.0-"),
    (sorted(stored), z),
)
ok(
    "T13-backup-json-records-hashes-and-sorted-added-paths",
    meta["format"] == 1
    and meta["version_before"] == "1.0.0"
    and meta["files"] == {rel: hashlib.sha256(data).hexdigest() for rel, data in content.items()}
    and meta["added"] == ["new/b.md", "new/z.md"],
    meta,
)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"RELEASE-FILES-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
