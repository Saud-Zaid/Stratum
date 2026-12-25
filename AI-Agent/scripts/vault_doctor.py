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
import shlex
import shutil
import subprocess
import sys
import tempfile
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

GIT_FLOOR = (2, 28)  # `git init -b main`
TIMEOUT = 120
OLD_RUNTIME = ".vault-release/setup-old-runtime"
NO_PUSH = "no-push-to-the-public-stratum-repository"  # a push address that names no repository
EXAMPLE_IDENTITY = {"user.name": '"Your Name"', "user.email": '"you@example.com"'}
# what a git without an identity gets for this vault alone; .invalid belongs to nobody (RFC 2606)
NEUTRAL_IDENTITY = {"user.name": "Stratum user", "user.email": "stratum-user@vault.invalid"}
# what would point git at another repository than the folder it runs in
REPOSITORY_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR")
PUBLIC = re.compile(
    r"^(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::\d+)?/|(?:[^/@:]*@)?github\.com:)"
    r"/*saud-zaid/stratum(?:\.git)?/*$",
    re.IGNORECASE,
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


def current_system() -> str:
    """`windows`, `macos` or `linux`."""
    if os.name == "nt":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def quote(text: object, system: str) -> str:
    """`text` as one word of the shell a fix line is pasted into: PowerShell on Windows, sh elsewhere."""
    if system == "windows":
        return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(text)) + "'"
    return shlex.quote(str(text))


def setup_line(root: Path, system: str, args: str = "") -> str:
    """The command that runs setup on this vault, from any folder."""
    if system == "windows":
        return f"Set-Location -LiteralPath {quote(root, system)}; .\\setup.cmd{args}"
    return f"cd {quote(root, system)} && sh setup.sh{args}"


def git_line(root: Path, system: str, rest: str) -> str:
    """A git command on this vault, from any folder."""
    return f"git -C {quote(root, system)} {rest}"


def redact(text: str) -> str:
    """`text` with no user name and no token in an address of the form scheme://user:token@host."""
    return re.sub(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s'\"]*@", r"\1", text)


def without_secret(address: str) -> str:
    """`address` as git can still use it, with no token or password: an ssh user name stays."""
    if re.match(r"(?i)(?:git\+)?ssh(?:\+git)?://", address):
        return re.sub(r"(//[^/@:]*):[^/]*@", r"\1@", address)
    return redact(address)


def shown(address: str) -> str:
    """A remote's address as it may be pasted into a public issue."""
    return re.sub(r"^[^/@:]+@(?=[^/]+:)", "", redact(address))


# ---- git -------------------------------------------------------------------------------------------------------------


def clean_env(**extra: str) -> dict[str, str]:
    """The environment without the variables that name another repository."""
    env = {k: v for k, v in os.environ.items() if k not in REPOSITORY_VARS}
    if not sys.stdin.isatty():
        env["GIT_TERMINAL_PROMPT"] = "0"
    return env | {"GIT_OPTIONAL_LOCKS": "0"} | extra


def git(root: Path, *args: str, env: dict | None = None, data: str | None = None) -> subprocess.CompletedProcess:
    """Run git in the vault; a failure is in the return code, never an exception for one that answers."""
    try:
        return subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=root,
            env=env or clean_env(),
            input=data,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(["git", *args], 127, "", str(e))


def out(root: Path, *args: str) -> str:
    """git's answer, or "" when it has none."""
    r = git(root, *args)
    return r.stdout.strip() if r.returncode == 0 else ""


def has_commit(root: Path) -> bool:
    """True when HEAD names a commit."""
    return git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").returncode == 0


def branch_of(root: Path) -> str:
    """The branch that is checked out, "" for a detached HEAD."""
    return out(root, "symbolic-ref", "--quiet", "--short", "HEAD")


def git_version(root: Path) -> tuple[int, int]:
    """(major, minor) of the git on PATH; (0, 0) when none answers."""
    m = re.search(r"git version (\d+)\.(\d+)", git(root, "--version").stdout)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def remotes(root: Path, kind: str = "url") -> dict[str, list[str]]:
    """{remote: its configured `url` or `pushurl` values}, as written in the config."""
    found: dict[str, list[str]] = {}
    for line in out(root, "config", "--get-regexp", rf"^remote\..*\.{kind}$").splitlines():
        key, _, value = line.partition(" ")
        found.setdefault(key[len("remote.") : -len(f".{kind}")], []).append(value)
    return found


def is_public(address: str) -> bool:
    """True for the public Stratum repository, in every form of its address."""
    return bool(PUBLIC.match(address.strip()))


def remote_is_public(root: Path, name: str) -> bool:
    """True when a remote's configured or rewritten address is the public one."""
    addresses = remotes(root).get(name, []) + out(root, "remote", "get-url", "--all", name).splitlines()
    return any(is_public(a) for a in addresses)


def push_remote(root: Path, branch: str) -> str:
    """The remote a plain `git push` of `branch` goes to."""
    named = out(root, "for-each-ref", "--format=%(push:remotename)", f"refs/heads/{branch}")
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        named = named or out(root, "config", "--get", key)
    return named or "origin"


def push_addresses(root: Path, name: str) -> list[str]:
    """Where a push to the remote `name` really goes."""
    return remotes(root, "pushurl").get(name) or remotes(root).get(name, [])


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
    """No name or no email for commits."""
    missing = missing_identity(root)
    if not missing:
        return None
    level = "warn" if has_commit(root) else "stop"
    lines = [git_line(root, system, f"config {key} {EXAMPLE_IDENTITY[key]}") for key in missing]
    what = " and no ".join(key.replace("user.", "") for key in missing)
    message = (
        f"git has no {what} for your commits. GitHub offers a private email address under Settings, Emails, "
        "if you do not want yours in the history."
    )
    return Finding("identity-missing", level, message, "; ".join(lines))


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
        return None
    names = ", ".join(f".githooks/{name}" for name in old)
    message = (
        f"A note marked `privacy: local` can go up to GitHub from this vault: {names} "
        f"{'is' if len(old) == 1 else 'are'} missing, from an older release or changed, so nothing surely looks for "
        "such notes there. Nothing is lost: the fix keeps your own file beside the new one, with `.own` in its name; "
        "carry your own lines over from it. A note that went up before is still on GitHub."
    )
    return Finding("hooks-old", "stop" if "no" in old.values() else "warn", message, new_hooks_line(root, system, old))


def parked_hook(root: Path, name: str) -> Path | None:
    """The release's file that the last update put aside, when it is one that looks for local notes."""
    file = root / ".vault-release" / "conflicts" / ".githooks" / f"{name}.upstream"
    if not file.is_file():
        return None
    text = file.read_text(encoding="utf-8", errors="replace")
    if name == privacy_local.LIBRARY:
        return file if privacy_local.LIBRARY_GUARD in text else None
    return file if privacy_local.surely_reached(text, privacy_local.CALLS % privacy_local.HOOKS[name]) else None


def new_hooks_line(root: Path, system: str, old: dict) -> str:
    """One line that puts the parked files in place, the library first: without it a new hook stops every commit."""
    library = root / ".githooks" / privacy_local.LIBRARY
    old_library = not library.is_file() or privacy_local.LIBRARY_GUARD not in privacy_local.raw_text(library)
    names = [*([privacy_local.LIBRARY] if old_library else []), *old]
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
    if system != "windows":
        steps.append("chmod +x " + " ".join(f".githooks/{name}" for name in old))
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
            checks = (check_history, check_identity, check_origin, check_hooks)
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
    """(paths of the first commit, those that are executable, listed files left out)."""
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


def _same(addresses: list[str], address: str) -> bool:
    """True when `address` is the one address configured, as written or with its token left out."""
    return len(addresses) == 1 and address.rstrip("/") in (
        addresses[0].rstrip("/"),
        without_secret(addresses[0]).rstrip("/"),
    )


def destination(root: Path) -> str:
    """Where a plain push goes now, in words."""
    branch = branch_of(root)
    if not branch:
        return "nowhere (no branch is checked out)"
    name = push_remote(root, branch)
    addresses = push_addresses(root, name)
    return f"{name} ({shown(addresses[0])})" if addresses else "nowhere"


def refusal(root: Path, system: str, address: str) -> str:
    """Why the backup remote cannot be set from this state, "" when it can. Nothing is changed here."""
    if not address or address.startswith("-") or is_public(address):
        return "that is not the address of a private repository of your own (the public Stratum address is refused)"
    branch = branch_of(root)
    if not branch:
        have = git(root, "rev-parse", "--verify", "--quiet", "refs/heads/main").returncode == 0
        return f"no branch is checked out: run {git_line(root, system, 'switch main' if have else 'switch -c main')}"
    if not has_commit(root):
        return "there is no commit yet: run setup first, then this again"
    origin = remotes(root).get("origin", [])
    if not origin or _same(origin, address):
        return ""
    if not remote_is_public(root, "origin"):
        again = setup_line(root, system, f" --backup-remote {quote(without_secret(address), system)}")
        keep = [git_line(root, system, f"config branch.{branch}.{key} origin") for key in ("remote", "pushRemote")]
        return (
            f"origin is another address. To replace it: {git_line(root, system, 'remote set-url origin <address>')}, "
            f"then {again}. To keep it: {keep[0]}; {keep[1]}"
        )
    if "upstream" in remotes(root):
        line = git_line(root, system, "remote rename upstream <another-name>")
        return f"origin is public and a remote named upstream exists: run {line}, then this command again"
    return ""


def remote_heads(root: Path, address: str) -> dict[str, str] | None:
    """{branch of `address`: the commit it points at}; None when it does not answer."""
    r = git(root, "ls-remote", "--heads", address)
    if r.returncode:
        return None
    pairs = (line.split(None, 1) for line in r.stdout.splitlines() if line.strip())
    return {ref.removeprefix("refs/heads/"): sha for sha, ref in pairs}


def has_object(root: Path, sha: str) -> bool:
    """True when the vault holds the commit `sha`."""
    return git(root, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def relation(root: Path, address: str, heads: dict[str, str]) -> str:
    """How a backup with commits this vault lacks relates to it: `shared`, `unrelated` or `unknown`.

    Its commits are fetched into a throwaway repository that reads the vault's objects, so the vault is not changed.
    """
    if any(has_object(root, sha) for sha in heads.values()):
        return "shared"
    local = out(root, "for-each-ref", "--format=%(objectname)", "refs/heads").split()
    if not local or out(root, "rev-parse", "--is-shallow-repository") != "false":
        return "unknown"
    objects = (root / out(root, "rev-parse", "--git-path", "objects")).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        there = f"--git-dir={folder}"
        if git(root, "init", "-q", "--bare", folder).returncode:
            return "unknown"
        Path(folder, "objects/info/alternates").write_text(f"{objects.as_posix()}\n", encoding="utf-8")
        if git(root, there, "fetch", "-q", "--no-tags", address, "+refs/heads/*:refs/heads/*").returncode:
            return "unknown"
        codes = {git(root, there, "merge-base", sha, *local).returncode for sha in heads.values()}
    if 0 in codes:
        return "shared"
    return "unrelated" if codes == {1} else "unknown"


def pull_line(root: Path, system: str, address: str, heads: dict[str, str]) -> str:
    """The command that brings the backup's commits into the checked-out branch."""
    branch = next((name for name in (branch_of(root), "main") if name in heads), next(iter(heads)))
    if _same(remotes(root).get("origin", []), address):
        source = "origin"
    elif without_secret(address) == address:
        source = quote(address, system)
    else:
        source = "<your address, with its token>"
    return git_line(root, system, f"pull --no-rebase --no-edit {source} {quote(branch, system)}")


def ahead(root: Path, system: str, address: str, heads: dict[str, str]) -> str:
    """Why a backup with commits this vault lacks is refused. Only one that shares nothing may be emptied."""
    origin = _same(remotes(root).get("origin", []), address)
    kind = "shared" if origin else relation(root, address, heads)
    if kind == "unrelated":
        return (
            "the repository at that address has another history (a README that GitHub added, for example): "
            "make the repository empty, without a README; if it holds notes of yours, do not empty it: clone it "
            "instead"
        )
    first = f"run {pull_line(root, system, address, heads)} first, then this command again"
    if kind == "shared":
        return f"the backup has newer commits: {first}"
    return (
        "the repository at that address holds commits this vault does not have, and the two could not be "
        f"compared: do not empty it, {first}"
    )


def _wanted(branch: str) -> tuple[tuple[str, str], ...]:
    return (
        (f"branch.{branch}.remote", "origin"),
        (f"branch.{branch}.merge", f"refs/heads/{branch}"),
        (f"branch.{branch}.pushRemote", "origin"),
        ("remote.pushDefault", "origin"),
    )


def _run_all(root: Path, commands: list[tuple[str, ...]]) -> str:
    """Run git commands in order; git's message for the first that fails, else ""."""
    for args in commands:
        r = git(root, *args)
        if r.returncode:
            return redact(r.stderr.strip())[:300]
    return ""


def apply_settings(root: Path, address: str) -> tuple[int, str]:
    """(settings changed, git's message when one failed): make `origin` the member's repository."""
    branch = branch_of(root)
    commands: list[tuple[str, ...]] = []
    if remote_is_public(root, "origin") and not _same(remotes(root)["origin"], address):
        commands.append(("remote", "rename", "origin", "upstream"))
    failed = _run_all(root, commands)
    if failed:
        return 0, failed
    changed = len(commands)
    commands = [] if "origin" in remotes(root) else [("remote", "add", "origin", address)]
    for name in remotes(root):
        if name != "origin" and remote_is_public(root, name) and remotes(root, "pushurl").get(name) != [NO_PUSH]:
            commands.append(("config", "--replace-all", f"remote.{name}.pushurl", NO_PUSH))
    commands += [
        ("config", "--replace-all", key, value)
        for key, value in _wanted(branch)
        if out(root, "config", "--local", "--get-all", key) != value
    ]
    failed = _run_all(root, commands)
    return changed + len(commands), failed


def wrong_target(root: Path, address: str) -> str:
    """Where a plain push goes when that is not the member's repository alone, else ""."""
    name = push_remote(root, branch_of(root))
    if name != "origin" or not _same(remotes(root).get("origin", []), address):
        return destination(root)
    fetch = out(root, "remote", "get-url", "--all", "origin")
    push = out(root, "remote", "get-url", "--push", "--all", "origin")
    return "" if fetch == push else f"origin's push address ({shown(push)})"


def public_remote(root: Path) -> str:
    """The name of the remote at the public address."""
    return next((name for name in remotes(root) if remote_is_public(root, name)), "upstream")


def _open_or_done(root: Path, system: str, address: str, answered: bool) -> int:
    """Read the result back from git and say how it ended."""
    wrong = wrong_target(root, address)
    if wrong:
        print(f"backup remote: error: a plain git push still goes to {wrong}.")
        return 1
    if not answered:
        again = setup_line(root, system, f" --backup-remote {quote(without_secret(address), system)}")
        print(
            f"backup remote: open: the settings are in place, but {shown(address)} did not answer, so it was not "
            f"checked. When it is reachable, run: {again}"
        )
        return 1
    r = git(root, "push", "--dry-run")
    if r.returncode:
        print(f"backup remote: error: a trial push failed: {redact(r.stderr.strip())[:600]}")
        return 1
    print(f"backup remote: a plain git push of {branch_of(root)} goes to {shown(address)}.")
    shallow = out(root, "rev-parse", "--is-shallow-repository") == "true"
    if shallow:
        line = git_line(root, system, f"fetch --unshallow {public_remote(root)}")
        print(f"backup remote: open: this clone is shallow and the server would refuse its push. First: {line}")
    print(f"Tell your agent: set the «backup remote» line of AI-Agent/owner.md to {shown(address)}")
    print(
        "The first upload is one git push, from the terminal or by your agent: Obsidian pulls before it pushes, "
        "and that pull stops while the repository is still empty."
    )
    return 1 if shallow else 0


def backup_remote(root: Path, system: str, address: str) -> int:
    """Point the plain push at the member's own repository: 0 done, 1 open or refused."""
    reason = refusal(root, system, address)
    origin = remotes(root).get("origin", [])
    if not reason and _same(origin, address):
        address = origin[0]  # the address may have been given without the token that origin holds
    heads = None if reason else remote_heads(root, address)
    if heads and not all(has_object(root, sha) for sha in heads.values()):
        reason = ahead(root, system, address, heads)
    if reason:
        print(f"backup remote: refused, nothing changed: {reason}. A plain git push goes now to {destination(root)}.")
        return 1
    changed, failed = apply_settings(root, address)
    if failed:
        print(f"backup remote: error: {failed}. A plain git push goes now to {destination(root)}.")
        return 1
    if not changed:
        print("backup remote: the settings were in place already")
    return _open_or_done(root, system, address, heads is not None)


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
    failed = _run_all(root, commands)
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
        status = backup_remote(root, system, args.backup_remote) or status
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
    args = parser().parse_args(argv)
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
