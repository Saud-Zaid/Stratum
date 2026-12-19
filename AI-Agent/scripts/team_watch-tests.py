# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for team_watch.py (S19c, T-4): the lead's check of new commits on origin/main.

Every case builds a bare remote, a lead clone and member clones in a temporary folder. `gh` is a stub on PATH that
returns fixed pull request data and logs every call; the real GitHub API is never called and no issue is opened.
Every git call runs without GIT_*.
Usage: team_watch-tests"""

from __future__ import annotations

import json
from collections.abc import Callable
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

if os.name == "nt":
    # The gh stub is a shell script that Windows cannot run, so the real gh would answer: not applicable there
    # (beta.12 Known issues: team_watch.py is untested on Windows).
    print("TEAM-WATCH-TESTS skipped on Windows: the gh stub needs a POSIX shell", file=sys.stderr)
    sys.exit(77)
from _vaultlib import rmtree_force, scrub_git_env  # noqa: E402

scrub_git_env()
TOOL = HERE / "team_watch.py"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ROOT = Path(tempfile.mkdtemp(prefix="tw-"))
T: list[tuple[str, bool, object]] = []
LEAD, MEMBER, OTHER = "leadgh", "member1", "member2"
SECRET = "ghp_" + "a1B2" * 9  # built at run time so this file holds no credential shape
NOTE = (
    "---\ntags:\n  - ai-agent\ncreated: 2026-10-02\nupdated_by: AI-Agent\nkind: component\n"
    "owner: saud\nlifecycle: production\n---\n# {t}\n"
)
NOTE = "---\ntags:\n  - x\n---\n# {t}\n\nbody\n"
STUB = """#!{py}
import json, os, sys
args = sys.argv[1:]
log = os.path.join(os.environ["GH_STUB_DIR"], "calls.jsonl")
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"args": args}}) + "\\n")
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
    T.append((name, bool(cond), got))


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

    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="case-", dir=ROOT))
        self.remote = self.dir / "remote.git"
        git(self.dir, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.lead = self.clone("lead", LEAD, seed=True)
        self.m1 = self.clone("m1", MEMBER)
        self.m2 = self.clone("m2", OTHER)
        self.stub = self.dir / "stub"
        self.stub.mkdir()
        gh = self.stub / "gh"
        gh.write_text(STUB.format(py=sys.executable), encoding="utf-8")
        gh.chmod(0o755)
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
            (path / "AI-Agent/owner.md").write_text(owner_md(), encoding="utf-8")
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

    def env(self, gh: bool = True) -> dict:
        env = dict(ENV, GH_STUB_DIR=str(self.stub), PYTHONUTF8="1")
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
        return run([sys.executable, str(TOOL), "--vault", str(who or self.lead), *args], env=self.env(gh))


def lines_with(r: subprocess.CompletedProcess, *needles: str) -> list[str]:
    return [x for x in (r.stdout + r.stderr).splitlines() if all(n in x for n in needles)]


CRASHES = (
    AssertionError,
    AttributeError,
    ImportError,
    IndexError,
    KeyError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    subprocess.SubprocessError,
)


def case(fn: Callable[[], None]) -> Callable[[], None]:  # a case that crashes is one failure and the run goes on
    try:
        fn()
    except CRASHES as exc:
        ok(f"{fn.__name__}-crashed", False, f"{type(exc).__name__}: {exc}")
    return fn


@case
def test_help() -> None:
    r = run([sys.executable, str(TOOL), "--help"])
    ok("W0-help", r.returncode == 0 and "--issue" in r.stdout, r.stdout[:200])


@case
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


@case
def test_first_run() -> None:
    t = Team()
    (t.lead / "AI-Agent/state/team-watch.json").unlink()
    t.pr(t.seed_sha, LEAD)
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok("W3-first-run-says-so-and-checks-the-last-20", "first run" in r.stdout and "20" in r.stdout, r.stdout)
    ok("W3b-first-run-clean-exit-0-state-written", r.returncode == 0 and t.state() == c1, (r.returncode, r.stdout))


@case
def test_rule_files() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# rules changed\n"})
    t.pr(c1, MEMBER)
    r = t.watch()
    hit = lines_with(r, c1[:7], MEMBER, "AGENTS.md")
    ok("W4-rule-file-by-a-non-lead-is-a-finding", r.returncode == 2 and len(hit) == 1, (r.returncode, r.stdout))
    ok("W4b-state-advances-even-with-a-finding", t.state() == c1, t.state())
    t = Team()
    c1 = t.commit(t.lead, {"AGENTS.md": "# rules, lead edit\n", ".github/workflows/x.yml": "name: x\n"})
    t.pr(c1, LEAD)
    r = t.watch()
    ok("W5-rule-file-by-the-lead-is-clean", r.returncode == 0, (r.returncode, r.stdout))
    t = Team()
    c1 = t.commit(t.m1, {".github/workflows/x.yml": "name: x\n"})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok(
        "W5b-github-folder-is-a-rule-file",
        r.returncode == 2 and lines_with(r, c1[:7], ".github/workflows/x.yml"),
        r.stdout,
    )


@case
def test_no_pr() -> None:
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    r = t.watch()
    hit = lines_with(r, c1[:7], "without a pull request")
    ok("W6-direct-push-is-finding-3", r.returncode == 2 and len(hit) == 1, (r.returncode, r.stdout))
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


@case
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


@case
def test_audit_error() -> None:
    t = Team()
    bad = "---\ntags: [unclosed\n---\n# Bad\n"
    c1 = t.commit(t.m1, {"notes/bad.md": bad})
    t.pr(c1, MEMBER)
    r = t.watch()
    ok(
        "W8-an-audit-error-in-a-changed-note-is-a-finding",
        r.returncode == 2 and lines_with(r, c1[:7], "notes/bad.md", "audit"),
        r.stdout,
    )
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")})
    t.pr(c1, MEMBER)
    ok("W8b-warnings-and-the-schema-notes-copied-for-the-audit-are-not-findings", t.watch().returncode == 0)


@case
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
    t = Team()
    c1 = t.commit(t.m1, {"notes/n1.md": NOTE.format(t="n1")}, "Merge pull request #3 from m/x")
    r = t.watch(gh=False)
    ok("W9g-no-gh-clean-exit-0", r.returncode == 0, (r.returncode, r.stdout))


@case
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


@case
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


@case
def test_state_py() -> None:
    import state as S  # noqa: PLC0415

    t = Team()
    c1 = t.commit(t.m1, {"AGENTS.md": "# x\n"})
    t.pr(c1, MEMBER)
    old = os.environ.get("PATH", "")
    os.environ["PATH"] = t.env()["PATH"]
    os.environ["GH_STUB_DIR"] = str(t.stub)
    try:
        lines = S.team_watch_lines(t.lead)
        ok("S1-state-shows-the-summary-for-the-lead", any(c1[:7] in x and "AGENTS.md" in x for x in lines), lines)
        ok("S1b-it-has-its-own-heading", lines and lines[0].startswith("## team watch"), lines[:1])
        ok("S2-a-member-sees-nothing", S.team_watch_lines(t.m1) == [], S.team_watch_lines(t.m1))
        bad = t.dir / "boom.py"
        bad.write_text("raise SystemExit(1 / 0)\n", encoding="utf-8")
        lines = S.team_watch_lines(t.lead, script=bad)
        ok("S3-a-crash-prints-one-warning-and-no-exception", len(lines) == 2 and lines[1].startswith("WARN"), lines)
        slow = t.dir / "slow.py"
        slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        lines = S.team_watch_lines(t.lead, script=slow, timeout=1)
        ok("S4-a-timeout-prints-one-warning", len(lines) == 2 and "WARN" in lines[1], lines)
    finally:
        os.environ["PATH"] = old
        os.environ.pop("GH_STUB_DIR", None)


rmtree_force(ROOT)
bad = [x for x in T if not x[1]]
for name, cond, got in T:
    print(("PASS" if cond else "FAIL") + f" {name}" + (f" [{str(got)[:400]}]" if not cond else ""))
print(f"TEAM-WATCH-TESTS {len(T) - len(bad)}/{len(T)}")
sys.exit(1 if bad else 0)
