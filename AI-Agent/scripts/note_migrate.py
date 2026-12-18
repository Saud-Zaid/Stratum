#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""note_migrate.py — run a release's note migrations on a vault: add-only, rehearsed, backed up, recorded.

Usage:
  python AI-Agent/scripts/note_migrate.py --check                 pending migrations and notes changed back since
  python AI-Agent/scripts/note_migrate.py --rehearse <folder>     the full diff, into a folder outside the vault
  python AI-Agent/scripts/note_migrate.py --apply [--yes]         back up the touched notes, then write them
  options: --vault <dir> (default: $VAULT, else this vault), --migrations <dir> (default: migrations/notes/ here)

A migration is `migrations/notes/<NNNN>-<name>.py` with `ID` (its file name without .py), `NEEDS_ID` (default true),
`PREFIXES` (the folders it reads, each ending in /) and `transform(rel, text) -> text`. NEEDS_ID true takes only notes
with an `id:` line; false takes only notes without one (the kind that adds it). A transform must be idempotent.
Pending = shipped and not in the ledger `.vault-release/note-migrations.json`, which keeps every note's SHA-256 before
and after; a note whose text is back at its before-hash (a phone sync wrote the old copy back) is reported by --check
and applied again by --apply. Off-shape notes (no frontmatter, CR line ends, byte-order mark, not UTF-8, frontmatter not
closed or not a plain block mapping, symlink, the wrong `id` state) are skipped and listed, never forced. A change that
is not add-only (add_only.check_text), a transform that fails or changes its own output, or too little free space
(twice the touched notes plus 50 MB) refuses the whole run before any write. The backup is release_files.make_backup's,
the one upgrade_core.py makes (touched files plus a hash manifest), so restore_pre_upgrade.py undoes it. upgrade_core.py
runs the same plan for the migrations a release ships: rehearsed before its yes, applied after the framework (run()).
Standard library only.
Exit code: 0 done (or nothing to do; --check: nothing pending or reverted), 1 refused, cancelled, or something to do
(--check), 2 bad arguments, a bad migration file or an unreadable ledger.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import add_only
from release_files import RELEASE_DIR, UpgradeError, make_backup, read_installed, safe_rel, sha256, write_atomic

LEDGER = f"{RELEASE_DIR}/note-migrations.json"
FILE_NAME = re.compile(r"^\d{4}-[a-z0-9][a-z0-9-]*\.py$")
KEY = re.compile(r"^[A-Za-z_][\w-]*:(\s|$)")
ID_LINE = re.compile(r"^id:(\s|$)")
FREE_MARGIN = 50_000_000
PROJECT_MARKER = ".stratum-project"  # S16: _vaultlib.PROJECT_MARKER (this file is standard library only, so a copy)
SHOW = 20  # skip and refusal lines printed; the rest are in the files
SHOW_DIFF = 200  # diff lines a rehearsal prints; the whole diff is in diff.patch
TRANSFORM_ERRORS = (ArithmeticError, AttributeError, LookupError, NameError, RuntimeError, TypeError, ValueError)
SYNC_WARNING = (
    "NOTE-MIGRATE before the notes are written: close Obsidian and pause phone sync (Obsidian Sync, iCloud, "
    "Syncthing) until the run ends, or a synced device may write the old notes back"
)


class MigrationError(Exception):
    """A migration file, the ledger or an argument is unusable."""


def load_code(name: str, code: str) -> dict:
    """One migration from its file name and source: {id, needs_id, prefixes, transform}."""
    stem = name[:-3]
    ns: dict = {"__name__": "note_migration_" + stem.replace("-", "_")}
    try:
        exec(compile(code, name, "exec"), ns)
    except (SyntaxError, *TRANSFORM_ERRORS) as e:
        raise MigrationError(f"{name} does not load: {e.__class__.__name__}: {e}") from e
    prefixes = ns.get("PREFIXES")
    if ns.get("ID") != stem:
        raise MigrationError(f"{name}: ID must be {stem!r}, not {ns.get('ID')!r}")
    if not isinstance(prefixes, (tuple, list)) or not prefixes or not all(_prefix_ok(p) for p in prefixes):
        raise MigrationError(f"{name}: PREFIXES must be vault folders, each ending in /")
    if not callable(ns.get("transform")) or not isinstance(ns.get("NEEDS_ID", True), bool):
        raise MigrationError(f"{name}: needs transform(rel, text) and a true or false NEEDS_ID")
    return {"id": stem, "needs_id": ns.get("NEEDS_ID", True), "prefixes": tuple(prefixes), "transform": ns["transform"]}


def _prefix_ok(p: object) -> bool:
    """A relative folder inside the vault, written with a trailing slash."""
    if not isinstance(p, str) or not p.endswith("/"):
        return False
    try:
        safe_rel(p.rstrip("/"))
    except UpgradeError:
        return False
    return True


def load_files(items: list[tuple[str, str]]) -> list[dict]:
    """Migrations from (file name, source) pairs, in file-name order; other names are ignored."""
    return [load_code(n, c) for n, c in sorted(items) if FILE_NAME.match(n)]


def load_dir(d: Path) -> list[dict]:
    """The migrations of one folder."""
    if not d.is_dir():
        raise MigrationError(f"no migrations folder: {d}")
    return load_files([(p.name, p.read_text(encoding="utf-8")) for p in d.glob("*.py") if p.is_file()])


def load_ledger(root: Path) -> dict:
    """The ledger of applied migrations; an empty one when the vault has none."""
    f = root / LEDGER
    if not f.is_file():
        return {"format": 1, "applied": []}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise MigrationError(f"{LEDGER} is unreadable: {e}") from e
    if not isinstance(d, dict) or d.get("format") != 1 or not isinstance(d.get("applied"), list):
        raise MigrationError(f"{LEDGER} is unreadable: not a format-1 ledger")
    return d


def shape(raw: bytes) -> tuple[str, bool]:
    """('' or the skip reason, whether the frontmatter has an id line), on the standard library alone."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8", False
    if text.startswith("\ufeff"):
        return "byte-order mark", False
    if "\r" in text:
        return "CR line ends", False
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\n") != add_only.FENCE:
        return "no frontmatter", False
    close = add_only.fm_close(lines)
    if close is None:
        return "frontmatter not closed", False
    return _keys(lines[1:close])


def _keys(block: list[str]) -> tuple[str, bool]:
    """Every top-level frontmatter line must be a plain `key:`; also whether one is `id:`."""
    has_id = False
    for ln in block:
        s = ln.rstrip("\n")
        if not s.strip() or s.lstrip().startswith("#") or s[0] in " \t-":
            continue
        if not KEY.match(s):
            return "frontmatter not a plain block mapping", False
        has_id = has_id or bool(ID_LINE.match(s))
    return "", has_id


def notes(root: Path, prefixes: tuple, projects: set | None = None) -> list[str]:
    """The .md files under the prefixes, as vault-relative paths (a symlinked folder is not entered). A folder holding
    the project marker is its own git repository (S16): it is not entered, and its path is added to `projects`."""
    found = set()
    for pre in prefixes:
        base = root / pre
        if not base.is_dir() or base.is_symlink():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            d = Path(dirpath)
            if PROJECT_MARKER in filenames:
                dirnames[:] = []
                if projects is not None:
                    projects.add(d.relative_to(root).as_posix())
                continue
            for f in filenames:
                if f.endswith(".md") and ((d / f).is_symlink() or (d / f).is_file()):
                    found.add((d / f).relative_to(root).as_posix())
    return sorted(found)


def _reverted(root: Path, entry: dict) -> list[str]:
    """Notes of an applied migration whose text is back at its before-hash."""
    out = []
    for rel, h in sorted(entry.get("notes", {}).items()):
        f = root / rel
        if h["before"] != h["after"] and f.is_file() and not f.is_symlink():
            if sha256(f.read_bytes()) == h["before"]:
                out.append(rel)
    return out


def _run(m: dict, rel: str, old: str) -> tuple[str, str]:
    """(new text, '') or ('', the refusal reason): the transform, then the add-only and idempotency rules."""
    try:
        new = m["transform"](rel, old)
        again = m["transform"](rel, new) if isinstance(new, str) else None
    except TRANSFORM_ERRORS as e:
        return "", f"transform failed: {e.__class__.__name__}: {e}"
    if not isinstance(new, str):
        return "", "transform did not return text"
    why = add_only.check_text(old, new)
    if why:
        return "", why
    if again != new:
        return "", "not idempotent: run on its own output the transform changes the note again"
    return new, ""


def _id_reason(needs_id: bool, has_id: bool) -> str:
    """The skip reason the migration's NEEDS_ID gives this note, or ''."""
    if needs_id and not has_id:
        return "no id"
    if has_id and not needs_id:
        return "has id"
    return ""


def _plan_note(root: Path, m: dict, rel: str, texts: dict, p: dict) -> None:
    """Plan one migration on one note, on top of what earlier migrations of this run planned for it."""
    if (root / rel).is_symlink():
        p["skips"].append((m["id"], rel, "symlink"))
        return
    raw = texts[rel].encode("utf-8") if rel in texts else (root / rel).read_bytes()
    why, has_id = shape(raw)
    why = why or _id_reason(m["needs_id"], has_id)
    if why:
        p["skips"].append((m["id"], rel, why))
        return
    old = raw.decode("utf-8")
    new, why = _run(m, rel, old)
    if why:
        p["refused"].append((m["id"], rel, why))
    elif new != old:
        p["steps"].append({"id": m["id"], "rel": rel, "before": sha256(raw), "after": sha256(new.encode("utf-8"))})
        p["changes"].setdefault(rel, [old, new])[1] = new
        texts[rel] = new


def plan(root: Path, migs: list[dict], ledger: dict) -> dict:
    """Pending migrations over their notes, and applied ones over their reverted notes; nothing is written.

    Returns {pending, again, changes {rel: [old, new]}, steps [{id, rel, before, after}], skips, refused, projects}."""
    done = {e["id"]: e for e in ledger["applied"]}
    p: dict = {"pending": [], "again": [], "changes": {}, "steps": [], "skips": [], "refused": [], "projects": set()}
    texts: dict = {}
    for m in migs:
        if m["id"] in done:
            rels = _reverted(root, done[m["id"]])
            p["again"] += rels
        else:
            p["pending"].append(m["id"])
            rels = notes(root, m["prefixes"], p["projects"])
        for rel in rels:
            _plan_note(root, m, rel, texts, p)
    return p


def report(p: dict, out: Callable) -> None:
    """The plan in a few lines: counts, skip reasons, the first skips and refusals."""
    reasons: dict = {}
    for _, _, why in p["skips"]:
        reasons[why] = reasons.get(why, 0) + 1
    out(
        f"NOTE-MIGRATE plan: {len(p['pending'])} pending {p['pending']}; {len(p['changes'])} note(s) to change"
        f" ({len(p['again'])} changed back since, applied again); {len(p['skips'])} skipped {reasons};"
        f" {len(p['refused'])} refused"
    )
    for prj in sorted(p.get("projects", ())):
        out(f"  PROJECT {prj}: not migrated (a project repository with its own git, {PROJECT_MARKER})")
    for mid, rel, why in p["skips"][:SHOW]:
        out(f"  SKIP    {mid} {rel}: {why}")
    for mid, rel, why in p["refused"][:SHOW]:
        out(f"  REFUSED {mid} {rel}: {why}")
    more = max(0, len(p["skips"]) - SHOW) + max(0, len(p["refused"]) - SHOW)
    if more:
        out(f"  ... {more} more line(s); --rehearse writes the whole skip list")


def _patch(p: dict) -> list[str]:
    """A unified diff of every change, old note against new note."""
    lines: list[str] = []
    for rel, (old, new) in p["changes"].items():
        a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
        lines += difflib.unified_diff(a, b, f"a/{rel}", f"b/{rel}", n=1)
    return lines


def rehearse(root: Path, p: dict, dest: Path, out: Callable) -> int:
    """Write the changed notes, diff.patch and skip-list.tsv into `dest` (outside the vault); print the diff."""
    dest = dest.resolve()
    if dest == root.resolve() or root.resolve() in dest.parents:
        raise MigrationError(f"--rehearse needs a folder outside the vault: {dest}")
    try:
        dest.mkdir(parents=True)
    except FileExistsError as e:
        raise MigrationError(f"--rehearse folder already exists: {dest}") from e
    for rel, (_, new) in p["changes"].items():
        (dest / "notes" / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / "notes" / rel).write_bytes(new.encode("utf-8"))  # the same bytes --apply writes
    patch = _patch(p)
    (dest / "diff.patch").write_text("".join(patch), encoding="utf-8", newline="")
    rows = "".join(f"{mid}\t{rel}\t{why}\n" for mid, rel, why in p["skips"])
    (dest / "skip-list.tsv").write_text(rows, encoding="utf-8", newline="")
    for ln in patch[:SHOW_DIFF]:
        out(ln.rstrip("\n"))
    if len(patch) > SHOW_DIFF:
        out(f"... {len(patch) - SHOW_DIFF} more diff line(s) in diff.patch")
    out(f"NOTE-MIGRATE rehearsal: {len(p['changes'])} note(s) would change; nothing was written to the vault; {dest}")
    return 0


def _space_ok(root: Path, p: dict, disk_usage: Callable, out: Callable) -> bool:
    """S3-1: free space must exceed twice the touched notes plus 50 MB."""
    need = 2 * sum(len(old.encode("utf-8")) for old, _ in p["changes"].values()) + FREE_MARGIN
    free = disk_usage(root).free
    if free > need:
        return True
    out(
        f"NOTE-MIGRATE REFUSED: not enough free space ({free} bytes free, more than {need} needed); nothing was written"
    )
    return False


def _warn(p: dict, opts: dict, out: Callable) -> None:
    """The sync warning before notes are written or a yes is asked, once per run: opts["warned"] is set when printed,
    so a run that rehearses and then applies (upgrade_core) prints it once."""
    if p["changes"] and not opts.get("warned"):
        out(SYNC_WARNING)
        opts["warned"] = True


def _confirm(ask: Callable, n: int) -> bool:
    """The yes before the writes; end of input counts as no."""
    try:
        word = ask(f"Apply the migrations to {n} note(s)? [y/N] ")
    except EOFError:
        return False
    return word.strip().lower() in ("y", "yes")


def _backup(root: Path, p: dict) -> Path:
    """release_files' backup of the touched notes and the ledger (removed on restore when this run creates it)."""
    inst = read_installed(root)
    had = (root / LEDGER).is_file()
    paths = list(p["changes"]) + ([LEDGER] if had else [])
    return make_backup(root, paths, [] if had else [LEDGER], inst["version"] if inst else "0.0.0")


def _record(ledger: dict, p: dict, backup: Path | None, root: Path) -> dict:
    """The ledger after this run: a new entry per pending migration, re-applied notes updated in place."""
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    done = {e["id"]: e for e in ledger["applied"]}
    bk = backup.relative_to(root).as_posix() if backup else None
    for mid in p["pending"]:
        skipped = {rel: why for m, rel, why in p["skips"] if m == mid}
        done[mid] = {"id": mid, "at": at, "backup": bk, "notes": {}, "skipped": skipped}
        ledger["applied"].append(done[mid])
    for st in p["steps"]:
        entry = done[st["id"]]
        entry["notes"][st["rel"]] = {"before": st["before"], "after": st["after"]}
        if st["id"] not in p["pending"]:
            entry.setdefault("applied_again", []).append({"rel": st["rel"], "at": at, "backup": bk})
    return ledger


def _write(root: Path, p: dict, ledger: dict, out: Callable) -> int:
    """Back up, write the notes and the ledger, then re-read each note once."""
    backup = _backup(root, p) if p["changes"] else None
    for rel, (_, new) in p["changes"].items():
        write_atomic(root / rel, new.encode("utf-8"))
    data = json.dumps(_record(ledger, p, backup, root), indent=2, ensure_ascii=False) + "\n"
    write_atomic(root / LEDGER, data.encode("utf-8"))
    back = [rel for rel, (_, new) in p["changes"].items() if (root / rel).read_bytes() != new.encode("utf-8")]
    for rel in back:
        out(f"  CHANGED BACK {rel}  (written, then changed again: is a sync still running?)")
    n, k = len(p["changes"]), len(p["pending"])
    out(f"NOTE-MIGRATE applied {n} note change(s); {k} migration(s) recorded in {LEDGER}")
    if backup:
        rel = backup.relative_to(root).as_posix()
        out(f"NOTE-MIGRATE backup {rel}; undo with: python AI-Agent/scripts/restore_pre_upgrade.py --from {rel}")
    if back:
        out(f"NOTE-MIGRATE re-check: {len(back)} note(s) changed back; pause sync, then run --apply again")
    return 1 if back else 0


def apply(root: Path, p: dict, ledger: dict, opts: dict, out: Callable) -> int:
    """The checks before the writes (free space; the sync warning; without opts["yes"] the yes), then the writes."""
    if not p["pending"] and not p["changes"]:
        out("NOTE-MIGRATE nothing to do")
        return 0
    if p["changes"]:
        if not _space_ok(root, p, opts["disk_usage"], out):
            return 1
        _warn(p, opts, out)
        if not opts["yes"] and not _confirm(opts["ask"], len(p["changes"])):
            out("NOTE-MIGRATE cancelled: nothing was written")
            return 1
    return _write(root, p, ledger, out)


def run(root: Path, migs: list[dict], dest: Path | None, opts: dict, out: Callable) -> int:
    """Plan against the vault's ledger, report, refuse the whole run if any note would lose or change a line; then
    rehearse into `dest`, or apply when it is None. opts: yes, ask, disk_usage, and warned (see _warn)."""
    ledger = load_ledger(root)
    p = plan(root, migs, ledger)
    report(p, out)
    if p["refused"]:
        out(f"NOTE-MIGRATE REFUSED: {len(p['refused'])} note(s) would lose or change a line; nothing was written")
        return 1
    if dest is None:
        return apply(root, p, ledger, opts, out)
    rc = rehearse(root, p, dest, out)
    _warn(p, opts, out)
    return rc


def check(root: Path, migs: list[dict], ledger: dict, out: Callable) -> int:
    """Pending migrations and notes back at their before-hash; writes nothing."""
    done = {e["id"] for e in ledger["applied"]}
    pend = [m["id"] for m in migs if m["id"] not in done]
    back = [(e["id"], rel) for e in ledger["applied"] for rel in _reverted(root, e)]
    for mid in pend:
        out(f"  PENDING  {mid}")
    for mid, rel in back:
        out(f"  REVERTED {rel}  ({mid}: back to its text before the migration; --apply writes it again)")
    out(f"NOTE-MIGRATE check: {len(pend)} pending, {len(back)} reverted")
    return 1 if pend or back else 0


def _args(argv: list[str] | None) -> argparse.Namespace:
    """The command line."""
    text = (__doc__ or "").strip()
    ap = argparse.ArgumentParser(
        prog="note_migrate",
        description=text,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="list pending migrations and reverted notes")
    mode.add_argument("--rehearse", metavar="FOLDER", default="", help="write the diff into FOLDER, outside the vault")
    mode.add_argument("--apply", action="store_true", help="back up and write the changes")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--vault", default="", help="the vault (default: $VAULT, else this vault)")
    ap.add_argument("--migrations", default="", help="the migrations folder (default: migrations/notes/ here)")
    return ap.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    out: Callable = print,
    ask: Callable = input,
    disk_usage: Callable = shutil.disk_usage,
) -> int:
    """Check, rehearse or apply; see the module docstring."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    args = _args(argv)
    here = Path(__file__).resolve().parent
    root = Path(args.vault or os.environ.get("VAULT") or here.parents[1])
    try:
        migs = load_dir(Path(args.migrations) if args.migrations else here / "migrations" / "notes")
        if args.check:
            return check(root, migs, load_ledger(root), out)
        dest = Path(args.rehearse) if args.rehearse else None
        return run(root, migs, dest, {"yes": args.yes, "ask": ask, "disk_usage": disk_usage}, out)
    except (MigrationError, UpgradeError) as e:
        out(f"note_migrate: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
