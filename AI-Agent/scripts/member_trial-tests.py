#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""member_trial-tests (SHW-T08): a fault in the trial of a new user or a member reaches its last lines and exit code.

The trial itself installs a release and runs in the CI. Here its parts meet planted faults: two that do not depend on
each other, an update that changes nothing, a comparison whose git fails or gives nothing, a download that is wrong.
The published release is a stand-in on this machine; nothing reaches the network.
Usage: AI-Agent/vault-python AI-Agent/scripts/member_trial-tests.py"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.server
import importlib.util
import io
import os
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


def main() -> int:
    for test in (test_two_faults, test_update_that_does_nothing, test_comparisons, test_download):
        with tempfile.TemporaryDirectory(prefix="mtt") as name:
            test(Path(name).resolve())
    test_start()
    failed = [x for x in R if not x[1]]
    for name, passed, got in R:
        print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {ascii(got)}"))
    print(f"MEMBER-TRIAL-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
