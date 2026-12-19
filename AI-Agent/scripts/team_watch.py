# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""team_watch: the team lead's check of the new commits on origin/main (S19c, T-4).

A team vault is a private repository on a free plan, so GitHub cannot protect `main`, and a member's pre-push hook can
be bypassed (`--no-verify`, the web editor, a phone). This script detects instead of preventing. The lead's session
start runs it (state.py calls it); it runs only in team mode and only when `github user` equals `team lead`, otherwise
it exits 0 with one info line.

For each commit on origin/main after the last one checked (first-parent line, oldest first) it reports:
  1. an audit error in a file the commit changed, read at that commit. Files are checked one by one, so only the
     checks that need no other note run (headings, size, frontmatter, schema, katex, secrets); credential shapes in
     files that are not notes are scanned too. A secret's value is never printed; the line says to rotate the key;
  2. a rule file (AGENTS.md, AI-Agent/owner.md, AI-Agent/rules.md, AI-Agent/team-mode.md, AI-Agent/skills/, .github/)
     changed by anyone but the lead;
  3. a commit that reached main without a pull request.
The author is the pull request's author, read with `gh api repos/{owner}/{repo}/commits/<sha>/pulls`; never the commit's
author name, which git config can set to anything. A commit with no pull request has the author «unknown». Without
`gh` (or when it fails) the identity is «unknown (gh unavailable)» and a commit counts as having a pull request when its
subject names one (`Merge pull request #N`, `(#N)`); the other checks still run.

State: AI-Agent/state/team-watch.json (ignored by git) keeps the last commit checked and the findings that no issue
holds yet. Every run moves `last` to the head, so a second run checks only newer commits. A finding stays in the report
of every run until `--issue` has put it into a GitHub issue. The first run, with no state, checks the last 20 commits.

`--issue` opens ONE GitHub issue with every finding (`gh issue create`). It never runs by itself, and it is an outward
action: the lead's agent shows the report and asks the lead first. No commit is reverted.

Usage: team_watch.py [--vault DIR] [--issue]
Exit: 0 clean (or nothing to check), 2 findings, 1 a tool error (git failed, no origin/main, no issue created)."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _vaultlib import rmtree_force, scan_secrets  # noqa: E402
from owner_settings import github_user, team_lead, team_mode_on  # noqa: E402
from team_mode import rule_files  # noqa: E402

STATE_REL = "AI-Agent/state/team-watch.json"
FIRST_RUN_COMMITS = 20
AUDIT_CHECKS = "headings,size,frontmatter,schema,katex,secrets"
AUDIT_COPY = ("AI-Agent/schema", "AI-Agent/config", "AI-Agent/gate_baseline.json")  # the audit's own trust files
SECRET_RULES = ("SECRET-", "BIDI-", "BOM-")
PR_SUBJECT = re.compile(r"Merge pull request #\d+|\(#\d+\)")
ROTATE = "rotate the key at once"
UNKNOWN = "unknown"
NO_GH = "unknown (gh unavailable)"
MAX_TEXT = 1_000_000
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


class ToolError(Exception):
    """A step failed; nothing is reported as a finding."""


def git(vault: Path, *args: str, raw: bool = False, timeout: int = 120) -> str | bytes:
    """git's output in `vault` (text, or bytes with `raw`); ToolError when it fails."""
    r = subprocess.run(
        ["git", "-C", str(vault), "-c", "core.quotepath=off", *args],
        capture_output=True,
        env=ENV,
        check=False,
        timeout=timeout,
    )
    if r.returncode:
        raise ToolError(f"git {args[0]} failed: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return r.stdout if raw else r.stdout.decode("utf-8", "replace").strip()


def changed(vault: Path, sha: str, deleted: bool) -> list[str]:
    """The files the commit changed against its first parent (with the deleted ones when `deleted`)."""
    flt = [] if deleted else ["--diff-filter=d"]
    out = git(
        vault, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "-m", "--first-parent", "--root", *flt, sha
    )
    return [n for n in str(out).split("\0") if n]


class Gh:
    """The pull request lookup. It turns itself off for the rest of the run when `gh` is missing or fails."""

    def __init__(self, vault: Path) -> None:
        self.vault, self.down, self.said = vault, shutil.which("gh") is None, False
        self.why = "gh is not installed" if self.down else ""

    def note(self) -> str:
        """The one line that explains «unknown (gh unavailable)», printed once; '' afterwards."""
        if not self.down or self.said:
            return ""
        self.said = True
        return (
            f"team_watch: gh unavailable ({self.why}); authors show as «{NO_GH}», and a commit counts as having a "
            "pull request when its subject names one"
        )

    def author(self, sha: str) -> tuple[str | None, bool]:
        """(the pull request author, True) or (None, True) for a commit with no pull request; (None, False) when
        gh cannot answer."""
        if self.down:
            return None, False
        try:
            r = subprocess.run(
                ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/pulls"],
                cwd=self.vault,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=ENV,
                timeout=60,
                check=False,
            )
            if r.returncode:
                raise OSError(
                    (r.stderr or r.stdout).strip().splitlines()[0][:120] if (r.stderr or r.stdout).strip() else "failed"
                )
            prs = json.loads(r.stdout or "[]")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.down, self.why = True, f"{type(exc).__name__}: {exc}"[:160]
            return None, False
        if not prs:
            return None, True
        pick = next((p for p in prs if p.get("merge_commit_sha") == sha), prs[0])
        return str((pick.get("user") or {}).get("login") or UNKNOWN).lower(), True

    def issue(self, title: str, body: str) -> str:
        """Open the issue; its URL. ToolError when gh is missing or fails."""
        if shutil.which("gh") is None:
            raise ToolError("gh is not installed, so no issue can be opened")
        r = subprocess.run(
            ["gh", "issue", "create", "--title", title, "--body", body],
            cwd=self.vault,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=ENV,
            timeout=120,
            check=False,
        )
        if r.returncode:
            raise ToolError(f"gh issue create failed: {(r.stderr or r.stdout).strip()[:300]}")
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""


def secret_lines(vault: Path, sha: str, names: list[str], tmp: Path) -> list[str]:
    """Credential shapes in the changed files that are not notes (scripts, config, data), as finding lines; the changed
    notes are written to `tmp` for the audit. The value of a secret is never part of a line."""
    out: list[str] = []
    for n in names:
        blob = git(vault, "show", f"{sha}:{n}", raw=True)
        if not isinstance(blob, bytes):
            continue
        if n.endswith(".md"):
            (tmp / n).parent.mkdir(parents=True, exist_ok=True)
            (tmp / n).write_bytes(blob)
        elif len(blob) <= MAX_TEXT and b"\0" not in blob:
            for kind, line, _detail in scan_secrets(blob.decode("utf-8", "replace"), False, False, True):
                out.append(f"audit error SECRET-leak-{kind.split(':')[-1]} in {n}:{line}; {ROTATE}")
    return out


def run_audit(tmp: Path, notes: list[str], sha: str) -> list[str]:
    """The audit's errors in `notes` (written under `tmp` with the audit's own trust files), as finding lines."""
    root = HERE.parents[1]
    for rel in AUDIT_COPY:
        src, dst = root / rel, tmp / rel
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    cmd = [sys.executable, str(HERE / "audit.py"), "--no-cache", "--min", "error", "--limit", "100000"]
    r = subprocess.run(
        [*cmd, "--check", AUDIT_CHECKS],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(ENV, VAULT=str(tmp), PYTHONUTF8="1"),
        timeout=300,
        check=False,
    )
    if not any(x.startswith("AUDIT ") for x in r.stdout.splitlines()):
        raise ToolError(f"the audit did not run at {sha[:7]}: {(r.stdout + r.stderr).strip()[-200:]}")
    out: list[str] = []
    for text in r.stdout.splitlines():
        cols = text.split("\t")
        path, _, line = cols[2].rpartition(":") if len(cols) > 2 else ("", "", "")
        if cols[0] == "error" and path in notes:
            row = f"audit error {cols[1]} in {path}:{line}" + (
                f"; {ROTATE}" if cols[1].startswith(SECRET_RULES) else ""
            )
            if row not in out:  # a check that reports a line twice is one finding
                out.append(row)
    return out


def audit_findings(vault: Path, sha: str) -> list[str]:
    """Audit errors in the files `sha` changed, read at that commit, as «audit error RULE in path:line» (and, for a
    credential, «rotate the key at once»)."""
    names = changed(vault, sha, deleted=False)
    notes = [n for n in names if n.endswith(".md")]
    tmp = Path(tempfile.mkdtemp(prefix="team-watch-"))
    try:
        out = secret_lines(vault, sha, names, tmp)
        for row in run_audit(tmp, notes, sha) if notes else []:
            if row not in out:
                out.append(row)
    finally:
        rmtree_force(tmp)
    return out


def check_commit(vault: Path, sha: str, gh: Gh, lead: str) -> list[str]:
    """The finding lines of one commit."""
    author, known = gh.author(sha)
    subject = str(git(vault, "log", "-1", "--format=%s", sha))
    parents = str(git(vault, "log", "-1", "--format=%p", sha)).split()
    if known:
        who = author or UNKNOWN
        no_pr = author is None
    else:
        who = NO_GH
        no_pr = not PR_SUBJECT.search(subject) and len(parents) < 2
    found = [f"{sha[:7]} by {who}: {x}" for x in audit_findings(vault, sha)]
    hit = rule_files(changed(vault, sha, deleted=True))
    if hit and who != lead:
        found.append(f"{sha[:7]} by {who}: rule file changed: {', '.join(hit)}")
    if no_pr:
        found.append(f"{sha[:7]} by {who}: reached main without a pull request ({subject[:60]})")
    return found


def load_state(vault: Path) -> dict:
    """The state file as a dict; empty when it is missing or broken."""
    try:
        data = json.loads((vault / STATE_REL).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(vault: Path, last: str, pending: list[str]) -> None:
    """Write the last commit checked and the findings no issue holds yet."""
    p = vault / STATE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    p.write_text(json.dumps({"last": last, "pending": pending, "checked": stamp}, indent=1) + "\n", encoding="utf-8")


def new_commits(vault: Path, head: str, last: str) -> tuple[list[str], str]:
    """(the commits to check, oldest first; a note about the range)."""
    if last:
        known = (
            subprocess.run(
                ["git", "-C", str(vault), "-c", "core.quotepath=off", "merge-base", "--is-ancestor", last, head],
                env=ENV,
                check=False,
            ).returncode
            == 0
        )
        if known:
            shas = str(git(vault, "rev-list", "--first-parent", "--reverse", f"{last}..{head}")).split()
            return shas, f"{last[:7]}..{head[:7]}"
        why = "the last checked commit is not on main any more"
    else:
        why = "first run, no earlier state"
    shas = str(git(vault, "rev-list", "--first-parent", "-n", str(FIRST_RUN_COMMITS), head)).split()[::-1]
    return shas, f"{why}; checking the last {FIRST_RUN_COMMITS} commits"


def lead_gate(vault: Path) -> str:
    """The lead's GitHub user when this session may run the check; '' after printing why not."""
    if not team_mode_on(vault):
        print("team_watch: team mode is off for this vault; nothing to check.")
        return ""
    user, lead = github_user(vault), team_lead(vault)
    if lead and user == lead:
        return lead
    print(
        f"team_watch: not the team lead (you are {user or 'not set'}, the lead is {lead or 'not set'}); "
        "nothing to check."
    )
    return ""


def fetch_main(vault: Path) -> str:
    """Fetch origin/main (a failure is one warning) and return its commit."""
    try:
        git(vault, "fetch", "-q", "origin", "main", timeout=120)
    except (ToolError, subprocess.SubprocessError) as exc:
        print(f"team_watch: could not fetch origin ({exc}); using the local copy of origin/main", file=sys.stderr)
    return str(git(vault, "rev-parse", "--verify", "-q", "origin/main^{commit}"))


def open_issue(gh: Gh, findings: list[str]) -> str:
    """One issue with every finding; its URL."""
    title = f"team_watch: {len(findings)} finding(s) on main ({datetime.date.today().isoformat()})"
    body = "Found by team_watch.py at the lead's session start:\n\n" + "\n".join(f"- {x}" for x in findings)
    return gh.issue(title, body)


def run(vault: Path, want_issue: bool) -> int:
    """The whole check; the exit code."""
    lead = lead_gate(vault)
    if not lead:
        return 0
    head = fetch_main(vault)
    state = load_state(vault)
    last = str(state.get("last") or "")
    pending = [x for x in state.get("pending", []) if isinstance(x, str)]
    shas, rng = new_commits(vault, head, last) if head != last else ([], "")
    gh = Gh(vault)
    if shas:
        print(f"team_watch: checking {len(shas)} new commit(s) on origin/main ({rng})")
    new = [line for sha in shas for line in check_commit(vault, sha, gh, lead)]
    if note := gh.note():
        print(note)
    findings = pending + new
    if not findings:
        print(f"team_watch: {'clean' if shas else f'no new commits on origin/main since {last[:7]}; clean'}.")
        save_state(vault, head, [])
        return 0
    print("\n".join(f"- {x}" for x in findings))
    url = open_issue(gh, findings) if want_issue else ""
    if url:
        print(f"team_watch: issue opened: {url}")
    save_state(vault, head, [] if url else findings)
    old = f" ({len(pending)} from earlier runs, not yet in an issue)" if pending and not url else ""
    hint = "" if url else "; the lead decides on --issue (one GitHub issue with all of them)"
    print(f"team_watch: {len(findings)} finding(s){old}{hint}.")
    return 2


def main(argv: list[str] | None = None) -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(
        prog="team_watch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--vault", default=os.environ.get("VAULT") or str(HERE.parents[1]), help="the lead's clone")
    ap.add_argument("--issue", action="store_true", help="open ONE GitHub issue with all findings (ask the lead first)")
    a = ap.parse_args(argv)
    try:
        return run(Path(a.vault), a.issue)
    except (ToolError, subprocess.SubprocessError, OSError) as exc:
        print(f"team_watch: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
