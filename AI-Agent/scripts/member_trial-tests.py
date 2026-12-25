#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""member_trial-tests (SHW-T08): a fault in the trial of a new user or a member reaches its last lines and exit code.

The trial itself installs a release and runs in the CI. Here its parts meet planted faults: two that do not depend on
each other, an update that changes nothing, a comparison whose git fails or gives nothing, a download that is wrong.
The published release is a stand-in on this machine; nothing reaches the network.
Two faults of the first Windows run are held here as well: what setup.cmd hands on to Windows PowerShell, and a path
that a workflow gives to tar.
Usage: AI-Agent/vault-python AI-Agent/scripts/member_trial-tests.py"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.server
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "release-overlay/.github/scripts"  # the overlay in the mother vault, .github in a release
if not (SCRIPTS / "member_trial.py").is_file():
    SCRIPTS = HERE.parents[1] / ".github/scripts"
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

scrub_git_env()
# loaded by path, as cli_contract-tests.py does: .github/scripts is not part of the audited import graph (ADR-006)
_spec = importlib.util.spec_from_file_location("member_trial", SCRIPTS / "member_trial.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)

R: list[tuple[str, bool, object]] = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def logged(work: Callable[[], object]) -> tuple[object, str]:
    """What `work` returns, and what it printed."""
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        got = work()
    return got, log.getvalue()


def fail(text: str) -> None:
    raise M.TrialError(text)


def test_two_faults(folder: Path) -> None:
    t = M.Trial(folder)

    def work() -> int:
        t.stage("one", lambda: t.check("fault A", False))
        t.stage("two", lambda: fail("fault B"))
        t.stage("three", lambda: t.check("never reached", False), ("two",))
        t.stage("four", lambda: t.check("a good check", True), ("one",))
        return t.finish()

    code, log = logged(work)
    last = log.splitlines()[-3:]
    ok(
        "M01-two-faults-that-do-not-depend-on-each-other-are-both-in-the-last-lines-with-exit-1",
        code == 1 and last == ["FAILED fault A", "FAILED two: fault B", "MEMBER-TRIAL 2 failure(s)"],
        log,
    )
    ok("M02-a-stage-that-needs-a-lost-one-is-named-and-not-run", "three: not run, it needs: two" in log, log)
    ok("M03-the-trial-goes-on-after-a-failed-check", "ok   a good check" in log, log)
    code, log = logged(M.Trial(folder).finish)
    ok("M04-a-trial-with-no-failure-ends-with-0", code == 0 and "MEMBER-TRIAL passed" in log, log)


def test_update_that_does_nothing(folder: Path) -> None:
    """The engine answers «nothing to do» with exit 0 when the archive has the version the vault has."""
    t = M.Trial(folder)
    update = M.Update(t, argparse.Namespace(archive="full.zip"))
    for place in (update.vault, update.new / "release"):
        M.write(place / "VERSION", "1.0.0-beta.12\n")
        M.write(place / "release_manifest.json", "{}")
        M.write(place / "README.md", "A line the member adds.\n")
        M.write(place / ".gitignore", "my-private/\n")
    says = "print('UPGRADE verify: GATE CLEAR')\nprint('nothing to do')\n"
    M.write(update.vault / "AI-Agent/scripts/upgrade_core.py", says)
    update.before, real = "1.0.0-beta.12", M.vault_python
    M.vault_python = lambda _vault: sys.executable
    try:
        logged(update.update)
    finally:
        M.vault_python = real
    ok(
        "M05-an-archive-of-the-same-version-makes-the-trial-fail",
        t.failures == ["the update changed the version 1.0.0-beta.12"],
        t.failures,
    )


def test_comparisons(folder: Path) -> None:
    t = M.Trial(folder)
    repo = folder / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=t.env)

    def error_of(*args: str) -> str:
        try:
            logged(lambda: M.index_list(t, repo, *args))
        except M.TrialError as e:
            return str(e)
        return ""

    ok("M06-a-comparison-whose-git-fails-is-an-error", "ended with" in error_of("ls-tree", "-r", "no-such-commit"))
    ok("M07-a-comparison-with-an-empty-list-is-an-error", "empty list" in error_of("ls-files"))


@contextlib.contextmanager
def server(folder: Path) -> Iterator[str]:
    """The folder, served on this machine."""

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, directory=str(folder), **kwargs)

        def log_message(self, *_args: object) -> None:
            """Nothing."""

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet) as s:
        threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{s.server_address[1]}"
        finally:
            s.shutdown()


def test_download(folder: Path) -> None:
    release = folder / "site/v1"
    release.mkdir(parents=True)
    with zipfile.ZipFile(release / "full.zip", "w") as z:
        z.writestr("stratum-1/VERSION", "1\n")
    good = hashlib.sha256((release / "full.zip").read_bytes()).hexdigest()

    def failures(sums: str, tag: str = "v1", url: str = "") -> tuple[list[str], str]:
        work = Path(tempfile.mkdtemp(dir=folder))
        M.write(release / "SHA256SUMS", sums)
        t = M.Trial(work)
        update = M.Update(t, argparse.Namespace(release_url=url or address, from_release=tag))
        _, log = logged(lambda: t.stage("get", update.download))
        return t.failures, log

    with server(folder / "site") as address:
        got, log = failures(f"{'0' * 64}  base.zip\n{good}  full.zip\n")
        ok("M08-the-two-files-are-downloaded-and-the-checksum-matches", not got and "checksum matched" in log, log)
        got, _ = failures(f"{'0' * 64}  full.zip\n")
        ok("M09-a-wrong-checksum-fails", len(got) == 1 and "checksum of full.zip" in got[0], got)
        got, _ = failures("", tag="v2")
        ok("M10-a-file-that-is-not-there-fails", len(got) == 1 and "was not downloaded" in got[0], got)
    got, _ = failures("", url="http://example.invalid")
    ok("M11-an-address-that-is-not-https-is-refused", len(got) == 1 and "not an https address" in got[0], got)
    M.unpack(release / "full.zip", folder / "unpacked")
    ok("M12-the-archives-one-folder-becomes-the-vault", (folder / "unpacked/VERSION").is_file())


def test_start() -> None:
    def start(*args: str, **env: str) -> subprocess.CompletedProcess:
        clean = {k: v for k, v in os.environ.items() if k not in (*M.NOT_A_MEMBERS, "PYTHONIOENCODING")}
        command = [sys.executable, str(SCRIPTS / "member_trial.py"), *args]
        return subprocess.run(command, capture_output=True, encoding="utf-8", env={**clean, **env}, check=False)

    for name in M.NOT_A_MEMBERS:
        r = start("new-user", "--source", "clone", **{name: "1"})
        ok(f"M13-with-{name}-set-the-trial-stops", r.returncode == 2 and f"{name} is set" in r.stdout, r)
    with tempfile.TemporaryDirectory() as name:
        for tool in ("uv", "uv.exe"):
            Path(name, tool).write_bytes(b"")
            Path(name, tool).chmod(0o755)
        r = start("new-user", "--source", "clone", "--install-tools", PATH=name)
    ok("M14-with-uv-on-path-install-tools-stops", r.returncode == 2 and "uv is on PATH already" in r.stdout, r)
    with tempfile.TemporaryDirectory() as name:
        archive = Path(name, "no-such.zip")  # the trial's own folder has an Arabic name, and this console has cp1252
        r = start("new-user", "--source", "zip", "--archive", str(archive), PYTHONIOENCODING="cp1252")
    ok("M15-a-plain-windows-console-can-print-the-log", r.returncode == 1 and M.ARABIC in r.stdout, r)


def clears_first(text: str) -> bool:
    """A setup.cmd that empties PSModulePath, for itself only, before it starts Windows PowerShell."""
    lines = [line.strip().lower() for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("powershell")), -1)
    before = lines[: max(start, 0)]
    return "setlocal" in before and 'set "psmodulepath="' in before[before.index("setlocal") :]


def test_setup_cmd(folder: Path) -> None:
    """Under PowerShell 7, cmd hands its module path on, and Windows PowerShell 5.1 then lacks Get-FileHash."""
    shipped = HERE.parents[1] / "setup.cmd"
    text = shipped.read_text(encoding="utf-8")
    ok("M16-setup-cmd-clears-the-module-path-before-it-starts-powershell", clears_first(text), text)
    without = "\n".join(line for line in text.splitlines() if "PSModulePath=" not in line)
    ok("M17-a-setup-cmd-that-does-not-is-seen", not clears_first(without), without)
    t = M.Trial(folder)
    t.env = M.with_changes(t.env, {"PSModulePath": "of-version-7"})
    show = [sys.executable, "-c", "import os; print({k.upper(): v for k, v in os.environ.items()}.get('PSMODULEPATH'))"]
    (kept, _), (dropped, _) = (
        logged(lambda: t.run(show, folder)),
        logged(lambda: t.run(show, folder, PSModulePath=None)),
    )
    ok("M18-the-trial-can-leave-a-variable-out", (kept.text.strip(), dropped.text.strip()) == ("of-version-7", "None"))
    base, more = {"PSMODULEPATH": "inherited", "KEPT": "1"}, {"PSModulePath": None, "Kept": "2"}
    got = M.with_changes(base, more, any_case=True), M.with_changes(base, more, any_case=False)
    want = {"Kept": "2"}, {**base, "Kept": "2"}
    ok("M25-windows-takes-two-spellings-of-a-name-for-one", got == want, got)
    if os.name != "nt":
        return
    shutil.copy(shipped, folder / "setup.cmd")
    M.write(folder / "setup.ps1", "Write-Output $env:PSModulePath\nWrite-Output $args\nexit 3\n")
    env = M.with_changes(dict(os.environ), {"PSModulePath": str(folder / "of-version-7")})
    r = subprocess.run([*M.SETUP, "--check"], cwd=folder, env=env, capture_output=True, check=False)
    good = r.returncode == 3 and b"--check" in r.stdout and b"of-version-7" not in r.stdout
    ok("M19-on-windows-the-inherited-path-is-gone-and-the-exit-code-comes-back", good, r)


def tar_paths(text: str) -> list[str]:
    """The lines of a workflow that give tar a path of the runner: tar reads the backslashes of a Windows path."""
    joined = re.sub(r"\\\n\s*", " ", text)
    code = [line.strip() for line in joined.splitlines() if not line.strip().startswith("#")]
    path = r"\btar\s[^|;&)]*(RUNNER_TEMP|GITHUB_WORKSPACE|runner\.temp|github\.workspace|TEMP\b|TMP\b)"
    return [line for line in code if re.search(path, line)]


def test_workflows() -> None:
    files = sorted((SCRIPTS.parent / "workflows").glob("*.yml"))
    bad = [f"{f.name}: {line}" for f in files for line in tar_paths(f.read_text(encoding="utf-8"))]
    ok("M20-no-workflow-gives-tar-a-path-of-the-runner", files and not bad, bad)
    faulty = ('x | tar -x -C "$RUNNER_TEMP/next"', "tar xf ${{ runner.temp }}/a.tar", 'tar -x \\\n  -C "$RUNNER_TEMP"')
    fine = ('x | (cd "$RUNNER_TEMP/next" && tar -x)', '# tar -C "$RUNNER_TEMP"', 'tar -x; ls "$RUNNER_TEMP"')
    seen = [len(tar_paths(x)) for x in (*faulty, *fine)]
    ok("M21-a-workflow-that-does-is-seen", seen == [1, 1, 1, 0, 0, 0], seen)


def started(folder: Path, wrapper: str, stage: str = "agent_start") -> list[str]:
    """The failures of one stage in a vault whose vault-python is this script."""
    vault = folder / "Omar's vault"
    path = vault / "AI-Agent/vault-python"
    M.write(path, "#!/bin/sh\n" + wrapper)
    path.chmod(0o755)
    trial = M.NewUser(M.Trial(folder), argparse.Namespace(source="clone"))
    trial.vault = vault
    logged(getattr(trial, stage))
    return trial.t.failures


def test_agent_start(folder: Path) -> None:
    """The bash of Git for Windows is found, and a vault-python that takes another Python is seen."""
    M.write(folder / "Git/bin/bash.exe", "")
    found = M.shell_beside(folder / "Git/mingw64/libexec/git-core")
    ok("M22-the-bash-beside-git-is-found", Path(found) == folder / "Git/bin/bash.exe", found)
    if M.WINDOWS:
        return  # the stand-in below is a shell script for the other systems; there the new-user jobs run the real one
    env = 'if [ "$1" = --env ]; then printf \'python="%s"\\nVAULT="%s"\\n\' "$PWD/PYTHON" "$PWD"; exit 0; fi\n'
    state = "printf '## git (last 7 days)\\nhead\\tHEAD\\nGATE CLEAR blocking=0\\n'\n"
    good = env.replace("PYTHON", ".venv/bin/python") + state.replace("HEAD", "1a2b3c4")
    ok("M23-a-sound-start-has-no-failure", started(folder / "good", good) == [])
    warning = "echo 'vault-python: no .venv or pinned library folder found' >&2\n"
    bad = env.replace("PYTHON", "usr/python3") + warning + state.replace("HEAD", "unavailable").replace("CLEAR", "RED")
    seen = started(folder / "bad", bad)
    ok("M24-another-python-a-warning-and-a-lost-state-are-seen", len(seen) == 4, seen)


def test_first_hour(folder: Path) -> None:
    """The parts of the first hour that no real install is needed for: a red one has to be seen."""
    with zipfile.ZipFile(folder / "a.zip", "w") as z:
        info = zipfile.ZipInfo("Stratum-main/run")
        info.create_system, info.external_attr = 3, 0o100755 << 16
        z.writestr(info, "x")
    M.unpack(folder / "a.zip", folder / "with", modes=True)
    M.unpack(folder / "a.zip", folder / "without")
    if M.WINDOWS:
        return  # no file modes there, and the stand-ins below are shell scripts
    got = [os.access(folder / name / "run", os.X_OK) for name in ("with", "without")]
    ok("M26-a-zip-is-unpacked-with-and-without-its-file-modes", got == [True, False], got)
    say = f"echo '{M.NOT_SET_UP}' >&2\necho 'Set it up with: sh setup.sh --install-tools' >&2\nexit 3\n"
    ok("M27-a-start-that-says-it-is-not-set-up-has-no-failure", started(folder / "says", say, "before_setup") == [])
    seen = started(folder / "traces", "echo 'Traceback (most recent call last):' >&2\nexit 1\n", "before_setup")
    ok("M28-a-start-that-ends-in-an-error-trace-is-seen", len(seen) == 3, seen)
    trial = M.NewUser(M.Trial(folder), argparse.Namespace(source="zip"))
    trial.vault = folder / "vault"
    done, place = "setup: done. Run: x\n", "WARN [place-temporary] This folder is temporary.\n     fix: x\n"
    still, other = "setup: done, with the steps above still open.\n", "WARN [origin-public] origin is public.\n"
    for name, own_folder, text, wanted in (
        ("M31-done-is-done", folder, done, 0),
        ("M32-a-warning-in-a-folder-that-stays-is-seen", folder, other + still, 2),
        ("M33-a-temporary-folder-has-its-one-warning", None, place + still, 0),
        ("M34-another-warning-beside-it-is-seen", None, place + other + still, 1),
        ("M35-a-line-of-the-shell-part-is-seen", None, "setup: warning: x\n" + place + still, 1),
    ):
        ending = M.NewUser(M.Trial(folder), argparse.Namespace(source="clone", folder=own_folder))
        logged(lambda ending=ending, text=text: ending.setup_ending(text))
        ok(name, len(ending.t.failures) == wanted, ending.t.failures)
    zipped, tree = (
        ["a.md", ".vault-release/base/a.md"],
        ["a.md", ".vault-release/base/a.md", M.NOT_IN_THE_ZIP, "own.yml"],
    )
    for name, saved, source, wanted in (
        ("M37-a-clone-with-every-file-is-as-the-release", [*tree, "note.md"], "clone", []),
        ("M38-the-release-zip-may-lack-its-one-file", [*zipped, "note.md"], "zip", []),
        ("M39-a-clone-may-not-lack-it", zipped, "clone", [M.NOT_IN_THE_ZIP]),
        ("M40-a-second-file-that-differs-is-seen", zipped[:1], "zip", zipped[1:]),
    ):
        got = M.saved_otherwise(tree, saved, ["a.md"], source)
        ok(name, got == wanted, got)
    kept, other = M.KEPT_OUT_OF_A_ZIP_VAULT, ".obsidian/plugins/quickadd/data.json"
    both, packed = ["a.md", kept, other], M.NOT_IN_THE_ZIP
    for name, saved, source, wanted in (
        ("M41-a-zip-vault-may-lack-the-keyed-settings", [packed, "a.md", other], "zip", [packed]),
        ("M42-a-clone-may-not-lack-them", ["a.md", other, packed], "clone", [kept]),
        ("M43-a-zip-vault-may-not-lack-another-plugins-settings", ["a.md"], "zip", [other]),
        ("M44-a-zip-vault-that-saves-the-keyed-settings-is-seen", both, "zip", [kept]),
        ("M45-a-vault-from-githubs-zip-may-lack-the-keyed-settings", ["a.md", other, packed], "github-zip", []),
        ("M46-it-may-not-lack-the-release-zips-file", ["a.md", other], "github-zip", [packed]),
        ("M47-it-may-not-save-the-keyed-settings", [*both, packed], "github-zip", [kept]),
    ):
        got = M.saved_otherwise([*both, packed], saved, ["a.md", kept, other], source)
        ok(name, got == wanted, got)
    trial.without_gh()
    trial.t.run(["gh", "api"], folder, want=None)
    ok("M36-a-call-of-githubs-program-leaves-a-trace", (trial.tools / "gh.log").is_file())
    trial.t.git(folder, "init", "-q", "--bare", "there.git")
    trial.t.git(folder, "init", "-q", "-b", "main", "vault")
    who = ("-c", "user.name=A", "-c", "user.email=a@example.invalid")
    trial.t.git(trial.vault, *who, "commit", "-q", "--allow-empty", "-m", "one")
    logged(trial.push_nowhere)
    ok("M29-a-push-that-goes-nowhere-has-no-failure", trial.t.failures == [], trial.t.failures)
    trial.t.git(trial.vault, "remote", "add", "origin", str(folder / "there.git"))
    trial.t.git(trial.vault, "config", "push.autoSetupRemote", "true")
    logged(trial.push_nowhere)
    ok("M30-a-push-that-arrives-somewhere-is-seen", len(trial.t.failures) == 2, trial.t.failures)


def main() -> int:
    for test in (
        test_two_faults,
        test_update_that_does_nothing,
        test_comparisons,
        test_download,
        test_setup_cmd,
        test_agent_start,
        test_first_hour,
    ):
        with tempfile.TemporaryDirectory(prefix="mtt") as name:
            test(Path(name).resolve())
    test_start()
    test_workflows()
    failed = [x for x in R if not x[1]]
    for name, passed, got in R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {ascii(got)}"))
    print(f"MEMBER-TRIAL-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
