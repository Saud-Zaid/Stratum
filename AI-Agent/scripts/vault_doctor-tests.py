#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests of vault_doctor.py and of the setup scripts that call it (SHW-T04).

Every run happens in a temporary folder on a small release fixture: a private PATH with a stub `uv`, a temporary file
as the global git config, and no network. The names C01 to C19 are the plan's acceptance conditions.

Four cases run at a time, and the lines come out in the order of `CASES` (SHW-T92). A case with several starting states
is one case for each state. One that replaces a function in this process stands in `ALONE` and runs after the others; a
case does not change the current folder or an environment value.

On Windows the cases that need the sandbox's own programs are not applicable, and each prints a SKIP line with its
reason. There the member trial of CI runs setup.cmd, and through it vault_doctor.py, on a real install."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import vault_doctor as D
from _vaultlib import rmtree_force, scrub_git_env

scrub_git_env()  # hook variables must not reach the temporary repositories

R: list[tuple[str, bool, object]] = []
TMPS: list[Path] = []
OWN = threading.local()  # the results of the case that this thread runs
WINDOWS = os.name == "nt"
NO_STUB = "the sandbox's uv and the runtime that it builds are shell scripts, which Windows cannot start"
NO_CLOSED_PATH = (
    "a member there runs setup.cmd, and the sh of Git for Windows adds its own folders to PATH, so setup.sh finds the "
    "real git and curl in place of the sandbox's and downloads uv"
)
PUBLIC = "https://github.com/Saud-Zaid/Stratum"
FORMS = (
    PUBLIC,
    PUBLIC + ".git",
    PUBLIC + "/",
    "git@github.com:Saud-Zaid/Stratum.git",
    "ssh://git@github.com/saud-zaid/stratum",
)
# the tools the shell script and the hooks of the fixture may call; nothing else is on PATH
TOOLS = ("sh", "git", "dirname", "uname", "mktemp", "rm", "cat", "chmod", "cut", "sha256sum", "mkdir", "cp")
HOOKS = (".githooks/pre-commit", ".githooks/pre-push", ".githooks/commit-msg")
EXECUTABLE = (*HOOKS, "AI-Agent/vault-python", "setup.sh")
TEAM = "- team mode (a team shares this vault, yes or no): yes\n"
OWNER = """# Owner

- name (what should I call you?): (ask)
- reply language (for example: English): (ask)
- backup remote (the private repository your vault pushes to, or none): (ask)
- update check (once a day, yes or no): no
"""
FAKE_VAULTLIB = """import os


def ensure_o200k_cache():
    return os.environ.get("FAKE_VOCAB", "1") == "1"
"""
# the runtime a stub `uv sync` builds: a python that accepts the smoke import, and one installed command whose first
# lines name the folder the runtime was built in, as a real one does
BUILD_VENV = """
import os, shlex, shutil, sys
from pathlib import Path


def build(root):
    venv = Path(root).resolve() / ".venv"
    shutil.rmtree(venv, ignore_errors=True)
    scripts = venv / ("Scripts" if os.environ.get("FAKE_WINDOWS") else "bin")
    scripts.mkdir(parents=True)
    win = scripts.name == "Scripts"
    python = scripts / ("python.exe" if win else "python")
    python.write_text(
        '#!/bin/sh\\ncase "$*" in *stratum_cli*) exit 0 ;; esac\\nexec ' + shlex.quote(sys.executable) + ' "$@"\\n'
    )
    command = scripts / ("stratum-state.exe" if win else "stratum-state")
    command.write_text("#!/bin/sh\\nexec " + shlex.quote(str(python)) + " -c pass\\n")
    python.chmod(0o755)
    command.chmod(0o755)
    (venv / ".gitignore").write_text("*\\n")
"""
STUB_UV = """import os, sys
sys.path.insert(0, {lib!r})
from build_venv import build

args = sys.argv[1:]
log = os.environ.get("UV_STUB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(" ".join(args) + "\\n")
if "find" in args:
    if os.environ.get("UV_STUB_NO_PYTHON"):
        sys.exit(2)
    print(sys.executable)
elif "sync" in args and "--check" in args:
    # the look, as uv's own: it writes nothing and ends with 0 only for a whole runtime
    scripts = os.path.join(".venv", "Scripts" if os.environ.get("FAKE_WINDOWS") else "bin")
    suffix = ".exe" if os.environ.get("FAKE_WINDOWS") else ""
    whole = all(os.path.isfile(os.path.join(scripts, name + suffix)) for name in ("python", "stratum-state"))
    sys.exit(0 if whole and not os.environ.get("UV_STUB_FAIL") else 1)
elif "sync" in args:
    if os.environ.get("UV_STUB_FAIL"):
        sys.exit(1)
    build(os.getcwd())
elif "run" in args:
    script = next(i for i, a in enumerate(args) if a.endswith(".py"))
    os.execv(sys.executable, [sys.executable, *args[script:]])
"""


class NotApplicable(Exception):
    """This system cannot do the rest of the case; the text is the reason."""


def ok(name: str, cond: object, got: object = "") -> None:
    getattr(OWN, "results", R).append((name, bool(cond), got))


def temp() -> Path:
    d = Path(tempfile.mkdtemp(prefix="vdoc-"))
    TMPS.append(d)
    return d


def put(path: Path, text: str, mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")  # as the release and git write every file, also on Windows
    path.chmod(mode)
    return path


# a stub hook that calls the privacy step in the sure form; the command itself does nothing
STEP = '#!/bin/sh\n"$(command -v true)" AI-Agent/scripts/privacy_local.py {} || exit 1\n'
# the same for the step of git_rules.py that `commit-msg` has beside it
RULE_STEP = '"$(command -v true)" AI-Agent/scripts/git_rules.py message || exit 1\n'


class Box:
    """One sandbox: a home, a global git config, a private PATH with a stub uv, and the release fixture."""

    def __init__(self) -> None:
        self.dir = temp()
        self.home = self.dir / "home"
        self.bin = self.dir / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.config = put(self.home / "gitconfig", "")
        for tool in TOOLS:
            if shutil.which(tool):
                (self.bin / tool).symlink_to(shutil.which(tool))
        lib = self.dir / "lib"
        put(lib / "build_venv.py", BUILD_VENV)
        put(lib / "uv.py", STUB_UV.format(lib=str(lib)))
        # a shebang cannot name a path with a space, and the vault's own interpreter may have one
        stub = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(lib / "uv.py"))} "$@"\n'
        put(self.bin / "uv", stub, 0o755)
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "TMPDIR": tempfile.gettempdir(),
            "STRATUM_SKIP_NET": "1",
            "LC_ALL": "C.UTF-8",
        }

    def run(self, args: list, cwd: Path, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(a) for a in args],
            cwd=cwd,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=300,
            check=False,
        )

    def git(self, cwd: Path, *args: str) -> str:
        r = self.run(["git", *args], cwd)
        if r.returncode:
            raise AssertionError(f"git {args}: {r.stderr}")
        return r.stdout.strip()

    def files(self) -> dict[str, str]:
        """The release fixture: {path: text}."""
        out = {
            "setup.cmd": "@echo off\n",
            "uv.lock": "lock\n",
            ".python-version": "3.13\n",
            ".gitignore": "__pycache__/\n.venv/\n.vault-release/base/\n.vault-release/installed.json\n",
            "AI-Agent/owner.md": OWNER,
            "AI-Agent/vault-python": "#!/bin/sh\n",
            "AI-Agent/scripts/_vaultlib.py": FAKE_VAULTLIB,
            "notes/start.md": "# Start\n",
            ".githooks/pre-commit": STEP.format("--staged") + 'echo ran >> "$(git rev-parse --git-dir)/hook-ran"\n',
            ".githooks/pre-push": STEP.format("push-check"),
            ".githooks/commit-msg": STEP.format("message") + RULE_STEP,
            ".githooks/stratum-hooklib.sh": "stratum_guard_old_push() { :; }\n",
        }
        for name in ("setup.sh", "setup.ps1"):
            out[name] = (ROOT / name).read_text(encoding="utf-8")
        listed = "AI-Agent/config/setup-downloads.txt"
        out[listed] = (ROOT / listed).read_text(encoding="utf-8")
        for name in (
            "vault_doctor.py",
            "vault_backup.py",
            "vault_remotes.py",
            "install_plugins.py",
            "owner_settings.py",
            "privacy_local.py",
            "who_changed.py",
        ):
            out[f"AI-Agent/scripts/{name}"] = (HERE / name).read_text(encoding="utf-8")
        return out

    def unpack(self, name: str = "vault", inside: Path | None = None) -> Path:
        """The fixture as a zip extraction leaves it: every mode 0644, no repository."""
        vault = (inside or self.dir) / name
        files = self.files()
        listed = {
            rel: {"sha256": hashlib.sha256(text.encode()).hexdigest(), "policy": "replace"}
            | ({"mode": "755"} if rel in EXECUTABLE else {})
            for rel, text in files.items()
        }
        files["release_manifest.json"] = json.dumps({"version": "9.9.9", "files": listed}, indent=2) + "\n"
        files[".vault-release/installed.json"] = '{"version": "9.9.9"}\n'
        files[".vault-release/base/AI-Agent/owner.md"] = OWNER
        for rel, text in files.items():
            put(vault / rel, text)
        return vault

    def reference(self) -> tuple[str, str]:
        """(tree, staged list) of the repository the export builds: all files, the 755 bits, the two seeds."""
        ref = self.unpack("reference")
        self.git(ref, "init", "-q")
        self.git(ref, "add", "-A")
        self.git(ref, "update-index", "--chmod=+x", *EXECUTABLE)
        self.git(ref, "add", "-f", "--", ".vault-release/installed.json", ".vault-release/base")
        return self.git(ref, "write-tree"), self.git(ref, "ls-files", "-s")

    def healthy(self, name: str = "vault") -> Path:
        """A finished install, made by hand so that the tool is tested apart from the setup script."""
        vault = self.unpack(name)
        for rel in EXECUTABLE:
            (vault / rel).chmod(0o755)
        self.git(vault, "init", "-q", "-b", "main")
        self.git(vault, "config", "user.name", "A Member")
        self.git(vault, "config", "user.email", "member@example.org")
        self.git(vault, "add", "-A")
        self.git(vault, "commit", "-q", "-m", "first")
        self.git(vault, "config", "core.hooksPath", ".githooks")
        self.build(vault)
        return vault

    def build(self, vault: Path, **env: str) -> None:
        if WINDOWS:
            raise NotApplicable(NO_STUB)
        r = self.run([self.bin / "uv", "sync"], vault, **env)
        if r.returncode:
            raise AssertionError(r.stderr)
        digest = hashlib.sha256((vault / "uv.lock").read_bytes()).hexdigest()
        put(vault / ".venv/.stratum-lock-sha256", digest)

    def doctor(self, vault: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
        return self.run([sys.executable, vault / "AI-Agent/scripts/vault_doctor.py", *args], vault, **env)

    def findings(self, vault: Path, **env: str) -> dict[str, dict]:
        r = self.doctor(vault, "--check", "--json", **env)
        try:
            return {f["id"]: f for f in json.loads(r.stdout)["findings"]}
        except (ValueError, KeyError) as e:
            raise AssertionError(f"no findings: {r.stdout[-300:]} {r.stderr[-600:]}") from e


BASE = {"place-temporary", "owner-ask"}


def snapshot(vault: Path, box: Box) -> tuple:
    files = {p.relative_to(vault).as_posix(): p.read_bytes() for p in sorted(vault.rglob("*")) if p.is_file()}
    return files, box.git(vault, "config", "--list", "--local")


# ---- C01: a healthy new install ------------------------------------------------------------------------------------


def c01() -> None:
    box = Box()
    vault = box.healthy()
    before = snapshot(vault, box)
    r = box.doctor(vault, "--check")
    lines = r.stdout.splitlines()
    ok(
        "C01-a-healthy-install-prints-the-place-warn-the-owner-note-and-the-summary-only",
        r.returncode == 0
        and len(lines) == 5
        and lines[0].startswith("WARN [place-temporary]")
        and lines[2].startswith("NOTE [owner-ask]")
        and ": 3." in lines[2]
        and lines[1].strip().startswith("fix:")
        and lines[4] == "VAULT-DOCTOR 0 stop, 1 warn, 1 note",
        (r.returncode, lines, r.stderr[-400:]),
    )
    ok("C01-check-writes-nothing", snapshot(vault, box) == before, "files or config changed")


# ---- C03 and C04: one planted fault gives one finding, and its fix line clears it ------------------------------------


def old_git(box: Box) -> str:
    """A PATH whose git says it is 2.20 and is the real one for everything else."""
    stub = temp()
    real = shutil.which("git")
    put(
        stub / "git",
        f'#!/bin/sh\ncase " $* " in *" --version "*) echo "git version 2.20.1"; exit 0 ;; esac\nexec {real} "$@"\n',
        0o755,
    )
    return f"{stub}{os.pathsep}{box.bin}"


def no_repository(box: Box, vault: Path) -> Path:
    rmtree_force(vault / ".git")
    return vault


def nested(box: Box, vault: Path) -> Path:
    outer = vault.parent / "outer"
    outer.mkdir()
    box.git(outer, "init", "-q", "-b", "main")
    moved = outer / vault.name
    vault.rename(moved)
    rmtree_force(moved / ".git")
    box.build(moved)
    return moved


def no_identity_no_commit(box: Box, vault: Path) -> Path:
    rmtree_force(vault / ".git")
    box.git(vault, "init", "-q", "-b", "main")
    box.git(vault, "config", "core.hooksPath", ".githooks")
    return vault


def no_identity(box: Box, vault: Path) -> Path:
    box.git(vault, "config", "--unset", "user.name")
    box.git(vault, "config", "--unset", "user.email")
    return vault


def origin(url: str) -> Callable[[Box, Path], Path]:
    def plant(box: Box, vault: Path) -> Path:
        box.git(vault, "remote", "add", "origin", url)
        return vault

    return plant


def no_venv(box: Box, vault: Path) -> Path:
    shutil.rmtree(vault / ".venv")
    return vault


def dead_python(box: Box, vault: Path) -> Path:
    python = vault / ".venv/bin/python"
    python.unlink()
    python.symlink_to(vault / "nowhere/python3")
    return vault


def moved(box: Box, vault: Path) -> Path:
    other = vault.parent / f"{vault.name} moved"
    vault.rename(other)
    return other


def older_lock(box: Box, vault: Path) -> Path:
    put(vault / ".venv/.stratum-lock-sha256", "0" * 64)
    return vault


def no_hooks_path(box: Box, vault: Path) -> Path:
    box.git(vault, "config", "--unset", "core.hooksPath")
    return vault


def no_hook_bit(box: Box, vault: Path) -> Path:
    (vault / ".githooks/pre-commit").chmod(0o644)
    return vault


def no_message_hook_bit(box: Box, vault: Path) -> Path:
    (vault / ".githooks/commit-msg").chmod(0o644)
    return vault


UNSURE = "#!/bin/sh\nif true; then AI-Agent/vault-python AI-Agent/scripts/privacy_local.py --staged; fi\n"
OLD_HOOK = "#!/bin/sh\n# my own line\nexit 0\n"


def edited(*names: str, parked: bool = True, text: str = OLD_HOOK) -> Callable[[Box, Path], Path]:
    """The member's own file for these hooks, and the release's one where an update puts it aside."""

    def plant(box: Box, vault: Path) -> Path:
        for name in names:
            file = vault / ".githooks" / name
            if parked:
                put(vault / ".vault-release/conflicts/.githooks" / f"{name}.upstream", file.read_text())
            put(file, text, file.stat().st_mode & 0o777)
        return vault

    return plant


# (case, plant, finding id, level, word of its fix line)
FAULTS = (
    ("no-repository", no_repository, "repository-missing", "stop", "setup.sh"),
    ("inside-another-repository", nested, "repository-nested", "stop", "init -b main"),
    ("no-identity-and-no-commit", no_identity_no_commit, "identity-missing", "stop", "config user.email"),
    ("no-identity-with-commits", no_identity, "identity-missing", "warn", "config user.name"),
    *((f"origin-public-{n}", origin(url), "origin-public", "warn", "--backup-remote") for n, url in enumerate(FORMS)),
    ("no-venv", no_venv, "runtime-missing", "warn", "setup.sh"),
    ("dead-interpreter", dead_python, "runtime-broken", "warn", "--repair"),
    ("command-fails-after-a-move", moved, "runtime-broken", "warn", "--repair"),
    ("runtime-older-than-the-lock", older_lock, "runtime-old", "note", "setup.sh"),
    ("hooks-path-unset", no_hooks_path, "hooks-off", "stop", "core.hooksPath"),
    ("hook-without-its-bit", no_hook_bit, "hook-not-executable", "stop", "chmod +x"),
    ("old-commit-hook", edited("pre-commit"), "hooks-old", "stop", ".githooks/pre-commit.own"),
    ("old-hooks-and-library", edited("pre-commit", "pre-push", "stratum-hooklib.sh"), "hooks-old", "stop", "chmod +x"),
    ("message-hook-without-its-bit", no_message_hook_bit, "hook-not-executable", "stop", ".githooks/commit-msg"),
)


def c03(case: str, plant: Callable, fid: str, level: str, word: str) -> None:
    box = Box()
    vault = plant(box, box.healthy())
    found = box.findings(vault)
    f = found.get(fid, {})
    ok(
        f"C03-{case}-gives-one-new-finding",
        set(found) - BASE == {fid} and f.get("level") == level and word in f.get("fix", ""),
        found,
    )


def c03_old_git() -> None:
    box = Box()
    vault = box.healthy()
    found = box.findings(vault, PATH=old_git(box))
    ok(
        "C03-git-2.20-gives-one-new-finding",
        set(found) - BASE == {"git-old"} and found["git-old"]["level"] == "stop" and found["git-old"]["fix"],
        found,
    )


def c26_windows_form() -> None:
    box = Box()
    vault = edited("pre-commit")(box, box.unpack("My Vault"))
    lines = D.new_hooks_line(vault, "windows", {"pre-commit": "no"})
    want = (
        "Set-Location -LiteralPath '",
        "; Copy-Item -LiteralPath .vault-release/conflicts/.githooks/pre-commit.upstr",
    )
    ok("C26-windows-has-its-own-form", all(w in lines for w in want) and "chmod" not in lines, lines)


def c26_old_hooks() -> None:
    """hooks-old: what it says, the order of its line, and the two cases with no command."""
    box = Box()
    vault = edited("pre-commit", "pre-push", "stratum-hooklib.sh")(box, box.healthy("My Vault"))
    found = box.findings(vault).get("hooks-old", {"fix": "", "message": ""})
    fix, message = found["fix"], found["message"]
    order = [fix.find(f"{n}.upstream .githooks/{n}") for n in ("stratum-hooklib.sh", "pre-commit", "pre-push")]
    ok("C26-the-library-comes-first", -1 not in order and order == sorted(order), fix)
    parts = ("can go up", ".githooks/pre-commit, .githooks/pre-push are", "Nothing is lost", "went up before")
    at = [message.find(p) for p in parts]
    ok("C26-the-parts-in-their-order", -1 not in at and at == sorted(at) and "commit-msg" not in message, message)
    box.run(["sh", "-c", fix], box.dir)
    own = (vault / ".githooks/pre-commit.own").read_text()
    runs = [os.access(vault / ".githooks" / n, os.X_OK) for n in ("pre-commit", "pre-push", "commit-msg")]
    ok("C26-own-lines-are-kept-and-each-hook-runs", own == OLD_HOOK and all(runs), (own, runs))
    edited("pre-commit")(box, vault)
    line = box.findings(vault)["hooks-old"]["fix"]
    ok("C26-a-second-copy-gets-another-name", "pre-commit.own-2" in line, line)
    for case, plant, level in (
        ("no-parked-file", edited("pre-commit", parked=False), "stop"),
        ("a-parked-file-of-an-older-release", edited("pre-commit", parked=False), "stop"),
        ("a-call-that-may-not-stop", edited("pre-commit", parked=False, text=UNSURE), "warn"),
    ):
        vault = plant(box, box.healthy(case))
        if "older" in case:
            put(vault / ".vault-release/conflicts/.githooks/pre-commit.upstream", OLD_HOOK)
        f = box.findings(vault).get("hooks-old", {})
        ok(f"C26-{case}", f.get("level") == level and "full.zip" in f.get("fix", ""), f)
    vault = box.healthy("gone")
    (vault / ".githooks/commit-msg").unlink()
    f = box.findings(vault).get("hooks-old", {})
    ok("C26-a-missing-hook-counts", f.get("level") == "stop" and ".githooks/commit-msg is" in f.get("message", ""), f)


def c33_message_rule() -> None:
    """message-rule-missing: a finding of its own for a `commit-msg` that lacks the step of git_rules.py (SHW-T44).
    The note `hooks-other` (SHW-T61) stands beside it, because such a file is not this release's."""
    box = Box()
    vault = box.healthy()
    hook = vault / ".githooks/commit-msg"
    source = ROOT / "AI-Agent/release-overlay/.githooks/commit-msg"  # only the vault that builds the release has it
    if source.is_file():
        ok("C33-the-releases-own-hook-has-the-step", bool(D.MESSAGE_STEP.search(source.read_text(encoding="utf-8"))))
    older = STEP.format("message") + "exit 0\n"
    put(hook, older, 0o755)
    found = box.findings(vault)
    f = found.get("message-rule-missing", {"fix": "", "message": ""})
    alone = set(found) - BASE == {"message-rule-missing", "hooks-other"}
    ok("C33-a-finding-of-its-own-at-warn", alone and f.get("level") == "warn", found)
    ok("C33-it-names-the-file-and-the-line", ".githooks/commit-msg" in f["message"] and D.MESSAGE_LINE in f["fix"], f)
    ok("C33-it-says-nothing-of-private-notes", "privacy" not in f["message"] and "go up" not in f["message"], f)
    put(hook, older.replace("exit 0\n", f"# {D.MESSAGE_LINE}\nexit 0\n"), 0o755)
    ok("C33-a-comment-is-no-step", "message-rule-missing" in box.findings(vault))
    put(hook, older.replace("exit 0\n", f"{D.MESSAGE_LINE}\nexit 0\n"), 0o755)
    ok("C33-the-line-it-gives-ends-it", set(box.findings(vault)) - BASE == {"hooks-other"}, box.findings(vault))
    put(hook, OLD_HOOK, 0o755)
    ok("C33-hooks-old-speaks-alone", set(box.findings(vault)) - BASE == {"hooks-old"}, box.findings(vault))


def as_who(box: Box, vault: Path, name: str, email: str) -> Path:
    box.git(vault, "config", "user.name", name)
    box.git(vault, "config", "user.email", email)
    return vault


def recording_gh(box: Box) -> Path:
    """A `gh` that is logged in and writes down each call; the file is there only once it was called."""
    log = box.dir / "gh-calls"
    says = '{"login": "Dee-Ash", "id": 77}'
    put(box.bin / "gh", f"#!/bin/sh\necho called >> {shlex.quote(str(log))}\necho {shlex.quote(says)}\n", 0o755)
    return log


def c34_who_the_versions_name() -> None:
    """identity-account (SHW-T95): the doctor names the faults that `--identity` names, and asks no gh."""
    box = Box()
    log = recording_gh(box)
    vault = origin("git@github.com:team/vault.git")(box, box.healthy("My Vault's $notes"))
    noreply = "5+other-login@users.noreply.github.com"
    shell = (HERE.parent / "vault-python").read_text(encoding="utf-8").splitlines()[0].split()[-1]  # where sh is dash,
    for case, who, settings, fault in (  # as on Debian, sh cannot read the wrapper
        ("the-neutral-identity", (NAME, MAIL), "", "only the neutral name"),
        ("a-typed-name-and-the-neutral-address", ("Sam", MAIL), "", "only the neutral name"),
        ("the-example", ("Your Name", "you@example.com"), "", "still the example"),
        ("another-login", ("Sam", noreply), "- github user: dee-ash\n", "names another login, @other-login"),
        ("neutral-and-local", (NAME, MAIL), "- identity_check: local\n", ""),
        ("neutral-and-no", (NAME, MAIL), "- identity_check: no\n", ""),
        ("a-private-address", ("Sam", "sam@example.org"), "", ""),
        ("the-same-login", ("Sam", noreply), "- github user: Other-Login\n", ""),
    ):
        as_who(box, vault, *who)
        put(vault / "AI-Agent/owner.md", OWNER + TEAM)
        put(vault / "AI-Agent/owner.local.md", settings)
        found = box.findings(vault)
        told = box.run([sys.executable, vault / "AI-Agent/scripts/who_changed.py", "--identity"], vault).stdout
        f = found.get("identity-account", {})
        same = fault in told and fault.lower() in f["message"].lower() if f else "Nothing to mend" in told
        ok(f"C34-{case}", same and bool(f) == bool(fault) and set(found) - BASE == ({f["id"]} if f else set()), found)
        if f:
            ok(f"C34-{case}-warns", f["level"] == "warn" and f["fix"].endswith("who_changed.py' --identity"), f)
            ok(f"C34-{case}-names-the-wrappers-own-shell", f["fix"].split()[0] == shell, (shell, f["fix"]))
    called = log.exists()  # by --identity above: the stand-in works
    log.unlink(missing_ok=True)
    as_who(box, vault, NAME, MAIL)
    put(vault / "AI-Agent/owner.local.md", "")
    box.doctor(vault, "--check")
    r = box.doctor(vault, "--finish")
    ok("C34-neither-check-nor-finish-asks-gh", called and not log.exists(), (called, r.stdout))
    ok("C34-finish-leaves-the-neutral-identity", own(box, vault) == (NAME, MAIL), own(box, vault))
    lines = D.identity_line(Path("C:/a $vault's"), "windows")
    ok("C34-windows-has-its-own-form", lines.startswith("& '") and "$vault''s" in lines and " sh " not in lines, lines)


def c34_a_vault_of_one_person() -> None:
    """Without team mode the doctor names no fault of the account, as in beta.15, also without the script."""
    box = Box()
    vault = origin("git@github.com:team/vault.git")(box, box.healthy())
    noreply = "5+other-login@users.noreply.github.com"
    for case, *who in (
        ("the-neutral-identity", NAME, MAIL),
        ("the-example", "Your Name", "you@example.com"),
        ("another-login", "Sam", noreply),
    ):
        as_who(box, vault, *who)
        for mode, settings in (("no-line", ""), ("no", TEAM.replace(": yes", ": no"))):
            put(vault / "AI-Agent/owner.md", OWNER + "- github user: dee-ash\n" + settings)
            found = box.findings(vault)
            ok(f"C34-alone-{case}-{mode}", not set(found) - BASE, found)
    (vault / "AI-Agent/scripts/who_changed.py").unlink()
    found = box.findings(vault)
    ok("C34-alone-without-the-script", not set(found) - BASE, found)


def c04(case: str, plant: Callable, fid: str) -> None:
    box = Box()
    vault = plant(box, box.healthy("My Vault's notes"))
    found = box.findings(vault)
    if fid not in found:
        ok(f"C04-{case}-fix-line-clears-it", False, found)
        return
    address = box.dir / "mine.git"
    box.git(box.dir, "init", "-q", "--bare", "-b", "main", str(address))
    fix = found[fid]["fix"].replace("<address>", shlex.quote(str(address)))
    r = box.run(["sh", "-c", fix], box.dir)
    where = moved_to(vault)
    after = box.findings(where)
    ok(f"C04-{case}-fix-line-clears-it", fid not in after, (fix, r.returncode, r.stdout[-300:], r.stderr[-300:]))


def c04_old_git() -> None:
    for system, word in (("linux", "apt-get"), ("macos", "brew"), ("windows", "winget")):
        f = D.check_git(system, (2, 20))
        ok(f"C04-git-update-line-for-{system}", f is not None and word in f.fix, f)


# ---- C61: a hook that is not this release's (SHW-T61) ---------------------------------------------------------------


def another_release(text: str) -> str:
    """The same file as another release had it: it still looks for local notes."""
    return text + "# another release\n"


def other_file(box: Box, vault: Path, name: str, parked: str = "") -> str:
    """Put another release's own file in place, and park a text; the release's own text comes back."""
    file = vault / ".githooks" / name
    text = file.read_text(encoding="utf-8")
    put(file, another_release(text), file.stat().st_mode & 0o777)
    if parked:
        put(vault / ".vault-release/conflicts/.githooks" / f"{name}.upstream", text if parked == "release" else parked)
    return text


def lists_61(vault: Path, name: str, in_record: str) -> None:
    """The record of an update that kept an edited file: another hash than the root's list has."""
    digest = hashlib.sha256(in_record.encode()).hexdigest()
    record = {"version": "9.9.9", "files": {f".githooks/{name}": digest}}
    put(vault / ".vault-release/installed.json", json.dumps(record))


def c61_four_roads() -> None:
    box = Box()
    copied = ".vault-release/conflicts/.githooks/pre-commit.upstream .githooks/pre-commit"
    for road, parked, record, word in (
        ("two-updates", "release", "", copied),
        ("an-undone-update", STEP.format("--staged") + "# a newer release\n", "newer", "full.zip"),
        ("nothing-parked", "", "older", "full.zip"),
        ("an-edit-after-an-update", STEP.format("--staged") + "# an older release\n", "", "full.zip"),
    ):
        for kind, text, fid, level in (("own", OLD_HOOK, "hooks-old", "stop"), ("other", "", "hooks-other", "note")):
            vault = box.healthy(f"{road}-{kind}")
            other_file(box, vault, "pre-commit", parked)
            if text:
                put(vault / ".githooks/pre-commit", text, 0o755)
            if record:
                lists_61(vault, "pre-commit", record)
            found = box.findings(vault)
            f = found.get(fid, {})
            good = set(found) - BASE == {fid} and f.get("level") == level and word in f.get("fix", "")
            named = ".vault-release/conflicts" in f.get("fix", "")
            ok(f"C61-{road}-{kind}-gives-{fid}", good and named == (word == copied), found)


def c61_note() -> None:
    box = Box()
    vault = box.healthy("My Vault")
    code = box.doctor(vault, "--check").returncode
    text = other_file(box, vault, "pre-commit", "release")
    r = box.doctor(vault, "--check")
    ok("C61-the-note-leaves-the-exit-code", r.returncode == code and "not of this release" in r.stdout, r.stdout)
    fix = box.findings(vault)["hooks-other"]["fix"]
    box.run(["sh", "-c", fix], box.dir)
    now, own = (put_text(vault / ".githooks" / n) for n in ("pre-commit", "pre-commit.own"))
    ok("C61-the-line-puts-it-in-place", (now, own) == (text, another_release(text)), (now, own, fix))
    ok("C61-and-the-finding-is-gone", set(box.findings(vault)) <= BASE, box.findings(vault))


def put_text(file: Path) -> str:
    return file.read_text(encoding="utf-8") if file.is_file() else ""


def c61_library() -> None:
    box = Box()
    vault = box.healthy("library")
    other_file(box, vault, "stratum-hooklib.sh", "release")
    edited("pre-commit")(box, vault)
    found = box.findings(vault)
    fix = found.get("hooks-old", {}).get("fix", "")
    at = [fix.find(f"{n}.upstream .githooks/{n}") for n in ("stratum-hooklib.sh", "pre-commit")]
    ok("C61-the-library-of-another-release-goes-first", -1 not in at and at == sorted(at), found)
    ok("C61-no-file-twice", all(fix.count(f"{n}.upstream") == 1 for n in ("stratum-hooklib.sh", "pre-commit")), fix)
    vault = box.healthy("library-alone")
    other_file(box, vault, "stratum-hooklib.sh", "release")
    found = box.findings(vault)
    f = found.get("hooks-other", {"fix": ""})
    ok("C61-the-library-alone", set(found) - BASE == {"hooks-other"} and "chmod" not in f["fix"], found)


def c61_one_finding() -> None:
    box = Box()
    vault = edited("pre-push")(box, box.healthy("both"))
    other_file(box, vault, "pre-commit", "release")
    found = box.findings(vault)
    f = found.get("hooks-old", {"fix": "", "message": ""})
    once = all(f["fix"].count(f"{n}.upstream") == 1 for n in ("pre-commit", "pre-push"))
    ok("C61-hooks-old-alone-and-its-line-has-both", set(found) - BASE == {"hooks-old"} and once, found)
    ok("C61-its-message-names-the-old-one-only", ".githooks/pre-push is" in f["message"], f)


def c61_nothing_to_compare() -> None:
    box = Box()
    vault = box.healthy("mother")
    text = other_file(box, vault, "pre-commit")
    put(vault / "AI-Agent/release-overlay/.githooks/pre-commit", text)
    ok("C61-none-in-the-mother-vault", "hooks-other" not in box.findings(vault), box.findings(vault))
    for case, listed in (("without-a-list", None), ("with-a-damaged-list", "{")):
        vault = box.healthy(case)
        other_file(box, vault, "pre-commit", "release")
        (vault / "release_manifest.json").unlink()
        if listed:
            put(vault / "release_manifest.json", listed)
        ok(f"C61-none-{case}", "hooks-other" not in box.findings(vault), box.findings(vault))


def c61_windows() -> None:
    box = Box()
    vault = box.healthy("windows")
    other_file(box, vault, "pre-commit", "release")
    f = hooks_as_windows(vault)
    good = f is not None and (f.id, f.level) == ("hooks-other", "note")
    ok("C61-windows-gets-a-line-for-powershell", good and f.fix.startswith("Set-Location -LiteralPath "), f)


def moved_to(vault: Path) -> Path:
    """The fixes change the folder in place: the vault is where it was."""
    return vault


# ---- C05: the place rules -------------------------------------------------------------------------------------------

WIN = r"C:\Users\x"
PLACES = (
    ("windows", WIN, [WIN + r"\AppData\Local\Temp"], WIN + r"\AppData\Local\Temp\v", "warn", "temporary"),
    ("windows", WIN, [], WIN + r"\OneDrive\v", "warn", "onedrive"),
    ("windows", WIN, [], WIN + r"\OneDrive - Acme\v", "warn", "onedrive"),
    ("windows", WIN, [], WIN + r"\iCloudDrive\v", "warn", "icloud"),
    ("windows", WIN, [], WIN + r"\Dropbox\v", "warn", "dropbox"),
    ("windows", WIN, [], WIN + r"\AppData\Roaming\v", "warn", "appdata"),
    ("macos", "/Users/x", ["/private/var/folders/ab/T"], "/private/var/folders/ab/T/v", "warn", "temporary"),
    ("macos", "/Users/x", [], "/Users/x/Library/CloudStorage/OneDrive-Personal/v", "warn", "onedrive"),
    ("macos", "/Users/x", [], "/Users/x/Library/Mobile Documents/com~apple~CloudDocs/v", "warn", "icloud"),
    ("macos", "/Users/x", [], "/Users/x/Library/CloudStorage/Dropbox/v", "warn", "dropbox"),
    ("macos", "/Users/x", [], "/Users/x/AppData/v", "warn", "appdata"),
    ("macos", "/Users/x", [], "/Users/x/Desktop/v", "note", "desktop"),
    ("macos", "/Users/x", [], "/Users/x/Documents/notes/v", "note", "desktop"),
    ("linux", "/home/x", ["/tmp"], "/tmp/v", "warn", "temporary"),
    ("linux", "/home/x", [], "/home/x/OneDrive/v", "warn", "onedrive"),
    ("linux", "/home/x", [], "/home/x/iCloudDrive/v", "warn", "icloud"),
    ("linux", "/home/x", [], "/home/x/Dropbox/v", "warn", "dropbox"),
    ("linux", "/home/x", [], "/mnt/c/Users/x/AppData/Local/v", "warn", "appdata"),
)


def c05() -> None:
    for system, home, temps, path, level, kind in PLACES:
        f = D.check_place(path, system, home, temps)
        fid = "place-cloud-folders" if kind == "desktop" else f"place-{kind}"
        ok(f"C05-{system}-{path}", f is not None and (f.id, f.level) == (fid, level), f)
    for system, home, path in (
        ("linux", "/home/x", "/home/x/vaults/v"),
        ("windows", WIN, WIN + r"\vaults\v"),
        ("macos", "/Users/x", "/Users/x/vaults/v"),
        ("linux", "/home/x", "/home/x/Documents/v"),
    ):
        f = D.check_place(path, system, home, ["/tmp"])
        ok(f"C05-a-plain-folder-gives-none-{system}-{path}", f is None, f)
    c05_another_name()


def c05_another_name() -> None:
    """TEMP by its second name, a link here and the short form on Windows: a vault in it is in a temporary folder."""
    folder = temp().resolve() / "a folder with a long name"
    folder.mkdir()
    if WINDOWS:
        import ctypes

        room = ctypes.create_unicode_buffer(1024)
        name = room.value if ctypes.windll.kernel32.GetShortPathNameW(str(folder), room, 1024) else str(folder)
    else:
        (folder.parent / "link").symlink_to(folder)
        name = str(folder.parent / "link")
    code = "import json, sys; sys.path.insert(0, sys.argv[1]); import vault_doctor as D; "
    code += "print(json.dumps(D.temporary_folders()))"
    env = {**os.environ, "TEMP": name, "TMP": name, "TMPDIR": name}
    r = subprocess.run(
        [sys.executable, "-B", "-c", code, str(ROOT / "AI-Agent/scripts")],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok(
        "C05-a-second-name-of-the-temporary-folder-is-known",
        str(folder) in json.loads(r.stdout or "[]"),
        (name, said(r)),
    )
    if WINDOWS:  # /tmp there is a plain folder of the drive
        known = [str(Path(f)).lower() for f in json.loads(r.stdout or "[]")]
        ok("C05-tmp-on-the-drive-is-no-temporary-folder", os.path.realpath("/tmp").lower() not in known, known)


# ---- C06: the Windows rules -----------------------------------------------------------------------------------------


def hooks_as_windows(vault: Path) -> D.Finding | None:
    """check_hooks as a real Windows answers it: a file has no run bit there, and privacy_local asks the real system."""
    before = D.privacy_local.hook_runs
    D.privacy_local.hook_runs = Path.is_file
    try:
        return D.check_hooks(vault, "windows")
    finally:
        D.privacy_local.hook_runs = before


def c06() -> None:
    box = Box()
    vault = box.healthy("Sara's vault")
    (vault / ".githooks/pre-commit").chmod(0o644)
    f = hooks_as_windows(vault)
    ok("C06-windows-a-hook-without-the-bit-gives-nothing", f is None, f)
    old = edited("pre-commit")(box, box.healthy("old"))
    (old / ".githooks/pre-push").chmod(0o644)
    f = hooks_as_windows(old)
    ok(
        "C06-windows-an-old-hook-is-told-with-a-line-for-powershell",
        f is not None
        and (f.id, f.level) == ("hooks-old", "stop")
        and f.fix.startswith("Set-Location -LiteralPath ")
        and "; Copy-Item -LiteralPath .vault-release/conflicts/.githooks/pre-commit.upstream" in f.fix
        and "chmod" not in f.fix,
        f,
    )
    box.build(vault, FAKE_WINDOWS="1")
    ok(
        "C06-windows-a-working-runtime-gives-nothing",
        D.check_runtime(vault, "windows") is None,
        D.check_runtime(vault, "windows"),
    )
    put(vault / ".venv/Scripts/stratum-state.exe", "#!/bin/sh\nexit 1\n", 0o755)
    f = D.check_runtime(vault, "windows")
    ok("C06-windows-a-command-that-does-not-run-is-reported", f is not None and f.id == "runtime-broken", f)
    quoted = "'" + str(vault).replace("'", "''") + "'"
    ok(
        "C06-windows-fix-lines-are-quoted-for-powershell",
        f is not None and f.fix == f"Set-Location -LiteralPath {quoted}; .\\setup.cmd --repair",
        f,
    )


# ---- C07: what the output never holds -------------------------------------------------------------------------------


def c07() -> None:
    box = Box()
    vault = box.healthy()
    box.git(vault, "remote", "add", "origin", "https://someuser:s3cr3t@github.com/Saud-Zaid/Stratum")
    out = box.doctor(vault, "--check").stdout + box.doctor(vault, "--check", "--json").stdout
    ok(
        "C07-no-user-name-and-no-token-of-a-remote",
        "origin-public" in out and "someuser" not in out and "s3cr3t" not in out,
        out[-500:],
    )
    box.git(vault, "config", "--unset", "user.name")
    out = box.doctor(vault, "--check").stdout + box.doctor(vault, "--check", "--json").stdout
    ok(
        "C07-the-identity-finding-holds-no-email",
        "identity-missing" in out and "member@example.org" not in out,
        out[-500:],
    )


# ---- setup.sh: helpers ----------------------------------------------------------------------------------------------

ARGUMENTS = (
    "--check",
    "--dry-run",
    "--repair",
    "--install-tools",
    "--git-name",
    "--git-email",
    "--backup-remote",
    "--help",
)
ME = ("--git-name", "A Member", "--git-email", "member@example.org")


def setup(box: Box, vault: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    if WINDOWS:
        raise NotApplicable(NO_CLOSED_PATH)
    return setup_arguments(box, vault, *args, **env)


def setup_shell() -> str:
    """The `sh` that starts setup.sh. On Windows it is Git's wrapper, which adds its own tool folders to PATH; from
    Git Bash a plain `sh` that adds nothing comes first, and the sandbox's PATH holds no `dirname`."""
    if not WINDOWS:
        return "sh"
    asked = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, encoding="utf-8", check=True)
    wrapper = Path(asked.stdout.strip()).parents[2] / "bin" / "sh.exe"  # <git>/mingw64/libexec/git-core
    if not wrapper.is_file():
        raise RuntimeError(f"Git's sh wrapper is not at {wrapper}")
    return str(wrapper)


def setup_arguments(box: Box, vault: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    """setup.sh with arguments that it answers before it looks for any program: this works on Windows too."""
    return box.run([setup_shell(), "setup.sh", *args], vault, **env)


def said(r: subprocess.CompletedProcess) -> tuple:
    return r.returncode, r.stdout[-700:], r.stderr[-400:]


def status(box: Box, vault: Path) -> str:
    return box.git(vault, "status", "--short", "--untracked-files=all")


def config(box: Box, vault: Path) -> str:
    return box.git(vault, "config", "--list", "--local")


def tree_of(vault: Path) -> dict[str, bytes]:
    """Every file of the vault outside .git."""
    return {
        p.relative_to(vault).as_posix(): p.read_bytes()
        for p in sorted(vault.rglob("*"))
        if p.is_file() and p.relative_to(vault).parts[0] != ".git" and "__pycache__" not in p.parts
    }


# ---- C02: the look-only mode downloads nothing -----------------------------------------------------------------------


def c02() -> None:
    box = Box()
    vault = box.healthy()
    log = box.dir / "uv.log"
    r = setup(box, vault, "--check", UV_STUB_LOG=str(log))
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    ok(
        "C02-under-check-uv-gets-no-python-downloads-no-cache-and-no-sync",
        r.returncode == 0
        and calls
        and all("--no-python-downloads" in c.split() and "--no-cache" in c.split() for c in calls)
        and not any("sync" in c.split() or "install" in c.split() for c in calls)
        and "VAULT-DOCTOR" in r.stdout
        and "setup:" not in r.stdout,
        (calls, said(r)),
    )
    r = setup(box, vault, "--check", UV_STUB_NO_PYTHON="1")
    ok(
        "C02-no-python-is-a-finding-with-its-fix-and-exit-1",
        r.returncode == 1 and "[python-missing]" in r.stdout and "fix:" in r.stdout,
        said(r),
    )


# ---- C08: the tools --------------------------------------------------------------------------------------------------


def without_system_uv(vault: Path) -> None:
    """This machine may hold a uv in a system folder that setup looks into: drop those two from the copy."""
    text = (vault / "setup.sh").read_text(encoding="utf-8")
    assert " /opt/homebrew/bin /usr/local/bin" in text, "setup.sh no longer looks for uv where the test expects"
    put(vault / "setup.sh", text.replace(" /opt/homebrew/bin /usr/local/bin", ""))


def stub_installer(box: Box) -> Path:
    """A curl that writes an installer which records what it was given and puts the stub uv where uv installs."""
    log = box.dir / "installer.log"
    real_uv = box.dir / "stub-uv"
    (box.bin / "uv").rename(real_uv)
    script = (
        f'#!/bin/sh\necho "installer NO_MODIFY=$UV_NO_MODIFY_PATH" >> {shlex.quote(str(log))}\n'
        f'mkdir -p "$HOME/.local/bin" && cp {shlex.quote(str(real_uv))} "$HOME/.local/bin/uv"\n'
    )
    put(box.dir / "installer.sh", script)
    curl = (
        f'#!/bin/sh\necho "curl $*" >> {shlex.quote(str(log))}\n'
        'while [ $# -gt 1 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        f'cp {shlex.quote(str(box.dir / "installer.sh"))} "$out"\n'
    )
    put(box.bin / "curl", curl, 0o755)
    return log


def c08() -> None:
    lines = [": sudo apt-get install git\n", ": sudo dnf install git\n"]
    if sys.platform == "darwin":
        lines = [": xcode-select --install || brew install git\n"]
    for extra in ((), ("--install-tools",)):
        box = Box()
        vault = box.unpack()
        log = stub_installer(box)
        (box.bin / "git").unlink()
        r = setup(box, vault, *extra)
        ok(
            f"C08-no-git{''.join(extra)}-prints-the-install-line-and-runs-no-installer-for-git",
            r.returncode == 1
            and "[git-missing]" in r.stderr
            and all(line in r.stderr for line in lines)
            and not log.exists()
            and not (vault / ".venv").exists(),
            said(r),
        )
    box = Box()
    vault = box.unpack()
    without_system_uv(vault)
    (box.bin / "uv").unlink()
    r = setup(box, vault)
    ok(
        "C08-no-uv-prints-the-install-line",
        r.returncode == 1 and "[uv-missing]" in r.stderr and "astral.sh" in r.stderr and not (vault / ".git").exists(),
        said(r),
    )
    box = Box()
    vault = box.unpack()
    without_system_uv(vault)
    log = stub_installer(box)
    r = setup(box, vault, "--install-tools", *ME)
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    ok(
        "C08-install-tools-runs-the-installer-once-with-a-version-and-no-path-change",
        r.returncode == 0
        and sum(ln.startswith("installer ") for ln in lines) == 1
        and "installer NO_MODIFY=1" in lines
        and re.search(r"https://astral\.sh/uv/\d+\.\d+\.\d+/install\.sh", " ".join(lines)),
        (lines, said(r)),
    )


def c08_no_sudo() -> None:
    named = [ln.strip() for ln in (ROOT / "setup.sh").read_text(encoding="utf-8").splitlines() if "sudo" in ln]
    ok("C08-setup-never-calls-sudo", all(re.fullmatch(r'say "     fix [^"$`]*"', ln) for ln in named), named)


# ---- C09 to C11: a repository and its first commit -------------------------------------------------------------------


def c09_plugin_settings() -> None:
    """SHW-T75: git gets the settings that the release ships, without those of the plugin that keeps a key in them."""
    box = Box()
    keyed, other = ".obsidian/plugins/obsidian-excalidraw-plugin/data.json", ".obsidian/plugins/quickadd/data.json"
    files = box.files()
    files[".gitignore"] += "**/.obsidian*/plugins/*/data.json\n"
    box.files = lambda: {**files, keyed: '{"apiKey": ""}\n', other: "{}\n"}
    vault = box.unpack()
    r = setup(box, vault, *ME)
    held = box.git(vault, "ls-files").splitlines()
    ok("C09-the-first-commit-has-the-shipped-settings", r.returncode == 0 and other in held, (held, said(r)))
    good = keyed not in held and (vault / keyed).is_file() and status(box, vault) == "" and "left out" not in said(r)
    ok("C09-and-not-those-that-can-hold-a-key", good, (held, status(box, vault), said(r)))


def c09() -> None:
    box = Box()
    tree, listed = box.reference()
    for case, filemode in (("", None), ("-with-core.fileMode-false", "false")):
        vault = box.unpack(f"vault{case}")
        if filemode:
            box.git(vault, "init", "-q", "-b", "main")
            box.git(vault, "config", "core.fileMode", filemode)
        r = setup(box, vault, *ME)
        got = (
            box.git(vault, "symbolic-ref", "--short", "HEAD"),
            box.git(vault, "rev-list", "--count", "HEAD"),
            box.git(vault, "rev-parse", "HEAD^{tree}"),
            box.git(vault, "ls-files", "-s"),
            status(box, vault),
        )
        ok(
            f"C09-the-first-commit-is-the-releases-own-staged-list{case}",
            r.returncode == 0 and got[:2] == ("main", "1") and got[2] == tree and got[3] == listed and got[4] == "",
            (got, said(r)),
        )
        ok(
            f"C09-the-identity-is-local-and-the-hook-path-is-set{case}",
            "user.name=A Member" in config(box, vault)
            and "user.email=member@example.org" in config(box, vault)
            and box.config.read_text(encoding="utf-8") == ""
            and box.git(vault, "config", "core.hooksPath") == ".githooks",
            config(box, vault),
        )
    mark = vault / ".git/hook-ran"
    ok("C10-the-first-commit-skips-the-hook", not mark.exists())
    put(vault / "notes/mine.md", "# Mine\n")
    box.git(vault, "add", "notes/mine.md")
    box.git(vault, "commit", "-q", "-m", "a note")
    ok("C10-the-next-commit-runs-the-hook", mark.exists())


def c11() -> None:
    box = Box()
    vault = box.unpack()
    box.git(vault, "init", "-q", "-b", "main")
    put(vault / "notes/staged.md", "# Staged\n")
    box.git(vault, "add", "notes/staged.md")
    put(vault / "notes/loose.md", "# Loose\n")
    put(vault / "notes/start.md", "# Start, edited\n")
    r = setup(box, vault, *ME)
    listed = box.git(vault, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    ok(
        "C11-a-loose-note-stays-out-and-on-disk",
        "notes/loose.md" not in listed and (vault / "notes/loose.md").is_file(),
        said(r),
    )
    ok(
        "C11-a-staged-note-stays-staged-and-out-of-the-commit",
        "notes/staged.md" not in listed and box.git(vault, "diff", "--cached", "--name-only") == "notes/staged.md",
        (listed, status(box, vault)),
    )
    ok(
        "C11-a-changed-release-file-is-counted-and-the-zip-named",
        "notes/start.md" not in listed
        and re.search(r"setup: 1 listed files .*release zip", r.stdout)
        and (vault / "notes/start.md").read_text(encoding="utf-8") == "# Start, edited\n",
        said(r),
    )


# ---- C12 and C13: another repository around, and the git name --------------------------------------------------------


def state_of(box: Box, repo: Path) -> tuple:
    return config(box, repo), box.git(repo, "ls-files", "-s"), box.git(repo, "rev-parse", "HEAD")


def c12() -> None:
    box = Box()
    outer = box.dir / "outer"
    outer.mkdir()
    box.git(outer, "init", "-q", "-b", "main")
    put(outer / "own.txt", "own\n")
    box.git(outer, "add", "own.txt")
    box.git(outer, "-c", "user.name=O", "-c", "user.email=o@x.org", "commit", "-q", "-m", "outer")
    before = state_of(box, outer)
    vault = box.unpack(inside=outer)
    r = setup(box, vault, *ME)
    ok(
        "C12-inside-another-repository-setup-stops-and-leaves-it-alone",
        r.returncode == 1
        and "[repository-nested]" in r.stdout
        and state_of(box, outer) == before
        and not (vault / ".git").exists(),
        said(r),
    )
    box.git(vault, "init", "-q", "-b", "main")
    r = setup(box, vault, *ME)
    ok(
        "C12-with-a-repository-of-its-own-setup-finishes",
        r.returncode == 0 and box.git(vault, "rev-list", "--count", "HEAD") == "1" and state_of(box, outer) == before,
        said(r),
    )


NAME, MAIL = "Stratum user", "stratum-user@vault.invalid"


def own(box: Box, vault: Path) -> tuple:
    """The name and the address in the vault's own git settings."""
    return tuple(
        box.run(["git", "config", "--local", "--get", key], vault).stdout.strip() for key in ("user.name", "user.email")
    )


def home(box: Box, **values: str) -> None:
    put(box.config, "[user]\n" + "".join(f"\t{k} = {v}\n" for k, v in values.items()) if values else "")


def author(box: Box, vault: Path) -> str:
    return box.git(vault, "log", "-1", "--format=%an|%ae")


def c13() -> None:
    box = Box()
    vault = box.unpack()
    r = setup(box, vault)
    ok(
        "I1-no-identity-anywhere-setup-finishes-with-the-neutral-one",
        r.returncode == 0
        and own(box, vault) == (NAME, MAIL)
        and box.git(vault, "rev-list", "--count", "HEAD") == "1"
        and "identity-missing" not in r.stdout,
        said(r),
    )
    ok("I2-the-home-is-untouched", box.config.read_text(encoding="utf-8") == "")
    before = snapshot(vault, box)
    setup(box, vault)
    ok("I3-a-second-run-changes-nothing", snapshot(vault, box) == before)
    setup(box, vault, "--git-name", "Sam")
    ok("I4-a-name-passed-later-replaces-the-name-alone", own(box, vault) == ("Sam", MAIL), own(box, vault))
    for case, given, wanted in (
        ("a-name-and-no-email", {"name": "Sam"}, ("", MAIL)),
        ("an-email-and-no-name", {"email": "sam@example.org"}, (NAME, "")),
        ("both", {"name": "Sam", "email": "sam@example.org"}, ("", "")),
    ):
        box = Box()
        home(box, **given)
        vault = box.unpack()
        r = setup(box, vault)
        first = own(box, vault)
        setup(box, vault)
        who = f"{given.get('name', NAME)}|{given.get('email', MAIL)}"
        ok(
            f"I5-{case}-only-the-missing-one-is-filled-in",
            r.returncode == 0 and first == wanted == own(box, vault) and author(box, vault) == who,
            (first, own(box, vault), said(r)),
        )
    box = Box()
    vault = box.unpack()
    setup(box, vault)
    home(box, name="Sam")
    setup(box, vault)
    ok(
        "I6-a-name-from-elsewhere-takes-the-neutral-name-out-and-leaves-the-address",
        own(box, vault) == ("", MAIL),
        own(box, vault),
    )
    home(box, name="Sam", email="sam@example.org")
    setup(box, vault)
    ok("I7-and-the-address-goes-once-there-is-an-email", own(box, vault) == ("", ""), own(box, vault))
    box = Box()
    vault = box.unpack()
    code, text = at_a_terminal(box, vault)
    ok("I8-at-a-terminal-setup-asks-nothing", code == 0 and "empty to skip" not in text, (code, text[-300:]))


def at_a_terminal(box: Box, vault: Path) -> tuple[int, str]:
    """Setup with a terminal as its standard input, and nobody who types: a question would hold it."""
    if not hasattr(os, "openpty"):
        raise NotApplicable("I8, a setup that asks at a terminal, needs a pseudo-terminal")
    leader, follower = os.openpty()
    p = subprocess.Popen(["sh", "setup.sh"], cwd=vault, env=box.env, stdin=follower, stdout=follower, stderr=follower)
    os.close(follower)
    text = b""
    while True:
        ready, _, _ = select.select([leader], [], [], 120)
        if not ready:
            p.kill()
            p.wait()
            os.close(leader)
            return -1, text.decode("utf-8", "replace")
        try:
            part = os.read(leader, 4096)
        except OSError:
            part = b""
        if not part:
            os.close(leader)
            return p.wait(), text.decode("utf-8", "replace")
        text += part


# ---- C14: the backup remote, from sixteen starting states ------------------------------------------------------------


class World:
    """A public repository that is a local bare one (by the test's own git config), and the member's empty one."""

    def __init__(self) -> None:
        self.notes = 0
        self.box = box = Box()
        self.public = box.dir / "public.git"
        self.mine = box.dir / "mine.git"
        for repo in (self.public, self.mine):
            box.git(box.dir, "init", "-q", "--bare", "-b", "main", str(repo))
        put(box.config, f'[url "{(box.dir / "public").as_uri()}"]\n\tinsteadOf = {PUBLIC}\n')
        seed = box.unpack("seed")
        for rel in EXECUTABLE:
            (seed / rel).chmod(0o755)
        box.git(seed, "init", "-q", "-b", "main")
        box.git(seed, "add", "-A")
        box.git(seed, "add", "-f", "--", ".vault-release/installed.json", ".vault-release/base")
        self.commit(seed, "release")
        box.git(seed, "tag", "v1")
        put(seed / "notes/second.md", "# Second\n")
        box.git(seed, "add", "notes/second.md")
        self.commit(seed, "second")
        box.git(seed, "push", "-q", str(self.public), "main", "v1")
        self.seed = seed

    def commit(self, repo: Path, message: str) -> None:
        self.box.git(
            repo, "-c", "user.name=R", "-c", "user.email=r@x.org", "commit", "-q", "--no-verify", "-m", message
        )

    def clone(self, *args: str) -> Path:
        vault = self.box.dir / "vault"
        self.box.git(self.box.dir, "clone", "-q", *args, PUBLIC, str(vault))
        return vault

    def zip(self, branch: str = "") -> Path:
        vault = self.box.unpack("vault")
        if branch:
            self.box.git(vault, "init", "-q", "-b", branch)
        return vault

    def refs(self, repo: Path) -> str:
        return self.box.git(repo, "for-each-ref", "--format=%(refname) %(objectname)")

    def note_and_push(self, vault: Path) -> subprocess.CompletedProcess:
        self.notes += 1
        name = f"notes/after-{self.notes}.md"
        put(vault / name, "# After\n")
        self.box.git(vault, "add", name)
        self.box.git(vault, "commit", "-q", "-m", "after")
        return self.box.run(["git", "push"], vault)

    def reached(self, vault: Path, repo: Path) -> bool:
        head = self.box.git(vault, "rev-parse", "HEAD")
        return self.box.run(["git", "cat-file", "-e", head], repo).returncode == 0

    def backup(self, vault: Path, address: object = None) -> subprocess.CompletedProcess:
        return setup(self.box, vault, "--backup-remote", str(address or self.mine))


def git_in(world: World, vault: Path, *lines: str) -> None:
    for line in lines:
        world.box.git(vault, *(word.format(mine=world.mine, public=PUBLIC) for word in line.split()))


def third_remote(world: World, vault: Path) -> None:
    third = world.box.dir / "third.git"
    world.box.git(world.box.dir, "init", "-q", "--bare", str(third))
    world.box.git(vault, "remote", "add", "third", str(third))
    git_in(world, vault, "config branch.main.pushRemote third")


DONE = (
    ("a-clone", lambda w: w.clone(), ()),
    ("the-zip-on-main", lambda w: w.zip(), ()),
    ("the-zip-on-master", lambda w: w.zip("master"), ()),
    ("pushRemote-origin", lambda w: w.clone(), ("config branch.main.pushRemote origin",)),
    ("an-own-branch-that-tracks-nothing", lambda w: w.clone(), ("switch -q -c mine --no-track",)),
    ("a-clone-made-with-o-stratum", lambda w: w.clone("-o", "stratum"), ()),
    (
        "renamed-by-hand-with-origin-added",
        lambda w: w.clone(),
        ("remote rename origin upstream", "remote add origin {mine}"),
    ),
    ("an-own-branch-from-origin-main", lambda w: w.clone(), ("switch -q -c work origin/main",)),
    ("pushRemote-at-a-third-remote", lambda w: w.clone(), third_remote),
    ("renamed-by-hand-without-origin", lambda w: w.clone(), ("remote rename origin upstream",)),
)


def start(world: World, make: Callable, then: object) -> tuple[Path, subprocess.CompletedProcess]:
    """A starting state with setup already run once, so that only --backup-remote can change the config."""
    vault = make(world)
    if callable(then):
        then(world, vault)
    else:
        git_in(world, vault, *then)
    return vault, setup(world.box, vault, *ME)


def only_the_line_changed(before: str, after: str, address: object) -> bool:
    """The tool writes and saves «backup remote» itself (SHW-T27), and no other line of owner.md."""
    changed = [new for old, new in itertools.zip_longest(before.splitlines(), after.splitlines()) if old != new]
    return len(changed) == 1 and bool(re.fullmatch(rf"- backup remote.*: {re.escape(str(address))}", changed[0] or ""))


def c14_done(case: str, make: Callable, then: object) -> None:
    world = World()
    vault, first = start(world, make, then)
    public = world.refs(world.public)
    owner = (vault / "AI-Agent/owner.md").read_text(encoding="utf-8")
    r = world.backup(vault)
    unsaved = world.box.git(vault, "status", "--porcelain", "--", "AI-Agent/owner.md")
    push = world.note_and_push(vault)
    branch = world.box.git(vault, "symbolic-ref", "--short", "HEAD")
    ok(
        f"C14-done-{case}",
        first.returncode == 0
        and r.returncode == 0
        and push.returncode == 0
        and world.reached(vault, world.mine)
        and world.refs(world.public) == public
        and re.search(rf"^git -C .* push origin {branch}$", r.stdout, re.M)
        and only_the_line_changed(owner, (vault / "AI-Agent/owner.md").read_text(encoding="utf-8"), world.mine)
        and not unsaved,
        (said(r), push.stderr[-300:]),
    )
    tracked = world.box.run(["git", "rev-parse", f"origin/{branch}"], vault).returncode
    remotes = world.box.git(vault, "remote").split()
    closed = all(
        world.box.run(["git", "push", name, "HEAD"], vault).returncode != 0
        for name in remotes
        if name in ("upstream", "stratum")
    )
    ok(f"C14-done-{case}-tracks-origin-and-the-public-remote-takes-no-push", tracked == 0 and closed, remotes)
    before = config(world.box, vault)
    r = world.backup(vault)
    ok(
        f"C14-done-{case}-a-second-run-is-done-and-changes-nothing",
        r.returncode == 0 and config(world.box, vault) == before,
        said(r),
    )


def c14_open() -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone("--depth", "1"), ())
    r = world.backup(vault)
    out_ = r.stdout
    line = re.search(r"First: (git .*fetch --unshallow \S+)", out_)
    ok(
        "C14-open-a-shallow-clone-prints-the-unshallow-line-before-the-push-line",
        r.returncode != 0 and line and re.search(r"^git -C .* push origin ", out_[line.end() :], re.M),
        said(r),
    )
    if line:
        world.box.run(["sh", "-c", line.group(1)], vault)
    push = world.note_and_push(vault)
    ok(
        "C14-open-after-that-line-the-push-reaches-the-member",
        push.returncode == 0 and world.reached(vault, world.mine),
        push.stderr[-300:],
    )


def c14_open_no_repository() -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone(), ())
    public = world.refs(world.public)
    r = world.backup(vault, world.box.dir / "nothing.git")
    push = world.note_and_push(vault)
    ok(
        "C14-open-an-address-with-no-repository-is-said-not-checked",
        r.returncode != 0
        and "not " in r.stdout
        and "checked" in r.stdout
        and push.returncode != 0
        and world.refs(world.public) == public
        and world.refs(world.mine) == ""
        and world.box.git(vault, "config", "remote.pushDefault") == "origin",
        (said(r), push.stderr[-300:]),
    )


def readme_repository(world: World) -> None:
    """The member's repository as GitHub makes it with a README: another history."""
    other = world.box.dir / "readme"
    world.box.git(world.box.dir, "init", "-q", "-b", "main", str(other))
    put(other / "README.md", "# notes\n")
    world.box.git(other, "add", "README.md")
    world.commit(other, "Initial commit")
    world.box.git(other, "push", "-q", str(world.mine), "main")


def refused(world: World, vault: Path, address: object = None) -> tuple[bool, tuple]:
    """A refusal: exit not 0, the config as it was, and a plain push then goes where the refusal said it would."""
    before = config(world.box, vault)
    public = world.refs(world.public)
    r = world.backup(vault, address)
    held = config(world.box, vault) == before
    whole = (r.returncode, r.stdout, r.stderr[-400:])  # the refusal is printed before the long summary
    push = world.note_and_push(vault)
    told = re.search(r"push goes now to (nowhere[^\n]*|\S+ \([^)\n]*\))", r.stdout)
    says = told.group(1) if told else ""
    says = "nowhere" if says.startswith("nowhere") else "public" if re.search(r"Stratum|/public\)", says) else says
    went = "nowhere" if push.returncode else "public" if world.refs(world.public) != public else "elsewhere"
    good = r.returncode != 0 and held and says == went and not world.reached(vault, world.mine)
    return good, (held, whole, says, went, push.stderr[-300:])


def c14_refused_readme(case: str, make: Callable) -> None:
    world = World()
    readme_repository(world)
    vault, _ = start(world, make, ())
    good, got = refused(world, vault)
    ok(f"C14-refused-a-repository-made-with-a-readme-{case}", good and "README" in got[1][1], got)


def c14_refused_tag() -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone("--branch", "v1"), ())
    good, got = refused(world, vault)
    ok("C14-refused-a-clone-of-a-tag-with-the-switch-line", good and re.search(r"switch( -c)? main", got[1][1]), got)


def c14_refused_fork() -> None:
    world = World()
    fork = world.box.dir / "fork.git"
    world.box.git(world.box.dir, "clone", "-q", "--bare", str(world.public), str(fork))
    vault = world.box.dir / "vault"
    world.box.git(world.box.dir, "clone", "-q", str(fork), str(vault))
    git_in(world, vault, "remote add upstream {public}", "fetch -q upstream", "config branch.main.remote upstream")
    setup(world.box, vault, *ME)
    good, got = refused(world, vault)
    ok(
        "C14-refused-a-fork-clone-with-both-ways-out",
        good and "remote set-url origin" in got[1][1] and "config branch.main.pushRemote origin" in got[1][1],
        got,
    )
    world.box.git(vault, "remote", "set-url", "origin", str(world.mine))
    r = world.backup(vault)
    push = world.note_and_push(vault)
    ok(
        "C14-after-the-first-way-and-a-second-run-the-push-reaches-the-member",
        r.returncode == 0 and push.returncode == 0 and world.reached(vault, world.mine),
        (said(r), push.stderr[-300:]),
    )


def c14_refused_form(n: int, address: str) -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone(), ())
    good, got = refused(world, vault, address)
    ok(f"C14-refused-the-public-address-given-form-{n}", good, got)


def c14_refused_upstream() -> None:
    world = World()
    vault, first = start(world, lambda w: w.clone(), ("remote add upstream {public}",))
    good, got = refused(world, vault)
    ok("C14-refused-a-public-origin-with-an-upstream-already-there", good and "rename upstream" in got[1][1], got)
    ok(
        "C14-without-the-argument-origin-is-untouched-and-the-finding-printed",
        world.box.git(vault, "config", "remote.origin.url") == PUBLIC and "[origin-public]" in first.stdout,
        said(first),
    )


# ---- C15 and C16: repeats and the runtime ----------------------------------------------------------------------------


def c15() -> None:
    box = Box()
    vault = box.unpack()
    first = setup(box, vault, *ME)
    second = setup(box, vault)
    before = tree_of(vault), config(box, vault), box.git(vault, "rev-parse", "HEAD")
    third = setup(box, vault)
    after = tree_of(vault), config(box, vault), box.git(vault, "rev-parse", "HEAD")
    ok(
        "C15-a-second-run-changes-no-file-no-config-and-no-commit",
        first.returncode == 0 and third.returncode == 0 and before == after and status(box, vault) == "",
        (status(box, vault), said(third)),
    )
    ok("C15-and-prints-the-same-summary", second.stdout == third.stdout, (second.stdout, third.stdout))


def venv_of(vault: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted((vault / ".venv").rglob("*")) if p.is_file()}


def c16() -> None:
    box = Box()
    vault = box.unpack()
    setup(box, vault, *ME)
    other = box.dir / "the vault, moved"
    vault.rename(other)
    reported = "runtime-broken" in box.findings(other)
    r = setup(box, other, "--repair")
    command = box.run([other / ".venv/bin/stratum-state", "--help"], other)
    ok(
        "C16-after-a-move-check-reports-the-runtime-and-repair-clears-it",
        reported
        and r.returncode == 0
        and command.returncode == 0
        and "runtime-broken" not in box.findings(other)
        and not (other / D.OLD_RUNTIME).exists(),
        (reported, said(r)),
    )
    before = venv_of(other)
    r = setup(box, other, "--repair", UV_STUB_FAIL="1")
    ok(
        "C16-a-repair-that-fails-leaves-the-runtime-as-it-was",
        r.returncode != 0
        and venv_of(other) == before
        and not (other / D.OLD_RUNTIME).exists()
        and "--repair" in r.stderr,
        said(r),
    )
    D.set_aside(other)
    ok("C16-a-cut-off-repair-leaves-nothing-new-in-git-status", status(box, other) == "", status(box, other))
    ok("C16-and-check-reports-it", "repair-cut-off" in box.findings(other))
    r = setup(box, other, "--repair", UV_STUB_FAIL="1")
    ok(
        "C16-the-next-repair-puts-the-old-runtime-back-before-it-builds",
        "put back" in r.stdout and venv_of(other) == before and not (other / D.OLD_RUNTIME).exists(),
        said(r),
    )
    old = other / D.OLD_RUNTIME
    D.set_aside(other)
    box.build(other)
    r = setup(box, other, "--repair")
    ok(
        "C16-with-a-working-runtime-the-old-one-is-deleted",
        r.returncode == 0 and "removed the old runtime" in r.stdout and not old.exists(),
        said(r),
    )


# ---- C18 and C19: the arguments, and the two scripts -----------------------------------------------------------------


def c18() -> None:
    box = Box()
    vault = box.unpack()
    before = tree_of(vault)
    r = setup_arguments(box, vault, "--repair", "--no-such-argument")
    ok(
        "C18-an-unknown-argument-stops-with-the-usage-line-and-exit-2-before-any-change",
        r.returncode == 2 and "usage:" in r.stderr and tree_of(vault) == before and not (vault / ".git").exists(),
        said(r),
    )
    r = setup_arguments(box, vault, "--help")
    ok("C18-help-lists-every-argument", r.returncode == 0 and all(a in r.stdout for a in ARGUMENTS), said(r))


def c19() -> None:
    sh = (ROOT / "setup.sh").read_text(encoding="utf-8")
    ps = (ROOT / "setup.ps1").read_text(encoding="utf-8")
    others = {"--version", "--install"}  # flags of git and xcode-select, which setup only calls or names
    flags = [set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", text)) - others for text in (sh, ps)]
    ok(
        "C19-the-two-scripts-take-and-pass-the-same-arguments",
        flags[0] == flags[1] and set(ARGUMENTS) <= flags[0],
        flags[0] ^ flags[1],
    )
    ids = [set(re.findall(r"\[([a-z]+(?:-[a-z]+)+)\]", text)) for text in (sh, ps)]
    alone = {"windows-shell"}  # setup.sh in a Windows shell, which has no twin
    ok("C19-and-print-the-same-finding-ids", ids[0] - alone == ids[1] and alone < ids[0], ids)
    version = (re.search(r"^UV_VERSION=(\S+)", sh, re.M), re.search(r'^\$UvVersion = "(\S+)"', ps, re.M))
    ok("C19-and-name-the-same-uv-version", all(version) and version[0][1] == version[1][1], version)
    ok("C19-setup-ps1-declares-no-param-block", not re.search(r"^\s*param\s*\(", ps, re.M))
    r = subprocess.run(
        ["sh", "-n", str(ROOT / "setup.sh")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok("C19-sh-n-accepts-setup-sh", r.returncode == 0, r.stderr)


# ---- repairs after the test of 71fdb5be ------------------------------------------------------------------------------


def everything(vault: Path) -> dict[str, bytes]:
    """Every file of the vault, .git included."""
    return {p.relative_to(vault).as_posix(): p.read_bytes() for p in sorted(vault.rglob("*")) if p.is_file()}


def lose_the_last_commit(box: Box, vault: Path) -> None:
    sha = box.git(vault, "rev-parse", "HEAD")
    (vault / ".git/objects" / sha[:2] / sha[2:]).unlink()


def c20_history() -> None:
    cases = (
        ("a-lost-commit", lose_the_last_commit),
        ("an-empty-branch-file", lambda b, v: put(v / ".git/refs/heads/main", "")),
        ("a-garbled-branch-file", lambda b, v: put(v / ".git/refs/heads/main", "garbage\n")),
        ("a-new-branch-without-a-commit", lambda b, v: b.git(v, "checkout", "-q", "--orphan", "fresh")),
    )
    for case, harm in cases:
        box = Box()
        vault = box.healthy()
        harm(box, vault)
        before = everything(vault)
        found = box.findings(vault).get("history-unreadable", {})
        ok(f"C20-{case}-check-says-stop", found.get("level") == "stop", found)
        r = setup(box, vault, *ME)
        ok(
            f"C20-{case}-setup-stops-and-changes-nothing",
            r.returncode != 0 and "history-unreadable" in r.stdout and everything(vault) == before,
            said(r),
        )


def second_computer(world: World) -> str:
    """Clone the member's repository, commit a note there, push it: the backup is then ahead."""
    other = world.box.dir / "second"
    world.box.git(world.box.dir, "clone", "-q", str(world.mine), str(other))
    put(other / "notes/from-the-second.md", "# Second computer\n")
    world.box.git(other, "add", "notes/from-the-second.md")
    world.commit(other, "from the second computer")
    world.box.git(other, "push", "-q", "origin", "main")
    return world.box.git(other, "rev-parse", "HEAD")


def pull_and_again(world: World, vault: Path, text: str, sha: str, case: str) -> None:
    """The pull line of a refusal, run as printed, brings the newer commits; the next run is done."""
    line = re.search(r"run (git -C .*? pull --no-rebase --no-edit .*? main) first", text)
    pulled = world.box.run(["sh", "-c", line.group(1)], vault) if line else None
    ok(
        f"C21-{case}-the-printed-pull-line-works",
        pulled is not None
        and pulled.returncode == 0
        and world.box.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], vault).returncode == 0,
        (text[-600:], pulled and pulled.stderr[-300:]),
    )
    r = world.backup(vault)
    done = r.returncode == 0 and world.note_and_push(vault).returncode == 0
    ok(f"C21-{case}-and-the-next-run-is-done", done, said(r))


def c21_backup_ahead(case: str) -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone(), ())
    world.box.git(vault, "config", "user.name", "A Member")
    if case == "origin-already":
        world.backup(vault)
        world.note_and_push(vault)
    else:
        world.box.git(vault, "push", "-q", str(world.mine), "main")
    sha = second_computer(world)
    before = config(world.box, vault), everything(vault)
    r = world.backup(vault)
    ok(
        f"C21-{case}-says-newer-commits-and-never-empty",
        r.returncode != 0 and "newer commits" in r.stdout and "empty" not in r.stdout.split("goes now to")[0],
        said(r),
    )
    ok(
        f"C21-{case}-the-refusal-changes-nothing-in-the-repository",
        (config(world.box, vault), everything(vault)) == before,
        "",
    )
    pull_and_again(world, vault, r.stdout, sha, case)


def c21_not_comparable() -> None:
    world = World()
    readme_repository(world)
    vault, _ = start(world, lambda w: w.clone("--depth", "1"), ())
    r = world.backup(vault)
    ok(
        "C21-when-the-two-cannot-be-compared-it-never-says-to-empty-it",
        r.returncode != 0 and "do not empty it" in r.stdout and "make the repository empty" not in r.stdout,
        said(r),
    )


def c22_locked_index() -> None:
    box = Box()
    vault = box.unpack()
    box.git(vault, "init", "-q", "-b", "main")
    lock = put(vault / ".git/index.lock", "")
    r = setup(box, vault, *ME)
    head = box.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], vault)
    ok("C22-a-locked-index-leaves-no-commit-behind", r.returncode != 0 and head.returncode != 0, said(r))
    lock.unlink()
    staged = status(box, vault)
    ok("C22-and-git-status-shows-no-release-file-as-deleted", not re.search(r"(?m)^ ?D", staged), staged[:400])
    r = setup(box, vault, *ME)
    left = status(box, vault)
    ok("C22-the-next-run-makes-the-commit", r.returncode == 0 and left == "", (said(r), left))


def again_line(text: str) -> str:
    found = re.search(r"(?:run:|then) (cd .*? sh setup\.sh --backup-remote (?:'[^']*'|\S+?))(?=\. |\s|$)", text)
    return found.group(1) if found else ""


SECRET = "https://me:s3cr3t@127.0.0.1:1/notes.git"


def c23_token() -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone(), ())
    world.box.git(vault, "remote", "add", "origin", str(world.mine))
    r = world.backup(vault, SECRET)
    line = again_line(r.stdout)
    ok("C23-a-refusal-prints-no-token", r.returncode != 0 and line and "s3cr3t" not in r.stdout + r.stderr, said(r))
    world.box.git(vault, "remote", "set-url", "origin", SECRET)
    r = world.box.run(["sh", "-c", line or "false"], vault)
    ok(
        "C23-after-set-url-the-printed-line-is-not-refused",
        "did not answer" in r.stdout
        and "backup remote: refused" not in r.stdout
        and "s3cr3t" not in r.stdout + r.stderr,
        said(r),
    )


def c23_no_answer(case: str, address: str) -> None:
    world = World()
    vault, _ = start(world, lambda w: w.clone(), ())
    r = world.backup(vault, address)
    line = again_line(r.stdout)
    ok(f"C23-{case}-no-answer-prints-no-token", line and "s3cr3t" not in r.stdout + r.stderr, said(r))
    r = world.box.run(["sh", "-c", line or "false"], vault)
    ok(
        f"C23-{case}-the-printed-line-runs-as-printed",
        "did not answer" in r.stdout and "backup remote: refused" not in r.stdout,
        said(r),
    )


def c23_the_origin_has_the_token() -> None:
    world = World()
    put(
        world.box.config,
        world.box.config.read_text(encoding="utf-8")
        + f'[url "{world.box.dir.as_uri()}/"]\n\tinsteadOf = https://me:s3cr3t@host.test/\n',
    )
    vault, _ = start(world, lambda w: w.clone(), ())
    world.box.git(vault, "remote", "add", "origin", "https://me:s3cr3t@host.test/mine.git")
    r = world.backup(vault, "https://host.test/mine.git")
    push = world.note_and_push(vault)
    ok(
        "C23-the-address-without-its-token-is-the-origin-that-has-it",
        r.returncode == 0 and push.returncode == 0 and world.reached(vault, world.mine) and "s3cr3t" not in r.stdout,
        (said(r), push.stderr[-300:]),
    )


def c23_unknown_argument() -> None:
    address = "https://me:s3cr3t@host.test/notes.git"
    cases = (
        ("an-option-with-its-value", f"--backup-remote={address}", "unknown argument: --backup-remote\n"),
        ("an-option-in-one-word", f"--backup-remote {address}", "unknown argument: --backup-remote\n"),
        ("an-address-alone", address, "takes no argument without an option\n"),
    )
    box = Box()
    vault = box.unpack()
    for case, argument, told in cases:
        r = setup_arguments(box, vault, argument)
        ok(
            f"C23-{case}-is-refused-with-no-part-of-its-value",
            r.returncode == 2 and told in r.stderr and "s3cr3t" not in r.stdout + r.stderr,
            said(r),
        )


def c24_missing_script() -> None:
    for script, finding in (
        ("owner_settings.py", "owner-unknown"),
        ("install_plugins.py", "plugins-unknown"),
        ("who_changed.py", "identity-unread"),
    ):
        box = Box()
        vault = box.healthy()
        if script == "who_changed.py":  # only a team's vault asks it
            put(vault / "AI-Agent/owner.md", OWNER + TEAM)
        (vault / "AI-Agent/scripts" / script).unlink()
        r = box.doctor(vault, "--check")
        ok(
            f"C24-without-{script}-check-gives-a-finding-and-no-traceback",
            f"[{finding}]" in r.stdout and "Traceback" not in r.stderr,
            said(r),
        )


def c25_stand_in_git() -> None:
    """A new Mac's `git` is there and fails: it must count as no git, before anything is installed."""
    for system in ("Linux", "Darwin"):
        box = Box()
        vault = box.unpack()
        without_system_uv(vault)
        log = stub_installer(box)  # takes uv away: an installer that ran would be in the log
        for tool, body in (("git", "echo 'no developer tools were found' >&2\nexit 1"), ("uname", f"echo {system}")):
            (box.bin / tool).unlink()
            put(box.bin / tool, f"#!/bin/sh\n{body}\n", 0o755)
        r = setup(box, vault, "--install-tools")
        ok(
            f"C25-a-git-that-fails-on-{system}-is-git-missing-and-nothing-is-installed",
            r.returncode == 1
            and "[git-missing]" in r.stderr
            and not log.exists()
            and not (vault / ".venv").exists()
            and not (vault / ".git").exists(),
            said(r),
        )
        if system == "Darwin":
            ok(
                "C25-the-mac-line-names-xcode-select-before-brew",
                "fix: xcode-select --install || brew install git\n" in r.stderr,
                said(r),
            )


def c25_the_tool() -> None:
    f = D.check_git("macos", (0, 0))
    ok("C25-the-tool-names-the-same-line-for-no-git-on-a-mac", f.fix == "xcode-select --install || brew install git", f)


# ---- C27 to C29: a folder that is not set up, setup.sh in Git Bash, and where a plain push goes (SHW-T24) ------------

THREE = "Stratum is not set up in this folder yet.\nSet it up with: {}\nThen run the first command again.\n"


def shipped(rel: str) -> Path:
    """A file as members get it: the overlay's in the vault, the file itself in a release."""
    overlay = ROOT / "AI-Agent/release-overlay" / rel
    return overlay if overlay.exists() else ROOT / rel


def wrapper_vault(box: Box) -> Path:
    vault = box.dir / "v"
    put(vault / "AI-Agent/vault-python", shipped("AI-Agent/vault-python").read_text(encoding="utf-8"), 0o755)
    put(vault / "AI-Agent/scripts/state.py", "print('started')\n")
    for tool in ("bash", "env", "readlink", "python3"):
        if not (box.bin / tool).exists():
            (box.bin / tool).symlink_to(shutil.which(tool))
    return vault


def started(box: Box, vault: Path, *args: str, **env: str) -> tuple:
    r = box.run([vault / "AI-Agent/vault-python", *(args or ["AI-Agent/scripts/state.py"])], vault, **env)
    return r.returncode, r.stdout, r.stderr


def c27_wrapper() -> None:
    if WINDOWS:
        raise NotApplicable(NO_CLOSED_PATH)
    box = Box()
    vault = wrapper_vault(box)
    got = started(box, vault)
    ok(
        "W1-no-runtime-three-lines-exit-3-nothing-started",
        got == (3, "", THREE.format("sh setup.sh --install-tools")),
        got,
    )
    got = started(box, vault, "--env")
    ok("W2-env-answers-without-a-runtime", got[0] == 0 and "python=" in got[1], got)
    got = started(box, vault, VAULT_PYTHON=sys.executable)
    ok("W3-a-named-python-is-let-through", got[:2] == (0, "started\n"), got)
    got = started(box, vault, PYTHONPATH=str(box.dir))
    ok("W4-a-library-folder-is-let-through", got[:2] == (0, "started\n"), got)
    put(box.bin / "cygpath", '#!/bin/sh\nfor last; do :; done\nprintf "%s\\n" "$last"\n', 0o755)
    got = started(box, vault)
    ok("W5-git-bash-names-setup-cmd-with-a-slash", got == (3, "", THREE.format("./setup.cmd --install-tools")), got)
    (box.bin / "cygpath").unlink()
    put(vault / ".venv/bin/python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', 0o755)
    got = started(box, vault)
    ok("W6-with-a-runtime-as-before", got == (0, "started\n", ""), got)
    ps1 = (ROOT / "AI-Agent/vault-python.ps1").read_text(encoding="utf-8")
    lines = THREE.format(r".\setup.cmd --install-tools").splitlines()
    ok("W7-the-powershell-twin-holds-the-same-lines", all(f'"{ln}"' in ps1 for ln in lines) and "exit 3" in ps1)


def c27_hooks() -> None:
    """No runtime: a save and a push are refused with the same lines, and nothing goes through unchecked."""
    if WINDOWS:
        raise NotApplicable(NO_CLOSED_PATH)
    box = Box()
    vault = wrapper_vault(box)
    for tool in ("sed", "grep", "awk", "tail", "head", "tr"):
        if not (box.bin / tool).exists():
            (box.bin / tool).symlink_to(shutil.which(tool))
    shutil.copytree(shipped(".githooks"), vault / ".githooks")
    for hook in HOOKS:
        (vault / hook).chmod(0o755)

    def git(*a: str) -> subprocess.CompletedProcess:
        return box.run(["git", *a], vault)

    git("init", "-q", "-b", "main")
    git("config", "user.name", "A")
    git("config", "user.email", "a@x.org")
    put(vault / "n.md", "n\n")
    git("add", "n.md")
    git("commit", "-q", "-m", "before the hooks are on")
    git("config", "core.hooksPath", ".githooks")
    put(vault / "secret.md", "---\nprivacy: local\n---\nmy secret\n")
    git("add", "secret.md")
    head = git("rev-parse", "HEAD").stdout
    r = git("commit", "-m", "x")
    ok(
        "W8-a-save-without-a-runtime-is-refused-and-says-why",
        r.returncode != 0
        and git("rev-parse", "HEAD").stdout == head
        and "not set up in this folder" in r.stderr
        and "Traceback" not in r.stderr,
        said(r),
    )
    ok("W8b-the-lines-come-once", r.stderr.count("not set up in this folder") == 1, r.stderr)
    bare = box.dir / "bare.git"
    box.git(box.dir, "init", "-q", "--bare", str(bare))
    r = git("push", str(bare), "main")
    ok(
        "W9-a-push-without-a-runtime-is-refused",
        r.returncode != 0 and not box.git(bare, "for-each-ref") and "not set up in this folder" in r.stderr,
        said(r),
    )


def c28_git_bash() -> None:
    if WINDOWS:  # the real uname of Git Bash; the look-only mode first, so that a lost stop sets nothing up
        box = Box()
        vault = box.unpack()
        before, path = tree_of(vault), os.environ["PATH"]
        r = setup_arguments(box, vault, "--check", PATH=path)
        known = "[windows-shell]" in r.stdout
        ok("S5-the-real-git-bash-is-known", known, said(r))
        if known:
            r = setup_arguments(box, vault, "--install-tools", PATH=path)
            good = r.returncode == 1 and "fix: ./setup.cmd --install-tools\n" in r.stderr
            ok("S6-setup-sh-stops-there-and-changes-nothing", good and tree_of(vault) == before, said(r))
        return
    for system in ("MINGW64_NT-10.0-26100", "MSYS_NT-10.0", "CYGWIN_NT-10.0"):
        box = Box()
        vault = box.unpack()
        (box.bin / "uname").unlink()
        put(box.bin / "uname", f"#!/bin/sh\necho {system}\n", 0o755)
        before = tree_of(vault)
        r = setup(box, vault, "--install-tools")
        ok(
            f"S1-{system[:5]}-setup-sh-stops-and-names-setup-cmd",
            r.returncode == 1 and "[windows-shell]" in r.stderr and "fix: ./setup.cmd --install-tools\n" in r.stderr,
            said(r),
        )
        ok(f"S2-{system[:5]}-and-changes-nothing", tree_of(vault) == before and not (vault / ".git").exists())
        r = setup(box, vault, "--check")
        ok(f"S3-{system[:5]}-the-look-only-mode-says-it-on-standard-output", "[windows-shell]" in r.stdout, said(r))
        ok(f"S4-{system[:5]}-help-still-answers", setup(box, vault, "--help").returncode == 0)


def c29_push() -> None:
    world = World()
    vault, first = start(world, lambda w: w.clone(), ())
    box, public = world.box, world.refs(world.public)
    remotes = box.git(vault, "remote")
    ok(
        "P1-a-clone-calls-the-public-repository-upstream",
        first.returncode == 0 and remotes == "upstream",
        (remotes, said(first)),
    )
    r = world.note_and_push(vault)
    ok(
        "P2-a-plain-push-has-nowhere-to-go-and-says-so",
        r.returncode != 0 and "fatal" in r.stderr and world.refs(world.public) == public,
        said(r),
    )
    r = box.run(["git", "push", "--set-upstream", "upstream", "main"], vault)
    ok("P3-the-line-that-git-suggests-leads-nowhere", r.returncode != 0 and world.refs(world.public) == public, said(r))
    ok("P4-no-finding-on-origin", "origin-public" not in first.stdout, first.stdout[-400:])
    before = config(box, vault)
    setup(box, vault)
    ok("P5-a-second-run-changes-no-setting", config(box, vault) == before)
    r = world.backup(vault)
    sent = world.note_and_push(vault)
    ok(
        "P6-a-backup-named-later-takes-the-push",
        r.returncode == 0
        and sent.returncode == 0
        and world.reached(vault, world.mine)
        and world.refs(world.public) == public,
        said(r),
    )
    world = World()
    vault = world.clone()
    world.box.git(vault, "remote", "set-url", "origin", str(world.mine))
    setup(world.box, vault, *ME)
    ok(
        "P7-an-origin-that-is-not-public-is-left-alone",
        world.box.git(vault, "remote") == "origin"
        and world.box.git(vault, "config", "--get", "branch.main.remote") == "origin",
        config(world.box, vault),
    )


def c30_cut_off_push_guard() -> None:
    """Cut off between its two commands, the guard leaves an origin that takes no push, and the next setup ends it."""
    world = World()
    box, vault = world.box, world.clone()
    real = os.readlink(box.bin / "git")
    (box.bin / "git").unlink()
    fails = 'case "$*" in *"remote rename"*) echo "cut off" >&2; exit 1 ;; esac\n'
    put(box.bin / "git", f'#!/bin/sh\n{fails}exec {shlex.quote(real)} "$@"\n', 0o755)
    public = world.refs(world.public)
    r = setup(box, vault)
    ok("P8-setup-says-that-the-public-repository-is-still-origin", "still origin: cut off" in r.stdout, said(r))
    sent = world.note_and_push(vault)
    ok("P9-and-that-origin-takes-no-push", sent.returncode != 0 and world.refs(world.public) == public, said(sent))
    (box.bin / "git").unlink()
    (box.bin / "git").symlink_to(real)
    setup(box, vault)
    ok("P10-the-next-setup-ends-it", box.git(vault, "remote") == "upstream", config(box, vault))


OWN_PUSHES = (  # (name, how a member who cloned pointed the plain push at a place of their own)
    ("push-address-of-origin", ("remote set-url --push origin {mine}",)),
    ("second-address-of-origin", ("remote set-url --add origin {mine}",)),
    ("push-remote-of-the-branch", ("remote add backup {mine}", "config branch.main.pushRemote backup")),
    ("push-default", ("remote add backup {mine}", "config remote.pushDefault backup")),
    ("branch-follows-it", ("remote add backup {mine}", "config branch.main.remote backup")),
    ("address-for-a-name", ("config branch.main.pushRemote {mine}",)),
)


def c31_own_push(name: str, commands: tuple[str, ...]) -> None:
    """Setup run again, as after every update, leaves the push that the member pointed at a place of their own."""
    world = World()
    vault = world.clone()
    git_in(world, vault, *commands)

    def pushes() -> list[str]:
        return [line for line in config(world.box, vault).splitlines() if line.startswith(("remote.", "branch."))]

    before = pushes()
    r = setup(world.box, vault, *ME)
    ok(f"P11-{name}-stays", r.returncode == 0 and pushes() == before, (pushes(), said(r)))
    if name != "second-address-of-origin":  # there git stops at the public address, which is not the member's
        sent = world.note_and_push(vault)
        ok(f"P12-{name}-still-takes-the-push", sent.returncode == 0 and world.reached(vault, world.mine), said(sent))


NO_PLACE = (  # (name, a setting of the push that names no place of the member's own)
    ("a-branch-of-the-same-vault", "config branch.main.remote ."),
    ("a-remote-that-is-gone", "config remote.pushDefault gone"),
)


def c32_no_place(name: str, command: str) -> None:
    """A push setting that leads nowhere does not count as the member's own place: the public address takes no push."""
    world = World()
    vault = world.clone()
    git_in(world, vault, command)
    r = setup(world.box, vault, *ME)
    lines = config(world.box, vault).splitlines()
    good = r.returncode == 0 and f"remote.upstream.pushurl={D.NO_PUSH}" in lines
    ok(f"P13-{name}-is-no-place-of-their-own", good, (lines, said(r)))


def each(fn: Callable, rows: Iterable) -> list:
    """One case for each starting state, under the name of the state."""
    return [(f"{fn.__name__}-{row[0]}", fn, tuple(row)) for row in rows]


def one(*fns: Callable) -> list:
    return [(fn.__name__, fn, ()) for fn in fns]


# (name, function, arguments), in the order of the lines
CASES = (
    *one(c01, c02),
    *each(c03, FAULTS),
    *one(c03_old_git),
    *each(c04, [row[:3] for row in FAULTS]),
    *one(c04_old_git, c05, c06, c07, c08, c08_no_sudo, c09_plugin_settings, c09, c11, c12, c13),
    *each(c14_done, DONE),
    *one(c14_open, c14_open_no_repository),
    *each(c14_refused_readme, (("from-a-clone", lambda w: w.clone()), ("from-the-zip", lambda w: w.zip()))),
    *one(c14_refused_tag, c14_refused_fork),
    *each(c14_refused_form, enumerate(FORMS)),
    *one(c14_refused_upstream, c15, c16, c18, c19, c20_history),
    *each(c21_backup_ahead, (("origin-already",), ("not-origin-yet",))),
    *one(c21_not_comparable, c22_locked_index, c23_token),
    *each(c23_no_answer, (("a-token", SECRET), ("an-ssh-user", "git@127.0.0.1:notes.git"))),
    *one(c23_the_origin_has_the_token, c23_unknown_argument, c24_missing_script),
    *one(c25_stand_in_git, c25_the_tool, c26_windows_form, c26_old_hooks, c33_message_rule),
    *one(c34_who_the_versions_name, c34_a_vault_of_one_person),
    *one(c27_wrapper, c27_hooks, c28_git_bash, c29_push, c30_cut_off_push_guard),
    *each(c31_own_push, OWN_PUSHES),
    *each(c32_no_place, NO_PLACE),
    *one(c61_four_roads, c61_note, c61_library, c61_one_finding, c61_nothing_to_compare, c61_windows),
)
ALONE = {"c06", "c61_windows"}  # each replaces privacy_local.hook_runs


def collect(fn: Callable, args: tuple, results: list) -> None:
    OWN.results = results
    fn(*args)


def run_cases(cases: list, workers: int) -> dict[str, list]:
    """{name: results}. A case that ends with an exception of any kind is a failure with its name; one that this system
    cannot do prints its reason, and the checks before that point count."""
    out: dict[str, list] = {name: [] for name, _, _ in cases}
    with ThreadPoolExecutor(workers) as pool:
        jobs = {name: pool.submit(collect, fn, args, out[name]) for name, fn, args in cases}
    for name, job in jobs.items():
        e = job.exception()
        if isinstance(e, NotApplicable):
            print(f"SKIP {name}: not applicable on Windows: {e}")
        elif e is not None:
            out[name].append((f"{name.upper()}-ran", False, f"{type(e).__name__}: {e}"))
    return out


def main() -> int:
    try:
        done = run_cases([c for c in CASES if c[0] not in ALONE], 4)
        done |= run_cases([c for c in CASES if c[0] in ALONE], 1)
        R.extend(row for name, _, _ in CASES for row in done[name])
    finally:
        for d in TMPS:
            rmtree_force(d)
    failed = [r for r in R if not r[1]]
    for name, passed, got in R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {str(got)[:600]}"))
    print(f"VAULT-DOCTOR-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
