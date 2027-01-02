#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""repo_guard-tests.py (S16c N4): the command guard on a table of command shapes, its modes, the hook and the shim.

Three levels in a scratch folder (v, v/st, v/st/code, each its own git and marker), a marked folder without .git
(v/nogit) and a repository outside (other). Each table row: a command line, its start folder, the home repository and
the finding kinds it must give. No command of the table is ever run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

scrub_git_env()  # a hook's GIT_DIR / GIT_INDEX_FILE must not reach the scratch repositories
import repo_guard as RG  # noqa: E402

R: list = []
TMP = Path(tempfile.mkdtemp(prefix="repo-guard-"))


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def repo(d: Path, marker: bool = True) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    if marker:
        (d / ".stratum-project").write_text(f"name: {d.name}\n", encoding="utf-8")
    return d


v = repo(TMP / "v")
st = repo(v / "st")
code = repo(st / "code")
(st / ".gitignore").write_text("code/\n", encoding="utf-8")
(v / "nogit").mkdir()
(v / "nogit/.stratum-project").write_text("name: nogit\n", encoding="utf-8")
(v / "AI-Agent").mkdir()
other = repo(TMP / "other", marker=False)
for k in ("STRATUM_REPO_GUARD", "STRATUM_HOME_REPO", "CLAUDE_PROJECT_DIR"):
    os.environ.pop(k, None)

TABLE = [
    ("git status", v, v, set()),
    ("git -C st status", v, v, {"other-repo"}),
    ("cd st && git commit -m x", v, v, {"other-repo"}),
    ("cd st; git push", v, v, {"other-repo"}),
    ("(cd st && git add f.md)", v, v, {"other-repo"}),
    ("(cd st && ls); git status", v, v, set()),
    ("git --git-dir=st/.git log", v, v, {"other-repo"}),
    ("git --git-dir st/.git log", v, v, {"other-repo"}),
    ("GIT_DIR=st/.git git status", v, v, {"other-repo"}),
    ("env GIT_DIR=st/.git git log", v, v, {"other-repo"}),
    ("git -C st -C code status", v, v, {"other-repo"}),
    ("git clean -ffdx", v, v, {"clean-ff"}),
    ("git clean -f -f -d", v, v, {"clean-ff"}),
    ("git clean --force --force", v, v, {"clean-ff"}),
    ("git clean -fd", v, v, set()),
    ("git clean -xdf", v, v, set()),
    ("git add -A", v, v, {"add-all-child"}),
    ("git add --all", v, v, {"add-all-child"}),
    ("git add .", v, v, {"add-all-child"}),
    ("git add notes.md", v, v, set()),
    ("git add -A", st, st, set()),
    ("cd nogit && git status", v, v, {"no-git"}),
    ("git -C ../other status", v, v, {"other-repo"}),
    ("ls && git log | head", v, v, set()),
    ('echo "git -C st status"', v, v, set()),
    ('bash -c "git -C st status"', v, v, {"other-repo"}),
    ("git -c core.pager=cat -C st status", v, v, {"other-repo"}),
    ("pushd st && git status", v, v, {"other-repo"}),
    ('cd "$HOME/x" && git status', v, v, {"unresolved"}),
    ("cd st && cd .. && git status", v, v, set()),
    ("sudo git -C st status", v, v, {"other-repo"}),
    ("git status\ngit -C st log", v, v, {"other-repo"}),
    ("timeout 5 git -C st fetch", v, v, {"other-repo"}),
    ("cd st && git clean -ffdx", v, v, {"other-repo", "clean-ff"}),
    ("git status 2> err.txt && git -C code log > out.txt", st, st, {"other-repo"}),
    ("git log --oneline -3", code, code, set()),
]
for i, (line, cwd, home, want) in enumerate(TABLE, 1):
    found, rc = RG.verdict(line, cwd, home)
    kinds = {k for k, _ in found}
    ok(f"T{i:02d} {line!r} -> {sorted(want) or 'nothing'}", kinds == want and rc == 0, found)


def cli(*a: str, stdin: str | None = None, **env: str) -> subprocess.CompletedProcess:
    e = {k: x for k, x in os.environ.items() if not k.startswith("STRATUM_")}
    e.update(env)
    return subprocess.run(
        [sys.executable, str(HERE / "repo_guard.py"), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        input=stdin,
        env=e,
        check=False,
    )


r = cli("check", "--home", str(v), "--cwd", str(v), "--", "git -C st status", STRATUM_REPO_GUARD="block")
ok("M1 block mode denies another repository (exit 2)", r.returncode == 2 and "other-repo" in r.stdout, r)
r = cli("check", "--home", str(v), "--cwd", str(v), "--", 'cd "$X" && git status', STRATUM_REPO_GUARD="block")
ok("M2 block mode never denies an unresolved folder", r.returncode == 0 and "unresolved" in r.stdout, r)
(v / "AI-Agent/owner.md").write_text("# Owner\n\n- repo_guard: off\n", encoding="utf-8")
r = cli("check", "--home", str(v), "--cwd", str(v), "--", "git clean -ffdx")
ok("M3 owner.md repo_guard: off is quiet", r.returncode == 0 and r.stdout == "", r)
(v / "AI-Agent/owner.md").write_text("# Owner\n\n- repo_guard: block\n", encoding="utf-8")
r = cli("check", "--home", str(v), "--cwd", str(v), "--", "git clean -ffdx")
ok("M4 owner.md repo_guard: block denies", r.returncode == 2 and "clean-ff" in r.stdout, r)
(v / "AI-Agent/owner.md").write_text("# Owner\n", encoding="utf-8")
r = cli("argv", "--home", str(v), "--cwd", str(st), "--", "commit", "-m", "x")
ok("M5 argv mode (the git shim) reports a call from another level", r.returncode == 0 and "other-repo" in r.stdout, r)

hook_in = json.dumps({"tool_name": "Bash", "tool_input": {"command": "cd st && git push"}, "cwd": str(v)})
r = cli("hook", stdin=hook_in, STRATUM_HOME_REPO=str(v))
message = json.loads(r.stdout or "{}").get("systemMessage", "")
ok("H1 hook warn mode: a system message, exit 0", r.returncode == 0 and "other-repo" in message, r)
r = cli("hook", stdin=hook_in, STRATUM_HOME_REPO=str(v), STRATUM_REPO_GUARD="block")
ok("H2 hook block mode: exit 2, the reason on stderr", r.returncode == 2 and "other-repo" in r.stderr, r)
r = cli("hook", stdin=json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x"}}), STRATUM_REPO_GUARD="block")
ok("H3 hook ignores other tools", r.returncode == 0 and r.stdout == "", r)
r = cli(
    "hook",
    stdin=json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(v)}),
    CLAUDE_PROJECT_DIR=str(v),
    STRATUM_REPO_GUARD="block",
)
ok("H4 hook: the home repository itself passes", r.returncode == 0 and r.stdout == "", r)

shim = HERE.parent / "agent-shims/git"
top = ["git", "-C", str(v), "rev-parse", "--show-toplevel"]
real = subprocess.run(top, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False).stdout
env = {k: x for k, x in os.environ.items() if not k.startswith("STRATUM_")}
env.update(STRATUM_HOME_REPO=str(v), STRATUM_REPO_GUARD="block", PATH=f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
run = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "env": env, "cwd": v}
# Windows: a direct call finds git.exe and skips the shim; agents run git through Git Bash, which finds the shim
# (Git Bash ships beside git.exe; a bare "bash" on Windows may be WSL's)
via = ["git"]
if os.name == "nt":
    _git = shutil.which("git") or ""
    # one level up for Git/cmd/git.exe, two for Git/ucrt64/bin/git.exe and Git/mingw64/bin/git.exe
    _bash = next((p for up in Path(_git).parents[1:3] for p in (up / "bin/bash.exe", up / "usr/bin/bash.exe")
                  if p.is_file()), None)
    # set PATH inside bash, as omp-guarded does: the Git Bash launcher puts its own git first on the inherited PATH
    via = [str(_bash), "-c", 'PATH="$(cygpath -u "$0"):$PATH" exec git "$@"', str(shim.parent)] if _bash else ["git"]
r = subprocess.run([*via, "-C", str(st), "status"], **run, check=False)
ok("S1 the git shim stops a call into another level in block mode", r.returncode == 2 and "other-repo" in r.stderr, r)
r = subprocess.run(["git", "rev-parse", "--show-toplevel"], **run, check=False)
ok("S2 the git shim runs the real git for the home repository", r.returncode == 0 and r.stdout == real, r)
# macOS: /var is a link to /private/var, so the home path and git's path differ only by a link
link = v.parent / "v-link"
try:
    link.symlink_to(v, target_is_directory=True)
except OSError:
    link = None
if link is not None:
    env3 = dict(env, STRATUM_HOME_REPO=str(link))
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], **dict(run, env=env3, cwd=link), check=False)
    ok("S2b the git shim takes a home path reached through a link as the home repository", r.returncode == 0, r)


# SSR-T02 P8: a worktree that is not ignored is a child repository for `git add -A`
v2 = repo(TMP / "v2", marker=False)
(v2 / ".claude/worktrees/w1").mkdir(parents=True)
(v2 / ".claude/worktrees/w1/.git").write_text("gitdir: elsewhere\n", encoding="utf-8")
found, rc = RG.verdict("git add -A", v2, v2)
ok("P8 git add -A is reported for a worktree that is not ignored", {k for k, _ in found} == {"add-all-child"}, found)

F = [n for n, c, _ in R if not c]
print(f"REPO-GUARD-TESTS {len(R) - len(F)}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} -> {str(got)[:400]}")
sys.exit(1 if F else 0)
