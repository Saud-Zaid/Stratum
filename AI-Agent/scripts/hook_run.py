#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""hook_run.py (SSR-T01): the steps of a commit hook in one Python process, instead of one process each.

Every step is the same script, started as the hook starts it, with the same text, order and exit code. The hooks call
it; it is not a command for a person.

Usage: hook_run.py pre-commit <hooks folder>
       hook_run.py commit-msg <hooks folder> <message file>

Exit 10  every step of the hook ran and passed: the commit goes on. No other code means that.
Exit 3   a step refused: the commit stops.
Exit 4   the hook or its library is not this release's own text: nothing was run.
Any other exit, 0 too, means that the runner broke. After 4 or a break the hook runs its steps one by one.
With STRATUM_HOOK_TRACE=<file> it adds one line at its end: hook, fast or chain, exit code, the steps it finished,
and whether stderr is a terminal.
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import io
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Iterator
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType, TracebackType
from typing import NamedTuple

try:
    import git_memo
except ImportError:
    raise SystemExit(1) from None  # one line from the hook, and the chain runs

PASSED, REFUSED, NOT_OWN, NO_ANSWER = 10, 3, 4, 5
MARKER = b"# stratum: the fast path"
LIBRARY = "stratum-hooklib.sh"
TOOLS = "AI-Agent/scripts/"
HOOK_HASHES = {
    "pre-commit": "e7d142030133d581882216b0df0bfe5b5c0ffacfcb42458caebbf2620e67e693",
    "commit-msg": "d48f97d40fed91ed320c695e6cd901c3a62c63a549f78b2dad394d1ff8027ed1",
}
LIBRARY_HASH = "675d8fc9ca16b05db5db8e190db1cb262f17f350fa37d2d133fc664d108b44b3"
# The library judges a failure that already happened: the step is not run again.
SCRIPT = (
    '. "$1" || exit 1; code=$2; shift 2; out=$(cat); '
    'stratum_failed() { printf "%s\\n" "$out"; return "$code"; }; stratum_privacy "$@"'
)


class Step(NamedTuple):
    """One step of a hook.

    kind: privacy (the library judges a failure), rules (git_rules), stop (any failure refuses), refusal (3 refuses),
    warn (3 refuses, another failure prints `lost`), go (never refuses).
    feed: what its stdin holds; with none it keeps the hook's own. only: run it when this file is staged."""

    script: str
    args: tuple[str, ...]
    kind: str
    feed: str = ""
    lost: str = ""
    only: str = ""


PRE_COMMIT = (
    Step("privacy_local", ("--staged",), "privacy"),
    Step("progress_check", (), "go", "progress"),
    Step(
        "folder_check",
        ("--staged",),
        "warn",
        "added",
        "AI-Agent/scripts/folder_check.py failed (exit {}); the commit goes on without the folder and name check.",
    ),
    Step("team_mode", ("check-staged",), "refusal", "names"),
    Step("large_attachments", ("--staged",), "go", "new"),
    Step("readme_check", ("--warn",), "go", only="README.md"),
    Step(
        "project_repo",
        ("staged",),
        "warn",
        lost="AI-Agent/scripts/project_repo.py staged failed (exit {}); the commit goes on without the project check.",
    ),
    Step("audit", ("--ratchet",), "stop"),
    Step("consumer_suites", ("--staged", "--run"), "stop"),
)
COMMIT_MSG = (
    Step("privacy_local", ("message", "$1"), "privacy"),
    Step("git_rules", ("message", "$1"), "rules"),
)
STEPS = {"pre-commit": PRE_COMMIT, "commit-msg": COMMIT_MSG}


class NoAnswer(Exception):
    """git did not answer as it should: no step is fed from a guess."""


# ---- the hook this runner was written for ----------------------------------------------------------------------------
def digest(data: bytes) -> str:
    """The SHA-256 of a shell text without its comment lines, empty lines and CR."""
    lines = data.replace(b"\r", b"").split(b"\n")
    kept = [line for line in lines if line.strip() and not line.lstrip().startswith(b"#")]
    return hashlib.sha256(b"\n".join(kept)).hexdigest()


def hook_digest(data: bytes) -> str | None:
    """The digest of a hook from its marker line to the end; None without exactly one marker."""
    lines = data.replace(b"\r", b"").split(b"\n")
    at = [number for number, line in enumerate(lines) if line == MARKER]
    return digest(b"\n".join(lines[at[0] :])) if len(at) == 1 else None


def release_text(folder: Path, hook: str) -> bool:
    """The hook from its marker on, and the whole library, are this release's."""
    try:
        own = hook_digest((folder / hook).read_bytes()) == HOOK_HASHES[hook]
        return own and digest((folder / LIBRARY).read_bytes()) == LIBRARY_HASH
    except OSError:
        return False


# ---- one step, as a process of its own ----------------------------------------------------------------------------
def flush() -> None:
    """Send out what is buffered; a stream that cannot be written changes no decision."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            stream.flush()


@contextlib.contextmanager
def apart() -> Iterator[None]:
    """What a process of its own would not hand to the next step is put back."""
    argv, path, main_module = sys.argv, list(sys.path), sys.modules.get("__main__")
    env, folder = dict(os.environ), os.getcwd()
    streams = (sys.stdin, sys.stdout, sys.stderr)
    forms = [(s, s.encoding, s.errors) for s in streams[1:] if hasattr(s, "reconfigure")]
    try:
        yield
    finally:
        flush()
        sys.stdin, sys.stdout, sys.stderr = streams
        for stream, encoding, errors in forms:
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding=encoding, errors=errors)
        sys.argv, sys.path[:] = argv, path
        sys.modules["__main__"] = main_module
        if dict(os.environ) != env:
            os.environ.clear()
            os.environ.update(env)
        os.chdir(folder)


def flush_out() -> None:
    """Send out stdout, as Python does before an error's lines."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        sys.stdout.flush()


def exit_code(value: object) -> int:
    """The exit code that `sys.exit(value)` gives a process."""
    if value is None:
        return 0
    if isinstance(value, int):
        return value if os.name == "nt" else value & 0xFF
    flush_out()  # Python sends out stdout before it prints why it ends
    print(value, file=sys.stderr)
    return 1


def own_frames(trace: TracebackType | None, path: str) -> TracebackType | None:
    """The traceback from the script's first frame on."""
    while trace and trace.tb_frame.f_code.co_filename != path:
        trace = trace.tb_next
    return trace


def as_command(script: str, args: list[str]) -> int:
    """Run a script as `python AI-Agent/scripts/<script>.py args` does, in this process; its exit code."""
    relative = f"{TOOLS}{script}.py"
    path = os.path.abspath(relative)
    loader = SourceFileLoader("__main__", path)
    module = ModuleType("__main__")
    module.__dict__.update(__file__=path, __loader__=loader, __builtins__=builtins)
    sys.modules["__main__"] = module
    sys.argv = [relative, *args]
    try:
        code = loader.get_code("__main__")
    except OSError as e:
        print(f"{sys.executable}: can't open file '{path}': [Errno {e.errno}] {e.strerror}", file=sys.stderr)
        return 2
    except (SyntaxError, ValueError) as e:
        sys.stderr.write("".join(traceback.format_exception_only(e)))
        return 1
    try:
        try:
            exec(code, module.__dict__)  # the release's own script, as the hook would run it
        except (SystemExit, KeyboardInterrupt):
            raise
        except BaseException as e:
            flush_out()
            traceback.print_exception(type(e), e, own_frames(e.__traceback__, path))
            raise SystemExit(1) from e
    except SystemExit as e:
        return exit_code(e.code)
    return 0


def box(held: io.BytesIO, stream: io.TextIOWrapper, at_once: bool) -> io.TextIOWrapper:
    """A text stream into memory with the form of a real one. No file descriptor is touched: on Windows a console
    stream looks its handle up at every write."""
    return io.TextIOWrapper(held, encoding=stream.encoding, errors=stream.errors, write_through=at_once)


def captured(script: str, args: list[str]) -> tuple[int, bytes]:
    """(exit code, output) of a step as the shell's `$(... 2>&1)` gives it, with no last newline. Both streams go to
    one buffer, as to one pipe: stderr at once, stdout when it is flushed."""
    held = io.BytesIO()
    with apart():
        sys.stdout = out = box(held, sys.stdout, False)
        sys.stderr = err = box(held, sys.stderr, True)
        code = as_command(script, args)
        for stream in (err, out):
            with contextlib.suppress(OSError, ValueError):
                stream.flush()
        data = held.getvalue().replace(b"\0", b"")
    return code, data.rstrip(b"\r\n" if os.name == "nt" else b"\n")


def emit(data: bytes) -> None:
    """One line, or lines, to stderr; a failure to print never changes a decision."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        sys.stderr.flush()
        sys.stderr.buffer.write(data + b"\n")
        sys.stderr.flush()


# ---- what git says about the commit ----------------------------------------------------------------------------------
def asked(*args: str) -> bytes:
    """git's output; anything but exit 0 ends the runner."""
    try:
        command = ["git", "-c", "core.quotepath=off", *args]
        done = subprocess.run(command, stdout=subprocess.PIPE, check=False)
    except OSError as e:
        raise NoAnswer from e
    if done.returncode:
        raise NoAnswer
    return done.stdout


RECORD = re.compile(rb":[0-7]{6} [0-7]{6} [0-9a-f]{40,64} [0-9a-f]{40,64} ([ACDMTUXB])")


def staged_rows() -> list[tuple[bytes, bytes]]:
    """(status, path) of every staged change."""
    data = asked("diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames")
    parts = data.split(b"\0")
    if parts.pop() or len(parts) % 2:
        raise NoAnswer
    rows = []
    for head, path in zip(parts[::2], parts[1::2], strict=True):
        found = RECORD.fullmatch(head)
        if not found or not path:
            raise NoAnswer
        rows.append((found[1], path))
    return rows


def name_list(rows: list[tuple[bytes, bytes]], only: bytes, *options: str) -> bytes:
    """The names, one a line, as `git diff --cached --name-only` prints them with core.quotePath off."""
    if any(re.search(rb'[\x00-\x1f\x7f"\\]', path) for _, path in rows):  # git quotes such a name
        return asked("-c", "core.quotePath=false", "diff", "--cached", "--name-only", *options)
    return b"".join(path + b"\n" for status, path in rows if not only or status == only)


def fed(feed: str, rows: list[tuple[bytes, bytes]]) -> bytes:
    """The input that the chain pipes into a step."""
    statuses = {status for status, _ in rows}
    if feed == "progress":
        if not any(path.startswith(b"01-Projects/") for _, path in rows):
            return b""
        return asked("-c", "core.quotePath=false", "diff", "--cached", "-U0", "--no-color", "--", "01-Projects/")
    if feed == "added":
        if {b"A", b"D"} <= statuses:  # a rename is possible, so git looks for it
            return asked("diff", "--cached", "--name-status", "-z", "-M", "--diff-filter=AR")
        return b"".join(b"A\0" + path + b"\0" for status, path in rows if status == b"A")
    if feed == "names":
        return name_list(rows, b"", "--no-renames")
    return name_list(rows, b"A", "--diff-filter=A", "--no-renames")


# ---- the steps of a hook ---------------------------------------------------------------------------------------------
def judged_by_library(folder: Path, step: str, code: int, said: bytes) -> bool:
    """stratum_privacy of the library on a failure that already happened: True to go on. Any doubt stops."""
    library = (folder / LIBRARY).as_posix()
    command = ["sh", "-c", SCRIPT, "sh", library, str(code), "commit", "stratum_failed"]
    flush()
    try:
        done = subprocess.run([*command, f"{TOOLS}privacy_local.py", step], input=said, check=False)
    except OSError:
        done = None
    if done is not None and done.returncode in (0, 1):
        return done.returncode == 0
    emit(said)
    emit(
        f"error: the commit is stopped: {TOOLS}privacy_local.py {step} failed (exit {code}), and the check for local "
        "notes could not be judged. Give this line to your agent.".encode()
    )
    return False


def privacy_step(folder: Path, args: list[str]) -> bool:
    """True when the commit goes on."""
    code, said = captured("privacy_local", args)
    if code in (0, REFUSED):
        if said:
            emit(said)
        return code == 0
    return judged_by_library(folder, args[0], code, said)


def rules_step(args: list[str]) -> bool:
    """stratum_rules: the lines of a refusal are shown, and a broken check only warns."""
    code, said = captured("git_rules", args)
    if code == REFUSED:
        emit(said)
    elif code:
        last = said.split(b"\n")[-1].decode("utf-8", "surrogateescape")
        text = (
            f"warning: {TOOLS}git_rules.py {args[0]} failed (exit {code}: {last}); the commit goes on without this "
            "check. Give this line to your agent."
        )
        emit(text.encode("utf-8", "surrogateescape"))
    return code != REFUSED


def plain_step(step: Step, data: bytes | None) -> bool:
    """A step whose lines go straight out."""
    with apart():
        if data is not None:
            sys.stdin = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="surrogateescape")
        code = as_command(step.script, list(step.args))
    if step.kind == "stop":
        return code == 0
    if step.kind == "warn" and code not in (0, REFUSED):
        emit(("warning: " + step.lost.format(code)).encode())
    return step.kind == "go" or code != REFUSED


def run_hook(hook: str, folder: Path, message: str, done: list[str]) -> int:
    """The steps in today's order; `done` grows by each one that finished."""
    if not release_text(folder, hook):
        return NOT_OWN
    git_memo.start()
    rows: list | None = None
    for step in STEPS[hook]:
        args = [message if a == "$1" else a for a in step.args]
        if (step.feed or step.only) and rows is None:  # after the privacy step, which may change the index
            rows = staged_rows()
        if step.kind == "privacy":
            goes_on = privacy_step(folder, args)
        elif step.kind == "rules":
            goes_on = rules_step(args)
        elif step.only and not any(p == step.only.encode() or p.startswith(step.only.encode() + b"/") for _, p in rows):
            goes_on = True
        else:
            goes_on = plain_step(step, fed(step.feed, rows) if step.feed else None)
        if not goes_on:
            return REFUSED
        done.append(step.script)
    return PASSED if len(done) == len(STEPS[hook]) else 1


def trace(hook: str, code: int, done: list[str]) -> None:
    """The line that says which path decided; it changes nothing."""
    file = os.environ.get("STRATUM_HOOK_TRACE")
    if not file:
        return
    path = "fast" if code in (PASSED, REFUSED) else "chain"
    with contextlib.suppress(OSError, ValueError, AttributeError, ImportError):
        terminal = "terminal" if sys.stderr.isatty() else "piped"
        sys.path.append(str(Path(__file__).resolve().parents[1] / "schema"))
        from file_lock import write_run_line

        write_run_line(Path(file), f"{hook}\t{path}\t{code}\t{','.join(done)}\t{terminal}\n")


def main(argv: list[str]) -> int:
    """See the module text."""
    hook, folder = argv[0], Path(argv[1])
    done: list[str] = []
    try:
        code = run_hook(hook, folder, argv[2] if len(argv) > 2 else "", done)
    except NoAnswer:
        code = NO_ANSWER
    trace(hook, code, done)
    return code


def leave(code: int) -> int:
    """The code to exit with. A refusal must not turn into another code when a stream cannot be written at the end."""
    flush()
    if code == REFUSED:
        os._exit(code)
    return code


if __name__ == "__main__":
    sys.exit(leave(main(sys.argv[1:])))
