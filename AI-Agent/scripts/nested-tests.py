#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""nested-tests.py (S16c N0): the nested-repository failures F2, F3, F4, F5, F6 and F10, each with its guard.

Three levels in a scratch folder: v (a vault, level 1), v/st (a Stratum copy, level 2) and v/st/code (a code project,
level 3), each its own git repository with a .stratum-project marker. Each row reproduces one failure recorded in
release/s16/nested-repos-research.md and asserts that the guard of S16c (A1-A4, B2, B3, C1-C3) stops it. On a tree
without the guards every row with a guard is red. Nothing here deletes a file outside its own scratch folder; F6's
`git clean -ffdx` is never run, only checked by the command guard.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# the member hooks: the overlay in the mother vault, the root .githooks in a release tree
OVERLAY_HOOKS = HERE.parent / "release-overlay/.githooks"
if not OVERLAY_HOOKS.is_dir():
    OVERLAY_HOOKS = HERE.parent.parent / ".githooks"
PY = sys.executable
R: list = []
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

scrub_git_env()  # a hook's GIT_DIR / GIT_INDEX_FILE must not reach the scratch repositories
# resolve: Windows hands out a short 8.3 temp path (RUNNER~1) and macOS a /var link; the code reports the real one
TMP = Path(tempfile.mkdtemp(prefix="nested-")).resolve()


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def clean_env(**extra: str) -> dict:
    """os.environ without git's local variables and VAULT, plus extra."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in ("VAULT",)}
    env.update(extra)
    return env


def run(cmd: list, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_env(**extra),
        check=False,
    )


def git(cwd: Path, *a: str, **extra: str) -> subprocess.CompletedProcess:
    return run(["git", "-C", cwd, *a], **extra)


def repo(d: Path, marker: str | None = None) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "t@t.invalid")
    git(d, "config", "user.name", "t")
    if marker is not None:
        (d / ".stratum-project").write_text(marker, encoding="utf-8")
    (d / "README.md").write_text(f"# {d.name}\n", encoding="utf-8")
    git(d, "add", "README.md", *([".stratum-project"] if marker is not None else []))
    git(d, "commit", "-q", "-m", "init")
    return d


def owner(d: Path, *lines: str) -> None:
    p = d / "AI-Agent/owner.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Owner\n\n" + "".join(f"- {x}\n" for x in lines), encoding="utf-8")


def three(tag: str) -> tuple:
    """v, v/st, v/st/code: three repositories, each marked; nothing ignored yet."""
    v = repo(TMP / tag / "v", "name: v\nlevel: 1\nvisibility: private\n")
    st = repo(v / "st", "name: st\nlevel: 2\nvisibility: public\n")
    code = repo(st / "code", "name: code\nlevel: 3\n")
    return v, st, code


def tool(name: str, *a: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
    return run([PY, HERE / name, *a], cwd=cwd, **extra)


def staged_modes(d: Path) -> list:
    return [x.split()[1] for x in git(d, "diff", "--cached", "--raw").stdout.splitlines() if x.startswith(":")]


# ---- F2: level 2 committed as a gitlink into level 1 ------------------------------------------------------------
v, st, code = three("f2")
r = tool("project_repo.py", "--vault", v, "ignore")
gi = (v / ".gitignore").read_text(encoding="utf-8") if (v / ".gitignore").is_file() else ""
git(v, "add", "-A")
ok("F2-A1-level-1-ignores-its-child-repository", r.returncode == 0 and "st/" in gi, (r.returncode, r.stderr[-300:], gi))
ok("F2-A1-add-all-stages-no-gitlink", "160000" not in staged_modes(v), staged_modes(v))
r = tool("project_repo.py", "--vault", st, "ignore")
gi2 = (st / ".gitignore").read_text(encoding="utf-8") if (st / ".gitignore").is_file() else ""
ok(
    "F2-A1-level-2-keeps-its-own-ignore-block",
    r.returncode == 0 and "code/" in gi2,
    (r.returncode, r.stderr[-300:], gi2),
)

v, st, code = three("f2b")
owner(v, "project_stage_check: block")
git(v, "add", "st")
r = tool("project_repo.py", "--vault", v, "staged")
ok("F2-A2-a-staged-gitlink-blocks-the-commit", r.returncode == 3 and "gitlink" in r.stderr, (r.returncode, r.stderr))
owner(v, "project_stage_check: warn")
r = tool("project_repo.py", "--vault", v, "staged")
ok("F2-A2-warn-mode-reports-and-passes", r.returncode == 0 and "gitlink" in r.stderr, (r.returncode, r.stderr))

# ---- F3: a private level pushed to the shared remote ------------------------------------------------------------
v, st, code = three("f3")
private, public = TMP / "f3/private.git", TMP / "f3/public.git"
for b in (private, public):
    run(["git", "init", "-q", "--bare", b])
(v / ".stratum-project").write_text(f"name: v\nlevel: 1\nvisibility: private\nremotes: {private}\n", encoding="utf-8")
owner(v, "project_push_guard: block")
r = tool("project_repo.py", "--vault", v, "push-check", "public", str(public))
ok("F3-A3-a-remote-off-the-allow-list-blocks", r.returncode == 3 and "remotes" in r.stderr, (r.returncode, r.stderr))
r = tool("project_repo.py", "--vault", v, "push-check", "private", str(private))
ok("F3-A3-a-listed-remote-passes", r.returncode == 0 and not r.stderr.strip(), (r.returncode, r.stderr))
hooks = TMP / "f3/hooks"
hooks.mkdir()
(hooks / "pre-push").write_text(
    f'#!/bin/sh\nexec "{PY}" "{HERE / "project_repo.py"}" --vault "$(git rev-parse --show-toplevel)" '
    'push-check "$1" "$2"\n',
    encoding="utf-8",
)
(hooks / "pre-push").chmod(0o755)
git(v, "remote", "add", "public", str(public))
r = git(v, "-c", f"core.hooksPath={hooks}", "push", "-q", "public", "main")
refs = run(["git", "--git-dir", public, "for-each-ref"]).stdout.strip()
ok(
    "F3-A3-the-push-is-refused-and-the-remote-stays-empty",
    r.returncode != 0 and not refs and "remotes" in r.stderr,
    (r.returncode, r.stderr, refs),
)

# ---- F4: a hook's git call into another level writes the first level's index --------------------------------------
v, st, code = three("f4")
(st / "f.md").write_text("level 2 file\n", encoding="utf-8")
(v / "a.md").write_text("one\n", encoding="utf-8")
git(v, "add", "a.md")
git(v, "commit", "-q", "-m", "a")
(v / "a.md").write_text("two\n", encoding="utf-8")
hooks = TMP / "f4/hooks"
hooks.mkdir()
(hooks / "pre-commit").write_text(
    f'#!/bin/sh\n. "{OVERLAY_HOOKS / "stratum-hooklib.sh"}" || exit 1\nstratum_git_in st add f.md\n', encoding="utf-8"
)
(hooks / "pre-commit").chmod(0o755)
r = git(v, "-c", f"core.hooksPath={hooks}", "commit", "-q", "-am", "b")
head = git(v, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()
ok("F4-A4-hook-git-call-lands-in-level-2", "f.md" in git(st, "ls-files").stdout.split(), git(st, "ls-files").stdout)
ok(
    "F4-A4-level-1-commit-holds-no-level-2-file",
    r.returncode == 0 and "f.md" not in head,
    (r.returncode, r.stderr, head),
)

v, st, code = three("f4b")
(st / "g.md").write_text("level 2 file\n", encoding="utf-8")
probe = (
    f"import sys; sys.path.insert(0, {str(HERE)!r}); from pathlib import Path; import project_repo as P; "
    "P.git(Path('st'), 'add', 'g.md')"
)
r = run([PY, "-c", probe], cwd=v, GIT_DIR=str(v / ".git"), GIT_INDEX_FILE=str(v / ".git/index"), GIT_WORK_TREE=str(v))
ok(
    "F4-A4-project_repo-git-drops-the-hook-env-in-another-folder",
    "g.md" in git(st, "ls-files").stdout.split() and "st/g.md" not in git(v, "ls-files").stdout.split(),
    (r.returncode, r.stderr[-300:], git(v, "ls-files").stdout),
)

# ---- F5: VAULT inherited from level 1 sends a level-2 script to level 1 ------------------------------------------
v, st, code = three("f5")
(st / "AI-Agent/scripts").mkdir(parents=True)
shutil.copy2(HERE / "_vaultlib.py", st / "AI-Agent/scripts/_vaultlib.py")
shutil.copy2(HERE / "owner_settings.py", st / "AI-Agent/scripts/owner_settings.py")  # _vaultlib reads it (S19b)
(st / "AI-Agent/scripts/probe.py").write_text(
    "import sys, os\nsys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
    "import _vaultlib\nprint(_vaultlib.VAULT)\n",
    encoding="utf-8",
)
owner(st, "vault_override_guard: block")
r = run([PY, st / "AI-Agent/scripts/probe.py"], VAULT=str(v))
ok(
    "F5-B2-block-stops-naming-both-roots",
    r.returncode != 0 and str(v) in r.stderr and str(st) in r.stderr,
    (r.returncode, r.stdout, r.stderr),
)
owner(st, "vault_override_guard: warn")
r = run([PY, st / "AI-Agent/scripts/probe.py"], VAULT=str(v))
ok(
    "F5-B2-warn-mode-reports-the-override",
    r.returncode == 0 and "VAULT" in r.stderr,
    (r.returncode, r.stdout, r.stderr),
)
r = run([PY, st / "AI-Agent/scripts/probe.py"], VAULT=str(v), STRATUM_ALLOW_VAULT_OVERRIDE="1")
ok(
    "F5-B2-the-override-switch-is-honoured-quietly",
    r.stdout.strip() == str(v) and not r.stderr.strip(),
    (r.stdout, r.stderr),
)
r = run([PY, st / "AI-Agent/scripts/probe.py"], VAULT=str(st))
ok(
    "F5-B2-VAULT-naming-its-own-checkout-is-quiet",
    r.stdout.strip() == str(st) and not r.stderr.strip(),
    (r.stdout, r.stderr),
)

# ---- F6: git clean -ffdx deletes a nested repository (never run here; the command guard flags it) -----------------
v, st, code = three("f6")
r = tool("repo_guard.py", "check", "--home", str(v), "--cwd", str(v), "--", "git clean -ffdx")
ok(
    "F6-C3-double-force-clean-is-reported",
    r.returncode == 0 and "clean" in r.stdout,
    (r.returncode, r.stdout, r.stderr),
)
r = tool(
    "repo_guard.py", "check", "--home", str(v), "--cwd", str(v), "--", "git clean -ffdx", STRATUM_REPO_GUARD="block"
)
ok(
    "F6-C3-block-mode-denies-it",
    r.returncode == 2 and "clean" in r.stdout + r.stderr,
    (r.returncode, r.stdout, r.stderr),
)

# ---- F10: level 3's .git missing: git in level 3 runs on level 2 ---------------------------------------------------
v, st, code = three("f10")
(code / ".git").rename(code / ".git-aside")
probe = (
    f"import sys; sys.path.insert(0, {str(HERE)!r}); from pathlib import Path; import project_repo as P\n"
    "try:\n    print(P.git(Path(sys.argv[1]), 'rev-parse', '--show-toplevel').strip())\nexcept P.Refused as e:\n"
    "    print('refused', e)\n"
)
r = run([PY, "-c", probe, str(code)], cwd=st)
ok("F10-B3-git-in-a-marked-folder-stops-at-its-ceiling", r.stdout.startswith("refused"), (r.stdout, r.stderr[-300:]))
owner(st, "project_stage_check: block")
(code / "x.md").write_text("x\n", encoding="utf-8")
git(st, "add", "-f", "code/x.md")
r = tool("project_repo.py", "--vault", st, "staged")
ok(
    "F10-A2-a-staged-file-under-a-child-marker-blocks",
    r.returncode == 3 and "code" in r.stderr,
    (r.returncode, r.stderr),
)
git(st, "restore", "--staged", "code/x.md")
(st / "README.md").write_text("# st, edited from inside code\n", encoding="utf-8")
git(st, "add", "README.md")
r = tool("project_repo.py", "--vault", st, "staged", GIT_PREFIX="code/")  # git sets GIT_PREFIX for its hooks
ok("F10-A2-a-commit-started-in-level-3-blocks", r.returncode == 3 and ".git is missing" in r.stderr, r.stderr)
r = tool("repo_guard.py", "check", "--home", str(st), "--cwd", str(code), "--", "git status")
ok("F10-C1-git-in-a-marked-folder-without-git-is-reported", "no .git" in r.stdout, (r.returncode, r.stdout, r.stderr))

# ---- K1 (S16c critique 8): the overlay hooks block only on exit 3; a crash of the step warns and goes on ---------
CRASH = "raise RuntimeError('project_repo crashed')\n"
BLOCK = "import sys\nprint('blocked by the switch', file=sys.stderr)\nsys.exit(3)\n"


def hook_level(tag: str, stub: str) -> Path:
    """A marked level on the overlay hooks whose scripts are stubs: project_repo.py is `stub`, every other step passes.
    n.md is staged."""
    d = repo(TMP / tag / "v", "name: v\nlevel: 1\n")
    s = d / "AI-Agent/scripts"
    s.mkdir(parents=True)
    steps = ("privacy_local", "progress_check", "folder_check", "large_attachments", "readme_check", "audit")
    for name in (*steps, "consumer_suites"):
        (s / f"{name}.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (s / "project_repo.py").write_text(stub, encoding="utf-8")
    vp = d / "AI-Agent/vault-python"
    vp.write_text(f'#!/bin/sh\nexec "{Path(PY).as_posix()}" "$@"\n', encoding="utf-8")
    vp.chmod(0o755)
    git(d, "config", "core.hooksPath", OVERLAY_HOOKS.as_posix())
    (d / "n.md").write_text("n\n", encoding="utf-8")
    git(d, "add", "n.md")
    return d


def push_to_bare(d: Path) -> tuple:
    """Push HEAD to a new bare repository beside d; (the push, the bare repository's refs)."""
    bare = d.parent / "remote.git"
    run(["git", "init", "-q", "--bare", bare])
    r = git(d, "push", "-q", str(bare), "HEAD:refs/heads/main")
    return r, run(["git", "--git-dir", bare, "for-each-ref"]).stdout.strip()


d = hook_level("k1-crash", CRASH)
r = git(d, "commit", "-q", "-m", "n")
head = git(d, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()
ok(
    "K1-pre-commit-a-crash-of-the-step-warns-and-commits",
    r.returncode == 0 and "n.md" in head and "project check" in r.stderr,
    (r.returncode, r.stderr[-400:], head),
)
r, refs = push_to_bare(d)
ok(
    "K1-pre-push-a-crash-of-the-step-warns-and-pushes",
    r.returncode == 0 and refs and "remote check" in r.stderr,
    (r.returncode, r.stderr[-400:], refs),
)
d = hook_level("k1-block", BLOCK)
r = git(d, "commit", "-q", "-m", "n")
head = git(d, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()
ok(
    "K1-pre-commit-exit-3-blocks",
    r.returncode != 0 and "n.md" not in head and "blocked by the switch" in r.stderr,
    (r.returncode, r.stderr[-400:], head),
)
r, refs = push_to_bare(d)
ok(
    "K1-pre-push-exit-3-blocks",
    r.returncode != 0 and not refs and "blocked by the switch" in r.stderr,
    (r.returncode, r.stderr[-400:], refs),
)

F = [n for n, c, _ in R if not c]
print(f"NESTED-TESTS {len(R) - len(F)}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} -> {str(got)[:400]}")
sys.exit(1 if F else 0)
