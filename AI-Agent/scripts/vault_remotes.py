# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""vault_remotes.py: git in this vault, and where its pushes go: what setup and the backup share.

It imports no other script and names none. Standard library only: setup needs it before .venv exists.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT = 120
NO_PUSH = "no-push-to-the-public-stratum-repository"  # a push address that names no repository
# what would point git at another repository than the folder it runs in
REPOSITORY_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR")
PUBLIC = re.compile(
    r"^(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::\d+)?/|(?:[^/@:]*@)?github\.com:)"
    r"/*saud-zaid/stratum(?:\.git)?/*$",
    re.IGNORECASE,
)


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


def same(addresses: list[str], address: str) -> bool:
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
    if not origin or same(origin, address):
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
    if same(remotes(root).get("origin", []), address):
        source = "origin"
    elif without_secret(address) == address:
        source = quote(address, system)
    else:
        source = "<your address, with its token>"
    return git_line(root, system, f"pull --no-rebase --no-edit {source} {quote(branch, system)}")


def ahead(root: Path, system: str, address: str, heads: dict[str, str]) -> str:
    """Why a backup with commits this vault lacks is refused. Only one that shares nothing may be emptied."""
    origin = same(remotes(root).get("origin", []), address)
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


def run_all(root: Path, commands: list[tuple[str, ...]]) -> str:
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
    if remote_is_public(root, "origin") and not same(remotes(root)["origin"], address):
        commands.append(("remote", "rename", "origin", "upstream"))
    failed = run_all(root, commands)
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
    failed = run_all(root, commands)
    return changed + len(commands), failed


def wrong_target(root: Path, address: str) -> str:
    """Where a plain push goes when that is not the member's repository alone, else ""."""
    name = push_remote(root, branch_of(root))
    if name != "origin" or not same(remotes(root).get("origin", []), address):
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
    return 1 if shallow else 0


def backup_remote(root: Path, system: str, address: str) -> int:
    """Point the plain push at the member's own repository: 0 done, 1 open or refused."""
    reason = refusal(root, system, address)
    origin = remotes(root).get("origin", [])
    if not reason and same(origin, address):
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
