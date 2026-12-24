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

Four things are not reported, or not twice:
  - a credential shape in the release's own pattern file (AI-Agent/schema/secret-shapes.json);
  - a link finding (FM-area-target, FM-team-missing, FM-team-location) when the commit's tree holds a note of that name
    (under the people folder for the last one): the audit sees one note at a time and cannot find the other;
  - «without a pull request» and «rule file changed» for a founding commit, on a first run only: the commits of main up
    to the first one whose AI-Agent/owner.md says team mode yes, or all of them when none does. One line counts them;
  - a saved finding of an older rules version: its commit is judged again, in a run where gh answers, and only what
    still comes out is kept. A saved line that names no commit, or a commit this clone does not hold, is kept.

When this clone has no origin/main, the script asks origin whether it has a `main` and the last line says which case
it is: no `main` yet (with the command the lead runs once), or origin not reachable. The two calls to origin never wait
for a password and stop after 30 and 15 seconds.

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
from _vaultlib import (  # noqa: E402
    _is_secret_rules_file,
    frontmatter,
    load_profile,
    locale_value,
    rmtree_force,
    scan_secrets,
)
from owner_settings import OWNER, github_user, team_lead, team_mode_on  # noqa: E402
from team_mode import origin_main, remote_git, rule_files  # noqa: E402

STATE_REL = "AI-Agent/state/team-watch.json"
FIRST_RUN_COMMITS = 20
AUDIT_CHECKS = "headings,size,frontmatter,schema,katex,secrets"
# the audit's own trust files; the manifest tells it which files are the release's and which are a member's notes
AUDIT_COPY = ("AI-Agent/schema", "AI-Agent/config", "AI-Agent/gate_baseline.json", "release_manifest.json")
SECRET_RULES = ("SECRET-", "BIDI-", "BOM-")
PR_SUBJECT = re.compile(r"Merge pull request #\d+|\(#\d+\)")
ROTATE = "rotate the key at once"
UNKNOWN = "unknown"
NO_GH = "unknown (gh unavailable)"
MAX_TEXT = 1_000_000
PATTERNS = "AI-Agent/schema/secret-shapes.json"
RULES_VERSION = 2  # of the saved findings; a state with none is version 1 (beta.12)
LINK_RULES = ("FM-area-target", "FM-team-missing", "FM-team-location")
CUT = 60  # audit.py cuts the name column of a row at this many characters
SAVED = re.compile(r"^([0-9a-f]{7,40}) by ")
LIMITS = (30, 15)  # seconds for the fetch and for the question about origin's main; state.py stops the check at 60
NO_MAIN = "no main on origin yet; the lead runs this once, not the agent: git push origin HEAD:main"
NO_ORIGIN = "origin cannot be reached and this clone has no copy of its main; check the network and the remote address"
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


class Notes:
    """The note names of one commit, for the rules that look a link up."""

    def __init__(self, vault: Path, sha: str) -> None:
        names = str(git(vault, "ls-tree", "-r", "--name-only", "-z", sha)).split("\0")
        people = people_folder() + "/"
        notes = [n for n in names if n.endswith(".md")]
        self.all = {Path(n).stem.casefold() for n in notes}
        self.people = {Path(n).stem.casefold() for n in notes if n.startswith(people)}

    def holds(self, rule: str, key: str, note: Path) -> bool:
        """True when the commit holds every note that the link finding `rule` on `note` calls missing."""
        if rule not in LINK_RULES:
            return False
        pool = self.people if rule == "FM-team-location" else self.all
        names = linked_names(rule, key, note)
        return bool(names) and all(n.strip().rsplit("/", 1)[-1].casefold() in pool for n in names)


def people_folder() -> str:
    """The folder of the person notes, read as the audit reads it."""
    try:
        named = load_profile(HERE.parents[1])["paths"]["people_dir"]
    except ValueError:
        named = ""
    return str(named or locale_value("PEOPLE_DIR", "02-Areas/People")).rstrip("/")


def linked_names(rule: str, key: str, note: Path) -> list[str]:
    """The names a link finding is about: from the audit's row, or from the note's header when the row is cut."""
    area = rule == "FM-area-target"
    values = [key]
    if len(key) >= CUT:
        raw = frontmatter(note.read_text(encoding="utf-8", errors="replace")).get("area" if area else "team")
        values = [str(v) for v in (raw if isinstance(raw, list) else [raw]) if v]
    names = []
    for value in values:
        link = re.match(r"^\s*\[\[([^\]|#]+)" if area else r"^\s*\[\[([^\]|]+)", value)
        name = link.group(1).strip() if link else value
        if len(key) < CUT or (value if area else name)[:CUT] == key:
            names.append(name)
    return names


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
        elif not _is_secret_rules_file(vault / n, vault, {PATTERNS}) and len(blob) <= MAX_TEXT and b"\0" not in blob:
            for kind, line, _detail in scan_secrets(blob.decode("utf-8", "replace"), False, False, True):
                out.append(f"audit error SECRET-leak-{kind.split(':')[-1]} in {n}:{line}; {ROTATE}")
    return out


def run_audit(tmp: Path, notes: list[str], sha: str, tree: Notes) -> list[str]:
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
        if cols[0] == "error" and path in notes and not tree.holds(cols[1], cols[3], tmp / path):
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
        for row in run_audit(tmp, notes, sha, Notes(vault, sha)) if notes else []:
            if row not in out:
                out.append(row)
    finally:
        rmtree_force(tmp)
    return out


def says_team(vault: Path, sha: str) -> bool:
    """True when AI-Agent/owner.md of `sha` says team mode yes."""
    try:
        text = git(vault, "show", f"{sha}:{OWNER}", raw=True)
    except ToolError:
        return False  # the commit removed the file
    with tempfile.TemporaryDirectory(prefix="team-watch-") as tmp:
        (Path(tmp) / OWNER).parent.mkdir(parents=True)
        (Path(tmp) / OWNER).write_bytes(bytes(text))
        return team_mode_on(tmp)


def founding_commits(vault: Path, head: str) -> set[str]:
    """The commits of main up to the one that first turned team mode on; all of them when none did."""
    touched = str(git(vault, "rev-list", "--first-parent", "--reverse", head, "--", OWNER)).split()
    first = next((sha for sha in touched if says_team(vault, sha)), head)
    return set(str(git(vault, "rev-list", "--first-parent", first)).split())


def check_commit(vault: Path, sha: str, gh: Gh, lead: str, founding: bool = False) -> list[str]:
    """The finding lines of one commit; a founding commit gets the audit findings only."""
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
    hit = [] if founding else rule_files(changed(vault, sha, deleted=True))
    if hit and who != lead:
        found.append(f"{sha[:7]} by {who}: rule file changed: {', '.join(hit)}")
    if no_pr and not founding:
        found.append(f"{sha[:7]} by {who}: reached main without a pull request ({subject[:60]})")
    return found


def load_state(vault: Path) -> dict:
    """The state file as a dict; empty when it is missing or broken."""
    try:
        data = json.loads((vault / STATE_REL).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(vault: Path, last: str, pending: list[str], rules: int) -> None:
    """Write the last commit checked, the findings no issue holds yet and the rules version they were judged by."""
    p = vault / STATE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    data = {"last": last, "pending": pending, "checked": stamp, "rules": rules}
    p.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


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


def commit_of(vault: Path, name: str) -> str:
    """The commit `name` stands for in this clone; '' when the clone does not hold it."""
    try:
        return str(git(vault, "rev-parse", "--verify", "-q", f"{name}^{{commit}}"))
    except ToolError:
        return ""


def fetch_main(vault: Path, limits: tuple[float, float]) -> str:
    """Fetch origin/main (a failure is one warning) and return its commit; ToolError when there is none to check."""
    r = remote_git(vault, "fetch", "-q", "origin", "main", timeout=limits[0])
    local = commit_of(vault, "origin/main")
    if local:
        if r.returncode:
            why = r.stderr.strip()[:300]
            print(f"team_watch: could not fetch origin ({why}); using the local copy of origin/main", file=sys.stderr)
        return local
    there = origin_main(vault, limits[1])
    if there == "present":
        raise ToolError(f"origin has main but this clone holds no copy of it: {r.stderr.strip()[:300]}")
    raise ToolError(NO_MAIN if there == "missing" else NO_ORIGIN)


def open_issue(gh: Gh, findings: list[str]) -> str:
    """One issue with every finding; its URL."""
    title = f"team_watch: {len(findings)} finding(s) on main ({datetime.date.today().isoformat()})"
    body = "Found by team_watch.py at the lead's session start:\n\n" + "\n".join(f"- {x}" for x in findings)
    return gh.issue(title, body)


def rejudge(vault: Path, pending: list[str], gh: Gh, lead: str, founding: set[str]) -> list[str] | None:
    """The saved findings judged again by today's rules; None when gh did not answer, so the next run tries again.
    A line that names no commit, or a commit this clone does not hold, stays as it is."""
    out: list[str] = []
    done: set[str] = set()
    for line in pending:
        m = SAVED.match(line)
        sha = commit_of(vault, m.group(1)) if m else ""
        if not sha:
            out.append(line)
        elif sha not in done:
            done.add(sha)
            out += check_commit(vault, sha, gh, lead, sha in founding)
            if gh.down:
                return None
    return out


def saved_findings(vault: Path, state: dict, head: str, gh: Gh, lead: str) -> tuple[list[str], int]:
    """(the findings of earlier runs that no issue holds, the rules version they were judged by)."""
    pending = [x for x in state.get("pending", []) if isinstance(x, str)]
    old = state.get("rules")
    old = old if isinstance(old, int) else 1
    if not pending or old >= RULES_VERSION:
        return pending, RULES_VERSION
    kept = rejudge(vault, pending, gh, lead, founding_commits(vault, head))
    return (pending, old) if kept is None else (kept, RULES_VERSION)


def new_findings(vault: Path, head: str, last: str, gh: Gh, lead: str) -> tuple[list[str], int]:
    """(the finding lines of the commits after `last`, how many commits were checked). With no `last`, a first run,
    the founding commits are not judged for a pull request or a rule file."""
    shas, rng = new_commits(vault, head, last) if head != last else ([], "")
    if not shas:
        return [], 0
    print(f"team_watch: checking {len(shas)} new commit(s) on origin/main ({rng})")
    founding = set() if last else founding_commits(vault, head)
    if early := sum(sha in founding for sha in shas):
        print(f"team_watch: {early} of them from before team mode was first on: no pull request or rule file check")
    return [line for sha in shas for line in check_commit(vault, sha, gh, lead, sha in founding)], len(shas)


def run(vault: Path, want_issue: bool, limits: tuple[float, float] = LIMITS) -> int:
    """The whole check; the exit code."""
    lead = lead_gate(vault)
    if not lead:
        return 0
    head = fetch_main(vault, limits)
    state = load_state(vault)
    last = str(state.get("last") or "")
    gh = Gh(vault)
    pending, rules = saved_findings(vault, state, head, gh, lead)
    new, checked = new_findings(vault, head, last, gh, lead)
    if note := gh.note():
        print(note)
    findings = list(dict.fromkeys(pending + new))
    if not findings:
        print(f"team_watch: {'clean' if checked else f'no new commits on origin/main since {last[:7]}; clean'}.")
        save_state(vault, head, [], rules)
        return 0
    print("\n".join(f"- {x}" for x in findings))
    url = open_issue(gh, findings) if want_issue else ""
    if url:
        print(f"team_watch: issue opened: {url}")
    save_state(vault, head, [] if url else findings, rules)
    old = f" ({len(pending)} from earlier runs, not yet in an issue)" if pending and not url else ""
    hint = "" if url else "; the lead decides on --issue (one GitHub issue with all of them)"
    print(f"team_watch: {len(findings)} finding(s){old}{hint}.")
    return 2


def main(argv: list[str] | None = None, limits: tuple[float, float] = LIMITS) -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(
        prog="team_watch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--vault", default=os.environ.get("VAULT") or str(HERE.parents[1]), help="the lead's clone")
    ap.add_argument("--issue", action="store_true", help="open ONE GitHub issue with all findings (ask the lead first)")
    a = ap.parse_args(argv)
    try:
        return run(Path(a.vault), a.issue, limits)
    except (ToolError, subprocess.SubprocessError, OSError) as exc:
        print(f"team_watch: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
