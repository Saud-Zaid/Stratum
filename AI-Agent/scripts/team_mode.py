# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""team_mode: turn team mode on for a vault and check it (S19b T-3, T-5, T-6).

A team shares one vault in one private repository. With `team mode: yes` in AI-Agent/owner.md the agents push only to
the member branch `member/<github user>`, the two device logs stay out of git, and a commit that touches a rule file
without being the lead's prints one warning.

`enable` edits AI-Agent/owner.md, a rule file, so it is the LEAD's command: the lead runs it once, commits the result
and pushes it; the members then pull. It sets `team mode: yes`, writes the four ignore lines
(AI-Agent/owner.local.md, AI-Agent/last-runs.md, AI-Agent/state/injection-log.jsonl,
AI-Agent/state/team-watch.json) after the .gitignore lines that
are there, takes the two device logs out of the index (the files stay on disk), creates AI-Agent/owner.local.md from
AI-Agent/owner.local.example.md when it is missing, and prints what to commit. Running it again changes nothing.
`status` prints the state and changes nothing. `check-staged` reads the staged file names from stdin (the pre-commit
hook feeds it) and prints one warning when a non-lead stages a rule file; it never blocks.

Usage: team_mode.py [--vault DIR] enable [--lead GITHUB_USER]
       team_mode.py [--vault DIR] status
       git diff --cached --name-only | team_mode.py [--vault DIR] check-staged
Exit: 0; 2 when the vault is not a git repository or a file the command needs is missing (nothing is changed)."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from owner_settings import LOCAL, OWNER, PERSONAL_KEYS, github_user, team_lead, team_mode_on  # noqa: E402

EXAMPLE = "AI-Agent/owner.local.example.md"
DEVICE_LOGS = ("AI-Agent/last-runs.md", "AI-Agent/state/injection-log.jsonl")
WATCH_STATE = "AI-Agent/state/team-watch.json"  # team_watch.py's state: one machine, never shared (S19c T-4)
IGNORE_LINES = (LOCAL, *DEVICE_LOGS, WATCH_STATE)
RULE_FILES = ("AGENTS.md", "AI-Agent/owner.md", "AI-Agent/rules.md", "AI-Agent/team-mode.md")
RULE_FOLDERS = ("AI-Agent/skills/", ".github/")
MODE_LINE = "- team mode (a team shares this vault, yes or no): {}"
LEAD_LINE = "- team lead (the lead's GitHub user, or none): {}"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


class Refused(Exception):
    """The command cannot run; nothing was changed."""


def git(vault: Path, *args: str) -> str:
    """git's output in `vault`, without GIT_*; Refused when it fails."""
    r = subprocess.run(
        ["git", "-C", str(vault), "-c", "core.quotepath=off", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        check=False,
    )
    if r.returncode:
        raise Refused(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def _set_line(text: str, key: str, line: str, value: str) -> str:
    """`text` with the `- key ...:` setting set to `value` (its hint kept), or the full `line` added at the end."""
    pat = re.compile(rf"^(- {re.escape(key)}(?=[ \t(:])(?:[ \t]*\(.*?\))?[^:\n]*:)[ \t]*.*$", re.M)
    if pat.search(text):
        return pat.sub(lambda m: f"{m.group(1)} {value}", text, count=1)
    return text + ("" if text.endswith("\n") or not text else "\n") + line.format(value) + "\n"


def tracked(vault: Path, rel: str) -> bool:
    """True when git tracks `rel`."""
    return bool(git(vault, "ls-files", "--", rel).strip())


def _edit_owner(owner: Path, lead: str | None) -> list[str]:
    old = text = owner.read_text(encoding="utf-8")
    text = _set_line(text, "team mode", MODE_LINE, "yes")
    if lead:
        text = _set_line(text, "team lead", LEAD_LINE, lead)
    elif "- team lead" not in text:
        text = _set_line(text, "team lead", LEAD_LINE, "none")
    if text == old:
        return []
    owner.write_text(text, encoding="utf-8", newline="")
    return [f"{OWNER}: team mode: yes" + (f", team lead: {lead}" if lead else "")]


def _move_personal(owner: Path, local: Path) -> list[str]:
    """The lead's own answers move from owner.md to owner.local.md (kept where it already has one); owner.md goes back
    to «(ask)» so a member's agent asks its own questions instead of reading the lead's."""
    text, ltext, moved = owner.read_text(encoding="utf-8"), local.read_text(encoding="utf-8"), []
    for key in (k for k in PERSONAL_KEYS if k != "github user"):
        pat = re.compile(rf"^(- {re.escape(key)}(?=[ \t(:])(?:[ \t]*\(.*?\))?[^:\n]*:)[ \t]*(.*?)[ \t\r]*$", re.M)
        m = pat.search(text)
        if not m or m.group(2) in ("", "(ask)"):
            continue
        mine = pat.search(ltext)
        if mine and mine.group(2) not in ("", "(ask)"):
            pass
        elif mine:
            ltext = pat.sub(lambda x, v=m.group(2): f"{x.group(1)} {v}", ltext, count=1)
        else:
            ltext += ("" if ltext.endswith("\n") else "\n") + f"- {key}: {m.group(2)}\n"
        text = pat.sub(lambda x: f"{x.group(1)} (ask)", text, count=1)
        moved.append(key)
    if moved:
        local.write_text(ltext, encoding="utf-8", newline="")
        owner.write_text(text, encoding="utf-8", newline="")
    return [f"{LOCAL}: your answers moved from {OWNER} ({', '.join(moved)}); {OWNER} asks them again"] if moved else []


def _edit_gitignore(gi: Path) -> list[str]:
    body = gi.read_text(encoding="utf-8") if gi.is_file() else ""
    new = [x for x in IGNORE_LINES if x not in body.splitlines()]
    if not new:
        return []
    sep = "" if body.endswith("\n") or not body else "\n"
    gi.write_text(body + sep + "\n".join(new) + "\n", encoding="utf-8", newline="")
    return [f".gitignore: +{', +'.join(new)}"]


def enable(vault: Path, lead: str | None) -> list[str]:
    """Turn team mode on; returns the lines to print. Checks first, then changes."""
    if not (vault / ".git").exists():
        raise Refused(f"{vault} is not a git repository (team mode needs the shared repository's own clone)")
    owner, example, local = vault / OWNER, vault / EXAMPLE, vault / LOCAL
    if not owner.is_file():
        raise Refused(f"{OWNER} is missing")
    if not local.is_file() and not example.is_file():
        raise Refused(f"{EXAMPLE} is missing, so {LOCAL} cannot be created")
    done = _edit_owner(owner, lead) + _edit_gitignore(vault / ".gitignore")
    if not local.is_file():
        local.write_text(example.read_text(encoding="utf-8"), encoding="utf-8", newline="")
        done.append(f"{LOCAL}: created from {EXAMPLE}")
    done += _move_personal(owner, local)
    out = [rel for rel in DEVICE_LOGS if tracked(vault, rel)]
    if out:
        git(vault, "rm", "--cached", "-q", "--", *out)
        done.append("out of git (the files stay on disk): " + ", ".join(out))
    if not done:
        return ["team mode is already on for this vault; nothing to change."]
    return [
        "team mode is on for this vault:",
        *[f"  {d}" for d in done],
        "The lead commits and pushes this change; every member then pulls it:",
        '  git add .gitignore AI-Agent/owner.md && git commit -m "team mode: on"',
        f"  git push origin HEAD:member/{github_user(vault) or '<github user>'}   (then open a pull request into main)",
        f"Each member answers the personal questions in {LOCAL} (the agent asks them in the first session).",
    ]


def status(vault: Path) -> list[str]:
    """The state lines of `status`."""
    gi = vault / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    lines = [
        f"team mode: {'yes' if team_mode_on(vault) else 'no'}",
        f"team lead: {team_lead(vault) or 'none'}",
        f"github user: {github_user(vault) or 'not set'}",
        f"{LOCAL}: {'present' if (vault / LOCAL).is_file() else 'missing'}",
        "ignored: " + (", ".join(x for x in IGNORE_LINES if x in have) or "none of the four lines"),
    ]
    if (vault / ".git").exists():
        t = [rel for rel in DEVICE_LOGS if tracked(vault, rel)]
        lines.append("device logs still in git: " + (", ".join(t) or "none"))
    return lines


def rule_files(names: list[str]) -> list[str]:
    """The names that are rule files: AGENTS.md, owner.md, rules.md, skills/ and .github/."""
    return [n for n in names if n in RULE_FILES or n.startswith(RULE_FOLDERS)]


def check_staged(vault: Path, names: list[str]) -> list[str]:
    """One warning line when team mode is on, a rule file is staged and the committer is not the lead; else none."""
    if not team_mode_on(vault):
        return []
    hit = rule_files(names)
    user, lead = github_user(vault), team_lead(vault)
    if not hit or (lead and user == lead):
        return []
    who = f"the team lead is {lead}" if lead else "no team lead is set in AI-Agent/owner.md"
    me = f"you are {user}" if user else "your github user is not set in AI-Agent/owner.local.md"
    return [
        f"[team-mode] warn: this commit changes rule files ({', '.join(hit)}); only the lead edits them: {who}, {me}. "
        "Ask the lead, or open a pull request they review; the commit goes on"
    ]


def main(argv: list[str] | None = None) -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(
        prog="team_mode", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--vault", default=os.environ.get("VAULT") or str(HERE.parents[1]), help="the vault root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enable", help="the LEAD's command: turn team mode on (edits AI-Agent/owner.md and .gitignore)")
    e.add_argument("--lead", help="also set `team lead` to this GitHub user")
    sub.add_parser("status", help="print the team mode state; changes nothing")
    sub.add_parser("check-staged", help="read staged file names from stdin; warn when a non-lead stages a rule file")
    a = ap.parse_args(argv)
    vault = Path(a.vault)
    try:
        if a.cmd == "enable":
            out = enable(vault, a.lead.strip().lower() if a.lead else None)
        elif a.cmd == "status":
            out = status(vault)
        else:
            out = check_staged(vault, [x.strip() for x in sys.stdin.read().splitlines() if x.strip()])
    except Refused as exc:
        print(f"team_mode: {exc}", file=sys.stderr)
        return 2
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
