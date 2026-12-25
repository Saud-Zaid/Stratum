#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests of what setup.sh and setup.ps1 say before their first download (SHW-T123).

Each case starts a setup script in a temporary folder of its own, on a PATH that holds stand-ins for uv, curl and wget,
so nothing is downloaded. The texts come from AI-Agent/config/setup-downloads.txt. The names C01 to C12 are the plan's
acceptance conditions.

On Windows every case of setup.ps1 starts setup.cmd, as a member does, and none is left out: a setup.cmd that does not
start fails the suite. Elsewhere those cases need pwsh, and one line says so when it is not here."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from _vaultlib import rmtree_force

OVERLAY = ROOT / "AI-Agent" / "release-overlay"  # in the mother vault some files of a release lie here
WINDOWS = os.name == "nt"
LIST = "AI-Agent/config/setup-downloads.txt"
KEYS = ["head", "uv", "python", "packages", "tokenizer", "plugins"]
NAMES = ["", "uv", "Python", "packages", "a tokenizer file", "plugins"]
TEXT = (ROOT / LIST).read_text(encoding="utf-8")
ROWS = [ln.split("|", 2) for ln in TEXT.splitlines() if ln and not ln.startswith("#")]
R: list[bool] = []


def ok(name: str, passed: object, got: object = "") -> None:
    R.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"), flush=True)


# The stand-ins: a uv that prints its arguments and answers the two looks as the case asks; a curl and a wget that only
# print; and the two Python files that the looks ask.
STAND_UV = """echo "STANDIN uv $*"
case "$*" in *"python find"*) exit {find} ;; *"--check --offline"*) exit {fits} ;; esac
exit 1
"""
STAND_UV_CMD = """@echo off
echo STANDIN uv %*
echo %* | "%SystemRoot%\\System32\\findstr.exe" /C:"python find" >nul && exit /b {find}
echo %* | "%SystemRoot%\\System32\\findstr.exe" /C:"--check --offline" >nul && exit /b {fits}
exit /b 1
"""


STAND_LOOK = """print("STANDIN look")


def o200k_cached():
    return True
"""
STAND_PLUGINS = """import os, sys
from pathlib import Path

print("STANDIN look")
sys.exit(int((Path(os.environ["VAULT"]) / "answer").read_text()))
"""
FILES = (
    "setup.sh",
    "setup.ps1",
    "setup.cmd",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    ".obsidian/plugins.lock.json",
)


def put_tools(tools: Path, *, uv: bool, find: int, fits: int) -> None:
    """The stand-ins of one room. The few real tools that setup.sh needs are called from here by their full path."""
    tools.mkdir()
    if WINDOWS:
        if uv:
            (tools / "uv.cmd").write_text(STAND_UV_CMD.format(find=find, fits=fits), encoding="utf-8")
        (tools / "git.cmd").write_text("@exit /b 0\n", encoding="utf-8")
        return
    stand = {t: f'echo "STANDIN {t} $*"\nexit 1\n' for t in ("curl", "wget")}
    if uv:
        stand["uv"] = STAND_UV.format(find=find, fits=fits)
    for t in ("sh", "dirname", "git", "uname", "mktemp", "rm"):
        if real := shutil.which(t):
            stand[t] = f'exec "{real}" "$@"\n'
    for t, body in stand.items():
        (tools / t).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (tools / t).chmod(0o755)


def put_runtime(room: Path, runtime: str) -> None:
    """A real .venv, made without a network: "runs", or "broken" for one whose Python is gone."""
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(room / ".venv")], check=True)
    here = room / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
    if runtime == "broken":
        here.unlink()
    elif not WINDOWS:  # PowerShell on Linux and macOS looks where Windows keeps it
        (room / ".venv" / "Scripts").mkdir()
        (room / ".venv" / "Scripts" / "python.exe").symlink_to(here)


def room_with(
    name: str,
    *,
    uv: bool = True,
    python: bool = False,
    fits: bool = False,
    runtime: str = "",
    plugins: int = 0,
    text: str | None = TEXT,
) -> Path:
    """A folder with the setup scripts, the stand-ins and, when asked, a .venv whose Python answers both looks."""
    room = Path(tempfile.mkdtemp(prefix=f"setup-says-{name}-"))
    for f in FILES:
        (room / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f if (ROOT / f).is_file() else OVERLAY / f, room / f)
    # setup.sh looks for uv in two folders of the system as well: here they lie in the room, so a uv of this
    # machine does not count
    sh = (room / "setup.sh").read_text(encoding="utf-8")
    fixed = " /opt/homebrew/bin /usr/local/bin;"
    if fixed not in sh:
        raise SystemExit("setup_downloads: setup.sh looks for uv in other folders now; mend room_with")
    (room / "setup.sh").write_text(sh.replace(fixed, ' "./opt/bin";'), encoding="utf-8", newline="\n")
    scripts = room / "AI-Agent" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "_vaultlib.py").write_text(STAND_LOOK, encoding="utf-8")
    (scripts / "install_plugins.py").write_text(STAND_PLUGINS, encoding="utf-8")
    (room / "answer").write_text(str(plugins), encoding="utf-8")
    if text is not None:
        (room / LIST).parent.mkdir(parents=True)
        (room / LIST).write_bytes(text.encode("ascii"))
    put_tools(room / "bin", uv=uv, find=0 if python else 2, fits=0 if fits else 1)
    if runtime:
        put_runtime(room, runtime)
    return room


def run(room: Path, script: str, *args: str, vault: Path | None = None) -> tuple[int, list[str]]:
    """The exit code and the lines of both streams, read as one. On Windows a member's setup.cmd starts setup.ps1."""
    if script == "setup.sh":
        cmd = [shutil.which("sh"), "setup.sh"]
    elif WINDOWS:
        cmd = [str(room / "setup.cmd")]
    else:
        cmd = [shutil.which("pwsh"), "-NoProfile", "-File", "setup.ps1"]
    drop = ("PATH", "XDG_BIN_HOME", "VAULT", "UV_OFFLINE")
    env = {k: v for k, v in os.environ.items() if WINDOWS and k.upper() not in drop}
    path = [str(room / "bin")]
    if WINDOWS:
        system = Path(os.environ["SystemRoot"]) / "System32"
        path += [str(system), str(system / "WindowsPowerShell" / "v1.0")]
    env |= {
        "PATH": os.pathsep.join(path),
        "HOME": str(room),
        "USERPROFILE": str(room),
        "HOMEDRIVE": room.drive,
        "HOMEPATH": str(room)[len(room.drive) :],
        "LOCALAPPDATA": str(room / "local"),
        "TMPDIR": str(room),
        "UV_PYTHON_INSTALL_DIR": str(room / "py"),
        "UV_CACHE_DIR": str(room / "cache"),
    }
    if vault:
        env["VAULT"] = str(vault)
    r = subprocess.run([*cmd, *args], env=env, cwd=room, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    return r.returncode, r.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n")


SHORT = f"setup: {LIST} is missing or not complete, so setup cannot list every download."


def texts_in(lines: list[str]) -> tuple[list[str], bool]:
    """The keys of the texts that were printed, in their order («short» for the line on a short list), and whether they
    stand before the first line of a stand-in. A text counts only when nothing else is in its line."""
    text = {("" if r[0] == "head" else "  ") + r[2]: r[0] for r in ROWS} | {SHORT: "short"}
    at = [i for i, ln in enumerate(lines) if ln in text]
    first = next((i for i, ln in enumerate(lines) if ln.startswith("STANDIN")), len(lines))
    return [text[lines[i]] for i in at], all(i < first for i in at)


def case(
    name: str,
    script: str,
    want: list[str],
    *args: str,
    ends: str = "STANDIN uv sync",
    code: int = 1,
    vault: Path | None = None,
    unreadable: bool = False,
    **room_args: Any,
) -> None:
    room = room_with(name, **room_args)
    try:
        if unreadable and WINDOWS:  # no file mode there: a folder in its place cannot be read either
            (room / LIST).unlink()
            (room / LIST).mkdir()
        elif unreadable:
            (room / LIST).chmod(0)
        rc, lines = run(room, script, *args, vault=vault)
        said, before = texts_in(lines)
        looks = [ln for ln in lines if ln == "STANDIN look" or "--check --offline" in ln or "python find" in ln]
        ok(
            f"{name}-{script}",
            rc == code and said == want and before and not looks and (not ends or any(ends in ln for ln in lines)),
            (rc, said, lines[-12:]),
        )
    finally:
        rmtree_force(room)


def cases_of(s: str) -> None:
    """The states of an install, for one of the two setup scripts."""
    first = {"ends": "STANDIN uv -q python install"}
    here = {"python": True, "fits": True, "runtime": "runs"}
    four = ["head", *KEYS[2:]]
    case("C03-a-first-setup-says-four-parts", s, four, **first)
    case("C04-no-uv-and-no-yes-says-nothing", s, [], ends="STOP [uv-missing]", uv=False)
    if s == "setup.sh":  # PowerShell itself fetches the installer in setup.ps1, and no stand-in can replace that
        case("C03-no-uv-says-all-five", s, KEYS, "--install-tools", ends="STANDIN curl", uv=False)
    case("C05-look-only-says-nothing-at-first", s, [], "--check", ends="", code=0)
    case("C05-look-only-says-nothing-later", s, [], "--check", ends="", code=0, **here)
    case("C06-all-here-says-nothing", s, [], **here)
    case("C06-a-missing-plugin-is-said-alone", s, ["head", "plugins"], **here, plugins=1)
    case("C06-after-an-update-the-packages-alone", s, ["head", "packages"], **{**here, "fits": False})
    case("C06-repair-says-the-packages", s, ["head", "packages"], "--repair", **here)
    case(
        "C06-a-python-that-is-gone-cannot-answer", s, ["head", "tokenizer", "plugins"], **{**here, "runtime": "broken"}
    )
    other = Path(tempfile.mkdtemp(prefix="setup-says-other-vault-"))
    (other / "answer").write_text("1", encoding="utf-8")
    case("C06-another-vault-in-the-shell-does-not-answer", s, [], vault=other, **here)
    rmtree_force(other)
    case("C07-a-missing-list-stops-nothing", s, ["short"], **first, text=None)
    case("C07-an-empty-list-stops-nothing", s, ["short"], **first, text="")
    case(
        "C07-a-cut-list-says-that-it-is-short", s, [*four[:-1], "short"], **first, text=TEXT[: TEXT.index("\nplugins|")]
    )
    case("C07-windows-line-ends-leave-nothing-behind", s, four, **first, text=TEXT.replace("\n", "\r\n"))
    if WINDOWS or (hasattr(os, "geteuid") and os.geteuid() != 0):
        case("C07-a-list-that-cannot-be-read-stops-nothing", s, ["short"], **first, unreadable=True)
    room = room_with("word", text=TEXT.replace("tokenizer|a tokenizer file|", "tokenizer|a tokenizer file|zanzibar "))
    lines = run(room, s)[1]
    ok(f"C02-the-words-come-from-the-list-{s}", any(ln.startswith("  zanzibar ") for ln in lines), lines[-12:])
    rmtree_force(room)


ok("C01-the-list-is-ascii-with-six-keys-in-order", TEXT.isascii() and [r[0] for r in ROWS] == KEYS, ROWS)
ok(
    "C01-each-part-has-its-short-name-and-a-text",
    [r[1] for r in ROWS] == NAMES and all(r[-1].strip() for r in ROWS),
    ROWS,
)
number = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
ok("C12-no-text-holds-the-number-of-the-python", number and number not in TEXT, number)
scripts = {n: (ROOT / n).read_text(encoding="utf-8") for n in ("setup.sh", "setup.ps1")}
ok(
    "C02-no-setup-script-holds-a-text-of-the-list",
    not [(n, r[0]) for n, s in scripts.items() for r in ROWS if r[-1] in s],
)
ps1 = scripts["setup.ps1"]
ok(
    "C08-setup-ps1-says-it-after-its-folders-and-before-its-installer",
    0 < ps1.find("$env:UV_PYTHON_INSTALL_DIR = ") < ps1.find("{ Show-Downloads }") < ps1.find("Invoke-RestMethod"),
)
ok(
    "C07-a-fault-of-the-block-is-said-and-ends-nothing",
    'say_downloads || echo "$no_list"' in scripts["setup.sh"]
    and "try { Show-Downloads } catch { Write-Host $noList }" in ps1,
)
block = ps1[ps1.find("function Show-Downloads") : ps1.find("{ Show-Downloads }")]
looks = [ln for ln in block.splitlines() if "uv -q" in ln or "uv sync" in ln or "& $python" in ln]
ok(
    "C07-each-look-of-setup-ps1-goes-through-its-quiet-test",
    len(looks) == 4 and all("Test-Quietly {" in ln for ln in looks),
    looks,
)
if not WINDOWS:  # a member on Windows runs setup.cmd
    cases_of("setup.sh")
if WINDOWS or shutil.which("pwsh"):
    cases_of("setup.ps1")
else:
    print("setup_downloads: no pwsh here, so the cases of setup.ps1 did not run")
print(f"SETUP-DOWNLOADS-TESTS {sum(R)}/{len(R)}")
sys.exit(0 if all(R) else 1)
