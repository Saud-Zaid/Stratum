# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""export_release.py — build the public release tree from the mother vault by a whitelist.

Usage: python AI-Agent/scripts/export_release.py --plan [--json]
       python AI-Agent/scripts/export_release.py --check [--json]
       python AI-Agent/scripts/export_release.py --write --out DIR        (not built yet: see the T-06 notes)

`--plan` classifies every tracked file of the mother vault by AI-Agent/config/export-manifest.yaml (first match wins; a file
no rule names stops the export) and prints what each action covers. `--check` is `--plan` plus the facts the build depends on:
the tools the manifest keeps exist, the sanitizers it names are implemented, and the overlay does not point outside the
release. Exit code: 0 the plan is complete, 1 a finding stops the export, 2 bad arguments or an unreadable manifest.
Standard library plus PyYAML.
"""
from __future__ import annotations

import codecs
import collections
import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vaultlib import arabic_in_python, force_utf8_stdio, scan_secrets, standard_parser  # noqa: E402

MANIFEST = "AI-Agent/config/export-manifest.yaml"
OVERLAY = "AI-Agent/release-overlay"
ACTIONS = ("copy", "sanitize", "overlay", "seed", "derive", "drop")
GUARD_RULES = ("private-layer", "work-folders")  # their prefixes are the owner's work folders, and only theirs
SHIPS_SOURCE = ("overlay", "copy", "sanitize")  # the actions that ship the bytes of a file of the vault


class ExportError(Exception):
    """A manifest or a tree that the export cannot use."""


def tracked_files(root: Path) -> list[str]:
    r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(root), "ls-files", "-z"], capture_output=True)
    if r.returncode != 0:
        raise ExportError(f"not a git repository: {root}")
    return sorted(p.decode("utf-8") for p in r.stdout.split(b"\0") if p)


def overlay_files(root: Path) -> list[str]:
    base = root / OVERLAY
    return sorted(f.relative_to(base).as_posix() for f in base.rglob("*") if f.is_file()) if base.is_dir() else []


def guarded_folders(manifest: dict) -> tuple[str, ...]:
    """The owner's work folders: the prefixes of the rules work-folders and private-layer, their one home."""
    rules = {r["id"]: r for r in manifest["rules"]}
    out: list[str] = []
    for rid in GUARD_RULES:
        if rid not in rules:
            raise ExportError(f"the export manifest has no rule {rid!r}: without it no work folder is guarded")
        rule = rules[rid]
        out += ([rule["prefix"]] if rule.get("prefix") else []) + list(rule.get("prefixes") or [])
    return tuple(out)


def _check_work_keys(manifest: dict) -> None:
    """Refuse a manifest that cannot say what may ship from the owner's work folders."""
    allow = manifest.get("work_folder_allow")
    if not isinstance(allow, list) or not all(isinstance(x, str) and x for x in allow):
        raise ExportError("work_folder_allow must be a list of non-empty strings")
    same = manifest.get("work_file_same")
    if not isinstance(same, list) or not all(_is_entry(x) for x in same):
        raise ExportError("work_file_same must be a list of {shipped: <path>, work: [<path>, ...]} entries")
    if len({x["shipped"] for x in same}) != len(same):
        raise ExportError("work_file_same names a shipped path twice: one entry lists all its work files")
    guarded_folders(manifest)


def _is_entry(entry: object) -> bool:
    """True for {shipped: <path>, work: [<path>, ...]}: the work files a shipped path may equal."""
    if not isinstance(entry, dict) or set(entry) != {"shipped", "work"} or not isinstance(entry["work"], list):
        return False
    paths = [entry["shipped"], *entry["work"]]
    return bool(entry["work"]) and all(isinstance(p, str) and p for p in paths)


def load_manifest(root: Path) -> dict:
    try:
        m = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))
        assert m["version"] == 1 and isinstance(m["rules"], list)
        ids = [r["id"] for r in m["rules"]]
        if len(ids) != len(set(ids)):
            raise ExportError("duplicate rule ids in the export manifest")
        for r in m["rules"]:
            if r["action"] not in ACTIONS:
                raise ExportError(f"rule {r['id']}: unknown action {r['action']!r}")
            if r["action"] in ("sanitize", "derive") and not r.get("via"):
                raise ExportError(f"rule {r['id']}: {r['action']} needs `via`")
        deny = m.get("privacy_denylist")
        if deny is not None and (not isinstance(deny, list) or not all(isinstance(x, str) and x for x in deny)):
            raise ExportError("privacy_denylist must be a list of non-empty strings")
        _check_work_keys(m)
        return _resolve_core_rules(m)
    except ExportError:
        raise
    except (OSError, KeyError, TypeError, AssertionError, yaml.YAMLError) as e:
        raise ExportError(f"unreadable manifest {MANIFEST}: {e.__class__.__name__}: {e}") from e


def classification_tests(root: Path) -> dict[str, set[str]]:
    c = yaml.safe_load((root / "AI-Agent/config/test-classification.yaml").read_text(encoding="utf-8")) or {}
    return {k: {e["path"] if isinstance(e, dict) else e for e in (c.get(k) or [])} for k in ("stratum_core", "mother_vault_drop", "excluded_duplicates")}


def keep_paths(manifest: dict, group_names: list[str] | None, which: str) -> set[str]:
    keep = manifest["keep"]
    if which == "scripts":
        names = [n for g in (group_names or []) for n in keep["scripts"][g]]
        return {f"AI-Agent/scripts/{n}.py" for n in names}
    return {f"AI-Agent/schema/{n}.py" for n in keep["schema"]}


def rule_matches(rule: dict, path: str, manifest: dict, tests: dict) -> bool:
    if rule.get("path") == path or path in (rule.get("paths") or []):
        return True
    if any(path.startswith(p) for p in ([rule["prefix"]] if "prefix" in rule else []) + (rule.get("prefixes") or [])):
        return True
    if rule.get("glob") and fnmatch.fnmatchcase(path, rule["glob"]):
        return True
    if rule.get("from_keep") is not None:
        which = "scripts" if rule["dir"].endswith("scripts") else "schema"
        return path in keep_paths(manifest, rule["from_keep"], which)
    if rule.get("tests"):
        return path in tests[rule["tests"]]
    return False


# ---- S9 R4: the core files ship as the owner's bytes (manifest `core:`) ---------------------------------------------
CORE_KEY = re.compile(r"^- (.+?)(?= \(|: )", re.M)  # an owner.md setting's key: the text before its hint or «: »
CORE_SPAN = re.compile(r"`([^`]+)`")
CORE_REPO_PATH = re.compile(r"AI-Agent/[^\s`]*")
LOCAL_FILES = {"AI-Agent/owner.local.md"}  # made on each machine, never shipped (S19b T-2)


def core_lists(manifest: dict) -> dict:
    """The manifest's `core:` key with every part present: identical, variant {path: max diff lines}, values_only,
    and retired_overlay (overlay files left on disk that the export no longer reads)."""
    core = manifest.get("core") or {}
    return {
        "identical": list(core.get("identical") or []),
        "variant": dict(core.get("variant") or {}),
        "values_only": list(core.get("values_only") or []),
        "retired_overlay": list(core.get("retired_overlay") or []),
    }


def _resolve_core_rules(manifest: dict) -> dict:
    """A rule with `from_core: <part>` matches the paths of that part of `core:` (as `from_keep` reads `keep:`)."""
    for r in manifest["rules"]:
        if r.get("from_core"):
            r["paths"] = core_lists(manifest)[r["from_core"]]
    return manifest


def live_overlay(root: Path, manifest: dict) -> set[str]:
    """The overlay files the export uses: every file under the overlay but the retired ones."""
    return set(overlay_files(root)) - set(core_lists(manifest)["retired_overlay"])


def diff_lines(a: str, b: str) -> int:
    """Lines added plus lines removed between two texts (the `+` and `-` lines of a unified diff)."""
    ops = difflib.SequenceMatcher(None, a.splitlines(), b.splitlines(), autojunk=False).get_opcodes()
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")


def _missing_repo_paths(text: str, shipped: set[str]) -> list[str]:
    """Backticked `AI-Agent/...` paths in `text` that no shipped file is or lies under (globs, placeholders skipped)."""
    toks = [t.rstrip(".,;:)") for span in CORE_SPAN.findall(text) for t in CORE_REPO_PATH.findall(span)]
    out = []
    for t in toks:
        if "*" in t or "<" in t or t in LOCAL_FILES or t in shipped:
            continue
        if any(s.startswith(t.rstrip("/") + "/") for s in shipped):
            continue
        if t not in out:
            out.append(t)
    return out


def _identical_problems(root: Path, p: str, ctx: dict) -> list[tuple[str, str, str]]:
    """CORE-OVERLAY, CORE-NOT-COPIED, CORE-PRIVATE and CORE-TOOL for one `identical` path."""
    out = []
    if p in ctx["overlay"]:
        out.append(("CORE-OVERLAY", p, "an identical core file must ship the owner's bytes, not an overlay copy"))
    action = ctx["files"].get(p, ("unclassified",))[0]
    if action != "copy":
        out.append(("CORE-NOT-COPIED", p, f"classified {action}, not copy"))
    if not (root / p).is_file():
        return out
    text = (root / p).read_text(encoding="utf-8")
    hit = next((d for d in ctx["deny"] if d.lower() in text.lower()), None)
    if hit:
        out.append(("CORE-PRIVATE", p, f"matched the privacy denylist term {hit!r}"))
    for t in _missing_repo_paths(text, ctx["shipped"]):
        out.append(("CORE-TOOL", p, f"names {t}, which the release does not ship"))
    return out


def _variant_and_key_problems(root: Path, core: dict) -> list[tuple[str, str, str]]:
    """CORE-DRIFT for a variant over its number; CORE-KEYS where a values_only overlay renames, adds or drops a key."""
    out = []
    for p, cap in sorted(core["variant"].items()):
        mine, theirs = root / p, root / OVERLAY / p
        if mine.is_file() and theirs.is_file():
            n = diff_lines(mine.read_text(encoding="utf-8"), theirs.read_text(encoding="utf-8"))
            if n > int(cap):
                out.append(("CORE-DRIFT", p, f"{n} diff lines against the overlay copy, over its number {cap}"))
    for p in core["values_only"]:
        mine, theirs = root / p, root / OVERLAY / p
        if mine.is_file() and theirs.is_file():
            a = CORE_KEY.findall(mine.read_text(encoding="utf-8"))
            b = CORE_KEY.findall(theirs.read_text(encoding="utf-8"))
            if a != b:
                only = f"owner only {sorted(set(a) - set(b))}, overlay only {sorted(set(b) - set(a))}"
                out.append(("CORE-KEYS", p, f"keys differ: {only}"))
    return out


RULE = re.compile(r"\bRL-\d{4}\b")
RULES, RULES_HISTORY = "AI-Agent/rules.md", "AI-Agent/rules-changelog.md"  # the history names rules that were removed
SCRIPT_NAME = re.compile(r"(?<![\w.~/-])(?:[\w.-]+/)*[\w.-]+\.(?:py|sh)\b")


def registry_rows(text: str) -> dict[str, str]:
    """{rule number: its «Enforced by» cell} of a rules registry."""
    rows, place = {}, 0
    for line in text.splitlines():
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
        if "Enforced by" in cells:
            place = cells.index("Enforced by")
        elif cells and place and RULE.fullmatch(cells[0]):
            rows[cells[0]] = cells[place] if len(cells) > place else ""
    return rows


def rule_problems(root: Path, files: Iterable[str]) -> list[tuple[str, str, str]]:
    """Does the rules registry tell the truth (SHW-T44)? A file cites a rule number that has no row, or a row names a
    script that is not there. [] for a tree with no registry. Whether a named script really refuses is a person's
    reading."""
    if not (root / RULES).is_file():
        return []
    rows, found = registry_rows((root / RULES).read_text(encoding="utf-8")), []
    for path in files:
        if path == RULES_HISTORY:
            continue
        cited = set(RULE.findall((root / path).read_text(encoding="utf-8", errors="replace")))
        found += [("rules", path, f"cites {n}, which has no row in {RULES}") for n in sorted(cited - set(rows))]
    for number, cell in rows.items():
        for name in dict.fromkeys(SCRIPT_NAME.findall(cell)):
            if not (root / (name if "/" in name else f"AI-Agent/scripts/{name}")).is_file():
                found.append(("rules", RULES, f"{number} says it is enforced by {name}, which is not there"))
    return found


def readme_problems(root: Path) -> list[tuple[str, str, str]]:
    """readme_check's findings on the overlay README (S14 step R): a release does not build with a README that fails.
    Relative links may name the overlay or the vault root, which together become the release."""
    import readme_check

    ov = root / OVERLAY
    if not (ov / "README.md").is_file():
        return []
    return [("README", "README.md", f) for f in readme_check.check(ov, [root])]


def blueprint_paths(shipping: set[str]) -> list[tuple[str, str, str]]:
    """S16c BP2: blueprint packs are sold one by one as pack files (blueprint.py pack), never shipped; a release that
    would ship any path under AI-Agent/blueprints/ does not build. The packs stay in the owner's vault as author
    sources."""
    return [
        ("BLUEPRINT-SHIPPED", p, "a blueprint pack never ships in a release; make a pack file with blueprint.py pack")
        for p in sorted(shipping)
        if p.startswith("AI-Agent/blueprints/")
    ]


def core_problems(root: Path, manifest: dict, classified: dict) -> list[tuple[str, str, str]]:
    """The R4 checks of the manifest's `core:` key against the classified plan: [(gate, path, why)]."""
    core = core_lists(manifest)
    ctx = {
        "overlay": live_overlay(root, manifest),
        "files": classified,
        "deny": manifest.get("privacy_denylist") or [],
        "shipped": {p for p, (a, _, _) in classified.items() if a != "drop"},
    }
    out = [f for p in core["identical"] for f in _identical_problems(root, p, ctx)]
    return out + _variant_and_key_problems(root, core)


def _lf_bytes(f: Path) -> bytes | None:
    """The bytes of `f` with CRLF read as LF; None when the file is missing."""
    return f.read_bytes().replace(b"\r\n", b"\n") if f.is_file() else None


def core_differs(root: Path, out: Path, manifest: dict) -> list[tuple[str, str, str]]:
    """CORE-DIFFERS: an identical core file whose built bytes differ from the owner's (both LF-normalised)."""
    return [
        ("CORE-DIFFERS", p, "the built file is not the owner's file")
        for p in core_lists(manifest)["identical"]
        if _lf_bytes(out / p) != _lf_bytes(root / p)
    ]


def classify(root: Path, manifest: dict | None = None) -> dict:
    """{'files': {path: (action, rule id, via)}, 'unclassified': [...], 'unused_rules': [...], 'overlay_new': [...]}"""
    manifest = manifest or load_manifest(root)
    tests = classification_tests(root)
    overlay = live_overlay(root, manifest)
    tracked = tracked_files(root)
    files, unclassified, used = {}, [], collections.Counter()
    for path in tracked:
        if path in overlay:
            files[path] = ("overlay", "overlay", "")
            continue
        for rule in manifest["rules"]:
            if rule_matches(rule, path, manifest, tests):
                files[path] = (rule["action"], rule["id"], rule.get("via", ""))
                used[rule["id"]] += 1
                break
        else:
            unclassified.append(path)
    overlay_new = sorted(p for p in overlay if p not in files)
    for p in overlay_new:
        files[p] = ("overlay", "overlay", "")
    # a guard rule that drops nothing still guards its folders, so it is never stale
    unused = [r["id"] for r in manifest["rules"] if not used[r["id"]] and r["id"] not in GUARD_RULES]
    return {"files": files, "unclassified": unclassified, "unused_rules": unused, "overlay_new": overlay_new}


def sanitize_script(text: str, name: str = "") -> str:
    """The `scripts-english` sanitizer. The scripts are English at the source (their Arabic lives in _locale_ar.py, which is not
    exported), so the sanitizer verifies that and returns the text unchanged; any Arabic left, even as a \\u escape, stops the export."""
    hits = arabic_in_python(text)
    if hits:
        raise ExportError(f"{name or 'script'}: {len(hits)} Arabic occurrence(s), first at line {hits[0][0]} ({hits[0][1]}): {hits[0][2]!r}")
    return text


# Exact text edits for the few shipped scripts whose data names a tool the release does not carry. The edits live in
# AI-Agent/config/release-patches/script-edits.yaml (a build input, never shipped, so this exporter does not carry the names either).
# Each must match exactly once: a changed source line stops the export instead of silently shipping the name.
def load_release_edits(root: Path) -> dict:
    f = root / "AI-Agent/config/release-patches/script-edits.yaml"
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("edits", {}) if f.is_file() else {}


def load_vocabulary(root: Path) -> list:
    f = root / "AI-Agent/config/release-patches/script-edits.yaml"
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("vocabulary", []) if f.is_file() else []


def apply_vocabulary(text: str, vocab: list) -> str:
    """Neutral example names for the owner's own words, case preserved (config: script-edits.yaml, never shipped)."""
    for v in vocab:
        rx = re.compile(v["pattern"])
        if "replace" in v:
            text = rx.sub(v["replace"], text)
        else:
            def sub(m, v=v):
                w = m.group(0)
                if v.get("all_upper") and w.isupper():
                    return v["all_upper"]
                return v["upper"] if w[0].isupper() else v["lower"]
            text = rx.sub(sub, text)
    return text


def apply_release_edits(text: str, rel: str, edits: dict | None = None) -> str:
    for e in (edits or {}).get(rel, []):
        old, new = e["old"], e["new"]
        if text.count(old) != 1:
            raise ExportError(f"{rel}: the release edit expects its text exactly once, found {text.count(old)}: {old[:60]!r}")
        text = text.replace(old, new)
    return text


def derive_profile(root: Path) -> str:
    """The release profile: the mother's release_profile.yaml with release_profile.patch.yaml applied, validated, as block YAML."""
    from _vaultlib import PatchError, UNTOUCHABLE_CHECKS, apply_patch, dump_yaml_block, validate_profile
    mother = yaml.safe_load((root / "AI-Agent/config/release_profile.yaml").read_text(encoding="utf-8"))
    patch = yaml.safe_load((root / "AI-Agent/config/release-patches/release_profile.patch.yaml").read_text(encoding="utf-8"))
    try:
        out = apply_patch(mother, patch)
    except PatchError as e:
        raise ExportError(f"release_profile.patch.yaml does not apply: {e}") from e
    problems = validate_profile(out)
    if problems:
        raise ExportError("the release profile is invalid: " + "; ".join(problems))
    if out["mode"] != "release" or set(out["checks"]["disabled"]) & set(UNTOUCHABLE_CHECKS):
        raise ExportError("the release profile must be mode release and must not disable an integrity check")
    return dump_yaml_block(out)


def seed_test_classification(root: Path) -> str:
    """The release's test-classification.yaml: only the stratum_core entries whose file the release ships."""
    from _vaultlib import dump_yaml_block
    data = yaml.safe_load((root / "AI-Agent/config/test-classification.yaml").read_text(encoding="utf-8"))
    core = [e for e in data["stratum_core"] if (root / (e["path"] if isinstance(e, dict) else e)).is_file()]
    return dump_yaml_block({"version": 1, "stratum_core": core})


PLUGIN_LIST = ".obsidian/community-plugins.json"
PLUGIN_LOCK = ".obsidian/plugins.lock.json"
PLUGIN_LIST_PATCH = "AI-Agent/config/release-patches/obsidian-community-plugins.patch.yaml"


def plugin_problems(root: Path, overlay: list[str]) -> list[tuple[str, str, str]]:
    """Plugin settings and lock pins of the overlay against the community plugin list the release ships (S0-1).
    A plugin the list patch removes by name (remove_match) is opt-in: pinned and installed, but never enabled."""
    from _vaultlib import apply_patch

    src, pf = root / PLUGIN_LIST, root / PLUGIN_LIST_PATCH
    if not src.is_file():
        return []
    patch = yaml.safe_load(pf.read_text(encoding="utf-8")) if pf.is_file() else None
    listed = json.loads(src.read_text(encoding="utf-8"))
    listed = set(apply_patch(listed, patch) if patch else listed)
    opt_in = {o.get("value") for o in (patch or {}).get("ops", []) if o.get("op") == "remove_match"}
    lock = root / OVERLAY / PLUGIN_LOCK
    pins = set(json.loads(lock.read_text(encoding="utf-8")).get("plugins", {})) if lock.is_file() else set()
    folders = {p.split("/")[2] for p in overlay if p.startswith(".obsidian/plugins/") and p.count("/") >= 3}
    shipped = listed | opt_in
    base, lock_rel = f"{OVERLAY}/.obsidian/plugins", f"{OVERLAY}/{PLUGIN_LOCK}"
    out = [
        ("OVERLAY-PLUGIN-UNPINNED", f"{base}/{n}/", "settings ship for a plugin no lock pin installs")
        for n in sorted(folders - pins)
    ]
    out += [
        ("OVERLAY-PLUGIN-UNLISTED", f"{base}/{n}/", "settings ship for a plugin the release does not enable")
        for n in sorted(folders - shipped)
    ]
    out += [
        ("LOCK-PIN-UNLISTED", lock_rel, f"pin {n!r}: installed but neither enabled nor opt-in")
        for n in sorted(pins - shipped)
    ]
    return out


def project_paths(root: Path, paths: list[str]) -> list[str]:
    """S16 P10: the paths under a folder of the source vault holding .stratum-project (a project repository with its own
    git and remote): no part of a project ships in a release."""
    seen: dict[str, bool] = {}

    def marked(d: str) -> bool:
        if d not in seen:
            seen[d] = bool(d) and ((root / d / ".stratum-project").is_file() or marked(d.rpartition("/")[0]))
        return seen[d]

    return [p for p in paths if marked(p.rpartition("/")[0])]


def under_guard(path: str, folders: tuple[str, ...]) -> bool:
    """True when `path` lies under one of the work folders, in any case: Windows and macOS see one folder."""
    return path.casefold().startswith(tuple(f.casefold() for f in folders))


def work_name_problems(manifest: dict, files: dict) -> list[tuple[str, str, str]]:
    """WORK-FOLDER for a shipped path under a work folder that the list does not name; WORK-FOLDER-ALLOW for a
    listed path that nothing ships, so the list stays exact."""
    folders = guarded_folders(manifest)
    allow = set(manifest["work_folder_allow"])
    shipping = {p for p, (a, _, _) in files.items() if a != "drop"}
    why = "a file under the owner's work folders ships only when work_folder_allow names it"
    out = [("WORK-FOLDER", p, why) for p in sorted(shipping - allow) if under_guard(p, folders)]
    stale = "named in work_folder_allow and shipped by no file: remove the line"
    return out + [("WORK-FOLDER-ALLOW", p, stale) for p in sorted(allow - shipping)]


def source_of(root: Path, rel: str, action: str) -> Path:
    """The file whose bytes the shipped path `rel` gets."""
    return root / OVERLAY / rel if action == "overlay" else root / rel


def text_sha(data: bytes) -> str | None:
    """The sha256 that says two files hold the same text: a byte-order mark at the start and white space at the end
    are left out, and CRLF is read as LF. None when nothing is left."""
    text = data.removeprefix(codecs.BOM_UTF8).replace(b"\r\n", b"\n").rstrip()
    return hashlib.sha256(text).hexdigest() if text else None


def shipped_sha(f: Path) -> str | None:
    """`text_sha` of the source of a shipped file; None for a missing one."""
    return text_sha(f.read_bytes()) if f.is_file() else None


def _folders_named(root: Path, prefix: str) -> list[Path]:
    """The folders on disk that `prefix` names, in any case; links are not followed."""
    found = [root]
    for part in prefix.strip("/").split("/"):
        low = part.casefold()
        found = [c for d in found for c in d.iterdir() if c.name.casefold() == low and c.is_dir()]
        found = [c for c in found if not c.is_symlink()]
    return found


def _installed(repo: Path) -> dict[str, str]:
    """{path: sha256} of what a Stratum release put into `repo`, from its own release_manifest.json; else {}."""
    try:
        files = json.loads((repo / "release_manifest.json").read_text(encoding="utf-8"))["files"]
        return {rel: entry["sha256"] for rel, entry in files.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _installed_as(rel: str, data: bytes, installed: dict[str, str]) -> str | None:
    """The path under which the install's manifest lists this text, for `rel` or for the file `rel` is the merge
    base of; else None. An app that saves the file again may change its last newline, so the ends that `text_sha`
    leaves out are tried too. The manifest holds hashes of whole files only."""
    names = [n for n in (rel, rel.removeprefix(".vault-release/base/")) if n in installed]
    if not names:
        return None
    text = data.removeprefix(codecs.BOM_UTF8).replace(b"\r\n", b"\n").rstrip()
    ends = [text, text + b"\n"]
    ends += [e.replace(b"\n", b"\r\n") for e in ends]
    forms = [data, *ends, *(codecs.BOM_UTF8 + e for e in ends)]
    shas = [hashlib.sha256(form).hexdigest() for form in forms]
    return next((n for n in names if installed[n] in shas), None)


def _unreadable(error: OSError) -> None:
    """A work folder that cannot be listed stops the export: skipping it would pass what nobody read."""
    raise ExportError(f"a work folder cannot be read: {error}")


def _file_bytes(root: Path, f: Path) -> bytes:
    """The bytes of a work file; b"" for a link or what is not a file. One that cannot be read stops the export."""
    try:
        return b"" if f.is_symlink() or not f.is_file() else f.read_bytes()
    except OSError as e:
        name = f.relative_to(root).as_posix()
        raise ExportError(f"a work file cannot be read: {name}: {e.strerror}") from e


def _work_bytes(root: Path, top: Path) -> Iterator[tuple[Path, bytes, str | None]]:
    """(file, bytes, installed path) of every non-empty file under `top`, ignored files and nested repositories
    included: they hold the owner's work too. `.git` and symbolic links are skipped. The third value is set for a
    file that a nested release install lists in its own manifest with the same hash: it is no work file for that
    one shipped path."""
    repos: dict[Path, tuple[Path, dict[str, str]]] = {}
    for here_name, dirs, names in os.walk(top, onerror=_unreadable):
        here = Path(here_name)
        nested = (here / ".git").exists()
        repo, installed = (here, _installed(here)) if nested else repos.get(here.parent, (here, {}))
        repos[here] = (repo, installed)
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in (here / n for n in names if n != ".git"):
            data = _file_bytes(root, f)
            if data:
                yield f, data, _installed_as(f.relative_to(repo).as_posix(), data, installed)


def work_file_hashes(root: Path, manifest: dict) -> dict[str, list[tuple[str, str | None]]]:
    """{text_sha: [(path, installed path), ...]} of every file in the owner's work folders. Git is not asked."""
    out: dict[str, list[tuple[str, str | None]]] = {}
    for prefix in guarded_folders(manifest):
        for top in _folders_named(root, prefix):
            for f, data, own in _work_bytes(root, top):
                sha = text_sha(data)
                if sha:
                    out.setdefault(sha, []).append((f.relative_to(root).as_posix(), own))
    return out


def unnamed_twins(root: Path, manifest: dict, files: dict) -> dict[str, list[str]]:
    """{shipped path: the work files with its text that its work_file_same entry does not name}."""
    pairs = {(e["shipped"], w) for e in manifest["work_file_same"] for w in e["work"]}
    work = work_file_hashes(root, manifest)
    out = {}
    for p, (action, _, _) in sorted(files.items()):
        if action not in SHIPS_SOURCE:
            continue
        found = work.get(shipped_sha(source_of(root, p, action)) or "", [])
        twins = sorted(w for w, own in found if own != p and (p, w) not in pairs)
        if twins:
            out[p] = twins
    return out


def work_copy_problems(root: Path, manifest: dict, files: dict) -> list[tuple[str, str, str]]:
    """WORK-FILE-COPY for a shipped file with the text of a work file, wherever it lands, unless its work_file_same
    entry names that file; WORK-FILE-SAME-STALE for an entry whose shipped path the release no longer ships."""
    out = []
    for p, twins in unnamed_twins(root, manifest, files).items():
        more = f" and {len(twins) - 5} more" if len(twins) > 5 else ""
        why = f"has the same text as the work file {', '.join(twins[:5])}{more}; work_file_same does not name it"
        out.append(("WORK-FILE-COPY", p, why))
    shipping = {p for p, (a, _, _) in files.items() if a != "drop"}
    gone = sorted({e["shipped"] for e in manifest["work_file_same"]} - shipping)
    stale = "named in work_file_same and no longer shipped: remove the entry"
    return out + [("WORK-FILE-SAME-STALE", p, stale) for p in gone]


def _through_link(root: Path, f: Path) -> bool:
    """True when `f`, or a folder between `root` and it, is a symbolic link."""
    return any(p.is_symlink() for p in (f, *f.parents) if root in p.parents)


def link_problems(root: Path, files: dict) -> list[tuple[str, str, str]]:
    """LINK-SHIPPED: the build reads through a link, so the text of its target would ship as a plain file."""
    why = "a symbolic link ships the text of its target: put the file itself there"
    return [
        ("LINK-SHIPPED", p, why)
        for p, (a, _, _) in sorted(files.items())
        if a in SHIPS_SOURCE and _through_link(root, source_of(root, p, a))
    ]


def build_plan(root: Path) -> dict:
    manifest = load_manifest(root)
    cl = classify(root, manifest)
    counts = collections.Counter(a for a, _, _ in cl["files"].values())
    findings, notes = [], []
    for p in cl["unclassified"]:
        findings.append(("UNCLASSIFIED", p, "no rule in the export manifest names this file"))
    for rid in cl["unused_rules"]:
        notes.append(("STALE-RULE", rid, "matches no tracked file"))
    pend = set(manifest["sanitizers"]["pending"])
    pending_by = collections.Counter(v for a, _, v in cl["files"].values() if a in ("sanitize", "derive") and v in pend)
    impl = set(manifest["sanitizers"]["implemented"])
    for _, (a, rid, via) in cl["files"].items():
        if a in ("sanitize", "derive") and via not in impl | pend:
            findings.append(("UNKNOWN-SANITIZER", rid, f"via {via!r} is neither implemented nor pending"))
    kept = {"scripts": keep_paths(manifest, ["governance", "operations", "release_tools"], "scripts"), "schema": keep_paths(manifest, None, "schema")}
    tools_built = sorted(p for p in kept["scripts"] if (root / p).is_file())
    for p in sorted(kept["scripts"] | kept["schema"]):
        if not (root / p).is_file():
            (notes if p.rsplit("/", 1)[1][:-3] in ("enable_mcp",) else findings).append(("KEEP-MISSING", p, "listed in `keep` but not on disk"))
    for p, (a, rid, via) in sorted(cl["files"].items()):
        if a == "overlay" and p in cl["overlay_new"] and any(p.startswith(x) for x in ("AI-Agent/skills/arch-", "AI-Agent/skills/card-forge")):
            findings.append(("OVERLAY-DROPPED-SKILL", p, "the overlay ships a skill the release drops"))
    findings += plugin_problems(root, overlay_files(root))
    findings += core_problems(root, manifest, cl["files"])
    findings += readme_problems(root)
    findings += work_name_problems(manifest, cl["files"])
    findings += work_copy_problems(root, manifest, cl["files"])
    findings += link_problems(root, cl["files"])
    findings += blueprint_paths({p for p, (a, _, _) in cl["files"].items() if a != "drop"})
    findings += [("PROJECT-PATH", p, "a file of a project repository (.stratum-project) never ships")
                 for p in project_paths(root, sorted(p for p, (a, _, _) in cl["files"].items() if a != "drop"))]
    for p, (a, rid, via) in sorted(cl["files"].items()):
        if a != "drop" and any(0x0600 <= ord(ch) <= 0x06FF for ch in p):
            findings.append(("ARABIC-PATH", p, "a file that ships must have an English path"))
    for p, (a, rid, via) in sorted(cl["files"].items()):
        if via == "scripts-english" and a == "sanitize" and (root / p).is_file() and p.endswith(".py"):
            try:
                sanitize_script((root / p).read_text(encoding="utf-8"), p)
            except ExportError as e:
                findings.append(("ARABIC-IN-SCRIPT", p, str(e)))
            except SyntaxError as e:
                findings.append(("SYNTAX", p, f"does not parse: {e}"))
    return {"counts": dict(counts), "total": len(cl["files"]), "findings": findings, "notes": notes, "pending_sanitizers": dict(pending_by),
            "tools": {"built": len(tools_built), "declared": manifest["keep"]["release_tool_count"]}, "overlay_new": len(cl["overlay_new"]), "files": cl["files"]}


WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *{f"com{i}" for i in range(1, 10)}, *{f"lpt{i}" for i in range(1, 10)}}
FORBIDDEN_SHIPPED = ("workspace", "diagnostic.log", "vault-index.sqlite3", "obsidian_askpass", "/.trash/", "isolation-report.json", "telemetry-latest", "net-preflight.log",
                     "session-memory.jsonl", "task-key.json", "throttle-state.json", "mcp-tools-istefox/data.json", "update-time-on-edit", "/handoff/", "/AI-Agent/fixtures/", "card-template",
                     "/.DS_Store", "/._", "/Thumbs.db", "/desktop.ini", "/.git_credentials_input",
                     "/AI-Agent/blueprints/")
TEXT_EXT = {".md", ".py", ".json", ".yaml", ".yml", ".base", ".canvas", ".js", ".css", ".html", ".sh", ".ps1", ".cmd", ".toml", ".txt", ".cff", ".mdc", ".lock"}
TEXT_NAMES = (
    "VERSION", "LICENSE", ".gitignore", ".gitattributes", "vault-python", "pre-commit", "pre-push", ".python-version"
)
EXECUTABLE_FILES = (".githooks/pre-commit", ".githooks/pre-push", "setup.sh", "AI-Agent/vault-python")


def mode_of(rel: str) -> str:
    """A shipped file's mode, from its path alone so a manifest is the same on every system and checkout (S14 M41):
    the executables above, every hook under .githooks/ and every agent shim under AI-Agent/agent-shims/ are 755."""
    return "755" if rel in EXECUTABLE_FILES or rel.startswith((".githooks/", "AI-Agent/agent-shims/")) else "644"


# The project's own limit, no service asks for it: a member's update takes up to 256 MB (MAX_ZIP in upgrade_core.py).
# 1.5 MiB for beta.15: the backup, the locks and the private notes, each with its tests, took base.zip over 1.25 MiB.
# The test files are still in it; SHW-T45, which would take them out, is not built.
BASE_ZIP_MAX_BYTES = 1_572_864
STATE_RAW_MAX_BYTES = 256 * 1024


def ntfs_problems(paths: list[str]) -> list[str]:
    """Names Windows or macOS cannot hold: reserved device names, forbidden characters, a trailing dot or space, two paths that differ
    only by case, and a path long enough to hit MAX_PATH once a checkout directory is prepended."""
    bad, seen = [], {}
    for p in paths:
        for part in p.split("/"):
            stem = part.split(".", 1)[0].lower()
            if stem in WINDOWS_RESERVED:
                bad.append(f"{p}: reserved Windows name {part!r}")
            if any(c in part for c in '<>:"|?*\\') or any(ord(c) < 32 for c in part):
                bad.append(f"{p}: forbidden character in {part!r}")
            if part.endswith((".", " ")):
                bad.append(f"{p}: trailing dot or space in {part!r}")
        if len(p) > 200:
            bad.append(f"{p}: path of {len(p)} characters")
        low = p.lower()
        if low in seen and seen[low] != p:
            bad.append(f"{p}: differs only by case from {seen[low]}")
        seen[low] = p
    return bad


def skill_problems(out: Path) -> list[tuple[str, str]]:
    """agentskills.io rules for each shipped skill: `name` is 1-64 lowercase letters, digits and single hyphens and equals the folder
    name; `description` is 1-1024 characters; `compatibility`, when present, is at most 500. Extra keys are the vault's own and allowed."""
    import re as _re
    bad = []
    for f in sorted((out / "AI-Agent/skills").glob("*/SKILL.md")):
        rel = f.relative_to(out).as_posix()
        text = f.read_text(encoding="utf-8")
        m = _re.match(r"^---\n(.*?)\n---\n", text, _re.S)
        try:
            fm = yaml.safe_load(m.group(1)) if m else None
        except yaml.YAMLError:
            fm = None
        if not isinstance(fm, dict):
            bad.append((rel, "no readable frontmatter"))
            continue
        name, desc = fm.get("name"), fm.get("description")
        if not (isinstance(name, str) and 1 <= len(name) <= 64 and _re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)):
            bad.append((rel, f"invalid name {name!r}"))
        elif name != f.parent.name:
            bad.append((rel, f"name {name!r} differs from the folder {f.parent.name!r}"))
        if not (isinstance(desc, str) and 1 <= len(desc) <= 1024):
            bad.append((rel, "description missing or longer than 1024 characters"))
        if "compatibility" in fm and not (isinstance(fm["compatibility"], str) and 1 <= len(fm["compatibility"]) <= 500):
            bad.append((rel, "compatibility must be 1-500 characters"))
    return bad


SPDX_LINES = ("# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0", "# SPDX-FileCopyrightText: 2026 Saud Zaid")


def add_spdx(text: str) -> str:
    """Put the SPDX license and copyright lines at the top of a Python file, under a shebang when there is one. Idempotent."""
    if "SPDX-License-Identifier:" in text.split("\n\n", 1)[0]:
        return text
    lines = text.split("\n")
    at = 1 if lines and lines[0].startswith("#!") else 0
    return "\n".join(lines[:at] + list(SPDX_LINES) + lines[at:])


SECRET_RULE_FILES = {"AI-Agent/schema/secret-shapes.json"}   # gitleaks rules (MIT, provenance inside the file); never scanned as a leak


def unnamed_work_files(files: list[str], allow: list[str], folders: tuple[str, ...]) -> list[tuple[str, str, str]]:
    """work-folder: a file of the built tree under a work folder that the list does not name (a seed or a derive step
    can write one that no plan line shows)."""
    named = set(allow)
    why = "a file under the owner's work folders that work_folder_allow does not name"
    return [("work-folder", p, why) for p in files if p not in named and under_guard(p, folders)]


def check_tree(
    out: Path,
    privacy_patterns: tuple[str, ...] | list[str] = (),
    *,
    work_allow: list[str],
    guarded: tuple[str, ...],
) -> list[tuple[str, str, str]]:
    """The acceptance gates that can run on a built tree alone: Zero-Arabic (names, texts, and Python by token and AST), secrets
    and Zero-Bidi, privacy denylist, orphan sweep, NTFS compatibility, the rules registry,
    and files that must never ship. [(gate, path, why)]"""
    findings: list[tuple[str, str, str]] = []
    files = sorted(f.relative_to(out).as_posix() for f in out.rglob("*") if f.is_file() and ".git/" not in f.relative_to(out).as_posix() + "/")
    low_pats = [(pat, pat.lower()) for pat in privacy_patterns if pat]
    for p in files:
        if any(0x0600 <= ord(ch) <= 0x06FF for ch in p):
            findings.append(("zero-arabic", p, "Arabic in the file name"))
        low_path = ("/" + p).lower()
        if any(x.lower() in low_path for x in FORBIDDEN_SHIPPED):
            findings.append(("zero-leak", p, "a file that must never ship"))
        f = out / p
        if f.suffix.lower() not in TEXT_EXT and f.name not in TEXT_NAMES:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(("zero-leak", p, "a text file that is not UTF-8"))
            continue
        if f.suffix == ".py":
            if not text.startswith(("#!", "# SPDX-License-Identifier:")) or "SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0" not in text.split("\n\n", 1)[0]:
                findings.append(("spdx", p, "no SPDX license line at the top"))
            try:
                for ln, kind, what in arabic_in_python(text)[:3]:
                    findings.append(("zero-arabic", p, f"line {ln} ({kind}): {what!r}"))
            except SyntaxError as e:
                findings.append(("syntax", p, str(e)))
        elif any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
            findings.append(("zero-arabic", p, "Arabic in the text"))
        if low_pats and p != "CITATION.cff":
            hits = 0
            for ln, line in enumerate(text.splitlines(), 1):
                if "SPDX-FileCopyrightText" in line or (p == "LICENSE" and ln == 1 and line.startswith("Required Notice:")):
                    continue
                low_line = line.lower()
                for pat, low_pat in low_pats:
                    if low_pat in low_line:
                        findings.append(("privacy", p, f"line {ln}: matched {pat!r}"))
                        hits += 1
                        break
                if hits >= 3:
                    break
        if p in SECRET_RULE_FILES:      # detection rules (regex text that matches other rules' shapes), as audit's secrets check leaves them out
            continue
        for kind, ln, what in scan_secrets(text):
            findings.append(("zero-leak" if kind != "bidi" and kind != "bom" else "zero-arabic", p, f"line {ln}: {kind}: {what}"))
    sweep_script = out / "AI-Agent" / "schema" / "sweep_orphan_writes.py"
    if sweep_script.is_file():
        sw = subprocess.run([sys.executable, str(sweep_script)], cwd=out, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_tree_env())
        if sw.returncode != 0:
            findings.append(("orphan", "AI-Agent", (sw.stdout + sw.stderr).strip()[:200]))
    findings += [("ntfs-compat", "", m) for m in ntfs_problems(files)]
    findings += [("agentskills", p, why) for p, why in skill_problems(out)]
    findings += rule_problems(out, files)
    return findings + unnamed_work_files(files, work_allow, guarded)


# s13-exempt: SEED_PY writes a new release tree's ledger through the ledger API, never the live vault
SEED_PY = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["STRATUM_LEDGER_WRITER"] = "release"   # S19a (T-1): seed rows go to ledger/release.jsonl, no machine
import decision_ledger as L
date, skill_sha, skill_review, perm_tokens = sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
ts = date + "T00:00:00+00:00"
L.open_ledger()
L.append_decision("static childhood - permanent layer", f"Permanent layer billed at session start; {perm_tokens} tokens measured with tiktoken o200k_base.", "release", kind="static_childhood", tokens_billed=perm_tokens, ts=ts)
ts0, ts = ts, date + "T00:00:01+00:00"   # rows sort by (ts, hash): static_childhood must stay first
rec = {"created": date, "id": "vault-writer", "name": "vault-writer", "path": "AI-Agent/skills/vault-writer/SKILL.md", "review_by": skill_review, "sha256": skill_sha, "status": "active"}
L.append_decision("skill-record: vault-writer", json.dumps(rec, sort_keys=True), "release", kind="skill_record", ts=ts)
ts = date + "T00:00:02+00:00"
L.append_decision("Routing policy: cheap model reads, strong model writes", json.dumps({"task": "declared routing policy", "decision_type": "agent_route_policy", "model_proposed": {"reading": "cheap-model", "writing": "strong-model", "deletion_move": "banned"}, "model_approved": None}, sort_keys=True), "release", kind="routing", ts=ts)
ts = ts0
L.append_injection_log("release", "static_childhood", perm_tokens, "tiktoken-first-party", ts=ts, note="opening entry")
L.append_injection_log("release", "decision_batch", 0, "tiktoken-first-party", ts=ts, count=3, coverage_pct=100, note="the three opening decisions are billed")
"""


def _tokens(text: str) -> int:
    from g07_tokens import tokens_of
    return tokens_of(text)


def seed_tree(root: Path, out: Path, date: str) -> list[str]:
    """Generate the state files of a fresh install under `out` by running the tree's own writers, so every seed is valid by construction."""
    import datetime as _dt
    import hashlib as _hl
    made = []
    agent = out / "AI-Agent"
    (agent / "state").mkdir(parents=True, exist_ok=True)
    handoff = (agent / "handoff.md").read_bytes()
    ops_seed = (
        f"---\n"
        f"tags:\n"
        f"  - ai-agent\n"
        f"created: {date}\n"
        f"updated_by: AI-Agent\n"
        f"---\n\n"
        f"# Operation log\n\n"
        f"Multi-file changes are recorded as append-only operation and step entries using structured IDs:\n\n"
        f"- Format (`op`): `OP-0001 · YYYY-MM-DDTHH:MM+00:00 · agent · open|applied|rolled_back|failed · base=<commit> · <title>`\n"
        f"- Format (`step`): `OP-0001 · 1 · <path> · before=<12 hex>|new · after=<12 hex>|pending|deleted`\n\n"
        f"Use `g10_operations.py stats` or `g10_operations.py query OP-NNNN` to inspect recorded operations.\n\n"
        f"## Operations\n"
    )
    runs_seed = (
        f"---\n"
        f"tags:\n"
        f"  - ai-agent\n"
        f"created: {date}\n"
        f"updated_by: AI-Agent\n"
        f"---\n\n"
        f"# Last runs\n\n"
        f"Scheduled or recurring maintenance jobs append one append-only status line per completed run:\n\n"
        f"- Format (`last_run`): `<job> · YYYY-MM-DD HH:MM · ok|fail · <note>`\n\n"
        f"`state.py` prints the latest status per recorded job. Append only; never edit historical lines.\n\n"
        f"## Runs\n"
    )
    (agent / "operations.md").write_text(ops_seed, encoding="utf-8")
    (agent / "last-runs.md").write_text(runs_seed, encoding="utf-8")
    env = {**os.environ, "VAULT": str(out), "STRATUM_NET_LOG": os.devnull}
    scripts = str(out / "AI-Agent/schema")
    sys.path.insert(0, str(out / "AI-Agent/scripts"))
    try:
        perm = _tokens((agent / "permanent-layer.md").read_text(encoding="utf-8"))
        sha = _hl.sha256((agent / "skills/vault-writer/SKILL.md").read_bytes()).hexdigest()
        review = (_dt.date.fromisoformat(date) + _dt.timedelta(days=180)).isoformat()
        for args in ([sys.executable, "-c", SEED_PY, scripts, date, sha, review, str(perm)],
                     [sys.executable, str(out / "AI-Agent/scripts/g10_operations.py"), "rebuild"]):
            r = subprocess.run(args, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=out)
            if r.returncode != 0:
                raise ExportError(f"seed step failed ({Path(args[1]).name[:30]}): {(r.stderr or r.stdout)[-300:]}")
        metrics = {"operations_md_tokens": _tokens((agent / "operations.md").read_text(encoding="utf-8")),
                   "rules_md_tokens": _tokens((agent / "rules.md").read_text(encoding="utf-8")),
                   "handoff_md_tokens": _tokens(handoff.decode("utf-8")),
                   "hit_rate_pct": 100, "usage_rate_pct": None, "token_ratio_out_in": None,
                   "permanent_layer": {"file": "AI-Agent/permanent-layer.md", "cap_tokens": 1300, "measured_tokens": perm},
                   "static_childhood_tokens": perm, "session_ceiling_tokens": 1300,
                   "session_ceiling_scope": "live payload of a standard session: dynamic injection plus session context",
                   "s13_max_seconds": 5, "hit_rate_cadence_days": 14, "schedule_established": date, "s16_max_log_lines": 200}
        base = {"created": date, "project": "Stratum", "method": "tiktoken o200k_base first-party measurement", "metrics": metrics,
                "notes": "Release baseline: measured on the shipped files. The detached signature of a vault owner is not part of a release.",
                "version": "1.0.0", "last_measured": date}
        blob = json.dumps(base, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        base["content_hash"] = _hl.sha256(blob).hexdigest()
        (agent / "g06_baseline.json").write_text(json.dumps(base, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for cache in (agent / "state").glob("*.sqlite3*"):   # S19a (T-1): local caches, rebuilt on first use
            cache.unlink()
        for lock in (agent / "state").glob("*.jsonl.lock"):  # the seeds above made it; no install needs one
            lock.unlink()
        (agent / "audit_baseline.json").write_text(json.dumps({"version": 3, "description": "Baseline technical debt and legacy warnings snapshot (Ratchet pattern)", "created": date, "total_baseline_warnings": 0, "findings": []}, indent=2) + "\n", encoding="utf-8")
    finally:
        sys.path.remove(str(out / "AI-Agent/scripts"))
    return ["AI-Agent/operations.md", "AI-Agent/last-runs.md", "AI-Agent/state/ledger/release.jsonl",
            "AI-Agent/state/injection-log.jsonl", "AI-Agent/g06_baseline.json", "AI-Agent/audit_baseline.json"]


def release_date(root: Path) -> str:
    import re as _re
    m = _re.search(r"^## \[\d[^\]]*\] - (\d{4}-\d{2}-\d{2})", (root / OVERLAY / "CHANGELOG.md").read_text(encoding="utf-8"), _re.M)
    if not m:
        raise ExportError("the overlay CHANGELOG.md has no dated release heading")
    return m.group(1)


CRITICAL_FILES = [
    "AI-Agent/scripts/audit.py",
    "AI-Agent/scripts/_vaultlib.py",
    "AI-Agent/scripts/upgrade_core.py",
    "AI-Agent/schema/frontmatter.yaml",
    "AI-Agent/schema/decision_ledger.py",
    "AI-Agent/schema/file_lock.py",  # the ledger does not start without it
]
BASE_PREFIXES = ("AI-Agent/", ".githooks/", ".github/", ".cursor/", ".agents/", "LICENSES/")
BASE_FILES = {"LICENSE", "VERSION", "AGENTS.md", "CLAUDE.md", "THIRD-PARTY-NOTICES.md", "CITATION.cff", "release_manifest.json", ".gitignore"}
ADD_ONLY_FILES = {
    "AI-Agent/operations.md",
    "AI-Agent/last-runs.md",
    "AI-Agent/g06_baseline.json",
    "AI-Agent/audit_baseline.json",
    "Dashboard.md",
    "Active-Work.base",
}
MERGE_FILES = {"AI-Agent/handoff.md", "AI-Agent/rules.md", "AI-Agent/permanent-layer.md", "AGENTS.md", "CLAUDE.md", "AI-Agent/config/release_profile.yaml", "AI-Agent/config/limits.yaml",
               "README.md", "GETTING-STARTED.md"}
# S18 T2: blueprint.py adds a pack skill's row to the register, so a member's copy differs from the release's; by lines,
# an update keeps that row and adds the release's new rows without a conflict (as replace it would stop on it).
LINES_FILES = {".gitignore", "AI-Agent/config/instruction-files.yaml"}
# S18 H3: the owner's settings merge by keys: an update keeps every answer and adds a new question as `(ask)`.
KEYS_FILES = {"AI-Agent/owner.md"}


def policy_of(rel: str) -> str:
    """How an upgrade treats a shipped file (upgrade_core POLICIES): code is replaced, the notes a person edits are merged, state and
    folders that become the person's own are never overwritten."""
    if rel.startswith(".obsidian/"):
        if rel == ".obsidian/community-plugins.json":
            return "union"
        if rel.endswith(".json") and rel != ".obsidian/plugins.lock.json":
            return "json-merge"
        return "replace"
    if rel in KEYS_FILES:
        return "keys"
    if rel.startswith(("AI-Agent/state/", "02-Areas/", "00-Inbox/", "01-Projects/", "04-Archive/", "05-Zettelkasten/")) or rel in ADD_ONLY_FILES:
        return "add-only"
    if rel in MERGE_FILES or rel.startswith(("Templates/", ".cursor/", "03-Resources/", "06-MOCs/")):
        return "merge"
    if rel in LINES_FILES:
        return "lines"  # the member's own lines stay, the release's are added (S14 M41)
    return "replace"


SKIP_DIRS = (".git", ".vault-release", ".venv", "__pycache__", "node_modules")


def _tree_env() -> dict:
    """The environment for a git command that works on the BUILT tree: a commit hook runs with GIT_INDEX_FILE, GIT_DIR and friends set, and a git
    command in another directory that inherits them reads and WRITES the committing repository's index (found 2026-11-19: `git commit --only` through the
    gate failed with an invalid object because `git add -A` in the built tree wrote the release's files into the commit's temporary index)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def tree_files(tree: Path) -> list[str]:
    """The files a release consists of, as sorted posix paths. In a git checkout that is what git tracks or would track (a CI runner adds
    .venv and caches that are none of the release); in a bare tree it is every file outside the skipped folders."""
    if (tree / ".git").exists():
        r = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=tree, capture_output=True, env=_tree_env())
        if r.returncode == 0:
            names = {n.decode("utf-8") for n in r.stdout.split(b"\0") if n}
            return sorted(n for n in names if (tree / n).is_file())
    return sorted(f.relative_to(tree).as_posix() for f in tree.rglob("*")
                  if f.is_file() and not set(f.relative_to(tree).parts[:-1]) & set(SKIP_DIRS))


NOTE_MIGRATIONS = "AI-Agent/scripts/migrations/notes/"
NOTE_MIGRATION_FILE = re.compile(r"^\d{4}-[a-z0-9][a-z0-9-]*\.py$")  # note_migrate.FILE_NAME
NOTE_LEDGER = ".vault-release/note-migrations.json"


def note_migration_ids(files: dict) -> list[str]:
    """The note migrations a release carries: the ids of its migrations/notes/<NNNN>-<name>.py files (M13)."""
    names = (rel[len(NOTE_MIGRATIONS) :] for rel in files if rel.startswith(NOTE_MIGRATIONS))
    return sorted(n[:-3] for n in names if NOTE_MIGRATION_FILE.match(n))


def seed_note_ledger(out: Path, man: dict) -> list[str]:
    """A release ships its notes already migrated, so a fresh install's ledger lists the release's note migrations as
    applied (S3 D15 option b) and never plans them. A release without note migrations gets no ledger."""
    ids = note_migration_ids(man["files"])
    if not ids:
        return []
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    applied = [{"id": i, "at": at, "backup": None, "notes": {}, "skipped": {}, "seeded": "release build"} for i in ids]
    (out / NOTE_LEDGER).write_text(json.dumps({"format": 1, "applied": applied}, indent=2) + "\n", encoding="utf-8")
    return [NOTE_LEDGER]


def build_manifest(out: Path) -> dict:
    version = (out / "VERSION").read_text(encoding="utf-8").strip()
    files = {}
    for rel in tree_files(out):
        f = out / rel
        if rel.split("/")[0] in (".git", ".vault-release") or rel == "release_manifest.json":
            continue
        pol = policy_of(rel)
        wire = {"policy": "merge", "merge": "lines"} if pol == "lines" else {"policy": pol}  # lines travels as merge
        wire = {"policy": "add-only", "add_keys": True} if pol == "keys" else wire  # an older engine reads add-only
        files[rel] = {"sha256": hashlib.sha256(f.read_bytes()).hexdigest(), **wire}
        if mode_of(rel) == "755":
            files[rel]["mode"] = "755"  # the update engine and setup set the bit from here
    fv = (
        3 if note_migration_ids(files) else 2
    )  # M13: an engine from before S4 refuses 3, so it cannot skip the notes silently
    return {
        "format_version": fv,
        "version": version,
        "files": files,
        "critical": [c for c in CRITICAL_FILES if c in files],
        "migrations": [],
        "breaking_changes": [],
        "cli_migrations": [],
    }


def write_manifest(out: Path) -> dict:
    man = build_manifest(out)
    (out / "release_manifest.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return man


def _zip(tree: Path, names: list[str], dest: Path, root: str, seeds: dict[str, str] | None = None) -> int:
    """A deterministic archive: sorted members under one root folder, fixed timestamp, fixed permissions, so one
    tree always gives one hash. A member is 0755 when the manifest says so (mode_of) or its tree file is executable:
    a hook at 0644 in the overlay showed as a mode change on a fresh install after setup (S18 O2). `seeds` adds
    members {member: tree file it copies}."""
    members = {rel: rel for rel in names} | (seeds or {})
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel in sorted(members):
            src = tree / members[rel]
            zi = zipfile.ZipInfo(root + rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            exe = mode_of(rel) == "755" or src.stat().st_mode & stat.S_IXUSR
            zi.external_attr = (0o755 if exe else 0o644) << 16
            z.writestr(zi, src.read_bytes())
    return dest.stat().st_size


def _zip_seeds(tree: Path, names: list[str]) -> dict[str, str]:
    """full.zip's extra members (S14 M42): the first update's merge base, .vault-release/base/<file> for every merge
    and lines file, and the note ledger when the release has one, so a zip install merges a member's edits instead of
    parking them as local-modified-no-base."""
    seeds = {f".vault-release/base/{n}": n for n in names if policy_of(n) in ("merge", "lines")}
    if (tree / NOTE_LEDGER).is_file():
        seeds[NOTE_LEDGER] = NOTE_LEDGER
    return seeds


def build_archives(tree: Path, dist: Path) -> dict:
    """base.zip (the core an upgrade reads, at most BASE_ZIP_MAX_BYTES), full.zip (the whole vault) and SHA256SUMS.
    Every member sits under one root folder stratum-<version>/ (S6 D6), so an unzip never spills the vault into the
    folder it runs in; the update engines strip a single root that holds release_manifest.json. full.zip also carries
    _zip_seeds."""
    dist.mkdir(parents=True, exist_ok=True)
    names = [n for n in tree_files(tree) if n.split("/")[0] not in (".git", ".vault-release")]
    seeds = _zip_seeds(tree, [n for n in names if n != "release_manifest.json"])
    base = [n for n in names if n in BASE_FILES or n.startswith(BASE_PREFIXES)]
    dir_bytes = {
        prefix.rstrip("/"): sum((tree / n).stat().st_size for n in base if n.startswith(prefix))
        for prefix in ("AI-Agent/scripts/", "AI-Agent/state/")
    }
    root = f"stratum-{(tree / 'VERSION').read_text(encoding='utf-8').strip()}/"
    sizes = {
        "base.zip": _zip(tree, base, dist / "base.zip", root),
        "full.zip": _zip(tree, names, dist / "full.zip", root, seeds),
    }
    (dist / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((dist / n).read_bytes()).hexdigest()}  {n}\n" for n in sorted(sizes)), encoding="utf-8")
    if sizes["base.zip"] > BASE_ZIP_MAX_BYTES:
        raise ExportError(f"base.zip is {sizes['base.zip']} bytes, over the {BASE_ZIP_MAX_BYTES} B limit")
    if dir_bytes["AI-Agent/state"] > STATE_RAW_MAX_BYTES:
        raise ExportError(f"AI-Agent/state is {dir_bytes['AI-Agent/state']} bytes, over the {STATE_RAW_MAX_BYTES} B limit")
    members = {"base.zip": len(base), "full.zip": len(names) + len(seeds)}
    return {"members": members, "bytes": sizes, "dir_bytes": dir_bytes}


def seed_upgrade_state(out: Path, man: dict) -> list[str]:
    """Seed .vault-release/installed.json and .vault-release/base/<rel> for factory three-way merges."""
    rel_dir = out / ".vault-release"
    rel_dir.mkdir(parents=True, exist_ok=True)
    installed = {
        "version": man["version"],
        "files": {r: e["sha256"] for r, e in sorted(man["files"].items()) if e["policy"] != "keep"},
        "policies": {r: _policy(e) for r, e in sorted(man["files"].items())},
    }
    (rel_dir / "installed.json").write_text(json.dumps(installed, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    made = [".vault-release/installed.json"]
    for rel, e in sorted(man["files"].items()):
        if _policy(e) in ("merge", "lines") and (out / rel).is_file():
            dest = rel_dir / "base" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((out / rel).read_bytes())
            made.append(f".vault-release/base/{rel}")
    return made + seed_note_ledger(out, man)


def _policy(e: dict) -> str:
    """A manifest entry's policy as the update engine reads it: `"merge": "lines"` is lines, `"add_keys": true` keys."""
    return "lines" if e.get("merge") == "lines" else "keys" if e.get("add_keys") is True else e["policy"]


def init_repo(out: Path) -> None:
    """A fresh git repository with the pre-commit hook wired and every file staged; the first commit is the owner's.
    Every 755 file (mode_of) is staged 100755, on Windows too."""
    for args in (["init", "-q"], ["config", "core.hooksPath", ".githooks"], ["add", "-A"]):
        r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=out, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_tree_env())
        if r.returncode != 0:
            raise ExportError(f"git {args[0]} failed: {r.stderr.strip()[:200]}")
    execs = sorted(rel for rel in tree_files(out) if mode_of(rel) == "755")
    if execs:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "update-index", "--chmod=+x", *execs], cwd=out, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_tree_env())
        if r.returncode != 0:
            raise ExportError(f"git update-index failed: {r.stderr.strip()[:200]}")
    seeded = [p for p in (".vault-release/installed.json", ".vault-release/base") if (out / p).exists()]
    seeded += sorted(p.relative_to(out).as_posix() for p in out.glob(".obsidian/plugins/*/data.json"))
    if seeded:  # the tree's .gitignore ignores these; tracked here so a clone install keeps its merge base (S14 M42)
        # and the plugin settings that the release ships (SHW-T75)
        r = subprocess.run(["git", "-c", "core.quotepath=off", "add", "-f", "--", *seeded], cwd=out,
                           capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=_tree_env(), check=False)
        if r.returncode != 0:
            raise ExportError(f"git add -f failed: {r.stderr.strip()[:200]}")


def write_release(root: Path, out: Path, plan: dict | None = None) -> dict:
    """Build the release tree under `out` (which must not exist or be empty). Returns {'written': n, 'skipped_seeds': [...], 'findings': [...]}."""
    from _vaultlib import apply_patch, canonical_sha256, derive_obsidian, dump_yaml_block, release_contract

    out = out.resolve()  # M14: the seed and derive steps run with cwd=out, so a relative out must not reach them
    manifest_doc = load_manifest(root)
    plan = plan or build_plan(root)
    if plan["findings"]:
        raise ExportError("the plan has findings; nothing was written")
    if out.exists() and any(out.iterdir()):
        raise ExportError(f"{out} is not empty")
    patches = root / "AI-Agent/config/release-patches"
    out.mkdir(parents=True, exist_ok=True)
    written, skipped = 0, []

    def put(rel: str, data: bytes, mode_from: Path | None = None) -> None:
        nonlocal written
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if Path(rel).suffix.lower() in TEXT_EXT | {".cmd", ".bat", ".ps1", ".toml"} or Path(rel).name in TEXT_NAMES:
            data = data.replace(b"\r\n", b"\n")   # the release is LF everywhere: its hashes must not depend on the author's checkout
        if rel.endswith(".py"):
            data = add_spdx(apply_vocabulary(data.decode("utf-8"), vocabulary)).encode("utf-8")
        dest.write_bytes(data)
        if mode_from is not None and mode_from.exists() and mode_from.stat().st_mode & stat.S_IXUSR:
            dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        written += 1

    obsidian_done = False
    release_edits = load_release_edits(root)
    vocabulary = load_vocabulary(root)
    for rel, (action, rid, via) in sorted(plan["files"].items()):
        src = root / rel
        if action == "drop":
            continue
        if action == "overlay":
            f = root / OVERLAY / rel
            put(rel, f.read_bytes(), f)
        elif action == "copy":
            put(rel, src.read_bytes(), src)
        elif action == "sanitize":
            if rel.endswith(".py"):
                put(rel, apply_release_edits(sanitize_script(src.read_text(encoding="utf-8"), rel), rel, release_edits).encode("utf-8"), src)
            else:
                put(rel, src.read_bytes(), src)
        elif action == "seed":
            skipped.append(rel)
        elif action == "derive":
            if via == "obsidian":
                if not obsidian_done:
                    texts, _, unclassified = derive_obsidian(root, patches)
                    if unclassified:
                        raise ExportError(f"unclassified .obsidian files: {unclassified}")
                    for r, text in texts.items():
                        put(r, text.encode("utf-8"))
                    obsidian_done = True
            elif via == "frontmatter-patch":
                doc = yaml.safe_load(src.read_text(encoding="utf-8"))
                put(rel, dump_yaml_block(apply_patch(doc, yaml.safe_load((patches / "frontmatter.patch.yaml").read_text(encoding="utf-8")))).encode("utf-8"))
            elif via == "interface-patch":
                doc = yaml.safe_load(src.read_text(encoding="utf-8"))
                put(rel, dump_yaml_block(apply_patch(doc, yaml.safe_load((patches / "interface.patch.yaml").read_text(encoding="utf-8")))).encode("utf-8"))
            elif via == "contracts":
                name = {"AI-Agent/contracts/decision-log-v1.0.0.json": "contract-decision-log", "AI-Agent/contracts/skill-record-v1.0.0.json": "contract-skill-record"}.get(rel)
                if not name:
                    raise ExportError(f"no contract patch for {rel}")
                doc = json.loads(src.read_text(encoding="utf-8"))
                put(rel, (json.dumps(release_contract(doc, yaml.safe_load((patches / f"{name}.patch.yaml").read_text(encoding="utf-8"))), indent=4, ensure_ascii=False) + "\n").encode("utf-8"))
            elif via == "release-profile":
                put(rel, derive_profile(root).encode("utf-8"))
            elif via == "test-classification":
                put(rel, seed_test_classification(root).encode("utf-8"))
            else:
                raise ExportError(f"unknown derive step {via!r} for {rel}")
    env = {**os.environ, "VAULT": str(out), "STRATUM_NET_LOG": os.devnull}
    r = subprocess.run([sys.executable, str(out / "AI-Agent/scripts/derive_live_arch.py"), "--derive"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=out)
    if r.returncode != 0:
        raise ExportError(f"the live architecture document could not be derived: {(r.stderr or r.stdout)[-300:]}")
    made = seed_tree(root, out, release_date(root))
    missing = sorted(set(skipped) - set(made))
    if missing:
        raise ExportError(f"seeds the plan lists but nothing generated: {missing}")
    man = write_manifest(out)
    seed_upgrade_state(out, man)
    deny = manifest_doc.get("privacy_denylist") or ()
    allow, guarded = manifest_doc["work_folder_allow"], guarded_folders(manifest_doc)
    findings = check_tree(out, privacy_patterns=deny, work_allow=allow, guarded=guarded)
    findings += core_differs(root, out, manifest_doc)
    if not findings:
        init_repo(out)
    return {"written": written + len(made) + 1, "skipped_seeds": [], "findings": findings}


def main(argv=None) -> int:
    force_utf8_stdio()
    ap = standard_parser(__doc__, "export_release")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--package", action="store_true", help="pack the current tree (a release checkout) into base.zip, full.zip and SHA256SUMS in --dist")
    ap.add_argument("--out", default="")
    ap.add_argument("--dist", default="", help="with --write: also build base.zip, full.zip and SHA256SUMS here")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = Path(os.environ.get("VAULT") or Path(__file__).resolve().parents[2])
    if args.package:
        if not args.dist:
            print("export_release: --package needs --dist DIR", file=sys.stderr)
            return 2
        try:
            stored = json.loads((root / "release_manifest.json").read_text(encoding="utf-8"))
            if stored != build_manifest(root):
                raise ExportError("release_manifest.json does not match the files of this tree; rebuild the release")
            arc = build_archives(root, Path(args.dist))
        except (ExportError, OSError, ValueError) as e:
            print(f"export_release: {e}", file=sys.stderr)
            return 1
        print(f"ARCHIVES base.zip {arc['bytes']['base.zip']} B, full.zip {arc['bytes']['full.zip']} B in {args.dist}")
        return 0
    if args.write:
        if not args.out:
            print("export_release: --write needs --out DIR", file=sys.stderr)
            return 2
        try:
            res = write_release(root, Path(args.out))
        except ExportError as e:
            print(f"export_release: {e}", file=sys.stderr)
            return 1
        print(f"WROTE {res['written']} file(s) to {args.out}")
        if args.dist and not res["findings"]:
            try:
                arc = build_archives(Path(args.out), Path(args.dist))
            except ExportError as e:
                print(f"export_release: {e}", file=sys.stderr)
                return 1
            print(f"ARCHIVES base.zip {arc['bytes']['base.zip']} B ({arc['members']['base.zip']} members), full.zip {arc['bytes']['full.zip']} B ({arc['members']['full.zip']} members) in {args.dist}")
        for g, p, why in res["findings"][:40]:
            print(f"GATE {g}  {p}  {why}")
        print(f"EXPORT-WRITE {'clean' if not res['findings'] else 'findings'} ({len(res['findings'])})")
        return 1 if res["findings"] else 0
    try:
        plan = build_plan(root)
    except ExportError as e:
        print(f"export_release: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({k: v for k, v in plan.items() if k != "files"}, ensure_ascii=False, indent=1))
    else:
        for a in ACTIONS:
            print(f"{a:9} {plan['counts'].get(a, 0):5}")
        print(f"{'total':9} {plan['total']:5}   (overlay-only files: {plan['overlay_new']})")
        print(f"tools     {plan['tools']['built']}/{plan['tools']['declared']} release tools built")
        for k, n in sorted(plan["pending_sanitizers"].items()):
            print(f"pending   sanitizer {k}: {n} file(s) not yet sanitized by the exporter")
        for kind, what, why in plan["notes"]:
            print(f"note      {kind} {what}: {why}")
        for kind, what, why in plan["findings"]:
            print(f"FINDING   {kind} {what}: {why}")
    print(f"EXPORT-PLAN {'complete' if not plan['findings'] else 'blocked'} ({len(plan['findings'])} finding(s))")
    return 1 if plan["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
