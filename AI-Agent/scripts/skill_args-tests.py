# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for skill_args (2026-10-23, AD10 C13 stage 1): verifies the
retrieval consumer of the MCP-style skill args contracts. Runs against the real
skills directory (read-only tool; no mutation possible), then on small scratch
trees in a temporary folder (SHW-T86): folders that are no skill, broken skills
and a release's skill that is gone. The last line printed names the skill that
is wrong: it is the line that a save shows. Usage: skill_args-tests"""

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

import skill_args as S
from _vaultlib import load_profile, scrub_git_env
from release_files import listed_paths

Check = tuple[str, object, str]  # its name, whether it holds, what was found
SAVE_SHOWS = 160  # characters of the last line, consumer_suites.run_plan


def run(*argv: str) -> tuple[int, str, str]:
    p = subprocess.run(
        [sys.executable, str(Path(S.__file__).resolve()), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return p.returncode, p.stdout, p.stderr


def map_count(root: Path, key: str) -> int:
    """A live counter, read from the one source of truth (consumer-map.yaml, C19 stage B) and not hardcoded: adding a
    skill must touch the map = mechanical proof of consumer awareness."""
    p = root / "AI-Agent" / "schema" / "consumer-map.yaml"
    if not p.exists():
        raise SystemExit(f"consumer-map.yaml missing: {p}")
    txt = p.read_text(encoding="utf-8")
    if txt.lstrip().startswith("---"):
        txt = txt.split("---", 2)[2]  # skip frontmatter (C19 lesson: yaml loader sees 2 docs otherwise)
    return yaml.safe_load(txt)["counters"][key]


def git(root: Path, *args: str) -> tuple[int, str]:
    """(exit code, output) of git in a vault; 1 where there is no git."""
    try:
        cmd = ["git", "-C", str(root), *args]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:
        return 1, ""
    return p.returncode, p.stdout.strip()


def last_with(root: Path, path: str) -> str:
    """The newest commit that holds a file: HEAD, else the parent of the commit that deleted it, else an empty text. A
    save that holds nothing but a deletion runs no suite (SHW-T109), so HEAD can lack the file by now."""
    if git(root, "cat-file", "-e", f"HEAD:{path}")[0] == 0:
        return "HEAD"
    _, deleted = git(root, "log", "-1", "--diff-filter=D", "--format=%H", "--", path)
    code, parent = git(root, "rev-parse", "--short", "--verify", "-q", f"{deleted}^") if deleted else (1, "")
    return parent if code == 0 and git(root, "cat-file", "-e", f"{parent}:{path}")[0] == 0 else ""


def missing_line(root: Path, name: str) -> str:
    """What to do when one of the release's skills is gone. The command names the one file: a changed file beside it
    keeps its words."""
    path = f"AI-Agent/skills/{name}/SKILL.md"
    commit, said = last_with(root, path), f"the release's skill `{S.shown(name)}` is missing"
    if not commit:
        return f"{said}; the next update of Stratum brings it back"
    word = path.replace("'", "'\"'\"'")
    return f"{said}; bring it back: `git checkout {commit} -- '{word}'`"


def check_all(root: Path, tool: Any) -> tuple[list[Check], list[str]]:
    """T3: --all covers every skill, each with its full contract, and their number meets the map. Returns (results,
    the lines that name what is wrong)."""
    skills = tool.skill_names()
    rc, out, err = tool.run("--all")
    rows = [ln.split("\t") for ln in out.splitlines()]
    # S17 D11: an installed release maps only the skills its manifest lists; a member's own skill still needs a full
    # row, but it is not counted against the map (the owner's vault has no manifest: every skill counts)
    listed = listed_paths(root) if load_profile(root)["mode"] == "release" else None
    parts = [x.split("/") for x in listed or ()]
    release = {p[2] for p in parts if len(p) == 4 and p[:2] == ["AI-Agent", "skills"] and p[3] == "SKILL.md"}
    core = [s for s in skills if listed is None or s in release]
    expected = map_count(root, "skills")
    broken = [f"{r[0]}: {r[1].strip('<>') if len(r) == 2 else 'its row does not have four columns'}"
              for r in rows if len(r) != 4]  # fmt: skip
    missing = [missing_line(root, s) for s in sorted(release - set(skills))]
    results = [
        ("T3-rows", rc == 0 and not err and len(rows) == len(skills), f"rc={rc} rows={len(rows)} skills={len(skills)}"),
        ("T3-contracts", not broken, f"{len(broken)} skill(s) without the three parts"),
        # C13 lesson: a bare prefix ("input=") is an empty value, so the prefix goes before the check
        ("T3-values", all(c.split("=", 1)[-1] for r in rows if len(r) == 4 for c in r[1:]), "an empty value"),
        (
            "T3-count",
            len(core) == expected,
            f"rows={len(rows)} skills={len(skills)} release-skills={len(core)} map={expected}",
        ),
    ]
    return results, broken + missing


def verdict(results: list[Check], named: list[str]) -> tuple[int, list[str]]:
    """(exit code, the lines to print). What names a skill comes last, since a save shows the last line only."""
    bad = [f"FAIL {name} :: {got}" for name, good, got in results if not good]
    head = f"SKILLARGS-TESTS {len(results) - len(bad)}/{len(results)}"
    return (1 if bad or named else 0), [head, *bad, *named]


# ---- the real skills ------------------------------------------------------------------------------------------------
class Real:
    """The tool as an agent runs it, on the vault that this suite lies in."""

    skill_names = staticmethod(S.skill_names)
    run = staticmethod(run)


def real_checks() -> list[Check]:
    r = []
    # T1: single-skill retrieval returns valid JSON with the three contract keys
    rc, out, err = run("vault-writer")
    a = json.loads(out) if rc == 0 else {}
    r.append(("T1-json", rc == 0 and set(a) == {"input", "output", "consumer"}, out[:80]))
    r.append(("T1-nonempty", all(isinstance(a.get(k), str) and a[k].strip() for k in a), str(a)[:80]))
    # T2: the retrieved contract matches the frontmatter on disk verbatim
    r.append(("T2-faithful", S.load_args("vault-writer") == a, "tool output != frontmatter args"))
    # T4: unknown skill -> exit 1 + error JSON, no traceback
    rc, out, err = run("no-such-skill")
    r.append(("T4-unknown", rc == 1 and json.loads(out).get("error") and "Traceback" not in err, f"rc={rc} {out[:60]}"))
    # T5: no argv -> usage on stderr + exit 2
    rc, out, err = run()
    r.append(("T5-usage", rc == 2 and "usage" in err, f"rc={rc} err={err[:60]}"))
    # T6: load_args on a skill that is not there returns None (future-proofing)
    r.append(("T6-noargs-none", S.load_args("__nonexistent__") is None, "None for missing skill"))
    return r


# ---- scratch trees (SHW-T86) ----------------------------------------------------------------------------------------
GOOD = "---\nname: {0}\nargs:\n  input: a request\n  output: a note\n  consumer: the agent\n---\n\n# {0}\n"
LONGEST = "proposal-critique-gate"  # the longest name among the release's skills
CORE = ("alpha", LONGEST)
MISSING = "missing or not one line of text"
BROKEN = {
    "no-args": (b"---\nname: x\n---\n", "it has no `args`"),
    "utf-16": (GOOD.format("x").encode("utf-16"), "its SKILL.md cannot be read as UTF-8"),
    "plain-text": (b"---\nname: x\nargs: a note\n---\n", f"`input`, `output`, `consumer` {MISSING}"),
    "two-lines": (
        b"---\nname: x\nargs:\n  input: |\n    a\n    b\n  output: b\n  consumer: c\n---\n",
        f"`input` {MISSING}",
    ),
    "two-missing": (b"---\nname: x\nargs:\n  input: a\n---\n", f"`output`, `consumer` {MISSING}"),
    "no-parse": (b"---\nname: broken: x\nargs:\n  input: a\n---\n", "its properties do not parse"),
}


class Scratch:
    """The tool, copied into a tree of its own and run there in this process."""

    def __init__(self, root: Path) -> None:
        spec = importlib.util.spec_from_file_location("skill_args_copy", root / "AI-Agent/scripts/skill_args.py")
        self.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tool)
        self.skill_names = self.tool.skill_names

    def run(self, *argv: str) -> tuple[int, str, str]:
        out, err, old = io.StringIO(), io.StringIO(), sys.argv
        sys.argv = ["skill_args.py", *argv]
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = self.tool.main()
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:  # a traceback in a shell
            rc = 1
            err.write(f"Traceback {type(e).__name__}: {e}")
        finally:
            sys.argv = old
        return rc, out.getvalue(), err.getvalue()


def tree(base: Path, name: str, release: bool) -> Path:
    """A vault with two skills; with `release`, an installed release that lists both."""
    root = base / f"{name}-{'release' if release else 'vault'}"
    for s in CORE:
        put(root, f"AI-Agent/skills/{s}/SKILL.md", GOOD.format(s).encode())
    put(root, "AI-Agent/schema/consumer-map.yaml", f"counters:\n  skills: {len(CORE)}\n".encode())
    (root / "AI-Agent/scripts").mkdir()
    shutil.copy(S.__file__, root / "AI-Agent/scripts/skill_args.py")
    if release:
        put(root, "AI-Agent/config/release_profile.yaml", b"mode: release\n")
        files = {f"AI-Agent/skills/{s}/SKILL.md": {"sha256": "0" * 64} for s in CORE}
        put(root, "release_manifest.json", json.dumps({"version": "1.0.0", "files": files}).encode())
    return root


def put(root: Path, rel: str, data: bytes) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)


def outcome(root: Path) -> tuple[int, list[str], int, list[str], str]:
    """(exit code of the T3 part, the lines it prints, the rows of --all, everything printed) in a scratch tree."""
    tool = Scratch(root)
    rc_all, out, err = tool.run("--all")
    rc, lines = verdict(*check_all(root, tool))
    return rc, lines, rc_all, out.splitlines(), "\n".join([out, err, *lines])


def no_crash(printed: str) -> bool:
    return "Traceback" not in printed and "IndexError" not in printed


def folder_cases(base: Path) -> list[Check]:
    """Conditions 7 and 8: a folder without a SKILL.md is no skill, whatever it holds."""
    r = []
    held = ("", "__pycache__/a.cpython-312.pyc", ".DS_Store", "Thumbs.db", "desktop.ini", "notes.md")
    for inside in held:
        for release in (True, False):
            name = f"no-skill-{inside.split('/')[0] or 'empty'}"
            root = tree(base, name, release)
            (root / "AI-Agent/skills/odd-folder").mkdir()
            if inside:
                put(root, f"AI-Agent/skills/odd-folder/{inside}", b"x")
            rc, lines, rc_all, rows, printed = outcome(root)
            good = rc == rc_all == 0 and len(rows) == len(CORE) and "odd-folder" not in printed and no_crash(printed)
            r.append((root.name, good, lines[-1]))
    return r


def broken_cases(base: Path) -> list[Check]:
    """Condition 9: a broken skill is named with its reason, in the last line."""
    r = []
    for name, (data, why) in BROKEN.items():
        root = tree(base, name, True)
        put(root, f"AI-Agent/skills/{name}/SKILL.md", data)
        rc, lines, rc_all, rows, printed = outcome(root)
        good = rc == 1 and rc_all == 0 and len(rows) == len(CORE) + 1 and no_crash(printed)
        r.append((f"broken-{name}", good and lines[-1] == f"{name}: {why}", lines[-1]))
    return r


def save(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")


def without_a_skill(base: Path, name: str) -> tuple[Path, Path, Path]:
    """(a saved release vault, the skill file that is then deleted, the changed file beside it)."""
    root = tree(base, name, True)
    folder = root / "AI-Agent/skills" / LONGEST
    put(root, f"AI-Agent/skills/{LONGEST}/more.txt", b"old words\n")
    git(root, "init", "-q")
    save(root)
    (folder / "more.txt").write_bytes(b"new words\n")
    (folder / "SKILL.md").unlink()
    return root, folder / "SKILL.md", folder / "more.txt"


def brought_back(root: Path, skill: Path, beside: Path, commit: str) -> tuple[bool, str]:
    """The last line names the skill and the commit, its command run as it is brings the file back and leaves the
    changed file beside it, and the suite of the next save passes."""
    rc, lines, _, _, printed = outcome(root)
    line, words = lines[-1], beside.read_bytes() if beside.is_file() else b""
    command = f"git checkout {commit} -- 'AI-Agent/skills/{LONGEST}/SKILL.md'"
    named = rc == 1 and f"`{LONGEST}` is missing" in line and line.endswith(f"`{command}`") and len(line) <= SAVE_SHOWS
    if not named or not no_crash(printed):
        return False, line
    done = subprocess.run(["sh", "-c", command], cwd=root, capture_output=True, check=False)  # noqa: S603, S607
    same = (beside.read_bytes() if beside.is_file() else b"") == words
    return done.returncode == 0 and skill.is_file() and same and outcome(root)[0] == 0, line


def gone_cases(base: Path) -> list[Check]:
    """Condition 10: a release's skill that is gone is named with the command that brings its file back, whether the
    deletion is unsaved, was saved alone or was saved with a note. Without a commit that has the file: no command."""
    r = []
    for what in ("file", "folder", "saved-alone", "saved-with-a-note"):
        root, skill, beside = without_a_skill(base, f"gone-{what}")
        first = git(root, "rev-parse", "--short", "HEAD")[1]
        if what == "folder":
            shutil.rmtree(skill.parent)
        if what == "saved-with-a-note":
            put(root, "00-Inbox/note.md", b"text\n")
        if what.startswith("saved"):
            beside.write_bytes(b"old words\n")
            save(root)
            beside.write_bytes(b"new words\n")
        r.append((f"gone-{what}", *brought_back(root, skill, beside, first if what.startswith("saved") else "HEAD")))
    root, *_ = without_a_skill(base, "gone-no-history")
    (root / ".git").rename(base / "history-put-away")  # not deleted: git's objects are read-only files on Windows
    git(root, "init", "-q")
    save(root)
    rc, lines, _, _, printed = outcome(root)
    good = rc == 1 and lines[-1].endswith(f"`{LONGEST}` is missing; the next update of Stratum brings it back")
    r.append(("gone-no-history", good and no_crash(printed), lines[-1]))
    return r


def main() -> int:
    scrub_git_env()  # the hook's GIT_DIR must not reach the temporary repositories
    results = real_checks()
    found, named = check_all(S.VAULT, Real)
    results += found
    with tempfile.TemporaryDirectory(prefix="skill_args-tests-") as tmp:
        for cases in (folder_cases, broken_cases, gone_cases):
            results += cases(Path(tmp))
    rc, lines = verdict(results, named)
    print("\n".join(lines))
    return rc


if __name__ == "__main__":
    sys.exit(main())
