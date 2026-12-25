# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for folder_check (S11 M29, SHW-T01). A name starts with the acceptance condition it tests (C01 to
C25 of the SHW-T01 plan, P13 to P23 of the SHW-T02 plan, Q1 to Q5 of the SHW-T37 plan, M1 to M8 of the SHW-T87 plan)
or with T for the older ones.

The C, P and Q cases make real commits in temporary repositories through the member pre-commit hook: folder_check,
new_project and blueprint are the real scripts, every other hook step is a stub (in Q1 and Q4 the audit step runs the
property check of the real audit), and every git call runs without GIT_*.
«Refused» means that git exits non-zero and HEAD stays; «accepted» means that the commit exists. The T cases feed the
script directly. The cases run side by side, each in its own repository.
Usage: folder_check-tests"""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import yaml  # noqa: E402
from _vaultlib import (  # noqa: E402
    PROFILE_REL,
    apply_patch,
    dump_yaml_block,
    load_profile,
    parse,
    scrub_git_env,
)

scrub_git_env()  # a hook's GIT_DIR / GIT_INDEX_FILE must not reach the scratch repositories
os.environ.pop("OBSIDIAN_GIT", None)  # the plugin's backup sets it, and the hook that runs this suite hands it on
import folder_check as F  # noqa: E402
import privacy_local as PRIVACY  # noqa: E402

PY = Path(sys.executable).as_posix()
WINDOWS = os.name == "nt"
ENV = {k: v for k, v in os.environ.items() if k != "VAULT"}
KEEP = "keep it if the project needs it; nothing needs to move"
BACKUP = "Obsidian backup, not refused"
OWNERS = "If the owner made this project, leave it as it is and tell the owner"
TMP = Path(tempfile.mkdtemp(prefix="fc-")).resolve()


HOOK_FILES = ("pre-commit", PRIVACY.LIBRARY)  # what the cases here run


def release_hooks(root: Path, folder: Path) -> tuple:
    """(the hooks of this release that the cases use and that are not here, those that are not of this release)."""
    absent, in_place = PRIVACY.copy_release_hooks(root, folder)
    return [n for n in absent if n in HOOK_FILES], [n for n in in_place if n in HOOK_FILES]


OVERLAY_HOOKS = TMP / "release-hooks"
ABSENT, IN_PLACE = release_hooks(HERE.parents[1], OVERLAY_HOOKS)


def _U(s: str) -> str:
    """ASCII-escaped test data: the shipped sources hold no Arabic literal, escaped or not."""
    return s.encode("ascii").decode("unicode_escape")


PROJ = _U(r"\u0645\u0634\u0631\u0648\u0639")  # project
NOTE = _U(r"\u0645\u0644\u0627\u062d\u0638\u0629")  # note
OLD = _U(r"\u0642\u062f\u064a\u0645")  # old
RIVALS = _U(r"\u0627\u0644\u0645\u0646\u0627\u0641\u0633\u064a\u0646")  # competitors
SHORT = _U(r"\u0642\u0635\u064a\u0631")  # short
NEW = _U(r"\u062c\u062f\u064a\u062f")  # new

R: list = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def run(cmd: list, cwd: Path | None = None, given: str | None = None, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=cwd,
        input=given,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV | extra,
        check=False,
    )


def git(root: Path, *a: str, **extra: str) -> str:
    """git, which must succeed."""
    r = run(["git", "-C", root, *a], **extra)
    if r.returncode:
        raise RuntimeError(f"git {a}: {r.stderr[-600:]}")
    return r.stdout


def write(root: Path, files: dict, newline: str | None = None) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline=newline)


BASE = {
    "01-Projects/Stratum-Harness/Stratum-Harness.md": "# SH\n",
    "01-Projects/Stratum-Harness/release/s11/plan.md": "# plan\n",
    "01-Projects/Old Folder/old.md": "# old\n",
    "AI-Agent/handoff.md": "# h\n",
}
LONG = "".join(f"line {i} of a note long enough for git to pair it after a move\n" for i in range(12))
VAULT_FILES = {
    "README.md": "# vault\n",
    "02-Areas/Ops.md": "---\ntags: [area]\n---\n# Ops\n",
    "00-Inbox/keep.md": "an inbox\n",
    "03-Resources/keep.md": "k\n",
    f"03-Resources/{OLD}/{NOTE}.md": LONG,
    "03-Resources/loose.md": "a note with an English name\n",
    "01-Projects/Alpha/Alpha.md": "# Alpha\n",
    "01-Projects/idea.md": "a loose idea\n" + LONG,
    f"01-Projects/{OLD}/{OLD}.md": "# old project\n" + LONG,
    f"01-Projects/{OLD}/{RIVALS}/{NOTE}.md": "rivals\n" + LONG,
    f"01-Projects/{OLD}/{RIVALS}/{SHORT}.md": "one\ntwo\nthree\n",
    f"01-Projects/{OLD}/plan.md": "plan\n" + LONG,
}
STUBS = (  # the hook's other steps; one that is missing sends the hook on a longer way than a member's save takes
    "privacy_local",
    "progress_check",
    "team_mode",
    "large_attachments",
    "readme_check",
    "project_repo",
    "audit",
    "consumer_suites",
)
REAL = ("folder_check", "new_project", "blueprint")


def set_faults(root: Path, value: str) -> None:
    """Write the profile's `faults_in_notes`: error is the owner's vault, warn a member's."""
    data = yaml.safe_load((root / PROFILE_REL).read_text(encoding="utf-8"))
    data["markdown"]["faults_in_notes"] = value
    (root / PROFILE_REL).write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def make_base() -> Path:
    """The vault every case but M starts from: the project template, old Arabic names, the member hook, one commit.
    Its profile is that of the owner's vault, also where the suite runs in a member's."""
    root = TMP / "base"
    write(root, VAULT_FILES)
    shutil.copytree(HERE.parent / "templates/project-template", root / F.TEMPLATE)
    shutil.copytree(HERE.parent / "templates/project-files", root / F.FORMS)
    (root / PROFILE_REL).parent.mkdir(parents=True)
    shutil.copy(HERE.parents[1] / PROFILE_REL, root / PROFILE_REL)
    set_faults(root, "error")
    for name in STUBS:
        write(root, {f"AI-Agent/scripts/{name}.py": "import sys\nsys.exit(0)\n"})
    for name in REAL:  # the real script; its text holds the marker, so the baseline of the report is this first commit
        real = (HERE / f"{name}.py").as_posix()
        text = f'import runpy, sys\nsys.argv[0] = "{real}"\nrunpy.run_path("{real}", run_name="__main__")\n'
        write(root, {f"AI-Agent/scripts/{name}.py": f"# {F.MARKER}\n{text}"})
    wrapper = f'#!/bin/sh\nVAULT="$(cd "$(dirname "$0")/.." && pwd)"\nexport VAULT\nexec "{PY}" "$@"\n'
    write(root, {"AI-Agent/vault-python": wrapper})
    (root / "AI-Agent/vault-python").chmod(0o755)
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@t.invalid"), ("commit.gpgsign", "false")):
        git(root, "config", key, value)
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base", "--no-verify")
    git(root, "config", "core.hooksPath", OVERLAY_HOOKS.as_posix())
    return root


MASTER = make_base()


def vault(tag: str, base: Path = MASTER) -> Path:
    root = TMP / tag
    shutil.copytree(base, root, symlinks=True)
    return root


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").strip()


def commit(root: Path, *paths: str, stage: bool = True, **extra: str) -> tuple:
    """(accepted, the hook's lines) of a real commit of everything, or of the paths alone."""
    if stage:
        git(root, "add", "-A", *(["--", *paths] if paths else []))
    before = head(root)
    r = run(["git", "-C", root, "commit", "-q", "-m", "c", *(["--", *paths] if paths else [])], **extra)
    done = head(root) != before
    if done != (r.returncode == 0):
        raise RuntimeError(f"exit {r.returncode} but commit made: {done}: {r.stderr[-600:]}")
    return done, (r.stdout + r.stderr).splitlines()


def found(lines: list) -> list:
    """The finding lines of the check."""
    return [ln for ln in lines if ln.startswith("[folder-check] ") and "only what this commit" not in ln]


def blocked(lines: list) -> dict:
    """{(rule, path): its fix lines}."""
    out, now = {}, None
    for ln in lines:
        m = re.match(r"\[folder-check\] BLOCKED (\w+): (.*?): ", ln)
        if m:
            now = out.setdefault((m.group(1), m.group(2)), [])
        elif ln.startswith("  fix: ") and now is not None:
            now.append(ln.removeprefix("  fix: "))
    return out


def report(root: Path, *a: str) -> list:
    """The report as rows; it must exit 0."""
    r = run([PY, HERE / "folder_check.py", "--report", "--json", "--root", root, *a])
    if r.returncode:
        raise RuntimeError(f"report exit {r.returncode}: {r.stdout}{r.stderr}")
    return json.loads(r.stdout)


def keys(rows: list) -> set:
    return {(r["rule"], r["path"]) for r in rows}


def posix_shell() -> str:
    """The shell an agent runs a printed line in. On Windows it is the bash beside git.exe, as in repo_guard-tests: a
    bare "bash" may be the one of WSL, which knows neither the vault nor its Python."""
    if not WINDOWS:
        return "sh"
    real = Path(shutil.which("git") or "git")  # Git/cmd/git.exe, Git/bin/git.exe or Git/mingw64/bin/git.exe
    places = [up / folder / "bash.exe" for up in real.parents[1:3] for folder in ("bin", "usr/bin")]
    found_it = next((p for p in places if p.is_file()), None)
    if found_it is None:
        raise RuntimeError(f"no bash.exe beside {real}")
    return str(found_it)


def shell(root: Path, line: str) -> str:
    """What a printed command line says, run as it is from the vault's root. The shell reads the line from its input,
    so that no quote or letter of it passes through a Windows command line."""
    r = run([posix_shell(), "-s"], cwd=root, given=line)
    if r.returncode:
        raise RuntimeError(f"{line}: exit {r.returncode}: {r.stdout}{r.stderr}")
    return r.stdout


# ---- names ----------------------------------------------------------------------------------------------------------
def c01() -> None:
    root, path = vault("c01"), f"03-Resources/{NOTE}.md"
    write(root, {path: "x\n"})
    done, out = commit(root)
    fix = blocked(out).get(("FNAME", path), [])
    ok("C01-a-new-arabic-file-is-refused", not done and fix and fix[0].startswith("git mv -- "), out)
    ok("C01-the-owner-line-is-there", any("the owner wrote" in x and "git restore --staged -- " in x for x in fix), fix)
    done, out = commit(root, path)
    ok("C01-a-commit-by-path-is-refused-too", not done and ("FNAME", path) in blocked(out), out)


def c02() -> None:
    root, path = vault("c02"), f"03-Resources/{NEW}"
    write(root, {f"{path}/note.md": "x\n"})
    done, out = commit(root)
    ok("C02-a-new-arabic-folder-is-refused", not done and blocked(out).get(("NAME", path)), out)
    ok("C02-only-the-folder-is-named", len(blocked(out)) == 1, out)


def c03() -> None:
    root = vault("c03")
    write(root, {f"03-Resources/{OLD}/{NOTE}.md": LONG + "edited\n"})
    done, out = commit(root)
    ok("C03-an-edit-of-an-old-file", done and not found(out), out)
    write(root, {f"03-Resources/{OLD}/new-note.md": "x\n"})
    done, out = commit(root)
    ok("C03-an-english-file-in-an-old-arabic-folder", done and not found(out), out)
    git(root, "mv", f"03-Resources/{OLD}/{NOTE}.md", f"01-Projects/Alpha/{NOTE}.md")
    done, out = commit(root)
    ok("C03-a-move-under-the-same-name", done and not found(out), out)


def c04() -> None:
    root, path = vault("c04"), f"03-Resources/{NEW}.md"
    git(root, "mv", "03-Resources/keep.md", path)
    done, out = commit(root)
    ok("C04-a-rename-to-an-arabic-name", not done and ("FNAME", path) in blocked(out), out)
    root, old, new = vault("c04b"), f"03-Resources/{OLD}/{NOTE}.md", f"01-Projects/Alpha/{NOTE}.md"
    (root / old).rename(root / new)
    git(root, "add", "--", new)
    done, out = commit(root, stage=False)
    fix = blocked(out).get(("FNAME", new), [])
    ok("C04-half-a-move-is-told-to-stage-the-rest", not done and any("stage the old path too" in x for x in fix), out)
    git(root, "add", "-A", "--", old)
    done, out = commit(root, stage=False)
    ok("C04-the-whole-move-is-accepted", done and not found(out), out)


# ---- projects -------------------------------------------------------------------------------------------------------
def c05() -> None:
    root = vault("c05")
    write(root, {"01-Projects/No-Note/plan.md": "x\n"})
    done, out = commit(root, "01-Projects/No-Note")
    want = any("NEWP: 01-Projects/No-Note" in line and "No-Note.md" in line for line in out)
    ok("C05-the-missing-note-has-the-projects-name", not done and want, out)
    root = vault("c05b")
    r = run([PY, HERE / "new_project.py", "Half", "--area", "Ops", "--root", root])
    git(root, "add", "--", "01-Projects/Half/Half.md")
    done, out = commit(root, stage=False)
    fix = blocked(out).get(("NEWP", "01-Projects/Half"), [])
    ok("C05-half-staged-is-refused-with-git-add", not done and fix == ["git add -- 01-Projects/Half"], (r.stdout, out))
    for line in fix:
        shell(root, line)
    done, out = commit(root, stage=False)
    ok("C05-that-line-mends-it", done and not found(out), out)
    root = vault("c05c")
    write(root, {f"01-Projects/{PROJ}/note.md": "x\n"})
    done, out = commit(root)
    fix = blocked(out)
    make = [x for x in fix.get(("NEWP", f"01-Projects/{PROJ}"), []) if "new_project.py" in x and "--area" in x]
    ok("C05-an-arabic-project-has-both-findings", not done and ("NAME", f"01-Projects/{PROJ}") in fix, out)
    ok(
        "C05-its-line-holds-a-placeholder",
        len(make) == 1 and "new_project.py --complete <English-Name> " in make[0],
        make,
    )


def c06() -> None:
    root = vault("c06")
    r = run([PY, HERE / "new_project.py", "Made", "--area", "Ops", "--root", root])
    made = json.loads(r.stdout)["files"]
    done, out = commit(root)
    ok("C06-a-tool-made-project-is-accepted", done and not found(out), out)
    first = F.View(root, ["HEAD"]).sets[0]
    want = F.project_files(made, "01-Projects/Made")
    ok("C06-the-first-set-is-what-the-tool-makes", first == want and len(first) == 5, (first, want))


def c07() -> None:
    root = vault("c07")
    pack = "Templates/Capstone-En/Project"
    scaffold = {f"{pack}/{n}.md": f"# {n}\n" for n in ("project", "done", "remaining", "decision-log")}
    write(root, scaffold | {F.PACKS + "capstone-en/installed.json": '{"version": "1.0.0", "files": {}}'})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "pack", "--no-verify")
    r = run([PY, HERE / "blueprint.py", "project", "capstone-en", "Team Test"], VAULT=str(root))
    done, out = commit(root)
    there = (root / "01-Projects/Team-Test/Team-Test.md").is_file()
    ok("C07-a-pack-project-is-accepted", there and done and not found(out), (r.stdout, r.stderr, out))
    write(root, {"01-Projects/Some/Some.md": "x\n", "01-Projects/Some/done.md": "x\n"})
    done, out = commit(root)
    ok("C07-a-part-of-the-scaffold-is-refused", not done and ("NEWP", "01-Projects/Some") in blocked(out), out)


# ---- moves ----------------------------------------------------------------------------------------------------------
def move_project(root: Path, english: bool) -> None:
    """The old Arabic project under an English name; english: its files and folders too."""
    git(root, "mv", f"01-Projects/{OLD}", "01-Projects/Urban")
    if english:
        git(root, "mv", f"01-Projects/Urban/{OLD}.md", "01-Projects/Urban/Urban.md")
        git(root, "mv", f"01-Projects/Urban/{RIVALS}", "01-Projects/Urban/rivals")
        git(root, "mv", f"01-Projects/Urban/rivals/{NOTE}.md", "01-Projects/Urban/rivals/note.md")
        git(root, "mv", f"01-Projects/Urban/rivals/{SHORT}.md", "01-Projects/Urban/rivals/short.md")


def c08() -> None:
    root = vault("c08")
    move_project(root, english=True)
    done, out = commit(root)
    ok("C08-moved-with-english-names", done and not found(out), out)
    root = vault("c08b")
    move_project(root, english=False)
    done, out = commit(root)
    ok("C08-moved-with-its-old-names", done and not found(out), out)
    root = vault("c08c")
    move_project(root, english=False)
    write(root, {f"01-Projects/Urban/{RIVALS}/new-note.md": "added\n"})
    done, out = commit(root)
    ok("C08-moved-with-one-note-added", done and not found(out), out)
    root = vault("c08d")
    move_project(root, english=False)
    path = f"01-Projects/Urban/{RIVALS}/{SHORT}.md"
    write(root, {path: "all of it\nis written\nagain\n"})
    done, out = commit(root)
    fix = blocked(out).get(("FNAME", path), [])
    ok("C08-moved-and-rewritten-is-refused", not done and len(blocked(out)) == 1, out)
    ok("C08-it-says-to-move-alone-first", any("commit the move alone first" in x for x in fix), fix)


def c09() -> None:
    root = vault("c09")
    git(root, "mv", f"03-Resources/{OLD}", f"03-Resources/{NEW}")
    done, out = commit(root)
    ok("C09-a-folder-moved-to-a-new-arabic-name", not done and ("NAME", f"03-Resources/{NEW}") in blocked(out), out)
    root, path = vault("c09b"), f"01-Projects/Alpha/{NEW}.md"
    git(root, "mv", f"03-Resources/{OLD}/{NOTE}.md", path)
    done, out = commit(root)
    ok("C09-a-file-moved-to-a-new-arabic-name", not done and ("FNAME", path) in blocked(out), out)


def c10() -> None:
    root = vault("c10")
    (root / "01-Projects/Fresh").mkdir()
    git(root, "mv", "01-Projects/idea.md", "01-Projects/Fresh/idea.md")
    write(root, {"01-Projects/Fresh/Fresh.md": "# Fresh\n"})
    done, out = commit(root)
    ok("C10-a-loose-note-makes-no-old-project", not done and ("NEWP", "01-Projects/Fresh") in blocked(out), out)
    root = vault("c10b")
    (root / "01-Projects/Part").mkdir()
    git(root, "mv", f"01-Projects/{OLD}/plan.md", "01-Projects/Part/plan.md")
    done, out = commit(root)
    ok("C10-a-part-of-a-project-that-stays", not done and ("NEWP", "01-Projects/Part") in blocked(out), out)


# ---- merges and replays ---------------------------------------------------------------------------------------------
def conflict(root: Path) -> str:
    """A branch `side` that conflicts with main and holds an Arabic-named note; its path."""
    path = f"03-Resources/{NEW}.md"
    git(root, "switch", "-q", "-c", "side")
    write(root, {path: "from the side\n", "README.md": "# side\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "side", "--no-verify")
    git(root, "switch", "-q", "main")
    write(root, {"README.md": "# main\n"})
    git(root, "commit", "-q", "-a", "-m", "main", "--no-verify")
    return path


def c11() -> None:
    root = vault("c11")
    path = conflict(root)
    run(["git", "-C", root, "merge", "side"])
    write(root, {"README.md": "# both\n"})
    done, out = commit(root)
    ok("C11-a-conflicted-merge-brings-old-names", done and not found(out) and (root / path).is_file(), out)
    root = vault("c11b")
    conflict(root)
    run(["git", "-C", root, "merge", "side"])
    more = f"03-Resources/{SHORT}.md"
    write(root, {"README.md": "# both\n", more: "in neither parent\n"})
    done, out = commit(root)
    ok("C11-one-more-name-is-refused", not done and list(blocked(out)) == [("FNAME", more)], out)
    root = vault("c11c")
    path = conflict(root)
    r = run(["git", "-C", root, "cherry-pick", "side"])
    write(root, {"README.md": "# picked\n"})
    git(root, "add", "-A")
    before = head(root)
    r = run(["git", "-C", root, "cherry-pick", "--continue"], GIT_EDITOR="true")
    out = (r.stdout + r.stderr).splitlines()
    ok("C11-a-conflicted-cherry-pick", head(root) != before and not found(out) and (root / path).is_file(), out)


def c11_rebase() -> None:
    """A rebase that stops on a conflict, in the vault and in a linked worktree. Git keeps REBASE_HEAD after it ends."""
    for kind in ("vault", "worktree"):
        root = vault(f"c11-{kind}")
        path = conflict(root)
        if kind == "worktree":
            git(root, "worktree", "add", "-q", TMP / "c11-linked", "side")
            root = TMP / "c11-linked"
        else:
            git(root, "switch", "-q", "side")
        side = head(root)
        run(["git", "-C", root, "rebase", "main"])
        write(root, {"README.md": "# both\n"})
        done, out = commit(root)
        ok(f"C11-a-commit-in-a-stopped-rebase-{kind}", done and not found(out) and (root / path).is_file(), out)
        run(["git", "-C", root, "rebase", "--continue"], GIT_EDITOR="true")
        left = root / git(root, "rev-parse", "--git-path", "REBASE_HEAD").strip()
        left.write_text(side + "\n", encoding="utf-8")  # git 2.56 leaves it there; another version may not
        git(root, "rm", "-q", "--", path)
        git(root, "commit", "-q", "-m", "drop the note", "--no-verify")
        write(root, {path: "made again\n"})
        done, out = commit(root)
        ok(f"C11-a-finished-rebase-hides-no-name-{kind}", not done and list(blocked(out)) == [("FNAME", path)], out)


# ---- the backup and the report --------------------------------------------------------------------------------------
def c12_c13() -> None:
    root = vault("c12")
    file, folder, hand = f"03-Resources/{NOTE}.md", f"03-Resources/{NEW}", "01-Projects/By-Hand"
    write(root, {file: "x\n", f"{folder}/note.md": "x\n", f"{hand}/By-Hand.md": "x\n"})
    done, out = commit(root, OBSIDIAN_GIT="1")
    want = [("FNAME", file), ("NAME", folder), ("NEWP", hand)]
    said = [ln for ln in found(out) if ln.endswith(BACKUP)]
    ok("C12-a-backup-is-accepted", done and not blocked(out), out)
    each = all(sum(f" warn {r}: {p}: " in ln for ln in said) == 1 for r, p in want)
    ok("C12-one-warning-for-each", len(said) == 3 and each, out)
    made = head(root)
    rows = report(root)
    ok("C13-the-report-lists-them", keys(rows) == set(want) and {r["commit"] for r in rows} == {made}, rows)
    text = run([PY, HERE / "folder_check.py", "--report", "--root", root])
    lines = text.stdout.splitlines()
    ok("C13-the-text-form", text.returncode == 0 and sum(" entered " in x for x in lines) == 3, lines)
    git(root, "mv", file, "03-Resources/note.md")
    done, out = commit(root)
    rows = report(root)
    ok("C13-a-mended-name-leaves-it", done and keys(rows) == set(want[1:]), (out, rows))
    mine = [r["fix"] for r in rows if r["rule"] == "NEWP"]
    ok("C13-the-owners-project-stays", len(mine) == 1 and mine[0][-1:] == [OWNERS], mine)
    write(root, {f"{hand}/{d}/about.md": "x\n" for d in sorted(F.TEMPLATE_DIRS)})
    done, out = commit(root)
    ok("C13-a-completed-project-leaves-it", done and keys(report(root)) == {want[1]}, (out, report(root)))

    root = vault("c13b")
    move_project(root, english=False)
    first, _ = commit(root)
    write(root, {f"01-Projects/Urban/{RIVALS}/{SHORT}.md": "all of it\nis written\nagain\n"})
    done, out = commit(root)
    ok("C13-a-move-and-then-an-edit", first and done and not found(out) and report(root) == [], (out, report(root)))

    root = vault("c13c")
    run([PY, HERE / "new_project.py", "Made", "--area", "Ops", "--root", root])
    first, _ = commit(root)
    write(root, {F.TEMPLATE + "ideas.md": "a later template file\n"})
    done, out = commit(root)
    ok("C13-the-template-grew-later", first and done and report(root) == [], (out, report(root)))


def c13_unseen() -> None:
    """What no hook saw: --no-verify, a clean merge, and the switch of the baseline."""
    root = vault("c13d")
    path = f"03-Resources/{NEW}.md"
    git(root, "switch", "-q", "-c", "side")
    write(root, {path: "x\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "past the hook", "--no-verify")
    bad = head(root)
    git(root, "switch", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "clean merge", "side")
    rows = report(root)
    ok("C13-a-commit-past-the-hook-is-listed-once", [(r["path"], r["commit"]) for r in rows] == [(path, bad)], rows)
    ok("C13-since-a-later-commit-it-is-old", report(root, "--since", "HEAD") == [], report(root, "--since", "HEAD"))
    root, path = vault("c13f"), f"03-Resources/{OLD}/{NOTE}.md"
    for step in ("rm", "add"):
        (root / path).unlink() if step == "rm" else write(root, {path: "again\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", step, "--no-verify")
    ok("C13-a-name-the-baseline-had-is-never-listed", report(root) == [], report(root))
    root = vault("c13e")
    conflict(root)
    run(["git", "-C", root, "merge", "side"])
    more = f"03-Resources/{SHORT}.md"
    write(root, {"README.md": "# both\n", more: "in neither parent\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a merge past the hook", "--no-verify")
    ok("C13-a-name-added-by-the-merge-itself", ("FNAME", more) in keys(report(root)), report(root))


def c14() -> None:
    root = vault("c14")
    write(root, {f"01-Projects/{PROJ}/{PROJ}.md": "x\n"})
    first, _ = commit(root, OBSIDIAN_GIT="1")
    made = head(root)[:8]
    write(root, {f"01-Projects/{PROJ}/plan.md": "x\n"})
    done, out = commit(root)
    told = [ln for ln in found(out) if f": 01-Projects/{PROJ}: " in ln]
    ok("C14-an-agent-after-the-backup-is-told-once", first and done and len(told) == 1, out)
    ok("C14-with-the-commit", told and f"already committed in {made}" in told[0] and "tell the owner" in told[0], out)
    ok("C14-and-no-command", not any(re.search(r"\bmv\b", ln) for ln in out), out)
    write(root, {f"01-Projects/{PROJ}/{PROJ}.md": "x\nedited\n"})
    done, out = commit(root)
    ok("C14-an-edit-of-the-found-file-is-told-too", done and len(found(out)) == 2, out)
    write(root, {"03-Resources/other.md": "x\n", f"03-Resources/{OLD}/other.md": "x\n"})
    done, out = commit(root)
    ok("C14-elsewhere-nothing-is-said", done and not found(out), out)


# ---- the switch and failures ----------------------------------------------------------------------------------------
def c16() -> None:
    path = f"03-Resources/{NOTE}.md"
    for word in ("warn", "off", ""):
        root = vault(f"c16{word}")
        line = f"- folder_check (block, warn or off): {word}\n" if word else ""
        write(root, {"AI-Agent/owner.md": "# Owner\n\n" + line, path: "x\n"})
        done, out = commit(root)
        said = found(out)
        good = {
            "warn": done and len(named(out)) == 1 and f"warn FNAME: {path}: " in said[0] and not blocked(out),
            "off": done and not said,
            "": not done and ("FNAME", path) in blocked(out),
        }[word]
        ok(f"C16-switch-{word or 'absent'}", good, out)


def c17() -> None:
    root = vault("c17")
    write(root, {F.SCRIPT: "raise RuntimeError('broken')\n", f"03-Resources/{NOTE}.md": "x\n"})
    done, out = commit(root)
    warned = [ln for ln in out if ln.startswith("warning: ") and "folder_check.py" in ln]
    ok("C17-a-crash-warns-and-the-commit-goes-on", done and len(warned) == 1, out)
    if WINDOWS:
        return
    root, real = vault("c17b"), shutil.which("git")
    shim = root / ".git/shim/git"
    shim.parent.mkdir()
    fail = 'for a in "$@"; do [ "$a" = ls-tree ] && { echo "fatal: planted" >&2; exit 128; }; done\n'
    shim.write_text(f'#!/bin/sh\n{fail}exec "{real}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    hooks = root / ".git/planted-hooks"  # the member hook, with the failing git first on its PATH
    hooks.mkdir()
    text = (OVERLAY_HOOKS / "pre-commit").read_text(encoding="utf-8")
    text = text.replace("export PATH\n", f'PATH="{shim.parent}:$PATH"\nexport PATH\n', 1)
    (hooks / "pre-commit").write_text(text, encoding="utf-8")
    shutil.copy(OVERLAY_HOOKS / "stratum-hooklib.sh", hooks)  # the hook loads it from beside itself
    (hooks / "pre-commit").chmod(0o755)
    git(root, "config", "core.hooksPath", str(hooks))
    write(root, {f"03-Resources/{OLD}/new-note.md": "x\n"})
    done, out = commit(root)
    warned = [ln for ln in out if ln.startswith("warning: ") and "folder_check.py" in ln]
    planted = any("planted" in ln for ln in out)
    ok("C17-a-failing-git-warns-and-goes-on", done and planted and len(warned) == 1 and not blocked(out), out)


# ---- warnings, quoting and odd names --------------------------------------------------------------------------------
def c18_c19() -> None:
    root = vault("c18")
    files = ("Downloads-tmp/page.html", "01-Projects/Alpha/misc/a.md", "03-Resources/plan-v3.md")
    write(root, dict.fromkeys(files, "x\n"))
    done, out = commit(root)
    rules = sorted(ln.split(" warn ", 1)[1].split(":", 1)[0] for ln in found(out) if " warn " in ln)
    ok("C18-top-proj-and-vn-stay-warnings", done and rules == ["PROJ", "TOP", "VN"], out)
    for name, word in (("two words.md", "a space"), ("a(b.md", "«(»"), ("a+b.md", "«+»")):
        write(root, {f"03-Resources/{name}": "x\n"})
        done, out = commit(root)
        said = found(out)
        ok(f"C19-{word}-is-a-warning", done and len(said) == 1 and " warn FNAME: " in said[0] and word in said[0], out)


def c20() -> None:
    if WINDOWS:
        return
    root = vault("c20")
    odd = [f"03-Resources/{NOTE}{x}.md" for x in ("$(id)", "'q'", " two words", "`id`;\\n")]
    write(root, dict.fromkeys([*odd, f"-{NOTE}.md"], "x\n"))
    done, out = commit(root)
    fix = blocked(out)
    for path in odd:
        words = shlex.split(fix.get(("FNAME", path), [""])[0])
        ok(f"C20-one-argument-{path[-9:-3]!r}", not done and words[:4] == ["git", "mv", "--", path], (words, out))
    words = shlex.split(fix.get(("FNAME", f"-{NOTE}.md"), [""])[0])
    ok("C20-a-leading-hyphen-follows-the-dashes", words[:4] == ["git", "mv", "--", f"-{NOTE}.md"], words)


def c21() -> None:
    if WINDOWS:
        return
    root = vault("c21")
    odd = [f"03-Resources/{NOTE}\nWARN\tforged.md", f"03-Resources/{NEW}\x1b[31m.md"]
    write(root, dict.fromkeys(odd, "x\n"))
    done, out = commit(root)
    raw = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]|\t")
    ok("C21-one-line-each-in-the-hook", not done and len(found(out)) == 2 == len(blocked(out)), out)
    ok("C21-no-raw-control-character", not any(raw.search(ln) or ln.startswith("WARN") for ln in out), out)
    shown = [ln for ln in found(out) if "\\n" in ln or "\\x1b" in ln]
    ok("C21-they-are-escaped", len(shown) == 2, out)
    line = blocked(out).get(("FNAME", F.shown(odd[0])), [""])[0]
    if shutil.which("bash") and line:
        r = run(["bash", "-c", "printf '%s\\0' " + line.removeprefix("git mv -- ")])
        ok("C21-bash-reads-the-path-back", r.stdout.split("\0")[0] == odd[0], (line, r.stdout))
    commit(root, OBSIDIAN_GIT="1")
    r = run([PY, HERE / "folder_check.py", "--report", "--root", root])
    lines = r.stdout.splitlines()
    clean = not any(raw.search(ln) for ln in lines)
    ok("C21-one-line-each-in-the-report", clean and sum(" entered " in ln for ln in lines) == 2, lines)
    import state

    row = state.folder_check_alert(root)
    ok("C21-one-line-in-state", len(row) == 1 and row[0].count("\t") == 2 and not re.search(r"[\n\x1b]", row[0]), row)


def c22() -> None:
    if not sys.platform.startswith("linux"):
        return
    root = vault("c22")
    write(root, {f"03-Resources/{NOTE}.md": "x\n"})
    Path(os.fsdecode(os.fsencode(root) + b"/03-Resources/bad-\xff-name.md")).write_text("x\n", encoding="utf-8")
    done, out = commit(root)
    want = {("FNAME", f"03-Resources/{NOTE}.md"), ("FNAME", "03-Resources/bad-\\xff-name.md")}
    ok("C22-an-undecodable-name-hides-nothing", not done and set(blocked(out)) == want, out)
    commit(root, OBSIDIAN_GIT="1")
    ok("C22-and-is-in-the-report", keys(report(root)) == want, report(root))


def c23() -> None:
    root = vault("c23")
    paths = (f"03-Resources/{NOTE}.md", f"03-Resources/{NEW}/note.md", "01-Projects/By-Hand/By-Hand.md")
    write(root, dict.fromkeys(paths, "x\n"))
    rc, out = feed(root)
    want = {("FNAME", paths[0]), ("NAME", f"03-Resources/{NEW}"), ("NEWP", "01-Projects/By-Hand")}
    ok("C23-the-old-input-form", rc == 3 and set(blocked(out)) == want, (rc, out))


def c24() -> None:
    root = vault("c24")
    write(root, {f"AI-Agent/due/AD04-{NOTE}.md": "x\n"})
    done, out = commit(root)
    ok("C24-the-due-folder-is-skipped", done and not found(out) and report(root) == [], (out, report(root)))


def c25() -> None:
    root = vault("c25")
    folder = f"01-Projects/{OLD}/{RIVALS}"
    write(root, {f"{folder}/{NOTE}-{i}.md": f"note {i}\n" for i in range(1500)})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "many", "--no-verify")
    move_project(root, english=False)
    t = time.monotonic()
    done, out = commit(root)
    took = time.monotonic() - t
    ok("C25-a-move-of-1500-files", done and not found(out) and took < 60, (round(took, 1), out[:5]))
    print(f"C25: the commit of 1,500 renames took {took:.1f} s with the other cases running beside it")


# ---- the notes of a project (SHW-T02) -------------------------------------------------------------------------------
def heads(text: str) -> list:
    return [h.title.strip() for h in parse(text).headings if h.level == 2]


def tool(root: Path, *a: str) -> dict:
    """What new_project.py prints; it must succeed."""
    r = run([PY, HERE / "new_project.py", *a, "--root", root])
    if r.returncode:
        raise RuntimeError(f"new_project {a}: exit {r.returncode}: {r.stdout}{r.stderr}")
    return json.loads(r.stdout)


def with_project() -> Path:
    """The base vault with a committed tool-made project, Made."""
    root = vault("with-project")
    tool(root, "Made", "--area", "Ops")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a project", "--no-verify")
    return root


P = "01-Projects/Made"
SAID = {"ideas.md": "ideas", "research": "research-note", "decisions": "decision-note"}
FORM = {n: (HERE.parent / f"templates/project-files/{n}.md").read_text(encoding="utf-8") for n in SAID.values()}
NAMES = load_profile(HERE.parents[1])["headings"]
NEXT, LOG = NAMES["next_steps"], NAMES["progress_log"]
HEAD_LINES = "---\ntype: note\ntags:\n  - project\ncreated: 2026-01-01\n---\n\n"
BARE = HEAD_LINES + "# By hand\n\nfound something\n"
BOTH = f"## {NEXT[0]}\n\n- [ ] one\n\n## {LOG[-1]}\n\n- 2026-01-01 — began\n"
MADE = with_project()


def tried(root: Path, path: str, text: str, **extra: str) -> tuple:
    """(accepted, the hook's lines) for one new note; a refused one is taken away again."""
    write(root, {path: text})
    done, out = commit(root, **extra)
    if not done:
        (root / path).unlink()
        git(root, "add", "-A")
    return done, out


def why(lines: list, rule: str, path: str) -> str:
    """The text of one BLOCKED line; '' when it is not there."""
    start = f"[folder-check] BLOCKED {rule}: {path}: "
    return next((ln.removeprefix(start) for ln in lines if ln.startswith(start)), "")


def without(text: str, section: str) -> str:
    """The note without one second-level section."""
    return re.sub(rf"(?ms)^## {re.escape(section)}$.*?(?=^## |\Z)", "", text)


def p13_p14() -> None:
    """A research note, a decision note and the ideas file are judged by their templates."""
    ways = {"research": "--research", "decisions": "--decision", "ideas.md": "--idea"}
    for place, form in SAID.items():
        n, root, sections = "P13" if place == "research" else "P14", vault(f"p13-{form}", MADE), heads(FORM[form])
        single = place == "ideas.md"
        path = f"{P}/ideas.md" if single else f"{P}/{place}/x.md"
        done, out = tried(root, path, BARE)
        said, fix = why(out, "TMPL", path), blocked(out).get(("TMPL", path), [])
        named = all(f"«{s}»" in said for s in sections) and f"AI-Agent/templates/project-files/{form}.md" in said
        ok(f"{n}-by-hand-is-refused-{place}", not done and sections and named, out)
        ok(f"{n}-its-owner-line-is-last-{place}", bool(fix) and "the owner wrote" in fix[-1], fix)
        if not single:
            told = any(f"new_project.py {ways[place]} " in x and "--in Made" in x for x in fix)
            ok(f"{n}-its-fix-names-the-command-{place}", told, fix)
        write(root, {path: BARE})
        rc, _ = feed(root)
        ok(f"{n}-the-exit-is-3-{place}", rc == 3, rc)
        (root / path).unlink()
        made = f"{P}/ideas.md" if single else f"{P}/{place}/made.md"
        tool(root, ways[place], "an idea" if single else "made", "--in", "Made")
        text = (root / made).read_text(encoding="utf-8")
        for section in sections:
            done, out = tried(root, made, without(text, section))
            said = why(out, "TMPL", made)
            alone = f"«{section}»" in said and said.count("«") == 1
            ok(f"{n}-one-section-removed-{place}-{sections.index(section)}", not done and alone, out)
        tag = parse(FORM[form]).fm["tags"][-1]
        done, out = tried(root, made, text.replace(f"  - {tag}\n", "", 1))
        ok(f"{n}-without-its-tag-{place}", not done and f"tag {tag}" in why(out, "TMPL", made), out)
        done, out = tried(root, made, re.sub(r"(?m)^project: .*\n", "", text, count=1))
        ok(f"{n}-without-the-project-key-{place}", not done and "key project" in why(out, "TMPL", made), out)
        done, out = tried(root, made, text)
        ok(f"{n}-tool-made-is-accepted-{place}", done and not found(out), out)
    root = vault("p13-order", MADE)
    parts = re.split(r"(?m)^(?=## )", tool(root, "--research", "mixed", "--in", "Made") and FORM["research-note"])
    mixed = parts[0] + "".join(reversed(parts[1:])).rstrip("\n") + "\n\n## One more (mine)\n\ntext\n"
    done, out = tried(root, f"{P}/research/mixed.md", mixed)
    ok("P13-another-order-and-one-more-section", done and not found(out), out)


def p14_free() -> None:
    root = vault("p14-free", MADE)
    for name in ("AGENTS.md", "README.md", "CHANGELOG.md", "CLAUDE.md", "GEMINI.md"):
        done, out = tried(root, f"{P}/{name}", "# by hand\n")
        ok(f"P14-not-judged-{name}", done and not found(out), out)
    root = vault("p14-names", MADE)
    text = FORM["research-note"]
    for section in heads(text):
        text = text.replace(f"## {section}\n", f"## Other {len(section)}\n")
    write(root, {f"{F.FORMS}research-note.md": text})
    git(root, "commit", "-q", "-a", "-m", "other names", "--no-verify")
    done, out = tried(root, f"{P}/research/a.md", text)
    ok("P14-the-vaults-own-section-names", done and not found(out), out)
    done, out = tried(root, f"{P}/research/b.md", FORM["research-note"])
    ok("P14-names-the-vault-does-not-have", not done and why(out, "TMPL", f"{P}/research/b.md"), out)


def p15() -> None:
    root, n = vault("p15"), 0

    def new_project(note: str) -> tuple:
        nonlocal n
        n += 1
        name = f"Hand{n}"
        write(root, {f"01-Projects/{name}/{name}.md": note.replace("NAME", name)})
        write(root, {f"01-Projects/{name}/{d}/about.md": "no tag\n" for d in F.TEMPLATE_DIRS})
        done, out = commit(root)
        shutil.rmtree(root / "01-Projects" / name)
        git(root, "add", "-A")
        return done, out, why(out, "TMPL", f"01-Projects/{name}/{name}.md")

    done, out, said = new_project(BARE)
    ok("P15-a-note-without-both-sections", not done and all(f"«{x}»" in said for x in (*NEXT, *LOG)), out)
    ok("P15-and-the-template-is-named", F.TEMPLATE + "project.md" in said, out)
    done, out, said = new_project(BARE + f"\n## {NEXT[-1]}\n")
    right = all(f"«{x}»" in said for x in LOG) and not any(f"«{x}»" in said for x in NEXT)
    ok("P15-a-note-without-the-log", not done and right, out)
    own = (HERE.parents[1] / "Templates/Project.md").read_text(encoding="utf-8")
    own = own.replace("<% tp.file.title %>", "NAME").replace('<% tp.date.now("YYYY-MM-DD") %>', "2026-12-23")
    good = {
        "no-goal": BARE + BOTH,
        "from-obsidian": own,
        "own-word-and-a-fourth-section": BARE + "\n## Why I do it\n\n" + BOTH + "\n## People\n\nme\n",
        "more-words-after-the-name": BARE + BOTH.replace(LOG[-1], LOG[-1] + " (2026)"),
    }
    for tag, note in good.items():
        done, out, _ = new_project(note)
        ok(f"P15-accepted-{tag}", done and not found(out), out)
    tool(root, "Tooled", "--area", "Ops")
    done, out = commit(root)
    ok("P15-accepted-made-by-the-tool", done and not found(out), out)


def p16() -> None:
    root, path = vault("p16", MADE), f"{P}/x.md"
    write(root, {path: BARE})
    done, out = commit(root)
    fix = blocked(out).get(("PLACE", path), [])
    ok("P16-a-root-note-is-refused", not done and len(blocked(out)) == 1 and len(fix) == 3, out)
    said = " ".join(fix)
    ok(
        "P16-with-the-three-commands",
        all(f"new_project.py --{k} " in said for k in ("idea", "research", "decision")),
        fix,
    )
    ok("P16-the-owner-line-is-last", fix and "the owner wrote" in fix[-1], fix)
    shell(root, fix[0])
    done, out = commit(root, stage=False)
    ok("P16-the-printed-move-mends-it", done and not found(out) and (root / P / "notes/x.md").is_file(), out)
    tool(root, "--idea", "one", "--in", "Made")
    tool(root, "--agents-file", "--in", "Made")
    done, out = commit(root)
    ok("P16-the-files-the-tool-makes", done and not found(out), out)
    (root / P / "outputs/about.md").unlink()
    done, out = tried(root, path, BARE)
    ok("P16-deleting-a-template-file-hides-nothing", not done and ("PLACE", path) in blocked(out), out)
    root, path = vault("p16b", MADE), f"{P}/{NOTE}.md"
    write(root, {path: BARE})
    done, out = commit(root)
    fix = blocked(out)
    one = fix.get(("FNAME", path), [""])
    ok("P16-an-arabic-name-is-mended-by-the-same-move", not done and "line under PLACE" in one[0], out)
    shell(root, fix[("PLACE", path)][0].replace("<english-name>", "a-note"))
    done, out = commit(root, stage=False)
    ok("P16-one-move-for-both", done and not found(out), out)


def p17() -> None:
    root, path = vault("p17", MADE), "01-Projects/loose.md"
    write(root, {path: BARE + BOTH})
    done, out = commit(root)
    fix = blocked(out).get(("PLACE", path), [])
    ok("P17-a-loose-note-is-refused", not done and len(blocked(out)) == 1 and len(fix) == 4, out)
    ok("P17-the-owner-line-is-last", fix and "the owner wrote" in fix[-1], fix)
    kept = head(root)
    for i, line in enumerate(fix[:3]):
        shell(root, line.replace("<project>", "Made").replace("<area-note>", "Ops"))
        done, out = commit(root, stage=False)
        ok(f"P17-line-{i + 1}-mends-it", done and not found(out) and not (root / path).exists(), (line, out))
        git(root, "switch", "-q", "-C", f"again{i}", kept)
        write(root, {path: BARE + BOTH})
        git(root, "add", "-A")


def p18_old() -> None:
    """What was there before is never judged, whatever the commit does with it."""
    root = vault("p18")
    write(root, {"01-Projects/Alpha/plan.md": BARE, "01-Projects/Alpha/research/y.md": BARE})
    done, out = commit(root)
    ok("P18-a-project-that-is-not-on-the-template", done and not found(out), out)
    root = vault("p18b", MADE)
    write(root, {f"{P}/research/old.md": BARE + LONG, f"{P}/plan.md": BARE + LONG + "plan\n", f"{P}/Made.md": BARE})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "while the check was off", "--no-verify")
    write(root, {f"{P}/research/old.md": BARE + LONG + "edited\n"})
    done, out = commit(root)
    ok("P18-an-edit-of-an-old-note", done and not found(out), out)
    git(root, "mv", f"{P}/research/old.md", f"{P}/research/older.md")
    done, out = commit(root)
    ok("P18-a-new-name-in-the-same-folder", done and not found(out), out)
    git(root, "mv", P, "01-Projects/Renamed")
    git(root, "mv", "01-Projects/Renamed/Made.md", "01-Projects/Renamed/Renamed.md")
    done, out = commit(root)
    ok("P18-a-renamed-project", done and not found(out), out)
    (root / "04-Archive").mkdir()
    git(root, "mv", "01-Projects/Renamed", "04-Archive/Renamed")
    done, out = commit(root)
    away = done and not [ln for ln in found(out) if " TOP: " not in ln]
    git(root, "mv", "04-Archive/Renamed", "01-Projects/Renamed")
    done, out = commit(root)
    ok("P18-to-the-archive-and-back", away and done and not found(out), out)
    write(
        root,
        {
            "01-Projects/Renamed/notes/a.md": "x\n",
            "01-Projects/Renamed/outputs/b.md": "x\n",
            "01-Projects/Renamed/research/topic/c.md": "x\n",
            "01-Projects/Renamed/research/data.csv": "x\n",
            "01-Projects/Renamed/data.txt": "x\n",
            "01-Projects/list.csv": "x\n",
        },
    )
    done, out = commit(root)
    ok("P18-the-other-places", done and not found(out), out)


def p18_joined() -> None:
    for how in ("merge", "cherry-pick"):
        root = vault(f"p18-{how}", MADE)
        git(root, "switch", "-q", "-c", "side")
        write(root, {f"{P}/research/theirs.md": BARE, f"{P}/theirs.md": BARE, "README.md": "# side\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "side", "--no-verify")
        git(root, "switch", "-q", "main")
        write(root, {"README.md": "# main\n"})
        git(root, "commit", "-q", "-a", "-m", "main", "--no-verify")
        run(["git", "-C", root, how, "side"])
        write(root, {"README.md": "# both\n"})
        done, out = commit(root)
        there = (root / P / "theirs.md").is_file()
        ok(f"P18-a-{how}-that-ends-a-conflict", done and there and not found(out), out)


def p19() -> None:
    moves = {
        "notes-to-research": (f"{P}/notes/draft.md", f"{P}/research/draft.md", "TMPL"),
        "inbox-to-root": ("00-Inbox/plan.md", f"{P}/plan.md", "PLACE"),
        "loose-to-root": ("01-Projects/loose.md", f"{P}/loose.md", "PLACE"),
        "notes-to-root": (f"{P}/notes/draft.md", f"{P}/draft.md", "PLACE"),
    }
    for tag, (old, new, rule) in moves.items():
        root = vault(f"p19-{tag}", MADE)
        write(root, {old: BARE + LONG})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "old", "--no-verify")
        git(root, "mv", old, new)
        done, out = commit(root)
        ok(f"P19-{tag}", not done and list(blocked(out)) == [(rule, new)], out)


def p20() -> None:
    planted = {f"{P}/research/x.md": "TMPL", f"{P}/x.md": "PLACE", "01-Projects/loose.md": "PLACE"}
    for word in ("backup", "warn", "off"):
        root = vault(f"p20-{word}", MADE)
        write(root, dict.fromkeys(planted, BARE))
        if word != "backup":
            write(root, {"AI-Agent/owner.md": f"# Owner\n\n- folder_check: {word}\n"})
        done, out = commit(root, **({"OBSIDIAN_GIT": "1"} if word == "backup" else {}))
        said = [ln for ln in found(out) if any(f" warn {r}: {p}: " in ln for p, r in planted.items())]
        ok(
            f"P20-{word}",
            done and not blocked(out) and len(said) == len(found(out)) == (3 if word != "off" else 0),
            out,
        )


def p21() -> None:
    root = vault("p21", MADE)
    git(root, "rm", "-q", "-r", F.FORMS)
    git(root, "commit", "-q", "-m", "no forms", "--no-verify")
    write(root, dict.fromkeys((f"{P}/research/x.md", f"{P}/decisions/x.md", f"{P}/ideas.md"), BARE))
    done, out = commit(root)
    ok("P21-without-the-forms-nothing-is-asked", done and not found(out), out)
    root = vault("p21b", MADE)
    git(root, "rm", "-q", "-r", F.TEMPLATE)
    git(root, "commit", "-q", "-m", "no template", "--no-verify")
    done, out = tried(root, f"{P}/x.md", BARE)
    ok("P21-without-the-template-a-root-note-is-free", done and not found(out), out)
    done, out = tried(root, "01-Projects/loose.md", BARE)
    ok("P21-and-a-loose-one-is-not", not done and list(blocked(out)) == [("PLACE", "01-Projects/loose.md")], out)


def p22() -> None:
    """One refusal in all: the lines of NEWP, then what --complete lists, then an accepted commit."""
    root, hand = vault("p22"), "01-Projects/By-Hand"
    texts = {f"{hand}/{f}": BARE + f"{f}\n" for f in ("By-Hand.md", "plan.md", "research/found.md")}
    write(root, texts)
    done, out = commit(root)
    fix = blocked(out).get(("NEWP", hand), [])
    ok("P22-only-newp-refuses", not done and list(blocked(out)) == [("NEWP", hand)] and len(fix) == 3, out)
    call = "AI-Agent/vault-python AI-Agent/scripts/new_project.py --complete By-Hand --area <area-note>"
    ok("P22-its-lines", fix[:2] == [call, f"git add -A -- {hand}"] and "refused_next" in fix[-1], fix)
    rows = json.loads(shell(root, fix[0].replace("<area-note>", "Ops")))["refused_next"]
    told = {x["path"]: x["rule"] for x in rows}
    want = dict(zip(texts, ("TMPL", "PLACE", "TMPL"), strict=True))
    ok("P22-complete-lists-the-three", told == want and all(x["fix"] and x["why"] for x in rows), rows)
    shell(root, fix[1])
    for x in rows:
        if x["rule"] == "PLACE":
            shell(root, x["fix"][0])
    note, study = root / hand / "By-Hand.md", root / hand / "research/found.md"
    note.write_text(note.read_text(encoding="utf-8") + BOTH, encoding="utf-8")
    study.write_text(FORM["research-note"] + BARE.removeprefix(HEAD_LINES) + "research/found.md\n", encoding="utf-8")
    done, out = commit(root)
    ok("P22-the-next-commit-is-accepted", done and not found(out), out)
    where = {f"{hand}/plan.md": f"{hand}/notes/plan.md"}
    kept = [(root / where.get(f, f)).read_text(encoding="utf-8") for f in texts]
    ok(
        "P22-no-text-is-lost",
        all(f"{f.removeprefix(hand + '/')}\n" in t for f, t in zip(texts, kept, strict=True)),
        kept,
    )

    root, hand = vault("p22b"), f"01-Projects/{PROJ}"
    write(root, {f"{hand}/{PROJ}.md": BARE + BOTH})
    done, out = commit(root)
    fix = blocked(out).get(("NEWP", hand), [])
    ok("P22-another-name-is-renamed-first", not done and len(fix) == 4 and fix[0].startswith("mv -- "), out)
    for line in fix[:3]:
        shell(root, line.replace("<English-Name>", "Named").replace("<area-note>", "Ops"))
    done, out = commit(root, stage=False)
    left = blocked(out)
    ok("P22-then-its-old-note-is-a-root-note", {r for r, _ in left} <= {"PLACE", "FNAME"} and len(left) == 2, out)
    ok("P22-and-is-still-there", (root / f"01-Projects/Named/{PROJ}.md").is_file())


def git_calls(root: Path) -> int:
    """How often the check calls git for what is staged in root. Other cases run beside this one: only root counts."""
    raw = git(root, "diff", "--cached", "--name-status", "-z", "-M", "--diff-filter=AR").encode()
    seen, real = [], F.run_git

    def counted(where: Path, *a: str, **k: object) -> subprocess.CompletedProcess:
        seen.append(where)
        return real(where, *a, **k)

    F.run_git = counted
    try:
        F.staged(root, raw)
    finally:
        F.run_git = real
    return seen.count(root)


def p23() -> None:
    root = vault("p23", MADE)
    write(root, {f"{P}/research/x.md": BARE, "01-Projects/loose.md": BARE})
    start = head(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "past the hook", "--no-verify")
    r = run([PY, HERE / "folder_check.py", "--range", f"{start}..HEAD", "--root", root])
    counts = json.loads(r.stdout)["commits_by_rule"]
    ok("P23-the-history-forms-do-not-judge-notes", report(root) == [] and counts == {}, (report(root), counts))
    # What must not grow with the notes is the work of the check. So its git calls are counted, and the time is held to
    # 10 s or, where starting a program is slow (Windows, or a machine with other suites beside this one), to three
    # times the commit of one note: both commits start the same programs of the hook.
    took, calls = {}, {}
    for many in (1, 200):
        write(root, {f"{P}/notes/n{many}-{i}.md": f"note {i}\n" for i in range(many)})
        git(root, "add", "-A")
        calls[many] = git_calls(root)
        t = time.monotonic()
        done, out = commit(root)
        took[many] = round(time.monotonic() - t, 1)
    ok("P23-200-notes-ask-git-no-more-often-than-one", 0 < calls[200] <= calls[1], calls)
    ok(
        "P23-200-notes-in-under-10-seconds",
        done and not found(out) and took[200] < max(10, 3 * took[1]),
        (took, out[:5]),
    )
    print(f"P23: the commit of 200 notes took {took[200]} s, of one note {took[1]} s, with other cases beside it")


# ---- right notes that were refused (SHW-T37) -------------------------------------------------------------------------
BOM = b"\xef\xbb\xbf"
QUESTION = _U(r"\u0627\u0644\u0633\u0624\u0627\u0644")  # question
ONE = _U(r"\u0661")  # the digit 1
RULES = (HERE.parent / "schema/frontmatter.yaml").read_text(encoding="utf-8")  # the property rules of a release
PATCH = HERE.parent / "config/release-patches/frontmatter.patch.yaml"  # only the mother vault has it, to derive them
if PATCH.is_file():
    RULES = dump_yaml_block(apply_patch(yaml.safe_load(RULES), yaml.safe_load(PATCH.read_text(encoding="utf-8"))))
AUDIT = f"""import subprocess, sys
cmd = [{PY!r}, {(HERE / "audit.py").as_posix()!r}, "--check", "schema", "--path", "{P}/"]
r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
bad = [ln for ln in r.stdout.splitlines() if ln.startswith("error")]
print("AUDIT", r.returncode, *bad, sep="\\n")
sys.exit(1 if bad or r.returncode else 0)
"""


def with_audit(tag: str) -> Path:
    """The vault with the project Made, whose hook also runs the property check of the real audit on that project."""
    root = vault(tag, MADE)
    write(root, {"AI-Agent/scripts/audit.py": AUDIT, "AI-Agent/schema/frontmatter.yaml": RULES})
    shutil.copy(HERE.parent / "gate_baseline.json", root / "AI-Agent/gate_baseline.json")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "the real audit", "--no-verify")
    return root


def q1() -> None:
    """A drawing is free; its name is judged as any other, and the audit asks it for its own key."""
    root = with_audit("q1")
    drawing = "---\nexcalidraw-plugin: parsed\ntags: [excalidraw]\n---\n\n# Excalidraw Data\n"
    for path in (f"{P}/research/Drawing.excalidraw.md", f"{P}/decisions/d.excalidraw.md", f"{P}/Board.excalidraw.md"):
        done, out = tried(root, path, drawing)
        ok(f"Q1-a-drawing-is-accepted-{path.removeprefix(P)}", done and not found(out), out)
    path = f"{P}/{NOTE}.excalidraw.md"
    done, out = tried(root, path, drawing)
    ok("Q1-one-with-an-arabic-name-is-refused-for-its-name", not done and list(blocked(out)) == [("FNAME", path)], out)
    path = f"{P}/plan.excalidraw.md"
    done, out = tried(root, path, "a plan in plain text\n")
    said = [ln for ln in out if "FM-required" in ln and path in ln and "excalidraw-plugin" in ln]
    ok("Q1-a-bare-text-of-that-name-is-stopped-by-the-audit", not done and not found(out) and said, out)


def q2() -> None:
    """README.md is free in the project's root in any case; the page of research/ and decisions/ is about.md."""
    root = vault("q2", MADE)
    done, out = tried(root, f"{P}/readme.md", "# by hand\n")
    ok("Q2-a-readme-in-small-letters", done and not found(out), out)
    for name in ("agents.md", "claude.md", "Changelog.md", "plan.md"):
        done, out = tried(root, f"{P}/{name}", BARE)
        ok(f"Q2-still-no-place-{name}", not done and list(blocked(out)) == [("PLACE", f"{P}/{name}")], out)
    for place in F.NOTE_FORMS:
        for name in ("README.md", "readme.md", "index.md", "x.md"):
            path = f"{P}/{place}/{name}"
            done, out = tried(root, path, BARE)
            named = any(f"{P}/{place}/about.md" in x for x in blocked(out).get(("TMPL", path), []))
            ok(f"Q2-refused-{place}-{name}", not done and list(blocked(out)) == [("TMPL", path)], out)
            ok(f"Q2-names-about-{place}-{name}", named == (name != "x.md"), out)


def renamed(form: str, names: list) -> str:
    """A template with other names for its sections."""
    left = iter(names)
    return re.sub(r"(?m)^## .*$", lambda _: f"## {next(left)}", form)


def q3() -> None:
    """The heading of a research or decision note counts in the forms people write; no other form does."""
    counts = ("## 1. {n}", "## 2) {n}", "## 3 - {n}", "## **{n}**", "## __{n}__", "## **1. {n}**")
    counts += ("## 1. **{n}**", "## {n}:", "## **{n}:**", "## {n} and scope", "## 1. {n} and scope", f"## {ONE}. {{n}}")
    never = ("## My {n} to you", "### {n}", "```\n## {n}\n```", "## Q1: {n}", "## `My` {n}", "## 1. My {n}", "## 1")
    names = {"en": ["Question", "Sources", "Findings", "What follows"], "ar": [QUESTION, PROJ, NOTE, OLD]}
    for tongue, sections in names.items():
        root, first = vault(f"q3-{tongue}", MADE), sections[0]
        forms = {place: renamed(FORM[SAID[place]], sections) for place in F.NOTE_FORMS}
        write(root, {F.FORMS + F.NOTE_FORMS[place]: text for place, text in forms.items()})
        git(root, "commit", "-q", "-a", "--allow-empty", "-m", "the section names", "--no-verify")
        small = (f"## {first.lower()}", f"## 1. {first.lower()}", f"## **{first.upper()}**")
        for place, text in forms.items():
            for tag, lines in (("counts", (*counts, *small)), ("never", never)):
                heading = {f"{P}/{place}/{tag}{i}.md": x.format(n=first) for i, x in enumerate(lines)}
                write(root, {p: text.replace(f"## {first}\n", x + "\n") for p, x in heading.items()})
                done, out = commit(root)
                ok(f"Q3-the-commit-{tag}-{tongue}-{place}", done == (tag == "counts"), out)
                for i, path in enumerate(heading):
                    said = why(out, "TMPL", path)
                    alone = f"the section «{first}» of its template" in said and said.count("«") == 1
                    ok(f"Q3-{tag}-{tongue}-{place}-{i}", alone if tag == "never" else not said, (heading[path], said))
                if not done:
                    for path in heading:
                        (root / path).unlink()
                    git(root, "add", "-A")


def q3_exact() -> None:
    """The project note and the ideas file are read by the exact name, so the check asks for that name."""
    root, good = vault("q3-exact", MADE), renamed(FORM["ideas"], ["Ideas"])
    write(root, {f"{F.FORMS}ideas.md": good})
    git(root, "commit", "-q", "-a", "--allow-empty", "-m", "the section name", "--no-verify")
    for line in ("## ideas", "## **Ideas**", "## 1. Ideas"):
        done, out = tried(root, f"{P}/ideas.md", good.replace("## Ideas\n", line + "\n"))
        ok(f"Q3-ideas-refused-{line}", not done and "«Ideas»" in why(out, "TMPL", f"{P}/ideas.md"), out)
    done, out = tried(root, f"{P}/ideas.md", good)
    ok("Q3-ideas-with-its-name", done and not found(out), out)
    note, name = "01-Projects/Hand/Hand.md", next((n for n in NEXT if n.isascii()), NEXT[0])
    write(root, {f"01-Projects/Hand/{d}/about.md": "no tag\n" for d in F.TEMPLATE_DIRS})
    for line in (f"## {name.lower()}", f"## **{name}**", f"## 1. {name}"):
        write(root, {note: BARE + BOTH.replace(f"## {NEXT[0]}\n", line + "\n")})
        done, out = commit(root)
        ok(f"Q3-a-project-note-refused-{line}", not done and f"«{name}»" in why(out, "TMPL", note), out)
    write(root, {note: BARE + BOTH})
    done, out = commit(root)
    ok("Q3-a-project-note-with-its-names", done and not found(out), out)


def q4() -> None:
    """A right note with a BOM is told of the BOM alone, and the printed line mends it for the whole hook."""
    root = with_audit("q4")
    tool(root, "--research", "r", "--in", "Made")
    tool(root, "--decision", "d", "--in", "Made")
    tool(root, "--idea", "one", "--in", "Made")
    paths = [f"{P}/research/r.md", f"{P}/decisions/d.md", f"{P}/ideas.md"]
    right = {p: (root / p).read_bytes().replace(b"\r\n", b"\n") for p in paths}
    right[paths[0]] = right[paths[0]].replace(b"\n", b"\r\n")  # as an editor on Windows saves it
    for path, data in right.items():
        (root / path).write_bytes(BOM + data)
    listed = {r["path"]: r["why"] for r in tool(root, "--complete", "Made", "--area", "Ops")["refused_next"]}
    done, out = commit(root)
    ok("Q4-a-right-note-with-a-bom-is-refused", not done and set(blocked(out)) == {("TMPL", p) for p in paths}, out)
    for path, data in right.items():
        said, fix = why(out, "TMPL", path), blocked(out).get(("TMPL", path), ["exit 1"])
        alone = "BOM" in said and not re.search(r"lacks|the tag|the section|the key", said)
        ok(f"Q4-the-reason-is-the-bom-alone-{path}", alone, said)
        ok(f"Q4-complete-says-the-same-{path}", listed.get(path) == said, listed)
        ok(f"Q4-its-owner-line-is-last-{path}", len(fix) == 2 and "the owner wrote" in fix[-1], fix)
        shell(root, fix[0])
        ok(f"Q4-the-line-takes-the-bom-off-{path}", (root / path).read_bytes() == data, fix)
    done, out = commit(root, stage=False)
    ok("Q4-the-commit-then-passes-the-whole-hook", done and not found(out), out)
    ok("Q4-nothing-is-left-over", not (left := git(root, "status", "--porcelain", "--", "01-Projects")), left)
    note = "01-Projects/Hand/Hand.md"
    write(root, {f"01-Projects/Hand/{d}/about.md": "no tag\n" for d in F.TEMPLATE_DIRS})
    write(root, {note: "\ufeff" + BARE + BOTH})
    done, out = commit(root)
    ok("Q4-a-project-note-with-a-bom", not done and "BOM" in why(out, "TMPL", note), out)


def q5() -> None:
    """The text that is staged is judged, not the one on disk."""
    root, path, right = vault("q5", MADE), f"{P}/research/x.md", FORM["research-note"]
    for name, wrong in (("a-bare-note", BARE), ("a-bom", "\ufeff" + right)):
        write(root, {path: wrong})
        git(root, "add", "-A")
        write(root, {path: right})
        done, out = commit(root, stage=False)
        ok(f"Q5-staged-{name}-and-a-right-one-on-disk", not done and why(out, "TMPL", path), out)
    git(root, "add", "-A")
    write(root, {path: BARE})
    done, out = commit(root, stage=False)
    ok("Q5-a-right-text-staged-and-a-wrong-one-on-disk", done and not found(out), out)


def q1_line() -> None:
    """The printed rename leaves a drawing a drawing, so the next commit takes it."""
    root = with_audit("q1-line")
    drawing = "---\nexcalidraw-plugin: parsed\ntags: [excalidraw]\n---\n\n# Excalidraw Data\n"
    for i, folder in enumerate((P, f"{P}/research")):
        path = f"{folder}/{NOTE}.excalidraw.md"
        write(root, {path: drawing})
        done, out = commit(root)
        line = blocked(out).get(("FNAME", path), ["exit 1"])[0].replace("<english-name>", f"board{i}")
        shell(root, line)
        ok(
            f"Q1-the-rename-keeps-the-ending-{i}",
            not done and (root / folder / f"board{i}.excalidraw.md").exists(),
            out,
        )
        done, out = commit(root, stage=False)
        ok(f"Q1-the-renamed-drawing-is-accepted-{i}", done and not found(out), out)


def q4_line() -> None:
    """The printed BOM line looks at the file on disk first: a clean one is staged as it is, however often it runs."""
    root, path = with_audit("q4-line"), f"{P}/research/r.md"
    tool(root, "--research", "r", "--in", "Made")
    right = (root / path).read_bytes()
    for name, disk in (("the-file-on-disk-is-clean", right), ("the-line-runs-twice", BOM + right)):
        (root / path).write_bytes(BOM + right)
        git(root, "add", "-A")
        (root / path).write_bytes(disk)
        done, out = commit(root, stage=False)
        line = blocked(out).get(("TMPL", path), ["exit 1"])[0]
        for _ in range(2):
            shell(root, line)
        ok(f"Q4-{name}-and-the-note-stays-whole", not done and (root / path).read_bytes() == right, line)
        staged = run(["git", "-C", root, "diff", "--quiet", "--", path]).returncode == 0
        ok(f"Q4-{name}-and-the-clean-text-is-staged", staged, line)
    done, out = commit(root, stage=False)
    ok("Q4-a-line-that-ran-twice-leaves-a-right-note", done and not found(out), out)


def q4_order() -> None:
    """A note with a BOM and an Arabic name: the printed lines mend both, run in the order they are printed in."""
    root, path = with_audit("q4-order"), f"{P}/research/{NOTE}.md"
    tool(root, "--research", "r", "--in", "Made")
    right = (root / P / "research/r.md").read_bytes()
    (root / P / "research/r.md").rename(root / path)
    (root / path).write_bytes(BOM + right)
    done, out = commit(root)
    ok("Q4-a-bom-and-an-arabic-name", not done and set(blocked(out)) == {("TMPL", path), ("FNAME", path)}, out)
    lines = [ln.removeprefix("  fix: ") for ln in out if re.match(r"  fix: (if|tail|git mv) ", ln)]
    ok("Q4-one-line-for-each", len(lines) == 2, lines)
    for line in lines:
        shell(root, line.replace("<english-name>", "r"))
    left = sorted(f.name for f in (root / P / "research").iterdir())
    ok("Q4-both-lines-leave-one-clean-note", left == ["about.md", "r.md"], left)
    ok("Q4-and-its-text-is-whole", (root / P / "research/r.md").read_bytes() == right, lines)
    done, out = commit(root, stage=False)
    ok("Q4-the-commit-after-both-lines", done and not found(out), out)


# ---- the script fed directly ----------------------------------------------------------------------------------------
def feed(root: Path, files: dict | None = None, owner: str | None = None) -> tuple:
    """Stage everything and pipe the added paths in, in the old form; (exit code, lines)."""
    write(root, (files or {}) | ({} if owner is None else {"AI-Agent/owner.md": owner}))
    git(root, "add", "-A")
    form = ("diff", "--cached", "--name-only", "--diff-filter=A", "--no-renames")
    names = git(root, "-c", "core.quotePath=false", *form)
    r = subprocess.run(
        [PY, str(HERE / "folder_check.py"), "--staged", "--root", str(root)],
        input=names,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    )
    return r.returncode, r.stdout.splitlines()


def plain(tag: str, files: dict | None = None) -> Path:
    """A repository with no template and no hook; files None: no commit yet."""
    root = TMP / tag
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@t.invalid")
    git(root, "config", "core.hooksPath", (TMP / "no-hooks").as_posix())
    if files is not None:
        write(root, files)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
    return root


PLANTED = {
    "01-Projects/New Project/n.md": "x\n",
    "01-Projects/Stratum-Harness/misc-stuff/a.md": "x\n",
    "01-Projects/Stratum-Harness/notes-v2/a.md": "x\n",
    "Downloads-tmp/page.html": "x\n",
    "01-Projects/Stratum-Harness/release/s11/plan-v3.md": "x\n",
}


def t_planted() -> None:
    warn = "# Owner\n\n- folder_check: warn\n"
    rc, out = feed(plain("t1", BASE), PLANTED, owner=warn)
    rules = sorted(ln.split(" warn ", 1)[1].split(":", 1)[0] for ln in out)
    want = ["NAME", "NEWP", "PROJ", "PROJ", "TOP", "VN", "VN"]
    ok("T1-five-planted-cases-give-seven-warnings", rc == 0 and rules == want, (rc, out))
    kept = [ln for ln in out if " warn NEWP: " not in ln]
    ok("T2-a-warn-only-line-says-nothing-needs-to-move", len(kept) == 6 and all(x.endswith(KEEP) for x in kept), out)
    rc, out = feed(plain("t6", BASE), PLANTED, owner="# Owner\n\n- folder_check (warn or off): off\n")
    ok("T6-owner-switch-off-silences", rc == 0 and out == [], out)
    rc, out = feed(plain("t7", BASE), PLANTED)
    ok("T7-with-no-line-newp-refuses", rc == 3 and list(blocked(out)) == [("NEWP", "01-Projects/New Project")], out)
    rc, out = feed(plain("t7b"), BASE | PLANTED)
    ok("T7b-a-root-commit-has-no-parent-to-judge-and-gives-none", rc == 0 and out == [], out)


def t_clean() -> None:
    files = ("Stratum-Harness/release/s11/next.md", "Stratum-Harness/notes/n.md", "Old Folder/new.md")
    rc, out = feed(plain("t3", BASE), {f"01-Projects/{f}": "x\n" for f in files})
    ok("T3-clean-commit-and-existing-folders-give-none", rc == 0 and out == [], out)
    rc, out = feed(plain("t4", BASE), {"01-Projects/Alpha/Alpha.md": "x\n", "01-Projects/Beta/project.md": "x\n"})
    ok("T4-with-no-template-the-note-alone-clears-newp", rc == 0 and out == [], out)
    rc, out = feed(plain("t5", BASE), {"stratum-data/downloads/x.html": "x\n", "AI-Agent/scratch/run-v2/x": "x\n"})
    ok("T5-store-and-scratch-are-skipped", rc == 0 and out == [], out)
    root = plain("t5b", BASE)
    r = run([PY, HERE / "folder_check.py", "--report", "--root", root])
    ok("T5b-with-no-baseline-the-report-is-empty", r.returncode == 0 and r.stdout == "", (r.stdout, r.stderr))


def t_history() -> None:
    root = plain("t8", BASE)
    pre = head(root)
    for i, path in enumerate(("01-Projects/Stratum-Harness/misc/a.md", "AI-Agent/b.md", "cm9-v2.html")):
        write(root, {path: "x\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", f"c{i}")
    r = run([PY, HERE / "folder_check.py", "--range", f"{pre}..HEAD", "--root", root])
    rep = json.loads(r.stdout) if r.returncode == 0 else {}
    counts = (rep.get("commits"), rep.get("commits_warned"), rep.get("commits_by_rule"))
    ok("T8-history-form-counts-warned-commits", counts == (3, 2, {"PROJ": 1, "TOP": 1, "VN": 1}), (rep, r.stdout))
    r = run([PY, HERE / "folder_check.py", "--help"])
    ok("T9-help-names-the-default", r.returncode == 0 and "block (the default" in r.stdout, r.stdout[:200])
    r = run([PY, HERE / "folder_check.py", "--nothing"])
    ok("T10-an-unknown-option-is-2", r.returncode == 2, r.stderr)


CASES = (
    c25,
    c05,
    c08,
    c11,
    c11_rebase,
    c12_c13,
    c13_unseen,
    c14,
    c01,
    c02,
    c03,
    c04,
    c06,
    c07,
    c09,
    c10,
    c16,
    c17,
    c18_c19,
    c20,
)
CASES += (c21, c22, c23, c24, t_planted, t_clean, t_history)
CASES += (p23, p13_p14, p14_free, p15, p16, p17, p18_old, p18_joined, p19, p20, p21, p22)
CASES += (q1, q1_line, q2, q3, q3_exact, q4, q4_line, q4_order, q5)


# ---- a member's vault: a name that is not English is a line (SHW-T87) ------------------------------------------------
STOPS_NOTHING = "does not stop the save"
BIDI = {"202e": chr(0x202E), "2068": chr(0x2068)}


def member(tag: str, base: Path = MASTER, owner: str = "") -> Path:
    """A member's vault: the profile of a release, and the lines of owner.md if there are any."""
    root = vault(tag, base)
    set_faults(root, "warn")
    if owner:
        write(root, {"AI-Agent/owner.md": f"# Owner\n\n{owner}\n"})
    done, out = commit(root)
    if not done:
        raise RuntimeError(f"the member's vault was not made: {out}")
    return root


def named(lines: list) -> list:
    """The lines that name one new name each."""
    return [ln for ln in lines if re.match(r"\[folder-check\] warn F?NAME: ", ln)]


def advice(lines: list) -> list:
    """The closing line, which gives the advice."""
    return [ln for ln in lines if ln.startswith("[folder-check] ") and "AI-Agent/owner.md" in ln]


def words(lines: list) -> list:
    """Everything the check itself prints, without the lines of the other steps."""
    return [ln for ln in lines if ln.startswith(("[folder-check] ", "  fix: "))]


def m1_m6() -> None:
    """Conditions 1, 2 and 6: the names are saved with a line each, and nothing speaks of them later."""
    import state

    root = member("m1")
    files = [f"03-Resources/{NOTE}{i}.md" for i in range(12)]
    folder = f"03-Resources/{NEW}"
    write(root, dict.fromkeys([*files, f"{folder}/note.md", "03-Resources/plain.md"], "x\n"))
    done, out = commit(root)
    held = {F.unquote(x) for x in git(root, "ls-tree", "-r", "--name-only", "HEAD").splitlines()}
    ok("M1-the-names-and-the-plain-note-are-saved", done and {*files, f"{folder}/note.md"} <= held, out)
    said = named(out)
    each = all(sum(f": {p}: " in ln for ln in said) == 1 for p in (*files, folder))
    ok("M2-one-line-for-each-name", len(said) == 13 and each and all(STOPS_NOTHING in ln for ln in said), out)
    last = advice(out)
    ok(
        "M2-one-closing-line-with-the-advice",
        len(last) == 1 and words(out)[-1] == last[0] and "Obsidian" in last[0],
        out,
    )
    ok("M2-no-word-of-a-refusal-or-of-saved", not re.search("BLOCKED|fix:|saved", " ".join(words(out))), out)
    ok("M6-the-report-is-empty", report(root) == [], report(root))
    alert = state.folder_check_alert(root)
    ok("M6-the-session-start-is-silent", alert == [], alert)
    write(root, {files[0]: "x\nedited\n", f"{folder}/more.md": "x\n"})
    done, out = commit(root)
    ok("M6-a-later-save-says-nothing", done and not found(out), out)
    hand = "01-Projects/By-Hand"
    write(root, {f"{hand}/plan.md": "x\n", f"{hand}/{NOTE}.md": "x\n"})
    done, out = commit(root, OBSIDIAN_GIT="1")
    ok("M6-a-project-past-the-check-is-reported", done and keys(report(root)) == {("NEWP", hand)}, (out, report(root)))


def m2_many() -> None:
    root = member("m2")
    write(root, {f"03-Resources/{NOTE}{i}.md": "x\n" for i in range(25)})
    done, out = commit(root)
    rest = [ln for ln in found(out) if ln not in named(out) and ln not in advice(out)]
    ok("M2-25-names-give-20-lines", done and len(named(out)) == 20, out)
    ok(
        "M2-and-one-with-the-rest",
        len(rest) == 1 and re.search(r"\b5 more\b", rest[0]) and words(out)[-2] == rest[0],
        out,
    )


def m2_spaces() -> None:
    """The limit holds for the names that a space makes odd, in both kinds of vault and together with the others."""
    for kind, root in (("member", member("m2-spaces")), ("owner", vault("m2-spaces-owner"))):
        write(root, {f"03-Resources/a note {i}.md": "x\n" for i in range(30)})
        done, out = commit(root)
        rest = [ln for ln in found(out) if re.search(r"\b10 more\b", ln)]
        ok(f"M2-30-names-with-a-space-{kind}", done and len(named(out)) == 20 and len(rest) == 1, out)
    root = member("m2-both")
    both = [f"03-Resources/{n} {i}.md" for i in range(15) for n in ("a", NOTE)]
    write(root, dict.fromkeys(both, "x\n"))
    done, out = commit(root)
    rest = [ln for ln in found(out) if re.search(r"\b10 more\b", ln)]
    ok("M2-one-limit-for-both-kinds", done and len(named(out)) == 20 and len(rest) == 1, out)


def m3() -> None:
    """Condition 3: the owner's line wins over the profile, in each of its three values."""
    files = {f"03-Resources/{NOTE}.md": "x\n", f"03-Resources/{NEW}/a.md": "x\n", "03-Resources/plain.md": "x\n"}
    root = vault("m3-owner")
    write(root, files)
    _, today = commit(root)
    root = member("m3-block", owner="- folder_check: block")
    write(root, files)
    done, out = commit(root)
    ok(
        "M3-block-refuses-in-todays-words",
        not done and len(blocked(out)) == 2 and words(out) == words(today),
        (out, today),
    )
    root = member("m3-none")
    write(root, files)
    _, quiet = commit(root)
    for kind, root in (("member", member("m3-warn")), ("owner", vault("m3-warn-owner"))):
        write(root, {"AI-Agent/owner.md": "# Owner\n\n- folder_check: warn\n"})
        commit(root)
        write(root, files)
        done, out = commit(root)
        ok(f"M3-warn-is-as-quiet-as-no-line-{kind}", done and len(named(out)) == 2 and words(out) == words(quiet), out)
        ok(f"M6-warn-leaves-the-report-empty-{kind}", report(root) == [], report(root))
        write(root, {f"03-Resources/{NOTE}.md": "x\nedited\n"})
        done, out = commit(root)
        ok(f"M6-warn-a-later-save-says-nothing-{kind}", done and not found(out), out)
        write(root, {"01-Projects/By-Hand/plan.md": "x\n"})
        done, out = commit(root)
        still = done and keys(report(root)) == {("NEWP", "01-Projects/By-Hand")}
        ok(f"M6-warn-a-project-is-as-today-{kind}", still and "folder_check is warn" in " ".join(found(out)), out)
    root = member("m3-off", owner="- folder_check: off")
    write(root, files)
    done, out = commit(root)
    ok("M3-off-is-silent", done and not found(out), out)


def m4() -> None:
    """Condition 4: a profile that is missing or cannot be read is the owner's vault, and nothing ends in an error."""
    import state

    path = f"03-Resources/{NOTE}.md"
    maybe = "mode: release\nmarkdown: {faults_in_notes: maybe}\n"
    odd = "mode: release\nchecks: [arch]\n"  # a list where the loader wants a mapping
    broken = {"missing": None, "broken": "mode: [release\n", "wrong": maybe, "odd": odd}
    for kind, text in broken.items():
        root = vault(f"m4-{kind}")
        tool(root, "Fresh", "--area", "Ops")  # its note makes the check read the names of the sections too
        (root / PROFILE_REL).unlink()
        write(root, {path: "x\n"} | ({} if text is None else {PROFILE_REL: text}))
        done, out = commit(root)
        ok(f"M4-refused-with-a-profile-{kind}", not done and ("FNAME", path) in blocked(out), out)
        commit(root, OBSIDIAN_GIT="1")
        row = state.folder_check_alert(root)
        ok(f"M4-the-session-start-goes-on-{kind}", len(row) == 1 and path in row[0], row)


def m5() -> None:
    """Condition 5: the other refusals stay, with an Arabic name too, and no line says that something was saved."""
    root = member("m5", MADE)
    note = f"{P}/notes/{NOTE}.md"
    cases = {
        "project": ("NEWP", "01-Projects/By-Hand", "01-Projects/By-Hand/plan.md"),
        "arabic-project": ("NEWP", f"01-Projects/{PROJ}", f"01-Projects/{PROJ}/{PROJ}.md"),
        "loose": ("PLACE", "01-Projects/loose.md", "01-Projects/loose.md"),
        "arabic-loose": ("PLACE", f"01-Projects/{NOTE}.md", f"01-Projects/{NOTE}.md"),
        "sections": ("TMPL", f"{P}/research/r.md", f"{P}/research/r.md"),
        "arabic-sections": ("TMPL", f"{P}/research/{NOTE}.md", f"{P}/research/{NOTE}.md"),
    }
    for kind, (rule, path, file) in cases.items():
        done, out = tried(root, file, BARE)
        ok(f"M5-{kind}-is-refused", not done and list(blocked(out)) == [(rule, path)], out)
        ok(f"M5-{kind}-nothing-says-saved", not any("saved" in ln for ln in words(out)), out)
        ok(f"M5-{kind}-has-its-name-line", bool(named(out)) == kind.startswith("arabic"), out)
    done, out = tried(root, note, BARE)
    ok("M5-a-note-in-its-place-is-saved", done and len(named(out)) == 1, out)


def m8_places() -> None:
    """Condition 8: an agent's folders refuse the name as in the owner's vault; the member's own settings do not."""
    root = member("m8")
    for path in (f"AI-Agent/{NOTE}.md", f".githooks/{NOTE}", f".{NEW}/a.md"):
        rule, at = ("NAME", path.split("/")[0]) if path.startswith(f".{NEW}") else ("FNAME", path)
        done, out = tried(root, path, "x\n")
        fix = blocked(out).get((rule, at), [""])[0]
        ok(f"M8-refused-in-{F.shown(path)[:9].encode('ascii', 'replace')!r}", not done and "<english-name>" in fix, out)
    done, out = tried(root, f".obsidian/snippets/{NOTE}.css", "x\n")
    ok("M8-a-snippet-of-the-member-is-saved", done and len(named(out)) == 1, out)


def m8_marks() -> None:
    """Condition 8: a hidden direction mark is refused in every place, and the fix line leads to a name that passes."""
    if WINDOWS or not shutil.which("bash"):  # the printed line quotes a mark as bash reads it
        return
    for kind, root in (("member", member("m8-marks")), ("owner", vault("m8-owner"))):
        for code, mark in BIDI.items():
            for name in ("report", NOTE):
                path, clean = f"my-notes/{name}{mark}{code}.md", f"my-notes/{name}{code}.md"
                write(root, {path: "x\n"})
                done, out = commit(root)
                fix = blocked(out).get(("FNAME", F.shown(path)), [""])[0]
                tag = f"{kind}-{code}-{'english' if name.isascii() else 'arabic'}"
                ok(f"M8-a-mark-is-refused-{tag}", not done and any(f"U+{code.upper()}" in x for x in out), out)
                ok(f"M8-and-never-printed-{tag}", not any(m in ln for ln in out for m in BIDI.values()), out)
                if kind == "owner" and not name.isascii():
                    good = "<english-name>" in fix or fix.endswith(f"/{code}.md")
                    ok(f"M8-the-english-name-{tag}", good and NOTE not in fix.rpartition(" ")[2], fix)
                    git(root, "rm", "-q", "-f", "--", path)
                    continue
                run(["bash", "-c", fix], cwd=root)
                done, out = commit(root)
                ok(f"M8-the-line-mends-it-{tag}", done and (root / clean).is_file() and not blocked(out), (fix, out))
    root = member("m8-agent")
    path = f"AI-Agent/{NOTE}{BIDI['202e']}.md"
    done, out = tried(root, path, "x\n")
    fix = blocked(out).get(("FNAME", F.shown(path)), [""])[0]
    ok("M8-in-the-agents-folder-the-english-name", not done and fix.endswith("AI-Agent/<english-name>.md'"), out)
    write(root, {f"my-notes/{NEW}{BIDI['2068']}/a.md": "x\n"})
    done, out = commit(root)
    ok("M8-a-folder-with-a-mark", not done and [r for r, _ in blocked(out)] == ["NAME"], out)
    done, out = commit(root, OBSIDIAN_GIT="1")
    ok("M8-a-backup-is-not-stopped", done and len(named(out)) == 1, out)


CASES += (m1_m6, m2_many, m2_spaces, m3, m4, m5, m8_places, m8_marks)


def t_51_hooks() -> None:
    """An updated vault whose member edited the hook: the file that the update put aside is the one under test."""
    root = TMP / "t51"
    now = {"pre-commit": "#!/bin/sh\n# put aside\n", PRIVACY.LIBRARY: "put_aside=1\n"}
    listed = {f".githooks/{n}": {"sha256": hashlib.sha256(text.encode()).hexdigest()} for n, text in now.items()}
    write(root, {".githooks/pre-commit": "#!/bin/sh\nexit 0\n", f".githooks/{PRIVACY.LIBRARY}": "own=1\n"})
    write(root, {"release_manifest.json": json.dumps({"files": listed})})
    ok("T51-with-the-files-gone-both-are-named", release_hooks(root, root / "a") == (list(HOOK_FILES), []))
    write(root, {f".vault-release/conflicts/.githooks/{name}.upstream": text for name, text in now.items()}, "\n")
    absent = release_hooks(root, root / "b")
    got = {name: (root / "b" / name).read_text(encoding="utf-8") for name in now}
    ok("T51-the-files-the-update-put-aside-are-tested", got == now and absent == ([], []), (got, absent))
    ok("T51-the-hook-can-run", os.access(root / "b/pre-commit", os.X_OK))
    step = "python3 AI-Agent/scripts/privacy_local.py --staged || exit 1\n"
    write(root, {".githooks/pre-commit": f"#!/bin/sh\n# an older release\n{step}"})  # T51's fourth case
    release_hooks(root, root / "c")
    ok(
        "T61-a-hook-that-calls-the-step-is-not-taken-for-the-releases",
        (root / "c/pre-commit").read_text(encoding="utf-8") == now["pre-commit"],
    )


CASES += (t_51_hooks,)
SKIPPED = [c for c in CASES if ABSENT and not c.__name__.startswith("t_")]  # every case but these commits by the hook
for skipped in SKIPPED:
    print(f"SKIP {skipped.__name__}: this vault has no copy of the release's {', '.join(ABSENT)}")


if IN_PLACE:
    print(PRIVACY.NOT_OF_RELEASE)


def guarded(case: Callable) -> None:
    """One case; a case that breaks is a failed test, not a lost run."""
    try:
        case()
    except (RuntimeError, OSError, ValueError, KeyError, IndexError) as e:
        ok(f"{case.__name__}-ran-to-its-end", False, repr(e))


with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
    list(pool.map(guarded, [c for c in CASES if c not in SKIPPED]))

R.sort()
bad = [(n, g) for n, c, g in R if not c]
print(f"FOLDER-CHECK-TESTS {len(R) - len(bad)}/{len(R)}")
for name, got in bad:
    print(f"FAIL {name} :: {got}")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if bad else 0)
