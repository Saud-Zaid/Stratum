# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""upgrade_core.py — upgrade an installed Stratum vault from a newer release without losing local work.

Usage:
  python AI-Agent/scripts/upgrade_core.py --check
  python AI-Agent/scripts/upgrade_core.py --from <release.zip | release-dir | https://...zip --sha256 HEX>
                                           [--dry-run] [--yes] [--ack] [--no-sync] [--skip-verify]

A release carries `release_manifest.json` (format_version 1, 2, or 3 when it ships note migrations, which older engines
refuse): every file with its SHA-256, a policy and, for an executable file, `"mode": "755"` (the engine writes the bit).
The `lines` policy travels as `"policy": "merge", "merge": "lines"`, so an older engine (one that reads only sha256 and
policy) applies the same release as a plain merge instead of refusing it.
  replace   core file: updated when the local copy is unmodified; a modified one is kept and the upstream copy is
            parked in .vault-release/conflicts/ (a modified `critical` file stops the upgrade: HIGH conflict-skew)
  merge     text file: three-way merge (base = what the last install/upgrade wrote, local, upstream); overlaps go to
            .vault-release/conflicts/ with markers and the local file is kept
  lines     line list (.gitignore): the local lines in their order, less the lines the release took out since the base,
            then the release's new lines; never a conflict, and a line only the member wrote is never removed
  union     JSON list: local items, then upstream items that are missing
  json-merge JSON object: upstream keys that are missing are added; local values win
  keys      settings file (AI-Agent/owner.md): the local file as it is, plus each release `- key (hint): value` line
            whose key it lacks, placed after the local line of the release's previous key. The key is the text before
            ` (` or `: `, so an answer under an older hint stays. It travels as `"policy": "add-only", "add_keys":
            true`, so an engine from before S18 leaves the file as it is
  add-only  created when missing, never overwritten        keep    never touched
A file the new release no longer lists is deleted only when the installed release shipped it as replace, merge, lines,
union or json-merge and it is unmodified; a modified one is kept and reported, and an add-only or keep file (state, the
member's own folders) is kept without a word of conflict (KEEP). Migration rename steps are part of the plan, and a
step moves a file only when it is unmodified (its hash is the installed one): it is then planned at its new path, so
it is never also planned as removed. A file the member edited is never moved: it stays at its path, the
release's copy is added at the new path, and the run prints KEPT-OLD-PATH <old> -> <new>. A delete step is planned
like a file the release no longer lists.
Nothing is written before the whole plan is known; before the first write the files it will change are saved in
.vault-release/backups/ (restore with restore_pre_upgrade.py). Breaking changes write .vault-release/pending-review.json
and need --ack. Source members are read in memory and never extracted (no Zip Slip). Standard library only.
Note migrations: the release's AI-Agent/scripts/migrations/notes/ are planned by note_migrate.py before any write
and shown with the framework plan (counts, skip list, diff, the sync warning); a note that would lose or change a line
stops the upgrade with nothing written. After the framework is written (or when the vault is already at this release,
never over a newer one) they are applied with their own backup. Two restores then return to the tree before the
upgrade: a bare one (the newest backup, the notes), then one that names the framework backup with --from; the run
prints both commands with the real zip names. The closing verification runs the vault's .venv Python; without one it
is skipped ("run setup first"). The file primitives (hashes, versions, atomic writes, the backup) are in
release_files.py.
Exit code: 0 done (or nothing to do), 1 stopped (review needed, HIGH conflict-skew, conflicts left, verification failed,
a refused note migration), 2 bad arguments, a bad release or a bad note migration file.
"""
# The maintainer's stage labels, kept out of --help: engines from before S4 refuse format_version 3; an engine from
# before S14 reads only sha256 and policy; note migrations came with S3; a member-edited file is never moved (rule 2).
from __future__ import annotations

import argparse
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import note_migrate as NM  # noqa: E402
from release_files import (  # noqa: E402  # the shared file primitives; names kept here for callers of this module
    INSTALLED,
    RELEASE_DIR,
    UpgradeError,
    make_backup,
    read_installed,
    safe_rel,
    sha256,
    state_databases,
    vtuple,
    write_atomic,
)

MANIFEST_NAME = "release_manifest.json"
RELEASE_LEDGER = "AI-Agent/state/ledger/release.jsonl"  # S19a (T-1): the release's seed rows of the decision ledger
EXECUTABLE_FILES = frozenset({".githooks/pre-commit", "setup.sh", "AI-Agent/vault-python"})  # even with no mode
POLICIES = {"replace", "merge", "lines", "union", "json-merge", "keys", "add-only", "keep"}
WIRE_ONLY = {"lines", "keys"}   # never a manifest's policy word: lines travels as merge, keys as add-only
DELETABLE = {"replace", "merge", "lines", "union", "json-merge"}   # what an update may delete when a release drops it
SETTING_KEY = re.compile(r"^- (.+?)(?= \(|: )")  # an owner.md setting's key: the text before its hint or «: »
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MAX_ZIP = 256 * 1024 * 1024
NOTE_MIGRATIONS = "AI-Agent/scripts/migrations/notes/"


# ---------------------------------------------------------------- sources
class Source:
    def __init__(self, reader, label: str):
        self._read, self.label = reader, label
        self.manifest = load_manifest(self.read("release_manifest.json"))

    def read(self, rel: str) -> bytes:
        return self._read(rel)

    @classmethod
    def from_dir(cls, path: Path) -> "Source":
        root = path.resolve()

        def reader(rel):
            f = (root / safe_rel(rel)).resolve()
            if root not in f.parents or not f.is_file():
                raise UpgradeError(f"release member not found: {rel}")
            return f.read_bytes()
        return cls(reader, str(path))

    @classmethod
    def from_zip_bytes(cls, data: bytes, label: str) -> "Source":
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {n for n in z.namelist() if not n.endswith("/")}
        top = {n.split("/", 1)[0] for n in names}
        prefix = ""
        if "release_manifest.json" not in names and len(top) == 1 and f"{next(iter(top))}/release_manifest.json" in names:
            prefix = next(iter(top)) + "/"

        def reader(rel):
            member = prefix + safe_rel(rel)
            if member not in names:
                raise UpgradeError(f"release member not found: {rel}")
            info = z.getinfo(member)
            if info.file_size > MAX_ZIP:
                raise UpgradeError(f"release member too large: {rel}")
            return z.read(member)
        return cls(reader, label)

    @classmethod
    def open(cls, spec: str, expect_sha: str = "") -> "Source":
        if spec.startswith("gh:"):
            raise UpgradeError("gh:<tag> sources need `gh attestation verify`, which this version does not implement; download the archive and use --from <file.zip>")
        if spec.startswith("https://"):
            u = urllib.parse.urlsplit(spec)
            if u.hostname not in ALLOWED_HOSTS or u.username or u.password:
                raise UpgradeError(f"refused URL (an allowed host only): {spec}")
            if not expect_sha:
                raise UpgradeError("an https source needs --sha256 of the archive")
            with urllib.request.urlopen(urllib.request.Request(spec, headers={"User-Agent": "stratum-upgrade"}), timeout=120) as r:
                data = r.read(MAX_ZIP + 1)
            if len(data) > MAX_ZIP:
                raise UpgradeError("archive too large")
            if sha256(data) != expect_sha.lower():
                raise UpgradeError("the downloaded archive does not match --sha256; nothing was used")
            return cls.from_zip_bytes(data, spec)
        p = Path(spec)
        if p.is_dir():
            return cls.from_dir(p)
        if p.is_file() and zipfile.is_zipfile(p):
            data = p.read_bytes()
            if expect_sha and sha256(data) != expect_sha.lower():
                raise UpgradeError("the archive does not match --sha256")
            return cls.from_zip_bytes(data, str(p))
        raise UpgradeError(f"not a release directory or zip archive: {spec}")


def _entry(rel: str, e: dict) -> dict:
    """One manifest entry, checked: {sha256, policy, mode}. `"policy": "merge", "merge": "lines"` reads as lines,
    `"policy": "add-only", "add_keys": true` as keys."""
    pol, how, mode = e.get("policy", "replace"), e.get("merge", "text"), e.get("mode", "644")
    if pol not in POLICIES - WIRE_ONLY or how not in ("text", "lines") or mode not in ("644", "755"):
        raise UpgradeError(f"bad manifest entry for {rel}")
    if len(e["sha256"]) != 64:
        raise UpgradeError(f"bad manifest entry for {rel}")
    if (pol, how) == ("merge", "lines"):
        pol = "lines"
    elif pol == "add-only" and e.get("add_keys") is True:
        pol = "keys"
    return {"sha256": e["sha256"], "policy": pol, "mode": mode}


def load_manifest(raw: bytes) -> dict:
    try:
        m = json.loads(raw.decode("utf-8"))
        fv = m["format_version"]
        if fv not in (1, 2, 3):
            raise UpgradeError(f"unsupported release_manifest format_version {fv}")
        vtuple(m["version"])
        files = {}
        for rel, e in m["files"].items():
            files[safe_rel(rel)] = _entry(safe_rel(rel), e)
        out = {
            "format_version": fv,
            "version": m["version"],
            "files": files,
            "critical": [safe_rel(x) for x in (m.get("critical") or [])] if fv >= 2 else [],
            "migrations": m.get("migrations") or [],
            "breaking_changes": (m.get("breaking_changes") or []) if fv >= 2 else [],
            "cli_migrations": (m.get("cli_migrations") or []) if fv >= 2 else [],
        }
        for mig in out["migrations"]:
            vtuple(mig["from"]), vtuple(mig["to"])
            for st in mig["steps"]:
                if st["op"] not in ("rename", "delete"):
                    raise UpgradeError(f"unsupported migration step {st['op']!r}")
                for k in ("from", "to", "path"):
                    if k in st:
                        safe_rel(st[k])
        return out
    except UpgradeError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise UpgradeError(f"bad release_manifest.json: {e.__class__.__name__}: {e}") from e


# ---------------------------------------------------------------- merge
def _hunks(base: list, other: list) -> list:
    sm = difflib.SequenceMatcher(None, base, other, autojunk=False)
    return [(i1, i2, other[j1:j2]) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]


def _pure_python_diff3(base: str, local: str, upstream: str) -> tuple[str, int]:
    """A three-way merge on lines. Hunks of the two sides that touch or overlap in the base are one conflict unless both made
    the same change. Returns (text, number of conflicts); conflict blocks use the diff3 markers."""
    b, l, u = base.splitlines(True), local.splitlines(True), upstream.splitlines(True)
    hl, hu = _hunks(b, l), _hunks(b, u)
    out, pos, conflicts, i, j = [], 0, 0, 0, 0
    while i < len(hl) or j < len(hu):
        a = hl[i] if i < len(hl) else None
        c = hu[j] if j < len(hu) else None
        if a and (not c or a[1] < c[0]):          # a local hunk strictly before the next upstream one
            out += b[pos:a[0]] + a[2]
            pos, i = a[1], i + 1
        elif c and (not a or c[1] < a[0]):
            out += b[pos:c[0]] + c[2]
            pos, j = c[1], j + 1
        else:                                       # they touch or overlap: grow the region over every hunk that joins it
            start, end = min(a[0], c[0]), max(a[1], c[1])
            ii, jj = i + 1, j + 1
            grown = True
            while grown:
                grown = False
                while ii < len(hl) and hl[ii][0] <= end:
                    end, ii, grown = max(end, hl[ii][1]), ii + 1, True
                while jj < len(hu) and hu[jj][0] <= end:
                    end, jj, grown = max(end, hu[jj][1]), jj + 1, True
            lt = _apply(b, hl[i:ii], start, end)
            ut = _apply(b, hu[j:jj], start, end)
            out += b[pos:start]
            if lt == ut:
                out += lt
            else:
                conflicts += 1
                out += ["<<<<<<< local\n"] + lt + ["||||||| base\n"] + b[start:end] + ["=======\n"] + ut + [">>>>>>> upstream\n"]
            pos, i, j = end, ii, jj
    out += b[pos:]
    return "".join(out), conflicts


def _apply(base: list, hunks: list, start: int, end: int) -> list:
    res, pos = [], start
    for h1, h2, new in hunks:
        res += base[pos:h1] + new
        pos = h2
    return res + base[pos:end]


def merge3(base: str, local: str, upstream: str) -> tuple[str, int, str]:
    """(merged text, conflict count, engine). `git merge-file --diff3` when git is there, else the pure-python merge."""
    if shutil.which("git"):
        with tempfile.TemporaryDirectory(prefix="merge3-") as d:
            paths = []
            for name, text in (("local", local), ("base", base), ("upstream", upstream)):
                p = Path(d) / name
                p.write_bytes(text.encode("utf-8"))
                paths.append(str(p))
            r = subprocess.run(["git", "-c", "core.quotepath=off", "merge-file", "-p", "--diff3", "-L", "local", "-L", "base", "-L", "upstream", *paths],
                               capture_output=True)
            if 0 <= r.returncode < 127:
                return r.stdout.decode("utf-8", "replace"), r.returncode, "git"
    text, n = _pure_python_diff3(base, local, upstream)
    return text, n, "python"


def _json_union(local: bytes, up: bytes) -> bytes:
    a, b = json.loads(local), json.loads(up)
    if not isinstance(a, list) or not isinstance(b, list):
        raise UpgradeError("union policy needs JSON lists")
    return (json.dumps(a + [x for x in b if x not in a], indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _json_deep(local, up):
    if isinstance(local, dict) and isinstance(up, dict):
        out = dict(local)
        for k, v in up.items():
            out[k] = _json_deep(local[k], v) if k in local else v
        return out
    return local


def _json_merge(local: bytes, up: bytes) -> bytes:
    return (json.dumps(_json_deep(json.loads(local), json.loads(up)), indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _lines_merge(base: bytes | None, local: bytes, up: bytes) -> bytes:
    """The `lines` policy: the local lines in their order, less the lines the release took out since the base, then the
    release's lines that are new since the base and not there yet. Without a base nothing is taken out. The local
    file's line endings are kept."""
    b = set(base.decode("utf-8").splitlines()) if base is not None else set()
    u = up.decode("utf-8").splitlines()
    dropped = b - set(u)
    kept = [x for x in local.decode("utf-8").splitlines() if x not in dropped]
    have = set(kept)
    nl = "\r\n" if b"\r\n" in local else "\n"
    return (nl.join(kept + [x for x in u if x not in have and x not in b]) + nl).encode("utf-8")


def _setting_key(line: str) -> str | None:
    m = SETTING_KEY.match(line)
    return m.group(1) if m else None


def _keys_merge(local: bytes, up: bytes) -> bytes:
    """The `keys` policy: the local file unchanged, plus each release setting line whose key it lacks, after the local
    line of the release's previous key (else after the last local setting line, else at the end). A complete local
    file comes back byte for byte; the local line endings are kept."""
    loc = local.decode("utf-8").splitlines()
    keys = [_setting_key(x) for x in loc]
    added, prev = False, None
    for line in up.decode("utf-8").splitlines():
        k = _setting_key(line)
        if k is None:
            continue
        if k not in keys:
            last = max((i for i, x in enumerate(keys) if x is not None), default=len(loc) - 1)
            at = keys.index(prev) + 1 if prev is not None and prev in keys else last + 1
            loc.insert(at, line)
            keys.insert(at, k)
            added = True
        prev = k
    if not added:
        return local
    nl = "\r\n" if b"\r\n" in local else "\n"
    return (nl.join(loc) + nl).encode("utf-8")


def _unedited(root: Path, base_files: dict) -> dict:
    """The record's hashes, put right for each file that is the installed release's own (SHW-T61): its hash is the one
    in the list at the vault's root, so the member took the release's file and did not edit it, whatever the record
    says. The list is still the installed release's: an update writes the new one at its end."""
    try:
        listed = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))["files"]
        hashes = {rel: listed[rel]["sha256"] for rel in base_files if rel in listed}
    except (OSError, ValueError, LookupError, TypeError):
        return base_files
    differ = [rel for rel, h in hashes.items() if h != base_files[rel] and (root / rel).is_file()]
    return base_files | {rel: hashes[rel] for rel in differ if sha256((root / rel).read_bytes()) == hashes[rel]}


def _renames(root: Path, man: dict, from_v: str, base_files: dict) -> tuple[dict, dict]:
    """The rename steps that will run, followed through several hops: ({new path: the file there now}, {old path: new
    path}). A source moves only when its bytes are the installed ones and the target is free; a source the member
    edited goes to the second dict and stays where it is."""
    moved: dict[str, str] = {}
    kept: dict[str, str] = {}
    for st in (s for m in chain(man, from_v) for s in m["steps"] if s["op"] == "rename"):
        for old, new in kept.items():  # a later hop renames the path an edited file would have had
            if new == st["from"]:
                kept[old] = st["to"]
        on_disk = (root / st["from"]).is_file() and st["from"] not in moved.values()
        fr = moved.get(st["from"]) or (st["from"] if on_disk else None)
        if not fr or st["to"] in moved or (root / st["to"]).exists():
            continue
        moved.pop(st["from"], None)
        if sha256((root / fr).read_bytes()) != base_files.get(fr):
            kept[fr] = st["to"]
        else:
            moved[st["to"]] = fr
    return moved, kept


# ---------------------------------------------------------------- plan
def _merge(rel: str, base: bytes | None, local: bytes, new: bytes) -> tuple:
    """A modified merge file: ("update", rel, merged, info), or ("conflict", rel, why, bytes to park)."""
    if base is None:
        return ("conflict", rel, "local-modified-no-base", new)
    text, n, engine = merge3(base.decode("utf-8"), local.decode("utf-8"), new.decode("utf-8"))
    if n:
        return ("conflict", rel, f"merge-conflict x{n} ({engine})", text.encode("utf-8"))
    return ("update", rel, text.encode("utf-8"), f"merged ({engine})")


def _decide(rel: str, pol: str, local: bytes | None, new: bytes, base_hash: str | None, base: bytes | None) -> tuple:
    """One file the release lists: ("add" | "update", rel, bytes, info), ("conflict", rel, why, bytes) or () when
    nothing changes. `base_hash` is what the installed release wrote there, `base` its bytes (merge and lines)."""
    if local is None:
        return ("add", rel, new, "")
    if pol == "add-only" or sha256(local) == sha256(new):
        return ()
    if pol == "keys":
        merged = _keys_merge(local, new)
        return ("update", rel, merged, "keys") if merged != local else ()
    if pol == "union":
        return ("update", rel, _json_union(local, new), "union")
    if pol == "json-merge":
        return ("update", rel, _json_merge(local, new), "json-merge")
    if base_hash == sha256(local):
        return ("update", rel, new, "")
    if pol == "lines":
        return ("update", rel, _lines_merge(base, local, new), "lines")
    if pol == "replace":
        return ("conflict", rel, "local-modified", new)
    return _merge(rel, base, local, new)


def _ledger_has_rows(root: Path) -> bool:
    """S19a (T-1): the vault already holds decision rows, in a JSONL file of its ledger folder or in a SQLite ledger
    from before T-1; the release's seed rows are then not added (they would sit after the member's rows twice)."""
    folder = root / "AI-Agent" / "state" / "ledger"
    if folder.is_dir() and any(f.stat().st_size for f in folder.glob("*.jsonl")):
        return True
    db = root / "AI-Agent" / "state" / "decision-ledger.sqlite3"
    if not db.is_file():
        return False
    import sqlite3

    try:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            return con.execute("SELECT EXISTS (SELECT 1 FROM decisions)").fetchone()[0] == 1
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _mode_repairs(root: Path, man: dict, moved: dict, touched: set) -> list:
    """("mode", rel, None, info) for each manifest-755 file the plan does not write that lacks its exec bit (an
    extractor that drops modes, or a chmod by hand). Never on Windows, where the bit means nothing."""
    if os.name == "nt":
        return []
    files = ((rel, root / moved.get(rel, rel)) for rel, e in sorted(man["files"].items()) if e["mode"] == "755")
    lacking = [rel for rel, f in files if rel not in touched and f.is_file() and not os.access(f, os.X_OK)]
    return [("mode", rel, None, "executable") for rel in lacking]


def _dropped(root: Path, man: dict, base_files: dict, old_pol: dict, skip: set) -> tuple[list, list]:
    """(acts, conflicts) for the files the installed release wrote and the new one no longer lists: deleted when the
    installed release shipped them deletable and they are unmodified, kept and reported when modified, kept quietly
    (KEEP) when it shipped them add-only or keep."""
    acts, conflicts = [], []
    for rel, h in sorted(base_files.items()):
        f = root / rel
        if rel in man["files"] or rel in skip or not f.is_file():
            continue
        if old_pol.get(rel) not in DELETABLE:
            why = f"removed upstream; the installed release shipped it {old_pol.get(rel, 'with no policy')}"
            acts.append(("keep", rel, None, why))
        elif sha256(f.read_bytes()) == h:
            acts.append(("delete", rel, None, "removed upstream"))
        else:
            conflicts.append((rel, "orphan-kept: removed upstream but modified locally", None))
    return acts, conflicts


def plan(root: Path, src: Source, installed: dict | None) -> dict:
    """Decide every file; writes nothing. Entries: (kind, rel, bytes|None, info). The migrations' renames come first:
    an unmodified file moves and is decided at its new path on its old bytes, hash and base, and its old path is never
    planned as removed; an edited one stays (kept-old-path) and the release's copy is added at the new path."""
    man = src.manifest
    inst = installed or {}
    base_files, old_pol = _unedited(root, dict(inst.get("files", {}))), dict(inst.get("policies", {}))
    moved, kept = _renames(root, man, inst.get("version", "0.0.0"), base_files)
    for to, fr in moved.items():
        base_files[to], old_pol[to] = base_files[fr], old_pol.get(fr)
    acts = [("kept-old-path", old, None, new) for old, new in kept.items()]
    conflicts, critical_hit = [], []
    for rel, e in sorted(man["files"].items()):
        new = src.read(rel)
        if sha256(new) != e["sha256"]:
            raise UpgradeError(f"the release is damaged or tampered: {rel} does not match its manifest hash")
        at = moved.get(rel, rel)
        local = (root / at).read_bytes() if (root / at).is_file() and (at != rel or rel not in moved.values()) else None
        base_f = root / RELEASE_DIR / "base" / at
        base = base_f.read_bytes() if e["policy"] in ("merge", "lines") and base_f.is_file() else None
        if rel == RELEASE_LEDGER and local is None and _ledger_has_rows(root):
            acts.append(("keep", rel, None, "the vault's decision ledger has rows; the release seed rows stay out"))
            continue
        act = () if e["policy"] == "keep" else _decide(rel, e["policy"], local, new, base_files.get(rel), base)
        if act[:1] == ("conflict",):
            conflicts.append(act[1:])
            critical_hit += [rel] if rel in man["critical"] else []
        elif act:
            acts.append(act)
    acts += _mode_repairs(root, man, moved, {a[1] for a in acts} | {c[0] for c in conflicts})
    gone, orphans = _dropped(root, man, base_files, old_pol, set(moved) | set(moved.values()) | set(kept))
    return {"acts": acts + gone, "conflicts": conflicts + orphans, "critical": critical_hit, "moved": moved,
            "base_files": base_files}


def chain(man: dict, installed_version: str) -> list:
    lo, hi = vtuple(installed_version), vtuple(man["version"])
    return sorted((m for m in man["migrations"] if lo <= vtuple(m["from"]) and vtuple(m["to"]) <= hi), key=lambda m: vtuple(m["from"]))


def review_items(man: dict) -> list:
    return [{"kind": "breaking_change", **b} for b in man["breaking_changes"]] + [{"kind": "cli_migration", **c} for c in man["cli_migrations"]]


# ---------------------------------------------------------------- run
def _prune_empty_parents(root: Path, rel: str) -> None:
    """After a file was removed upstream, remove the folders it leaves empty (never the vault root, never a folder that still holds anything)."""
    d = (root / rel).parent
    root = root.resolve()
    while d.resolve() != root and root in d.resolve().parents:
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def _print_plan(p: dict, out: Callable[[str], object]) -> None:
    """The plan as a run prints it: one line per act, then one per conflict."""
    for kind, rel, _, info in p["acts"]:
        if kind == "kept-old-path":
            out(f"  KEPT-OLD-PATH {rel} -> {info}  (you edited it, so it stays where it is and the release's copy"
                " is added at the new path; compare the two, and move yours with AI-Agent/scripts/vault_move.py)")
        else:
            out(f"  {kind.upper():7} {rel}" + (f"  ({info})" if info else ""))
    for rel, why, _ in p["conflicts"]:
        out(f"  CONFLICT {rel}: {why}")


def _installed_record(man: dict, p: dict, installed: dict | None) -> dict:
    """installed.json after a run: each file's hash and policy. A file kept locally after a conflict stays on its old
    base hash, so the next upgrade still sees it as modified."""
    files = {r: e["sha256"] for r, e in man["files"].items() if e["policy"] != "keep"}
    if installed:
        files |= {rel: p["base_files"].get(rel, files[rel]) for rel, _, _ in p["conflicts"] if rel in files}
    return {"version": man["version"], "files": files, "policies": {r: e["policy"] for r, e in man["files"].items()}}


def run_upgrade(root: Path, src: Source, dry_run=False, ack=False, no_sync=True, skip_verify=True, out=print) -> int:
    man = src.manifest
    installed = read_installed(root)
    if installed and vtuple(man["version"]) <= vtuple(installed["version"]):
        out(f"UPGRADE nothing to do: installed {installed['version']} is not older than {man['version']}")
        return 0
    p = plan(root, src, installed)
    from_v = installed["version"] if installed else "0.0.0"
    out(f"UPGRADE {from_v} -> {man['version']}  source={src.label}")
    _print_plan(p, out)
    items = review_items(man)
    if p["critical"]:
        out(f"UPGRADE stopped: HIGH conflict-skew on critical files {p['critical']}; nothing was written. Resolve them or take the release's copy from {RELEASE_DIR}/conflicts after a dry run.")
        if not dry_run:
            _park(root, p)
        return 1
    if dry_run:
        out("UPGRADE dry run: nothing was written")
        return 0
    if items and not ack:
        write_atomic(root / RELEASE_DIR / "pending-review.json", (json.dumps({"version": man["version"], "items": items}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        out(f"UPGRADE stopped: {len(items)} breaking change(s) to review in {RELEASE_DIR}/pending-review.json; run again with --ack")
        return 1
    acts = [a for a in p["acts"] if a[0] not in ("keep", "kept-old-path")]
    moved = p["moved"]
    changed = [r for k, r, _, _ in acts if k in ("update", "delete")] + list(moved.values())
    if (root / MANIFEST_NAME).is_file():
        changed.append(MANIFEST_NAME)                   # the installed copy of the manifest moves with the files: back it up too
    added = [r for k, r, _, _ in acts if k == "add"]
    backup = None
    if installed:                                   # a first install has nothing to go back to
        bases = [f"{RELEASE_DIR}/base/{r}" for r, e in man["files"].items() if e["policy"] in ("merge", "lines")]
        have = [b for b in bases if (root / b).is_file()]  # the next merge's base moves with the files
        keep = changed + have + state_databases(root)
        backup = make_backup(root, keep, added + [b for b in bases if b not in have] + list(moved), from_v)
        out(f"UPGRADE backup {backup.relative_to(root).as_posix()}")
    for to, fr in moved.items():  # migrations first: the new layout, then the new content
        (root / to).parent.mkdir(parents=True, exist_ok=True)
        os.replace(root / fr, root / to)
        _prune_empty_parents(root, fr)
        out(f"  MIGRATE rename {fr} -> {to}")
    for kind, rel, data, _ in acts:
        if kind == "delete":
            (root / rel).unlink()
            _prune_empty_parents(root, rel)
        elif kind == "mode":
            (root / rel).chmod((root / rel).stat().st_mode | 0o111)
        else:
            write_atomic(root / rel, data, executable=man["files"][rel]["mode"] == "755" or rel in EXECUTABLE_FILES)
    _park(root, p)
    write_atomic(root / INSTALLED, (json.dumps(_installed_record(man, p, installed), indent=2) + "\n").encode("utf-8"))
    try:
        write_atomic(root / MANIFEST_NAME, src.read(MANIFEST_NAME))   # an upgraded tree must not keep the old release's manifest (stale file list and version)
    except UpgradeError:
        pass
    for rel, e in man["files"].items():  # the base of the next three-way merge
        if e["policy"] in ("merge", "lines") and (root / rel).is_file() and all(c[0] != rel for c in p["conflicts"]):
            write_atomic(root / RELEASE_DIR / "base" / rel, src.read(rel))
    pr = root / RELEASE_DIR / "pending-review.json"
    if items and ack and pr.is_file():
        pr.unlink()
    out(f"UPGRADE applied {len(acts)} change(s); {len(p['conflicts'])} left in {RELEASE_DIR}/conflicts")
    rc = 1 if p["conflicts"] else 0
    if not no_sync:
        rc = max(rc, _sync(root, out))
    if not skip_verify:
        rc = max(rc, _verify(root, backup, out))
    return rc


def _park(root: Path, p: dict) -> None:
    for rel, why, data in p["conflicts"]:
        if data is not None:
            suffix = "" if why.startswith("merge-conflict") else ".upstream"
            write_atomic(root / RELEASE_DIR / "conflicts" / (rel + suffix), data)


def _sync(root: Path, out) -> int:
    if not shutil.which("uv"):
        out("UPGRADE sync skipped: uv is not installed")
        return 0
    r = subprocess.run(["uv", "sync", "--locked", "--no-dev", "--no-editable"], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out("UPGRADE sync " + ("ok" if r.returncode == 0 else f"FAILED: {r.stderr.strip()[-200:]}"))
    if r.returncode == 0 and (root / ".venv").is_dir() and (root / "uv.lock").is_file():
        (root / ".venv" / ".stratum-lock-sha256").write_text(sha256((root / "uv.lock").read_bytes()) + "\n", encoding="utf-8")
    return 0 if r.returncode == 0 else 1


def _verify(root: Path, backup: Path | None, out) -> int:
    audit = root / "AI-Agent" / "scripts" / "audit.py"
    if not audit.is_file():
        out("UPGRADE verify skipped: no audit.py")
        return 0
    py = _venv_python(root)
    if py is None:
        out("UPGRADE verify skipped: run setup first (no .venv with the libraries the audit needs)")
        return 0
    r = subprocess.run(
        [str(py), str(audit), "--ratchet", "--no-cache"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, VAULT=str(root)),
        check=False,
    )
    if r.returncode == 0:
        out("UPGRADE verify: GATE CLEAR")
        return 0
    blocks = [line.split("\t") for line in r.stdout.splitlines() if line.startswith("BLOCK\t")]
    rules = {b[2] for b in blocks if len(b) > 4}
    if rules == {"LOCAL-in-git"}:  # the new audit saw what the member's own pre-commit lets through (SHW-T61)
        notes = ", ".join(b[3].rsplit(":", 1)[0] for b in blocks)
        out("UPGRADE verify: the update is in place. These notes say `privacy: local`, and git still holds them: "
            f"{notes}. One thing to do: run `AI-Agent/vault-python AI-Agent/scripts/vault_doctor.py --check`; it "
            "prints the line that puts the new `pre-commit` in place.")
        return 1
    for b in blocks:
        if b[2:3] == ["LOCAL-unread"]:
            out(f"UPGRADE verify: {b[-1]}")
    how = f"Restore with: python AI-Agent/scripts/restore_pre_upgrade.py --from {backup.relative_to(root).as_posix()}" if backup else "This was a first install: there is no backup."
    out(f"UPGRADE verify FAILED (audit exit {r.returncode}). {how}")
    return 1


def _venv_python(root: Path) -> Path | None:
    """The vault's own .venv interpreter (S3 D14), or None when setup has not made one."""
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe"):
        if (root / rel).is_file():
            return root / rel
    return None


def _note_migrations(root: Path, src: Source) -> list[dict]:
    """The release's note migrations, read in memory; none when the vault already has a newer release (an older
    release's migrations never follow a newer framework)."""
    inst = read_installed(root)
    if inst and vtuple(inst["version"]) > vtuple(src.manifest["version"]):
        return []
    rels = [r for r in src.manifest["files"] if r.startswith(NOTE_MIGRATIONS) and "/" not in r[len(NOTE_MIGRATIONS) :]]
    return NM.load_files([(PurePosixPath(r).name, src.read(r).decode("utf-8")) for r in rels])


def _notes_before(root: Path, migs: list[dict], opts: dict) -> bool:
    """The note half of the plan, rehearsed before the yes into a new temporary folder that is kept (counts, skips,
    the diff, the sync warning); False, with nothing written, when a migration would make a note lose or change a
    line."""
    if not migs:
        return True
    dest = Path(tempfile.mkdtemp(prefix="stratum-notes-")) / "rehearsal"
    if NM.run(root, migs, dest, opts, print) == 0:
        return True
    print("UPGRADE stopped: a note migration would lose or change a line; nothing was written")
    return False


def _confirmed(src: Source, args: argparse.Namespace) -> bool:
    """The yes before any write, asked only on a terminal and without --yes or --dry-run."""
    if args.yes or args.dry_run or not sys.stdin.isatty():
        return True
    return input(f"Upgrade to {src.manifest['version']}? [y/N] ").strip().lower() == "y"


def _backup_zips(root: Path) -> list[Path]:
    """The backups in restore_pre_upgrade's order (by time, then name): its bare run takes the last one."""
    d = root / RELEASE_DIR / "backups"
    return sorted(d.glob("*.zip"), key=lambda p: (p.stat().st_mtime, p.name)) if d.is_dir() else []


def _version_before(z: Path) -> str:
    """The version a backup goes back to (its backup.json), or '' when it cannot be read."""
    try:
        with zipfile.ZipFile(z) as zf:
            return json.loads(zf.read("backup.json").decode("utf-8"))["version_before"]
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return ""


def _undo_steps(root: Path, before: list[Path], version: str) -> None:
    """When this run made both backups (the framework's, then the notes', which goes back to `version`), the two
    restores in order with the real zip names (S3 B5 card, option A): a bare restore always takes the newest zip and
    keeps it, so running it again restores the notes again and never reaches the framework backup. The zips are told
    apart by their backup.json, not by order; when the bare restore would not take the notes zip (times that tie on a
    coarse file system, then the name decides), the first command names it too."""
    new = [z for z in _backup_zips(root) if z not in before]
    notes = [z for z in new if _version_before(z) == version]
    frame = [z for z in new if z not in notes]
    if len(notes) != 1 or len(frame) != 1:
        return
    n, f = (z[0].relative_to(root).as_posix() for z in (notes, frame))
    first = "" if _backup_zips(root)[-1] == notes[0] else f"--from {n} "
    print("UPGRADE to undo this update, run these two restores from the vault folder, in this order:")
    print(f"  1. python AI-Agent/scripts/restore_pre_upgrade.py {first}         (the notes: {n})")
    print(f"  2. python AI-Agent/scripts/restore_pre_upgrade.py --from {f}          (the framework)")
    print("  Run each once. The bare command run twice restores the notes again; it does not undo the framework,")
    print("  and run after step 2 it would put this release's installed.json back over the restored framework.")


def _upgrade_then_notes(root: Path, src: Source, args: argparse.Namespace, migs: list[dict], opts: dict) -> int:
    """run_upgrade, then the note migrations with their own backup (S3 D12): only when this is not a dry run and the
    vault is now at this release's version (not after a stop, nor over a newer release)."""
    before = _backup_zips(root)
    rc = run_upgrade(root, src, args.dry_run, args.ack, args.no_sync, args.skip_verify)
    inst = read_installed(root)
    if not migs or args.dry_run or not inst or inst["version"] != src.manifest["version"]:
        return rc
    rc = max(rc, NM.run(root, migs, None, opts, print))
    _undo_steps(root, before, src.manifest["version"])
    return rc


def check(root: Path, out=print) -> int:
    inst = read_installed(root)
    if not inst:
        out(f"UPGRADE check: no {INSTALLED}; this tree was not installed from a release")
        return 1
    bad = 0
    for rel, h in sorted(inst["files"].items()):
        f = root / rel
        st = "OK" if f.is_file() and sha256(f.read_bytes()) == h else ("MISSING" if not f.is_file() else "MODIFIED")
        if st != "OK":
            bad += 1
            out(f"  {st:8} {rel}")
    out(f"UPGRADE check: version {inst['version']}, {len(inst['files']) - bad}/{len(inst['files'])} files as released")
    return 1 if bad else 0


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    text = (__doc__ or "").strip()
    ap = argparse.ArgumentParser(prog="upgrade_core", description=text,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="compare the tree with what the last release wrote")
    ap.add_argument("--from", dest="source", default="", help="release archive, directory or https URL")
    ap.add_argument("--sha256", default="", help="SHA-256 of the archive")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and write nothing")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--ack", action="store_true", help="acknowledge the breaking changes listed in pending-review.json")
    ap.add_argument("--no-sync", action="store_true", help="do not run uv sync")
    ap.add_argument("--skip-verify", action="store_true", help="do not run the audit gate afterwards")
    args = ap.parse_args(argv)
    root = Path(os.environ.get("VAULT") or Path(__file__).resolve().parents[2])
    try:
        if args.check:
            return check(root)
        if not args.source:
            ap.error("--from is required unless --check is given")
        src = Source.open(args.source, args.sha256)
        migs = _note_migrations(root, src)
        opts = {"yes": True, "ask": input, "disk_usage": shutil.disk_usage}  # the yes below covers the notes too
        if not _notes_before(root, migs, opts):
            return 1
        if not _confirmed(src, args):
            print("UPGRADE cancelled")
            return 1
        return _upgrade_then_notes(root, src, args, migs, opts)
    except (UpgradeError, NM.MigrationError) as e:
        print(f"upgrade_core: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
