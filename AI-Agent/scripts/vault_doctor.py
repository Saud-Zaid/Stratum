#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""vault_doctor.py — say what is wrong with this install, each fault with its fix, and do setup's own steps.

Usage: vault_doctor.py --check [--json]   look only: every finding that is not ok, then one summary line
       vault_doctor.py --summary          the same, for the end of a setup run (exit 3 when a warning is left)
       vault_doctor.py --prepare          setup, before the runtime: the git floor and the repository
       vault_doctor.py --finish [--git-name N] [--git-email E] [--backup-remote ADDRESS]
                                          setup, after the runtime: identity, first commit, backup remote
       vault_doctor.py --set-aside | --restore | --drop-old | --recover
                                          the old runtime during `setup --repair`
       vault_doctor.py --backup-github | --backup-disk | --backup-check | --backup-visibility | --backup-remote
                                          a backup of the vault, by vault_backup.py; its --help has the words

`sh setup.sh --check` (Windows: `.\\setup.cmd --check`) is how a member runs the look-only mode.
Standard library only: it runs through `uv run` before .venv exists. It walks no folder: it reads the manifest's paths.
Exit code: 0 when nothing stops the install, 1 when a finding is `stop` or a step could not be finished, 2 bad usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True  # the look-only mode leaves no file behind
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # a missing script is a finding of --check, not a traceback
    import install_plugins
except (ImportError, SyntaxError):
    install_plugins = None
try:
    import owner_settings
except (ImportError, SyntaxError):
    owner_settings = None
try:
    import privacy_local
except (ImportError, SyntaxError):
    privacy_local = None
try:
    import who_changed
except (ImportError, SyntaxError):
    who_changed = None

try:
    from vault_remotes import (
        NO_PUSH,
        TIMEOUT,
        branch_of,
        clean_env,
        current_system,
        git,
        git_line,
        has_commit,
        is_public,
        out,
        push_addresses,
        push_remote,
        quote,
        redact,
        remote_is_public,
        remotes,
        run_all,
        setup_line,
        shown,
    )
except (ImportError, SyntaxError) as e:  # like this file itself, it is needed for every step
    sys.exit(f"setup: vault_remotes.py cannot be read ({e}): put the release's file back in AI-Agent/scripts")

GIT_FLOOR = (2, 28)  # `git init -b main`
OLD_RUNTIME = ".vault-release/setup-old-runtime"
EXAMPLE_IDENTITY = {"user.name": '"Your Name"', "user.email": '"you@example.com"'}
# what a git without an identity gets for this vault alone; .invalid belongs to nobody (RFC 2606)
NEUTRAL_IDENTITY = {"user.name": "Stratum user", "user.email": "stratum-user@vault.invalid"}
# the step of commit-msg that git_rules.py gives, and the line that adds it to a hook of a release that lacks it
MESSAGE_STEP = re.compile(r"^[^#\n]*git_rules\.py\"?[ \t]+message\b", re.MULTILINE)
MESSAGE_LINE = (
    "if command -v stratum_rules >/dev/null 2>&1; then "
    'stratum_rules "$PY" AI-Agent/scripts/git_rules.py message "$1" || exit 1; fi'
)
GIT_UPDATE = {
    "linux": "sudo apt-get update && sudo apt-get install --only-upgrade git",
    "macos": "brew install git",
    "windows": "winget upgrade --id Git.Git -e",
}
NO_GIT_ON_A_MAC = "xcode-select --install || brew install git"  # a new Mac has no brew


class Finding(NamedTuple):
    """One fault: an id, a level (`stop`, `warn`, `note`), one sentence, and one line that can be pasted."""

    id: str
    level: str
    message: str
    fix: str


# ---- the system and its command lines --------------------------------------------------------------------------------


# ---- git -------------------------------------------------------------------------------------------------------------


def git_version(root: Path) -> tuple[int, int]:
    """(major, minor) of the git on PATH; (0, 0) when none answers."""
    m = re.search(r"git version (\d+)\.(\d+)", git(root, "--version").stdout)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


# ---- the checks ------------------------------------------------------------------------------------------------------


def _place_kind(path: str, system: str, temps: list[str]) -> str:
    """Which place rule `path` falls under, "" for none. Letter case is ignored: two of the systems ignore it."""
    plain = path.replace("\\", "/").lower().rstrip("/") + "/"
    roots = [t.replace("\\", "/").lower().rstrip("/") + "/" for t in temps if t]
    if any(plain.startswith(t) for t in roots):
        return "temporary"
    parts = plain.strip("/").split("/")
    rules = (
        ("onedrive", lambda p: p == "onedrive" or p.startswith(("onedrive ", "onedrive-"))),
        ("dropbox", lambda p: p == "dropbox" or p.startswith(("dropbox ", "dropbox-"))),
        ("icloud", lambda p: p in ("iclouddrive", "mobile documents", "com~apple~clouddocs")),
        ("appdata", lambda p: p == "appdata"),
    )
    return next((kind for kind, rule in rules if any(rule(p) for p in parts)), "")


PLACE_REASONS = {
    "temporary": "is a temporary folder, which the system or an app empties",
    "onedrive": "is synced by OneDrive, which can lock files and break the repository",
    "dropbox": "is synced by Dropbox, which can lock files and break the repository",
    "icloud": "is synced by iCloud Drive, which can remove local files",
    "appdata": "is under AppData, which some apps redirect to a folder of their own",
}


def check_place(path: str, system: str, home: str, temps: list[str]) -> Finding | None:
    """A vault in a folder that is emptied, synced or redirected."""
    fix = setup_line(Path(path), system, " --repair")
    kind = _place_kind(path, system, temps)
    if kind:
        message = f"This folder {PLACE_REASONS[kind]}. Move the vault to a folder of your own, then run setup there."
        return Finding(f"place-{kind}", "warn", message, fix)
    inside = path.replace("\\", "/").lower() + "/"
    cloud = [f"{home.rstrip('/')}/{name}/".lower() for name in ("Desktop", "Documents")]
    if system == "macos" and any(inside.startswith(c) for c in cloud):
        message = (
            "This folder may be synced by iCloud: look in System Settings, your name, iCloud, Drive, "
            "Desktop & Documents Folders. If it is on, move the vault."
        )
        return Finding("place-cloud-folders", "note", message, fix)
    return None


def check_git(system: str, version: tuple[int, int]) -> Finding | None:
    """A git older than the release needs."""
    if version >= GIT_FLOOR:
        return None
    seen = "none answers" if version == (0, 0) else f"this one is {version[0]}.{version[1]}"
    message = f"git {GIT_FLOOR[0]}.{GIT_FLOOR[1]} or newer is needed, and {seen}."
    fix = NO_GIT_ON_A_MAC if system == "macos" and version == (0, 0) else GIT_UPDATE[system]
    return Finding("git-old", "stop", message, fix)


def check_repository(root: Path, system: str) -> Finding | None:
    """No repository here, or the vault sits inside another one."""
    r = git(root, "rev-parse", "--show-toplevel")
    if r.returncode:
        if (root / ".git").exists():
            message = f"git cannot read this repository: {redact(r.stderr.strip())[:300]}"
            return Finding("repository-broken", "stop", message, git_line(root, system, "status"))
        message = "This folder is not a git repository, so nothing is saved and no commit is checked. Run setup."
        return Finding("repository-missing", "stop", message, setup_line(root, system))
    top = r.stdout.strip()
    if os.path.isdir(top) and os.path.samefile(top, root):
        return None
    message = (
        f"The vault is inside another repository, {top}. Move the vault out of it, or give the vault a "
        "repository of its own with the command below."
    )
    return Finding("repository-nested", "stop", message, git_line(root, system, "init -b main"))


def check_history(root: Path, system: str) -> Finding | None:
    """HEAD names no commit although the repository has history: a new first commit would cover it."""
    if has_commit(root):
        return None
    refs = git(root, "for-each-ref", "--count=1")
    branch = out(root, "symbolic-ref", "--quiet", "HEAD")
    # a broken branch file is not listed by for-each-ref, so it is looked for by name
    traces = [out(root, "rev-parse", "--git-path", name) for name in ("logs/HEAD", branch) if name]
    if refs.returncode == 0 and not refs.stdout.strip() and not any((root / t).exists() for t in traces):
        return None
    message = (
        "HEAD has no commit that git can read, yet this repository has history: a damaged last commit, or a new "
        "branch without a commit. Setup makes no commit here: switch to a branch that has commits, or restore the "
        "repository from your backup."
    )
    return Finding("history-unreadable", "stop", message, git_line(root, system, "fsck"))


def missing_identity(root: Path) -> list[str]:
    """The identity keys git has no value for."""
    return [key for key in EXAMPLE_IDENTITY if not out(root, "config", "--get", key)]


def check_identity(root: Path, system: str) -> Finding | None:
    """No name or no email for commits, or an identity that says nothing about the member's account."""
    missing = missing_identity(root)
    if not missing:
        return check_account(root, system)
    level = "warn" if has_commit(root) else "stop"
    lines = [git_line(root, system, f"config {key} {EXAMPLE_IDENTITY[key]}") for key in missing]
    what = " and no ".join(key.replace("user.", "") for key in missing)
    message = (
        f"git has no {what} for your commits. GitHub offers a private email address under Settings, Emails, "
        "if you do not want yours in the history."
    )
    return Finding("identity-missing", level, message, "; ".join(lines))


def check_account(root: Path, system: str) -> Finding | None:
    """What who_changed.py finds wrong with the identity in git, in a team's vault only. Its judgement asks no network
    and starts no gh."""
    if owner_settings is None:
        return None  # it needs that script too, and check_owner names it
    if not owner_settings.team_mode_on(root):
        return None
    if who_changed is None:
        return unloadable(root, system, "identity-unread", "who_changed.py", "the name in your versions is")
    fault = who_changed.identity_fault(root)
    if not fault:
        return None
    message = f"{fault[0].upper()}{fault[1:]}. The command below says how to mend it, and changes nothing."
    return Finding("identity-account", "warn", message, identity_line(root, system))


def identity_line(root: Path, system: str) -> str:
    """The command that says what git would record, from any folder."""
    script = quote(root / "AI-Agent/scripts/who_changed.py", system)
    if system == "windows":
        return f"& {quote(root / '.venv/Scripts/python.exe', system)} {script} --identity"
    return f"bash {quote(root / 'AI-Agent/vault-python', system)} {script} --identity"


def check_origin(root: Path, system: str) -> Finding | None:
    """`origin`, or the branch's push target, is the public repository."""
    branch = branch_of(root)
    target = push_remote(root, branch) if branch else ""
    public_origin = remote_is_public(root, "origin")
    if not public_origin and not any(is_public(a) for a in push_addresses(root, target)):
        return None
    mine = remotes(root).get("origin", [""])[0]
    address = quote(mine, system) if mine and not public_origin and shown(mine) == mine else "<address>"
    where = "origin is" if public_origin else f"a plain git push of {branch} goes to"
    message = f"{where} the public Stratum repository: your notes need a private repository of your own."
    return Finding("origin-public", "warn", message, setup_line(root, system, f" --backup-remote {address}"))


def check_hooks(root: Path, system: str) -> Finding | None:
    """The commit check is off."""
    if not (root / ".githooks").is_dir():
        return None
    if out(root, "config", "--get", "core.hooksPath") != ".githooks":
        message = "The commit check is off: core.hooksPath is not .githooks."
        return Finding("hooks-off", "stop", message, git_line(root, system, "config core.hooksPath .githooks"))
    hooks = [root / ".githooks" / name for name in ("pre-commit", "pre-push", "commit-msg")]
    flat = [hook for hook in hooks if hook.is_file() and not os.access(hook, os.X_OK)]
    if not flat or system == "windows":  # a file there has no executable bit
        return check_old_hooks(root, system)
    message = "The commit check does not run: git skips a hook that is not executable."
    fix = "chmod +x " + " ".join(quote(hook, system) for hook in flat)
    return Finding("hook-not-executable", "stop", message, fix)


def check_old_hooks(root: Path, system: str) -> Finding | None:
    """A hook that a member edited stays at an update, and an older one lets a note marked `privacy: local` go up."""
    if privacy_local is None:
        return unloadable(root, system, "hooks-unread", "privacy_local.py", "the hooks are")
    try:
        old = privacy_local.old_hooks(root)
    except (privacy_local.Refused, OSError):
        return None  # git does not answer: another finding says so
    if not old:
        return check_other_hooks(root, system)
    names = ", ".join(f".githooks/{name}" for name in old)
    message = (
        f"A note marked `privacy: local` can go up to GitHub from this vault: {names} "
        f"{'is' if len(old) == 1 else 'are'} missing, from an older release or changed, so nothing surely looks for "
        "such notes there. Nothing is lost: the fix keeps your own file beside the new one, with `.own` in its name; "
        "carry your own lines over from it. A note that went up before is still on GitHub."
    )
    return Finding("hooks-old", "stop" if "no" in old.values() else "warn", message, new_hooks_line(root, system, old))


def other_hooks(root: Path) -> list:
    """The hooks in place, and the library, whose hash is not the one of this release's file, the library first. None
    in the mother vault, whose hooks are its own, and none without a list to compare with."""
    names = (privacy_local.LIBRARY, *privacy_local.HOOKS)
    wanted = {name: privacy_local.release_hash(root, name) for name in names}
    in_place = {name: root / ".githooks" / name for name in names}
    return [
        n for n in names if wanted[n] and in_place[n].is_file() and privacy_local.file_hash(in_place[n]) != wanted[n]
    ]


def check_other_hooks(root: Path, system: str) -> Finding | None:
    """A hook that looks for local notes, but is not this release's: an older release's, or one the member changed."""
    names = other_hooks(root)
    if not names:
        return None
    message = (
        f"{', '.join(f'.githooks/{name}' for name in names)} {'is' if len(names) == 1 else 'are'} not of this release: "
        "from another release, or changed. If you changed it on purpose, there is nothing to do. Otherwise the fix "
        "keeps your own file beside the new one, with `.own` in its name; carry your own lines over from it."
    )
    return Finding("hooks-other", "note", message, new_hooks_line(root, system, names))


def check_message_rule(root: Path, _system: str) -> Finding | None:
    """A `commit-msg` that a member edited stays at an update, and an older one has no check for an AI co-author line
    (SHW-T44). Silent when `hooks-old` names the same file: its fix brings the whole new one."""
    if privacy_local is None or not (root / ".githooks").is_dir():
        return None
    try:
        file = privacy_local.hook_folder(root) / "commit-msg"
        if not file.is_file() or "commit-msg" in privacy_local.old_hooks(root):
            return None
        text = privacy_local.raw_text(file)
    except (privacy_local.Refused, OSError):
        return None  # git does not answer: another finding says so
    if MESSAGE_STEP.search(text):
        return None
    message = (
        "A commit message that names an AI tool as co-author is not refused in this vault: .githooks/commit-msg is "
        "your own file, or from an older release, and it lacks that check. Your notes are not affected."
    )
    fix = f"add this line to .githooks/commit-msg, before its last line `exit 0`: {MESSAGE_LINE}"
    return Finding("message-rule-missing", "warn", message, fix)


def parked_hook(root: Path, name: str) -> Path | None:
    """The file that an update put aside, when it is this release's: an update that was undone leaves a newer one."""
    found = privacy_local.release_hook(root, name)
    return found.file if found.how == "parked" else None


def new_hooks_line(root: Path, system: str, old: Iterable) -> str:
    """One line that puts this release's files in place, the library first: without it a new hook stops every commit.
    Every other file that is not this release's goes along, and each file stands once."""
    library = root / ".githooks" / privacy_local.LIBRARY
    old_library = not library.is_file() or privacy_local.LIBRARY_GUARD not in privacy_local.raw_text(library)
    other = other_hooks(root)
    hooks = [name for name in privacy_local.HOOKS if name in old or name in other]
    names = [*([privacy_local.LIBRARY] if old_library or privacy_local.LIBRARY in other else []), *hooks]
    missing = [f".githooks/{name}" for name in names if parked_hook(root, name) is None]
    if missing:
        return (
            f"take {' and '.join(missing)} from full.zip of your release (its number is in the file VERSION) at "
            "https://github.com/Saud-Zaid/stratum/releases, keep your own file under another name, put the new one in "
            "its place, and run this check again"
        )
    copy, then = ("Copy-Item -LiteralPath", "; ") if system == "windows" else ("cp", " && ")
    enter = "Set-Location -LiteralPath" if system == "windows" else "cd"
    steps = [f"{enter} {quote(root, system)}"]
    for name in names:
        file = f".githooks/{name}"
        if (root / file).is_file():
            steps.append(f"{copy} {file} {own_name(root, file)}")
        steps.append(f"{copy} .vault-release/conflicts/{file}.upstream {file}")
    if system != "windows" and hooks:
        steps.append("chmod +x " + " ".join(f".githooks/{name}" for name in hooks))
    return then.join(steps)


def own_name(root: Path, file: str) -> str:
    """A free name beside the file for the member's own copy."""
    names = [f"{file}.own", *(f"{file}.own-{i}" for i in range(2, 99))]
    return next(name for name in names if not (root / name).exists())


def runtime_python(root: Path, system: str) -> Path:
    """The interpreter of the vault's own runtime."""
    return root / ".venv" / ("Scripts/python.exe" if system == "windows" else "bin/python")


def run_quietly(root: Path, command: list[str], **extra: str) -> int:
    """The exit code of a command of the runtime; 127 when it does not start. Nothing is written beside it."""
    env = clean_env(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", VAULT=str(root), **extra)
    try:
        return subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=TIMEOUT, check=False).returncode
    except (OSError, subprocess.SubprocessError):
        return 127


def runtime_works(root: Path, system: str) -> bool:
    """True when the interpreter starts, imports the package, and an installed command runs."""
    python = runtime_python(root, system)
    command = python.with_name("stratum-state.exe" if system == "windows" else "stratum-state")
    calls = ([str(python), "-c", "import stratum_cli.main"], [str(command), "--help"])
    return all(run_quietly(root, call) == 0 for call in calls)


def check_runtime(root: Path, system: str) -> Finding | None:
    """No runtime, one that does not run, or one older than the lock."""
    if not (root / ".venv").exists():
        message = "The runtime (.venv) is not built yet."
        return Finding("runtime-missing", "warn", message, setup_line(root, system))
    if not runtime_works(root, system):
        message = "The runtime (.venv) does not run: it was moved, or the Python under it is gone."
        return Finding("runtime-broken", "warn", message, setup_line(root, system, " --repair"))
    lock, stamp = root / "uv.lock", root / ".venv/.stratum-lock-sha256"
    if not (lock.is_file() and stamp.is_file()):
        return None
    if stamp.read_text(encoding="utf-8", errors="replace").strip() == hashlib.sha256(lock.read_bytes()).hexdigest():
        return None
    return Finding("runtime-old", "note", "The runtime is older than uv.lock.", setup_line(root, system))


def check_vocabulary(root: Path, system: str) -> Finding | None:
    """The tokenizer vocabulary was never fetched. Asked of the runtime, with the download off."""
    code = "from _vaultlib import ensure_o200k_cache as e; raise SystemExit(0 if e() else 3)"
    command = [str(runtime_python(root, system)), "-c", code]
    if run_quietly(root, command, PYTHONPATH=str(root / "AI-Agent/scripts"), STRATUM_SKIP_NET="1") != 3:
        return None
    message = "The tokenizer vocabulary is not downloaded: token counts are estimates. Run setup again when online."
    return Finding("vocabulary-missing", "note", message, setup_line(root, system))


def unloadable(root: Path, system: str, finding: str, script: str, lost: str) -> Finding:
    """A script this tool imports is missing or broken."""
    rel = f"AI-Agent/scripts/{script}"
    message = f"{rel} is missing or cannot be loaded: {lost} not checked. Bring the release's file back."
    return Finding(finding, "warn", message, git_line(root, system, f"checkout HEAD -- {rel}"))


def check_plugins(root: Path, system: str) -> Finding | None:
    """Obsidian plugins of the lock that are not installed."""
    if install_plugins is None:
        return unloadable(root, system, "plugins-unknown", "install_plugins.py", "Obsidian plugins are")
    path = root / install_plugins.LOCK_REL
    if not path.is_file():
        return None
    try:
        rows = install_plugins.run(root, install_plugins.load_lock(path), check=True)
    except (ValueError, OSError) as e:
        return Finding("plugins-unknown", "note", f"The plugin list cannot be read: {e}", setup_line(root, system))
    bad = {row[0] for row in rows if row[2] != "OK"}
    if not bad:
        return None
    message = f"Obsidian plugins not installed: {len(bad)}. Run setup again when online."
    return Finding("plugins-missing", "note", message, setup_line(root, system))


def check_owner(root: Path, system: str) -> Finding | None:
    """Settings of AI-Agent/owner.md that nobody has answered."""
    if owner_settings is None:
        return unloadable(root, system, "owner-unknown", "owner_settings.py", "owner settings are")
    try:
        text = (root / owner_settings.OWNER).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    keys = re.findall(r"^- ([^(:\n]+?)[ \t]*[(:]", text, re.MULTILINE)
    asked = [key for key in keys if owner_settings.owner_value(root, key) == "(ask)"]
    if not asked:
        return None
    message = f"Owner settings not answered yet: {len(asked)}. Your agent asks them in its first session."
    return Finding("owner-ask", "note", message, "open the vault with your agent and answer its questions")


def check_cut_off_repair(root: Path, system: str) -> Finding | None:
    """A repair that was stopped half way left the old runtime aside."""
    if not (root / OLD_RUNTIME / "venv").exists():
        return None
    message = "A repair was cut off and the old runtime is set aside: setup puts it back or removes it."
    return Finding("repair-cut-off", "warn", message, setup_line(root, system))


def temporary_folders() -> list[str]:
    """The folders this system empties."""
    named = [t for t in (tempfile.gettempdir(), os.environ.get("TEMP"), os.environ.get("TMP")) if t]
    # the vault's own path is resolved: Windows may name TEMP by its short form (RUNNER~1), and others by a link. The
    # fixed ones stay as they are: on Windows /tmp would become a plain folder of the drive.
    return [*named, *map(os.path.realpath, named), "/tmp", "/var/tmp", "/private/var/folders", "/var/folders"]


def findings(root: Path, system: str) -> list[Finding]:
    """Every finding. A check that cannot run because an earlier one failed is left out: one fault, one finding."""
    version = git_version(root)
    found = [check_place(str(root), system, str(Path.home()), temporary_folders()), check_git(system, version)]
    if version != (0, 0):
        repository = check_repository(root, system)
        found.append(repository)
        if repository is None:
            checks = (check_history, check_identity, check_origin, check_hooks, check_message_rule)
            found += [check(root, system) for check in checks]
    runtime = check_runtime(root, system)
    found += [check_cut_off_repair(root, system), runtime]
    if runtime is None or runtime.id == "runtime-old":
        found.append(check_vocabulary(root, system))
    found += [check_plugins(root, system), check_owner(root, system)]
    return [f for f in found if f]


def report(found: list[Finding], as_json: bool = False) -> int:
    """Print the findings; 1 when one is `stop`, 3 when one is `warn`, else 0."""
    counts = {level: sum(f.level == level for f in found) for level in ("stop", "warn", "note")}
    if as_json:
        print(json.dumps({"findings": [f._asdict() for f in found], **counts}, indent=2))
    else:
        for f in found:
            print(f"{f.level.upper():4} [{f.id}] {f.message}\n     fix: {f.fix}")
        total = ", ".join(f"{n} {level}" for level, n in counts.items())
        print(f"VAULT-DOCTOR {total}" if found else "VAULT-DOCTOR no finding")
    return 1 if counts["stop"] else 3 if counts["warn"] else 0


# ---- setup, before the runtime ---------------------------------------------------------------------------------------


def prepare(root: Path, system: str) -> int:
    """The git floor, then the repository. A vault inside another repository stops here, and nothing is changed."""
    fault = check_git(system, git_version(root))
    if not fault:
        fault = check_repository(root, system)
    if fault and fault.id == "repository-missing":
        r = git(root, "init", "-q", "-b", "main")
        if r.returncode == 0:
            print("setup: made a git repository on branch main")
            return 0
        print(f"setup: git init failed: {redact(r.stderr.strip())}")
    fault = fault or check_history(root, system)
    if not fault:
        return 0
    report([fault])
    return 1


# ---- setup, after the runtime: identity and first commit -------------------------------------------------------------


def set_identity(root: Path, name: str | None, email: str | None) -> None:
    """Write the identity to this repository only, and ask nothing. Name and email are judged each by itself: one that
    was passed is written; one that git has nowhere gets the neutral value; and the neutral value goes again once git
    has one from elsewhere."""
    for key, value in (("user.name", name), ("user.email", email)):
        known = out(root, "config", "--get-all", key).splitlines()
        if value:
            git(root, "config", "--replace-all", key, value)
        elif not known:
            git(root, "config", key, NEUTRAL_IDENTITY[key])
        elif known[-1] == NEUTRAL_IDENTITY[key] and any(v != known[-1] for v in known):
            git(root, "config", "--local", "--unset-all", key)


def _matches(path: Path, entry: dict) -> bool:
    """True when the file on disk has the bytes the manifest lists."""
    if path.is_symlink() or not path.is_file():
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == entry.get("sha256")


def release_list(root: Path, files: dict) -> tuple[list[str], list[str], int]:
    """(paths of the first commit, those that are executable, listed files left out). The settings of a plugin that
    keeps a key in them stay on the disk and out of git (SHW-T75)."""
    held = getattr(privacy_local, "KEYED_SETTINGS", ())
    files = {rel: entry for rel, entry in files.items() if rel not in held}
    paths = [rel for rel, entry in files.items() if _matches(root / rel, entry)]
    executable = [rel for rel in paths if files[rel].get("mode") == "755"]
    extra = ("release_manifest.json", ".vault-release/installed.json")
    return paths + [rel for rel in extra if (root / rel).is_file()], executable, len(files) - len(paths)


def _nul(paths: list[str]) -> str:
    return "".join(f"{p}\0" for p in paths)


def _staged_release(root: Path, paths: list[str], executable: list[str], index: Path) -> tuple[str, str]:
    """(tree, index entries) of the release's files, staged in an index of their own."""
    env = clean_env(GIT_INDEX_FILE=str(index))
    steps = [
        (("update-index", "--add", "-z", "--stdin"), _nul(paths)),
        (("update-index", "--chmod=+x", "-z", "--stdin"), _nul(executable)),
    ]
    if (root / ".vault-release/base").is_dir():  # ignored by the tree's own .gitignore, tracked by the release
        steps.append((("add", "-f", "--", ".vault-release/base"), None))
    steps += [(("write-tree",), None), (("ls-files", "-s", "-z"), None)]
    answers = []
    for args, data in steps:
        r = git(root, *args, env=env, data=data)
        if r.returncode:
            raise OSError(f"git {args[0]} failed: {redact(r.stderr.strip())[:300]}")
        answers.append(r.stdout)
    return answers[-2].strip(), answers[-1]


def _commit(root: Path, tree: str, entries: str, message: str) -> None:
    """Commit `tree` with no hook, and give the real index the same entries; what else it holds stays.

    The index is filled first: if it cannot be, no branch moves, and no later `git status` shows a release file
    as deleted.
    """
    r = git(root, "commit-tree", tree, "-m", message)
    if r.returncode:
        raise OSError(f"git commit-tree failed: {redact(r.stderr.strip())[:300]}")
    for args, data in (
        (("update-index", "-z", "--index-info"), entries),
        (("update-ref", "-m", "setup: first commit", "HEAD", r.stdout.strip()), None),
    ):
        step = git(root, *args, data=data)
        if step.returncode:
            raise OSError(f"git {args[0]} failed: {redact(step.stderr.strip())[:300]}")


def first_commit(root: Path) -> int:
    """The first commit of a repository that has none: the release's own files, and nothing of the member's."""
    try:
        manifest = json.loads((root / "release_manifest.json").read_text(encoding="utf-8"))
        files = dict(manifest["files"])
    except (OSError, ValueError, KeyError, TypeError):
        print("setup: no readable release_manifest.json here: make the first commit yourself (git add, git commit).")
        return 1
    paths, executable, skipped = release_list(root, files)
    try:
        with tempfile.TemporaryDirectory() as folder:
            tree, entries = _staged_release(root, paths, executable, Path(folder) / "index")
        _commit(root, tree, entries, f"Stratum {manifest.get('version', '')}: the release files".replace("  ", " "))
    except OSError as e:
        print(f"setup: the first commit could not be made: {e}")
        return 1
    print(f"setup: made the first commit: the release's {len(paths)} listed files")
    if skipped:
        print(
            f"setup: {skipped} listed files are missing or differ from the release and were left out; "
            "the release zip is the clean source."
        )
    return 0


# ---- setup, after the runtime: the backup remote ---------------------------------------------------------------------


def pushes_home(root: Path) -> bool:
    """True when `origin`, or the remote a plain push goes to, has a push address that is the member's own."""
    branch = branch_of(root)
    for name in {"origin", push_remote(root, branch) if branch else "origin"}:
        # git also takes an address in the place of a remote's name; a name that is no remote (any more) leads nowhere
        written = push_addresses(root, name) or ([name] if re.search(r"[/:\\]", name) else [])
        # what git makes of each after its insteadOf settings, in the same order
        real = out(root, "remote", "get-url", "--push", "--all", name).splitlines() or written
        for pair in zip(written, real, strict=False):
            if not any(is_public(address) or address in ("origin", NO_PUSH) for address in pair):
                return True
    return False


def leave_public(root: Path) -> None:
    """In a clone of the public repository a plain push gets nowhere to go: `origin` becomes `upstream`, which takes no
    push, and the branch follows nothing. Any other origin, a vault that has an `upstream` already, and a push that
    the member has pointed at a place of their own stay: setup runs again after an update, on a vault with a backup."""
    if not remote_is_public(root, "origin") or "upstream" in remotes(root) or pushes_home(root):
        return
    # the push address first, which the rename carries along: cut off between the two, the public address takes no push
    commands = [("config", "--replace-all", "remote.origin.pushurl", NO_PUSH)]
    commands.append(("remote", "rename", "origin", "upstream"))
    failed = run_all(root, commands)
    if failed:
        print(f"setup: the public repository is still origin: {failed}")
        return
    branch = branch_of(root)
    for key in (f"branch.{branch}.remote", f"branch.{branch}.merge", f"branch.{branch}.pushRemote"):
        if branch and out(root, "config", "--local", "--get", key):
            git(root, "config", "--local", "--unset-all", key)
    print("setup: the public Stratum repository is now the remote upstream, which takes no push")


def finish(root: Path, system: str, args: argparse.Namespace) -> int:
    """The identity, the first commit when there is none, then the backup remote when one was given."""
    if check_repository(root, system) or check_history(root, system):
        return 1
    set_identity(root, args.git_name, args.git_email)
    status = 0
    if not has_commit(root) and not missing_identity(root):
        status = first_commit(root)
    if args.backup_remote is not None:
        status = backup(["--backup-remote", args.backup_remote]) or status
    else:
        leave_public(root)
    return status


# ---- the old runtime during a repair ---------------------------------------------------------------------------------


def set_aside(root: Path) -> int:
    """Move the runtime out of the way, inside the vault, where git ignores it."""
    venv, old = root / ".venv", root / OLD_RUNTIME
    if not os.path.lexists(venv):
        return 0
    try:
        old.mkdir(parents=True, exist_ok=True)
        (old / ".gitignore").write_text("*\n", encoding="utf-8")
        os.replace(venv, old / "venv")
    except OSError as e:
        print(f"setup: the old runtime cannot be moved ({e.strerror}): close Obsidian and every agent session on")
        print("setup: this vault, then run setup --repair again.")
        return 1
    return 0


def drop_old(root: Path) -> int:
    """Delete the runtime that was set aside."""
    old = root / OLD_RUNTIME
    shutil.rmtree(old, ignore_errors=True)
    if old.exists():
        print(f"setup: warning: {OLD_RUNTIME} could not be deleted: delete it by hand")
    return 0


def restore(root: Path) -> int:
    """Put the runtime that was set aside back in its place."""
    venv, old = root / ".venv", root / OLD_RUNTIME
    if not (old / "venv").exists():
        return 0
    shutil.rmtree(venv, ignore_errors=True)
    try:
        os.replace(old / "venv", venv)
    except OSError as e:
        print(f"setup: the old runtime could not be put back ({e.strerror}): it is in {OLD_RUNTIME}/venv")
        return 1
    return drop_old(root)


def recover(root: Path, system: str) -> int:
    """After a repair that was cut off: keep the runtime that works."""
    if not (root / OLD_RUNTIME / "venv").exists():
        return 0
    if (root / ".venv").exists() and runtime_works(root, system):
        print("setup: removed the old runtime that a repair left behind")
        return drop_old(root)
    print("setup: put back the old runtime that a cut-off repair had set aside")
    return restore(root)


BACKUP = ("--backup-github", "--backup-disk", "--backup-check", "--backup-visibility", "--backup-remote")


def backup(words: list[str]) -> int:
    """Hand an action on the backup to vault_backup.py, which imports this file, so it is started and not imported.
    Its lines go out as they are and nothing is added, so its last line stays the last. Its exit code is passed on; a
    program that is missing, cannot start or is stopped from outside is a failure too, never a success."""
    script = Path(__file__).resolve().with_name("vault_backup.py")
    if not script.is_file():
        print(f"backup: error: {script.name} is missing beside vault_doctor.py; the next update brings it back")
        return 1
    sys.stdout.flush()
    try:
        env = os.environ | {"VAULT_BACKUP_COMMAND": Path(__file__).name}  # the lines it prints name this file
        code = subprocess.run([sys.executable, str(script), *words], check=False, env=env).returncode
    except OSError as e:
        print(f"backup: error: {script.name} could not start: {e}")
        return 1
    return code if code >= 0 else 1


ACTIONS = ("check", "summary", "prepare", "finish", "set-aside", "restore", "drop-old", "recover")


def parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(
        prog="vault_doctor", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    one = ap.add_mutually_exclusive_group(required=True)
    for action in ACTIONS:
        one.add_argument(f"--{action}", dest="action", action="store_const", const=action)
    ap.add_argument("--json", action="store_true", help="with --check: the findings as data")
    ap.add_argument("--git-name", help="with --finish: the name for this repository's commits")
    ap.add_argument("--git-email", help="with --finish: the email for this repository's commits")
    ap.add_argument("--backup-remote", help="with --finish: your own private repository")
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run one action on the vault this file sits in."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    words = sys.argv[1:] if argv is None else argv
    if words and words[0].split("=")[0] in BACKUP:
        return backup(words)
    args = parser().parse_args(words)
    root, system = Path(__file__).resolve().parents[2], current_system()
    if args.action in ("check", "summary"):
        status = report(findings(root, system), args.json)
        return status if args.action == "summary" else int(status == 1)
    steps = {
        "prepare": lambda: prepare(root, system),
        "finish": lambda: finish(root, system, args),
        "set-aside": lambda: set_aside(root),
        "restore": lambda: restore(root),
        "drop-old": lambda: drop_old(root),
        "recover": lambda: recover(root, system),
    }
    return steps[args.action]()


if __name__ == "__main__":
    sys.exit(main())
