#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for consumer_suites (C19-b stage C, AD10). Usage: consumer_suites-tests"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import consumer_suites as CS
from _vaultlib import scrub_git_env
scrub_git_env()  # a hook's GIT_* must not reach the temporary repositories (core.bare, 2026-12-09)

passed = failed = 0


def ok(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"FAIL {name} {extra}")


MAP = """---
status: active
tags: [AD10]
created: 2026-10-24
---

# map

counters:
  skills: 24

suites:
  stem_prefix:    "scripts/"
  time_cap_seconds: 300
  prefixes:
    - "skills/|skill_args"
    - "schema/|skill_args,derive_live_arch"
  fallback: audit, skill_args
"""


def tmp_map(text):
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


p = tmp_map(MAP)

# T1: load parses frontmatter, prefixes, fallback, cap
cfg = CS.load_config(p)
ok("T1 load parses", cfg["prefixes"][0] == ("skills/", ["skill_args"])
   and cfg["fallback"] == ["audit", "skill_args"] and cfg["stem_prefix"] == "scripts/"
   and cfg["time_cap_seconds"] == 300, cfg)

# T2: stem rule maps a tool to its own suite
suites, unknown = CS.plan(["scripts/radar_reconcile.py"], cfg)
ok("T2 stem maps tool->suite", "radar_reconcile-tests" in suites and not unknown, suites)

# T3: prefix maps a skill dir change to its consumer
suites, unknown = CS.plan(["skills/new-thing/SKILL.md"], cfg)
ok("T3 prefix skill->skill_args", suites == ["skill_args"] and not unknown, suites)

# T4: multiple prefixes merge in order, no dupes
suites, unknown = CS.plan(["skills/a/x.md", "schema/y.yaml"], cfg)
ok("T4 merge order", suites == ["skill_args", "derive_live_arch"] and not unknown, suites)

# T5: unknown path triggers fallback (Q1 mandatory broad set) — the anti-silent-drift core
suites, unknown = CS.plan(["01-Projects/note.md"], cfg)
ok("T5 unknown -> fallback", unknown == ["01-Projects/note.md"] and "audit" in suites and "skill_args" in suites, suites)

# T6: fallback is mandatory — empty fallback must raise
bad = tmp_map(MAP.replace("  fallback: audit, skill_args", "  fallback:"))
try:
    CS.load_config(bad)
    ok("T6 empty fallback raises", False, "no error raised")
except ValueError:
    ok("T6 empty fallback raises", True)
os.remove(bad)

# T7: missing suites block raises (gate blocks, never proceeds blindly)
try:
    CS.load_config(tmp_map("---\nstatus: active\n---\n\n# no suites\n"))
    ok("T7 missing suites raises", False)
except ValueError:
    ok("T7 missing suites raises", True)

# T8: stem rule never matches test files themselves (no self-loop)
suites, unknown = CS.plan(["scripts/skill_args-tests.py"], cfg)
ok("T8 no self-loop", "skill_args-tests-tests" not in suites, suites)

# T9: the real vault map loads and has a non-empty fallback
cfg2 = CS.load_config()
ok("T9 real map loads", bool(cfg2["fallback"]) and len(cfg2["prefixes"]) >= 3, cfg2["fallback"])

# T9b (S16d K2, S16c critique 1): a new script selects the release-wide suites. A release ships neither
# release_schema-tests nor this map line, so the row runs only where that suite exists.
if CS.suite_file("release_schema"):
    new_suites, _ = CS.plan(["AI-Agent/scripts/zz_new_tool.py"], cfg2)
    ok("T9b a new script selects release_schema, walk_guard, independence_proof",
       {"release_schema", "walk_guard", "independence_proof"} <= set(new_suites), new_suites)

# T10: help exits 0 (archmap convention, C17)
import subprocess
r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "consumer_suites.py"), "-h"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
ok("T10 help exit=0", r.returncode == 0, r.returncode)

# T11-T20 (T-02e, U-42): --staged / --run in a throwaway repo (never the real index)
import io
import contextlib
import shutil

def _git(root, *a):
    subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)

def _repo():
    root = tempfile.mkdtemp(prefix="cs-run-")
    _git(root, "init", "-q")
    os.makedirs(os.path.join(root, "AI-Agent", "scripts"))
    return root

def _w(root, rel, text):
    f = os.path.join(root, rel)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)

CFG = {"prefixes": [("AI-Agent/scripts/audit.py", ["audit"])], "fallback": ["audit"], "stem_prefix": "AI-Agent/scripts/", "time_cap_seconds": 60}
R1 = _repo()
try:
    _w(R1, "AI-Agent/scripts/foo.py", "x = 1\n")
    _w(R1, "AI-Agent/scripts/foo-tests.py", "print('ok')\n")
    _w(R1, "AI-Agent/scripts/old.py", "y = 1\n")
    _git(R1, "add", "-A"); _git(R1, "commit", "-q", "-m", "base")
    _w(R1, "AI-Agent/scripts/foo.py", "x = 2\n")
    _w(R1, "AI-Agent/scripts/new.py", "z = 1\n")
    os.remove(os.path.join(R1, "AI-Agent/scripts/old.py"))
    _git(R1, "add", "-A")
    ok("T11 staged_paths = added/modified, not deleted", sorted(CS.staged_paths(R1)) == ["AI-Agent/scripts/foo.py", "AI-Agent/scripts/new.py"], CS.staged_paths(R1))
    rc, lines = CS.run_plan(["AI-Agent/scripts/foo.py"], CFG, root=R1)
    ok("T12 green suite -> rc 0 and PASS line", rc == 0 and lines == ["PASS foo-tests "], (rc, lines))
    _w(R1, "AI-Agent/scripts/foo-tests.py", "import sys\nprint('boom')\nsys.exit(1)\n")
    rc, lines = CS.run_plan(["AI-Agent/scripts/foo.py"], CFG, root=R1)
    ok("T13 failing suite -> rc 1 and FAIL line with its output", rc == 1 and lines[-1].startswith("FAIL foo-tests boom"), (rc, lines))
    _w(R1, "AI-Agent/scripts/foo-tests.py", "print('ok')\n")
    _w(R1, "AI-Agent/scripts/broken.py", "def (:\n")
    rc, lines = CS.run_plan(["AI-Agent/scripts/broken.py"], CFG, root=R1)
    ok("T14 syntax error -> rc 1 COMPILE FAIL", rc == 1 and lines[0].startswith("COMPILE FAIL AI-Agent/scripts/broken.py"), (rc, lines))
    rc, lines = CS.run_plan(["AI-Agent/scripts/audit.py"], CFG, root=R1)
    ok("T15 mapped suite without a file -> rc 1 MISSING", rc == 1 and lines[-1].startswith("MISSING audit"), (rc, lines))
    rc, lines = CS.run_plan(["AI-Agent/scripts/nostem.py"], CFG, root=R1)
    ok("T16 stem-derived suite without a file -> SKIP, rc 0", rc == 0 and lines == ["SKIP nostem-tests (no suite file)"], (rc, lines))
    _w(R1, "AI-Agent/scripts/foo-tests.py", "import sys\nprint('not here')\nsys.exit(77)\n")
    rc, lines = CS.run_plan(["AI-Agent/scripts/foo.py"], CFG, root=R1)
    ok("T16b suite exiting 77 -> SKIP, rc 0 (not applicable in this tree)", rc == 0 and lines == ["SKIP foo-tests (exit 77: not applicable here)"], (rc, lines))
    _w(R1, "AI-Agent/scripts/foo-tests.py", "print('ok')\n")
    rc, lines = CS.run_plan(["AI-Agent/scripts/foo.py"], dict(CFG, time_cap_seconds=0), root=R1)
    ok("T17 exhausted time cap -> TIMEOUT rc 1", rc == 1 and lines[-1].startswith("TIMEOUT foo-tests"), (rc, lines))
    _w(R1, "AI-Agent/scripts/audit.py", "a = 1\n")
    _w(R1, "AI-Agent/scripts/audit-tests.py", "print('once')\n")
    rc, lines = CS.run_plan(["AI-Agent/scripts/audit.py"], CFG, root=R1)
    ok("T17b one file named by the stem rule and the map runs once", rc == 0 and lines == ["PASS audit-tests "], (rc, lines))
finally:
    shutil.rmtree(R1, ignore_errors=True)

_err, _out = io.StringIO(), io.StringIO()
with contextlib.redirect_stderr(_err), contextlib.redirect_stdout(_out):
    rc_bogus = CS.main(["--bogus"])
ok("T18 unknown option -> exit 2 on stderr", rc_bogus == 2 and "--bogus" in _err.getvalue() and _out.getvalue() == "", (rc_bogus, _err.getvalue()))
_orig_staged, _orig_run, _orig_popen = CS.staged_paths, CS.run_plan, subprocess.Popen
_git_calls = []


def _counted(cmd: list, **how: object) -> object:
    _git_calls.append(cmd)
    return _orig_popen(cmd, **how)


# Before T19 on purpose: a tool that reads the index past the stand-in would let T19 start this suite inside itself.
CS.staged_paths, CS.run_plan, subprocess.Popen = (lambda root=None: []), (lambda *a, **k: (0, ["ran"])), _counted
CS._deleted[:] = ["left/from an earlier reading"]
_out = io.StringIO()
try:
    with contextlib.redirect_stdout(_out):
        rc_stand_in = CS.main(["--staged", "--run"])
finally:
    CS.staged_paths, CS.run_plan, subprocess.Popen = _orig_staged, _orig_run, _orig_popen
ok("T109-18 a stand-in for staged_paths gets no deleted path and no git process",
   (rc_stand_in, _out.getvalue(), _git_calls, CS.deleted_paths()) == (0, "", [], []), (rc_stand_in, _git_calls))
_out = io.StringIO()
CS.staged_paths = lambda root=None: []
try:
    with contextlib.redirect_stdout(_out):
        rc_empty = CS.main(["--staged", "--run"])
finally:
    CS.staged_paths = _orig_staged
ok("T19 nothing staged -> rc 0 and silent (no docstring dump)", rc_empty == 0 and _out.getvalue() == "", _out.getvalue()[:60])
_ran = []
CS.run_plan = lambda paths, cfg, root=None, python=None: (_ran.append(paths) or (0, []))
CS.staged_paths = lambda root=None: ["AI-Agent/scripts/state.py"]
try:
    with contextlib.redirect_stdout(io.StringIO()):
        rc_run = CS.main(["--staged", "--run"])
finally:
    CS.run_plan, CS.staged_paths = _orig_run, _orig_staged
ok("T20 --staged --run really calls run_plan with the staged paths", rc_run == 0 and _ran == [["AI-Agent/scripts/state.py"]], _ran)

# T21-T39 (SHW-T09): a staged file that is the release's own asks for no suite. Each case is one whole run of the script
# in a throwaway vault, where every tool's suite fails with its own word, so a suite that ran shows.
import hashlib
import json
from pathlib import Path

from _vaultlib import rmtree_force

HERE = Path(__file__).resolve().parent
TOOLS = "AI-Agent/scripts/"
AR = TOOLS + chr(0x645) + ".py"  # the name in Arabic; no Arabic text stands in a shipped source
MADE: list[str] = []


def _vault(manifest: str | None = "", policy: str = "replace", **changed: str) -> str:
    """A vault with a release staged: `foo.py`, `bar.py` and a tool with an Arabic name, each with a suite that fails.
    `manifest` replaces the release's own, None leaves it out; `policy` is what an update does with `foo.py`; `changed`
    gives a tool another text after that."""
    root = tempfile.mkdtemp(prefix="cs-rel-")
    MADE.append(root)
    _git(root, "init", "-q")
    _w(root, ".gitattributes", "* text=auto eol=lf\n")
    _w(root, TOOLS + "consumer_suites.py", (HERE / "consumer_suites.py").read_text(encoding="utf-8"))
    _w(root, "AI-Agent/schema/consumer-map.yaml", 'suites:\n  stem_prefix: "AI-Agent/scripts/"\n  fallback: broad\n')
    _w(root, TOOLS + "broad-tests.py", "raise SystemExit('ran the broad set')\n")
    files = {TOOLS + "foo.py": "x = 1\ny = 2\n", TOOLS + "bar.py": "x = 1\n", AR: "x = 1\n"}
    for rel in files:
        _w(root, rel[:-3] + "-tests.py", "raise SystemExit('it ran')\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "before the update")
    policies = {TOOLS + "foo.py": policy}
    sums = {rel: {"sha256": hashlib.sha256(text.encode()).hexdigest(), "policy": policies.get(rel, "replace")}
            for rel, text in files.items()}
    if manifest is not None:
        _w(root, "release_manifest.json", manifest or json.dumps({"files": sums}))
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "the manifest")
    for rel, text in files.items():
        _w(root, rel, changed.get(Path(rel).stem, text))
    _git(root, "add", "-A")
    return root


def _save(root: str, *args: str) -> tuple[int, list[str]]:
    """What the hook runs in that vault: (exit code, lines)."""
    cmd = [sys.executable, os.path.join(root, TOOLS, "consumer_suites.py"), *(args or ("--staged", "--run"))]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                       env={**os.environ, "PYTHONUTF8": "1"})
    return r.returncode, (r.stdout + r.stderr).splitlines()


ALL = ["FAIL bar-tests it ran", "FAIL foo-tests it ran", f"FAIL {Path(AR).stem}-tests it ran"]
SAID = "LEFT OUT {} of {} files: unchanged from the release, whose CI ran their suites"
try:
    R2 = _vault()
    got = _save(R2)
    ok("T21 the release's own files -> no suite, one line", got == (0, [SAID.format(3, 3)]), got)
    got = _save(R2, "--staged")
    ok("T22 --staged alone names no suite for them", got == (0, []), got)
    got = _save(R2, "--check", TOOLS + "foo.py", "--run")
    ok("T23 a path given by hand runs its suite", got == (1, ALL[1:2]), got)
    _w(R2, TOOLS + "foo.py", "x = 1\ny = 3\n")
    got = _save(R2)
    ok("T24 a change on disk that is not staged is not judged", got == (0, [SAID.format(3, 3)]), got)
    _git(R2, "add", "-A")
    _w(R2, TOOLS + "foo.py", "x = 1\ny = 2\n")
    got = _save(R2)
    ok("T25 one byte changed in the index -> its suite, with the release's file on disk",
       got == (1, [SAID.format(2, 3), ALL[1]]), got)
    with open(os.path.join(R2, TOOLS, "foo.py"), "wb") as fh:
        fh.write(b"x = 1\r\ny = 2\r\n")
    _git(R2, "add", "-A")
    got = _save(R2)
    ok("T26 CRLF on disk, LF staged -> the release's own", got == (0, [SAID.format(3, 3)]), got)
    _w(R2, TOOLS + "new.py", "x = 1\n")
    _w(R2, "01-Projects/note.md", "x\n")
    _git(R2, "add", "-A")
    got = _save(R2)
    ok("T27 a file that the release does not list -> its suite, and the broad set for a note",
       got == (1, [SAID.format(3, 5), "SKIP new-tests (no suite file)", "FAIL broad ran the broad set"]), got)
    got = _save(_vault(None))
    ok("T28 no manifest -> every suite", got == (1, ALL), got)
    broken = {
        "not JSON": "{",
        "a list": "[]",
        "no files": "{}",
        "files is a list": json.dumps({"files": [TOOLS + "foo.py"]}),
        "no sum": json.dumps({"files": {TOOLS + "foo.py": {}}}),
        "not UTF-8": "\udcff",
    }
    for why, text in broken.items():
        got = _save(_vault(text))
        ok(f"T29 a broken manifest ({why}) -> every suite", got == (1, ALL), got)
    bad_line = "def (:\n"
    own = {TOOLS + "foo.py": {"sha256": hashlib.sha256(bad_line.encode()).hexdigest()}}
    got = _save(_vault(json.dumps({"files": own}), foo=bad_line))
    ok("T30 the syntax check stays for the release's own file", got[0] == 1 and got[1][0] == SAID.format(1, 3)
       and got[1][1].startswith(f"COMPILE FAIL {TOOLS}foo.py") and got[1][2:] == [ALL[0], ALL[2]], got)
    _git(R2, "rm", "-q", "--cached", "release_manifest.json")
    got = _save(R2)
    ok("T31 a manifest that is not in the index counts as missing", got[0] == 1 and got[1][0].startswith("FAIL"), got)

    def _updated(**kept: str) -> str:
        """A vault where `foo.py` is as the member left it, all is committed, and `bar.py` comes from the update."""
        root = _vault(bar="x = 0\n", **kept)
        _git(root, "commit", "-q", "-m", "before the update")
        _w(root, TOOLS + "bar.py", "x = 1\n")
        _git(root, "add", "-A")
        return root

    one_of = SAID.format(1, 1)
    MIXED = f"MIXED 1 shipped file(s) not as in the release, or gone: {TOOLS}foo.py"
    WAY_OUT = CS.way_out(True, {"mixed": ["x"]})[0]
    R3 = _updated(foo="x = 9\n")
    got = _save(R3)
    ok("T32 a tool that the update kept -> its suite, beside the release's own",
       got == (1, [one_of, MIXED, ALL[1], WAY_OUT]), got)
    _git(R3, "commit", "-q", "-m", "the update")
    _w(R3, "01-Projects/note.md", "x\n")
    _git(R3, "add", "-A")
    got = _save(R3)
    ok("T33 a later save of a note does not ask for the kept tool", got == (1, ["FAIL broad ran the broad set"]), got)
    _git(R3, "commit", "-q", "-m", "a note")
    text = Path(R3, "release_manifest.json").read_text(encoding="utf-8")
    _w(R3, "release_manifest.json", text + "\n")
    _git(R3, "add", "-A")
    got = _save(R3)
    ok("T34 the manifest alone -> the broad set, as ever", got == (1, ["FAIL broad ran the broad set"]), got)
    R4 = _updated()
    got = _save(R4)
    ok("T35 the rest as in the release -> no suite", got == (0, [one_of]), got)
    _git(R4, "rm", "-q", TOOLS + "foo.py")
    got = _save(R4)
    BACK = "If a suite above failed because a file was deleted in this save, bring it back with: git checkout HEAD -- "
    ok("T36 a shipped tool deleted in the same save -> its suite, and the way back last",
       got == (1, [one_of, MIXED, ALL[1], WAY_OUT, f"{BACK}{TOOLS}foo.py"]), got)
    ok("T109-6 the line on the MIXED files names no HEAD", "HEAD" not in WAY_OUT and WAY_OUT.endswith("zip."), WAY_OUT)
    got = _save(_updated(policy="merge", foo="x = 9\n"))
    ok("T37 a file that an update merges may differ -> no suite", got == (0, [one_of]), got)
    names = [f"{TOOLS}m{i}.py" for i in range(5)]
    got = CS.left_out({"released": {"a"}, "mixed": names}, 1)
    ok("T38 the MIXED line names every file", all(n in got[1] for n in names), got)
    R5 = _updated(foo="x = 9\n")
    _w(R5, TOOLS + "foo-tests.py", "print('fine')\n")
    got = _save(R5)
    ok("T39 a mixed tree whose suites pass -> no way out is named", got == (0, [one_of, MIXED, "PASS foo-tests "]), got)

    # T40-T43 (SHW-T116): what git hands a commit hook does not reach a suite. On 2026-12-25 a suite's `git init`, run
    # by a commit in a linked worktree, wrote core.bare = true into the config that all checkouts share.
    R6 = _repo()
    MADE.append(R6)
    maker = (
        "import subprocess, sys, tempfile\nfrom pathlib import Path\nd = tempfile.mkdtemp(dir=sys.argv[0] + '.d')\n"
        "Path(d, 'planted').write_text('x', encoding='utf-8')\n"
        "for a in (['init', '-q'], ['add', 'planted']):\n    subprocess.run(['git', *a], cwd=d, check=True)\n"
    )
    seer = (
        "import json, os\nfrom pathlib import Path\n"
        "Path(__file__ + '.json').write_text(json.dumps(dict(os.environ)), encoding='utf-8')\n"
    )
    _w(R6, TOOLS + "maker-tests.py", maker)
    _w(R6, TOOLS + "seer-tests.py", seer)
    _git(R6, "add", "-A")
    _git(R6, "commit", "-q", "-m", "two suites")
    TREE = os.path.join(R6, "linked")
    _git(R6, "worktree", "add", "-q", TREE)
    MADE_IN = Path(TREE, TOOLS, "maker-tests.py.d")
    MADE_IN.mkdir()
    HOOK_DIR = Path(R6, ".git", "worktrees", "linked")
    HOOKS = {"GIT_DIR": str(HOOK_DIR), "GIT_INDEX_FILE": str(HOOK_DIR / "index"), "GIT_PREFIX": "",
             "GIT_AUTHOR_NAME": "a member", "OF_THE_CALLER": "kept"}
    os.environ.update(HOOKS)
    try:
        cfg = {**CS.load_config(p), "stem_prefix": TOOLS}
        got = CS.run_plan([TOOLS + "maker.py", TOOLS + "seer.py"], cfg, root=TREE)
        kept = {k: os.environ.get(k) for k in HOOKS}
    finally:
        for k in HOOKS:
            os.environ.pop(k, None)
    bare = subprocess.run(["git", "config", "--file", os.path.join(R6, ".git", "config"), "core.bare"],
                          capture_output=True, text=True, encoding="utf-8", check=False).stdout.strip()
    ok("T40 a suite's git init in a hook leaves the shared config alone", got[0] == 0 and bare == "false", (got, bare))
    index = (HOOK_DIR / "index").read_bytes()
    own = [(d / ".git").is_dir() for d in MADE_IN.iterdir()]
    ok("T41 its git add goes to its own repository", b"planted" not in index and own == [True], own)
    seen = json.loads(Path(TREE, TOOLS, "seer-tests.py.json").read_text(encoding="utf-8"))
    gits = sorted(k for k in seen if k.upper().startswith("GIT_"))
    ok("T42 a suite sees no git variable, and the rest of the caller's",
       not gits and seen.get("GATE_LOG") == "off" and seen.get("OF_THE_CALLER") == "kept", gits)
    ok("T43 the runner keeps the hook's variables", kept == HOOKS, kept)

    # T109: a save that deletes a file of the release runs that file's suites
    SKILL, OWN, NOTE = "AI-Agent/skills/one/SKILL.md", "AI-Agent/skills/mine/SKILL.md", "01-Projects/note.md"
    RULES = ('suites:\n  stem_prefix: "AI-Agent/scripts/"\n  prefixes:\n    - "AI-Agent/skills/|look"\n'
             '  fallback: broad\n')
    LISTED = [SKILL, "AGENTS.md", TOOLS + "foo.py", *(f"AI-Agent/skills/s{i}/SKILL.md" for i in range(5))]

    def _saved(listed: list | None = LISTED, more: tuple = (), look: str = "raise SystemExit('ran')\n") -> str:
        """A vault with everything saved, whose manifest lists `listed`; `look`, the suite of the rule for skills, and
        the broad set fail."""
        root = tempfile.mkdtemp(prefix="cs-del-")
        MADE.append(root)
        _git(root, "init", "-q")
        _git(root, "config", "core.autocrlf", "false")
        tool = (HERE / "consumer_suites.py").read_text(encoding="utf-8")
        texts = {TOOLS + "consumer_suites.py": tool, CS.MAP: RULES,
                 TOOLS + "look-tests.py": look, TOOLS + "broad-tests.py": "raise SystemExit('ran')\n",
                 **dict.fromkeys([*LISTED, OWN, NOTE, *more], "as released\n")}
        if listed is not None:
            digest = {"sha256": hashlib.sha256(b"as released\n").hexdigest(), "policy": "add-only"}
            texts[CS.MANIFEST] = json.dumps({"files": dict.fromkeys(listed, digest)})
        for rel, text in texts.items():
            _w(root, rel, text)
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "all")
        return root

    def _drop(root: str, *rels: str) -> tuple[int, list[str]]:
        _git(root, "rm", "-q", "--", *rels)
        return _save(root)

    def _sh(root: str, lines: list[str]) -> int:
        """Run the command at the end of the last line, as it stands."""
        command = "".join(lines[-1:]).partition("git checkout")
        line = "".join(command[1:]) or "exit 9"
        return subprocess.run(["sh", "-c", line], cwd=root, capture_output=True, check=False).returncode

    LOOK, BROAD = "FAIL look ran", "FAIL broad ran"
    D1 = _saved()
    got = _drop(D1, SKILL)
    ok("T109-1 a file of the release, deleted alone -> its suite, and the way back",
       got == (1, [LOOK, BACK + SKILL]), got)
    ok("T109-1 --staged alone names the suite", _save(D1, "--staged") == (0, ["look"]), _save(D1, "--staged"))
    done = _sh(D1, got[1])
    ok("T109-1 the command brings it back", done == 0 and Path(D1, SKILL).is_file() and _save(D1) == (0, []), done)
    got = _drop(_saved(look="print('fine')\n"), SKILL)
    ok("T109-1 a suite that passes -> no way back is named", got == (0, ["PASS look "]), got)

    D2 = _saved()
    got = _drop(D2, NOTE)
    ok("T109-2 a note, deleted alone -> nothing", got == (0, []), got)
    counted = (
        "import runpy, subprocess, sys\nn = []\nold = subprocess.Popen\n"
        "def new(c, **k):\n    n.append(c)\n    return old(c, **k)\n"
        "subprocess.Popen = new\nsys.argv = sys.argv[1:]\n"
        "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\nexcept SystemExit:\n    pass\nprint(len(n))\n"
    )
    tool = os.path.join(D2, TOOLS, "consumer_suites.py")
    r = subprocess.run([sys.executable, "-c", counted, tool, "--staged", "--run"], capture_output=True, text=True,
       encoding="utf-8", errors="replace", check=False)
    ok("T109-2 it starts two git processes, one more than before", r.stdout == "2\n", (r.stdout, r.stderr))

    got = _drop(_saved(), OWN)
    ok("T109-3 a member's own skill -> nothing", got == (0, []), got)
    D3 = _saved()
    text = Path(D3, CS.MANIFEST).read_text(encoding="utf-8")
    _w(D3, CS.MANIFEST, text.replace(SKILL, "AI-Agent/skills/other/SKILL.md"))
    _git(D3, "add", "-A")
    got = _drop(D3, SKILL)
    ok("T109-3 a file that the new manifest no longer lists -> only the manifest asks", got == (1, [BROAD]), got)

    got = _drop(_saved(None), OWN)
    ok("T109-4 no manifest, a rule matches -> its suite", got == (1, [LOOK, BACK + OWN]), got)
    got = _drop(_saved(None), NOTE, "AGENTS.md")
    ok("T109-4 no manifest, no rule -> nothing", got == (0, []), got)

    D5 = _saved()
    _git(D5, "mv", SKILL, "01-Projects/moved.md")
    got = _save(D5)
    ok("T109-5 a listed file moved away -> the old path's suite, the new path as an added file",
       got == (1, [LOOK, BROAD, BACK + SKILL]), got)
    D5 = _saved()
    _git(D5, "mv", NOTE, "01-Projects/renamed.md")
    got = _save(D5)
    ok("T109-5 a renamed note -> the broad set, as before", got == (1, [BROAD]), got)

    D6 = _saved()
    _w(D6, "AI-Agent/skills/s0/SKILL.md", "changed\n")
    _git(D6, "add", "-A")
    got = _drop(D6, SKILL)
    ok("T109-6 beside a changed file -> each suite once", got == (1, [LOOK, BACK + SKILL]), got)

    D7 = _saved()
    got = _drop(D7, CS.MANIFEST, SKILL)
    ok("T109-7 the manifest goes too -> HEAD's list is read, and the broad set runs",
       got == (1, [LOOK, BROAD, f"{BACK}{SKILL} {CS.MANIFEST}"]), got)
    got = _drop(_saved(), CS.MANIFEST, NOTE)
    ok("T109-7 a note beside the manifest still asks for nothing", got == (1, [BROAD, BACK + CS.MANIFEST]), got)

    five = [f"AI-Agent/skills/s{i}/SKILL.md" for i in range(5)]
    got = _drop(_saved(), *five)
    ok("T109-8 five deleted files -> three in one command, and two more counted",
       got[1][1:] == [BACK.replace(" save, ", " save (2 more deleted, see git status), ") + " ".join(five[:3])], got)

    D12 = _saved()
    _w(D12, SKILL, "my text\n")
    _w(D12, "AI-Agent/skills/s0/SKILL.md", "changed\n")
    _git(D12, "add", "AI-Agent/skills/s0/SKILL.md")
    _git(D12, "rm", "-q", "-f", "--cached", SKILL)
    got = _save(D12)
    ok("T109-12 gone from the index and still on the disk -> no word of it",
       got == (1, [LOOK]) and Path(D12, SKILL).read_text(encoding="utf-8") == "my text\n", got)

    if os.name == "nt":
        print("SKIP T109-13: Windows has no such file names")
    else:
        for odd in ("AI-Agent/skills/it's; touch bad/SKILL.md", "AI-Agent/skills/a\ntouch bad\n/SKILL.md"):
            D13 = _saved(None, (odd,))
            got = _drop(D13, odd)
            if "\n" in odd:
                ok("T109-13 a newline in the name -> one line, counted, no command",
                   len(got[1]) == 2 and "git checkout" not in got[1][-1] and "(1 more deleted" in got[1][-1], got)
                continue
            done = _sh(D13, got[1])
            ok("T109-13 a quote in the name -> the command brings back that file and starts nothing else",
               len(got[1]) == 2 and done == 0 and Path(D13, odd).is_file() and not Path(D13, "bad").exists(), (got,
                  done))

    got = _drop(_saved(), "AGENTS.md")
    ok("T109-14 a listed file without a rule -> the broad set", got == (1, [BROAD, BACK + "AGENTS.md"]), got)

    D15 = _saved(look="print('fine')\n")
    _w(D15, NOTE, "changed\n")
    _git(D15, "add", "-A")
    got = _drop(D15, SKILL)
    ok("T109-15 only the changed file's suite fails -> no way back is named", got == (1, ["PASS look ", BROAD]), got)
    got = _drop(D15, "AGENTS.md")
    ok("T109-15 the line names only the file whose suite failed", got[1][-1:] == [BACK + "AGENTS.md"], got)

    D16 = _saved()
    got = _drop(D16, CS.MAP)
    ok("T109-16 the map is deleted -> BLOCK, 2, and the command", got[0] == 2 and len(got[1]) == 2
       and got[1][0].startswith("BLOCK consumer-suites"), got)
    done = _sh(D16, got[1])
    ok("T109-16 the command brings the map back", done == 0 and Path(D16, CS.MAP).is_file(), done)

    D17 = _saved()
    cmd = ["git", "-C", D17, "hash-object", "-w", "--stdin"]
    blob = subprocess.run(cmd, input=b"elsewhere", capture_output=True, check=True)
    _git(D17, "update-index", "--cacheinfo", f"120000,{blob.stdout.decode().strip()},{SKILL}")
    got = _save(D17)
    ok("T109-17 a file that becomes a link asks as a changed file", got == (1, [LOOK]), got)
    ok("T109-9 the help says which deletions count", "A deleted path asks" in "".join(_save(D17, "--help")[1]))

    # SHW-T120: a save of a member's own notes runs no suite, and every other save runs what it ran before
    PAGE, OPEN, SETS = "03-Resources/Page.md", "Dashboard.md", ".obsidian/"
    ACCENT, LETTER = f"03-Resources/Caf{chr(0xE9)}.md", f"03-Resources/{chr(0x622)}.md"  # each has a second spelling
    POLICIES = {OPEN: "add-only", "AI-Agent/owner.md": "add-only", "README.md": "merge", SETS + "app.json": "merge",
                SETS + "graph.json": "add-only"}  # fmt: skip
    SHIPPED = ["AGENTS.md", PAGE, ACCENT, LETTER, SKILL, TOOLS + "foo.py", *POLICIES]
    MINE = [NOTE, OWN, "my-notes/tool.py", "AI-Agent/config/mine.yaml", SETS + "hotkeys.json"]
    KEYS = ("  note_types: .md, .canvas, .base, .png, .mp3, .pdf\n  system_folders: AI-Agent/, src/\n"
            "  program_files: .obsidian/types.json, .obsidian/graph.json, .obsidian/app.json\n")  # fmt: skip

    def _staged(steps: list[tuple], keys: str = KEYS, manifest: str | None = "") -> str:
        """A member's vault after these steps: ("w", path, text), ("rm", path), ("mv", old, new), ("link", path),
        ("all", path, text), which saves as Obsidian does, or ("index", path): only git gets that name. A disk that
        takes two spellings for one file gives git the old name, or nothing."""
        root = _saved(SHIPPED, tuple(SHIPPED + MINE))
        _w(root, CS.MAP, RULES.replace("  fallback", '    - "03-Resources/Made.md|look"\n  fallback') + keys)
        digest = hashlib.sha256(b"as released\n").hexdigest()
        files = {rel: {"sha256": digest, "policy": POLICIES.get(rel, "replace")} for rel in SHIPPED}
        _w(root, CS.MANIFEST, manifest or json.dumps({"files": files}))
        if manifest is None:
            Path(root, CS.MANIFEST).unlink()
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "a member's vault")
        for what, rel, *more in steps:
            if what == "w":
                _w(root, rel, *more)
                _git(root, "add", "--", rel)
            elif what == "all":
                _w(root, rel, *more)
                _git(root, "add", "-A")
            elif what in ("link", "index"):
                made = subprocess.run(["git", "-C", root, "hash-object", "-w", "--stdin"], input=b"elsewhere",
                                      capture_output=True, check=True).stdout.decode().strip()  # fmt: skip
                mode = "120000" if what == "link" else "100644"
                _git(root, "update-index", "--add", "--cacheinfo", f"{mode},{made},{rel}")
            else:
                Path(root, *more).parent.mkdir(parents=True, exist_ok=True)
                _git(root, what, "--", rel, *more)
        return root

    NEW = ("w", "00-Inbox/tea.md", "x\n")
    QUIET = {
        "a note in the inbox": [NEW],
        "a note in a project": [("w", "01-Projects/Trip/plan.md", "x\n")],
        "a note in an area": [("w", "02-Areas/health.md", "x\n")],
        "a note in a folder of their own": [("w", "my-notes/day.md", "x\n")],
        "a note at the root": [("w", "root-note.md", "x\n")],
        "a changed note": [("w", NOTE, "changed\n")],
        "an Arabic name": [("w", f"my-notes/{chr(0x645)} {chr(0x622)}.md", "x\n")],
        "a picture and a sound": [("w", "my-notes/photo.PNG", "x"), ("w", "my-notes/talk.mp3", "x")],
        "a note moved": [("mv", NOTE, "02-Areas/note.md")],
        "a note deleted beside a new one": [NEW, ("rm", NOTE)],
        "a note beside a changed setting of Obsidian": [NEW, ("w", SETS + "graph.json", "{}\n")],
        "a new setting that the map names": [("w", SETS + "types.json", "{}\n")],
        "a page that no update writes again": [("w", OPEN, "mine\n")],
    }
    LINE = ("NO SUITES: this save holds {} file(s) of yours (notes, attachments or Obsidian's settings) and no file of "
            "the system")  # fmt: skip
    for why, steps in QUIET.items():
        root = _staged(steps)
        many = sum(2 if what == "mv" else 1 for what, *_ in steps)
        got = _save(root)
        ok(f"T120-1 {why} -> no suite, one line", got == (0, [LINE.format(many)]), got)
        ok(f"T120-1 {why} -> --staged names no suite", _save(root, "--staged") == (0, []), _save(root, "--staged"))

    LOUD = {
        "2 a note and a changed script": [NEW, ("w", TOOLS + "foo.py", "x = 1\n")],
        "2 a note and owner.md": [NEW, ("w", "AI-Agent/owner.md", "mine\n")],
        "2 a note and a page that an update replaces": [NEW, ("w", PAGE, "mine\n")],
        "2 a note and a page that an update merges": [NEW, ("w", "README.md", "mine\n")],
        "2 a note and a file of an unnamed type": [NEW, ("w", "my-notes/a.docx", "x")],
        "3 a page of the release": [("w", PAGE, "mine\n")],
        "3 a new file in the config folder": [("w", "AI-Agent/config/new.yaml", "a: 1\n")],
        "3 a new note in AI-Agent": [("w", "AI-Agent/mine.md", "x\n")],
        "3 the same folder in small letters": [("index", "ai-agent/x.md")],
        "3 owner.md": [("w", "AI-Agent/owner.md", "mine\n")],
        "3 a script among the notes": [("w", "my-notes/new.py", "x = 1\n")],
        "3 a yaml file among the notes": [("w", "my-notes/a.yaml", "a: 1\n")],
        "3 a note in a dot folder": [("w", ".claude/commands/x.md", "x\n")],
        "3 a note whose name begins with a dot": [("w", "my-notes/.x.md", "x\n")],
        "3 a listed name in small letters": [("index", "agents.md")],
        "3 a page of the release written under small letters": [("all", "agents.md", "x\n")],
        "3 a listed name with its accent apart": [("index", f"03-Resources/Cafe{chr(0x301)}.md")],
        "3 a listed name with its Arabic mark apart":
            [("index", f"03-Resources/{chr(0x627)}{chr(0x653)}.md")],
        "3 a note that a rule names": [("w", "03-Resources/Made.md", "x\n")],
        "3 a note in the code's folder": [("w", "src/stratum_cli/note.md", "x\n")],
        "4 a file of the release deleted": [NEW, ("rm", PAGE)],
        "4 a file of the release moved among the notes": [NEW, ("mv", PAGE, "my-notes/page.md")],
        "4 a file of the release that became a link": [NEW, ("link", PAGE)],
        "4 a script of their own deleted": [NEW, ("rm", "my-notes/tool.py")],
        "4 a skill of their own deleted": [NEW, ("rm", OWN)],
        "4 a settings file of their own deleted": [NEW, ("rm", "AI-Agent/config/mine.yaml")],
        "4 a script moved to a note's name": [NEW, ("mv", "my-notes/tool.py", "my-notes/tool.md")],
        "4 a skill moved among the notes": [NEW, ("mv", OWN, "my-notes/skill.md")],
        "4 another file of Obsidian's folder": [NEW, ("w", SETS + "hotkeys.json", "{}\n")],
        "4 a plugin's settings": [NEW, ("w", SETS + "plugins/x/data.json", "{}\n")],
        "4 a setting of Obsidian deleted": [NEW, ("rm", SETS + "app.json")],
        "4 an open page deleted": [NEW, ("rm", OPEN)],
    }
    for why, steps in LOUD.items():
        now, before = _save(_staged(steps)), _save(_staged(steps, keys=""))
        ran = now[0] == 1 and any(line.endswith(" ran") for line in now[1])
        ok(f"T120-{why} -> what it ran before", now == before and ran, (now, before))
        if "release" in why and ("deleted" in why or "moved" in why):
            ok(f"T120-{why} -> the way back is named", now[1][-1] == BACK + PAGE, now)
    for why, given in {"no manifest": {"manifest": None}, "a broken manifest": {"manifest": "{"},
                       "a map that names no types": {"keys": "  system_folders: AI-Agent/\n"}}.items():  # fmt: skip
        got = _save(_staged([NEW], **given))
        ok(f"T120-5 {why} -> the broad set, as before", got == (1, [BROAD]), got)
    # a list from another hand: elsewhere, too, a missing policy means «replace»
    bare = json.dumps({"files": {PAGE: {"sha256": "0"}, OPEN: {"sha256": "0", "policy": None}}})
    for page in (PAGE, OPEN):
        got = _save(_staged([NEW, ("w", page, "mine\n")], manifest=bare))
        ok(f"T120-5 a listed {page} without a policy is no note", got == (1, [BROAD]), got)
    root = _staged([NEW])
    for how in ("--plan", "--check"):
        got = _save(root, how, NEW[1])
        ok(f"T120-5 {how} with a note's path answers as before", got[0] == 0 and got[1][0] == "broad", got)
finally:
    for d in MADE:
        rmtree_force(d)

os.remove(p)
print(f"consumer_suites-tests: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
