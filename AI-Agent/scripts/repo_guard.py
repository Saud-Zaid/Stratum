#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""repo_guard.py: one home repository per agent session.

In nested vaults (a vault, a Stratum copy inside it, a code project inside that) a shell command can reach another
level's git: `git -C`, `cd X && git`, `--git-dir`, `GIT_DIR=`, a subshell, `bash -c`. This guard reads a command line
before it runs and reports:
  other-repo     a git call whose repository is not the session's home repository
  no-git         a git call in a folder holding .stratum-project whose own .git is missing (it runs one level up)
  clean-ff       `git clean` with force given twice: it deletes nested repositories with their history
  add-all-child  `git add -A` / `--all` / `.` where a child repository is not ignored (it is staged as a gitlink)
  unresolved     a folder the guard cannot know before the command runs ($VAR, $(...), cd -); never denied

Usage:
  repo_guard.py check [--home DIR] [--cwd DIR] -- <command line>    one command line; prints one line per finding
  repo_guard.py argv  [--home DIR] [--cwd DIR] -- <git arguments>   one git call (the git shim of agent-shims/)
  repo_guard.py hook                                                the PreToolUse hook: JSON on stdin with
                                                                    tool_name, tool_input.command and cwd
The home repository: --home, else STRATUM_HOME_REPO, else CLAUDE_PROJECT_DIR, else the repository holding the folder
the command starts in. Mode: STRATUM_REPO_GUARD (warn|block|off), else `- repo_guard: warn|block|off` in the home's
AI-Agent/owner.md; warn by default, so findings are printed and nothing is stopped. Exit 0, or 2 when the mode is
block and a finding other than unresolved was made (the hook then denies the tool call). Standard library only.
"""
# The maintainer's stage labels, kept out of --help: this tool is S16c C1-C3.

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from owner_settings import owner_word

MARKER = ".stratum-project"
SEPARATORS = {";", "&&", "||", "|", "&", "|&", "\n"}
WRAPPERS = {"sudo", "command", "exec", "nohup", "time", "nice", "stdbuf", "timeout"}
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
SKIP = {".git", "node_modules", ".venv", ".obsidian", ".trash", ".vault-release"}
LOCAL_GIT_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT GIT_OBJECT_DIRECTORY GIT_DIR "
    "GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_GRAFT_FILE GIT_INDEX_FILE GIT_NO_REPLACE_OBJECTS GIT_REPLACE_REF_BASE "
    "GIT_PREFIX GIT_SHALLOW_FILE GIT_COMMON_DIR"
).split()


def find_repo(d: Path) -> Path | None:
    """The working tree root of the repository holding d: the nearest folder at or above d with a .git."""
    for p in (d, *d.parents):
        if (p / ".git").exists():
            return p
    return None


def nearest_marker(d: Path) -> Path | None:
    """The nearest folder at or above d holding the project marker."""
    for p in (d, *d.parents):
        if (p / MARKER).is_file():
            return p
    return None


def tokens(line: str) -> list[str]:
    """Shell words and operators; an unquoted newline is a separator. Raises ValueError on unbalanced quotes."""
    lex = shlex.shlex(line.replace("\r", ""), posix=True, punctuation_chars=";&|()<>")
    lex.whitespace = " \t"
    lex.whitespace_split = True
    lex.commenters = "#"
    out = []
    for t in lex:
        out.extend(_split_newlines(t))
    return out


def _split_newlines(t: str) -> list[str]:
    """A token holding unquoted newlines (shlex keeps them in a word) split into words and "\\n" separators."""
    if "\n" not in t:
        return [t]
    out: list[str] = []
    for i, part in enumerate(t.split("\n")):
        if i:
            out.append("\n")
        if part:
            out.append(part)
    return out


def resolved(base: Path | None, word: str) -> Path | None:
    """word as a folder relative to base; None when it cannot be known before the command runs."""
    if base is None or "$" in word or "`" in word or word == "-":
        return None
    word = os.path.expanduser(word)
    return Path(os.path.normpath(base / word))


class Guard:
    """The findings of one command line, read from its start folder against the home repository."""

    def __init__(self, home: Path | None, cwd: Path) -> None:
        self.home = home
        self.findings: list[tuple[str, str]] = []
        self.start = cwd

    def add(self, kind: str, msg: str) -> None:
        """Record one finding once."""
        if (kind, msg) not in self.findings:
            self.findings.append((kind, msg))

    def line(self, line: str, cwd: Path | None, env: dict | None = None) -> Path | None:
        """Read one command line; returns the folder it ends in (cd changes it, a subshell's cd does not leak)."""
        try:
            toks = tokens(line)
        except ValueError:
            self.add("unresolved", f"cannot read the command line: {line[:80]!r}")
            return cwd
        stack: list[Path | None] = []
        words: list[str] = []
        for t in [*toks, ";"]:
            if t in SEPARATORS or t in ("(", ")"):
                if words:
                    cwd = self.simple(words, cwd, dict(env or {}))
                    words = []
                if t == "(":
                    stack.append(cwd)
                elif t == ")" and stack:
                    cwd = stack.pop()
                continue
            words.append(t)
        return cwd

    def simple(self, words: list[str], cwd: Path | None, env: dict) -> Path | None:
        """One simple command: env assignments, wrappers, then cd / pushd / bash -c / git."""
        words = _strip_prefix(_drop_redirections(words), env)
        if not words:
            return cwd
        cmd = os.path.basename(words[0])
        if cmd in ("cd", "pushd"):
            target = next((w for w in words[1:] if not w.startswith("-") or w == "-"), "~")
            new = resolved(cwd, target)
            if new is None:
                self.add("unresolved", f"{cmd} {target}: the folder is known only when the command runs")
            return new
        if cmd in ("bash", "sh", "zsh", "dash") and "-c" in words[1:-1]:
            self.line(words[words.index("-c") + 1], cwd, env)
        elif cmd == "git":
            self.git(words[1:], cwd, env)
        return cwd

    def git(self, args: list[str], cwd: Path | None, env: dict) -> None:
        """One git call: where it runs, which repository that is, and what the subcommand does there."""
        where, git_dir, sub, rest = _git_globals(args, cwd, env.get("GIT_DIR"))
        gd = resolved(where, git_dir) if git_dir is not None else None
        if where is None or (git_dir is not None and gd is None):
            self.add("unresolved", f"git {sub}: the repository is known only when the command runs")
            return
        repo = (gd.parent if gd.name == ".git" else gd) if gd is not None else self.located(where, sub)
        # realpath: on macOS /var is a link to /private/var, and git reports the resolved path
        if self.home is not None and repo is not None and os.path.realpath(repo) != os.path.realpath(self.home):
            self.add("other-repo", f"git {sub} runs on {repo}, not on this session's home repository {self.home}")
        if sub == "clean" and _forces(rest) >= 2:
            self.add("clean-ff", f"git clean {' '.join(rest)} in {repo}: force given twice deletes nested repositories")
        if sub == "add" and repo is not None and _adds_all(rest):
            scope = repo if any(a in ("-A", "--all", ":/") for a in rest) else where
            for child in unignored_children(repo, scope):
                self.add(
                    "add-all-child",
                    f"git add {' '.join(rest)} in {repo} stages the child repository {child} as a gitlink: "
                    "add it to the ignore block (project_repo.py ignore)",
                )

    def located(self, where: Path, sub: str) -> Path | None:
        """The repository git finds from where; a marked folder without its own .git is a finding."""
        repo = find_repo(where)
        near = nearest_marker(where)
        if near is not None and (repo is None or repo in near.parents):
            self.add(
                "no-git",
                f"git {sub} in {near}: the folder holds {MARKER} but no .git, so git runs on "
                f"{repo or 'no repository'} (restore its .git, or run project_repo.py doctor)",
            )
        return repo


def _strip_prefix(words: list[str], env: dict) -> list[str]:
    """The words without leading NAME=value assignments (kept in env) and wrappers (env, sudo, timeout N, ...)."""
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        k, _, v = words.pop(0).partition("=")
        env[k] = v
    while words and (words[0] in WRAPPERS or words[0] == "env"):
        w = words.pop(0)
        while words and (words[0].startswith("-") or (w == "env" and "=" in words[0])):
            opt = words.pop(0)
            if w == "env" and not opt.startswith("-"):
                k, _, v = opt.partition("=")
                env[k] = v
        if w == "timeout" and words and re.match(r"^\d", words[0]):
            words.pop(0)
    return words


def _git_globals(args: list[str], cwd: Path | None, git_dir: str | None) -> tuple:
    """git's options before the subcommand: (folder after every -C, --git-dir or GIT_DIR, subcommand, its args)."""
    where, i = cwd, 0
    while i < len(args) and args[i].startswith("-"):
        name, eq, val = args[i].partition("=")
        if name in GIT_VALUE_OPTS and not eq:
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 1
        if name == "-C":
            where = resolved(where, val)
        elif name == "--git-dir":
            git_dir = val
        i += 1
    sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
    return where, git_dir, sub, rest


def _drop_redirections(words: list[str]) -> list[str]:
    """The words without `> file`, `2> file`, `< file` pairs."""
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
            continue
        if w in ("<", ">", ">>", "<<", "2>", "&>"):
            skip = True
            continue
        out.append(w)
    return out


def _forces(rest: list[str]) -> int:
    """How many times `git clean` is forced: -f, --force, and each f of a short-option cluster."""
    n = 0
    for a in rest:
        if a == "--":
            break
        if a == "--force":
            n += 1
        elif re.fullmatch(r"-[dfxXnqi]+", a):
            n += a.count("f")
    return n


def _adds_all(rest: list[str]) -> bool:
    """`git add` of everything: -A, --all, `.` or `:/`."""
    return any(a in ("-A", "--all", ".", ":/", "--no-ignore-removal") for a in rest)


def unignored_children(repo: Path, scope: Path) -> list[str]:
    """Folders below scope that are their own repository (a .git or a marker) and that repo does not ignore."""
    found = []
    for d, ds, fs in os.walk(scope):
        p = Path(d)
        if p != repo and (".git" in ds or ".git" in fs or MARKER in fs):
            found.append(p.relative_to(repo).as_posix())
            ds[:] = []
            continue
        ds[:] = [x for x in ds if x not in SKIP]
    env = {k: v for k, v in os.environ.items() if k not in LOCAL_GIT_ENV}
    out = []
    for rel in found:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-C", str(repo), "check-ignore", "-q", rel + "/"],
            capture_output=True,
            env=env,
            check=False,
        )
        if r.returncode:
            out.append(rel)
    return out


def mode_of(home: Path | None) -> str:
    """warn | block | off: STRATUM_REPO_GUARD, else the home's owner.md line, else warn."""
    m = os.environ.get("STRATUM_REPO_GUARD", "").strip().lower()
    if m in ("warn", "block", "off"):
        return m
    return owner_word(home, "repo_guard", "warn") if home else "warn"


def home_of(arg: str | None, cwd: Path) -> Path | None:
    """The session's home repository (see the module text)."""
    for h in (arg, os.environ.get("STRATUM_HOME_REPO"), os.environ.get("CLAUDE_PROJECT_DIR")):
        if h:
            return find_repo(Path(os.path.abspath(h))) or Path(os.path.abspath(h))
    return find_repo(cwd)


def verdict(line: str, cwd: Path, home: Path | None) -> tuple[list, int]:
    """The findings of one command line and its exit code under the mode."""
    mode = mode_of(home)
    if mode == "off":
        return [], 0
    g = Guard(home, cwd)
    g.line(line, cwd)
    serious = [f for f in g.findings if f[0] != "unresolved"]
    return g.findings, 2 if serious and mode == "block" else 0


def report(findings: list) -> str:
    """One line per finding: repo-guard, kind, message (tab-separated)."""
    return "\n".join(f"repo-guard\t{k}\t{m}" for k, m in findings)


def run_hook(stdin: str) -> int:
    """The PreToolUse hook: deny (exit 2, reason on stderr) in block mode, else a system message."""
    try:
        data = json.loads(stdin or "{}")
    except ValueError:
        return 0
    command = (data.get("tool_input") or {}).get("command")
    if data.get("tool_name") not in ("Bash", "bash", "shell") or not command:
        return 0
    cwd = Path(data.get("cwd") or os.getcwd())
    findings, rc = verdict(command, cwd, home_of(None, cwd))
    if not findings:
        return 0
    text = report(findings) + "\nSwitch: STRATUM_REPO_GUARD or AI-Agent/owner.md repo_guard (warn|block|off)."
    if rc:
        print(text, file=sys.stderr)
        return 2
    print(json.dumps({"systemMessage": text}))
    return 0


def main(argv: list[str] | None = None) -> int:
    """check, argv or hook (see the module text)."""
    # a finding that cannot be printed must not end the guard before its refusal
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    a = list(sys.argv[1:] if argv is None else argv)
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if a else 2
    if a[0] == "hook":
        # the bytes, not the text: on Windows a pipe is read as cp1252, and an Arabic name would stop the guard. A mark
        # at the start is dropped, and a byte that is no UTF-8 is kept as it is, so that its folder is still found
        return run_hook(sys.stdin.buffer.read().decode("utf-8-sig", "surrogateescape"))
    if a[0] not in ("check", "argv") or "--" not in a:
        print(__doc__, file=sys.stderr)
        return 2
    opts, rest = a[1 : a.index("--")], a[a.index("--") + 1 :]
    got = dict(zip(opts[0::2], opts[1::2]))
    cwd = Path(os.path.abspath(got.get("--cwd") or os.getcwd()))
    line = " ".join(rest) if a[0] == "check" else shlex.join(["git", *rest])
    findings, rc = verdict(line, cwd, home_of(got.get("--home"), cwd))
    if findings:
        print(report(findings))
    return rc


if __name__ == "__main__":
    sys.exit(main())
