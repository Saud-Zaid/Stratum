# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for team_watch.py (S19c, T-4): the lead's check of new commits on origin/main.

Every case builds a bare remote, a lead clone and member clones in a temporary folder. `gh` is a stub on PATH that
returns fixed pull request data and logs every call; the real GitHub API is never called and no issue is opened. The
stub is a shell file that starts the interpreter with its path in quotes, so a space in that path cannot break it, and
a run that expected gh and left no call in the stub's log fails with «the gh stub did not answer».
Every git call runs without GIT_*.
Four cases run at a time, and the lines come out in the order of `CASES` (SHW-T104). Every case has its own team. A case
does not change the environment, the current folder or the output of this process: `child` runs code that needs that.
Usage: team_watch-tests"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

if os.name == "nt":
    # The gh stub is a shell script that Windows cannot run, so the real gh would answer: not applicable there
    # (beta.12 Known issues: team_watch.py is untested on Windows).
    print("TEAM-WATCH-TESTS skipped on Windows: the gh stub needs a POSIX shell", file=sys.stderr)
    sys.exit(77)
import yaml  # noqa: E402

from _vaultlib import rmtree_force, scrub_git_env  # noqa: E402

scrub_git_env()
TOOL = HERE / "team_watch.py"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ROOT = Path(tempfile.mkdtemp(prefix="tw-"))
OWN = threading.local()  # the results of the case that this thread runs
LEAD, MEMBER, OTHER = "leadgh", "member1", "member2"
PLACE = "<place>"  # becomes the number of the lines before this one when the results are joined
SECRET = "ghp_" + "a1B2" * 9  # built at run time so this file holds no credential shape
NOTE = (
    "---\ntags:\n  - ai-agent\ncreated: 2026-10-02\nupdated_by: AI-Agent\nkind: component\n"
    "owner: saud\nlifecycle: production\n---\n# {t}\n"
)
NOTE = "---\ntags:\n  - x\n---\n# {t}\n\nbody\n"
STUB_SH = '#!/bin/sh\nexec "$GH_STUB_PY" "$GH_STUB_DIR/gh.py" "$@"\n'
STUB = """import json, os, sys
args = sys.argv[1:]
log = os.path.join(os.environ["GH_STUB_DIR"], "calls.jsonl")
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args}) + "\\n")
if args[:1] == ["api"]:
    sha = args[1].split("/commits/")[1].split("/")[0]
    p = os.path.join(os.environ["GH_STUB_DIR"], sha + ".json")
    print(open(p, encoding="utf-8").read() if os.path.exists(p) else "[]")
elif args[:2] == ["issue", "create"]:
    print("https://example.invalid/issues/1")
else:
    sys.exit(3)
"""


def ok(name: str, cond: object, got: object = "") -> None:
    OWN.results.append((name, bool(cond), got))


def run(cmd: list, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env or ENV, check=False
    )


def git(root: Path, *a: str) -> str:
    r = run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *a])
    if r.returncode:
        raise RuntimeError(f"git {a}: {r.stderr}")
    return r.stdout.strip()


def owner_md(mode: str = "yes") -> str:
    return (
        "---\ntags:\n  - ai-agent\ncreated: 2026-12-16\n---\n# Owner\n\nThe settings.\n\n"
        "- file language (for notes you read): English\n"
        f"- team mode (a team shares this vault, yes or no): {mode}\n"
        f"- team lead (the lead's GitHub user, or none): {LEAD}\n"
    )


def local_md(user: str) -> str:
    return (
        "---\ntags:\n  - ai-agent\ncreated: 2026-12-16\n---\n# Owner (local)\n\nMine.\n\n"
        f"- github user (your GitHub user name): {user}\n"
    )


class Team:
    """A bare remote with main, the lead's clone and two member clones; gh is a stub on PATH."""

    def __init__(self, mode: str = "yes") -> None:
        self.mode = mode
        self.dir = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.remote = self.dir / "remote.git"
        git(self.dir, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.lead = self.clone("lead", LEAD, seed=True)
        self.m1 = self.clone("m1", MEMBER)
        self.m2 = self.clone("m2", OTHER)
        self.stub = self.dir / "stub"
        self.stub.mkdir()
        gh = self.stub / "gh"
        gh.write_text(STUB_SH, encoding="utf-8")
        gh.chmod(0o755)
        (self.stub / "gh.py").write_text(STUB, encoding="utf-8")
        self.python = sys.executable  # the stub's interpreter
        self.tool = TOOL
        self.bin_nogh = self.dir / "bin-nogh"
        self.bin_nogh.mkdir()
        (self.bin_nogh / "git").symlink_to(shutil.which("git") or "git")
        self.seed_sha = git(self.lead, "rev-parse", "HEAD")
        self.set_state(self.seed_sha)

    def clone(self, name: str, user: str, seed: bool = False) -> Path:
        path = self.dir / name
        if seed:
            git(self.dir, "init", "-q", "-b", "main", str(path))
            git(path, "remote", "add", "origin", str(self.remote))
            (path / "AI-Agent/state").mkdir(parents=True)
            (path / "AI-Agent/owner.md").write_text(owner_md(self.mode), encoding="utf-8")
            (path / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
            (path / "notes").mkdir()
            (path / "notes/seed.md").write_text(NOTE.format(t="seed"), encoding="utf-8")
            (path / ".gitignore").write_text(
                "AI-Agent/owner.local.md\nAI-Agent/state/team-watch.json\n", encoding="utf-8"
            )
            git(path, "add", "-A")
            git(path, "commit", "-q", "-m", "seed")
            git(path, "push", "-q", "origin", "main")
        else:
            git(self.dir, "clone", "-q", str(self.remote), str(path))
        (path / "AI-Agent").mkdir(exist_ok=True)
        (path / "AI-Agent/owner.local.md").write_text(local_md(user), encoding="utf-8")
        return path

    def with_faults(self, value: str) -> Path:
        """The folder of a copy of the tool whose profile says `faults_in_notes: value`; `watch` runs that copy."""
        root = self.dir / "tool"
        skip = shutil.ignore_patterns("*-tests.py", "__pycache__", "release-patches")  # a release has no patches
        for rel in ("scripts", "schema", "config"):
            shutil.copytree(HERE.parent / rel, root / "AI-Agent" / rel, ignore=skip)
        shutil.copy2(HERE.parent / "gate_baseline.json", root / "AI-Agent")
        profile = root / "AI-Agent/config/release_profile.yaml"
        data = yaml.safe_load(profile.read_text(encoding="utf-8"))   # a member's edited profile may lack the line
        data["markdown"] = (data.get("markdown") or {}) | {"faults_in_notes": value}
        profile.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        self.tool = root / "AI-Agent/scripts/team_watch.py"
        return root

    def env(self, gh: bool = True) -> dict:
        env = dict(ENV, GH_STUB_DIR=str(self.stub), GH_STUB_PY=self.python, PYTHONUTF8="1")
        env["PATH"] = f"{self.stub}{os.pathsep}{os.environ['PATH']}" if gh else str(self.bin_nogh)
        return env

    def commit(self, who: Path, files: dict[str, str], msg: str = "change") -> str:
        git(who, "pull", "-q", "--rebase", "origin", "main")
        for rel, text in files.items():
            f = who / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        git(who, "add", "-A", "-f", "--", *files)
        git(who, "commit", "-q", "-m", msg)
        git(who, "push", "-q", "origin", "HEAD:main")
        return git(who, "rev-parse", "HEAD")

    def pr(self, sha: str, login: str) -> None:
        (self.stub / f"{sha}.json").write_text(
            json.dumps([{"number": 7, "user": {"login": login}, "merge_commit_sha": sha}]), encoding="utf-8"
        )

    def set_state(self, sha: str) -> None:
        (self.lead / "AI-Agent/state").mkdir(parents=True, exist_ok=True)
        (self.lead / "AI-Agent/state/team-watch.json").write_text(json.dumps({"last": sha}), encoding="utf-8")

    def state(self) -> str:
        p = self.lead / "AI-Agent/state/team-watch.json"
        return json.loads(p.read_text(encoding="utf-8")).get("last", "") if p.is_file() else ""

    def calls(self) -> list[list[str]]:
        p = self.stub / "calls.jsonl"
        return [json.loads(x)["args"] for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []

    def watch(self, *args: str, who: Path | None = None, gh: bool = True) -> subprocess.CompletedProcess:
        before = len(self.calls())
        r = run([sys.executable, str(self.tool), "--vault", str(who or self.lead), *args], env=self.env(gh))
        if gh and "new commit(s)" in r.stdout:
            self.answered(before)
        return r

    def answered(self, before: int = 0) -> None:
        """A case that expects gh fails here when the stub was not the gh that answered."""
        ok(f"G-gh-{self.dir.name}-{PLACE}", len(self.calls()) > before, "the gh stub did not answer")


def child(code: str, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Python code in a process of its own that can import the scripts, for what cannot be done beside other cases."""
    return run([sys.executable, "-c", f"import json, sys\nsys.path.insert(0, {str(HERE)!r})\n{code}", *args], env=env)


def lines_with(r: subprocess.CompletedProcess, *needles: str) -> list[str]:
    return [x for x in (r.stdout + r.stderr).splitlines() if all(n in x for n in needles)]


def test_help() -> None:
    r = run([sys.executable, str(TOOL), "--help"])
    ok("W0-help", r.returncode == 0 and "--issue" in r.stdout, r.stdout[:200])


def test_clean_and_state() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok("W1-clean-commit-exit-0", r.returncode == 0, (r.returncode, r.stdout, r.stderr))
    ok("W1b-clean-says-so", "clean" in r.stdout, r.stdout)
    ok("W2-state-advances-to-the-head", t.state() == c1, t.state())
    first = len(t.calls())
    c2 = t.commit(t.m2, {"notes/n2.md": NOTE.format(t="n2")})
    t.pr(c2, OTHER)
    r = t.watch()
    asked = [a for a in t.calls()[first:] if a[:1] == ["api"]]
    ok("W2c-second-run-exit-0-and-state-moves", r.returncode == 0 and t.state() == c2, (r.returncode, t.state()))
    ok(
        "W2d-second-run-asks-only-about-the-newer-commit",
        len(asked) == 1 and c2 in asked[0][1] and c1 not in asked[0][1],
        asked,
    )
    before = len(t.calls())
    r = t.watch()
    ok(
        "W2e-nothing-new-exit-0-and-no-gh-call",
        r.returncode == 0 and len(t.calls()) == before,
        (r.returncode, r.stdout),
    )


def test_first_run() -> None:
    t = Team()
    (t.lead / "AI-Agent/state/team-watch.json").unlink()
    t.pr(t.seed_sha, LEAD)
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok("W3-first-run-says-so-and-checks-the-last-20", "first run" in r.stdout and "20" in r.stdout, r.stdout)
    ok("W3b-first-run-clean-exit-0-state-written", r.returncode == 0 and t.state() == c1, (r.returncode, r.stdout))


def test_rule_files() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# rules changed\n"})
    t.pr(c1, MEMBER)
    r = t.watch()
    hit = lines_with(r, c1[:7], MEMBER, "AGENTS.md")
    ok("W4-rule-file-by-a-non-lead-is-a-finding", r.returncode == 2 and len(hit) == 1, (r.returncode, r.stdout))
    ok("W4b-state-advances-even-with-a-finding", t.state() == c1, t.state())


def test_rule_files_by_the_lead() -> None:
    t = Team()
    c1 = t.commit(t.lead, {"AGENTS.md": "# rules, lead edit\n", ".github/workflows/x.yml": "name: x\n"})
    t.pr(c1, LEAD)
    r = t.watch()
    ok("W5-rule-file-by-the-lead-is-clean", r.returncode == 0, (r.returncode, r.stdout))


def test_rule_files_of_github() -> None:
    t = Team()
    c1 = t.commit(t.m1, {".github/workflows/x.yml": "name: x\n"})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok(
        "W5b-github-folder-is-a-rule-file",
        r.returncode == 2 and lines_with(r, c1[:7], ".github/workflows/x.yml"),
        r.stdout,
    )


def test_no_pr() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    r = t.watch()
    hit = lines_with(r, c1[:7], "without a pull request")
    ok("W6-direct-push-is-finding-3", r.returncode == 2 and len(hit) == 1, (r.returncode, r.stdout))


def test_no_pr_rule_file() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# sneaky\n"})
    r = t.watch()
    ok(
        "W6b-direct-rule-file-push-has-author-unknown",
        r.returncode == 2
        and lines_with(r, c1[:7], "unknown", "AGENTS.md")
        and lines_with(r, c1[:7], "without a pull request"),
        r.stdout,
    )


def test_secret() -> None:
    t = Team()
    c1 = t.commit(
        t.m1, {"notes/leak.md": NOTE.format(t="leak") + f"\nkey {SECRET}\n", "tool.py": f"TOKEN = '{SECRET}'\n"}
    )
    t.pr(c1, MEMBER)
    r = t.watch()
    hit = lines_with(r, c1[:7], MEMBER, "rotate")
    ok("W7-planted-secret-is-a-finding", r.returncode == 2 and len(hit) >= 1, (r.returncode, r.stdout))
    ok(
        "W7b-the-secret-value-is-never-printed",
        SECRET not in r.stdout + r.stderr and "a1B2a1B2" not in r.stdout + r.stderr,
    )
    ok("W7c-a-script-file-is-scanned-too", lines_with(r, "tool.py"), r.stdout)


def test_audit_error() -> None:
    t = Team()
    bad = "---\ntags: [unclosed\n---\n# Bad\n"
    c1 = t.commit(t.m1, {"00-Inbox/bad.md": bad})  # a folder where a release refuses it too (SHW-T52)
    t.pr(c1, MEMBER)
    r = t.watch()
    ok(
        "W8-an-audit-error-in-a-changed-note-is-a-finding",
        r.returncode == 2 and lines_with(r, c1[:7], "00-Inbox/bad.md", "audit"),
        r.stdout,
    )


def test_audit_warnings() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    t.pr(c1, MEMBER)
    ok("W8b-warnings-and-the-schema-notes-copied-for-the-audit-are-not-findings", t.watch().returncode == 0)


def test_release_notes() -> None:
    """SHW-T52: in a release the watch tells a member's old note from a file of the release, by the manifest."""
    t = Team()
    guide, old = "03-Resources/Second-Brain-User-Guide.md", "my-notes/old.md"
    root = t.with_faults("warn")
    (root / "release_manifest.json").write_text(json.dumps({"files": {guide: "x"}}), encoding="utf-8")
    twice = "# T\n\n## same\n\nx\n\n## same\n\ny\n"
    c1 = t.commit(t.m1, {guide: twice, old: twice})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok("W8c-a-fault-in-the-user-guide-is-a-finding", lines_with(r, c1[:7], guide, "R1-dup"), r.stdout + r.stderr)
    ok("W8d-the-same-fault-in-an-old-note-is-not", r.returncode == 2 and not lines_with(r, old), r.stdout)


def test_no_gh() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")}, "Merge pull request #3 from m/x")
    c2 = t.commit(t.m1, {"AGENTS.md": "# x\n"}, "direct")
    c3 = t.commit(t.m1, {"notes/n3.md": NOTE.format(t="n3")}, "direct two")
    r = t.watch(gh=False)
    ok("W9-no-gh-still-runs-git-only-checks", r.returncode == 2, (r.returncode, r.stdout, r.stderr))
    ok("W9b-no-gh-says-why", "gh is not installed" in r.stdout, r.stdout)
    ok("W9c-no-gh-identity-is-unknown", lines_with(r, c2[:7], "unknown (gh unavailable)", "AGENTS.md"), r.stdout)
    ok("W9d-no-gh-direct-commit-is-finding-3", lines_with(r, c3[:7], "without a pull request"), r.stdout)
    ok("W9e-no-gh-a-pr-looking-commit-is-not", not lines_with(r, c1[:7], "without a pull request"), r.stdout)
    note = [x for x in (r.stdout + r.stderr).splitlines() if x.startswith("team_watch: gh")]
    ok("W9f-the-gh-note-is-printed-once", len(note) == 1, note)


def test_no_gh_clean() -> None:
    t = Team()
    t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")}, "Merge pull request #3 from m/x")
    r = t.watch(gh=False)
    ok("W9g-no-gh-clean-exit-0", r.returncode == 0, (r.returncode, r.stdout))


def test_not_lead_and_solo() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    r = t.watch(who=t.m1)
    ok(
        "W10-not-the-lead-exit-0-with-an-info-line",
        r.returncode == 0 and "not the team lead" in r.stdout,
        (r.returncode, r.stdout),
    )
    ok(
        "W10b-not-the-lead-touches-nothing",
        not t.calls() and not (t.m1 / "AI-Agent/state/team-watch.json").exists(),
        t.calls(),
    )
    (t.lead / "AI-Agent/owner.md").write_text(owner_md("no"), encoding="utf-8")
    r = t.watch()
    ok(
        "W11-solo-mode-exit-0-with-an-info-line",
        r.returncode == 0 and "team mode is off" in r.stdout,
        (r.returncode, r.stdout),
    )
    ok("W11b-solo-state-untouched", t.state() == t.seed_sha and not t.calls(), t.state())
    _ = c1


def test_issue() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    t.pr(c1, MEMBER)
    c2 = t.commit(t.m2, {"notes/n2.md": NOTE.format(t="n2")})
    r = t.watch()
    ok(
        "W12-without-the-flag-no-issue-is-opened",
        r.returncode == 2 and not [a for a in t.calls() if a[:1] == ["issue"]],
        t.calls(),
    )
    r = t.watch("--issue")
    issues = [a for a in t.calls() if a[:2] == ["issue", "create"]]
    body = " ".join(issues[0]) if issues else ""
    ok("W12b-issue-flag-calls-gh-issue-create-once", len(issues) == 1, issues)
    ok("W12c-the-issue-holds-every-finding", c1[:7] in body and c2[:7] in body, body)
    ok("W12d-issue-run-exit-2-and-state-moves", r.returncode == 2 and t.state() == c2, (r.returncode, t.state()))
    ok("W12e-issue-url-is-printed", "example.invalid/issues/1" in r.stdout, r.stdout)
    ok(
        "W12f-a-clean-run-with-the-flag-opens-nothing",
        t.watch("--issue").returncode == 0 and len([a for a in t.calls() if a[:2] == ["issue", "create"]]) == 1,
    )


def test_issue_later() -> None:
    # a finding survives until an issue holds it: run 1 finds, run 2 has nothing new, run 3 with --issue still files it
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    t.pr(c1, MEMBER)
    r1 = t.watch()
    n1 = len(t.calls())
    r2 = t.watch()
    ok("W13-run-2-sees-no-new-commit-and-asks-gh-nothing", len(t.calls()) == n1, t.calls()[n1:])
    ok(
        "W13b-run-2-still-reports-the-pending-finding",
        r2.returncode == 2 and lines_with(r2, c1[:7], MEMBER, "AGENTS.md"),
        (r1.returncode, r2.stdout),
    )
    r3 = t.watch("--issue")
    issues = [a for a in t.calls() if a[:2] == ["issue", "create"]]
    ok("W13c-run-3-files-the-finding-of-run-1", len(issues) == 1 and c1[:7] in " ".join(issues[0]), issues)
    ok("W13d-the-issue-clears-the-pending-finding", t.watch().returncode == 0 and r3.returncode == 2)


def test_state_py() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    t.pr(c1, MEMBER)
    code = "import state\nfrom pathlib import Path\nprint(json.dumps(state.team_watch_lines(Path(sys.argv[1]))))"
    r = child(code, str(t.lead), env=t.env())
    lines = json.loads(r.stdout) if r.returncode == 0 else []  # after a crash no word of the traceback counts
    said = any(c1[:7] in x and "AGENTS.md" in x for x in lines)
    ok("S1-state-shows-the-summary-for-the-lead", said, lines or r.stderr)
    t.answered()
    ok("S1b-it-has-its-own-heading", lines and lines[0].startswith("## team watch"), lines[:1])


def test_state_py_without_gh() -> None:
    import state as S  # noqa: PLC0415

    t = Team()
    ok("S2-a-member-sees-nothing", S.team_watch_lines(t.m1) == [], S.team_watch_lines(t.m1))
    bad = t.dir / "boom.py"
    bad.write_text("raise SystemExit(1 / 0)\n", encoding="utf-8")
    lines = S.team_watch_lines(t.lead, script=bad)
    ok("S3-a-crash-prints-one-warning-and-no-exception", len(lines) == 2 and lines[1].startswith("WARN"), lines)
    slow = t.dir / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    lines = S.team_watch_lines(t.lead, script=slow, timeout=1)
    ok("S4-a-timeout-prints-one-warning", len(lines) == 2 and "WARN" in lines[1], lines)


def test_interpreter_with_a_space() -> None:
    t = Team()
    spaced = t.dir / "with space"
    spaced.mkdir()
    py = spaced / "python3"
    py.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8")
    py.chmod(0o755)
    t.python = str(py)
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok(
        "W14-a-space-in-the-interpreter-path-leaves-the-stub-working",
        lines_with(r, c1[:7], MEMBER, "AGENTS.md") and any(c1 in " ".join(a) for a in t.calls()),
        (r.stdout, r.stderr, t.calls()),
    )


def no_main(t: Team, url: str = "") -> Path:
    """A lead's clone whose origin has no main: an empty bare repository, or `url`."""
    path = t.dir / "founder"
    git(t.dir, "init", "-q", "-b", "main", str(path))
    empty = t.dir / "empty.git"
    git(t.dir, "init", "-q", "--bare", "-b", "main", str(empty))
    git(path, "remote", "add", "origin", url or str(empty))
    (path / "AI-Agent").mkdir()
    (path / "AI-Agent/owner.md").write_text(owner_md(), encoding="utf-8")
    (path / "AI-Agent/owner.local.md").write_text(local_md(LEAD), encoding="utf-8")
    git(path, "add", "AI-Agent/owner.md")
    git(path, "commit", "-q", "-m", "seed")
    return path


def refused(r: subprocess.CompletedProcess) -> bool:
    """Exit 1 by the tool's own word. A crash gives exit 1 too, and its last line can hold the same words."""
    return r.returncode == 1 and "Traceback" not in r.stderr


def last_err(r: subprocess.CompletedProcess) -> str:
    return (r.stderr.strip().splitlines() or [""])[-1]


def test_no_main() -> None:
    import state as S  # noqa: PLC0415

    t = Team()
    founder = no_main(t)
    r = t.watch(who=founder)
    line = last_err(r)
    needles = ("no main on origin", "the lead runs this once, not the agent", "git push origin HEAD:main")
    ok(
        "M1-no-main-on-origin-exit-1-and-one-clear-line",
        refused(r) and len(line) <= 200 and all(n in line for n in needles),
        (r.returncode, len(line), r.stderr),
    )
    lines = S.team_watch_lines(founder)
    ok("M1b-state-py-shows-the-whole-line", any(all(n in x for n in needles) for x in lines), lines)


def test_origin_unreachable() -> None:
    t = Team()
    gone = no_main(t, str(t.dir / "nowhere.git"))
    r = t.watch(who=gone)
    line = last_err(r)
    said = "origin cannot be reached" in line and "no main on origin" not in line
    ok(
        "M2-unreachable-and-no-copy-says-origin-cannot-be-reached",
        refused(r) and said and len(line) <= 200,
        (r.returncode, r.stderr),
    )


def test_origin_silent() -> None:
    import team_watch as W  # noqa: PLC0415

    t = Team()
    gone = no_main(t)
    slow = t.dir / "slow-ssh"
    slow.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    slow.chmod(0o755)
    git(gone, "remote", "set-url", "origin", "ssh://example.invalid/p.git")
    git(gone, "config", "core.sshCommand", str(slow))
    start = time.monotonic()
    r = child("import team_watch as W\nsys.exit(W.main(['--vault', sys.argv[1]], limits=(1, 1)))", str(gone))
    took = time.monotonic() - start
    ok(
        "M3-a-remote-that-does-not-answer-ends-inside-the-limit",
        refused(r) and took < 10 and "origin cannot be reached" in last_err(r),
        (r.returncode, took, r.stderr),
    )
    ok("M3b-the-default-limits-stay-under-60-seconds", sum(W.LIMITS) < 60, W.LIMITS)


NO_PR = "without a pull request"
RULE = "rule file changed"
FOUNDING = "before team mode was first on"


def area_note(area: str, team: str = "") -> str:
    head = f'---\ntags:\n  - x\ncreated: 2026-12-23\narea: "{area}"\n'
    return head + (f'team:\n  - "{team}"\n' if team else "") + "---\n# n\n\nbody\n"


def direct(t: Team, files: dict[str, str], msg: str = "direct") -> str:
    """A commit a member pushes straight to main."""
    return t.commit(t.m1, files, msg)


def no_state(t: Team) -> None:
    (t.lead / "AI-Agent/state/team-watch.json").unlink()


def saved(t: Team) -> dict:
    return json.loads((t.lead / "AI-Agent/state/team-watch.json").read_text(encoding="utf-8"))


def test_pattern_file() -> None:
    shapes = (HERE.parent / "schema/secret-shapes.json").read_text(encoding="utf-8")
    t = Team()
    c1 = t.commit(t.lead, {"AI-Agent/schema/secret-shapes.json": shapes})
    t.pr(c1, LEAD)
    r = t.watch()
    ok("N1-the-pattern-file-of-the-release-is-no-finding", r.returncode == 0, (r.returncode, r.stdout))
    c2 = t.commit(t.m1, {"data.json": '{"token": "' + SECRET + '"}\n'})
    t.pr(c2, MEMBER)
    r = t.watch()
    ok(
        "N1b-a-credential-in-another-file-that-is-no-note-is-still-one",
        r.returncode == 2 and lines_with(r, c2[:7], "data.json", "rotate the key at once"),
        r.stdout,
    )


def test_links_to_other_notes() -> None:
    long = "A note with a very long name that the audit row cannot hold in sixty characters"
    t = Team()
    t.with_faults("error")  # a release only warns of a teammate's link (SHW-T52)
    person = "---\ntags:\n  - x\ncreated: 2026-12-23\n---\n# Sam\n"
    targets = {"01-Projects/p/Ops.md": area_note("[[Ops]]"), f"01-Projects/p/{long}.md": area_note("[[Ops]]")}
    c0 = t.commit(t.m1, {**targets, "02-Areas/People/Sam.md": person})
    t.pr(c0, MEMBER)
    t.watch()
    c1 = t.commit(t.m1, {"01-Projects/p/a.md": area_note("[[Ops]]", "[[Sam]]")})
    c2 = t.commit(t.m1, {"01-Projects/p/b.md": area_note(f"[[{long}]]")})
    t.pr(c1, MEMBER)
    t.pr(c2, MEMBER)
    r = t.watch()
    ok("N2-links-to-notes-the-repository-holds-are-no-finding", r.returncode == 0, (r.returncode, r.stdout))
    c3 = t.commit(t.m1, {"01-Projects/p/c.md": area_note("[[Missing]]", "[[Nobody]]")})
    c4 = t.commit(t.m1, {"01-Projects/p/d.md": area_note(f"[[{long} but missing]]")})
    c5 = t.commit(t.m1, {"01-Projects/p/e.md": "---\ntags: [unclosed\n---\n# e\n"})
    for sha in (c3, c4, c5):
        t.pr(sha, MEMBER)
    r = t.watch()
    ok("N2b-a-link-to-a-missing-area-is-still-a-finding", lines_with(r, c3[:7], "FM-area-target"), r.stdout)
    ok("N2c-a-link-to-a-missing-teammate-is-still-a-finding", lines_with(r, c3[:7], "FM-team-missing"), r.stdout)
    ok("N2d-a-cut-row-with-a-missing-note-is-still-a-finding", lines_with(r, c4[:7], "FM-area-target"), r.stdout)
    ok("N2e-a-broken-header-is-still-FM-yaml", lines_with(r, c5[:7], "FM-yaml"), r.stdout)
    c6 = t.commit(t.m1, {"notes/Sam2.md": NOTE.format(t="x")})
    t.pr(c6, MEMBER)
    t.watch("--issue")
    c7 = t.commit(t.m1, {"notes/Sam2.md": NOTE.format(t="y"), "01-Projects/p/f.md": area_note("[[Ops]]", "[[Sam2]]")})
    t.pr(c7, MEMBER)
    r = t.watch()
    outside = lines_with(r, c7[:7], "FM-team-location")
    ok("N2f-a-teammate-note-outside-the-people-folder-is-still-a-finding", outside, r.stdout)


def test_founding_commits(gh: bool) -> None:
    t = Team("no")
    no_state(t)
    on = direct(t, {"AI-Agent/owner.md": owner_md()}, "team mode on")
    git(t.lead, "pull", "-q", "origin", "main")  # the lead's own owner.md says yes
    late = direct(t, {"notes/n1.md": NOTE.format(t="n1")})
    r = t.watch(gh=gh)
    early = [x for s in (t.seed_sha, on) for n in (NO_PR, RULE) for x in lines_with(r, s[:7], n)]
    ok(f"F1-founding-commits-have-no-pr-or-rule-line-gh-{gh}", not early, r.stdout)
    ok(f"F1b-the-direct-commit-after-them-is-reported-gh-{gh}", lines_with(r, late[:7], NO_PR), r.stdout)
    ok(f"F1c-one-line-counts-them-gh-{gh}", len(lines_with(r, FOUNDING)) == 1 and "2" in lines_with(r, FOUNDING)[0],
       r.stdout)


def test_founding_edges() -> None:
    t = Team()
    no_state(t)
    late = direct(t, {"notes/n1.md": NOTE.format(t="n1")})
    r = t.watch()
    ok("F2-a-root-that-says-yes-is-founding", not lines_with(r, t.seed_sha[:7], NO_PR), r.stdout)
    ok("F2b-the-next-direct-commit-is-reported", lines_with(r, late[:7], NO_PR), r.stdout)


def test_founding_never_on() -> None:
    t = Team("no")
    no_state(t)
    git(t.m1, "switch", "-q", "-c", "enable")
    (t.m1 / "AI-Agent/owner.md").write_text(owner_md(), encoding="utf-8")
    git(t.m1, "commit", "-q", "-am", "enable, waiting in a pull request")
    git(t.m1, "push", "-q", "origin", "enable")
    git(t.m1, "switch", "-q", "main")
    direct(t, {"AGENTS.md": "# x\n"})
    (t.lead / "AI-Agent/owner.md").write_text(owner_md(), encoding="utf-8")
    r = t.watch()
    ok(
        "F3-no-commit-of-main-says-yes-so-all-are-founding",
        r.returncode == 0 and not lines_with(r, NO_PR) and not lines_with(r, RULE),
        r.stdout,
    )


def test_founding_long_ago() -> None:
    t = Team()
    no_state(t)
    git(t.m1, "pull", "-q", "origin", "main")
    for i in range(21):
        git(t.m1, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    git(t.m1, "push", "-q", "origin", "HEAD:main")
    head = git(t.m1, "rev-parse", "HEAD")
    r = t.watch()
    ok("F4-the-yes-older-than-the-last-20-still-counts", lines_with(r, head[:7], NO_PR), r.stdout[-600:])


def test_saved_state_has_no_founding() -> None:
    t = Team()
    off = direct(t, {"AI-Agent/owner.md": owner_md("no")}, "team mode off")
    after = direct(t, {"AGENTS.md": "# x\n"})
    r = t.watch()
    ok("F5-turning-team-mode-off-is-reported", lines_with(r, off[:7], NO_PR), r.stdout)
    ok("F5b-and-the-direct-commit-after-it", lines_with(r, after[:7], NO_PR), r.stdout)


def test_replaced_main() -> None:
    t = Team()
    git(t.m1, "switch", "-q", "--orphan", "new-root")
    (t.m1 / "AI-Agent").mkdir(exist_ok=True)
    (t.m1 / "AI-Agent/owner.md").write_text(owner_md(), encoding="utf-8")
    git(t.m1, "add", "AI-Agent/owner.md")
    git(t.m1, "commit", "-q", "-m", "a new root")
    git(t.m1, "push", "-q", "origin", "new-root")
    root = git(t.m1, "rev-parse", "HEAD")
    git(t.remote, "update-ref", "refs/heads/main", root)  # main is replaced on the server
    r = t.watch()
    ok("F6-a-replaced-main-reports-its-new-root", lines_with(r, root[:7], NO_PR), (r.stdout, r.stderr))


def old_state(t: Team, pending: list[str]) -> None:
    """The state file as beta.12 writes it: no rules version."""
    head = git(t.lead, "ls-remote", "origin", "refs/heads/main").split()[0]
    (t.lead / "AI-Agent/state/team-watch.json").write_text(
        json.dumps({"last": head, "pending": pending, "checked": "2026-12-19T10:00:00+03:00"}), encoding="utf-8"
    )


def test_saved_findings_are_judged_again() -> None:
    t = Team()
    shapes = (HERE.parent / "schema/secret-shapes.json").read_text(encoding="utf-8")
    ops = direct(t, {"01-Projects/p/Ops.md": area_note("[[Ops]]")})
    link = direct(t, {"01-Projects/p/a.md": area_note("[[Ops]]")})
    pat = direct(t, {"AI-Agent/schema/secret-shapes.json": shapes})
    real = direct(t, {"notes/n1.md": NOTE.format(t="n1")})
    for sha in (ops, link, pat):
        t.pr(sha, MEMBER)
    true_line = f"{real[:7]} by unknown: reached main without a pull request (direct)"
    false = [
        f"{t.seed_sha[:7]} by unknown: reached main without a pull request (seed)",
        f"{link[:7]} by {MEMBER}: audit error FM-area-target in 01-Projects/p/a.md:1",
        f"{pat[:7]} by {MEMBER}: audit error SECRET-leak-x in AI-Agent/schema/secret-shapes.json:3; rotate the key",
    ]
    old_state(t, [*false, true_line])
    r = t.watch()
    shown = [x[2:] for x in r.stdout.splitlines() if x.startswith("- ")]
    ok("U1-only-the-true-finding-stays", shown == [true_line] and r.returncode == 2, (shown, r.stdout, r.stderr))
    kept = saved(t)
    ok("U1b-the-state-has-the-rules-version", kept.get("rules") == 2 and kept["pending"] == [true_line], kept)


def test_saved_lines_without_a_commit() -> None:
    t = Team()
    plain = "something the lead wrote down"
    lost = "0123456 by unknown: reached main without a pull request (gone)"
    old_state(t, [plain, lost])
    r = t.watch()
    ok("U2-a-line-with-no-commit-is-kept", lines_with(r, plain), r.stdout)
    ok("U3-a-line-whose-commit-is-not-here-is-kept", lines_with(r, lost) and r.returncode == 2, (r.stdout, r.stderr))
    ok("U3b-and-the-state-is-saved", saved(t).get("rules") == 2 and saved(t)["pending"] == [plain, lost], saved(t))


def test_saved_finding_without_gh() -> None:
    t = Team()
    git(t.m1, "switch", "-q", "-c", "side")
    git(t.m1, "commit", "-q", "--allow-empty", "-m", "side")
    git(t.m1, "switch", "-q", "main")
    git(t.m1, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    git(t.m1, "push", "-q", "origin", "HEAD:main")
    merge = git(t.m1, "rev-parse", "HEAD")
    git(t.lead, "fetch", "-q", "origin")
    line = f"{merge[:7]} by unknown: reached main without a pull request (merge side)"
    old_state(t, [line])
    r = t.watch(gh=False)
    ok("U4-without-gh-the-saved-finding-stays", lines_with(r, line) and r.returncode == 2, (r.stdout, r.stderr))
    ok("U4b-and-the-old-rules-version-stays", saved(t).get("rules", 1) == 1, saved(t))
    before = len(t.calls())
    r = t.watch()
    t.answered(before)
    ok("U4c-the-next-run-with-gh-judges-it", lines_with(r, line) and saved(t).get("rules") == 2, (r.stdout, saved(t)))


CASES: list[tuple[str, Callable, tuple]] = [
    ("test_help", test_help, ()),
    ("test_clean_and_state", test_clean_and_state, ()),
    ("test_first_run", test_first_run, ()),
    ("test_rule_files", test_rule_files, ()),
    ("test_rule_files_by_the_lead", test_rule_files_by_the_lead, ()),
    ("test_rule_files_of_github", test_rule_files_of_github, ()),
    ("test_no_pr", test_no_pr, ()),
    ("test_no_pr_rule_file", test_no_pr_rule_file, ()),
    ("test_secret", test_secret, ()),
    ("test_audit_error", test_audit_error, ()),
    ("test_audit_warnings", test_audit_warnings, ()),
    ("test_release_notes", test_release_notes, ()),
    ("test_no_gh", test_no_gh, ()),
    ("test_no_gh_clean", test_no_gh_clean, ()),
    ("test_not_lead_and_solo", test_not_lead_and_solo, ()),
    ("test_issue", test_issue, ()),
    ("test_issue_later", test_issue_later, ()),
    ("test_state_py", test_state_py, ()),
    ("test_state_py_without_gh", test_state_py_without_gh, ()),
    ("test_interpreter_with_a_space", test_interpreter_with_a_space, ()),
    ("test_no_main", test_no_main, ()),
    ("test_origin_unreachable", test_origin_unreachable, ()),
    ("test_origin_silent", test_origin_silent, ()),
    ("test_pattern_file", test_pattern_file, ()),
    ("test_links_to_other_notes", test_links_to_other_notes, ()),
    ("test_founding_commits", test_founding_commits, (True,)),
    ("test_founding_commits_no_gh", test_founding_commits, (False,)),
    ("test_founding_edges", test_founding_edges, ()),
    ("test_founding_never_on", test_founding_never_on, ()),
    ("test_founding_long_ago", test_founding_long_ago, ()),
    ("test_saved_state_has_no_founding", test_saved_state_has_no_founding, ()),
    ("test_replaced_main", test_replaced_main, ()),
    ("test_saved_findings_are_judged_again", test_saved_findings_are_judged_again, ()),
    ("test_saved_lines_without_a_commit", test_saved_lines_without_a_commit, ()),
    ("test_saved_finding_without_gh", test_saved_finding_without_gh, ()),
]

LONGEST = "test_links_to_other_notes"  # it starts first, or the run waits for it alone at the end


def collect(fn: Callable, args: tuple, results: list) -> None:
    OWN.results = results
    fn(*args)


def run_cases(cases: Iterable[tuple[str, Callable, tuple]], workers: int) -> dict[str, list]:
    """{name: results}. A case that ends with an exception of any kind is a failure with its name."""
    out: dict[str, list] = {}
    jobs = {}
    with ThreadPoolExecutor(workers) as pool:
        for name, fn, args in cases:
            out[name] = []
            jobs[name] = pool.submit(collect, fn, args, out[name])
    for name, job in jobs.items():
        exc = job.exception()
        if exc is not None:
            out[name].append((f"{name}-crashed", False, f"{type(exc).__name__}: {exc}"))
    return out


def main() -> int:
    try:
        done = run_cases(sorted(CASES, key=lambda c: c[0] != LONGEST), 4)
    finally:
        rmtree_force(ROOT)
    rows = [row for name, _, _ in CASES for row in done[name]]
    for n, (name, cond, got) in enumerate(rows):
        line = f"{'PASS' if cond else 'FAIL'} {name.replace(PLACE, str(n))}"
        print(line if cond else f"{line} [{str(got)[:400]}]")
    good = sum(cond for _, cond, _ in rows)
    print(f"TEAM-WATCH-TESTS {good}/{len(rows)}")
    return 0 if good == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
