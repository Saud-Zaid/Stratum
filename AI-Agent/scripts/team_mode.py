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
With `--lead X` it also writes X as `github user` in AI-Agent/owner.local.md while that still says «(ask)», so the
pre-push hook knows the lead. While origin has no `main` it prints the command that founds it, which the lead runs, not
the agent. `status` prints the state, whether origin has `main` and where a plain `git push` goes, and changes nothing.
With a fault in the name that git writes into versions `enable` also names who_changed.py --identity, before the
commit that turns team mode on. `check-staged` reads the staged file names from stdin (the pre-commit hook feeds it) and
prints one warning when a non-lead stages a rule file. In team mode it then has who_changed.py judge the name of the
save, which prints at most one line, once for each finding. A warning stops no save.

Usage: team_mode.py [--vault DIR] enable [--lead GITHUB_USER]
       team_mode.py [--vault DIR] status
       git diff --cached --name-only | team_mode.py [--vault DIR] check-staged
Exit: 0; 2 when the vault is not a git repository or a file the command needs is missing (nothing is changed); 3 from
check-staged when who_changed.py refuses the save, which it does only with its STOPS_A_SAVE on True."""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from owner_settings import (  # noqa: E402
    LEAD_NONE,
    LOCAL,
    OWNER,
    PERSONAL_KEYS,
    github_user,
    owner_value,
    team_lead,
    team_mode_on,
)

EXAMPLE = "AI-Agent/owner.local.example.md"
DEVICE_LOGS = ("AI-Agent/last-runs.md", "AI-Agent/state/injection-log.jsonl")
WATCH_STATE = "AI-Agent/state/team-watch.json"  # team_watch.py's state: one machine, never shared (S19c T-4)
IGNORE_LINES = (LOCAL, *DEVICE_LOGS, WATCH_STATE)
RULE_FILES = ("AGENTS.md", "AI-Agent/owner.md", "AI-Agent/rules.md", "AI-Agent/team-mode.md")
RULE_FOLDERS = ("AI-Agent/skills/", ".github/")
MODE_LINE = "- team mode (a team shares this vault, yes or no): {}"
LEAD_LINE = "- team lead (the lead's GitHub user, or none): {}"
USER_LINE = "- github user (your GitHub user name, the one in github.com/NAME): {}"
FOUND_LINE = "  git push origin HEAD:main   (the lead runs this once, not the agent)"
OWN_PUSH = re.compile(r"^refs/heads/(main|master):refs/heads/member/(.+)$")  # the form the pre-push hook writes
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


# how a script that was edited or cut off fails; the hook lets a save through after any other failure too
BROKEN = (
    ImportError,
    SyntaxError,
    NameError,
    AttributeError,
    TypeError,
    ValueError,
    LookupError,
    ArithmeticError,
    OSError,
    RuntimeError,
)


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


def _stop(proc: subprocess.Popen) -> None:
    """Kill a git call and what it started (ssh, a helper): a survivor would keep the pipes open."""
    if os.name == "nt":
        proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=5)


def remote_git(vault: Path, *args: str, timeout: float) -> subprocess.CompletedProcess:
    """A git call that asks a remote: it never waits for a password, and after `timeout` seconds it ends with 124."""
    cmd = ["git", "-C", str(vault), "-c", "core.quotepath=off", *args]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(ENV, GIT_TERMINAL_PROMPT="0"),
        start_new_session=os.name != "nt",  # one group to stop, and no terminal for ssh to ask on
    ) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _stop(proc)
            return subprocess.CompletedProcess(cmd, 124, "", f"no answer in {timeout:g} seconds")
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def origin_main(vault: Path, timeout: float = 10) -> str:
    """Whether origin has `main`: 'present', 'missing', or 'unknown' (no origin, or it does not answer)."""
    r = remote_git(vault, "ls-remote", "origin", "refs/heads/main", timeout=timeout)
    if r.returncode:
        return "unknown"
    return "present" if any(x.endswith("\trefs/heads/main") for x in r.stdout.splitlines()) else "missing"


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


def _lead_is_user(vault: Path, lead: str | None) -> list[str]:
    """`--lead X` makes X the `github user` of this clone while it still says «(ask)», so the hook knows the lead."""
    if not lead or lead in LEAD_NONE or (owner_value(vault, "github user") or "(ask)").strip("`") != "(ask)":
        return []
    local = vault / LOCAL
    text = local.read_text(encoding="utf-8")
    local.write_text(_set_line(text, "github user", USER_LINE, lead), encoding="utf-8", newline="")
    return [f"{LOCAL}: github user: {lead}"]


def _edit_gitignore(gi: Path) -> list[str]:
    body = gi.read_text(encoding="utf-8") if gi.is_file() else ""
    new = [x for x in IGNORE_LINES if x not in body.splitlines()]
    if not new:
        return []
    sep = "" if body.endswith("\n") or not body else "\n"
    gi.write_text(body + sep + "\n".join(new) + "\n", encoding="utf-8", newline="")
    return [f".gitignore: +{', +'.join(new)}"]


def _push_lines(vault: Path) -> list[str]:
    """What the lead pushes after enable: the founding push while origin has no main, else the member push."""
    user = github_user(vault)
    member = f"  git push origin HEAD:member/{_member_name(vault, user) if user else '<github user>'}"
    member += "   (then open a pull request into main)"
    state = origin_main(vault)
    if state == "present":
        return [member]
    if state == "missing":
        return [FOUND_LINE]
    return ["  Origin cannot be asked whether it has main. If it has none:", FOUND_LINE, "  If it has:", member]


def _member_name(vault: Path, user: str) -> str:
    """The exact name of a branch under origin/member/ that is `user` in any case, else `user`; as the pre-push hook."""
    prefix = "refs/remotes/origin/member/"
    refs = git(vault, "for-each-ref", "--format=%(refname)", prefix).split()
    return next((r[len(prefix) :] for r in refs if r[len(prefix) :].lower() == user), user)


def plain_push(vault: Path) -> str:
    """Where a plain `git push` to origin goes, with the fix when the setting no longer fits the user or the mode."""
    try:
        value = git(vault, "config", "--get-all", "remote.origin.push").split()
    except Refused:
        value = []  # git exits 1 when there is no such setting
    team, user = team_mode_on(vault), github_user(vault)
    if not value:
        later = "no setting; the pre-push hook sets it at your next push from main"
        return f"plain git push: {later if team else 'no setting; git follows its own default'}"
    m = OWN_PUSH.match(value[0]) if len(value) == 1 else None
    if not m:
        return f"plain git push: remote.origin.push = {' '.join(value)} (your own setting)"
    source, old = m.groups()
    line = f"plain git push: sends {source} to member/{old}"
    unset = "fix: git config --unset remote.origin.push"
    if not team:
        return f"{line}, but team mode is off; {unset}"
    if not user:
        return f"{line} (no github user is set in {LOCAL} to compare with)"
    if old.lower() == user:
        return line
    try:
        git(vault, "check-ref-format", f"refs/heads/member/{user}")
    except Refused:
        return f"{line}, but your github user «{user}» is not a branch name; {unset}"
    fix = f"refs/heads/{source}:refs/heads/member/{_member_name(vault, user)}"
    return f"{line}, but your github user is {user}; fix: git config remote.origin.push {fix}"


def judged(vault: Path, judgement: str) -> object:
    """What this function of who_changed.py says about the vault. The script is loaded here, in a team only, so that a
    vault of one person pays nothing for it. One that is missing or broken gives one warning, and None."""
    try:
        import who_changed  # noqa: PLC0415

        return getattr(who_changed, judgement)(vault)
    except BROKEN as e:
        print(
            f"warning: who_changed.py could not check the name in your versions ({type(e).__name__})", file=sys.stderr
        )
        return None


def _account_line(vault: Path) -> list[str]:
    """The lead's line on the name in their versions, so that the next commit can carry their account already."""
    fault = judged(vault, "identity_fault")
    see = "AI-Agent/vault-python AI-Agent/scripts/who_changed.py --identity"
    return [f"Before that commit, settle the name in your versions: {fault}. Run: {see}"] if fault else []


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
    done += _move_personal(owner, local) + _lead_is_user(vault, lead)
    out = [rel for rel in DEVICE_LOGS if tracked(vault, rel)]
    if out:
        git(vault, "rm", "--cached", "-q", "--", *out)
        done.append("out of git (the files stay on disk): " + ", ".join(out))
    if not done:
        return ["team mode is already on for this vault; nothing to change."]
    return [
        "team mode is on for this vault:",
        *[f"  {d}" for d in done],
        *_account_line(vault),
        "The lead commits and pushes this change; every member then pulls it:",
        '  git add .gitignore AI-Agent/owner.md && git commit -m "team mode: on"',
        *_push_lines(vault),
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
        state = origin_main(vault)
        lines.append(f"origin main: {state}" + (" (no origin, or it does not answer)" if state == "unknown" else ""))
        lines.append(plain_push(vault))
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
            if out:
                print("\n".join(out), flush=True)
            return 3 if team_mode_on(vault) and judged(vault, "before_save") == 3 else 0
    except Refused as exc:
        print(f"team_mode: {exc}", file=sys.stderr)
        return 2
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
