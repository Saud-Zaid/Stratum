#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""blueprint.py: install, update and remove blueprints, the structure packs a vault can add.

A pack is a folder: blueprint.json and files/<vault path>. The release ships no packs: an author keeps pack folders
(the owner's in AI-Agent/blueprints/<name>/) and sends a member one pack file made by `pack`. blueprint.json (format 1):
  format 1 · name [a-z0-9-]+ · version (semver) · requires ">=<Stratum version>" · title {en} · summary {en}
  folders [...] · files {path: {sha256, policy: merge | add-only | replace}} · depends [...] (pack names, each with
  an optional version range: research, research>=1.2, research>=1.2,<2)
  schema {keys: {key: {type}}, classes: {para | archive: [keys]}} · obsidian_types {key: text | multitext | date | ...}
  known {path: [sha256 of the pack's older versions]} (optional)
Every path sits in the pack's namespaces: Templates/<Title>/, 02-Areas/<Title>/, 03-Resources/<Title>/ and
AI-Agent/skills/bp-<name>/ (<Title> is the name with each word capitalised). The engine alone writes the pack's schema
extension AI-Agent/schema/blueprints/<name>.yaml, which the audit reads add-only; it never writes a core file but one:
the instruction-file register AI-Agent/config/instruction-files.yaml gets a row for the pack's bp-<name>/SKILL.md when
the pack installs it, and loses that row (matched by its path, whatever the owner changed in it) when the skill goes.

State: .vault-release/blueprints/<name>/installed.json and base/<path> (the merge base), tracked by git so a second
device has the base. Every run plans first and writes nothing while a refusal or a conflict stands; before the first
write it saves the files it will change in .vault-release/backups/ (release_files.make_backup).

Rules:
  C1  a file already at a pack path is the member's: SKIP-EXISTS, never written, recorded or removed. C24: a file whose
      bytes equal a version the pack shipped is adopted; the schema file is adopted when the pack's keys hold its keys
  C2  a path the core release owns refuses the pack · C3 a path another pack owns refuses it
  C6, C7, C23  a key already typed by the core, another pack or a kept schema file: the same type is shared, another
      type refuses the pack
  C12 a folder that exists is used and never removed · C15 .obsidian/types.json keys are added, then sorted
  C16 a pack file the member deleted stays deleted · C17 an update that overlaps a member edit stops; --keep <path>
      keeps the member's file and the pack lets it go
  C18 a removal keeps a file member notes link to (KEPT-LINKED) and keys member notes use (KEPT-KEYS). A release file
      or a file of the pack that nobody changed is no member note. LEFT names what still lies in the skill's folder
  C19 a pack path inside a folder holding .stratum-project refuses the pack · `requires` newer than the vault refuses it

Usage: blueprint.py list | status | show <name>
       blueprint.py install <name | pack folder | pack file> [--dry-run] [--keep PATH]... [--sha256 HEX]
                            [--unverified] [--project "<Project Title>"]
       blueprint.py update <name | pack folder | pack file> [--dry-run] [--keep PATH]... [--sha256 HEX] [--unverified]
       blueprint.py remove <name> [--dry-run]
       blueprint.py project <pack name> "<Project Title>" [--dry-run]
       blueprint.py lint [<name | pack folder>...] [--report]
       blueprint.py pack <pack folder> --out DIR
Pack files: `pack` seals a pack folder (each changed file's sha256 into blueprint.json) and lints it, then
writes one file, DIR/<name>-<version>.stratum-pack.zip (its
blueprint.json and files/, sorted entries and fixed timestamps: the same folder gives the same bytes), and its sha256
beside it in DIR/<name>-<version>.sha256. `install` and `update` read a pack file strictly: an entry that is absolute,
has `..`, is a link or lies outside blueprint.json and files/, a file not listed in blueprint.json, more than
MAX_ENTRIES entries or more than MAX_UNPACKED bytes, or a sha256 that does not match (--sha256, else the .sha256 file
beside it) refuses the file before anything is written. The file is unpacked into a scratch folder under
.vault-release/staging/, installed by the same plan as a folder, and the scratch folder is removed.
A pack file needs a sha256: `install` and `update` refuse a pack file when there is none (no --sha256 and no
<name>-<version>.sha256 beside it) and name the file they looked for. --unverified installs it anyway; the result line
and installed.json then say UNVERIFIED. A pack folder or an installed name needs no sha256.
Lint: a base pack (no depends) needs 02-Areas/<Title>/<Title>.md, a file under Templates/<Title>/, its
AI-Agent/skills/bp-<name>/SKILL.md and a non-empty license; an add-on pack (depends) needs only its skill. `pack` and
`lint` accept depends when each dependency is installed in the vault or its pack folder sits beside the pack folder,
in range; `install` and `update` refuse a dependency that is missing or out of range. `remove` refuses while an
installed pack depends on the one named: remove that pack first.
Project scaffold: a pack may ship Templates/<Title>/Project/. `project` (or `install --project`) copies it into
01-Projects/<Project-Title>/, filling the title (for every tp.file.title), the date and a note id, never over an
existing file (those are listed as skipped); the scaffold's project.md becomes the folder note
<Project-Title>.md (audit ADR-001); a folder that holds .stratum-project refuses.
The files are the member's: installed.json does not list them, and update and remove leave them.
Optional blueprint.json fields: author, license, homepage (text); license is required for a base pack.
Exit: 0 done (or nothing to do), 1 refused or stopped (nothing written), 2 a bad argument.
"""
# The maintainer's stage labels, kept out of --help: this tool is Stratum-Harness S17 B1; the rule ids C1 to C24 are
# those of release/s17/s17-plan.md §3; pack files came with S16c.

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import shutil
import stat
import time
import unicodedata
import uuid
import sys
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import upgrade_core as U
from _vaultlib import PROJECT_MARKER, VAULT, force_utf8_stdio, walk_vault
from release_files import UpgradeError, make_backup, read_installed, safe_rel, sha256, vtuple, write_atomic

SOURCE = "AI-Agent/blueprints"
STATE = ".vault-release/blueprints"
EXT_DIR = "AI-Agent/schema/blueprints"
TYPES = ".obsidian/types.json"
CORE_SCHEMA = "AI-Agent/schema/frontmatter.yaml"
REGISTER = "AI-Agent/config/instruction-files.yaml"  # S18 T2: AGENTS.md names AI-Agent/skills/*/SKILL.md
REVIEW_DAYS = 182  # a new register row is due for review in about six months
ROW = re.compile(r"^(\s*)-\s*(?:\{\s*)?path:\s*[\"']?([^\"',}\s]+)")
OWNER_ROW = re.compile(r"^\s*-\s*\{\s*path:\s*AGENTS\.md\s*,.*?\bowner:\s*([^,}\s]+)")
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DEP = re.compile(r"^([a-z0-9]+(?:-[a-z0-9]+)*)\s*((?:(?:>=|<=|==|>|<)\s*[^\s,]+\s*,?\s*)*)$")
DEP_PART = re.compile(r"(>=|<=|==|>|<)\s*([^\s,]+)")
TP_TITLE = re.compile(r"<%\s*tp\.file\.title\s*%>")
TP_DATE = re.compile(r"<%\s*tp\.date\.now\(\s*[\"']YYYY-MM-DD[\"']\s*\)\s*%>")
TP_UUID = re.compile(r"<%\s*tp\.user\.uuid7\(\s*\)\s*%>")
ASCII_PATH = re.compile(r"^[A-Za-z0-9._/-]+$")
POLICIES = ("merge", "add-only", "replace")
CLASSES = ("para", "archive")
NOTE_TYPES = ("project", "note", "area")  # format 1: a pack uses the core's types; a new type needs a core release
LINK = re.compile(r"\[\[([^\]|#^]+)")
MDLINK = re.compile(r"\]\(([^)\s]+)\)")
MDTARGET = re.compile(r"\]\(\s*(?:<([^>\n#]+)|((?:[^()\s#<>]|\([^()\s]*\))+))")  # with a heading, a title or <...>
QUOTED = re.compile(r"\"([^\"\n]+)\"")
FM_KEY = re.compile(r"^([A-Za-z_][\w-]*):", re.M)
Out = Callable[[str], object]
PACK_SUFFIX = ".stratum-pack.zip"
STAGING = ".vault-release/staging/packs"  # ignored by the release .gitignore (.vault-release/staging/)
MAX_ENTRIES = 1000
MAX_UNPACKED = 32 * 1024 * 1024
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
OPTIONAL_TEXT = ("author", "license", "homepage")


class Refused(Exception):
    """A pack that cannot be read or installed; nothing has been written."""


# ---- packs ----------------------------------------------------------------------------------------------------------
def title(name: str) -> str:
    """The folder word of a pack: research -> Research, home-lab -> Home-Lab."""
    return "-".join(p.capitalize() for p in name.split("-"))


def namespaces(name: str) -> tuple[str, ...]:
    """The path prefixes a pack may write under."""
    t = title(name)
    return (f"Templates/{t}/", f"02-Areas/{t}/", f"03-Resources/{t}/", f"AI-Agent/skills/bp-{name}/")


def ext_rel(name: str) -> str:
    """The pack's schema extension file (written by the engine only)."""
    return f"{EXT_DIR}/{name}.yaml"


def in_namespace(name: str, path: str) -> bool:
    """True when a file path or a folder sits in the pack's namespaces."""
    return any(path.startswith(p) or path == p[:-1] for p in namespaces(name))


def parse_dep(spec: object) -> tuple[str, list[tuple[str, str]]]:
    """A depends entry: (pack name, [(operator, version)]); `name`, `name>=1.2`, `name>=1.2,<2`. Raises Refused."""
    m = DEP.match(spec.strip()) if isinstance(spec, str) else None
    if not m:
        raise Refused(f"depends {spec!r}: a pack name with an optional range such as research>=1.2,<2")
    cons = DEP_PART.findall(m.group(2))
    for _, v in cons:
        vtuple(norm_version(v))
    return m.group(1), cons


def norm_version(v: str) -> str:
    """1.2 -> 1.2.0, 1 -> 1.0.0 (a range may leave the patch part out); a full version is unchanged."""
    core, sep, rest = v.partition("-")
    parts = core.split(".")
    return ".".join(parts + ["0"] * (3 - len(parts))) + sep + rest if len(parts) < 3 else v


def in_range(version: str, cons: list[tuple[str, str]]) -> bool:
    """True when `version` meets every (operator, version) of a range."""
    have = vtuple(version)
    ops = {
        ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b,
        "==": lambda a, b: a == b,
        ">": lambda a, b: a > b,
        "<": lambda a, b: a < b,
    }
    return all(ops[op](have, vtuple(norm_version(v))) for op, v in cons)


def dep_names(m: dict) -> list[str]:
    """The pack names a manifest or an installed record depends on (the ranges dropped; unreadable entries skipped)."""
    names = []
    for d in m.get("depends") or []:
        try:
            names.append(parse_dep(d)[0])
        except Refused:
            continue
    return names


def dep_problems(m: dict, have: dict[str, str]) -> list[str]:
    """depends-missing / depends-version findings; `have` is {pack name: version} of what is installed or beside."""
    bad = []
    for d in m.get("depends") or []:
        try:
            name, cons = parse_dep(d)
        except Refused:
            continue
        if name not in have:
            bad.append(f"depends-missing {d}")
        elif not in_range(have[name], cons):
            bad.append(f"depends-version {d}: {name} {have[name]} is here")
    return bad


def format_problems(m: dict) -> list[str]:
    """What makes blueprint.json unreadable as format 1 (empty: readable)."""
    bad = []
    if m.get("format") != 1:
        bad.append(f"format {m.get('format')!r}: this engine reads format 1")
    if not isinstance(m.get("name"), str) or not NAME.match(m["name"]):
        bad.append(f"name {m.get('name')!r}: lowercase letters, digits and single hyphens")
    try:
        vtuple(m.get("version"))
    except UpgradeError:
        bad.append(f"version {m.get('version')!r}: not semver")
    if not isinstance(m.get("files"), dict):
        bad.append("files: not a mapping")
    deps = m.get("depends", [])
    if not isinstance(deps, list):
        bad.append("depends: not a list")
    else:
        for d in deps:
            try:
                if parse_dep(d)[0] == m.get("name"):
                    bad.append(f"depends {d!r}: a pack cannot depend on itself")
            except (Refused, UpgradeError) as e:
                bad.append(str(e))
    bad += [f"{k} {m[k]!r}: not text" for k in OPTIONAL_TEXT if k in m and not isinstance(m[k], str)]
    return bad


def load_pack(d: Path) -> dict:
    """blueprint.json of a pack folder, every file's hash checked; raises Refused."""
    try:
        m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"no readable blueprint.json in {d}: {e.__class__.__name__}") from None
    bad = format_problems(m) if isinstance(m, dict) else ["blueprint.json is not an object"]
    if bad:
        raise Refused("; ".join(bad))
    for rel, e in m["files"].items():
        try:
            safe_rel(rel)
            data = (d / "files" / rel).read_bytes()
        except (UpgradeError, OSError):
            raise Refused(f"damaged pack: {rel} is missing or unsafe") from None
        if sha256(data) != e.get("sha256"):
            raise Refused(f"damaged pack: {rel} does not match its sha256")
    m["dir"] = d
    return m


def seal(d: Path) -> dict:
    """Write each file's sha256 into a pack's blueprint.json (for pack authors); returns the manifest."""
    m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
    for rel, e in m["files"].items():
        e["sha256"] = sha256((d / "files" / rel).read_bytes())
    (d / "blueprint.json").write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return m


def unsealed(d: Path) -> bool:
    """True when a listed file of a pack folder no longer matches its sha256 in blueprint.json (False when unreadable:
    load_pack then says why)."""
    try:
        m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
        return any(sha256((d / "files" / r).read_bytes()) != e.get("sha256") for r, e in m["files"].items())
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def pack_dir(root: Path, arg: str) -> Path:
    """A pack folder given by path, else the author's pack folder of that name in AI-Agent/blueprints/."""
    p = Path(arg)
    if (p / "blueprint.json").is_file():
        return p
    if NAME.match(arg):
        return root / SOURCE / arg
    raise Refused(f"no pack {arg!r}")


def shipped(root: Path) -> list[Path]:
    """The pack folders the release ships."""
    d = root / SOURCE
    return sorted(p for p in d.iterdir() if (p / "blueprint.json").is_file()) if d.is_dir() else []


def data(m: dict, rel: str) -> bytes:
    """A pack file's bytes."""
    return (m["dir"] / "files" / rel).read_bytes()


# ---- pack files (S16c BP3, BP4) --------------------------------------------------------------------------------------
def archive_bytes(m: dict) -> bytes:
    """One pack as a zip: blueprint.json and files/<path> of each listed file, sorted, fixed time and mode."""
    entries = {"blueprint.json": (m["dir"] / "blueprint.json").read_bytes()}
    entries |= {f"files/{rel}": data(m, rel) for rel in m["files"]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in sorted(entries):
            zi = zipfile.ZipInfo(name, ZIP_TIME)
            zi.create_system, zi.external_attr, zi.compress_type = 3, 0o644 << 16, zipfile.ZIP_DEFLATED
            z.writestr(zi, entries[name])
    return buf.getvalue()


def pack_file(root: Path, src: Path, out_dir: Path, out: Out = print) -> int:
    """Seal a pack folder when a file changed, lint it, then write its pack file and .sha256 into out_dir. 0 written,
    1 refused (nothing written to out_dir)."""
    try:
        if unsealed(src):
            seal(src)
            out(f"BP pack {src}: blueprint.json sealed (a file changed since the last seal)")
        m = load_pack(src)
    except Refused as e:
        out(f"BP pack {src} REFUSED, nothing written:\n  {e}")
        return 1
    bad = lint(root, [src])
    if bad:
        for b in bad:
            out(f"LINT {b}")
        out(f"BP pack {m['name']} REFUSED: {len(bad)} lint finding(s), nothing written")
        return 1
    raw, base = archive_bytes(m), f"{m['name']}-{m['version']}"
    out_dir.mkdir(parents=True, exist_ok=True)
    write_atomic(out_dir / f"{base}{PACK_SUFFIX}", raw)
    write_atomic(out_dir / f"{base}.sha256", f"{sha256(raw)}  {base}{PACK_SUFFIX}\n".encode())
    out(f"BP pack {out_dir / (base + PACK_SUFFIX)}: {len(m['files'])} file(s), sha256 {sha256(raw)}")
    return 0


def is_pack_file(arg: str) -> bool:
    """True when an install or update argument names a pack file, not a name or a folder."""
    return Path(arg).suffix == ".zip" or Path(arg).is_file()


def sidecar_path(f: Path) -> Path:
    """The .sha256 file that belongs beside a pack file: <name>-<version>.sha256."""
    return f.with_name(f.name.removesuffix(PACK_SUFFIX).removesuffix(".zip") + ".sha256")


def sidecar_sha(f: Path) -> tuple[str, str]:
    """(the sha256 the .sha256 file beside a pack file names, that file's name); ('', '') when there is none."""
    side = sidecar_path(f)
    if not side.is_file():
        return "", ""
    words = side.read_text(encoding="utf-8", errors="replace").split()
    return (words[0].lower() if words else "-"), side.name


def entry_problem(info: zipfile.ZipInfo) -> str | None:
    """Why one zip entry may not be unpacked (absolute, `..`, a link, outside blueprint.json and files/), or None."""
    n = info.filename
    try:
        safe_rel(n.rstrip("/"))
    except UpgradeError:
        return f"unsafe path {n!r}"
    if stat.S_ISLNK(info.external_attr >> 16):
        return f"a link: {n!r}"
    if n != "blueprint.json" and not n.startswith("files/"):
        return f"{n!r} lies outside blueprint.json and files/"
    return None


def pack_entries(z: zipfile.ZipFile) -> dict[str, bytes]:
    """{entry: bytes} of a pack zip; raises Refused on a bad entry, a size limit or a file blueprint.json omits."""
    infos = z.infolist()
    if len(infos) > MAX_ENTRIES:
        raise Refused(f"{len(infos)} entries: a pack file holds at most {MAX_ENTRIES}")
    bad = [p for p in map(entry_problem, infos) if p]
    if len({i.filename for i in infos}) != len(infos):
        bad.append("an entry appears twice")
    if sum(i.file_size for i in infos) > MAX_UNPACKED:
        bad.append(f"unpacks to more than {MAX_UNPACKED} bytes")
    if bad:
        raise Refused("; ".join(bad[:5]))
    got, total = {}, 0
    for i in (i for i in infos if not i.is_dir()):
        with z.open(i) as fh:
            got[i.filename] = fh.read(MAX_UNPACKED - total + 1)  # bounded: a header may lie about the size
        total += len(got[i.filename])
        if total > MAX_UNPACKED:
            raise Refused(f"unpacks to more than {MAX_UNPACKED} bytes")
    try:
        listed = {f"files/{rel}" for rel in json.loads(got["blueprint.json"])["files"]}
    except (KeyError, ValueError, TypeError):
        raise Refused("no readable blueprint.json in the pack file") from None
    extra = sorted(set(got) - listed - {"blueprint.json"})
    if extra:
        raise Refused(f"{extra[0]} is not listed in blueprint.json")
    return got


def read_pack_file(f: Path, sha: str = "", unverified: bool = False) -> dict[str, bytes]:
    """The entries of a pack file someone sent, every check passed before anything is written; raises Refused. No
    sha256 (no `sha`, no .sha256 file beside it) refuses unless `unverified` (P-6)."""
    if not f.is_file():
        raise Refused(f"no pack file {f}")
    if f.stat().st_size > U.MAX_ZIP:
        raise Refused("the pack file is too large")
    raw = f.read_bytes()
    want, where = (sha.strip().lower(), "--sha256") if sha else sidecar_sha(f)
    if not want and not unverified:
        raise Refused(
            f"no sha256 for {f.name}: pass --sha256 <hex> or put {sidecar_path(f).name} beside it "
            "(looked for that file); --unverified installs it anyway"
        )
    if want and sha256(raw) != want:
        raise Refused(f"the pack file does not match its sha256 ({where})")
    try:
        return pack_entries(zipfile.ZipFile(io.BytesIO(raw)))
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as e:
        raise Refused(f"not a readable pack file: {e.__class__.__name__}: {e}") from None


def unpack(root: Path, f: Path, entries: dict[str, bytes]) -> Path:
    """Write checked entries into a new scratch folder under .vault-release/staging/packs/; returns the folder."""
    d = root / STAGING / f"{f.name.removesuffix('.zip')}-{os.getpid()}"
    for name, b in sorted(entries.items()):
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(b)
    return d


# ---- state ----------------------------------------------------------------------------------------------------------
def state(root: Path, name: str) -> dict | None:
    """An installed pack's record, None when it is not installed."""
    f = root / STATE / name / "installed.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def installed(root: Path) -> dict:
    """{name: record} of every installed pack."""
    d = root / STATE
    names = sorted(p.name for p in d.iterdir() if (p / "installed.json").is_file()) if d.is_dir() else []
    return {n: state(root, n) for n in names}


def load_yaml(f: Path) -> dict:
    """A YAML mapping, {} when the file is missing or empty."""
    import yaml

    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.is_file() else {}


def known_types(root: Path, skip: str = "") -> dict:
    """{key: (type, where)} from the core schema, then every schema extension file (owned or kept), but `skip`'s."""
    out = {k: ((v or {}).get("type"), "core") for k, v in (load_yaml(root / CORE_SCHEMA).get("keys") or {}).items()}
    d = root / EXT_DIR
    for f in sorted(d.glob("*.yaml")) if d.is_dir() else []:
        if f.stem != skip:
            for k, v in (load_yaml(f).get("keys") or {}).items():
                out.setdefault(k, ((v or {}).get("type"), f.relative_to(root).as_posix()))
    return out


def schema_text(name: str, version: str, schema: dict, note: str = "") -> bytes:
    """The schema extension file of a pack (YAML, sorted, add-only keys)."""
    lines = [
        f"# blueprint {name} {version}: written by blueprint.py; the audit reads these keys add-only{note}",
        "keys:",
    ]
    lines += [f"  {k}:\n    type: {v['type']}" for k, v in sorted((schema.get("keys") or {}).items())]
    lines.append("classes:")
    for c, ks in sorted((schema.get("classes") or {}).items()):
        lines.append(f"  {c}:\n    optional:" + "".join(f"\n    - {k}" for k in sorted(ks)))
    return ("\n".join(lines) + "\n").encode("utf-8")


def core_version(root: Path) -> str | None:
    """The installed Stratum version, None when the vault records none."""
    try:
        rec = read_installed(root)
    except UpgradeError:
        return None
    return rec["version"] if rec else None


def core_files(root: Path) -> set:
    """The paths the installed core release owns."""
    try:
        rec = read_installed(root)
    except UpgradeError:
        return set()
    return set(rec["files"]) if rec else set()


def in_project(root: Path, rel: str) -> bool:
    """True when a folder on the way to `rel` holds the project marker (S16)."""
    d = (root / rel).parent
    while d != root and root in d.parents:
        if (d / PROJECT_MARKER).is_file():
            return True
        d = d.parent
    return False


# ---- checks ---------------------------------------------------------------------------------------------------------
def requires_problem(root: Path, m: dict) -> str | None:
    """Why the vault is too old for the pack, None when it is new enough or records no version."""
    req, have = str(m.get("requires") or ""), core_version(root)
    if not req or have is None:
        return None
    want = req.removeprefix(">=").strip()
    try:
        return None if vtuple(have) >= vtuple(want) else f"requires {req}: this vault is {have}"
    except UpgradeError:
        return f"requires {req!r}: not a version"


def path_problems(root: Path, m: dict, old: dict | None) -> list[str]:
    """Namespace, core, other-pack and project-folder refusals for the pack's paths and folders."""
    bad, core = [], core_files(root)
    owner = {r: n for n, s in installed(root).items() if n != m["name"] for r in s["files"]}
    for rel in sorted(m["files"]):
        if not in_namespace(m["name"], rel):
            bad.append(f"path-outside-namespace {rel}")
        elif rel in core:
            bad.append(f"path-owned-by-core {rel}")
        elif rel in owner:
            bad.append(f"path-owned-by-pack {rel} ({owner[rel]})")
        elif not (old and rel in old["files"]) and in_project(root, rel):
            bad.append(f"path-in-project-folder {rel} (a folder on the way holds {PROJECT_MARKER})")
    bad += [f"folder-outside-namespace {d}" for d in m.get("folders", []) if not in_namespace(m["name"], d)]
    bad += [f"folder-in-project-folder {d}" for d in m.get("folders", []) if in_project(root, d + "/x")]
    return bad


def key_problems(root: Path, m: dict) -> list[str]:
    """A key typed another way by the core, another pack or a kept schema file; a class other than para or archive."""
    have, bad = known_types(root, skip=m["name"]), []
    for k, v in sorted((m.get("schema", {}).get("keys") or {}).items()):
        t, where = have.get(k, (None, ""))
        if t is not None and t != v.get("type"):
            bad.append(f"schema-key-type {k}: {v.get('type')} here, {t} already ({where})")
    bad += [
        f"schema-class {c}: only {', '.join(CLASSES)}"
        for c in (m.get("schema", {}).get("classes") or {})
        if c not in CLASSES
    ]
    return bad


def schema_file_problem(root: Path, m: dict, old: dict | None) -> str | None:
    """A schema file at the pack's own path that the pack may not take (C24), None when it may."""
    f = root / ext_rel(m["name"])
    if old or not f.is_file() or not m.get("schema"):
        return None
    mine = {k: v.get("type") for k, v in (m["schema"].get("keys") or {}).items()}
    theirs = {k: (v or {}).get("type") for k, v in (load_yaml(f).get("keys") or {}).items()}
    if all(mine.get(k) == t for k, t in theirs.items()):
        return None
    return (
        f"schema-file-yours {ext_rel(m['name'])}: it holds keys this pack does not declare the same way; move it aside"
    )


def refusals(root: Path, m: dict, old: dict | None) -> list[str]:
    """Every reason the pack cannot be installed or updated here (empty: it can)."""
    bad = [p for p in (requires_problem(root, m), schema_file_problem(root, m, old)) if p]
    bad += dep_problems(m, {n: r["version"] for n, r in installed(root).items()})
    return bad + path_problems(root, m, old) + key_problems(root, m)


# ---- planning -------------------------------------------------------------------------------------------------------
def new_plan(m: dict, old: dict | None) -> dict:
    """An empty plan: what a run writes, deletes, skips and records."""
    return {
        "name": m["name"],
        "version": m["version"],
        "from": old["version"] if old else None,
        "write": {},
        "delete": [],
        "conflicts": [],
        "lines": [],
        "files": dict(old["files"]) if old else {},
        "skipped": list(old["skipped"]) if old else [],
        "deleted": list(old.get("deleted", [])) if old else [],
        "folders": list(old["folders"]) if old else [],
        "types_added": list(old.get("types_added", [])) if old else [],
        "bases": {},
    }


def known_version(m: dict, rel: str, local: bytes) -> bool:
    """True when `local` is byte-equal to the pack's file or to a version the pack shipped before (C24)."""
    h = sha256(local)
    return h == m["files"][rel]["sha256"] or h in (m.get("known") or {}).get(rel, [])


def plan_file(root: Path, m: dict, old: dict | None, p: dict, rel: str) -> tuple | None:
    """One pack file: a decision tuple for _decide, or None when the member's file is skipped or stays deleted."""
    local = (root / rel).read_bytes() if (root / rel).is_file() else None
    if rel in p["skipped"] or rel in p["deleted"]:
        return None
    if local is None and old and rel in old["files"]:
        p["deleted"].append(rel)
        p["files"].pop(rel, None)
        p["lines"].append(f"  STAYS-DELETED {rel}  (you deleted it: the pack does not bring it back)")
        return None
    if local is not None and rel not in p["files"]:
        if not known_version(m, rel, local):
            p["skipped"].append(rel)
            p["lines"].append(
                f"  SKIP-EXISTS {rel}  (a file is already there: yours is kept, the pack's is not written)"
            )
            return None
        p["files"][rel] = sha256(local)
        p["bases"][rel] = local
        p["lines"].append(f"  ADOPT {rel}  (the same bytes as a version the pack shipped)")
    base_f = root / STATE / m["name"] / "base" / rel
    base = p["bases"].get(rel) or (base_f.read_bytes() if base_f.is_file() else None)
    pol = m["files"][rel]["policy"]
    return U._decide(rel, pol, local, data(m, rel), p["files"].get(rel), base)


def plan_files(root: Path, m: dict, old: dict | None, p: dict, keep: set) -> None:
    """Decide every pack file (C1, C16, C17, C24)."""
    for rel in sorted(m["files"]):
        a = plan_file(root, m, old, p, rel)
        local = (root / rel).read_bytes() if a and a[0] == "update" and (root / rel).is_file() else None
        if not a or local == a[2]:
            if a is not None and rel in p["files"]:
                p["files"][rel] = m["files"][rel]["sha256"]
            continue
        if a[0] == "conflict" and rel in keep:
            p["files"].pop(rel, None)
            p["skipped"].append(rel)
            p["lines"].append(f"  KEPT-YOURS {rel}  (--keep: your file stays as it is; the pack lets it go)")
        elif a[0] == "conflict":
            p["conflicts"].append(f"  CONFLICT {rel}: {a[2]}")
        else:
            p["write"][rel] = a[2]
            p["files"][rel] = m["files"][rel]["sha256"]
            p["lines"].append(f"  {a[0].upper()} {rel}" + (f"  ({a[3]})" if a[3] else ""))


def plan_dropped(root: Path, m: dict, old: dict | None, p: dict) -> None:
    """Files the new version no longer ships: deleted when unedited, kept (and let go) when edited."""
    for rel in sorted(set(old["files"]) - set(m["files"]) - {ext_rel(m["name"])} if old else []):
        f = root / rel
        p["files"].pop(rel, None)
        if f.is_file() and sha256(f.read_bytes()) == old["files"][rel]:
            p["delete"].append(rel)
            p["lines"].append(f"  DELETE {rel}  (the pack dropped it)")
        elif f.is_file():
            p["lines"].append(f"  KEPT-EDITED {rel}  (the pack dropped it; you edited it, so it stays and is yours)")


def plan_schema(root: Path, m: dict, p: dict) -> None:
    """The pack's schema extension file (C8), written by the engine only."""
    if not m.get("schema"):
        return
    rel, text = ext_rel(m["name"]), schema_text(m["name"], m["version"], m["schema"])
    if not (root / rel).is_file() or (root / rel).read_bytes() != text:
        p["write"][rel] = text
        p["lines"].append(f"  SCHEMA {rel}  ({len(m['schema'].get('keys') or {})} key(s))")
    p["files"][rel] = sha256(text)


def plan_types(root: Path, m: dict, p: dict) -> None:
    """.obsidian/types.json: missing keys added, the map sorted (C15); a key already there is left alone."""
    want = m.get("obsidian_types") or {}
    f = root / TYPES
    doc = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    t = doc.setdefault("types", {})
    others = {k for n, s in installed(root).items() if n != m["name"] for k in s.get("obsidian_types", {})}
    add = sorted(k for k in want if k not in t)
    p["types_added"] = sorted(set(p["types_added"]) | set(add) | {k for k in want if k in others})
    if add:
        t.update({k: want[k] for k in add})
        doc["types"] = dict(sorted(t.items()))
        p["write"][TYPES] = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        p["lines"].append(f"  TYPES {TYPES}  (+{', '.join(add)})")


def skill_rel(name: str) -> str:
    """The path of a pack's own skill, an instruction file once installed."""
    return f"AI-Agent/skills/bp-{name}/SKILL.md"


def row_end(lines: list[str], i: int) -> int:
    """The index after the register row that starts at line i: a flow row `- {path: ...}` is one line; a block row
    `- path: ...` runs on while the lines are indented deeper and start no new item."""
    m = ROW.match(lines[i])
    if m is None or "{" in lines[i][: lines[i].index("path:")]:
        return i + 1
    j = i + 1
    while j < len(lines) and lines[j].strip() and not lines[j].lstrip().startswith("-"):
        if len(lines[j]) - len(lines[j].lstrip()) <= len(m.group(1)):
            break
        j += 1
    return j


def register_text(root: Path, rel: str, add: bool) -> bytes | None:
    """The register with the row of `rel` added after the last row that sorts before it, in its style, or dropped
    (every row with that path, whatever the owner changed in it); None when there is no register or nothing changes."""
    f = root / REGISTER
    if not f.is_file():
        return None
    lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
    starts = [i for i, ln in enumerate(lines) if ROW.match(ln)]
    mine = [i for i in starts if ROW.match(lines[i]).group(2) == rel]
    if add == bool(mine):
        return None
    if not add:
        drop = {k for i in mine for k in range(i, row_end(lines, i))}
        return "".join(ln for k, ln in enumerate(lines) if k not in drop).encode("utf-8")
    owner = next((m.group(1) for ln in lines if (m := OWNER_ROW.match(ln))), "owner")
    due = (dt.date.today() + dt.timedelta(days=REVIEW_DAYS)).isoformat()
    # after the last row whose path sorts before it, so two packs give the same register in either install order
    before = [i for i in starts if ROW.match(lines[i]).group(2) <= rel] or starts
    at = row_end(lines, before[-1]) if starts else len(lines)
    indent = ROW.match(lines[starts[-1]]).group(1) if starts else "  "
    if at and not lines[at - 1].endswith("\n"):
        lines[at - 1] += "\n"
    lines.insert(at, f"{indent}- {{path: {rel}, owner: {owner}, review_by: {due}}}\n")
    return "".join(lines).encode("utf-8")


def plan_register(root: Path, m: dict, old: dict | None, p: dict) -> None:
    """The register row of the pack's bp-<name> skill (S18 T2): it comes with the skill the pack installs and goes when
    the skill goes (dropped by the pack, or deleted by the member). A skill file that is the member's (SKIP-EXISTS,
    --keep, KEPT-EDITED) leaves the register alone."""
    rel = skill_rel(m["name"])
    if rel in p["files"]:
        add = True
    elif old and rel in old["files"] and (rel in p["delete"] or not (root / rel).is_file()):
        add = False
    else:
        return
    text = register_text(root, rel, add)
    if text is not None:
        p["write"][REGISTER] = text
        p["lines"].append(f"  REGISTER {REGISTER}  ({'+' if add else '-'}{rel})")


def plan(root: Path, m: dict, keep: set) -> dict:
    """The whole install or update of `m`; raises Refused before anything is planned to write."""
    old = state(root, m["name"])
    bad = refusals(root, m, old)
    if bad:
        raise Refused("\n  ".join(bad))
    p = new_plan(m, old)
    p["mkdir"] = [d for d in m.get("folders", []) if not (root / d).is_dir()]
    p["folders"] = sorted(set(p["folders"]) | set(p["mkdir"]))
    plan_files(root, m, old, p, keep)
    plan_dropped(root, m, old, p)
    plan_schema(root, m, p)
    plan_types(root, m, p)
    plan_register(root, m, old, p)
    return p


def record(m: dict, p: dict) -> bytes:
    """The pack's installed.json."""
    rec = {
        "name": m["name"],
        "version": m["version"],
        "requires": m.get("requires", ""),
        "depends": m.get("depends", []),
        "files": dict(sorted(p["files"].items())),
        "policies": {r: e["policy"] for r, e in sorted(m["files"].items()) if r in p["files"]},
        "skipped": sorted(set(p["skipped"])),
        "deleted": sorted(set(p["deleted"])),
        "folders": p["folders"],
        "types_added": p["types_added"],
        "schema": m.get("schema", {}),
        "obsidian_types": m.get("obsidian_types", {}),
    }
    if p.get("unverified"):
        rec["unverified"] = True
    return (json.dumps(rec, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def apply(root: Path, m: dict, p: dict, out: Out) -> None:
    """Write a plan: the backup first, then the files, the bases and the record."""
    changed = sorted(set(p["write"]) | set(p["delete"]))
    st = f"{STATE}/{m['name']}"
    z = make_backup(
        root,
        changed + [f"{st}/installed.json"],
        [r for r in changed if not (root / r).exists()],
        f"bp-{m['name']}-{p['from'] or 'none'}",
    )
    out(f"  BACKUP {z.relative_to(root).as_posix()}")
    for d in p["mkdir"]:
        (root / d).mkdir(parents=True, exist_ok=True)
    for rel, b in sorted(p["write"].items()):
        write_atomic(root / rel, b)
    for rel in p["delete"]:
        (root / rel).unlink()
        prune(root, rel)
    for rel in sorted(p["files"]):  # the base of a merge file is always the pack's own current bytes
        if m["files"].get(rel, {}).get("policy") == "merge":
            write_atomic(root / st / "base" / rel, data(m, rel))
    for f in sorted((root / st / "base").rglob("*")) if (root / st / "base").is_dir() else []:
        rel = f.relative_to(root / st / "base").as_posix()
        if f.is_file() and rel not in p["files"]:
            f.unlink()
            prune(root, f.relative_to(root).as_posix())
    write_atomic(root / st / "installed.json", record(m, p))


def install(
    root: Path,
    arg: str,
    keep: set = frozenset(),
    dry_run: bool = False,
    out: Out = print,
    sha: str = "",
    unverified: bool = False,
    project: str = "",
) -> int:
    """Install a pack, or update it when an older version is installed. 0 done, 1 refused or stopped. `arg` is a pack
    name, a pack folder or a pack file; a pack file is checked whole, unpacked into a scratch folder, installed from
    there by the same plan, and the scratch folder is removed (S16c BP4). A pack file with no sha256 refuses unless
    `unverified` (P-6). `project` runs project() after a successful install (P-3)."""
    if not is_pack_file(arg):
        rc, name = install_dir(root, arg, keep, dry_run, out, arg)
        return finish(root, rc, name, dry_run, out, project)
    try:
        sha_ok = bool(sha or sidecar_sha(Path(arg))[0])
        d = unpack(root, Path(arg), read_pack_file(Path(arg), sha, unverified))
    except Refused as e:
        out(f"BP {arg} REFUSED, nothing written:\n  {e}")
        return 1
    try:
        rc, name = install_dir(root, str(d), keep, dry_run, out, arg, not sha_ok)
    finally:
        shutil.rmtree(d)
        prune(root, d.relative_to(root).as_posix())
    return finish(root, rc, name, dry_run, out, project)


def finish(root: Path, rc: int, name: str, dry_run: bool, out: Out, ptitle: str) -> int:
    """The result of install(): with --project, the scaffold is built right after a successful install."""
    if rc == 0 and ptitle and not dry_run:
        return project(root, name, ptitle, False, out)
    return rc


def install_dir(
    root: Path, arg: str, keep: set, dry_run: bool, out: Out, label: str, unverified: bool = False
) -> tuple[int, str]:
    """install() of a pack name or folder: (0 done or 1 refused or stopped, the pack's name); `label` names the pack in
    a refusal; `unverified` marks a pack file installed with no sha256 (P-6)."""
    name = ""
    try:
        m = load_pack(pack_dir(root, arg))
        name = m["name"]
        old = state(root, name)
        if old and vtuple(old["version"]) > vtuple(m["version"]):
            raise Refused(f"downgrade {old['version']} -> {m['version']}: the engine never goes back")
        if old and old["version"] == m["version"]:
            out(f"BP {name} {m['version']}: already installed, nothing to do")
            return 0, name
        p = plan(root, m, set(keep))
        p["unverified"] = unverified
    except Refused as e:
        out(f"BP {label} REFUSED, nothing written:\n  {e}")
        return 1, name
    out(f"BP {name} {p['from'] + ' -> ' if p['from'] else ''}{m['version']}" + (" (dry run)" if dry_run else ""))
    for ln in p["lines"] + p["conflicts"]:
        out(ln)
    if p["conflicts"]:
        n = len(p["conflicts"])
        out(f"BP {name} STOPPED: {n} conflict(s), nothing written. Merge your edit by hand,")
        out("  or rerun with --keep <path> to keep your file as it is")
        return 1, name
    if not dry_run:
        apply(root, m, p, out)
    n = len(p["write"]) + len(p["delete"])
    done = "planned" if dry_run else "done"
    mark = " UNVERIFIED (no sha256 was checked)" if unverified else ""
    out(f"BP {name} {m['version']} {done}: {n} change(s), {len(set(p['skipped']))} skipped, 0 conflicts{mark}")
    return 0, name


def update(
    root: Path,
    arg: str,
    keep: set = frozenset(),
    dry_run: bool = False,
    out: Out = print,
    sha: str = "",
    unverified: bool = False,
) -> int:
    """Update an installed pack to the version at `arg` (a pack folder or a pack file; a name reads the author's
    folder in AI-Agent/blueprints/)."""
    name = arg if NAME.match(arg) else ""
    if name and not state(root, name):
        out(f"BP {name}: not installed (install it first)")
        return 1
    return install(root, arg, keep, dry_run, out, sha, unverified)


# ---- removal --------------------------------------------------------------------------------------------------------
def member_files(root: Path) -> list[str]:
    """The vault's notes, views and canvases (marked project folders and system folders skipped)."""
    out = []
    for dirpath, _, names in walk_vault(root):
        for n in names:
            rel = (Path(dirpath) / n).relative_to(root).as_posix()
            if n.endswith((".md", ".base", ".canvas")) and not rel.startswith(SOURCE + "/"):
                out.append(rel)
    return out


def link_targets(text: str) -> set:
    """Link targets in a text, each in one form: wikilinks and embeds (in Dataview and Bases text too), Markdown links,
    quoted paths."""
    found = {a or b for a, b in MDTARGET.findall(text)}
    found |= set(LINK.findall(text)) | set(MDLINK.findall(text)) | set(QUOTED.findall(text))
    return {one_form(t) for t in found} - {""}


def one_form(path: str) -> str:
    """A link target or a path in the form in which the two are compared: percent codes decoded, no backslash at the
    end (an alias in a table leaves one), no `.`, `..` or empty part, letter case and Unicode form made equal."""
    plain = unicodedata.normalize("NFC", unquote(path).strip().rstrip("\\").strip())
    parts: list[str] = []
    for part in unicodedata.normalize("NFC", plain.casefold()).split("/"):
        if part == "..":
            parts[-1:] = []
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def release_hashes(root: Path) -> dict[str, str]:
    """{path: sha256} of the release's own files, from release_manifest.json; {} when there is none to read."""
    try:
        files = json.loads((root / "release_manifest.json").read_text(encoding="utf-8"))["files"]
        return {rel: e["sha256"] for rel, e in files.items()}
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return {}


def usage(root: Path, old: dict) -> tuple[set, set]:
    """(link targets, frontmatter keys) of the files that a member wrote or changed. A file that still has the hash of
    the release's list or of the pack's record is nobody's note. Of a changed pack note the keys count, and the links
    when its body differs too: a note migration changes the frontmatter alone."""
    links, keys = set(), set()
    core, own = release_hashes(root), old["files"]
    for rel in member_files(root):
        data = (root / rel).read_bytes()
        if (rel in core or rel in own) and sha256(data) in (core.get(rel), own.get(rel)):
            continue
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        if rel not in own or not only_frontmatter_differs(root, old["name"], rel):
            links |= link_targets(text)
        if rel.endswith(".md") and text.startswith("---\n") and "\n---" in text[3:]:
            keys |= set(FM_KEY.findall(text[4 : text.index("\n---", 3)]))
    return links, keys


def linked(rel: str, links: set) -> bool:
    """True when the last part of a link (from link_targets) is the file's name, with or without its extension. It is
    loose on purpose: one yes too many leaves a file behind, one no too many deletes a file that a note needs."""
    p = PurePosixPath(one_form(rel))
    return any(t.split("/")[-1] in (p.stem, p.name) for t in links)


def kept_links(root: Path, old: dict, links: set) -> set:
    """The member's links plus the links of every pack note they keep, until nothing new is kept (a kept start note
    keeps the view it embeds)."""
    done: set = set()
    while True:
        new = [
            r
            for r in sorted(old["files"])
            if r not in done and r.endswith(".md") and (root / r).is_file() and linked(r, links)
        ]
        if not new:
            return links
        for r in new:
            done.add(r)
            links = links | link_targets((root / r).read_text(encoding="utf-8", errors="replace"))


def prune(root: Path, rel: str) -> None:
    """Remove the folders a removed file leaves empty, up to (never including) a top-level folder, AI-Agent/skills or
    AI-Agent/schema."""
    d = PurePosixPath(rel).parent
    while len(d.parts) > 1 and d.as_posix() not in ("AI-Agent/skills", "AI-Agent/schema"):
        try:
            (root / d).rmdir()
        except OSError:
            return
        d = d.parent


def stays(f: Path, gone: set) -> bool:
    """True when something of `f` is still there after the files in `gone` and the folders they empty are away."""
    if f in gone:
        return False
    if f.is_symlink() or not f.is_dir():
        return True
    inside = list(f.iterdir())
    return not inside or any(stays(x, gone) for x in inside)


def plan_left(root: Path, old: dict, ctx: dict, out: Out) -> None:
    """Name a skill folder that the removal cannot take away, because it holds what the pack did not record."""
    rel = skill_rel(old["name"])
    folder = (root / rel).parent
    if rel not in old["files"] or not folder.is_dir() or ((root / rel).is_file() and rel not in ctx["delete"]):
        return
    gone = {root / r for r in ctx["delete"]}
    names = sorted(x.name for x in folder.iterdir() if stays(x, gone))
    if not names:
        return
    from privacy_local import shown  # only where something is left: the import is not free

    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    held = ", ".join(shown(n) for n in names[:3])
    out(f"  LEFT {PurePosixPath(rel).parent.as_posix()}/  (it still holds: {held}{more})")


def only_frontmatter_differs(root: Path, name: str, rel: str) -> bool:
    """True when the file and its merge base differ only above the body (a note migration's mark, C20)."""
    base = root / STATE / name / "base" / rel
    if not base.is_file() or not rel.endswith(".md"):
        return False

    def body(b: bytes) -> bytes:
        b = b.replace(b"\r\n", b"\n")  # an editor or Python on Windows writes CRLF; the line ending is no edit
        return b.split(b"\n---\n", 1)[-1] if b.startswith(b"---\n") else b

    return body(base.read_bytes()) == body((root / rel).read_bytes())


def plan_remove_file(root: Path, old: dict, rel: str, ctx: dict, out: Out) -> None:
    """One recorded file of a removal: kept, rewritten (kept keys) or deleted."""
    f, name = root / rel, old["name"]
    if not f.is_file():
        return
    if rel == ext_rel(name):
        if ctx["keep_keys"]:
            sch = {k: v for k, v in old["schema"].get("keys", {}).items() if k in ctx["keep_keys"]}
            cls = {c: [k for k in ks if k in sch] for c, ks in (old["schema"].get("classes") or {}).items()}
            ctx["write"][rel] = schema_text(
                name,
                old["version"],
                {"keys": sch, "classes": cls},
                "; kept: your notes use these keys, the file is yours now",
            )
            out(f"  KEPT-KEYS {rel}  ({', '.join(sorted(sch))}: your notes use them; the file is yours now)")
        else:
            ctx["delete"].append(rel)
            out(f"  DELETE {rel}")
    elif linked(rel, ctx["links"]):
        out(f"  KEPT-LINKED {rel}  (your notes link to it: it stays and is yours now)")
    elif sha256(f.read_bytes()) == old["files"][rel]:
        ctx["delete"].append(rel)
        out(f"  DELETE {rel}")
    else:
        hint = (
            "; only its frontmatter differs, as a note migration leaves it: delete it by hand if you never edited it"
            if only_frontmatter_differs(root, name, rel)
            else ""
        )
        out(f"  KEPT-EDITED {rel}  (you edited it: it stays and is yours now{hint})")


def plan_remove_types(root: Path, old: dict, used: set) -> bytes | None:
    """types.json without the pack's keys that no other pack declares, no note uses and nobody changed."""
    f = root / TYPES
    if not f.is_file():
        return None
    doc = json.loads(f.read_text(encoding="utf-8"))
    others = {k for n, s in installed(root).items() if n != old["name"] for k in s.get("obsidian_types", {})}
    t = doc.get("types", {})
    drop = [
        k
        for k in old.get("types_added", [])
        if k not in others and k not in used and t.get(k) == old["obsidian_types"].get(k)
    ]
    for k in drop:
        t.pop(k)
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8") if drop else None


def plan_remove_register(root: Path, old: dict, ctx: dict, out: Out) -> None:
    """A removal drops the register row of the pack's skill when the skill goes (S18 T2); a kept skill keeps it."""
    rel = skill_rel(old["name"])
    if rel in old["files"] and (rel in ctx["delete"] or not (root / rel).is_file()):
        reg = register_text(root, rel, False)
        if reg is not None:
            ctx["write"][REGISTER] = reg
            out(f"  REGISTER {REGISTER}  (-{rel})")


def remove(root: Path, name: str, dry_run: bool = False, out: Out = print) -> int:
    """Remove an installed pack: unedited files go; linked, edited and used things stay and become the member's."""
    old = state(root, name)
    if not old:
        out(f"BP {name}: not installed")
        return 1
    needed = [n for n, r in installed(root).items() if n != name and name in dep_names(r)]
    if needed:
        out(f"BP {name} REFUSED, nothing removed:\n  {', '.join(needed)} depends on {name}: remove {needed[0]} first")
        return 1
    links, used = usage(root, old)
    links = kept_links(root, old, links)
    others_keys = {k for n, s in installed(root).items() if n != name for k in s.get("schema", {}).get("keys", {})}
    keep_keys = {k for k in old.get("schema", {}).get("keys", {}) if k in used and k not in others_keys}
    ctx = {"links": links, "keep_keys": keep_keys, "write": {}, "delete": []}
    out(f"BP {name} {old['version']}: remove" + (" (dry run)" if dry_run else ""))
    for rel in sorted(old["files"]):
        plan_remove_file(root, old, rel, ctx, out)
    types = plan_remove_types(root, old, used)
    if types is not None:
        ctx["write"][TYPES] = types
    plan_remove_register(root, old, ctx, out)
    plan_left(root, old, ctx, out)
    if dry_run:
        return 0
    st = root / STATE / name  # the pack's state: installed.json and base/<path> of the files it records (no walk)
    recorded = [f"{STATE}/{name}/installed.json"]
    recorded += [f"{STATE}/{name}/base/{r}" for r in sorted(old["files"]) if (st / "base" / r).is_file()]
    z = make_backup(
        root, sorted(set(ctx["write"]) | set(ctx["delete"]) | set(recorded)), [], f"bp-{name}-{old['version']}"
    )
    out(f"  BACKUP {z.relative_to(root).as_posix()}")
    for rel, b in ctx["write"].items():
        write_atomic(root / rel, b)
    for rel in ctx["delete"] + recorded:
        (root / rel).unlink()
        prune(root, rel)
    for d in sorted(old["folders"], key=len, reverse=True):
        if (root / d).is_dir() and not any((root / d).iterdir()):
            (root / d).rmdir()
            prune(root, d)
    out(f"BP {name} removed: {len(ctx['delete'])} file(s) deleted")
    return 0


# ---- the project scaffold (P-3) -------------------------------------------------------------------------------------
def uuid7() -> str:
    """A version-7 UUID (48-bit Unix milliseconds, then random bits), the id format of the note contract."""
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rnd = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | (0x7 << 76) | ((rnd >> 62) & 0xFFF) << 64 | (0b10 << 62) | (rnd & ((1 << 62) - 1))
    return str(uuid.UUID(int=value))


def project_folder(ptitle: str) -> str:
    """01-Projects/<Project-Title>: whitespace runs become one hyphen; a title with a path part or nothing refuses."""
    word = "-".join(ptitle.split())
    if not word or word in (".", "..") or any(c in word for c in '/\\:*?"<>|'):
        raise Refused(f"project title {ptitle!r}: words only (no slash, colon or other path character)")
    return f"01-Projects/{word}"


def fill_placeholders(text: str, ptitle: str, today: str) -> str:
    """The placeholders the pack templates use: the title, today's date and a fresh note id; anything else stays."""
    text = TP_TITLE.sub(lambda _: ptitle, text)
    text = TP_DATE.sub(today, text)
    return TP_UUID.sub(lambda _: uuid7(), text)


def project(root: Path, name: str, ptitle: str, dry_run: bool = False, out: Out = print) -> int:
    """Copy Templates/<Title>/Project/ of an installed pack into 01-Projects/<Project-Title>/, filling the title, the
    date and the note ids; project.md becomes the folder note <Project-Title>.md. Never overwrites;
    the files belong to the member: installed.json does not list them and remove and update never touch them.
    0 done, 1 refused."""
    if not state(root, name):
        out(f"BP {name}: not installed (install it first)")
        return 1
    src = root / f"Templates/{title(name)}/Project"
    names = sorted(
        (Path(d) / f).relative_to(src).as_posix()
        for d, _, fs in walk_vault(root, src.relative_to(root).as_posix())
        for f in fs
    )
    if not names:
        out(f"BP {name}: no Project scaffold (the pack ships nothing in Templates/{title(name)}/Project/)")
        return 1
    try:
        dst = project_folder(ptitle)
    except Refused as e:
        out(f"BP {name} REFUSED, nothing written:\n  {e}")
        return 1
    if in_project(root, f"{dst}/x"):
        out(f"BP {name} REFUSED, nothing written:\n  {dst} is a project repository (it holds {PROJECT_MARKER})")
        return 1
    today = dt.date.today().isoformat()
    made = skipped = 0
    out(f"BP {name}: project {ptitle!r} in {dst}/" + (" (dry run)" if dry_run else ""))
    for rel in names:
        target = f"{dst}/{rel}" if rel != "project.md" else f"{dst}/{dst.rsplit('/', 1)[1]}.md"  # the folder note
        if (root / target).exists():
            skipped += 1
            out(f"  SKIP-EXISTS {target}")
            continue
        made += 1
        out(f"  CREATE {target}")
        if not dry_run:
            raw = (src / rel).read_bytes()
            try:
                raw = fill_placeholders(raw.decode("utf-8"), ptitle, today).encode("utf-8")
            except UnicodeDecodeError:
                pass  # a binary file is copied as it is
            write_atomic(root / target, raw)
    out(f"BP {name} project: {made} file(s) {'planned' if dry_run else 'created'}, {skipped} skipped")
    return 0


# ---- reading --------------------------------------------------------------------------------------------------------
def list_packs(root: Path, out: Out = print) -> int:
    """The author's packs in AI-Agent/blueprints/ (none in a member's vault), then every installed pack."""
    inst = installed(root)
    for d in shipped(root):
        m = json.loads((d / "blueprint.json").read_text(encoding="utf-8"))
        have = inst.get(m["name"], {}).get("version", "-")
        out(f"{m['name']:16} {m['version']:10} installed {have:10} {(m.get('summary') or {}).get('en', '')}")
    for n in sorted(set(inst) - {d.name for d in shipped(root)}):
        out(f"{n:16} {'-':10} installed {inst[n]['version']:10} (installed from a pack folder or file)")
    return 0


def show(root: Path, arg: str, out: Out = print) -> int:
    """A pack's title, files, folders and keys."""
    try:
        m = load_pack(pack_dir(root, arg))
    except Refused as e:
        out(f"BP {arg}: {e}")
        return 1
    out(f"{m['name']} {m['version']} (requires {m.get('requires', '-')}): {(m.get('title') or {}).get('en', '')}")
    out(f"  {(m.get('summary') or {}).get('en', '')}")
    for rel, e in sorted(m["files"].items()):
        out(f"  file   {rel}  ({e['policy']})")
    for d in m.get("folders", []):
        out(f"  folder {d}")
    for k, v in sorted((m.get("schema", {}).get("keys") or {}).items()):
        out(f"  key    {k}: {v['type']}")
    return 0


def status(root: Path, out: Out = print) -> int:
    """Each installed pack: its version, the files you changed, skipped and deleted."""
    inst = installed(root)
    if not inst:
        out("BP no blueprint installed")
    for n, s in inst.items():
        edited = [r for r, h in s["files"].items() if (root / r).is_file() and sha256((root / r).read_bytes()) != h]
        counts = f"{len(edited)} edited, {len(s['skipped'])} skipped, {len(s.get('deleted', []))} deleted by you"
        out(f"{n} {s['version']}: {len(s['files'])} file(s), {counts}")
        for r in edited:
            out(f"  edited  {r}")
    return 0


# ---- lint -----------------------------------------------------------------------------------------------------------
def tag_key(t: str) -> str:
    """The audit's FM-tag-variant spelling key: case, _ against -, a trailing plural s."""
    return re.sub(r"(?<=[a-z])s$", "", str(t).lower().replace("_", "-"))


def frontmatter_of(text: str) -> dict:
    """A Markdown file's frontmatter mapping ({} when there is none or it does not parse as YAML)."""
    import yaml

    if not text.startswith("---\n") or "\n---" not in text[3:]:
        return {}
    raw = re.sub(r"<%.*?%>", "x", text[4 : text.index("\n---", 3)])  # a Templater placeholder is not YAML
    try:
        fm = yaml.safe_load(raw)
    except yaml.YAMLError:
        return {}
    return fm if isinstance(fm, dict) else {}


def core_tags(root: Path) -> set:
    """Tags of the core's notes: the release overlay's in a source tree, else the tree's own notes outside packs."""
    base = root / "AI-Agent/release-overlay"
    top = base if base.is_dir() else root
    tags = set()
    for dirpath, _, names in walk_vault(top):
        for n in names:
            if n.endswith(".md") and SOURCE not in Path(dirpath).as_posix():
                tg = frontmatter_of((Path(dirpath) / n).read_text(encoding="utf-8", errors="replace")).get("tags")
                tags |= {str(t) for t in tg} if isinstance(tg, list) else set()
    return tags


def lint_file(m: dict, rel: str, ctags: dict) -> list[str]:
    """Findings on one pack file: ASCII name, a skill's name and args, note types, tag variants of core tags."""
    bad = [] if ASCII_PATH.match(rel) else [f"ascii-name {rel}"]
    if m["files"][rel].get("policy") not in POLICIES:
        bad.append(f"policy {rel}: {m['files'][rel].get('policy')!r}")
    if not rel.endswith(".md"):
        return bad
    fm = frontmatter_of(data(m, rel).decode("utf-8", errors="replace"))
    if rel.endswith("/SKILL.md"):
        args = fm.get("args")
        if fm.get("name") != f"bp-{m['name']}":
            bad.append(f"skill-name {rel}: name must be bp-{m['name']}")
        if not isinstance(args, dict) or not all(
            str(args.get(k) or "").strip() for k in ("input", "output", "consumer")
        ):
            bad.append(f"skill-args {rel}: args input, output and consumer are required")
    elif fm.get("type") not in NOTE_TYPES:
        bad.append(f"note-type {rel}: type {fm.get('type')!r} (format 1 uses {', '.join(NOTE_TYPES)})")
    for t in fm.get("tags") if isinstance(fm.get("tags"), list) else []:
        c = ctags.get(tag_key(t))
        if c is not None and c != str(t):
            bad.append(f"tag-variant {rel}: {t!r} is a variant of the core tag {c!r}")
    return bad


def missing_parts(m: dict) -> list[str]:
    """P-1: a base pack (no depends) needs its area note, a template, its skill and a license; an add-on needs its
    skill. Each finding names the part and the path that was expected."""
    name, t, files = m["name"], title(m["name"]), m["files"]
    bad = []
    if not m.get("depends"):
        if f"02-Areas/{t}/{t}.md" not in files:
            bad.append(f"missing-part area-note: expected 02-Areas/{t}/{t}.md")
        if not any(r.startswith(f"Templates/{t}/") for r in files):
            bad.append(f"missing-part template: expected at least one file under Templates/{t}/")
        if not str(m.get("license") or "").strip():
            bad.append('missing-part license: expected a non-empty "license" in blueprint.json')
    if skill_rel(name) not in files:
        bad.append(f"missing-part skill: expected {skill_rel(name)}")
    return bad


def lint_pack(root: Path, m: dict, ctags: dict) -> list[str]:
    """Findings on one pack against the core (paths, keys, tags); a core path in the pack is core_under_packs'."""
    bad = [f"namespace {r}" for r in sorted(m["files"]) if not in_namespace(m["name"], r)]
    bad += [f"namespace {d}" for d in m.get("folders", []) if not in_namespace(m["name"], d)]
    for k in ("title", "summary"):
        if not (m.get(k) or {}).get("en"):
            bad.append(f"{k}: an English {k} is required")
    bad += missing_parts(m)
    have = {k: ((v or {}).get("type"), "core") for k, v in (load_yaml(root / CORE_SCHEMA).get("keys") or {}).items()}
    for k, v in sorted((m.get("schema", {}).get("keys") or {}).items()):
        if k in have and have[k][0] != v.get("type"):
            bad.append(f"schema-key-type {k}: {v.get('type')} here, {have[k][0]} in the core")
    bad += [f"schema-class {c}" for c in (m.get("schema", {}).get("classes") or {}) if c not in CLASSES]
    for rel in sorted(m["files"]):
        bad += lint_file(m, rel, ctags)
    return bad


def lint_pairs(packs: list[dict]) -> list[str]:
    """Findings between packs: a shared path or namespace, a key typed two ways."""
    bad = []
    for i, a in enumerate(packs):
        for b in packs[i + 1 :]:
            if set(namespaces(a["name"])) & set(namespaces(b["name"])) or set(a["files"]) & set(b["files"]):
                bad.append(f"{a['name']} + {b['name']}: shared path or namespace")
            ka, kb = (a.get("schema", {}).get("keys") or {}), (b.get("schema", {}).get("keys") or {})
            bad += [
                f"{a['name']} + {b['name']}: key {k} typed {ka[k].get('type')} and {kb[k].get('type')}"
                for k in sorted(set(ka) & set(kb))
                if ka[k].get("type") != kb[k].get("type")
            ]
    return bad


def core_under_packs(packs: list[dict], core: set) -> list[str]:
    """C4: a core path under any pack's namespace (the core never ships there)."""
    return [f"core-under-pack {r} ({m['name']})" for m in packs for r in sorted(core) if in_namespace(m["name"], r)]


def beside(d: Path) -> dict[str, str]:
    """{name: version} of the pack folders that sit next to pack folder `d` (a readable blueprint.json each)."""
    found = {}
    for p in sorted(d.parent.iterdir()) if d.parent.is_dir() else []:
        try:
            m = json.loads((p / "blueprint.json").read_text(encoding="utf-8"))
            found[m["name"]] = m["version"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def lint(root: Path, dirs: list[Path], core: set | None = None) -> list[str]:
    """Every lint finding on the given packs (all shipped packs when empty); `core` is the core's file list."""
    core = core_files(root) if core is None else core
    ctags = {}
    for t in sorted(core_tags(root)):
        ctags.setdefault(tag_key(t), t)
    packs, bad = [], []
    for d in dirs or shipped(root):
        try:
            packs.append(load_pack(d))
        except Refused as e:
            bad.append(f"{d.name}: {e}")
    have = {n: r["version"] for n, r in installed(root).items()}
    for d in dirs or shipped(root):
        have |= beside(d)  # a dependency may sit beside the pack folder being built
    have |= {m["name"]: m["version"] for m in packs}
    for m in packs:
        bad += [f"{m['name']}: {x}" for x in lint_pack(root, m, ctags) + dep_problems(m, have)]
    return bad + lint_pairs(packs) + core_under_packs(packs, core)


def report(root: Path, dirs: list[Path], out: Out = print) -> int:
    """Read-only: what each pack would meet in this vault (files it would skip, folders it would use, tag variants)."""
    vt = {}
    for dirpath, _, names in walk_vault(root):
        for n in names:
            if n.endswith(".md"):
                tg = frontmatter_of((Path(dirpath) / n).read_text(encoding="utf-8", errors="replace")).get("tags")
                for t in tg if isinstance(tg, list) else []:
                    vt.setdefault(tag_key(t), set()).add(str(t))
    for d in dirs or shipped(root):
        m = load_pack(d)
        skips = [r for r in sorted(m["files"]) if (root / r).exists()]
        used = [f for f in m.get("folders", []) if (root / f).is_dir()]
        tags = sorted(
            {
                str(t)
                for r in m["files"]
                if r.endswith(".md")
                for t in frontmatter_of(data(m, r).decode("utf-8")).get("tags") or []
            }
        )
        variants = [f"{t} ~ {sorted(vt[tag_key(t)] - {t})}" for t in tags if vt.get(tag_key(t), set()) - {t}]
        head = f"REPORT {m['name']}: {len(skips)} file(s) would be skipped, {len(used)} folder(s) exist"
        out(f"{head}, {len(variants)} tag variant(s)")
        for x in skips + [f"folder {f}" for f in used] + [f"tag {v}" for v in variants]:
            out(f"  {x}")
    return 0


# ---- command line ---------------------------------------------------------------------------------------------------
def options(argv: list[str]) -> tuple[list[str], dict]:
    """(positional arguments, {keep: --keep paths, sha256, out, project, dry_run, report, unverified})."""
    pos, o, i = [], {"keep": set(), "sha256": "", "out": "", "project": ""}, 0
    while i < len(argv):
        if argv[i] in ("--keep", "--sha256", "--out", "--project") and i + 1 < len(argv):
            if argv[i] == "--keep":
                o["keep"].add(argv[i + 1])
            else:
                o[argv[i][2:]] = argv[i + 1]
            i += 2
            continue
        if argv[i] not in ("--dry-run", "--report", "--unverified"):
            pos.append(argv[i])
        i += 1
    flags = {"dry_run": "--dry-run" in argv, "report": "--report" in argv, "unverified": "--unverified" in argv}
    return pos, o | flags


def lint_command(root: Path, args: list[str], rep: bool) -> int:
    """blueprint.py lint: the findings on the named packs (all shipped packs when none), or --report."""
    dirs = [pack_dir(root, a) for a in args]
    if rep:
        return report(root, dirs)
    bad = lint(root, dirs)
    for b in bad:
        print(f"LINT {b}")
    print(f"BLUEPRINT-LINT {'clean' if not bad else 'findings'} ({len(bad)})")
    return 1 if bad else 0


def command(op: str, args: list[str], o: dict, root: Path) -> Callable[[], int] | None:
    """The run for one command line, None when the arguments do not fit."""
    one = {
        "install": lambda a: install(
            root, a, o["keep"], o["dry_run"], sha=o["sha256"], unverified=o["unverified"], project=o["project"]
        ),
        "update": lambda a: update(root, a, o["keep"], o["dry_run"], sha=o["sha256"], unverified=o["unverified"]),
        "remove": lambda a: remove(root, a, o["dry_run"]),
        "show": lambda a: show(root, a),
        "pack": lambda a: pack_file(root, Path(a), Path(o["out"])),
    }
    if op in one and len(args) == 1 and (op != "pack" or o["out"]):
        return lambda: one[op](args[0])
    if op == "project" and len(args) == 2:
        return lambda: project(root, args[0], args[1], o["dry_run"])
    if op in ("list", "status") and not args:
        return lambda: list_packs(root) if op == "list" else status(root)
    if op == "lint":
        return lambda: lint_command(root, args, o["report"])
    return None


def main(argv: list[str] | None = None) -> int:
    """See the module docstring."""
    force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    pos, o = options(argv)
    run = command(pos[0], pos[1:], o, VAULT.resolve()) if pos else None
    if run is None:
        print(f"blueprint: bad arguments {argv!r} (see --help)", file=sys.stderr)
        return 2
    return run()


if __name__ == "__main__":
    sys.exit(main())
