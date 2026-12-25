# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for what state.py says about files that stay on this machine (SHW-T121): the lines of the session start
(T97-T99) and the notice of an old hook (T100-T101). They were part of state-tests.py. They are what a change of
privacy_local.py can break there, so a save of it runs this suite and not the whole one, which takes minutes.
Usage: state_local-tests [inner]      `inner`: without T133, which runs this file once more that way"""

import contextlib
import io
import os
import subprocess as _sp
import sys
import tempfile
from pathlib import Path

import privacy_local as PL
import state as S
from _vaultlib import rmtree_force, scrub_git_env

# The hook runs this suite with GIT_INDEX_FILE, and in a linked working tree with GIT_DIR. Left in place, T98 would work
# on the commit that is being made and on the list of the owner's own vault.
scrub_git_env()

_print_local_files = S.print_local_files
R = []


def _sweep(folder: str | Path) -> None:
    """Remove the folder of some cases at their end. On Windows another program may still hold a file of it; that
    leaves the folder to the test runner and must not end the suite before its verdict."""
    try:
        rmtree_force(folder)
    except OSError as e:
        print(f"LEFT {folder}: {e}")


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


_genv = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _fgit(root: Path, *a: str, when: int = 0) -> None:
    """git in the scratch vault, past every hook; `when` sets the commit's time."""
    extra = {"GIT_COMMITTER_DATE": f"{when} +0000", "GIT_AUTHOR_DATE": f"{when} +0000"} if when else {}
    who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.hooksPath=/dev/null")
    _sp.run(["git", "-C", str(root), *who, *a], capture_output=True, check=True, env=_genv | extra)


# T97-T99 (SHW-T05, condition 25): what happened to a local note is told once at the session start, under one heading


def _started(vault: Path) -> str:
    """The local-files part of the session start in `vault`."""
    kept, S.VAULT = S.VAULT, vault
    try:
        with contextlib.redirect_stdout(io.StringIO()) as said:
            _print_local_files()
    finally:
        S.VAULT = kept
    return said.getvalue()


_pv = Path(tempfile.mkdtemp(prefix="state-local-")).resolve()
try:
    ok(
        "T97-local-files-nothing-without-a-notice-or-without-git",
        _started(_pv) == "" and _fgit(_pv, "init", "-q") is None and _started(_pv) == "",
        _started(_pv),
    )
    _note = _pv / "health.md"
    _note.write_text("---\ntype: note\nprivacy: local\n---\nmine\n", encoding="utf-8")
    _fgit(_pv, "add", "-A")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        _rc = PL.main(["--root", str(_pv), "--staged"])
    _one, _two = _started(_pv), _started(_pv)
    ok(
        "T98-local-files-told-once-under-one-heading",
        _rc == 0
        and _one.startswith("## local files\n")
        and "health.md" in _one
        and "no copy on GitHub" in _one
        and _one.count("## ") == 1
        and _two == "",
        (_rc, _one, _two),
    )
    _note.write_text("---\ntype: note\nprivacy: private\n---\nmine\n", encoding="utf-8")
    _was, _said = PL.listed(_pv), _started(_pv)
    ok(
        "T99-local-files-a-value-typed-back-leaves-the-list",
        _was == ["health.md"] and PL.listed(_pv) == [] and "health.md" in _said,
        (_was, _said),
    )
finally:
    _sweep(_pv)

# T100-T101 (SHW-T51): an old hook is named once at the session start, with the doctor's command
_ov = Path(tempfile.mkdtemp(prefix="state-hooks-")).resolve()
_step = '"$PY" AI-Agent/scripts/privacy_local.py {} || exit 1\n'
try:
    (_ov / ".githooks").mkdir()
    for _h, _w in PL.HOOKS.items():
        (_ov / ".githooks" / _h).write_text("#!/bin/sh\n" + _step.format(_w), encoding="utf-8")
        (_ov / ".githooks" / _h).chmod(0o755)
    (_ov / ".githooks/pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    _bare = S.old_hooks_alert(_ov)
    _fgit(_ov, "init", "-q")
    _w = S.old_hooks_alert(_ov)
    ok(
        "T100-old-hooks-one-line-with-the-command",
        _bare == []
        and len(_w) == 1
        and ".githooks/pre-push may" in _w[0]
        and "vault_doctor.py --check" in _w[0]
        and "pre-commit" not in _w[0],
        (_bare, _w),
    )
    (_ov / ".githooks/pre-push").write_text("#!/bin/sh\n" + _step.format("push-check"), encoding="utf-8")
    ok("T101-old-hooks-silent-with-the-new-ones", S.old_hooks_alert(_ov) == [], S.old_hooks_alert(_ov))
finally:
    _sweep(_ov)

# T134 (SHW-T121): the whole session start as a session runs it, in a vault with one note on the local list
_wv = Path(tempfile.mkdtemp(prefix="state-start-")).resolve() / "vault"
try:
    _wv.mkdir()
    _fgit(_wv, "init", "-q")
    (_wv / "health.md").write_text("---\ntype: note\nprivacy: local\n---\nmine\n", encoding="utf-8")
    _fgit(_wv, "add", "-A")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        PL.main(["--root", str(_wv), "--staged"])
    _run = _sp.run(
        [sys.executable, S.__file__],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=os.environ | {"VAULT": str(_wv), "STRATUM_NET_LOG": str(_wv.parent / "net.log"), "STRATUM_SKIP_NET": "1"},
        cwd=_wv,
        timeout=120,
        check=False,
    )
    _before, _head, _rest = _run.stdout.partition("## local files\n")
    _told, _next, _after = _rest.partition("## active work")
    ok(
        "T134-the-session-start-tells-a-local-note-and-goes-on",
        _run.returncode == 0 and _head and _next and "health.md" in _told,
        (_run.returncode, _run.stdout[-400:], _run.stderr[-300:]),
    )
finally:
    _sweep(_wv.parent)

# T133 (SHW-T121): the suite as a hook starts it, with git's variables on another repository, leaves that one as it was


def _files(folder: Path) -> dict:
    """Every file under `folder` with its bytes."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


if sys.argv[1:] != ["inner"]:
    _hv = Path(tempfile.mkdtemp(prefix="state-hook-")).resolve()
    try:
        _fgit(_hv, "init", "-q")
        (_hv / "mine.md").write_text("---\ntype: note\nprivacy: local\n---\nmine\n", encoding="utf-8")
        _fgit(_hv, "add", "-A")
        _was = _files(_hv)
        _hook = {"GIT_DIR": str(_hv / ".git"), "GIT_INDEX_FILE": str(_hv / ".git/index")}
        _run = _sp.run(
            [sys.executable, __file__, "inner"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=os.environ | _hook,
            cwd=_hv,
            check=False,
        )
        _now = _files(_hv)
        ok(
            "T133-a-hook-s-variables-do-not-reach-the-checks",
            _run.returncode == 0 and ".git/index" in _was and _now == _was,
            (
                sorted(p for p in _was.keys() | _now.keys() if _was.get(p) != _now.get(p)),
                _run.stdout,
                _run.stderr[-300:],
            ),
        )
    finally:
        _sweep(_hv)


F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"STATE-LOCAL-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
