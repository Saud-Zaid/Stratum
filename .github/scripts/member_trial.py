#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""member_trial.py: do what a new user and a beta member do, on this system, and say everything that went wrong.

Usage: python .github/scripts/member_trial.py new-user --source clone [--install-tools]
       python .github/scripts/member_trial.py new-user --source github-zip [--install-tools]
       python .github/scripts/member_trial.py new-user --source zip --archive full.zip [--expect DIR] [--install-tools]
       python .github/scripts/member_trial.py update --from-release v1.0.0-beta.12 [--archive full.zip]

new-user  installs the release from nothing, with no name for git and no question asked: from a clone of the public
          address, which the trial maps to a stand-in; from GitHub's own ZIP of the repository; or from the release
          ZIP, unpacked without file modes. It saves a first note through the hook, connects a backup repository,
          pushes, clones it afresh, and makes a first update. --end-state writes what the first hour left as a file:
          the three sources must leave the same.
update    installs a published release as its member did, saves notes, updates to this tree, saves and pushes again, and
          undoes the update.

Everything happens in a new temporary folder, or in a new folder inside --folder, which setup then does not call
temporary, with a git config file of its own; every remote is a bare repository in it.
Standard library only, so that the system's Python can start it before uv exists. A failed check is recorded and the
trial goes on wherever the next stage does not need it; the last lines hold every failure.
Exit code: 0 when nothing failed, 1 when something did, 2 for bad usage or when the trial cannot start.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Callable, Iterable, NamedTuple

PUBLIC = "https://github.com/Saud-Zaid/Stratum.git"
RELEASES = "https://github.com/Saud-Zaid/Stratum/releases/download"
WINDOWS = os.name == "nt"
NOT_A_MEMBERS = ("PYTHONUTF8", "UV_NO_EDITABLE")  # a member has neither; with them a fault of a plain console hides
DROPPED = ("VAULT", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
IDENTITY = ("CI Member", "ci@example.invalid")
NEUTRAL = ("Stratum user", "stratum-user@vault.invalid")  # what setup fills in where git has no name and no address
SETUP = ["cmd", "/d", "/c", "setup.cmd"] if WINDOWS else ["sh", "setup.sh"]
# two Arabic words and a space, decoded at run time: a shipped file holds no Arabic text
ARABIC = r"\u062e\u0632\u0646\u0629 \u062a\u062c\u0631\u0628\u0629".encode("ascii").decode("unicode_escape")
SECRET = f"stays on this machine {uuid.uuid4().hex}"  # new in every run: this file is in the vault too, and would match
CLEAR = "GATE CLEAR blocking=0"
NOT_SET_UP = "Stratum is not set up in this folder yet."
# the packing leaves this file out of the release ZIP, so a vault from there saves none; its first update works without
NOT_IN_THE_ZIP = ".vault-release/installed.json"
# shipped, and the plugin keeps keys in it: a vault from the release ZIP has it on the disk, ignored, and saves none
KEPT_OUT_OF_A_ZIP_VAULT = ".obsidian/plugins/obsidian-excalidraw-plugin/data.json"
START = "AI-Agent/vault-python AI-Agent/scripts/state.py"  # the state command as AGENTS.md writes it
WINDOWS_COMMANDS = ("./setup.cmd --install-tools", r".\setup.cmd --install-tools")  # in Git Bash, in PowerShell
# a GitHub program that no stage may need: it writes down that it was called, and fails
NO_GH = {
    "gh": '#!/bin/sh\necho called >> "$0.log"\nexit 1\n',
    "gh.cmd": '@echo called>>"%~dp0gh.log"\r\n@exit /b 1\r\n',
}
PAGE = "GETTING-STARTED.md"  # a page that an update merges with the member's own lines
UNTOUCHED = (".git", ".venv", "__pycache__")  # git's own data, the runtime, and Python's cache are not the user's files
TIMEOUT = 1800
SHOWN_LINES = 150
# what ci.yml does too: a next version from the same tree, so that the update has something to do
PACK = """
import re, sys
from pathlib import Path
tree, dist, published = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
page = tree / sys.argv[4] if len(sys.argv) > 4 else None
sys.path.insert(0, str(tree / "AI-Agent/scripts"))
import export_release as E
version = (tree / "VERSION").read_text(encoding="utf-8").strip()
if version == published:
    head, n = re.match(r"^(.*?)(\\d+)$", version).groups()
    version = f"{head}{int(n) + 1}"
    (tree / "VERSION").write_text(version + "\\n", encoding="utf-8", newline="")
    if page:
        text = page.read_text(encoding="utf-8") + "\\nA line the next release adds.\\n"
        page.write_text(text, encoding="utf-8", newline="")
    E.write_manifest(tree)
E.build_archives(tree, dist)
print("packed", version)
"""


class TrialError(Exception):
    """A step that the rest of its stage needs did not work."""


class Result(NamedTuple):
    """The end of a command: its exit code and everything it printed."""

    code: int
    text: str


def with_changes(base: dict[str, str], more: dict[str, str | None], any_case: bool = WINDOWS) -> dict[str, str]:
    """`base` with the variables of `more`; None takes one away. Windows does not tell `Path` from `PATH`, and Python
    lists its names in capitals, so there the two spellings must not both reach a command."""

    def key(name: str) -> str:
        return name.upper() if any_case else name

    changed_names = {key(k) for k in more}
    kept = {k: v for k, v in base.items() if key(k) not in changed_names}
    return kept | {k: v for k, v in more.items() if v is not None}


class Trial:
    """The record of one trial: its folder, its environment, and every failure."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.failures: list[str] = []
        self.lost: set[str] = set()
        self.env = {k: v for k, v in os.environ.items() if k not in DROPPED}
        self.env.update(GIT_CONFIG_GLOBAL=str(folder / "gitconfig"), GIT_TERMINAL_PROMPT="0")
        (folder / "gitconfig").write_text("", encoding="utf-8")

    def say(self, line: str) -> None:
        """One line of the log."""
        print(line, flush=True)

    def check(self, what: str, good: object, detail: object = "") -> bool:
        """Record one check."""
        self.say(f"{'ok  ' if good else 'FAIL'} {what}" + ("" if good or not detail else f": {str(detail)[:600]}"))
        if not good:
            self.failures.append(what)
        return bool(good)

    def stage(self, name: str, work: Callable[[], None], needs: tuple[str, ...] = ()) -> None:
        """Run one stage unless a stage it needs was lost. An error loses the stage; a failed check does not."""
        missing = [n for n in needs if n in self.lost]
        if missing:
            self.lost.add(name)
            self.say(f"---- {name}: not run, it needs: {', '.join(missing)}")
            return
        self.say(f"==== {name}")
        try:
            work()
        except TrialError as e:
            self.lost.add(name)
            self.check(f"{name}: {e}", False)
        except (OSError, ValueError, KeyError, LookupError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
            traceback.print_exc(file=sys.stdout)
            self.lost.add(name)
            self.check(f"{name}: {type(e).__name__}: {e}", False)

    def run(self, command: list[str], cwd: Path, want: int | None = 0, **env: str | None) -> Result:
        """Run a command, print it with its output, and raise when its exit code is not the wanted one.

        A variable given as None is not there for the command.
        """
        r = subprocess.run(
            [str(c) for c in command],
            cwd=cwd,
            env=with_changes(self.env, env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
            check=False,
        )
        lines = r.stdout.splitlines()
        self.say(f"$ {' '.join(str(c) for c in command)[:400]}   (in {cwd}) -> exit {r.returncode}")
        for line in lines[-SHOWN_LINES:]:
            self.say(f"  | {line}")
        if want is not None and r.returncode != want:
            raise TrialError(f"`{' '.join(str(c) for c in command)[:200]}` ended with {r.returncode}, not {want}")
        return Result(r.returncode, r.stdout)

    def git(self, cwd: Path, *args: str) -> str:
        """What a git command prints; its failure ends the stage."""
        return self.run(["git", "-c", "core.quotepath=off", *args], cwd).text.strip()

    def git_list(self, cwd: Path, *args: str) -> list[str]:
        """The lines a git command prints; a failed git and an empty list are both errors."""
        lines = self.git(cwd, *args).splitlines()
        if not lines:
            raise TrialError(f"`git {' '.join(args)}` gave an empty list")
        return lines

    def finish(self) -> int:
        """The last lines: every failure, then the count."""
        for failure in self.failures:
            self.say(f"FAILED {failure}")
        self.say(f"MEMBER-TRIAL {'passed' if not self.failures else f'{len(self.failures)} failure(s)'}")
        return 1 if self.failures else 0


# ---- small helpers ---------------------------------------------------------------------------------------------------


def note(title: str, text: str, *extra: str) -> str:
    """A note that the vault's rules accept, with more frontmatter lines when given."""
    head = ["---", 'area: "[[Test]]"', "created: 2026-01-01", "tags:", "  - test", *extra, "---"]
    return "\n".join([*head, "", f"# {title}", "", text, ""])


def write(path: Path, text: str) -> None:
    """Write a text file with LF line ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def version_of(folder: Path) -> str:
    """The release version a folder says it is."""
    return (folder / "VERSION").read_text(encoding="utf-8").strip()


def manifest_of(folder: Path) -> dict:
    """The release manifest of a folder."""
    return json.loads((folder / "release_manifest.json").read_text(encoding="utf-8"))


def vault_python(vault: Path) -> str:
    """The interpreter of the vault's own runtime."""
    return str(vault / (".venv/Scripts/python.exe" if WINDOWS else ".venv/bin/python"))


def shell_beside(git_programs: Path) -> str:
    """The bash that Git for Windows brings, found from git's own folder: a bare `bash` there can be the one of WSL."""
    for folder in git_programs.parents:
        if (folder / "bin/bash.exe").is_file():
            return str(folder / "bin/bash.exe")
    raise TrialError(f"no bin/bash.exe beside git, whose programs are in {git_programs}")


def unpack(archive: Path, target: Path, modes: bool = False) -> None:
    """Unpack a release archive as a ZIP tool without file modes does; its one root folder becomes `target`.

    With `modes` as the tools of macOS and Linux do: the file modes of the archive are kept.
    """
    with tempfile.TemporaryDirectory(dir=target.parent) as name:
        with zipfile.ZipFile(archive) as z:
            z.extractall(name)
            for info in z.infolist() if modes else ():
                if not info.is_dir() and info.external_attr >> 16:
                    Path(name, info.filename).chmod(stat.S_IMODE(info.external_attr >> 16))
        roots = list(Path(name).iterdir())
        if len(roots) != 1 or not roots[0].is_dir():
            raise TrialError(f"{archive.name} does not unpack into one folder: {[r.name for r in roots][:5]}")
        roots[0].rename(target)


def snapshot(t: Trial, vault: Path) -> dict[str, str]:
    """Every file of the vault with its bytes and mode, and what git says: two equal snapshots mean no change."""
    seen = {}
    for folder, folders, files in os.walk(vault):
        folders[:] = [d for d in folders if d not in UNTOUCHED]
        for name in files:
            path = Path(folder, name)
            if name not in UNTOUCHED:
                mode = stat.S_IMODE(path.stat().st_mode)
                seen[path.relative_to(vault).as_posix()] = f"{mode:o} {hashlib.sha256(path.read_bytes()).hexdigest()}"
    if (vault / ".git").exists():
        for key, args in {
            "git status": ("status", "--short"),
            "git config": ("config", "--local", "--list"),
            "git commits": ("log", "--all", "--format=%H"),
        }.items():
            seen[key] = t.git(vault, *args)
    return seen


def changed(before: dict, after: dict) -> list[str]:
    """The names whose entry differs between two snapshots."""
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def setup(t: Trial, vault: Path, *args: str, want: int | None = 0) -> Result:
    """Run this system's setup command as a member does."""
    return t.run([*SETUP, *args], vault, want)


def same_release(t: Trial, vault: Path, source: Path, when: str) -> None:
    """The vault holds the release that `source` describes."""
    have, wanted = version_of(vault), version_of(source)
    t.check(f"{when}: VERSION is {wanted}, as in the release under test", have == wanted, have)
    same = manifest_of(vault) == manifest_of(source)
    t.check(f"{when}: release_manifest.json equals the one of the release under test", same)


def next_version(t: Trial, tree: Path, folder: Path, python: str, published: str, *page: str) -> Path:
    """The archive of a tree; with the published version still in it, of a copy with the next version."""
    copy, packed = folder / "tree", folder / "tree.tar"
    t.git(tree, "archive", "-o", str(packed), "HEAD")
    with tarfile.open(packed) as tar:
        tar.extractall(copy, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    script = folder / "pack.py"
    write(script, PACK)
    t.run([python, "-B", script, copy, folder, published, *page], copy, VAULT=str(copy))
    return folder / "full.zip"


def saved_otherwise(wanted: list[str], saved: list[str], files: Iterable[str], source: str) -> list[str]:
    """The release's files that a first save lacks or has too many, but for those that a vault from a ZIP keeps out:
    one from GitHub's ZIP the keyed settings, one from the release ZIP those and the file that the packing leaves out.

    `wanted` are the files of the checkout under test, `files` those of its manifest. What the checkout holds beside
    the release, a workflow of a trial for example, comes with a clone alone and does not count.
    """
    own = {*files, "release_manifest.json"}

    def release(names: list[str]) -> set[str]:
        return {rel for rel in names if rel in own or rel.startswith(".vault-release/")}

    left_out = {"clone": set(), "github-zip": {KEPT_OUT_OF_A_ZIP_VAULT}, "zip": {NOT_IN_THE_ZIP, KEPT_OUT_OF_A_ZIP_VAULT}}[source]
    return sorted((release(wanted) - left_out) ^ release(saved))


def save(t: Trial, vault: Path, message: str) -> str:
    """Commit everything through the vault's hook, and check that the hook ran and let it pass."""
    t.git(vault, "add", "-A")
    r = t.run(["git", "commit", "-m", message], vault)
    t.check(f"the commit «{message}» went through the hook ({CLEAR})", CLEAR in r.text)
    return r.text


def in_remote(t: Trial, remote: Path, name: str) -> tuple[Path, set[str]]:
    """A fresh clone of the remote and the files of its last commit."""
    fresh = t.folder / name
    t.git(t.folder, "clone", "-q", remote.as_uri(), str(fresh))
    return fresh, set(t.git_list(fresh, "ls-tree", "-r", "--name-only", "HEAD"))


def stayed_here(t: Trial, vault: Path, fresh: Path, local: str) -> None:
    """The local note is on this machine and nowhere in the remote's history, by name or by text."""
    t.check(f"{local} is still on this machine", (vault / local).is_file())
    names = set(t.git_list(fresh, "log", "--all", "--format=", "--name-only"))
    t.check(f"{local} is in no commit of the remote", local not in names)
    t.check("its text is in no commit of the remote", not t.git(fresh, "log", "--all", "--format=%H", f"-S{SECRET}"))


# ---- a new user ------------------------------------------------------------------------------------------------------


class NewUser:
    """The first hour of a new user, from a clone, from GitHub's ZIP or from the release ZIP."""

    def __init__(self, t: Trial, args: argparse.Namespace) -> None:
        self.t, self.args = t, args
        self.zip, self.clone = args.source == "zip", args.source == "clone"
        names = {"zip": ARABIC, "github-zip": "Stratum-main"}
        self.vault = t.folder / names.get(args.source, "Omar's vault")
        self.public, self.backup = t.folder / "public.git", t.folder / "backup.git"
        self.public_head = ""
        self.tools = t.folder / "bin"

    def without_gh(self) -> None:
        """Put a `gh` that only fails in front of the real one, and take every login away."""
        for name, text in NO_GH.items():
            write(self.tools / name, text)
            (self.tools / name).chmod(0o755)
        gone = dict.fromkeys(("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"))
        path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
        self.t.env = with_changes(self.t.env, {**gone, "PATH": path, "GH_CONFIG_DIR": str(self.tools / "none")})

    def run(self) -> None:
        """Every stage in order."""
        t, got = self.t, "get the release"
        sources = {"zip": self.from_zip, "github-zip": self.from_github_zip, "clone": self.from_clone}
        self.without_gh()
        t.stage(got, sources[self.args.source])
        t.stage("the state command before setup", self.before_setup, (got,))
        t.stage("an unknown argument", self.unknown_argument, (got,))
        t.stage("setup", self.first_setup, (got,))
        t.stage("the repository after setup", self.repository, ("setup",))
        t.stage("look only", self.look_only, ("setup",))
        t.stage("setup a second time", self.second_setup, ("setup",))
        t.stage("the first save", self.first_save, ("setup",))
        t.stage("an agent's start", self.agent_start, ("the first save",))
        t.stage("a note with a fault", self.faulty_note, ("setup",))
        t.stage("a push before a backup is named", self.push_nowhere, ("the first save",))
        t.stage("the state after the first hour", self.end_state, ("the first save",))
        t.stage("the backup repository", self.connect, ("the first save",))
        t.stage("a fresh clone of the backup", self.fresh_clone, ("the backup repository",))
        t.stage("the first update", self.first_update, ("the first save",))
        if self.zip:
            t.stage("the folder moves", self.move, ("setup",))

    def from_zip(self) -> None:
        """The release from its archive."""
        self.t.say(f"unpacked without file modes into {self.vault}")
        unpack(Path(self.args.archive).resolve(), self.vault)

    def from_github_zip(self) -> None:
        """What GitHub's button «Download ZIP» gives: git's archive of the branch, in a folder named Stratum-main."""
        archive = self.t.folder / "Stratum-main.zip"
        self.t.git(self.args.tree, "archive", "--format=zip", "--prefix=Stratum-main/", "-o", str(archive), "HEAD")
        unpack(archive, self.vault, modes=True)

    def from_clone(self) -> None:
        """The release from the public address, which stands for a bare repository made of this checkout."""
        t = self.t
        t.git(t.folder, "init", "-q", "--bare", str(self.public))
        t.git(self.args.tree, "push", "-q", str(self.public), "HEAD:refs/heads/main")
        t.git(self.public, "symbolic-ref", "HEAD", "refs/heads/main")
        self.public_head = t.git(self.public, "rev-parse", "refs/heads/main")
        t.git(t.folder, "config", "--global", f"url.{self.public.as_uri()}.insteadOf", PUBLIC)
        t.git(t.folder, "clone", PUBLIC, str(self.vault))
        t.check("the clone is on main", t.git(self.vault, "branch", "--show-current") == "main")

    def before_setup(self) -> None:
        """The state command says that the folder is not set up, or does not start where the ZIP lost the file modes."""
        t, vault = self.t, self.vault
        shell = shell_beside(Path(t.git(t.folder, "--exec-path"))) if WINDOWS else "bash"
        unset = dict.fromkeys(("VAULT", "VAULT_PYTHON", "PYTHONPATH"))
        r = t.run([shell, "-c", START], vault, want=None, **unset)
        if self.zip and not WINDOWS:
            t.check("without its file mode the state command does not start", r.code == 126, r.code)
            r = t.run([shell, "-c", f"bash {START}"], vault, want=None, **unset)
        self.says_not_set_up(r, WINDOWS_COMMANDS[0] if WINDOWS else "sh setup.sh --install-tools")
        if WINDOWS:
            twin = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", r"AI-Agent\vault-python.ps1"]
            modules = {k: None for k in t.env if k.upper() == "PSMODULEPATH"}
            r = t.run([*twin, r"AI-Agent\scripts\state.py"], vault, want=None, **unset, **modules)
            self.says_not_set_up(r, WINDOWS_COMMANDS[1])

    def says_not_set_up(self, r: Result, command: str) -> None:
        """The plain lines with this shell's command, exit 3, and no script started."""
        t = self.t
        t.check("the state command ends with exit 3", r.code == 3, r.code)
        t.check(
            "it says that the folder is not set up, and with which command",
            {NOT_SET_UP, f"Set it up with: {command}"} <= set(r.text.splitlines()),
            r.text,
        )
        t.check("no error trace follows", "Traceback" not in r.text)

    def unknown_argument(self) -> None:
        """Usage, exit 2, and nothing changed."""
        before = snapshot(self.t, self.vault)
        r = setup(self.t, self.vault, "--no-such-argument", want=None)
        self.t.check("an unknown argument ends with exit 2", r.code == 2, r.code)
        self.t.check("an unknown argument prints the usage", "usage:" in r.text)
        difference = changed(before, snapshot(self.t, self.vault))
        self.t.check("an unknown argument changes nothing", not difference, difference)

    def first_setup(self) -> None:
        """Setup without a name, which it does not ask for, and with uv's installer on a runner."""
        t, extra = self.t, ["--install-tools"] if self.args.install_tools else []
        if not extra:
            t.say("left out here: setup --install-tools, which installs uv into the home folder; it is for the runners")
        if WINDOWS and self.zip and extra:  # the words that the state command printed in Git Bash, in that shell
            shell = shell_beside(Path(t.git(t.folder, "--exec-path")))
            r = t.run([shell, "-c", WINDOWS_COMMANDS[0]], self.vault)
        else:
            t.say(f"setup command: {' '.join([*SETUP, *extra])}")
            r = setup(t, self.vault, *extra)
        self.setup_ending(r.text)
        same_release(t, self.vault, self.args.expect, "after setup")

    def setup_ending(self, text: str) -> None:
        """`setup: done.` with no warning; in a temporary folder the other ending, with the warning on that alone."""
        t, lines = self.t, text.splitlines()
        found = re.findall(r"(?m)^(?:WARN|STOP) +\[([\w-]+)\]", text)
        found += [line for line in lines if line.startswith("setup: warning:")]
        if self.args.folder:
            t.check("setup ends with «setup: done.»", any(line.startswith("setup: done. ") for line in lines))
            t.check("setup has no warning", not found, found)
        else:
            t.check("setup ends with the open step", "setup: done, with the steps above still open." in lines)
            t.check("its one warning is on the temporary folder", found == ["place-temporary"], found)

    def repository(self) -> None:
        """A repository on main with the right commit, a clean status and the identity."""
        t, vault = self.t, self.vault
        t.check("the vault is on main", t.git(vault, "branch", "--show-current") == "main")
        if self.clone:
            t.check("setup made no commit in a clone", t.git(vault, "rev-parse", "HEAD") == self.public_head)
        else:
            t.check("the vault has one commit", t.git(vault, "rev-list", "--count", "HEAD") == "1")
        status = t.git(vault, "status", "--short")
        t.check("git status is empty after setup", not status, status)
        who = (t.git(vault, "config", "--local", "user.name"), t.git(vault, "config", "--local", "user.email"))
        t.check("the neutral name and address are in this repository", who == NEUTRAL, who)
        home = (t.folder / "gitconfig").read_text(encoding="utf-8")
        t.check("setup wrote no name into the settings of the whole computer", "[user]" not in home, home)

    def look_only(self) -> None:
        """setup --check on a finished install."""
        r = setup(self.t, self.vault, "--check", want=None)
        self.t.check("--check on a finished install ends with exit 0", r.code == 0, r.code)
        self.t.check("--check has no finding on a hook's executable bit", "hook-not-executable" not in r.text)

    def second_setup(self) -> None:
        """A second run changes no file, no git config and no commit."""
        before = snapshot(self.t, self.vault)
        setup(self.t, self.vault)
        difference = changed(before, snapshot(self.t, self.vault))
        self.t.check("a second setup changes nothing", not difference, difference)

    def first_save(self) -> None:
        """An ordinary note goes into the commit, a local one does not."""
        t, vault = self.t, self.vault
        write(vault / "00-Inbox/first-note.md", note("First note", "Hello."))
        write(vault / "00-Inbox/local-note.md", note("Local note", SECRET, "privacy: local"))
        save(t, vault, "first notes")
        saved = t.git_list(vault, "ls-tree", "-r", "--name-only", "HEAD")
        t.check("the ordinary note is in the commit", "00-Inbox/first-note.md" in saved)
        t.check("the note marked privacy: local is not in the commit", "00-Inbox/local-note.md" not in saved)

    def agent_start(self) -> None:
        """AI-Agent/vault-python, in git's own bash on Windows, takes the vault's Python and prints the state."""
        t, vault = self.t, self.vault
        shell = shell_beside(Path(t.git(vault, "--exec-path"))) if WINDOWS else "bash"
        unset = dict.fromkeys(("VAULT", "VAULT_PYTHON", "PYTHONPATH", "TIKTOKEN_CACHE_DIR"))
        r = t.run([shell, "-c", "AI-Agent/vault-python --env"], vault, **unset)
        said = dict(re.findall(r'(?m)^(\w+)="(.*)"\r?$', r.text))
        own = "/.venv/Scripts/python.exe" if WINDOWS else "/.venv/bin/python"
        t.check("vault-python takes the vault's own Python", said.get("python", "").endswith(own), r.text)
        named = said.get("VAULT", "")
        plain = not WINDOWS or re.match(r"[A-Za-z]:/", named)
        t.check("vault-python names the vault as this system does", named and plain and vault.samefile(named), named)
        if WINDOWS:
            cache = f"{t.env['LOCALAPPDATA']}/tiktoken".replace("\\", "/")
            have = said.get("TIKTOKEN_CACHE_DIR", "")
            t.check("vault-python uses the vocabulary that setup downloaded", have.lower() == cache.lower(), have)
        r = t.run([shell, "-c", "AI-Agent/vault-python AI-Agent/scripts/state.py"], vault, **unset)
        lines = r.text.splitlines()
        warned = [line for line in lines if line.startswith("vault-python:")]
        t.check("vault-python has nothing to warn of", not warned, warned)
        head = [line for line in lines if line.startswith("head\t")]
        t.check("the state shows the last commit", head and "unavailable" not in head[0], head)
        t.check(f"the state prints its git part and {CLEAR}", {"## git (last 7 days)", CLEAR} <= set(lines))

    def faulty_note(self) -> None:
        """The hook refuses a note whose frontmatter breaks the rules, and names it. The rules leave 00-Inbox out."""
        t, vault, rel = self.t, self.vault, "02-Areas/faulty-note.md"
        head = t.git(vault, "rev-parse", "HEAD")
        write(vault / rel, note("Faulty note", "Text.").replace("created: 2026-01-01", "created: not-a-date"))
        t.git(vault, "add", "--", rel)
        r = t.run(["git", "commit", "-m", "a faulty note"], vault, want=None)
        named = [line for line in r.text.splitlines() if "FM-" in line and rel in line]
        t.check("the hook refuses the faulty note", r.code != 0 and t.git(vault, "rev-parse", "HEAD") == head, r.code)
        t.check("the hook's finding names the faulty note", named)
        t.git(vault, "rm", "-q", "-f", "--", rel)

    def push_nowhere(self) -> None:
        """Until the member names a backup repository, a plain push has nowhere to go."""
        t, vault = self.t, self.vault
        t.check("the public repository is no origin", "origin" not in t.git(vault, "remote").split())
        r = t.run(["git", "push"], vault, want=None)
        t.check("a plain git push has nowhere to go", r.code != 0, r.code)
        if self.clone:
            r = t.run(["git", "push", "--set-upstream", "upstream", "main"], vault, want=None)
            t.check("the line that git suggests leads nowhere", r.code != 0, r.code)
            now = t.git(self.public, "rev-parse", "refs/heads/main")
            t.check("the public repository has the same commit as before the pushes", now == self.public_head)

    def end_state(self) -> None:
        """One file that has to be the same from every source. It holds no number of commits: a clone brings history."""
        t, vault = self.t, self.vault
        listed = [line.split(None, 3) for line in t.git_list(vault, "ls-files", "-s")]
        files = json.loads((vault / "release_manifest.json").read_text(encoding="utf-8"))["files"]
        marked = {rel for rel, entry in files.items() if entry.get("mode") == "755"}
        saved = t.git_list(vault, "ls-tree", "-r", "--name-only", "HEAD")
        state = {
            "version": version_of(vault),
            "manifest is the release's": manifest_of(vault) == manifest_of(self.args.expect),
            "commit check": t.git(vault, "config", "--get", "core.hooksPath"),
            "executable files": sorted(marked & {row[3] for row in listed if row[0] == "100755"}),
            "the first note is saved": bool(t.git(vault, "ls-tree", "HEAD", "00-Inbox/first-note.md")),
            "origin": "origin" in t.git(vault, "remote").split(),
            "copies for the first update": t.git_list(
                vault, "ls-tree", "-r", "--name-only", "HEAD", ".vault-release/base/"
            ),
            "git's name": [t.git(vault, "config", "--get", key) for key in ("user.name", "user.email")],
            "unsaved": t.git(vault, "status", "--short"),
            "files of the last version": [rel for rel in saved if rel not in (NOT_IN_THE_ZIP, KEPT_OUT_OF_A_ZIP_VAULT)],
        }
        t.check("the copies for the first update are saved", state["copies for the first update"])
        # the same on every system and from every source, so a difference shows without the three files side by side
        t.check("the commit check is on", state["commit check"] == ".githooks", state["commit check"])
        t.check("there is no origin", not state["origin"])
        t.check("git's name is still the neutral one", tuple(state["git's name"]) == NEUTRAL, state["git's name"])
        wanted = t.git_list(self.args.tree, "ls-tree", "-r", "--name-only", "HEAD")
        other = saved_otherwise(wanted, saved, files, self.args.source)
        t.check("the last version holds the files of the release, and no other of them", not other, other[:20])
        if not self.clone:
            kept = KEPT_OUT_OF_A_ZIP_VAULT
            ignored = t.git(vault, "ls-files", "--others", "--ignored", "--exclude-standard", "--", kept)
            t.check(f"{kept} is on the disk and git ignores it", (vault / kept).is_file() and ignored == kept, ignored)
        lost = marked - set(state["executable files"])
        t.check("every file that the release marks may run", marked and not lost, lost)
        called = [log.name for log in self.tools.glob("*.log")]
        t.check("nothing called GitHub's program", not called, called)
        t.check("nothing is left unsaved", not state["unsaved"], state["unsaved"])
        if self.args.end_state:
            write(self.args.end_state, json.dumps(state, indent=1, ensure_ascii=False) + "\n")

    def first_update(self) -> None:
        """The first update keeps the member's line in a page and brings the release's line in the same page."""
        t, vault, new = self.t, self.vault, self.t.folder / "next"
        new.mkdir()
        before, python = version_of(vault), vault_python(vault)
        page = (vault / PAGE).read_bytes().decode("utf-8")
        first = page.splitlines(keepends=True)[0]
        write(vault / PAGE, page.replace(first, first + "\nA line the member adds.\n", 1))
        save(t, vault, "a line of the member")
        archive = next_version(t, self.args.tree, new, python, before, PAGE)
        engine = [python, "-B", "AI-Agent/scripts/upgrade_core.py", "--from", archive, "--yes"]
        r = t.run(engine, vault, VAULT=str(vault))
        t.check("the first update changed the version", version_of(vault) != before, r.text[-300:])
        lines = (vault / PAGE).read_text(encoding="utf-8").splitlines()
        both = {"A line the member adds.", "A line the next release adds."}
        t.check("the page has the member's line and the release's", both <= set(lines), both - set(lines))
        t.check("the first update raised no conflict", "CONFLICT" not in r.text)
        save(t, vault, "the first update")

    def connect(self) -> None:
        """setup --backup-remote, then a plain push."""
        t, vault = self.t, self.vault
        t.git(t.folder, "init", "-q", "--bare", "-b", "main", str(self.backup))
        if self.clone:  # `git remote get-url` would print the stand-in's path under the mapping
            before = t.git(vault, "config", "--get", "remote.upstream.url")
            t.check(f"`git config --get remote.upstream.url` is the public address: {before}", before == PUBLIC)
        setup(t, vault, "--backup-remote", self.backup.as_uri())
        t.run(["git", "push"], vault)
        pushed = t.git(self.backup, "rev-parse", "refs/heads/main")
        t.check("the plain git push reached the backup repository", pushed == t.git(vault, "rev-parse", "HEAD"))
        if self.clone:
            now = t.git(self.public, "rev-parse", "refs/heads/main")
            t.check("the public repository has the same commit as before", now == self.public_head)

    def fresh_clone(self) -> None:
        """What another machine would get."""
        fresh, files = in_remote(self.t, self.backup, "fresh")
        self.t.check("the fresh clone holds the ordinary note", "00-Inbox/first-note.md" in files)
        stayed_here(self.t, self.vault, fresh, "00-Inbox/local-note.md")

    def move(self) -> None:
        """The folder gets another name with a space: --check names the runtime and --repair clears it."""
        t, moved = self.t, self.t.folder / "my moved vault"
        self.vault.rename(moved)
        r = setup(t, moved, "--check", want=None)
        t.check("--check names the runtime after the folder moved", "[runtime-broken]" in r.text)
        r = setup(t, moved, "--repair", want=None)
        t.check("--repair ends with exit 0", r.code == 0, r.code)
        r = setup(t, moved, "--check", want=None)
        t.check("--repair cleared the runtime's finding", r.code == 0 and "[runtime-" not in r.text)


# ---- an update from a published release ------------------------------------------------------------------------------


def _safe(url: str) -> bool:
    """HTTPS, or this machine itself, where the tests serve a stand-in."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "127.0.0.1")


def fetch(t: Trial, url: str, target: Path) -> None:
    """Download one file, with no token and no gh."""
    if not _safe(url):
        raise TrialError(f"not an https address: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "stratum-member-trial"})
    try:
        with urllib.request.urlopen(request, timeout=120) as answer:
            if not _safe(answer.geturl()):
                raise TrialError(f"{url} was sent on to an address that is not https")
            target.write_bytes(answer.read())
    except urllib.error.URLError as e:
        raise TrialError(f"{url} was not downloaded: {e}") from e
    t.say(f"downloaded {url} ({target.stat().st_size} bytes)")


def verify(t: Trial, archive: Path, sums: Path) -> None:
    """The archive has the checksum that the release publishes for it."""
    listed = dict(reversed(line.split(None, 1)) for line in sums.read_text(encoding="utf-8").splitlines() if line)
    have = hashlib.sha256(archive.read_bytes()).hexdigest()
    if listed.get(archive.name) != have:
        raise TrialError(f"the checksum of {archive.name} is {have}, not {listed.get(archive.name)}")
    t.say(f"checksum matched: {archive.name} {have}")


def index_list(t: Trial, vault: Path, *args: str) -> dict[str, str]:
    """{path: object} of a commit or of the index, without the update's own folder."""
    pairs = (line.split(" ", 1) for line in t.git_list(vault, *args, "--format=%(objectname) %(path)"))
    return {path: sha for sha, path in pairs if not path.startswith(".vault-release/")}


class Update:
    """A member of a published release updates to this tree, and takes the update back."""

    def __init__(self, t: Trial, args: argparse.Namespace) -> None:
        self.t, self.args = t, args
        self.old, self.new = t.folder / "old", t.folder / "new"
        self.vault, self.remote = t.folder / "vault", t.folder / "backup.git"
        self.before = self.after = self.saved = ""
        self.backups: set[Path] = set()

    def run(self) -> None:
        """Every stage in order."""
        t, got, had = self.t, "get the published release", "install the published release"
        t.stage(got, self.download)
        t.stage(had, self.install, (got,))
        t.stage("the member's notes", self.first_notes, (had,))
        t.stage("pack this tree", self.pack, (had,))
        t.stage("the update", self.update, ("the member's notes", "pack this tree"))
        t.stage("save after the update", self.save_after, ("the update",))
        t.stage("push after the update", self.push_after, ("save after the update",))
        t.stage("undo the update", self.undo, ("the update",))

    def download(self) -> None:
        """The two published files, checked against each other."""
        self.old.mkdir()
        for name in ("SHA256SUMS", "full.zip"):
            fetch(self.t, f"{self.args.release_url}/{self.args.from_release}/{name}", self.old / name)
        verify(self.t, self.old / "full.zip", self.old / "SHA256SUMS")

    def install(self) -> None:
        """As that release's guide said: unpack, a repository, a first commit, setup."""
        t, vault = self.t, self.vault
        unpack(self.old / "full.zip", vault)
        self.before = version_of(vault)
        published = self.args.from_release.lstrip("v")
        t.check(f"the version before the update is the published one, {published}", self.before == published)
        t.git(vault, "init", "-q", "-b", "main")
        t.git(vault, "config", "user.name", IDENTITY[0])
        t.git(vault, "config", "user.email", IDENTITY[1])
        t.git(vault, "add", "-A")
        t.git(vault, "commit", "-q", "-m", "the release as installed")
        t.say(f"setup command: {' '.join(SETUP)}")
        # beta.12's setup.cmd fails under PowerShell 7, which these jobs run in; this tree's gets the variable as it is
        t.run(SETUP, vault, **{k: None for k in t.env if k.upper() == "PSMODULEPATH"})

    def first_notes(self) -> None:
        """An ordinary and a private note, two lines in the release's own files, and a push."""
        t, vault = self.t, self.vault
        write(vault / "00-Inbox/ordinary-note.md", note("Ordinary note", "Hello."))
        write(vault / "00-Inbox/private-one.md", note("Private note one", "Mine.", "privacy: private"))
        for name, line in (("README.md", "\nA line the member adds.\n"), (".gitignore", "\nmy-private/\n")):
            write(vault / name, (vault / name).read_bytes().decode("utf-8") + line)
        save(t, vault, "member notes")
        t.git(t.folder, "init", "-q", "--bare", "-b", "main", str(self.remote))
        t.git(vault, "remote", "add", "origin", self.remote.as_uri())
        t.run(["git", "push", "-u", "origin", "main"], vault)

    def pack(self) -> None:
        """The archive of this tree; with the published version still in it, a copy with the next version."""
        t = self.t
        self.new.mkdir()
        archive = Path(self.args.archive).resolve() if self.args.archive else None
        if archive is None:
            archive = next_version(t, self.args.tree, self.new, vault_python(self.vault), self.before)
        self.args.archive = str(archive)
        unpack(archive, self.new / "release")
        t.say(f"the archive to update to is {version_of(self.new / 'release')}")

    def update(self) -> None:
        """The vault's own engine, on the member's vault."""
        t, vault = self.t, self.vault
        folder = vault / ".vault-release/backups"
        there = set(folder.glob("*.zip"))
        engine = [vault_python(vault), "-B", "AI-Agent/scripts/upgrade_core.py", "--from", self.args.archive, "--yes"]
        r = t.run(engine, vault, VAULT=str(vault))
        self.backups = set(folder.glob("*.zip")) - there
        self.after = version_of(vault)
        t.check(f"the update changed the version {self.before}", self.after != self.before, r.text[-300:])
        same_release(t, vault, self.new / "release", "after the update")
        t.check("the update ended with GATE CLEAR", "UPGRADE verify: GATE CLEAR" in r.text)
        t.check("the update raised no conflict", "CONFLICT" not in r.text)
        readme = (vault / "README.md").read_text(encoding="utf-8")
        ignored = (vault / ".gitignore").read_text(encoding="utf-8").splitlines()
        t.check("the member's lines are kept", "A line the member adds." in readme and "my-private/" in ignored)

    def save_after(self) -> None:
        """The update and new notes go through the new hook."""
        t, vault = self.t, self.vault
        self.saved = t.git(vault, "rev-parse", "HEAD")
        hook = ".githooks/pre-commit"
        same = (vault / hook).read_bytes() == (self.new / "release" / hook).read_bytes()
        t.check("the hook is the new release's", same)
        write(vault / "00-Inbox/private-two.md", note("Private note two", "Mine too.", "privacy: private"))
        write(vault / "00-Inbox/local-note.md", note("Local note", SECRET, "privacy: local"))
        save(t, vault, "the update and two notes")

    def push_after(self) -> None:
        """No upload stops, both private notes arrive, and the local one does not."""
        t = self.t
        r = t.run(["git", "push"], self.vault, want=None)
        t.check("the push after the update was not refused", r.code == 0, r.text[-400:])
        fresh, files = in_remote(t, self.remote, "fresh")
        for name in ("ordinary-note", "private-one", "private-two"):
            t.check(f"{name}.md is in a fresh clone of the remote", f"00-Inbox/{name}.md" in files)
        stayed_here(t, self.vault, fresh, "00-Inbox/local-note.md")

    def _backup_order(self) -> list[Path]:
        """The update's backups in the order to restore: the notes' (it goes back to the new version), then the rest."""

        def goes_back_to(path: Path) -> str:
            with zipfile.ZipFile(path) as z:
                return json.loads(z.read("backup.json").decode("utf-8")).get("version_before", "")

        order = sorted(self.backups, key=lambda p: goes_back_to(p) == self.before)
        if not order or goes_back_to(order[-1]) != self.before:
            raise TrialError(f"no backup of the update goes back to {self.before}: {[p.name for p in order]}")
        return order

    def undo(self) -> None:
        """The backups give back the bytes from before the update."""
        t, vault = self.t, self.vault
        base = self.saved or t.git(vault, "rev-parse", "HEAD")
        for backup in self._backup_order():
            restore = [vault_python(vault), "-B", "AI-Agent/scripts/restore_pre_upgrade.py", "--from", str(backup)]
            t.run([*restore, "--yes"], vault, VAULT=str(vault))
        t.git(vault, "add", "-A")  # compare the index: a file on disk may differ in its mode alone
        wanted = index_list(t, vault, "ls-tree", "-r", base)
        have = index_list(t, vault, "ls-files")
        later = {"00-Inbox/private-two.md", "00-Inbox/local-note.md"}  # written after the update
        difference = [p for p in changed(wanted, have) if p not in later]
        t.check(
            f"the undo gave back all {len(wanted)} files as they were before the update", not difference, difference
        )
        t.check(f"the version is {self.before} again", version_of(vault) == self.before)


# ---- the command -----------------------------------------------------------------------------------------------------


def _start(args: argparse.Namespace) -> str:
    """Why the trial cannot start, "" when it can."""
    for name in NOT_A_MEMBERS:
        if name in os.environ:
            return f"{name} is set: no member has it, and it would hide a fault"
        print(f"{name}: not set")
    uv = shutil.which("uv")
    if getattr(args, "install_tools", False) and uv:
        return f"uv is on PATH already ({uv}): this form shows setup's own way to uv"
    print(f"uv: {uv or 'not found'}")
    if args.command == "new-user" and args.source == "zip" and not args.archive:
        return "--source zip needs --archive"
    return ""


def _remove(folder: Path) -> None:
    """Remove the trial's folder, git's read-only files included."""

    def writable(func: Callable, path: str, _error: object) -> None:
        os.chmod(os.path.dirname(path), stat.S_IRWXU)
        os.chmod(path, stat.S_IRWXU)
        func(path)

    try:
        shutil.rmtree(folder, **{"onexc" if sys.version_info >= (3, 12) else "onerror": writable})
    except OSError as e:
        print(f"the trial's folder {folder} was not removed: {e}")


def parser() -> argparse.ArgumentParser:
    """The two trials and their options."""
    form = argparse.RawDescriptionHelpFormatter
    ap = argparse.ArgumentParser(prog="member_trial", description=__doc__, formatter_class=form)
    kinds = ap.add_subparsers(dest="command", required=True)
    new, update = kinds.add_parser("new-user"), kinds.add_parser("update")
    for each in (new, update):
        each.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[2], help="the checkout to try")
        each.add_argument("--archive", default="", help="a full.zip of this tree")
        each.add_argument(
            "--folder", type=Path, help="work in a new folder in this one (default: the temporary folder)"
        )
        each.add_argument("--keep", action="store_true", help="leave the trial's folder for a look")
    new.add_argument("--source", choices=["clone", "github-zip", "zip"], required=True)
    new.add_argument("--expect", type=Path, help="a folder with the release's VERSION and manifest (default: the tree)")
    new.add_argument("--install-tools", action="store_true", help="let setup install uv; for a runner without uv only")
    new.add_argument("--end-state", type=Path, help="write what the first hour left into this file")
    update.add_argument("--from-release", required=True, metavar="TAG", help="the published release to update from")
    update.add_argument("--release-url", default=RELEASES, help="where the releases are published")
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run one trial."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # a plain Windows console cannot print an Arabic path
    args = parser().parse_args(argv)
    print(f"MEMBER-TRIAL {args.command} on {sys.platform}, Python {sys.version.split()[0]}")
    reason = _start(args)
    if reason:
        print(f"member_trial: stopped: {reason}")
        return 2
    args.tree = args.tree.resolve()
    if args.command == "new-user":
        args.expect = (args.expect or args.tree).resolve()
        args.end_state = args.end_state and args.end_state.resolve()
    folder = Path(tempfile.mkdtemp(prefix="mt", dir=args.folder)).resolve()
    t = Trial(folder)
    try:
        (NewUser if args.command == "new-user" else Update)(t, args).run()
    finally:
        os.chdir(folder.parent)
        if args.keep:
            print(f"kept: {folder}")
        else:
            _remove(folder)
    return t.finish()


if __name__ == "__main__":
    sys.exit(main())
