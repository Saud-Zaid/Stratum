#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests of vault_backup.py, the backup of a vault on GitHub or on a disk (SHW-T27).

Nothing here reaches a network or the real gh. GitHub is played by a folder of bare repositories (the hub), a web
server on this machine that answers the question without a login, and a `gh` made here that writes down each call. A
`git` made here sends the addresses of github.com to these two. The names C02 to C14 are the plan's conditions."""

from __future__ import annotations

import base64
import contextlib
import http.server
import importlib.util
import io
import json
import os
import shlex
import shutil
import sys
import threading
import time
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
os.environ.pop("OBSIDIAN_GIT", None)  # Obsidian sets it for its own saves, and the hook is milder then

import privacy_local
import state
import vault_backup as B


def suite(name: str) -> ModuleType:
    """Another suite as a module, without its run."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


T = suite("vault_doctor-tests")  # its sandbox, and scrub_git_env() with it
ok, put = T.ok, T.put

MORE_TOOLS = ("sed", "tr", "head", "tail", "awk", "wc", "grep", "env", "basename")
TOKEN = "ghp_" + "madeUpForThisSuite0001"
LOCAL = "---\nprivacy: local\n---\n\n# Secret\n\nA line of my own that nobody else reads.\n"
PLAIN = LOCAL.replace("privacy: local", "type: note")
FAKE_GIT = """#!{sh}
# the hub in place of github.com; the look, known by its «--», asks the web server
hub="url.{hub}/.insteadOf"
web="url.{web}/.insteadOf"
case " $* " in
*" ls-remote -- "*) exec {git} -c "$web=https://github.com/" "$@" ;;
*" push "* | *" clone "* | *" fetch "* | *" pull "* | *" ls-remote "*)
  exec {git} -c "$hub=https://github.com/" -c "$hub=git@github.com:" "$@" ;;
esac
exec {git} "$@"
"""
FAKE_GH = """import json, os, subprocess, sys, time
from pathlib import Path

box = Path({box!r})
args = sys.argv[1:]
state = json.loads((box / "gh.json").read_text(encoding="utf-8"))
with open(box / "gh.log", "a") as f:
    f.write(json.dumps([os.environ.get("GH_HOST"), args]) + "\\n")
print({token!r}, file=sys.stderr)
if state.get("hangs"):
    time.sleep(60)
if args[:2] == ["auth", "status"]:
    if state.get("old") and "--json" in args:
        sys.exit("unknown flag: --json")
    if not state.get("login"):
        if "--json" in args:
            print(json.dumps({{"hosts": {{}}}}))
            sys.exit(0)
        sys.exit("You are not logged into any GitHub hosts.")
    if state.get("old"):
        print("github.com\\n  - Logged in to github.com account me (keyring)\\n  - Active account: true\\n"
              "  - Git operations protocol: https\\n  - Token: " + {token!r} + "\\n"
              "  - Token scopes: 'repo', 'workflow'")
        sys.exit(0)
    one = {{"state": "success", "active": True, "host": "github.com", "login": "me", "scopes": state["scopes"],
           "gitProtocol": state.get("protocol", "https")}}
    print(json.dumps({{"hosts": {{"github.com": [one]}}}}))
    sys.exit(0)
if not state.get("login"):
    sys.exit("To get started with GitHub CLI, please run:  gh auth login")
name = args[2].removeprefix("github.com/")
folder = box / "hub" / (name + ".git")
if args[:2] == ["repo", "create"]:
    if state.get("create_fails") or folder.exists():
        sys.exit("GraphQL: Name already exists on this account (createRepository) " + {token!r})
    subprocess.run([{git!r}, "init", "-q", "--bare", "-b", "main", str(folder)], check=True)
    state["seen"][name] = state.get("makes", "PRIVATE")
    (box / "gh.json").write_text(json.dumps(state))
    print("https://github.com/" + name)
    sys.exit(0)
if args[:2] == ["repo", "view"]:
    if name not in state["seen"]:
        sys.exit("GraphQL: Could not resolve to a Repository with the name '" + name + "'. (repository)")
    refs = subprocess.run([{git!r}, "--git-dir", str(folder), "for-each-ref"], capture_output=True, text=True).stdout
    full = {{"visibility": state["seen"][name], "isEmpty": not refs, "nameWithOwner": name}}
    print(json.dumps({{k: full[k] for k in args[args.index("--json") + 1].split(",")}}))
    sys.exit(0)
sys.exit("a call that this suite does not know: " + " ".join(args))
"""


class Web(http.server.BaseHTTPRequestHandler):
    """github.com for a stranger: a public repository answers, any other wants a login, `hang` says nothing."""

    def do_GET(self) -> None:  # noqa: N802
        hub, rules, seen = self.server.world
        path = self.path.partition("?")[0].lstrip("/")
        name = "/".join(path.split("/")[:2]).removesuffix(".git")
        seen.append((path, self.headers.get("Authorization"), self.headers.get("X-Login")))
        rule = rules.get(name, "private")
        if rule == "hang":
            time.sleep(12)
        good = "Basic " + base64.b64encode(b"me:secret").decode()
        if rule != "public" and self.headers.get("Authorization") != good and not self.headers.get("X-Login"):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        repository = hub / f"{name}.git"
        T.subprocess.run([shutil.which("git"), "--git-dir", str(repository), "update-server-info"], check=False)
        file = repository / "/".join(path.split("/")[2:])
        data = file.read_bytes() if file.is_file() else b""
        self.send_response(200 if file.is_file() else 404)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: object) -> None:
        """Say nothing."""


class Quiet(http.server.ThreadingHTTPServer):
    """A client that was stopped in the middle is no error of the suite."""

    daemon_threads = True

    def handle_error(self, *_args: object) -> None:
        """Say nothing."""


class Box(T.Box):
    """The doctor's sandbox, with the real push hook, a hub, a web server and a gh."""

    def __init__(self, with_gh: bool = True, **state: object) -> None:
        super().__init__()
        for tool in MORE_TOOLS:
            if shutil.which(tool):
                (self.bin / tool).symlink_to(shutil.which(tool))
        self.hub, self.rules, self.asked = self.dir / "hub", {}, []
        self.hub.mkdir()
        self.server = Quiet(("127.0.0.1", 0), Web)
        self.server.world = (self.hub, self.rules, self.asked)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.web = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.real_git = shutil.which("git")
        (self.bin / "git").unlink()
        words = {"sh": shutil.which("sh"), "hub": self.hub.as_uri(), "web": self.web, "git": shlex.quote(self.real_git)}
        put(self.bin / "git", FAKE_GIT.format(**words), 0o755)
        self.gh_state = {"login": True, "scopes": "repo, workflow", "seen": {}} | state
        self.tell_gh()
        if with_gh:
            script = put(self.dir / "lib/gh.py", FAKE_GH.format(box=str(self.dir), token=TOKEN, git=self.real_git))
            run = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n'
            put(self.bin / "gh", run, 0o755)
            self.git(self.dir, "config", "--global", "credential.https://github.com.helper", "!gh auth git-credential")

    def tell_gh(self, **state: object) -> None:
        """Change what the made-up gh knows."""
        file = self.dir / "gh.json"
        if file.exists():
            self.gh_state = json.loads(file.read_text(encoding="utf-8"))
        self.gh_state |= state
        put(file, json.dumps(self.gh_state))

    def gh_calls(self) -> list:
        """[GH_HOST, arguments] of each call."""
        log = self.dir / "gh.log"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def files(self) -> dict[str, str]:
        """The doctor's fixture with T24's values, the real push hook and what this script reads."""
        out = super().files()
        out["AI-Agent/owner.md"] = "".join(
            line + "\n"
            for line in (
                "# Owner",
                "",
                "- name (what should I call you?): Sam",
                "- push without asking (yes or no; no backup remote: never ask about it): no",
                "- backup remote (the private repository your vault pushes to, or none): none",
                "- team mode (a team shares this vault, yes or no): no",
            )
        )
        out["AI-Agent/vault-python"] = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n'
        for name in ("pre-push", privacy_local.LIBRARY):
            out[f".githooks/{name}"] = HOOK[name]
        for name in ("vault_backup.py", "project_repo.py", "_vaultlib.py"):
            out[f"AI-Agent/scripts/{name}"] = (HERE / name).read_text(encoding="utf-8")
        out[".github/workflows/ci.yml"] = "on: push\n"
        out["00-Inbox/one.md"] = "# One\n"
        out["01-Projects/two.md"] = "# Two\n"
        return out

    def ask(self, vault: Path, *args: str, **env: str) -> tuple[int, str]:
        """(exit code, all that was printed) of an action, through the doctor."""
        r = self.doctor(vault, *args, **env)
        SAID.append(r.stdout + r.stderr)
        return r.returncode, r.stdout + r.stderr

    def note(self, vault: Path, rel: str, text: str) -> None:
        """Save one note as a member would."""
        put(vault / rel, text)
        self.git(vault, "add", "--", rel)
        self.git(vault, "commit", "-q", "-m", "a note")

    def repository(self, name: str, visibility: str = "PRIVATE") -> Path:
        """A bare repository on the hub."""
        folder = self.hub / f"{name}.git"
        self.git(self.dir, "init", "-q", "--bare", "-b", "main", str(folder))
        self.tell_gh(seen={**self.gh_state["seen"], name: visibility})
        return folder

    def as_was(self, vault: Path) -> tuple:
        """Everything that an action could change in the vault."""
        rows = {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*") if keep(p, vault)}
        return rows, self.git(vault, "config", "--list"), self.git(vault, "for-each-ref")


def keep(p: Path, vault: Path) -> bool:
    """Files that say something: no caches of git or Python."""
    parts = p.relative_to(vault).parts
    return p.is_file() and "__pycache__" not in parts and parts[:2] != (".git", "objects") and parts[-1] != "index"


FOUND = {n: privacy_local.release_hook(ROOT, n) for n in ("pre-push", privacy_local.LIBRARY)}
PRESENT = all(found.file for found in FOUND.values())
HOOK = {n: found.file.read_text(encoding="utf-8") if PRESENT else "" for n, found in FOUND.items()}
IN_TIME = 10  # the look takes 5 seconds and a slow machine starts Python in some more; the host hangs for 12
SAID: list[str] = []  # all that the tool printed, for the search for a token


def owner(text: str) -> dict[str, str]:
    """{key: value} of an owner.md."""
    rows = (line[2:].split(":", 1) for line in text.splitlines() if line.startswith("- "))
    return {key.split(" (")[0]: value.strip() for key, value in rows}


def tip(box: Box, folder: Path) -> str:
    """The commit of a bare repository's main."""
    return box.git(folder, "rev-parse", "--verify", "-q", "main")


# ---- 2: looking only -------------------------------------------------------------------------------------------------


def looks(name: str, box: Box, vault: Path, wanted: list[str], refused: bool = True) -> str:
    """The run without --yes says the words and changes nothing, and never creates."""
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-github")
    created = [c for _h, c in box.gh_calls() if "create" in c]
    ok(f"C02-{name}-says", rc == 0 and all(w in said for w in wanted), said)
    ok(f"C02-{name}-changes-nothing", box.as_was(vault) == before and not created, said)
    if refused:
        rc, again = box.ask(vault, "--backup-github", "--yes")
        created = [c for _h, c in box.gh_calls() if "create" in c]
        ok(f"C02-{name}-yes-is-refused", rc == 1 and box.as_was(vault) == before and not created, again)
    return said


def c02_ready() -> None:
    box = Box()
    vault = box.healthy("my notes")
    put(vault / "00-Inbox/secret.md", LOCAL)
    box.git(vault, "add", "-A")
    r = box.run([sys.executable, vault / "AI-Agent/scripts/privacy_local.py", "set", "00-Inbox/secret.md"], vault)
    n = len(box.git(vault, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    words = ["PRIVATE", "`me/my-vault`", f"uploads {n} files", "00-Inbox/secret.md", "--backup-github my-vault --yes"]
    looks("ready", box, vault, words, refused=False)
    ok("C02-the-note-was-marked", r.returncode == 0, r.stdout + r.stderr)
    arabic = box.healthy(bytes.fromhex("d8aed8b2d986d8aad98a").decode())  # the release holds no Arabic letter
    ok("C02-an-arabic-folder-gets-an-english-name", "me/my-vault" in box.ask(arabic, "--backup-github")[1])
    plain = box.healthy("notes")
    ok("C02-a-good-folder-name-is-kept", "`me/notes`" in box.ask(plain, "--backup-github")[1])
    ok("C02-a-bad-name-is-refused", box.ask(plain, "--backup-github", "my notes")[0] == 1)


def c02_rights() -> None:
    box = Box(scopes="repo, gist")
    vault = box.healthy()
    looks("no-workflow-right", box, vault, ["gh auth refresh --hostname github.com --scopes workflow"])
    box.tell_gh(scopes="")
    said = looks("unknown-rights", box, vault, ["GitHub may refuse the first upload", "--yes"], refused=False)
    ok("C02-unknown-rights-name-no-refresh", "auth refresh" not in said, said)
    box.tell_gh(old=True)
    looks("an-older-gh", box, vault, ["`me/vault`"], refused=False)


def c02_no_login() -> None:
    box = Box(login=False)
    vault = box.healthy()
    looks(
        "no-login",
        box,
        vault,
        ["gh auth login --web --git-protocol https", "answer yes when it asks", "--backup-remote"],
    )
    box = Box(with_gh=False)
    vault = box.healthy()
    looks("no-gh", box, vault, ["https://github.com/new?name=vault&visibility=private", "--backup-remote <address>"])


def c02_there_already() -> None:
    box = Box()
    vault = box.healthy()
    box.repository("me/other")
    box.git(vault, "remote", "add", "origin", "https://github.com/me/other.git")
    box.git(vault, "push", "-q", "-u", "origin", "main")
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    looks("a-host-already", box, vault, ["origin (https://github.com/me/other.git)", "1 saves wait", "it is private"])
    box.rules["me/other"] = "public"
    said = box.ask(vault, "--backup-github")[1]
    ok("C05-a-public-backup-is-named", "EVERYBODY can read it" in said, said)


# ---- 3 and 4: with --yes ---------------------------------------------------------------------------------------------


def c03() -> None:
    box = Box()
    vault = box.healthy()
    before = owner((vault / B.OWNER).read_text(encoding="utf-8"))
    rc, said = box.ask(vault, "--backup-github", "--yes")
    calls = [c for _h, c in box.gh_calls() if "create" in c]
    hub = box.hub / "me/vault.git"
    ok("C03-ends-well", rc == 0, said)
    ok("C03-one-call-to-create", calls == [["repo", "create", "me/vault", "--private"]], calls)
    ok("C03-the-last-save-is-there", tip(box, hub) == box.git(vault, "rev-parse", "HEAD"), said)
    ok("C03-checked", "checked: the backup holds 2 notes, as of 2" in said, said)
    after, there = owner((vault / B.OWNER).read_text(encoding="utf-8")), owner(box.git(hub, "show", f"main:{B.OWNER}"))
    address = "https://github.com/me/vault.git"
    ok("C03-the-line-and-git-agree", after["backup remote"] == address == box.git(vault, "remote", "get-url", "origin"))
    ok("C03-the-backup-says-it-too", there == after, there)
    ok("C03-no-other-value", {**after, "backup remote": "none"} == before, after)
    ok("C03-the-last-line-asks", "Shall I send each change there by myself" in said.splitlines()[-1], said)
    ok("C03-saved-through-the-hook", (vault / ".git/hook-ran").is_file())
    ok("C03-one-commit-of-one-file", box.git(vault, "show", "--format=", "--name-only", "HEAD") == B.OWNER)
    ok("C03-gh-is-asked-on-github", {h for h, _c in box.gh_calls()} == {"github.com"}, box.gh_calls())
    box.git(vault, "commit", "-q", "--allow-empty", "-m", "later")
    box.git(vault, "push", "-q")
    ok("C03-a-plain-push-goes-there", tip(box, hub) == box.git(vault, "rev-parse", "HEAD"))
    ok("C03-no-alert-while-all-is-there", state.not_backed_up_alert(vault, now=time.time() + 7200) == [])
    box.note(vault, "00-Inbox/late.md", "# Late\n")
    row = state.not_backed_up_alert(vault, now=time.time() + 7200)
    ok("C03-a-save-that-waits-has-its-alert", len(row) == 1 and "1 commit is not in the backup" in row[0], row)


def c03_a_save_in_the_middle() -> None:
    """The upload's own hook makes a save after the commit to send was chosen."""
    box = Box()
    vault = box.healthy()
    hook = vault / ".githooks/pre-push"
    late = "git commit -q --allow-empty --only -m late </dev/null || exit 1\nexit 0\n"
    hook.write_text(hook.read_text(encoding="utf-8").replace("exit 0\n", late), encoding="utf-8")
    first = box.git(vault, "rev-parse", "HEAD")
    rc, said = box.ask(vault, "--backup-github", "--yes")
    subject = box.git(vault, "log", "-1", "--format=%s")
    ok("C03-a-save-in-the-middle", rc == 0 and "checked:" in said and subject == "late", (first, subject, said))


def c04_not_private(kind: str) -> None:
    box = Box(makes=kind)
    vault = box.healthy()
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-github", "--yes")
    named = rc == 1 and "me/vault" in said and "Nothing was uploaded to it" in said
    ok(f"C04-{kind}-is-named", named, said)
    ok(f"C04-{kind}-nothing-changed", box.as_was(vault) == before and (box.hub / "me/vault.git").is_dir())


def c04_half_way() -> None:
    box = Box()
    vault = box.healthy()
    bad = put(box.hub / "me/vault.git", "")  # the folder cannot be made: gh fails
    rc, said = box.ask(vault, "--backup-github", "--yes")
    ok("C04-create-fails", rc == 1 and "nothing in the vault changed" in said, said)
    bad.unlink()
    put(vault / ".githooks/pre-push", "#!/bin/sh\necho no login >&2\nexit 1\n", 0o755)
    rc, said = box.ask(vault, "--backup-github", "--yes")
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C04-the-upload-fails", rc == 1 and "me/vault exists" in said and "gh auth setup-git" in said, said)
    ok("C04-the-line-stands", line == "https://github.com/me/vault.git" and "--backup-github vault --yes" in said, said)
    again = said.splitlines()[-1].partition("Then: ")[2]
    put(vault / ".githooks/pre-push", HOOK["pre-push"], 0o755)
    said = box.ask(vault, "--backup-github")[1]
    ok("C04-the-look-offers-the-same-one", "uses the empty PRIVATE repository `me/vault`" in said, said)
    r = box.run(["sh", "-c", again], box.dir)
    calls = [c for _h, c in box.gh_calls() if "create" in c]
    good = r.returncode == 0 and "checked:" in r.stdout and len(calls) == 2
    ok("C04-the-printed-line-finishes-it-as-it-stands", good, (again, calls, r))


def c04_refused() -> None:
    box = Box()
    vault = box.healthy()
    hub = box.repository("me/vault")
    box.git(vault, "push", "-q", str(hub), "main")
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-github", "--yes")
    ok("C04-a-name-that-is-taken", rc == 1 and box.as_was(vault) == before and "Give another name" in said, said)
    empty = box.unpack("empty")
    box.git(empty, "init", "-q", "-b", "main")
    rc, said = box.ask(empty, "--backup-github", "--yes")
    ok("C04-no-commit-yet", rc == 1 and "no commit yet" in said, said)
    team = box.healthy("team")
    text = (team / B.OWNER).read_text(encoding="utf-8").replace("yes or no): no\n", "yes or no): yes\n")
    put(team / B.OWNER, text)
    before = box.as_was(team)
    for action in (["--backup-github"], ["--backup-github", "--yes"], ["--backup-disk", str(box.dir / "usb")]):
        rc, said = box.ask(team, *action)
        ok(
            f"C04-a-team-{action[-1][2:9]}",
            rc == 1 and "belongs to a team" in said and box.as_was(team) == before,
            said,
        )


# ---- 5 and 12: the look ----------------------------------------------------------------------------------------------


def c05_by_hand() -> None:
    box = Box()
    vault = box.healthy()
    box.repository("me/open", "PUBLIC")
    box.rules["me/open"] = "public"
    before = box.as_was(vault)
    for form in ("https://github.com/me/open.git", "git@github.com:me/open.git", "ssh://git@github.com/me/open"):
        rc, said = box.ask(vault, "--backup-remote", form)
        ok(f"C05-refused-{form[:6]}", rc == 1 and "public" in said and box.as_was(vault) == before, said)
    hub = box.repository("me/mine")
    rc, said = box.ask(vault, "--backup-remote", "https://github.com/me/mine.git")
    lines = said.splitlines()
    ok("C05-taken", rc == 0 and lines[-3].startswith("Nothing is backed up yet"), said)
    ok("C12-act-1-with-private-has-no-sentence", "could not be read without a login" not in said, said)
    ok("C05-nothing-went-up", not box.git(hub, "for-each-ref"))
    done = [box.run(["sh", "-c", line], box.dir) for line in lines[-2:]]
    last = done[-1].stdout
    ok(
        "C05-the-two-lines-finish-it",
        all(r.returncode == 0 for r in done) and "origin (private): checked:" in last,
        done,
    )
    other = box.healthy("other")
    rc, said = box.ask(other, "--backup-remote", "https://github.com/me/unknown.git")
    ok("C05-no-answer-is-said", "could not be read without a login" in said, said)
    folder = box.dir / "a folder.git"
    box.git(box.dir, "init", "-q", "--bare", "-b", "main", str(folder))
    third = box.healthy("third")
    asked = len(box.asked)
    rc, said = box.ask(third, "--backup-remote", str(folder))
    ok("C05-a-folder-is-not-asked", rc == 0 and len(box.asked) == asked and "without a login" not in said, said)


def c05_refused_and_nothing_more() -> None:
    """After a refusal no later act runs, also where `origin` is the address that was given."""
    box = Box()
    vault = box.healthy()
    public = "https://github.com/Saud-Zaid/Stratum.git"
    box.git(vault, "remote", "add", "origin", public)
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-remote", public)
    ok("C05-the-public-address-again", rc == 1 and box.as_was(vault) == before and "push origin" not in said, said)
    box = Box()
    vault = box.healthy()
    hub, address = box.repository("me/mine"), "https://github.com/me/mine.git"
    said = box.ask(vault, "--backup-remote", address)[1]
    box.run(["sh", "-c", said.splitlines()[-2]], box.dir)
    rc, said = box.ask(vault, "--backup-remote", address)
    good = rc == 0 and "The backup holds your last save" in said and "Nothing is backed up" not in said
    ok("C05-a-second-run-after-the-backup", good and "push origin" not in said, said)
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    rc, said = box.ask(vault, "--backup-remote", address)
    ok("C05-a-second-run-with-a-save-that-waits", rc == 0 and "Your last save is not in the backup yet" in said, said)
    other = box.dir / "other"
    box.git(box.dir, "clone", "-q", str(hub), str(other))
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    box.git(other, *who, "commit", "-q", "--allow-empty", "-m", "from elsewhere")
    box.git(other, "push", "-q", "origin", "main")
    text = (vault / B.OWNER).read_text(encoding="utf-8").replace(address, "none")
    box.note(vault, B.OWNER, text)
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-remote", address)
    held = box.as_was(vault) == before and "finish the backup" not in said
    ok("C05-a-backup-with-newer-commits", rc == 1 and "newer commits" in said and held, said)


def f3_no_answer() -> None:
    """A finished backup that does not answer is not called missing."""
    box = Box()
    vault = box.healthy()
    hub, address = box.repository("me/mine"), "https://github.com/me/mine.git"
    said = box.ask(vault, "--backup-remote", address)[1]
    box.run(["sh", "-c", said.splitlines()[-2]], box.dir)
    away = hub.rename(hub.with_name("away.git"))
    rc, said = box.ask(vault, "--backup-remote", address)
    good = rc == 1 and "it is not known what it holds" in said and "Nothing is backed up" not in said
    ok("F3-no-answer-is-no-verdict", good and "not in the backup yet" not in said, said)
    away.rename(hub)
    done = [box.run(["sh", "-c", line], box.dir) for line in said.splitlines()[-2:]]
    ok("F3-its-two-lines-run", all(r.returncode == 0 for r in done) and "checked:" in done[-1].stdout, done)


def w_token_in_the_address() -> None:
    box = Box()
    vault = box.healthy()
    box.repository("me/mine")
    box.git(box.dir, "config", "--global", f"url.{box.hub.as_uri()}/.insteadOf", f"https://me:{TOKEN}@github.com/")
    box.ask(vault, "--backup-remote", f"https://me:{TOKEN}@github.com/me/mine.git")
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C08-no-token-in-owner-md", line == "https://github.com/me/mine.git", line)


def w_public_and_empty() -> None:
    box = Box()
    vault = box.healthy()
    box.repository("me/vault", "PUBLIC")
    looks("an-empty-public-one", box, vault, ["is not private and empty", "Give another name"])


def w_a_part_of_the_history() -> None:
    box = Box()
    vault = box.healthy()
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    put(vault / ".git/shallow", box.git(vault, "rev-parse", "HEAD") + "\n")
    looks("a-part-of-the-history", box, vault, ["only a part of its history", "fetch --unshallow"])
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-disk", str(box.dir / "usb"))
    good = rc == 1 and "fetch --unshallow" in said and "Then run this again" not in said
    ok("C06-a-part-of-the-history", good and box.as_was(vault) == before and not (box.dir / "usb").exists(), said)


def w_a_refused_save() -> None:
    """The hook refuses the line in owner.md: the file is as before, and the reason is not cut off."""
    box = Box()
    vault = box.healthy()
    text = "#!/bin/sh\necho THE REASON\nfor n in 1 2 3 4 5 6 7 8 9; do echo warning $n; done\nexit 1\n"
    put(vault / ".githooks/pre-commit", text, 0o755)
    before = (vault / B.OWNER).read_bytes()
    rc, said = box.ask(vault, "--backup-disk", str(box.dir / "usb"))
    same = (vault / B.OWNER).read_bytes() == before and not box.git(vault, "status", "--porcelain", "--", B.OWNER)
    ok("C04-owner-md-is-put-back", rc == 1 and same and "Nothing was uploaded" in said, said)
    ok("C04-the-reason-is-shown", "THE REASON" in said, said)


def w_a_later_save_is_not_sent() -> None:
    """A save between the choice of the commit and the upload: the commit that was chosen goes up."""
    box = Box()
    vault = box.healthy()
    text = (box.bin / "git").read_text(encoding="utf-8")
    real = shlex.quote(box.real_git)
    late = f'case " $* " in *" push "*) {real} commit -q --allow-empty -m late </dev/null ;; esac\n'
    put(box.bin / "git", text.replace("hub=", late + "hub=", 1), 0o755)
    rc, said = box.ask(vault, "--backup-github", "--yes")
    subject = box.git(vault, "log", "-1", "--format=%s")
    ok("C03-a-later-save-is-not-sent", rc == 0 and "checked:" in said and subject == "late", (subject, said))


def c02_another_host() -> None:
    """A backup on a host that is not GitHub is seen with no gh, and with a gh that has no login."""
    for name, box in (("no-gh", Box(with_gh=False)), ("no-login", Box(login=False))):
        vault = box.healthy()
        box.git(vault, "remote", "add", "origin", "http://127.0.0.1:9/me/notes.git")
        rc, said = box.ask(vault, "--backup-github")
        ok(f"C02-another-host-{name}", rc == 0 and "is there already" in said and "github.com/new" not in said, said)


def c05_setup() -> None:
    """The way of setup.sh goes through the same acts."""
    box = Box()
    vault = box.healthy()
    box.repository("me/open", "PUBLIC")
    box.rules["me/open"] = "public"
    rc, said = box.ask(vault, "--finish", "--backup-remote", "https://github.com/me/open.git")
    ok("C05-setup-refuses-a-public-one", rc == 1 and "public" in said and not box.git(vault, "remote"), said)


def through_the_doctor() -> None:
    """The doctor passes on the exit code and both outputs, and adds nothing; it never turns a failure into success."""
    box = Box()
    vault = box.healthy()
    script = vault / "AI-Agent/scripts/vault_backup.py"
    for action in (["--backup-check"], ["--backup-visibility"], ["--backup-disk", str(vault)], ["--backup-github"]):
        own = box.run([sys.executable, script, *action], vault, VAULT_BACKUP_COMMAND="vault_doctor.py")
        r = box.doctor(vault, *action)
        same = (r.returncode, r.stdout, r.stderr) == (own.returncode, own.stdout, own.stderr)
        ok(f"DOCTOR-passes-on-{action[0][9:]}", same and (r.stdout + r.stderr).strip(), (r, own))
    script.unlink()
    script.symlink_to(HERE / "vault_backup.py")  # a link into another vault: the action stays in this one
    r = box.doctor(vault, "--backup-visibility")
    ok("DOCTOR-a-linked-script-stays-in-its-vault", r.returncode == 2 and "no backup is set up" in r.stderr, r)
    script.unlink()
    ends = {"exit 1": "sys.exit(1)", "exit 2": "sys.exit(2)", "exit 3": "sys.exit(3)", "a crash": "raise ValueError"}
    for name, end in {**ends, "a signal": "os.kill(os.getpid(), 9)"}.items():
        put(script, f"import os, sys\nprint('its last line', flush=True)\n{end}\n")
        r = box.doctor(vault, "--backup-check")
        wanted = int(name[-1]) if name.startswith("exit") else 1
        ok(f"DOCTOR-{name}", r.returncode == wanted and r.stdout.splitlines()[-1:] == ["its last line"], r)
        r = box.doctor(vault, "--finish", "--backup-remote", "https://github.com/me/x")
        ok(f"DOCTOR-setup-{name}", r.returncode == wanted and r.stdout.splitlines()[-1:] == ["its last line"], r)
    script.unlink()
    for action in (["--backup-check"], ["--finish", "--backup-remote", "https://github.com/me/x"]):
        r = box.doctor(vault, *action)
        ok(f"DOCTOR-no-script-{action[0]}", r.returncode == 1 and "is missing" in r.stdout and not r.stderr, r)
    (vault / "AI-Agent/scripts/vault_remotes.py").unlink()
    r = box.doctor(vault, "--check")
    ok("DOCTOR-no-git-helpers", r.returncode == 1 and "vault_remotes.py" in r.stderr and "Traceback" not in r.stderr, r)


def c05_a_login_does_not_answer() -> None:
    """The member's settings would open a private repository for the question; it is asked without them."""
    box = Box()
    vault = box.healthy()
    hub = box.repository("me/mine")
    box.git(vault, "push", "-q", str(hub), "main")
    address = f"{box.web}/me/mine.git"
    ways = {
        "netrc": lambda: put(box.home / ".netrc", "machine 127.0.0.1 login me password secret\n", 0o600),
        "header": lambda: box.git(box.dir, "config", "--global", "http.extraHeader", "X-Login: yes"),
        "rewrite": lambda: box.git(box.dir, "config", "--global", f"url.{hub.as_uri()}.insteadOf", address),
    }
    for name, plant in ways.items():
        plant()
        r = box.run([box.real_git, "ls-remote", address], box.dir)
        said = box.ask(vault, "--backup-visibility", address)
        ok(f"C05-a-{name}-does-not-answer", r.returncode == 0 and said == (0, "unknown\n"), (r.stderr, said))
        (box.home / ".netrc").unlink(missing_ok=True)
        put(box.config, "")


def word(box: Box, vault: Path, address: str = "", **env: str) -> tuple[int, str, str, bool, float]:
    """(exit code, output, errors, was nothing changed, seconds) of the look."""
    before, start = box.as_was(vault), time.monotonic()
    r = box.doctor(vault, "--backup-visibility", *([address] if address else []), **env)
    SAID.append(r.stdout + r.stderr)
    return r.returncode, r.stdout, r.stderr, box.as_was(vault) == before, time.monotonic() - start


def c12_public() -> None:
    box = Box(with_gh=False)
    vault = box.healthy()
    box.repository("me/open", "PUBLIC")
    box.rules["me/open"] = "public"
    address = "https://github.com/me/open"
    ok("C12-public-with-no-login", word(box, vault, address)[:4] == (0, "public\n", "", True))
    ok("C12-public-with-a-token-there", word(box, vault, address, GH_TOKEN=TOKEN)[:4] == (0, "public\n", "", True))
    ok("C12-the-question-carries-no-login", {(a, x) for _p, a, x in box.asked} == {(None, None)}, box.asked)
    box = Box(hangs=True)
    vault = box.healthy()
    box.repository("me/open")  # gh would say PRIVATE
    box.rules["me/open"] = "public"
    got = word(box, vault, address)
    ok("C12-public-with-a-gh-that-hangs", got[:4] == (0, "public\n", "", True) and got[4] < IN_TIME, got)
    ok("C12-public-asks-no-gh", not box.gh_calls(), box.gh_calls())


def c12_login() -> None:
    box = Box()
    vault = box.healthy()
    for kind, wanted in (("PRIVATE", "private"), ("INTERNAL", "public")):
        box.repository(f"me/{kind.lower()}", kind)
        got = word(box, vault, f"git@github.com:me/{kind.lower()}.git", GH_HOST="git.example.org")
        ok(f"C12-{kind}-is-{wanted}", got[:4] == (0, f"{wanted}\n", "", True), got)
    ok("C12-gh-is-asked-on-github", {h for h, _c in box.gh_calls()} == {"github.com"}, box.gh_calls())
    got = word(box, vault, "https://github.com/me/not-mine")
    ok("C12-a-login-that-cannot-see-it", got[:2] == (0, "unknown\n"), got)
    box.tell_gh(login=False)
    got = word(box, vault, "https://github.com/me/private")
    ok("C12-no-login", got[:2] == (0, "unknown\n"), got)
    box.tell_gh(login=True)
    box.rules["me/private"] = "hang"
    got = word(box, vault, "https://github.com/me/private")
    ok("C12-a-host-that-hangs", got[:4] == (0, "unknown\n", "", True) and got[4] < IN_TIME, got)
    ok("C12-a-folder", word(box, vault, str(vault))[:2] == (0, "unknown\n"))


def c12_the_vaults_own() -> None:
    box = Box()
    vault = box.healthy()
    got = word(box, vault)
    ok("C12-no-backup", got[:4] == (2, "", "no backup is set up\n", True), got)
    box.repository("me/notes", "PUBLIC")
    box.rules["me/notes"] = "public"
    box.git(vault, "remote", "add", "origin", "https://github.com/me/notes.git")
    box.git(vault, "config", "remote.origin.pushurl", B.R.NO_PUSH)
    ok("C12-no-push-asks-the-fetch-address", word(box, vault)[:2] == (0, "public\n"))
    box.rules["me/notes"] = "private"
    box.tell_gh(seen={"me/notes": "PRIVATE"})
    ok("C12-and-sees-it-made-private", word(box, vault)[:2] == (0, "private\n"))


class Reply(io.BytesIO):
    """What the made-up opener gives back."""


def c12_token() -> None:
    """No gh, a token in the environment, and the host's answers played here: it replaces functions of the script."""
    sent: list = []
    answer = {"visibility": "private"}

    class Opener:
        def open(self, request: object, timeout: float) -> Reply:
            sent.append((request.full_url, request.get_header("Authorization"), timeout))
            return Reply(json.dumps(answer).encode())

    kept = (B.OPENER, B.without_login, shutil.which, dict(os.environ))
    try:
        B.OPENER, shutil.which = Opener(), lambda _name: None
        B.without_login = lambda _address, _until: ANSWER[0]
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            os.environ.pop(key, None)
        ANSWER[0] = "refused"
        ok("C12-no-token-no-word", B.look("https://github.com/me/x") == "unknown" and not sent)
        os.environ |= {"GITHUB_TOKEN": TOKEN, "GH_HOST": "git.example.org", "GITHUB_API_URL": "https://example.org"}
        ok("C12-a-token-proves-private", B.look("git@github.com:me/x.git") == "private", sent)
        ok(
            "C12-the-token-goes-to-github",
            sent[0][:2] == ("https://api.github.com/repos/me/x", f"Bearer {TOKEN}"),
            sent,
        )
        count = len(sent)
        ok("C12-another-host-gets-no-token", B.look("https://git.example.org/me/x") == "unknown" and len(sent) == count)
        for said, wanted in (("answered", "public"), ("silent", "unknown")):
            ANSWER[0] = said
            ok(f"C12-{said}-sends-no-token", B.look("https://github.com/me/x") == wanted and len(sent) == count, sent)
        ANSWER[0] = "refused"
        answer["visibility"] = "internal"
        ok("C12-internal-by-token", B.look("https://github.com/me/x") == "public")
        request = B.urllib.request.Request("https://api.github.com/repos/me/x")
        away = B.SameHost().redirect_request(request, None, 301, "moved", {}, "https://example.org/repos/me/x")
        ok("C12-no-token-to-another-host", away is None)
    finally:
        B.OPENER, B.without_login, shutil.which = kept[:3]
        os.environ.clear()
        os.environ.update(kept[3])


ANSWER = [""]


def c12_forms() -> None:
    rows = {
        "git@github.com:me/x.git": "https://github.com/me/x.git",
        "ssh://git@ssh.github.com:443/me/x": "https://github.com/me/x",
        "https://user:pw@host.org:8443/a/b.git": "https://host.org:8443/a/b.git",
        "host.org:a/b": "https://host.org/a/b",
    }
    ok("C12-forms", {a: B.web_form(a) for a in rows} == rows, {a: B.web_form(a) for a in rows})
    folders = ("/media/disk", "../disk", "C:\\disk", "D:/disk", "file:///media/disk", "disk")
    ok("C12-folders", all(map(B.is_folder, folders)) and not any(map(B.is_folder, rows)))


# ---- 6, 13 and 14: a disk --------------------------------------------------------------------------------------------


def c06_alone() -> None:
    box = Box()
    vault = box.healthy()
    usb = box.dir / "my disk/vault"
    usb.mkdir(parents=True)
    rc, said = box.ask(vault, "--backup-disk", str(usb))
    head = box.git(vault, "rev-parse", "HEAD")
    ok("C06-alone", rc == 0 and "checked: the backup holds 2 notes" in said and tip(box, usb) == head, said)
    ok("C06-the-head-is-main", box.git(usb, "symbolic-ref", "HEAD") == "refs/heads/main")
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C06-the-line", line == str(usb) and "origin" not in box.git(vault, "remote").split(), line)
    ok("C06-alone-asks", "Shall I send each change" in said.splitlines()[-1], said)
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    rc, said = box.ask(vault, "--backup-check")
    ok("C07-a-backup-that-is-old", rc == 1 and "lacks your last 1 saves" in said, said)
    box.git(vault, "push", "-q")
    ok("C06-a-plain-push-reaches-it", tip(box, usb) == box.git(vault, "rev-parse", "HEAD"))
    rc, said = box.ask(vault, "--backup-github", "--yes")
    hub = box.hub / "me/vault.git"
    ok("C06-then-a-host", rc == 0 and tip(box, hub) == box.git(vault, "rev-parse", "HEAD"), said)
    box.note(vault, "00-Inbox/four.md", "# Four\n")
    box.git(vault, "push", "-q")
    now = box.git(vault, "rev-parse", "HEAD")
    ok("C06-the-plain-push-goes-to-the-host-then", tip(box, hub) == now != tip(box, usb))
    refused_folders(box, vault)


def refused_folders(box: Box, vault: Path) -> None:
    full = put(box.dir / "full/file.txt", "mine\n").parent
    for name, folder in (("full", full), ("inside", vault / "usb"), ("missing", box.dir / "no/such/disk")):
        other = box.healthy(f"for-{name}") if name != "inside" else vault
        before = box.as_was(other)
        rc, said = box.ask(other, "--backup-disk", str(folder))
        ok(f"C06-refused-{name}", rc == 1 and "nothing changed" in said and box.as_was(other) == before, said)


def c06_beside() -> None:
    box = Box()
    vault = box.healthy()
    box.ask(vault, "--backup-github", "--yes")
    r = box.run([sys.executable, vault / "AI-Agent/scripts/privacy_local.py", "list"], vault)
    put(vault / "00-Inbox/secret.md", LOCAL)
    box.run([sys.executable, vault / "AI-Agent/scripts/privacy_local.py", "set", "00-Inbox/secret.md"], vault)
    usb = box.dir / "usb"
    rc, said = box.ask(vault, "--backup-disk", str(usb))
    head, hub = box.git(vault, "rev-parse", "HEAD"), box.hub / "me/vault.git"
    ok("C06-beside", rc == 0 and tip(box, usb) == head == tip(box, hub), (r.stdout, said))
    ok("C06-beside-says-how-to-renew", "still goes to https://github.com/me/vault.git alone" in said, said)
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C06-origin-is-the-host", "github.com" in line and "github.com" in box.git(vault, "remote", "get-url", "origin"))
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    box.git(vault, "push", "-q")
    ok(
        "C06-beside-the-plain-push-feeds-the-host",
        tip(box, hub) == box.git(vault, "rev-parse", "HEAD") != tip(box, usb),
    )
    rc, checked = box.ask(vault, "--backup-check")
    two = checked.splitlines()
    ok("C06-each-copy-has-its-date", rc == 1 and len(two) == 2 and all("of 2" in x for x in two), checked)
    renew = next(x for x in said.splitlines() if "The command: " in x).partition("The command: ")[2]
    done = box.run(["sh", "-c", renew], box.dir)
    ok("C06-the-renewing-line", done.returncode == 0 and tip(box, usb) == box.git(vault, "rev-parse", "HEAD"), done)
    held = [box.git(d, "ls-tree", "-r", "--name-only", "main") for d in (usb, hub)]
    ok("C06-the-marked-note-is-in-neither", not any("secret" in h for h in held), held)


def c06_an_older_folder() -> None:
    box = Box()
    vault = box.healthy()
    usb = box.dir / "usb.git"
    box.git(box.dir, "init", "-q", "--bare", "-b", "main", str(usb))
    box.git(vault, "remote", "add", "origin", str(usb))
    said = looks("a-folder-as-origin", box, vault, ["remote rename origin disk"])
    line = next(x for x in said.splitlines() if "rename" in x).rpartition(": ")[2]
    r = box.run(["sh", "-c", line], box.dir)
    rc, said = box.ask(vault, "--backup-github", "--yes")
    ok("C06-after-the-line-a-host-is-taken", r.returncode == 0 and rc == 0, said)


def c13(with_host: bool) -> None:
    """A note went up and was marked later; its old text is still in the history."""
    box = Box()
    vault = box.healthy()
    box.note(vault, "00-Inbox/diary.md", PLAIN)
    if with_host:
        box.ask(vault, "--backup-github", "--yes")
    tool = [sys.executable, vault / "AI-Agent/scripts/privacy_local.py"]
    box.run([*tool, "set", "00-Inbox/diary.md"], vault)
    box.git(vault, "commit", "-q", "-m", "it stays here now")
    if with_host:
        box.git(vault, "push", "-q")
    kept = {p: p.read_bytes() for p in B.privacy_state(vault) if p.is_file()}
    usb = box.dir / "usb"
    rc, said = box.ask(vault, "--backup-disk", str(usb))
    refs = box.git(usb, "for-each-ref")
    if with_host:
        words = ("00-Inbox/diary.md", "https://github.com/me/vault.git already holds", "can be deleted")
        ok("C13-refused-with-the-truth", rc == 1 and not refs and all(w in said for w in words), said)
        ok("C13-names-no-way-out-that-does-nothing", "clean-unpushed" not in said, said)
        ok("C13-the-remote-is-gone", box.git(vault, "remote").split() == ["origin"])
        ok("C13-the-next-start-is-silent", {p: p.read_bytes() for p in kept} == kept and kept, said)
        return
    ok("C13-no-host-keeps-the-advice", rc == 1 and not refs and "clean-unpushed" in said, said)
    r = box.run([*tool, "clean-unpushed", "--yes"], vault)
    rc, said = box.ask(vault, "--backup-disk", str(usb))
    ok("C13-after-the-advice-it-is-read-back", rc == 0 and "checked:" in said, (r.stdout, r.stderr, said))


def c13_never_went_up() -> None:
    """The host does not hold the text either: then the privacy step's own advice has something to do."""
    box = Box()
    vault = box.healthy()
    box.ask(vault, "--backup-github", "--yes")
    text = (vault / B.OWNER).read_text(encoding="utf-8")
    box.note(vault, B.OWNER, text.replace("https://github.com/me/vault.git", "none"))
    box.git(vault, "push", "-q")
    box.note(vault, "00-Inbox/diary.md", PLAIN)
    box.run([sys.executable, vault / "AI-Agent/scripts/privacy_local.py", "set", "00-Inbox/diary.md"], vault)
    box.git(vault, "commit", "-q", "-m", "it stays here now")
    rc, said = box.ask(vault, "--backup-disk", str(box.dir / "usb"))
    ok("C13-text-that-never-went-up", rc == 1 and "clean-unpushed" in said and "already holds" not in said, said)
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C06-beside-a-host-the-line-is-not-the-disk", line == "none", line)


def c14(count: int) -> None:
    box = Box()
    vault = box.healthy()
    names = [f"01-Projects/repo-{n}" for n in range(count)]
    for name in names:
        box.git(box.dir, "init", "-q", str(vault / name))
    rc, said = box.ask(vault, "--backup-disk", str(box.dir / "usb"))
    line = next((x for x in said.splitlines() if "a git of its own" in x), "")
    listed = [n for n in names if n in line]
    more = f"and {count - 5} more" if count > 5 else ""
    good = (
        rc == 0
        and listed == names[:5]
        and (more in line if more else " more" not in line)
        and bool(line) == bool(count)
    )
    ok(f"C14-{count}-folders", good, said)


def w_disks() -> None:
    """The folder inside the vault, a lost disk, the same disk again, and a yes that was given before."""
    box = Box()
    vault = box.healthy()
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-disk", str(vault / "usb"))
    ok("C06-inside-the-vault", rc == 1 and "lie in each other" in said and box.as_was(vault) == before, said)
    first, second = box.dir / "one", box.dir / "two"
    text = (vault / B.OWNER).read_text(encoding="utf-8")
    box.note(vault, B.OWNER, text.replace("never ask about it): no", "never ask about it): yes"))
    rc, said = box.ask(vault, "--backup-disk", str(first))
    ok("C06-a-yes-is-not-asked-again", rc == 0 and "Shall I" not in said, said)
    before = box.as_was(vault)
    rc, said = box.ask(vault, "--backup-disk", str(first))
    ok("C06-the-same-disk-again", rc == 1 and "backup of this vault already" in said, said)
    r = box.run(["sh", "-c", said.strip().rpartition("read it back: ")[2]], box.dir)
    ok("C06-its-line-reads-it-back", r.returncode == 0 and "disk: checked:" in r.stdout, r)
    rc, said = box.ask(vault, "--backup-disk", str(second))
    good = rc == 1 and box.as_was(vault) == before and not second.exists()
    ok("C06-a-second-disk-replaces-nothing", good and str(first) in said, said)
    r = box.run(["sh", "-c", said.splitlines()[-1]], box.dir)
    rc, said = box.ask(vault, "--backup-disk", str(second))
    ok("C06-a-lost-disk-has-a-way-on", r.returncode == 0 and rc == 0 and tip(box, first), (r, said))
    line = owner((vault / B.OWNER).read_text(encoding="utf-8"))["backup remote"]
    ok("C06-the-line-follows-the-disk", line == str(second), line)
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    box.git(vault, "push", "-q")
    ok("C06-the-plain-push-too", tip(box, second) == box.git(vault, "rev-parse", "HEAD") != tip(box, first))


def w_a_host_of_another_name() -> None:
    box = Box()
    vault = box.healthy()
    hub = box.repository("me/work")
    box.git(vault, "remote", "add", "work", "https://github.com/me/work.git")
    for key in ("branch.main.remote", "remote.pushDefault"):
        box.git(vault, "config", key, "work")
    box.git(vault, "config", "branch.main.merge", "refs/heads/main")
    box.git(vault, "push", "-q", "work", "main")
    rc, said = box.ask(vault, "--backup-disk", str(box.dir / "usb"))
    ok("C06-a-host-of-another-name-is-named", rc == 0 and "still goes to https://github.com/me/work.git" in said, said)
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    box.git(vault, "push", "-q")
    ok("C06-and-keeps-the-plain-push", tip(box, hub) == box.git(vault, "rev-parse", "HEAD"))


def w_setup_again() -> None:
    """Setup after a backup, in a clone of the public repository: the push to the member's own place stays."""
    for order in ("setup-first", "disk-first"):
        box = Box()
        vault, usb = box.healthy(), box.dir / "usb"
        box.git(vault, "remote", "add", "origin", "https://github.com/Saud-Zaid/Stratum.git")
        if order == "setup-first":
            box.doctor(vault, "--finish")
        rc, said = box.ask(vault, "--backup-disk", str(usb))
        r = box.doctor(vault, "--finish")
        box.note(vault, "00-Inbox/three.md", "# Three\n")
        box.git(vault, "push", "-q")
        good = rc == 0 and r.returncode == 0 and tip(box, usb) == box.git(vault, "rev-parse", "HEAD")
        ok(f"T24-{order}-the-push-stays", good, (said, r, box.git(vault, "config", "--list", "--local")))


# ---- 7 and 8 ---------------------------------------------------------------------------------------------------------


def c07() -> None:
    box = Box()
    vault = box.healthy()
    usb = box.dir / "usb"
    box.ask(vault, "--backup-disk", str(usb))
    temps = box.dir / "temps"
    temps.mkdir()
    rc, said = box.ask(vault, "--backup-check", TMPDIR=str(temps))
    ok("C07-a-sound-one", rc == 0 and "disk: checked: the backup holds 2 notes" in said, said)
    tree = box.git(vault, "rev-parse", "HEAD~1^{tree}")
    other = box.git(vault, "commit-tree", tree, "-p", "HEAD", "-m", "another")
    box.git(vault, "push", "-q", str(usb), f"{other}:refs/heads/main")
    rc, said = box.ask(vault, "--backup-check", TMPDIR=str(temps))
    ok("C07-another-state", rc == 1 and "holds other saves than this vault" in said, said)
    shutil.rmtree(usb)
    rc, said = box.ask(vault, "--backup-check", TMPDIR=str(temps))
    ok("C07-a-disk-that-is-not-there", rc == 1 and "could not be read back" in said, said)
    ok("C07-no-folder-is-left", not list(temps.iterdir()), list(temps.iterdir()))


def w_read_back() -> None:
    """Another list of files under the same commit, the member's own folders, and two push addresses."""
    box = Box()
    vault = box.healthy()
    put(vault / "my-notes/own.md", "# Own\n")
    put(vault / "top.md", "# Top\n")
    put(vault / "AI-Agent/extra.md", "# No note\n")
    box.git(vault, "add", "-A")
    box.git(vault, "commit", "-q", "-m", "more")
    one, two = box.dir / "one", box.dir / "two"
    rc, said = box.ask(vault, "--backup-disk", str(one))
    ok("C07-the-own-folders-count", rc == 0 and "holds 4 notes" in said, said)
    box.git(vault, "clone", "-q", "--bare", str(vault), str(two))
    for address in (one, two):
        box.git(vault, "config", "--add", "remote.disk.pushurl", str(address))
    rc, said = box.ask(vault, "--backup-check")
    ok("C07-two-addresses", rc == 0 and said.count("checked:") == 2, said)
    box.note(vault, "00-Inbox/three.md", "# Three\n")
    box.git(vault, "push", "-q", str(one), "main")
    rc, said = box.ask(vault, "--backup-check")
    ok("C07-the-second-address-is-old", rc == 1 and said.count("checked:") == 1 and f"at {two} is old" in said, said)
    box.git(vault, "push", "-q", str(two), "main")
    box.git(vault, "replace", "HEAD", box.git(vault, "rev-parse", "HEAD~1"))
    rc, said = box.ask(vault, "--backup-check")
    ok("C07-another-list-of-files", rc == 1 and said.count("does not hold the same files") == 2, said)


def c07_lines() -> None:
    rows = {
        "- backup remote (a, or none): none\n- x: y\n": "- backup remote (a, or none): A\n- x: y\n",
        "- backup remote:\r\n- x: y\r\n": "- backup remote: A\r\n- x: y\r\n",
        "# Owner\n\n- x: y\n\nText.\n": "# Owner\n\n- x: y\n- backup remote: A\n\nText.\n",
    }
    ok(
        "C03-the-line-alone",
        {t: B.new_owner_text(t, "A") for t in rows} == rows,
        [B.new_owner_text(t, "A") for t in rows],
    )


def c08() -> None:
    """After all others: what they printed holds no token, and the code asks gh for none."""
    text = (HERE / "vault_backup.py").read_text(encoding="utf-8")
    ok("C08-the-code-asks-gh-for-no-token", "--show-token" not in text and '"token"' not in text)
    if T.WINDOWS and not SAID:
        raise T.NotApplicable("every case that prints something needs the sandbox's own programs")
    ok("C08-no-output-holds-a-token", SAID and not [s for s in SAID if TOKEN in s])


# ---- the run ---------------------------------------------------------------------------------------------------------

CASES = (
    *T.one(c02_ready, c02_rights, c02_no_login, c02_there_already, c03, c03_a_save_in_the_middle),
    *T.each(c04_not_private, (("INTERNAL",), ("PUBLIC",))),
    *T.one(
        c04_half_way,
        c04_refused,
        c05_by_hand,
        c05_refused_and_nothing_more,
        c02_another_host,
        c05_setup,
        through_the_doctor,
        c05_a_login_does_not_answer,
    ),
    *T.one(c12_public, c12_login, c12_the_vaults_own, c12_forms, c06_alone, c06_beside, c06_an_older_folder),
    *T.each(c13, ((True,), (False,))),
    *T.one(c13_never_went_up),
    *T.each(c14, ((0,), (2,), (7,))),
    *T.one(c07, c07_lines, w_read_back, w_disks, w_a_host_of_another_name, w_setup_again, f3_no_answer),
    *T.one(w_token_in_the_address, w_public_and_empty, w_a_part_of_the_history, w_a_refused_save),
    *T.one(w_a_later_save_is_not_sent),
)


def main() -> int:
    if not PRESENT:  # a member who edited the hook, and no copy of the release's own: nothing to test with
        print("VAULT-BACKUP-TESTS skipped: this vault has no copy of the release's pre-push hook")
        return 0
    try:
        done = T.run_cases(list(CASES), 4)
        T.R.extend(row for name, _, _ in CASES for row in done[name])
        for fn in (c12_token, c08):  # one replaces functions of this process, the other needs all the rest to be over
            T.R.extend(T.run_cases(T.one(fn), 1)[fn.__name__])
    finally:
        for d in T.TMPS:
            with contextlib.suppress(OSError):
                T.rmtree_force(d)
    failed = [r for r in T.R if not r[1]]
    for name, passed, got in T.R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {str(got)[:900]}"))
    if any(found.how == "unlisted" for found in FOUND.values()):
        print(privacy_local.NOT_OF_RELEASE)
    print(f"VAULT-BACKUP-TESTS {len(T.R) - len(failed)}/{len(T.R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
