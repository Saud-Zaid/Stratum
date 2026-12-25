#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""vault_backup.py: set up a backup of the vault, on GitHub or on a disk, and prove it by reading it back (SHW-T27).

Usage: --backup-github [NAME] [--yes]   a private repository on GitHub; without --yes it only looks
       --backup-disk FOLDER             a repository in an empty folder of an external disk
       --backup-check                   read every backup of the vault back and say how old it is
       --backup-visibility [ADDRESS]    one word, `public`, `private` or `unknown`; changes nothing
       --backup-remote ADDRESS          a repository made by hand; uploads nothing

Setup and the doctor start this file for these actions, and it takes them itself too. Every way that sets up a backup
goes through four acts: the address is not public, the `backup remote` line of AI-Agent/owner.md is saved, the vault is
uploaded, the backup is read back.
It installs nothing, runs no login, deletes nothing on a host, and keeps and prints no token. Standard library only.
Exit code: 0 done, 1 refused, open or failed, 2 bad usage or no backup to ask about.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import owner_settings
import privacy_local
import vault_remotes as R

LOOK_SECONDS = 5  # the limit for the whole look, all addresses together
SAVE_SECONDS = 1800  # a save runs the vault's hook with its suites
SEND_SECONDS = 6 * 3600  # the first upload of a big vault over a slow line
API = "https://api.github.com"  # the one place that the environment's token is sent to
OWNER = owner_settings.OWNER
COMMAND = os.environ.get("VAULT_BACKUP_COMMAND") or Path(__file__).name  # the script that the member's lines name
DISK = "disk"
HOOK_LINES = 60  # of a refused save: the reason stands above the hook's warnings
NAMED = 5  # folders with a git of their own that are named one by one
GOOD_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
TOKEN = re.compile(r"\b(?:gh[a-z]_[A-Za-z0-9]{4,}|github_pat_[A-Za-z0-9_]{4,})")
# what git says when a host answered the question without a login and said no
REFUSED = re.compile(
    r"terminal prompts disabled|could not read Username|Authentication failed|returned error: 40[134]|not found",
    re.IGNORECASE,
)
NOT_READ = "could not be read without a login, which is right for a private repository; make sure that it is private"


class Stop(Exception):
    """The action ends here with exit 1; the text says why and what is left."""


class Answer(NamedTuple):
    """A program that ended, or did not end in its time (`code` is None)."""

    code: int | None
    out: str
    err: str


class Account(NamedTuple):
    """The login that gh has on github.com. `rights` is None when gh does not tell them."""

    login: str
    rights: frozenset | None
    protocol: str


# ---- programs --------------------------------------------------------------------------------------------------------


def clean(text: str) -> str:
    """A program's words with no token and no password in them."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name):
            text = text.replace(os.environ[name], "***")
    return R.redact(TOKEN.sub("***", text)).strip()


def end_tree(p: subprocess.Popen) -> None:
    """Stop a program and what it started: git's own helper would keep the pipes open."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
    else:
        os.killpg(p.pid, signal.SIGKILL)


def run(cmd: list, cwd: Path, env: dict, seconds: float) -> Answer:
    """Run a program that asks nothing, for so many seconds at most."""
    pipes = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    words = {"text": True, "encoding": "utf-8", "errors": "replace"}
    try:
        p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=env, start_new_session=True, **pipes, **words)
    except OSError as e:
        return Answer(127, "", str(e))
    try:
        out, err = p.communicate(timeout=max(seconds, 0.01))
    except subprocess.TimeoutExpired:
        end_tree(p)
        p.communicate()
        return Answer(None, "", "no answer in time")
    return Answer(p.returncode, out, err)


def git(root: Path, *args: str, seconds: float = SAVE_SECONDS) -> Answer:
    """Git in the vault with the member's settings, for the commands that may take long."""
    env = R.clean_env(GIT_TERMINAL_PROMPT="0")
    return run(["git", "-c", "core.quotepath=off", *args], root, env, seconds)


def gh(*args: str, seconds: float = 60) -> Answer:
    """gh on github.com, whatever server the member's environment names."""
    env = {k: v for k, v in os.environ.items() if k not in ("GH_DEBUG", "GH_REPO")}
    env |= {"GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    return run([shutil.which("gh") or "gh", *args], Path(tempfile.gettempdir()), env, seconds)


def own_line(root: Path, system: str, args: str) -> str:
    """The command that starts an action from any folder, under the name that the member knows it by."""
    script = f"AI-Agent/scripts/{COMMAND} {args}"
    if system == "windows":
        return f"Set-Location -LiteralPath {R.quote(root, system)}; .\\AI-Agent\\vault-python.ps1 {script}"
    return f"cd {R.quote(root, system)} && AI-Agent/vault-python {script}"


# ---- addresses -------------------------------------------------------------------------------------------------------


def is_folder(address: str) -> bool:
    """True for a path on a disk, false for the address of a host."""
    if address.lower().startswith("file://") or re.match(r"[A-Za-z]:[\\/]", address):
        return True
    return "://" not in address and not re.match(r"[^/\\:]+:", address)


def web_form(address: str) -> str:
    """The address as everybody would open it: https, with no user, token or port of ssh."""
    m = re.match(r"(?i)([a-z][a-z0-9+.-]*)://(?:[^/@]*@)?([^/:]+)(:\d+)?/+(.*)", address)
    if m:
        scheme, host, port, path = m.group(1).lower(), m.group(2), m.group(3) or "", m.group(4)
        if scheme in ("http", "https"):
            return f"{scheme}://{host}{port}/{path}"
    else:
        host, _colon, path = address.rpartition("@")[2].partition(":")
    host = re.sub(r"(?i)^ssh\.github\.com$", "github.com", host)
    return f"https://{host}/{path.lstrip('/')}"


def github_name(address: str) -> str:
    """`owner/repository` of an address on github.com, else ""."""
    m = re.fullmatch(r"(?i)https?://(?:www\.)?github\.com(?::443)?/([^/]+)/([^/]+?)(?:\.git)?/*", web_form(address))
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def addresses_of(root: Path, name: str) -> list[str]:
    """Where a push to a remote goes, or its fetch address where the doctor closed the push."""
    push = R.out(root, "remote", "get-url", "--push", "--all", name).splitlines()
    return R.out(root, "remote", "get-url", "--all", name).splitlines() if R.NO_PUSH in push else push


def fed(root: Path) -> str:
    """The remote that a plain push goes to."""
    return R.push_remote(root, R.branch_of(root) or "main")


def backups(root: Path) -> list[str]:
    """The remotes that hold a backup of this vault: the one a plain push feeds, `origin` and the disk."""
    known = R.remotes(root)
    names = [n for n in dict.fromkeys((fed(root), "origin", DISK)) if n in known and not R.remote_is_public(root, n)]
    return [n for n in names if R.NO_PUSH not in R.push_addresses(root, n)]


# ---- one call that only looks ----------------------------------------------------------------------------------------


def certificates() -> list[str]:
    """Git for Windows keeps in its system settings where the certificates are. They hold no login, and without them no
    address of the https form answers."""
    if os.name != "nt":
        return []
    found = []
    for key in ("http.sslBackend", "http.sslCAInfo"):
        value = R.out(Path(tempfile.gettempdir()), "config", "--system", "--get", key)
        found += ["-c", f"{key}={value}"] if value else []
    return found


def without_login(address: str, until: float) -> str:
    """Ask the host as a stranger: `answered`, `refused`, or `silent` when it did not answer."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_")) and k != "SSH_ASKPASS"}
    with tempfile.TemporaryDirectory(prefix="stratum-look-", ignore_cleanup_errors=True) as home:
        env |= dict.fromkeys(("HOME", "USERPROFILE", "XDG_CONFIG_HOME"), home)
        env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
        env |= {"LC_ALL": "C", "LANGUAGE": "C", "GIT_CEILING_DIRECTORIES": str(Path(home).parent)}
        cmd = ["git", "-c", "credential.helper=", *certificates(), "ls-remote", "--", web_form(address)]
        r = run(cmd, Path(home), env, until - time.monotonic())
    if r.code == 0:
        return "answered"
    return "refused" if r.code is not None and REFUSED.search(r.err) else "silent"


class SameHost(urllib.request.HTTPRedirectHandler):
    """A renamed repository is answered with another address; the token goes there only when it is GitHub's own."""

    def redirect_request(
        self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> urllib.request.Request | None:
        """The next request, or none."""
        return super().redirect_request(req, fp, code, msg, headers, newurl) if newurl.startswith(f"{API}/") else None


OPENER = urllib.request.build_opener(SameHost)


def asked_with_token(name: str, token: str, until: float) -> str:
    """What GitHub's own interface says about a repository, with the token of the environment."""
    said: list[str] = []

    def ask() -> None:
        head = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "stratum"}
        try:
            request = urllib.request.Request(f"{API}/repos/{name}", headers=head)
            with OPENER.open(request, timeout=max(until - time.monotonic(), 0.01)) as r:
                said.append(str(json.loads(r.read(1 << 20)).get("visibility", "")))
        except (OSError, ValueError, AttributeError):
            pass

    asking = threading.Thread(target=ask, daemon=True)  # a host that sends a byte a second must not hold the look
    asking.start()
    asking.join(max(until - time.monotonic(), 0))
    return said[0] if said else ""


def with_login(address: str, until: float) -> str:
    """The `visibility` that a login reads, in capitals; "" with no login or no answer."""
    name = github_name(address)
    if not name:
        return ""
    if shutil.which("gh"):
        r = gh("repo", "view", f"github.com/{name}", "--json", "visibility", seconds=until - time.monotonic())
        return str(as_dict(r.out).get("visibility", "")).upper() if r.code == 0 else ""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    return asked_with_token(name, token, until).upper() if token else ""


def as_dict(text: str) -> dict:
    """A program's JSON object, {} for anything else."""
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def look(address: str, until: float | None = None) -> str:
    """Can everybody read this repository? `public`, `private` or `unknown`. A stranger's question comes first: its
    answer proves `public` and sends no token. Only a login proves `private`, and only after the host said no."""
    until = time.monotonic() + LOOK_SECONDS if until is None else until
    if is_folder(address):
        return "unknown"
    said = without_login(address, until)
    if said == "answered":
        return "public"
    seen = with_login(address, until) if said == "refused" else ""
    return {"PRIVATE": "private", "INTERNAL": "public", "PUBLIC": "public"}.get(seen, "unknown")


def look_at_all(addresses: list[str]) -> str:
    """One word for a remote with one address or several: the worst of them."""
    until = time.monotonic() + LOOK_SECONDS
    words = {look(a, until) for a in addresses}
    return next(w for w in ("public", "unknown", "private") if w in words)


def visibility(root: Path, address: str) -> int:
    """Print one word and nothing else."""
    addresses = [address] if address else addresses_of(root, fed(root))
    if not addresses:
        print("no backup is set up", file=sys.stderr)
        return 2
    print(look_at_all(addresses))
    return 0


# ---- the four acts ---------------------------------------------------------------------------------------------------


def admit(address: str) -> None:
    """Act 1: an address that everybody can read is refused. A folder is not asked."""
    if is_folder(address):
        return
    word = look(address)
    if word == "public":
        raise Stop(
            f"refused, nothing changed: more people than you can read {R.shown(address)}, so your notes would be "
            "public there. Make the repository private, then run this again"
        )
    if word == "unknown":
        print(f"backup: {R.shown(address)} {NOT_READ}.")


def new_owner_text(text: str, address: str) -> str:
    """owner.md with this address in its `backup remote` line, and no other byte changed."""
    m = owner_settings._pattern("backup remote").search(text)  # the one parser of owner.md
    if m:
        lead = "" if m.start(1) > 0 and text[m.start(1) - 1] in " \t" else " "
        return text[: m.start(1)] + lead + address + text[m.end(1) :]
    end = "\r\n" if "\r\n" in text else "\n"
    settings = list(re.finditer(r"^- .*(?:\r?\n|$)", text, re.M))
    at = settings[-1].end() if settings else len(text)
    before = "" if not at or text[at - 1] == "\n" else end
    return f"{text[:at]}{before}- backup remote: {address}{end}{text[at:]}"


def write_line(root: Path, address: str) -> None:
    """Act 2: the vault says of itself where its backup is, saved through the hook as one commit of that file."""
    file = root / OWNER
    try:
        before = file.read_bytes()
        now = new_owner_text(before.decode("utf-8"), R.without_secret(address)).encode("utf-8")
        if now != before:
            file.write_bytes(now)
    except (OSError, UnicodeDecodeError) as e:
        raise Stop(f"stopped before the upload: {OWNER} cannot be written ({e}). Nothing was uploaded") from e
    if not R.out(root, "status", "--porcelain", "--", OWNER):
        return
    r = git(root, "commit", "-q", "-m", "docs: name the backup of this vault", "--", OWNER)
    if r.code != 0:
        file.write_bytes(before)
        said = "\n".join(clean(r.out + "\n" + r.err).splitlines()[-HOOK_LINES:])
        raise Stop(f"stopped before the upload: the line in {OWNER} could not be saved. Nothing was uploaded.\n{said}")


def names_a_host(root: Path) -> bool:
    """True when owner.md names a backup already that is no folder: a disk's line may follow the disk."""
    value = (owner_settings.owner_value(root, "backup remote") or "").strip("` ")
    folder = value.startswith("/") or re.match(r"[A-Za-z]:[\\/]|\\\\", value)
    return value.lower() not in ("", "none", "(ask)") and not folder


def upload(root: Path, remote: str) -> tuple[str, Answer]:
    """Act 3: send the last save. Returns the commit that was sent; a later save is not part of it."""
    sent = R.out(root, "rev-parse", "HEAD")
    r = git(root, "push", remote, f"{sent}:refs/heads/{R.branch_of(root)}", seconds=SEND_SECONDS)
    return sent, r


def files_of(folder: Path, commit: str) -> list[str]:
    """Every path of a commit."""
    return [f for f in R.git(folder, "ls-tree", "-r", "-z", "--name-only", commit).stdout.split("\0") if f]


def count_notes(root: Path, files: list[str]) -> int:
    """The notes among these files: those in the five folders, and the member's own in any other place."""
    try:
        shipped = json.loads((root / "release_manifest.json").read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        shipped = None  # without the release's list nobody can tell whose file it is

    def counts(path: str) -> bool:
        if path.split("/")[0] in privacy_local.NOTE_FOLDERS:
            return True
        return shipped is not None and path not in shipped and not path.startswith((".", "AI-Agent/"))

    return sum(1 for f in files if privacy_local.is_note(f) and counts(f))


def read_back(root: Path, remote: str, sent: str, address: str = "") -> str:
    """Act 4: clone the last commit of the backup, compare it with the one that was sent, and say what it holds."""
    address = address or next(iter(addresses_of(root, remote)), "")
    where, branch = R.shown(address), R.branch_of(root)
    with tempfile.TemporaryDirectory(prefix="stratum-check-", ignore_cleanup_errors=True) as tmp:
        there = Path(tmp, "backup")
        how = ["--no-local", "--no-checkout", "--depth", "1", "--single-branch", "--branch", branch]
        r = git(root, "clone", "-q", *how, "--", address, str(there), seconds=SEND_SECONDS)
        if r.code != 0:
            raise Stop(f"NOT checked: the backup at {where} could not be read back: {clean(r.err)[-400:]}")
        head, files = R.out(there, "rev-parse", "HEAD"), files_of(there, "HEAD")
        when = R.out(there, "log", "-1", "--format=%cI")
    day = datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")
    if head != sent:
        behind = R.git(root, "merge-base", "--is-ancestor", head, sent).returncode == 0
        if behind:
            count = R.out(root, "rev-list", "--count", f"{head}..{sent}")
            raise Stop(f"the backup at {where} is old: it lacks your last {count} saves. Its last one is of {day}")
        raise Stop(f"the backup at {where} holds other saves than this vault. Its last one is of {day}")
    if files != files_of(root, sent):
        raise Stop(f"the backup at {where} does not hold the same files as the save that was sent, of {day}")
    return f"checked: the backup holds {count_notes(root, files)} notes, as of {day}"


def question(root: Path) -> None:
    """The one thing left to ask, for the place that a plain push goes to."""
    if owner_settings.owner_word(root, "push without asking", "no") != "yes":
        print(
            "Ask the owner: «Shall I send each change there by myself from now on?» Then write the answer, yes or no, "
            f"into the line «push without asking» of {OWNER}."
        )


def check_all(root: Path) -> int:
    """`--backup-check`: every backup with its date; 1 when one of them is not the vault as last saved."""
    names = backups(root)
    if not names or not R.has_commit(root):
        print("no backup is set up", file=sys.stderr)
        return 2
    sent, bad = R.out(root, "rev-parse", "HEAD"), 0
    for name in names:
        addresses = addresses_of(root, name)
        host = "" if all(is_folder(a) for a in addresses) else f" ({look_at_all(addresses)})"
        for address in addresses:
            try:
                print(f"{name}{host}: {read_back(root, name, sent, address)}")
            except Stop as e:
                bad = 1
                print(f"{name}{host}: {e}")
    return bad


# ---- before any way --------------------------------------------------------------------------------------------------


def ready(root: Path, system: str) -> None:
    """What every new way needs of the vault."""
    if owner_settings.team_mode_on(root):
        raise Stop("refused, nothing changed: this vault belongs to a team, and its lead sets up the repository")
    if not R.has_commit(root):
        raise Stop("refused, nothing changed: there is no commit yet: run setup first, then this again")
    if not R.branch_of(root):
        raise Stop(f"refused, nothing changed: {R.refusal(root, system, 'x')}")


def own_origin(root: Path) -> str:
    """The address of `origin` when it is the member's own, else ""."""
    if "origin" not in R.remotes(root) or R.remote_is_public(root, "origin"):
        return ""
    return next(iter(addresses_of(root, "origin")), "")


def own_host(root: Path) -> tuple[str, str]:
    """(remote, address) of the member's backup on a host, whatever its name; the one a plain push feeds goes first."""
    for name in backups(root):
        for address in addresses_of(root, name):
            if not is_folder(address):
                return name, address
    origin = own_origin(root)
    return ("origin", origin) if origin and not is_folder(origin) else ("", "")


def part_of_history(root: Path, system: str) -> str:
    """The sentence on a vault that lacks the start of its history, "" for a whole one: every upload is refused."""
    if R.out(root, "rev-parse", "--is-shallow-repository") != "true":
        return ""
    name = R.public_remote(root)
    line = R.git_line(root, system, f"fetch --unshallow {name if name in R.remotes(root) else fed(root)}")
    return f"This vault holds only a part of its history, and no backup would take it. First: {line}"


# ---- a private repository on GitHub ----------------------------------------------------------------------------------


def proposed_name(root: Path) -> str:
    """The vault folder's name where GitHub would keep it as it is."""
    return root.name if good_name(root.name) else "my-vault"


def good_name(name: str) -> bool:
    """True for a name that GitHub keeps as it is."""
    return bool(GOOD_NAME.fullmatch(name)) and name.strip(".") != "" and not name.lower().endswith((".git", ".wiki"))


def account() -> Account | None:
    """The login of gh on github.com, None when there is none."""
    r = gh("auth", "status", "--hostname", "github.com", "--json", "hosts")
    hosts = as_dict(r.out).get("hosts")
    if isinstance(hosts, dict):
        for one in hosts.get("github.com") or []:
            if one.get("active") and one.get("state") == "success":
                rights = frozenset(filter(None, re.split(r"[,\s]+", one.get("scopes") or "")))
                return Account(one.get("login", ""), rights or None, one.get("gitProtocol") or "https")
        return None
    r = gh("auth", "status", "--hostname", "github.com")  # an older gh knows no --json here
    text = r.out + r.err
    m = re.search(r"Logged in to github\.com (?:account|as) (\S+)", text)
    if r.code != 0 or not m:
        return None
    line, protocol = re.search(r"Token scopes:(.*)", text), re.search(r"protocol:?\s*(\w+)", text)
    rights = frozenset(re.findall(r"[a-z_:]+", line.group(1))) if line else frozenset()
    return Account(m.group(1), rights or None, protocol.group(1) if protocol else "https")


def repository(name: str) -> dict:
    """What gh says of `<account>/<name>`: {} when there is none. Raises Stop when it cannot say."""
    r = gh("repo", "view", f"github.com/{name}", "--json", "visibility,isEmpty,nameWithOwner")
    if r.code == 0:
        return as_dict(r.out)
    if "could not resolve to a repository" in r.err.lower():
        return {}
    raise Stop(f"refused, nothing changed: gh could not ask GitHub: {clean(r.err)[:300] or 'no answer'}")


def usable(found: dict, name: str) -> bool:
    """True for a private, empty repository under exactly this name: one that an earlier run left."""
    same = str(found.get("nameWithOwner", "")).lower() == name.lower()
    return same and found.get("visibility") == "PRIVATE" and found.get("isEmpty") is True


def login_lines(root: Path, who: Account) -> tuple[bool, list[str]]:
    """(may go on, the lines on the right that the first upload needs): the release holds workflow files."""
    if who.protocol != "https" or not R.out(root, "ls-tree", "HEAD", "--", ".github/workflows"):
        return True, []
    helpers = R.out(root, "config", "--get-regexp", r"^credential\.(https://github\.com\.)?helper$")
    if "auth git-credential" in helpers and who.rights and "workflow" not in who.rights:
        line = "gh auth refresh --hostname github.com --scopes workflow"
        return False, [
            "GitHub would refuse the first upload: this login may not send workflow files, and the vault holds some.",
            f"Run this in a terminal of your own, then this command again: {line}",
        ]
    if "auth git-credential" not in helpers or not who.rights:
        return True, ["Note: GitHub may refuse the first upload when git's login may not send workflow files."]
    return True, []


def host_there(root: Path, address: str) -> list[str]:
    """The first case: a backup on a host is there already."""
    name = fed(root)
    branch = R.branch_of(root)
    seen = f"refs/remotes/{name}/{branch}"
    lines = [f"A backup on a host is there already: a plain git push goes to {R.destination(root)}."]
    when = R.out(root, "log", "-1", "--format=%cI", seen)
    if when:
        count = R.out(root, "rev-list", "--count", f"{seen}..HEAD")
        day = datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")
        lines.append(f"The last save that went up is of {day}; {count} saves wait.")
    else:
        lines.append("Nothing was uploaded to it from here yet.")
    said = {"public": "EVERYBODY can read it, or more people than you", "private": "it is private"}
    lines.append(f"{R.shown(address)}: {said.get(look(address), NOT_READ)}.")
    return lines


def github(root: Path, system: str, given: str, yes: bool) -> int:
    """`--backup-github`: say which case holds; with `yes`, and only in the case that is ready, do it."""
    ready(root, system)
    name = given or proposed_name(root)
    if not good_name(name):
        raise Stop(f"refused, nothing changed: GitHub would change the name {name}. Take another, such as my-vault")
    go_on, lines, full = github_case(root, system, name)
    if go_on and yes:
        return make(root, system, *full)
    print("\n".join(lines))
    if yes:
        print("backup: refused, nothing changed.")
    return int(yes)


def github_case(root: Path, system: str, name: str) -> tuple[bool, list[str], tuple]:
    """(may `--yes` go on, the lines to show, what `make` needs)."""
    origin = own_origin(root)
    if origin and is_folder(origin):
        line = R.git_line(root, system, "remote rename origin disk")
        return False, [f"Your backup is the folder {origin}. Give it the name disk, then run this again: {line}"], ()
    who = account() if shutil.which("gh") else None
    full = f"{who.login}/{name}" if who else ""
    if origin and (not full or github_name(origin).lower() != full.lower()):
        return False, host_there(root, origin), ()
    if not shutil.which("gh"):
        link = f"https://github.com/new?name={name}&visibility=private"
        add = R.setup_line(root, system, " --backup-remote <address>")
        return (
            False,
            [
                "Two steps, the first one in your browser:",
                f"1. Open {link} and make the repository. Keep it private, and add no README, licence or .gitignore.",
                f"2. Then run this with its address: {add}",
            ],
            (),
        )
    if not who:
        line = "gh auth login --web --git-protocol https"
        return (
            False,
            [
                "GitHub's program gh is here but not logged in. Run this in a terminal of your own; answer yes when "
                f"it asks whether git should use this login: {line}",
                "Then run this command again. Without gh: make an empty private repository on github.com and run "
                f"{R.setup_line(root, system, ' --backup-remote <address>')}",
            ],
            (),
        )
    found = repository(full)
    if origin and not usable(found, full):
        return False, host_there(root, origin), ()
    if found and not usable(found, full):
        return False, [f"{full} is there already on GitHub and is not private and empty. Give another name."], ()
    part = part_of_history(root, system)
    if part:
        return False, [part], ()
    go_on, right = login_lines(root, who)
    return go_on, [*plan_lines(root, system, full, name, bool(found)), *right], (full, bool(found), who.protocol)


def plan_lines(root: Path, system: str, full: str, name: str, found: bool) -> list[str]:
    """What `--yes` would do, for the member to read."""
    verb = "This uses the empty PRIVATE repository" if found else "This makes a PRIVATE repository"
    lines = [
        f"{verb} `{full}` on GitHub, uploads {len(files_of(root, 'HEAD'))} files to it and points this vault's "
        "backup at it. Nothing was done yet."
    ]
    stay = privacy_local.listed(root)
    if stay:
        lines.append(f"These stay on this machine: {', '.join(privacy_local.shown(p) for p in stay)}")
    again = own_line(root, system, f"--backup-github {name} --yes")
    return [*lines, f"On the owner's yes, which covers the upload, run: {again}"]


def make(root: Path, system: str, full: str, found: bool, protocol: str) -> int:
    """The run with `--yes`."""
    if not found:
        r = gh("repo", "create", full, "--private")
        if r.code != 0:
            raise Stop(f"refused, nothing in the vault changed. gh says: {clean(r.err + r.out)[:400] or 'no answer'}")
        found_now = seen_again(full)
        if found_now.get("visibility") != "PRIVATE":
            word = found_now.get("visibility") or "not known"
            raise Stop(
                f"stopped: the repository {full} was made on GitHub, but its visibility is {word}. Nothing "
                "was uploaded to it, and it was not deleted: look at it on github.com"
            )
    address = f"git@github.com:{full}.git" if protocol == "ssh" else f"https://github.com/{full}.git"
    try:
        admit(address)
        if not R.same(R.remotes(root).get("origin", []), address):
            reason = R.refusal(root, system, address)
            if reason:
                raise Stop(reason)
        failed = R.apply_settings(root, address)[1]
        if failed:
            raise Stop(failed)
        write_line(root, address)
        sent, r = upload(root, "origin")
        if r.code != 0:
            raise Stop(f"the upload failed: {clean(r.err)[-400:]}")
        print(f"origin: {read_back(root, 'origin', sent)}")
    except Stop as e:
        again = own_line(root, system, f"--backup-github {full.partition('/')[2]} --yes")
        raise Stop(
            f"open: the private repository {full} exists on GitHub, and the backup is not finished: {e}\n"
            f"When git has no login for GitHub, run in a terminal of your own: gh auth setup-git\nThen: {again}"
        ) from e
    print(f"Your backup is the private repository {full}. A plain git push goes there.")
    question(root)
    return 0


def seen_again(full: str) -> dict:
    """The new repository as gh sees it; GitHub may need a moment to know it."""
    for wait in (0, 1, 2):
        time.sleep(wait)
        try:
            found = repository(full)
        except Stop:
            continue
        if found:
            return found
    return {}


# ---- a disk ----------------------------------------------------------------------------------------------------------


def disk_folder(root: Path, system: str, given: str) -> tuple[Path, bool]:
    """(the folder, whether it holds an empty repository from an earlier run). Raises Stop for one that is in use."""
    folder = Path(given).expanduser().resolve()
    inside = folder == root or root in folder.parents or folder in root.parents
    if inside:
        raise Stop("refused, nothing changed: that folder and the vault lie in each other. Take one on another disk")
    if not folder.parent.is_dir() or (folder.exists() and not folder.is_dir()):
        raise Stop(f"refused, nothing changed: there is no folder {folder}. Is the disk plugged in?")
    held = [p for p in folder.iterdir() if p.name != ".DS_Store"] if folder.is_dir() else []
    if not held:
        return folder, False
    if R.out(folder, "rev-parse", "--is-bare-repository") == "true" and (folder / "HEAD").is_file():
        if not R.out(folder, "for-each-ref", "--count=1"):
            return folder, True
    if any(is_folder(a) and Path(a).resolve() == folder for n in backups(root) for a in addresses_of(root, n)):
        raise Stop(
            f"nothing changed: {folder} is a backup of this vault already. To read it back: "
            f"{own_line(root, system, '--backup-check')}"
        )
    raise Stop(f"refused, nothing changed: {folder} holds something already. Take an empty folder")


def disk_place(root: Path, system: str, given: str) -> tuple[Path, bool, bool]:
    """(the folder, whether it holds an empty repository, whether the remote `disk` is this folder already)."""
    folder, there = disk_folder(root, system, given)
    known = R.remotes(root).get(DISK, [])
    if known and Path(known[0]).resolve() != folder:
        raise Stop(
            f"refused, nothing changed: your disk backup is {known[0]} already. If that disk is lost, or this one "
            f"takes its place, run the next line and then this command again. The old copy stays as it is.\n"
            f"{R.git_line(root, system, f'remote remove {DISK}')}"
        )
    part = part_of_history(root, system)
    if part:
        raise Stop(f"refused, nothing changed. {part}")
    return folder, there, bool(known)


def disk(root: Path, system: str, given: str) -> int:
    """`--backup-disk`."""
    ready(root, system)
    folder, there, known = disk_place(root, system, given)
    if not there:
        r = git(root, "init", "-q", "--bare", "--initial-branch", R.branch_of(root), str(folder))
        if r.code != 0:
            raise Stop(f"refused, nothing changed: git cannot make a repository there: {clean(r.err)[:400]}")
    failed = "" if known else R.run_all(root, [("remote", "add", DISK, str(folder))])
    if failed:
        raise Stop(failed)
    remote, host = own_host(root)
    if not host and not names_a_host(root):
        write_line(root, str(folder))
    kept = privacy_state(root)
    sent, r = upload(root, DISK)
    if r.code != 0:
        refused_push(root, folder, (remote, host), kept, clean(r.err))
    held = read_back(root, DISK, sent)
    branch = R.branch_of(root)
    if not host:
        keys = (f"branch.{branch}.remote", f"branch.{branch}.pushRemote", "remote.pushDefault")
        commands = [("config", "--replace-all", key, DISK) for key in keys]
        commands.append(("config", "--replace-all", f"branch.{branch}.merge", f"refs/heads/{branch}"))
        failed = R.run_all(root, commands)
    print(f"disk: {held}")
    own_git_folders(root)
    if failed:
        raise Stop(f"the copy on the disk is good, but a plain git push does not go there: {failed}")
    if host:
        print(
            f"A plain git push still goes to {R.shown(host)} alone. To renew the copy on the disk, plug it in and say: "
            f"update my disk backup. The command: {R.git_line(root, system, f'push {DISK} {branch}')}"
        )
    else:
        print(f"Your backup is the folder {folder}. A plain git push goes there while the disk is plugged in.")
        question(root)
    return 0


def privacy_state(root: Path) -> dict[Path, bytes | None]:
    """The privacy step's own files, to put back what a refused push writes."""
    common = privacy_local.git_folders(root)[1]
    files = (common / "info" / "exclude", common / privacy_local.STORE / "state.json")
    return {f: f.read_bytes() if f.is_file() else None for f in files}


def put_back(kept: dict[Path, bytes | None]) -> None:
    """Undo what was written to the privacy step's files since."""
    for file, data in kept.items():
        if data is None:
            file.unlink(missing_ok=True)
        elif file.read_bytes() != data:
            privacy_local.write_file(file, data)


def refused_push(root: Path, folder: Path, where: tuple[str, str], kept: dict, said: str) -> None:
    """A push to the disk that failed. When only text that the host already holds is in the way, `clean-unpushed` has
    nothing to do, so this names what is left instead. Always raises Stop."""
    remote, host = where
    held = "clean-unpushed" in said
    if not held or not host or host_would_refuse(root, remote, host):
        raise Stop(
            f"open: the upload to {folder} failed, and there is no copy there yet:\n{said[-1500:]}\nThen run this again"
        )
    put_back(kept)
    R.git(root, "remote", "remove", DISK)
    names = sorted(set(re.findall(r"^\s*commit [0-9a-f]+ holds (.+)$", said, re.M)))
    names = names or sorted(set(re.findall(r"^\s*the message of commit [0-9a-f]+ names (.+)$", said, re.M)))
    raise Stop(
        f"refused: no copy was made on the disk, and no note was written to it. {', '.join(names)}: this stays on this "
        f"machine now, but {R.shown(host)} already holds an older text of it, from before the mark, and a copy on a "
        "disk takes the whole history. Your backup on the host stays as it is. The empty repository in "
        f"{folder} can be deleted"
    )


def host_would_refuse(root: Path, remote: str, host: str) -> bool:
    """True when a push to the host is refused too: then the text is not up there, and the privacy step's own advice
    has something to do. The step's files are left as they are."""
    kept = privacy_state(root)
    branch = R.branch_of(root)
    line = f"refs/heads/{branch} {R.out(root, 'rev-parse', 'HEAD')} refs/heads/{branch} {'0' * 40}\n"
    step = [sys.executable, str(Path(privacy_local.__file__)), "push-check", remote, host]
    r = subprocess.run(step, cwd=root, env=R.clean_env(), input=line.encode(), capture_output=True, check=False)
    put_back(kept)
    return r.returncode != 0


def own_git_folders(root: Path) -> None:
    """Name the folders that no backup of the vault holds, since they have a git of their own."""
    import project_repo  # it needs the runtime, which the other actions do not  # noqa: PLC0415

    marked = project_repo.projects(root)
    found = sorted([*marked, *(line.split("\t")[1] for line in project_repo.unmarked_repos(root, set(marked)))])
    if found:
        more = f" and {len(found) - NAMED} more" if len(found) > NAMED else ""
        print(
            f"Not in this copy, because each has a git of its own and needs a backup of its own: "
            f"{', '.join(found[:NAMED])}{more}"
        )


# ---- a repository made by hand ---------------------------------------------------------------------------------------


def refused(root: Path, system: str, address: str) -> bool:
    """True when `backup_remote` will refuse the address, so that no later act follows its refusal."""
    if R.refusal(root, system, address):
        return True
    origin = R.remotes(root).get("origin", [])
    heads = R.remote_heads(root, origin[0] if R.same(origin, address) else address)
    return bool(heads) and not all(R.has_object(root, sha) for sha in heads.values())


def by_hand(root: Path, system: str, address: str) -> int:
    """`--backup-remote`: acts 1 and 2, then the two commands that finish the backup."""
    if not R.refusal(root, system, address):
        admit(address)
    if refused(root, system, address):
        return R.backup_remote(root, system, address)  # it says why, and changes nothing
    status = R.backup_remote(root, system, address)
    origin = R.remotes(root).get("origin", [])
    if not R.same(origin, address):
        return status
    write_line(root, origin[0])
    heads, head = R.remote_heads(root, origin[0]), R.out(root, "rev-parse", "HEAD")
    there = (heads or {}).get(R.branch_of(root))
    if there == head:
        print("The backup holds your last save. To read it back:")
        print(own_line(root, system, "--backup-check"))
        return status
    lacks = "Your last save is not in the backup" if there else "Nothing is backed up"
    if heads is None:
        print("The backup did not answer, so it is not known what it holds. Once it answers, two commands finish it:")
    else:
        print(f"{lacks} yet. Two commands finish the backup:")
    print(R.git_line(root, system, f"push origin {R.branch_of(root)}"))
    print(own_line(root, system, "--backup-check"))
    return status


# ---- the command line ------------------------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(
        prog=COMMAND, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    one = ap.add_mutually_exclusive_group(required=True)
    one.add_argument("--backup-github", nargs="?", const="", metavar="NAME")
    one.add_argument("--backup-disk", metavar="FOLDER")
    one.add_argument("--backup-check", action="store_true")
    one.add_argument("--backup-visibility", nargs="?", const="", metavar="ADDRESS")
    one.add_argument("--backup-remote", metavar="ADDRESS")
    ap.add_argument("--yes", action="store_true", help="with --backup-github: the owner said yes to what it printed")
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run one action on the vault this file sits in."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    # the vault it was started in: where the file itself is a link, never the vault that the link leads to
    root, system = Path(os.path.abspath(__file__)).parent.resolve().parents[1], R.current_system()
    try:
        if args.backup_visibility is not None:
            return visibility(root, args.backup_visibility)
        if args.backup_check:
            return check_all(root)
        if args.backup_disk is not None:
            return disk(root, system, args.backup_disk)
        if args.backup_remote is not None:
            return by_hand(root, system, args.backup_remote)
        return github(root, system, args.backup_github, args.yes)
    except Stop as e:
        print(f"backup: {e}")  # no full stop added: the last words may be a command that is copied whole
        return 1


if __name__ == "__main__":
    sys.exit(main())
