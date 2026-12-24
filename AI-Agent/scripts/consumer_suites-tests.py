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
_out = io.StringIO()
_orig_staged = CS.staged_paths
CS.staged_paths = lambda root=None: []
try:
    with contextlib.redirect_stdout(_out):
        rc_empty = CS.main(["--staged", "--run"])
finally:
    CS.staged_paths = _orig_staged
ok("T19 nothing staged -> rc 0 and silent (no docstring dump)", rc_empty == 0 and _out.getvalue() == "", _out.getvalue()[:60])
_ran = []
_orig_run = CS.run_plan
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
    ok("T36 a shipped tool deleted in the same save -> its suite", got == (1, [one_of, MIXED, ALL[1], WAY_OUT]), got)
    got = _save(_updated(policy="merge", foo="x = 9\n"))
    ok("T37 a file that an update merges may differ -> no suite", got == (0, [one_of]), got)
    names = [f"{TOOLS}m{i}.py" for i in range(5)]
    got = CS.left_out({"released": {"a"}, "mixed": names}, 1)
    ok("T38 the MIXED line names every file", all(n in got[1] for n in names), got)
    R5 = _updated(foo="x = 9\n")
    _w(R5, TOOLS + "foo-tests.py", "print('fine')\n")
    got = _save(R5)
    ok("T39 a mixed tree whose suites pass -> no way out is named", got == (0, [one_of, MIXED, "PASS foo-tests "]), got)
finally:
    for d in MADE:
        rmtree_force(d)

os.remove(p)
print(f"consumer_suites-tests: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
