# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for team mode (S19b: T-2 owner.local.md, T-3 member branches and the pre-push guard, T-5 device logs
out of git, T-6 the lead's rule files, T-7 the setup check). Every case builds its own temporary repository; every
git call runs without GIT_*. The pre-push and pre-commit cases run the very hook files of the release overlay.
Four cases run at a time, and the lines come out in the order of `CASES` (SHW-T105). A case that changes something in
this process stands in `ALONE` and runs after the others.
Usage: team_mode-tests [--leak-check]  (the flag runs the suite with its own TMPDIR; fails if anything is left)"""

import atexit
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
_TEMPS: list = []


def mkd(prefix: str) -> str:
    """A temporary folder that the run removes when it ends, however it ends."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TEMPS.append(d)
    return d


atexit.register(lambda: [shutil.rmtree(d, ignore_errors=True) for d in _TEMPS])
ROOT = HERE.parents[1]
OVERLAY = ROOT / "AI-Agent" / "release-overlay"
SRC = OVERLAY if OVERLAY.is_dir() else ROOT  # a release tree holds the overlay's files at its root (S14 F0)
HOOKS = SRC / ".githooks"
sys.path.insert(0, str(HERE))
from _vaultlib import scrub_git_env  # noqa: E402

import privacy_local as PRIVACY  # noqa: E402


scrub_git_env()
os.environ.pop("OBSIDIAN_GIT", None)  # the plugin's backup sets it, and the hook that runs this suite hands it on
R = []
SKIPPED: list = []
CASE = threading.local()  # of the case that this thread runs: .results, .skipped, and .hook, which `needs` sets
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
TEAM_LINES = (
    "- team mode (a team shares this vault, yes or no): {mode}\n- team lead (the lead's GitHub user, or none): {lead}\n"
)
IGNORE_LOCAL = "AI-Agent/owner.local.md"
IGNORE_DEVICE = ("AI-Agent/last-runs.md", "AI-Agent/state/injection-log.jsonl")
IGNORE_WATCH = "AI-Agent/state/team-watch.json"


def ok(name: str, cond: object, got: object = "") -> None:
    if CASE.hook:
        CASE.skipped.append(f"SKIP {name}: this vault has no copy of the release's {CASE.hook}")
    else:
        CASE.results.append((name, bool(cond), got))


def needs(*names: str) -> list:
    """The release's files for these hooks. Where this vault has no copy of one, the checks after this call are named
    as skipped."""
    found = [PRIVACY.release_hook(ROOT, name).file for name in names]
    CASE.hook = ", ".join(name for name, file in zip(names, found, strict=True) if file is None)
    return found


def run(cmd: list, cwd: Path | None = None, **extra: object) -> subprocess.CompletedProcess:
    env = dict(ENV)
    env.update({k: str(v) for k, v in extra.items()})
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False
    )


def git(root: Path, *a: str, **extra: object) -> subprocess.CompletedProcess:
    return run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a], **extra)


def owner_text(mode: str = "no", lead: str = "none", personal: bool = True) -> str:
    head = "---\ntags:\n  - ai-agent\ncreated: 2026-12-16\n---\n# Owner\n\nThe settings.\n\n"
    body = (
        "- name (what should I call you?): Lead\n"
        "- reply language (and dialect, for example: English; Arabic, Najdi dialect): English\n"
        if personal
        else ""
    )
    body += (
        "- file language (for notes you read): English\n"
        "- push without asking (yes or no): yes\n"
        "- backup remote (the private repository your vault pushes to, or none): none\n"
        "- update check (once a day at session start, yes or no): no\n"
    )
    return head + body + TEAM_LINES.format(mode=mode, lead=lead)


LOCAL = (
    "---\ntags:\n  - ai-agent\ncreated: 2026-12-16\n---\n# Owner (local)\n\nMine.\n\n"
    "- name (what should I call you?): {name}\n"
    "- github user (your GitHub user name): {user}\n"
)


def vault(mode: str = "no", lead: str = "none", user: str | None = "bob", gitignore: str = ".venv/\n") -> Path:
    """A repository with the owner files, a .gitignore and the two device logs tracked."""
    root = Path(mkd(prefix="tm-"))
    git(root, "init", "-q", "-b", "main")
    (root / "AI-Agent/state").mkdir(parents=True)
    (root / "AI-Agent/owner.md").write_text(owner_text(mode, lead), encoding="utf-8")
    if user:
        (root / IGNORE_LOCAL).write_text(LOCAL.format(name="Bob", user=user), encoding="utf-8")
    (root / ".gitignore").write_text(gitignore, encoding="utf-8")
    (root / "AI-Agent/last-runs.md").write_text("- **last_run:** x\n", encoding="utf-8")
    (root / "AI-Agent/state/injection-log.jsonl").write_text('{"kind": "static_childhood"}\n', encoding="utf-8")
    (root / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    (root / "note.md").write_text("# n\n", encoding="utf-8")
    shutil.copy(SRC / "AI-Agent/owner.local.example.md", root / "AI-Agent/owner.local.example.md") if (
        SRC / "AI-Agent/owner.local.example.md"
    ).is_file() else None
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "-m", "base", "--no-verify")
    return root


# ---- T-2: one reader, local first ------------------------------------------------------------------------------------
try:
    import owner_settings as V

    ov, ots = getattr(V, "owner_value", None), getattr(V, "team_mode_on", None)
except ImportError as exc:
    V, ov, ots = None, None, None
    print("import owner_settings failed:", exc)


def t2_reader() -> None:
    ok("T2-1-owner-settings-has-the-one-reader", callable(ov) and callable(ots), "owner_value/team_mode_on missing")


def t2_values() -> None:
    v = vault("yes", "alice", "bob")
    ok("T2-2-a-key-in-both-files-reads-the-local-one", ov(v, "name") == "Bob", ov(v, "name"))
    ok("T2-3-a-key-only-in-owner-md-reads-from-it", ov(v, "file language") == "English", ov(v, "file language"))
    ok("T2-4-github-user-reads-from-the-local-file", ov(v, "github user") == "bob", ov(v, "github user"))
    solo = vault("no", "none", None)
    ok(
        "T2-5-a-hint-with-a-colon-does-not-cut-the-key",
        ov(solo, "reply language") == "English",
        ov(solo, "reply language"),
    )
    ok("T2-6-an-absent-key-is-None", ov(v, "no such key") is None, ov(v, "no such key"))
    ok("T2-7-team-mode-yes-reads-true", ots(v) is True, ots(v))
    s = vault("no", "none", None)
    t = vault("yes", "alice", None)
    ok(
        "T2-8a-team-mode-personal-keys-never-fall-through-to-the-leads-answers",
        all(ov(t, k) == "(ask)" for k in ("name", "reply language", "github user"))
        and ov(t, "file language") == "English",
        [ov(t, k) for k in ("name", "reply language", "github user")],
    )
    ok(
        "T2-8-solo-without-a-local-file-reads-owner-md-only",
        ov(s, "name") == "Lead" and ov(s, "github user") is None and ots(s) is False,
        (ov(s, "name"), ov(s, "github user"), ots(s)),
    )
    (s / "AI-Agent/owner.md").write_text(
        owner_text().replace(TEAM_LINES.format(mode="no", lead="none"), ""), encoding="utf-8"
    )
    ok("T2-9-no-team-mode-line-reads-as-no", ots(s) is False, ots(s))
    (s / "AI-Agent/owner.md").write_text(
        "# Owner\n\n- folder_check (warn or off): off\n- progress_check: off\n", encoding="utf-8"
    )
    ok(
        "T2-10-switch-lines-keep-their-shapes",
        ov(s, "folder_check") == "off" and ov(s, "progress_check") == "off",
        (ov(s, "folder_check"), ov(s, "progress_check")),
    )
    (s / IGNORE_LOCAL).write_text("# Owner\n\n- folder_check: warn\n", encoding="utf-8")
    ok("T2-11-a-switch-in-the-local-file-wins", ov(s, "folder_check") == "warn", ov(s, "folder_check"))


def t2_no_own_parser() -> None:
    # no script keeps its own owner.md parser: the readers go through _vaultlib.owner_value (the files that move the
    # settings file as a file, and the one that only lists its path, are the exceptions)
    EXEMPT = {
        "_vaultlib.py",
        "owner_settings.py",
        "export_release.py",
        "upgrade_core.py",
        "datastore.py",
        "team_mode.py",
    }
    left = []
    for p in sorted(HERE.glob("*.py")):
        if p.name.endswith("-tests.py") or p.name in EXEMPT:
            continue
        text = p.read_text(encoding="utf-8")
        if re.search(r"[\"'](?:[\w.-]+/)*owner\.md[\"']", text):
            left.append(p.name)
    ok("T2-12-no-script-reads-owner-md-by-its-own-parser", not left, left)


def t2_ledger_reads_it() -> None:
    dl = (ROOT / "AI-Agent/schema/decision_ledger.py").read_text(encoding="utf-8")
    ok("T2-13-writer-id-reads-the-local-github-user-first", "owner_settings" in dl, "decision_ledger.py")


def t2_writer_id() -> None:
    sys.path.insert(0, str(ROOT / "AI-Agent/schema"))
    import decision_ledger as DL

    v = vault("yes", "alice", "Bob-Dev")
    os.environ.pop("STRATUM_LEDGER_WRITER", None)
    wid = DL.writer_id(v)
    ok("T2-14-writer-id-takes-github-user-from-owner-local", wid.startswith("bob-dev-"), wid)


# ---- T-3: the pre-push guard -----------------------------------------------------------------------------------------


def put_hook(source: Path, target: Path) -> None:
    """A hook in a scratch vault: a file that an update put aside has no run permission of its own."""
    target.write_bytes(source.read_bytes() if source.is_file() else b"")
    target.chmod(0o755)


def hooked(mode: str, lead: str = "alice", user: str | None = "bob", extra_owner: str = "") -> tuple:
    """A work clone whose hooks are the overlay's three files, and its bare remote."""
    names = ("pre-push", PRIVACY.LIBRARY)
    files = needs(*names)
    v = vault(mode, lead, user)
    if extra_owner:
        with open(v / "AI-Agent/owner.md", "a", encoding="utf-8") as f:
            f.write(extra_owner)
    (v / ".githooks").mkdir()
    for n, file in zip(names, files, strict=True):
        put_hook(file or HOOKS / n, v / ".githooks" / n)
        (v / ".githooks" / n).chmod(0o755)
    git(v, "add", "-f", ".githooks")
    git(v, "commit", "-q", "-m", "hooks", "--no-verify")
    git(v, "config", "core.hooksPath", ".githooks")
    bare = Path(mkd(prefix="tmr-")) / "r.git"
    run(["git", "init", "-q", "--bare", str(bare)])
    git(v, "remote", "add", "origin", str(bare))
    # the project-remote check runs the repository's own scripts through .venv
    (v / "AI-Agent/scripts").symlink_to(HERE)
    (v / ".venv/bin").mkdir(parents=True)
    py = v / ".venv/bin/python"
    py.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8")
    py.chmod(0o755)
    return v, bare


def push(v: Path, ref: str) -> subprocess.CompletedProcess:
    return git(v, "push", "-q", "origin", f"HEAD:{ref}")


def remote_refs(bare: Path) -> list:
    return [x.split()[-1] for x in git(bare, "show-ref").stdout.splitlines()]


def t3_member() -> None:
    v, bare = hooked("yes")
    r = push(v, "main")
    ok("T3-1-team-mode-refuses-main", r.returncode != 0 and "refs/heads/main" not in remote_refs(bare), r.stderr[-300:])
    ok(
        "T3-2-the-refusal-names-the-member-branch",
        # the hook's own lines alone: git adds one, and on Windows its shell can warn about /tmp
        "member/bob" in r.stderr and sum(x.startswith("stratum:") for x in r.stderr.splitlines()) <= 2,
        r.stderr[-300:],
    )
    r = push(v, "refs/heads/master")
    ok(
        "T3-3-team-mode-refuses-master",
        r.returncode != 0 and "refs/heads/master" not in remote_refs(bare),
        r.stderr[-300:],
    )
    git(v, "push", "-q", "--no-verify", "origin", "HEAD:main")  # the known bypass seeds a main to delete
    r = git(v, "push", "-q", "origin", ":main")
    ok("T3-4-team-mode-refuses-deleting-main", r.returncode != 0 and "member/bob" in r.stderr, r.stderr[-300:])
    r = push(v, "member/bob")
    ok(
        "T3-5-team-mode-allows-the-member-branch",
        r.returncode == 0 and "refs/heads/member/bob" in remote_refs(bare),
        r.stderr[-300:],
    )
    r = push(v, "feature/x")
    ok("T3-6-team-mode-allows-another-branch-name", r.returncode == 0, r.stderr[-300:])


def t126_nobodys_branch() -> None:
    """`none` and `(ask)` name no user: two members who left the question open would share that branch (SHW-T126)."""
    v, bare = hooked("yes", user=None)
    before = remote_refs(bare)
    for word in ("none", "None", "NONE", "(ask)"):
        r = push(v, f"refs/heads/member/{word}")
        ok(
            f"T126-team-mode-refuses-member-{word}",
            r.returncode != 0
            and f"stratum: team mode refuses a push to member/{word}: it is nobody's branch." in r.stderr
            and "Set github user in AI-Agent/owner.local.md" in r.stderr
            and remote_refs(bare) == before,
            (r.returncode, r.stderr[-300:], remote_refs(bare)),
        )
    for word in ("sam", "none-such"):
        r = push(v, f"refs/heads/member/{word}")
        ok(
            f"T126-member-{word}-goes-through",
            r.returncode == 0 and f"refs/heads/member/{word}" in remote_refs(bare),
            r.stderr[-300:],
        )
    git(v, "push", "-q", "--no-verify", "origin", "HEAD:refs/heads/member/none")  # a branch from before this check
    had = "refs/heads/member/none" in remote_refs(bare)
    r = git(v, "push", "-q", "origin", ":refs/heads/member/none")
    ok(
        "T126-deleting-member-none-goes-through",
        had and r.returncode == 0 and "refs/heads/member/none" not in remote_refs(bare),
        r.stderr[-300:],
    )
    v, bare = hooked("no", user=None)
    r = push(v, "refs/heads/member/none")
    ok(
        "T126-without-team-mode-member-none-goes-through",
        r.returncode == 0 and "refs/heads/member/none" in remote_refs(bare),
        r.stderr[-300:],
    )


def t3_no_user() -> None:
    v2, bare2 = hooked("yes", user=None)
    r = push(v2, "main")
    ok("T3-7-without-a-github-user-the-line-says-so", r.returncode != 0 and "member/" in r.stderr, r.stderr[-300:])


def t3_solo() -> None:
    v3, bare3 = hooked("no")
    r = push(v3, "main")
    ok(
        "T3-8-outside-team-mode-main-is-allowed",
        r.returncode == 0 and "refs/heads/main" in remote_refs(bare3),
        r.stderr[-300:],
    )


def t3_other_hint() -> None:
    v4, bare4 = hooked("no")
    (v4 / "AI-Agent/owner.md").write_text(
        owner_text("no").replace("(a team shares this vault, yes or no)", "(x)"), encoding="utf-8"
    )
    r = push(v4, "main")
    ok("T3-9-a-different-hint-text-still-reads-the-switch", r.returncode == 0, r.stderr[-300:])


def t3_lead() -> None:
    v5, bare5 = hooked("yes", user="alice")
    (v5 / "AI-Agent/owner.md").write_text(
        owner_text("yes", "alice").replace("yes, or no", "yes or no"), encoding="utf-8"
    )
    git(v5, "push", "-q", "--no-verify", "origin", "HEAD:main")  # main is there, so nobody founds it
    (v5 / "note.md").write_text("# n\nmore\n", encoding="utf-8")
    git(v5, "commit", "-q", "-am", "more", "--no-verify")
    r = push(v5, "main")
    ok("T3-10-the-lead-is-refused-too", r.returncode != 0 and "member/alice" in r.stderr, r.stderr[-300:])


def t3_project_remote() -> None:
    # the project remote check keeps its behaviour: a remote off the marker's list blocks with project_push_guard: block
    v6, bare6 = hooked("no", extra_owner="- project_push_guard (warn, block or off): block\n")
    (v6 / ".stratum-project").write_text("name: p\nremotes: git@example.invalid:other/p.git\n", encoding="utf-8")
    r = push(v6, "main")
    ok(
        "T3-11-the-stratum-project-remote-check-still-blocks",
        r.returncode != 0 and "remotes:" in r.stderr and "refs/heads/main" not in remote_refs(bare6),
        r.stderr[-300:],
    )


def t3_before_the_marker() -> None:
    v7, bare7 = hooked("yes", extra_owner="- project_push_guard (warn, block or off): block\n")
    (v7 / ".stratum-project").write_text(f"name: p\nremotes: {bare7}\n", encoding="utf-8")
    r = push(v7, "main")
    ok(
        "T3-12-the-team-check-runs-before-the-marker-exit",
        r.returncode != 0 and "member/bob" in r.stderr,
        r.stderr[-300:],
    )
    r = push(v7, "member/bob")
    ok("T3-13-a-listed-remote-and-the-member-branch-pass", r.returncode == 0, r.stderr[-300:])


# ---- which pre-push the cases run in a vault whose member edited it (SHW-T51) --------------------------------------


def t51() -> None:
    root = Path(mkd(prefix="tm-edited-"))
    own, aside = root / ".githooks/pre-push", root / PRIVACY.PARKED.format("pre-push")
    step = 'printf "%s" "$refs" | python3 AI-Agent/scripts/privacy_local.py push-check "$@" || exit 1\n'
    own.parent.mkdir()
    aside.parent.mkdir(parents=True)
    own.write_text(f"#!/bin/sh\n# an older release\n{step}", encoding="utf-8")  # it calls the step (SHW-T61)
    aside.write_text("the release's file\n", encoding="utf-8")
    listed = {".githooks/pre-push": {"sha256": hashlib.sha256(aside.read_bytes()).hexdigest()}}
    (root / "release_manifest.json").write_text(json.dumps({"files": listed}), encoding="utf-8")
    ok("T51-the-file-the-update-put-aside-is-tested", PRIVACY.release_hook(root, "pre-push").file == aside)
    aside.unlink()
    own.write_text("#!/bin/sh\n# my own line\nexit 0\n", encoding="utf-8")
    ok("T51-with-that-file-gone-there-is-none", PRIVACY.release_hook(root, "pre-push").file is None)
    put_hook(own, root / "copy")
    ok("T61-a-copied-hook-can-run", os.access(root / "copy", os.X_OK))
    CASE.hook = "pre-push"
    ok("a-case-that-would-fail", False)
    CASE.hook = ""
    said = CASE.skipped.pop() if CASE.skipped else ""
    ok("T51-its-cases-are-named-as-skipped-and-do-not-fail", said.startswith("SKIP a-case-that-would-fail: "), said)


def t61_a_backup_of_the_plugin() -> None:
    """The hook of such a backup starts this suite with OBSIDIAN_GIT=1; no case may get that variable (SHW-T61)."""
    load = "import runpy, sys; m = runpy.run_path(sys.argv[1])"
    ask = f"{load}\nfor e in m['os'].environ, m['ENV']: print(e.get('OBSIDIAN_GIT'))"
    r = subprocess.run(
        [sys.executable, "-c", ask, str(Path(__file__).resolve())],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**ENV, "OBSIDIAN_GIT": "1"},
        check=False,
    )
    ok(
        "T61-the-plugin-s-variable-reaches-no-case",
        (r.returncode, r.stdout.split()) == (0, ["None"] * 2),
        r.stdout + r.stderr,
    )


# ---- a plain push and the founding of main (SHW-T06 steps 4 and 5) ------------------------------------------------
OWN = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}  # the machine's own git settings stay out


def mine(v: Path, *a: str) -> subprocess.CompletedProcess:
    return git(v, *a, **OWN)


def team_repo(user: str | None = "bob", lead: str = "alice", mode: str = "yes", main: bool = True) -> tuple:
    """A hooked clone on `main`; with `main`, the remote has it and it is the upstream."""
    v, bare = hooked(mode, lead, user)
    if main:
        mine(v, "push", "-q", "--no-verify", "origin", "HEAD:main")
        mine(v, "fetch", "-q", "origin")
        mine(v, "branch", "-q", "-u", "origin/main")
    return v, bare


def commit(v: Path, word: str) -> str:
    with open(v / "note.md", "a", encoding="utf-8") as f:
        f.write(word + "\n")
    mine(v, "commit", "-q", "-am", word, "--no-verify")
    return mine(v, "rev-parse", "HEAD").stdout.strip()


def plain(v: Path) -> subprocess.CompletedProcess:
    return mine(v, "push", "-q")


def setting(v: Path) -> str:
    return mine(v, "config", "--get-all", "remote.origin.push").stdout.strip()


def tip(bare: Path, branch: str) -> str:
    return mine(bare, "rev-parse", "--verify", "-q", f"refs/heads/{branch}").stdout.strip()


LEFT = "was not pushed"  # the hook's words for a branch that a plain push leaves behind


def own_form(name: str, source: str = "main") -> str:
    return f"refs/heads/{source}:refs/heads/member/{name}"


def set_user(v: Path, user: str) -> None:
    (v / IGNORE_LOCAL).write_text(LOCAL.format(name="Bob", user=user), encoding="utf-8")


def c17() -> None:
    # condition 17, the first test of step 4: the mechanism itself
    v, bare = team_repo()
    first = mine(v, "push", "-q", "origin", "HEAD:member/bob")
    base = tip(bare, "main")
    head = commit(v, "two")
    r = plain(v)
    ok(
        "C17a-a-plain-push-reaches-the-member-branch",
        first.returncode == 0 and r.returncode == 0 and tip(bare, "member/bob") == head and tip(bare, "main") == base,
        (first.stderr, r.stderr, setting(v)),
    )
    other = Path(mkd(prefix="tm-other-")) / "w"
    mine(Path(mkd(prefix="tm-cwd-")), "clone", "-q", "-b", "main", str(bare), str(other))
    (other / "from-lead.md").write_text("# l\n", encoding="utf-8")
    mine(other, "add", "from-lead.md")
    mine(other, "commit", "-q", "-m", "merged on main")
    mine(other, "push", "-q", "origin", "HEAD:main")
    r = mine(v, "pull", "-q", "--no-rebase", "--no-edit")
    ok("C17b-git-pull-still-follows-main", r.returncode == 0 and (v / "from-lead.md").is_file(), r.stderr)
    push_ref = mine(v, "for-each-ref", "--format=%(push)", "refs/heads/main").stdout.strip()
    ok("C17c-git-names-the-push-target-of-the-branch", push_ref == "refs/remotes/origin/member/bob", push_ref)


def c18() -> None:
    # condition 18: the first push is a plain one
    v, bare = team_repo()
    base = tip(bare, "main")
    head = commit(v, "two")
    r = plain(v)
    ok("C18a-a-first-plain-push-is-refused", r.returncode != 0 and tip(bare, "main") == base, r.stderr)
    r = plain(v)
    reached = r.returncode == 0 and tip(bare, "member/bob") == head
    ok("C18b-the-next-plain-push-reaches-the-member-branch", reached, r.stderr)


def c19_other_value() -> None:
    # condition 19: what the hook leaves alone
    v, bare = team_repo()
    mine(v, "config", "remote.origin.push", "refs/heads/main:refs/heads/backup")
    r = mine(v, "push", "-q", "origin", "HEAD:member/bob")
    ok("C19a-a-value-of-another-form-stays", setting(v) == "refs/heads/main:refs/heads/backup", (setting(v), r.stderr))


def c19_no_user() -> None:
    v, bare = team_repo(user=None)
    r = mine(v, "push", "-q", "origin", "HEAD:member/someone")
    ok("C19b-with-no-user-nothing-is-set", r.returncode == 0 and setting(v) == "", (setting(v), r.stderr))


def c19_other_branch() -> None:
    v, bare = team_repo()
    mine(v, "switch", "-q", "-c", "work")
    commit(v, "work")
    r = mine(v, "push", "-q", "origin", "HEAD:member/side")
    ok(
        "C19c-a-first-push-from-another-branch-sets-nothing",
        r.returncode == 0 and setting(v) == "",
        (setting(v), r.stderr),
    )
    mine(v, "switch", "-q", "--detach")
    commit(v, "detached")
    r = mine(v, "push", "-q", "origin", "HEAD:refs/heads/member/side2")
    ok(
        "C19d-a-push-with-no-current-branch-sets-nothing",
        r.returncode == 0 and setting(v) == "",
        (setting(v), r.stderr),
    )
    mine(v, "switch", "-q", "main")
    r = mine(v, "push", "-q", "origin", "HEAD:member/bob2")
    ok("C19d2-a-later-first-push-from-main-sets-it", setting(v) == own_form("bob"), (setting(v), r.stderr))
    head = commit(v, "on main")
    mine(v, "switch", "-q", "work")
    commit(v, "not sent yet")  # the one before is in the remote as member/side, so the line would be false (SHW-T16)
    r = plain(v)
    ok(
        "C19e-a-plain-push-from-another-branch-says-what-it-sends",
        r.returncode == 0
        and tip(bare, "member/bob") == head
        and "sends main to member/bob" in r.stderr
        and "work was not pushed" in r.stderr,
        r.stderr,
    )
    r = plain(v)
    ok("C19f-and-says-it-again-when-there-is-nothing-to-send", "work was not pushed" in r.stderr, r.stderr)
    r = mine(v, "push", "-q", "origin", "work")
    ok("C19g-a-push-that-names-the-branch-says-nothing", "was not pushed" not in r.stderr, r.stderr)
    r = plain(v)
    ok("W3d-the-main-checkout-is-silent-once-the-branch-is-sent", r.returncode == 0 and LEFT not in r.stderr, r.stderr)
    commit(v, "more work")
    r = plain(v)
    ok("W3e-and-speaks-again-at-a-new-commit", r.returncode == 0 and f"work {LEFT}" in r.stderr, r.stderr)


# ---- a plain push from a git worktree says that its branch stayed behind (SHW-T16) ---------------------------------


def side_tree(v: Path, *branch: str) -> Path:
    """A git worktree of `v` with what setup puts there: the scripts and a .venv. No owner.local.md, as in real life."""
    if mine(v, "ls-files", IGNORE_LOCAL).stdout:  # `vault` tracks it; `enable` has git ignore it
        mine(v, "rm", "-q", "--cached", IGNORE_LOCAL)
        with open(v / ".git/info/exclude", "a", encoding="utf-8") as f:
            f.write(IGNORE_LOCAL + "\n")
        mine(v, "commit", "-q", "-m", "the member's file is not tracked", "--no-verify")
    w = Path(mkd(prefix="tm-side-")) / "w"
    mine(v, "worktree", "add", "-q", *branch, str(w))
    (w / "AI-Agent/scripts").symlink_to(HERE)
    (w / ".venv").symlink_to(v / ".venv")
    ok("W0-the-worktree-has-no-user-and-the-clone-has", not (w / IGNORE_LOCAL).exists() and (v / IGNORE_LOCAL).exists())
    return w


def member_with_setting(mode: str = "yes") -> tuple:
    """A member's clone after the first push, so git holds the setting for the plain push."""
    v, bare = team_repo(mode=mode)
    mine(v, "push", "-q", "origin", "HEAD:member/bob")
    return v, bare


def silent(r: subprocess.CompletedProcess) -> bool:
    return r.returncode == 0 and LEFT not in r.stderr


def w1_w2() -> None:
    # condition 1: the line, once for each push, while the commit is on this machine only
    v, bare = member_with_setting()
    was = setting(v)
    w = side_tree(v, "-b", "topic")
    commit(w, "side")
    head = commit(v, "on main")
    r = plain(w)
    own = [x for x in r.stderr.splitlines() if x.startswith("stratum:")]
    ok(
        "W1a-a-plain-push-from-a-worktree-says-what-it-sends-and-what-stayed",
        r.returncode == 0
        and own == [f"stratum: a plain git push sends main to member/bob; topic {LEFT}."]
        and tip(bare, "member/bob") == head
        and not tip(bare, "topic"),
        r.stderr,
    )
    r = plain(w)
    ok("W1b-and-says-it-again-with-nothing-to-send", r.returncode == 0 and f"topic {LEFT}" in r.stderr, r.stderr)
    mine(w, "switch", "-q", "--detach")
    commit(w, "detached")
    r = plain(w)
    said = f"the commit you are on {LEFT}"
    ok("W1c-with-no-branch-it-names-the-commit", r.returncode == 0 and said in r.stderr, r.stderr)

    # condition 2: silent when the commit is in the remote or goes there with this push
    mine(w, "switch", "-q", "topic")
    side = mine(w, "rev-parse", "HEAD").stdout.strip()
    r = mine(w, "push", "-q", "origin", "topic")
    ok("W2a-a-push-by-name-makes-a-branch-of-its-own", silent(r) and tip(bare, "topic") == side, r.stderr)
    again = [mine(w, "push", "-q", "origin", "topic"), mine(w, "push", "-q", "origin", "HEAD:topic"), plain(w)]
    ok("W2b-no-line-once-the-commit-is-in-the-remote", all(silent(r) for r in again), [r.stderr for r in again])
    head = commit(v, "on main again")
    r = plain(v)
    ok("W2c-the-main-checkout-still-pushes", silent(r) and tip(bare, "member/bob") == head, r.stderr)
    side = commit(w, "side two")
    mine(v, "merge", "-q", "--no-edit", "-X", "ours", "topic", "--no-verify")
    r = plain(w)
    held = mine(bare, "merge-base", "--is-ancestor", side, "refs/heads/member/bob").returncode == 0
    ok("W2d-no-line-when-this-push-sends-the-commit-inside-main", silent(r) and held, r.stderr)
    commit(v, "ahead")
    fresh = side_tree(v, "-b", "fresh")
    r = plain(fresh)
    ok("W2e-no-line-for-a-new-branch-with-nothing-of-its-own", silent(r), r.stderr)
    ok("W2f-the-setting-is-as-before", setting(v) == was == own_form("bob"), setting(v))


def w2_member_branch() -> None:
    v, bare = member_with_setting()
    w = side_tree(v, "-b", "topic")
    side = commit(w, "side")
    commit(v, "on main")
    r, after = mine(w, "push", "-q", "origin", "HEAD:member/bob"), plain(v)
    ok(
        "W2g-the-guides-first-command-of-step-4-puts-a-worktrees-branch-on-the-member-branch",
        r.returncode == 0 and tip(bare, "member/bob") == side and after.returncode != 0 and "rejected" in after.stderr,
        (r.stderr, after.stderr),
    )


def w3_other_value() -> None:
    # condition 3: silent where the setting is not the hook's, or team mode is off
    v, bare = member_with_setting()
    mine(v, "config", "remote.origin.push", "refs/heads/main:refs/heads/backup")
    w = side_tree(v, "-b", "topic")
    commit(w, "side")
    r = plain(w)
    ok("W3a-a-setting-of-another-form-brings-no-line", silent(r), r.stderr)


def w3_team_mode_off() -> None:
    v, bare = team_repo(mode="no")
    w = side_tree(v, "-b", "topic")
    commit(w, "side")
    r = mine(w, "push", "-q", "origin", "main:member/bob")
    ok("W3b-team-mode-off-brings-no-line", silent(r), r.stderr)
    mine(v, "config", "remote.origin.push", own_form("bob"))
    r = plain(w)
    ok("W3c-nor-with-a-setting-left-from-before", LEFT not in r.stderr, r.stderr)


# ---- the lead's commands in the order of the guide's section 11 (SHW-T11) ------------------------------------------
PUBLIC_REPO = "https://github.com/Saud-Zaid/stratum"


def g9() -> None:
    seed, _ = hooked("no", "none", None)
    (seed / "AI-Agent/scripts").unlink()
    (seed / "AI-Agent/scripts").mkdir()
    shutil.copy(HERE / "vault_doctor.py", seed / "AI-Agent/scripts/vault_doctor.py")  # it works on the vault it sits in
    mine(seed, "add", "-f", "AI-Agent/scripts/vault_doctor.py")
    mine(seed, "commit", "-q", "-m", "release", "--no-verify")
    team_dir = Path(mkd(prefix="tm-found-")).resolve()  # the product prints the resolved name
    public, private = team_dir / "public.git", team_dir / "private.git"
    for repo in (public, private):
        run(["git", "init", "-q", "--bare", "-b", "main", str(repo)])
    mine(seed, "push", "-q", "--no-verify", str(public), "HEAD:main")
    (team_dir / "gitconfig").write_text(
        f'[url "{public.as_uri()}"]\n\tinsteadOf = {PUBLIC_REPO}\n[user]\n\tname = t\n\temail = t@t\n', encoding="utf-8"
    )
    MAPPED = {"GIT_CONFIG_GLOBAL": team_dir / "gitconfig", "GIT_CONFIG_NOSYSTEM": "1"}

    def installed(address: str, name: str) -> Path:
        """A clone with what setup adds: the hooks, a .venv and the scripts beside vault_doctor.py."""
        c = team_dir / name
        run(["git", "clone", "-q", address, str(c)], **MAPPED)
        git(c, "config", "core.hooksPath", ".githooks", **MAPPED)
        (c / ".venv").symlink_to(seed / ".venv")
        for script in HERE.glob("*.py"):
            if not (c / "AI-Agent/scripts" / script.name).exists():
                (c / "AI-Agent/scripts" / script.name).symlink_to(script)
        return c

    lead_clone = installed(PUBLIC_REPO, "lead")
    before = git(public, "for-each-ref", **MAPPED).stdout
    doctor = [sys.executable, str(lead_clone / "AI-Agent/scripts/vault_doctor.py"), "--finish"]
    pointed = run([*doctor, f"--backup-remote={private}"], cwd=lead_clone, **MAPPED)
    turned = run(
        [sys.executable, str(HERE / "team_mode.py"), "--vault", str(lead_clone), "enable", "--lead", "alice"], **MAPPED
    )
    git(lead_clone, "add", ".gitignore", "AI-Agent/owner.md", **MAPPED)
    git(lead_clone, "commit", "-q", "-m", "team mode: on", **MAPPED)
    founding = git(lead_clone, "push", "-q", "origin", "HEAD:main", **MAPPED)
    # the line is made to be pasted: PowerShell gets the path in quotes, sh only where it needs them
    typed = f"'{lead_clone}'" if os.name == "nt" else shlex.quote(str(lead_clone))
    ok(
        "G9a-the-founding-push-after-enable-is-accepted",
        pointed.returncode == 0
        and f"git -C {typed} push origin main" in pointed.stdout
        and turned.returncode == 0
        and founding.returncode == 0
        and tip(private, "main") == git(lead_clone, "rev-parse", "HEAD").stdout.strip()
        and git(public, "for-each-ref", **MAPPED).stdout == before,
        (pointed.returncode, turned.returncode, founding.returncode, founding.stderr, pointed.stderr, pointed.stdout),
    )
    member_clone = installed(str(private), "member")
    state = run([sys.executable, str(HERE / "team_mode.py"), "--vault", str(member_clone), "status"], **MAPPED).stdout
    base = tip(private, "main")
    commit(member_clone, "a member's note")
    r = git(member_clone, "push", "-q", "origin", "main", **MAPPED)
    ok(
        "G9b-a-fresh-clone-is-in-team-mode-and-its-push-to-main-is-refused",
        "team mode: yes" in state
        and "team lead: alice" in state
        and r.returncode != 0
        and "team mode refuses" in r.stderr
        and tip(private, "main") == base,
        (state, r.stderr),
    )
    if OVERLAY.is_dir():  # checked at source: a member may write their own guide
        guide = (OVERLAY / "GETTING-STARTED.md").read_text(encoding="utf-8").split("\n## 11. ", 1)[-1]
        steps = ("--backup-remote", "enable --lead", "git push origin HEAD:main", "Each member installs by clone")
        found = [guide.find(step) for step in steps]
        ok("G9c-the-guide-gives-these-commands-in-this-order", -1 not in found and found == sorted(found), found)


def c20_no_member_branch() -> None:
    # condition 20: the case of the name
    v, bare = team_repo(user="Saud-Zaid")
    commit(v, "two")
    r = plain(v)
    ok(
        "C20a-with-no-member-branch-the-name-is-lower-case",
        "member/saud-zaid" in r.stderr and "Saud-Zaid" not in r.stderr and setting(v) == own_form("saud-zaid"),
        (r.stderr, setting(v)),
    )


def c20_exact_name() -> None:
    v, bare = team_repo(user="Saud-Zaid")
    mine(v, "push", "-q", "--no-verify", "origin", "HEAD:member/Saud-Zaid")
    mine(v, "fetch", "-q", "origin")
    head = commit(v, "two")
    r = plain(v)
    said = r.stderr
    r = plain(v)
    members = [x for x in remote_refs(bare) if x.startswith("refs/heads/member/")]
    ok(
        "C20b-an-existing-member-branch-keeps-its-exact-name",
        "member/Saud-Zaid" in said
        and setting(v) == own_form("Saud-Zaid")
        and r.returncode == 0
        and members == ["refs/heads/member/Saud-Zaid"]
        and tip(bare, "member/Saud-Zaid") == head,
        (said, r.stderr, members, setting(v)),
    )


def c21_other_user() -> None:
    # condition 21: the setting follows the settings
    v, bare = team_repo()
    mine(v, "push", "-q", "origin", "HEAD:member/bob")
    old = tip(bare, "member/bob")
    set_user(v, "carol")
    head = commit(v, "two")
    r = plain(v)
    lines = [x for x in r.stderr.splitlines() if x.startswith("stratum:")]
    ok(
        "C21a-a-changed-user-refuses-the-next-plain-push-once",
        r.returncode != 0
        and len(lines) == 1
        and all(x in lines[0] for x in ("member/carol", "member/bob", "push again"))
        and setting(v) == own_form("carol"),
        (r.stderr, setting(v)),
    )
    r = plain(v)
    ok(
        "C21b-and-the-push-after-it-reaches-the-new-branch",
        r.returncode == 0 and tip(bare, "member/carol") == head and tip(bare, "member/bob") == old,
        r.stderr,
    )


def c21_team_mode_off() -> None:
    v, bare = team_repo()
    mine(v, "push", "-q", "origin", "HEAD:member/bob")
    (v / "AI-Agent/owner.md").write_text(owner_text("no"), encoding="utf-8")
    head = commit(v, "two")
    base = tip(bare, "main")
    r = plain(v)
    ok(
        "C21c-team-mode-off-refuses-once-and-removes-the-setting",
        r.returncode != 0 and "push again" in r.stderr and setting(v) == "" and tip(bare, "member/bob") != head,
        (r.stderr, setting(v)),
    )
    r = plain(v)
    ok("C21d-then-git-follows-its-own-default", r.returncode == 0 and tip(bare, "main") == head != base, r.stderr)


def c22() -> None:
    # condition 22: a solo vault
    v, bare = team_repo(mode="no")
    head = commit(v, "two")
    r = plain(v)
    ok(
        "C22-a-solo-vault-gets-no-setting-and-no-refusal",
        r.returncode == 0 and setting(v) == "" and tip(bare, "main") == head and "stratum:" not in r.stderr,
        (r.stderr, setting(v)),
    )


def c13_lead() -> None:
    # condition 13: the founding push
    v, bare = team_repo(user="alice", main=False)
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    ok(
        "C13a-the-lead-founds-main",
        r.returncode == 0
        and "refs/heads/main" in remote_refs(bare)
        and "default branch" in r.stderr
        and "founds main" in r.stderr,
        r.stderr,
    )


def c13_member() -> None:
    v, bare = team_repo(main=False)
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    ok(
        "C13b-a-member-does-not-and-the-lead-is-named",
        r.returncode != 0 and "alice" in r.stderr and "refs/heads/main" not in remote_refs(bare),
        r.stderr,
    )


def c13_master(who: str) -> None:
    v, bare = team_repo(user=who, main=False)
    r = mine(v, "push", "-q", "origin", "HEAD:master")
    refused = r.returncode != 0 and "refs/heads/master" not in remote_refs(bare)
    ok(f"C13c-master-is-refused-for-{who}", refused, r.stderr)


# condition 16: main is there
def c16(who: str) -> None:
    v, bare = team_repo(user=who)
    base = tip(bare, "main")
    commit(v, "two")
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    ok(f"C16-an-existing-main-is-refused-for-{who}", r.returncode != 0 and tip(bare, "main") == base, r.stderr)


# condition 15: one reader of the user, in the hook and in the scripts
TABLE = (
    ("plain", "bob", "bob"),
    ("backticks-and-capitals", "`Bob`", "bob"),
    ("ask", "(ask)", ""),
    ("none", "none", ""),
    ("a-space", "Bob Smith", ""),
    ("only-in-owner-md", None, ""),
)


def c15(row: str, written: str | None, user: str) -> None:
    lead = user or (written or "carol").strip("`").lower()
    extra = "- github user (your GitHub user name): carol\n" if written is None else ""
    v, bare = hooked("yes", lead, written, extra)
    r = mine(v, "push", "-q", "origin", "HEAD:member/probe")
    got = setting(v)
    read = V.github_user(v)
    ok(
        f"C15-{row}-the-hook-and-the-scripts-take-the-same-user",
        got == (own_form(user) if user else "") and (read == user if user or " " not in read else True),
        (got, read, r.stderr),
    )
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    ok(
        f"C15-{row}-founds-main-only-with-a-user",
        (r.returncode == 0) == bool(user) and ("refs/heads/main" in remote_refs(bare)) == bool(user),
        r.stderr,
    )


def c15_no_user_and_no_lead() -> None:
    v, bare = hooked("yes", "none", None)
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    ok(
        "C15-no-user-and-no-lead-founds-nothing-and-the-line-says-where",
        r.returncode != 0
        and "github user" in r.stderr
        and IGNORE_LOCAL in r.stderr
        and "refs/heads/main" not in remote_refs(bare),
        r.stderr,
    )


# ---- T-5: team_mode.py enable and status ----------------------------------------------------------------------
TM = HERE / "team_mode.py"


def t5_script() -> None:
    ok("T5-0-the-script-exists", TM.is_file(), str(TM))


def t5_help() -> None:
    h = run([sys.executable, str(TM), "--help"])
    ok(
        "T5-1-help-says-it-is-the-leads-command-and-names-both-verbs",
        h.returncode == 0 and "lead" in h.stdout.lower() and "enable" in h.stdout and "status" in h.stdout,
        h.stdout[:300],
    )


def t5_enable() -> None:
    v = vault("no", "none", None)
    before = (v / ".gitignore").read_text(encoding="utf-8")
    r = run([sys.executable, str(TM), "--vault", str(v), "enable"])
    after = (v / ".gitignore").read_text(encoding="utf-8")
    added = [x for x in after.splitlines() if x not in before.splitlines()]
    ok("T5-2-enable-exits-0", r.returncode == 0, r.stderr[-300:] + r.stdout[-300:])
    ok(
        "T5-3-gitignore-gets-exactly-the-new-lines-and-keeps-the-old-ones",
        after.startswith(before) and sorted(added) == sorted([IGNORE_LOCAL, *IGNORE_DEVICE, IGNORE_WATCH]),
        added,
    )
    tracked = git(v, "ls-files").stdout.split()
    ok("T5-4-the-two-device-files-leave-the-index", not any(f in tracked for f in IGNORE_DEVICE), tracked)
    ok("T5-5-the-files-stay-on-disk", all((v / f).is_file() for f in IGNORE_DEVICE), "")
    ok(
        "T5-6-owner-md-says-team-mode-yes",
        re.search(r"^- team mode\b[^\n]*: yes$", (v / "AI-Agent/owner.md").read_text(encoding="utf-8"), re.M)
        is not None,
        "",
    )
    loc = v / IGNORE_LOCAL
    ok(
        "T5-7-owner-local-md-is-created-from-the-example",
        loc.is_file() and "github user" in loc.read_text(encoding="utf-8"),
        "",
    )
    own = (v / "AI-Agent/owner.md").read_text(encoding="utf-8")
    ok(
        "T5-7a-the-leads-answers-move-to-owner-local-md-and-owner-md-asks-again",
        "name (what should I call you?): (ask)" in own
        and re.search(r"^- name[^\n]*: Lead$", loc.read_text(encoding="utf-8"), re.M),
        loc.read_text(encoding="utf-8")[-300:],
    )
    ok("T5-8-it-prints-what-to-commit", "git commit" in r.stdout and ".gitignore" in r.stdout, r.stdout[-500:])
    snap = {p: p.read_bytes() for p in v.rglob("*") if p.is_file() and ".git/" not in str(p)}
    idx = git(v, "ls-files", "-s").stdout
    r2 = run([sys.executable, str(TM), "--vault", str(v), "enable"])
    snap2 = {p: p.read_bytes() for p in v.rglob("*") if p.is_file() and ".git/" not in str(p)}
    ok(
        "T5-9-a-second-run-changes-nothing",
        r2.returncode == 0 and snap == snap2 and idx == git(v, "ls-files", "-s").stdout,
        r2.stdout[-300:],
    )
    s = run([sys.executable, str(TM), "--vault", str(v), "status"])
    ok("T5-10-status-reports-the-state", s.returncode == 0 and "team mode: yes" in s.stdout, s.stdout[-300:])


def t5_solo_status() -> None:
    s0 = vault("no", "none", None)
    s = run([sys.executable, str(TM), "--vault", str(s0), "status"])
    ok(
        "T5-11-status-on-a-solo-vault-says-no-and-changes-nothing",
        s.returncode == 0 and "team mode: no" in s.stdout and git(s0, "status", "--porcelain").stdout == "",
        s.stdout[-300:],
    )


def t5_gitignore() -> None:
    # The start text is the test's own: the vault this runs in may be in team mode, and its .gitignore is the member's
    # to edit. That the shipped .gitignore holds these two lines is asked in the build (export_release-tests.py R19d).
    start = [".venv/", IGNORE_LOCAL, IGNORE_WATCH]
    v = vault("no", "none", "bob", gitignore="\n".join(start) + "\n")
    run([sys.executable, str(TM), "--vault", str(v), "enable"])
    after = (v / ".gitignore").read_text(encoding="utf-8").splitlines()
    ok(
        "T5-12-a-gitignore-with-owner-local-and-the-watch-line-gets-only-the-two-logs",
        after[: len(start)] == start and sorted(after[len(start) :]) == sorted(IGNORE_DEVICE),
        after,
    )


def t5_no_team_lines() -> None:
    # an old vault with no team lines gets them, and a vault outside git is refused
    v = vault("no", "none", None)
    (v / "AI-Agent/owner.md").write_text(
        owner_text().replace(TEAM_LINES.format(mode="no", lead="none"), ""), encoding="utf-8"
    )
    r = run([sys.executable, str(TM), "--vault", str(v), "enable"])
    txt = (v / "AI-Agent/owner.md").read_text(encoding="utf-8")
    ok(
        "T5-13-an-owner-md-without-the-line-gets-it",
        r.returncode == 0 and re.search(r"^- team mode\b[^\n]*: yes$", txt, re.M) is not None,
        txt[-300:],
    )


def t5_no_repository() -> None:
    nog = Path(mkd(prefix="tm-nogit-"))
    (nog / "AI-Agent").mkdir()
    (nog / "AI-Agent/owner.md").write_text(owner_text(), encoding="utf-8")
    r = run([sys.executable, str(TM), "--vault", str(nog), "enable"])
    ok(
        "T5-14-a-folder-that-is-not-a-git-repository-is-refused-and-unchanged",
        r.returncode == 2
        and re.search(r"^- team mode\b[^\n]*: no$", (nog / "AI-Agent/owner.md").read_text(encoding="utf-8"), re.M),
        r.stderr[-200:],
    )


# ---- T-5: the audit gives no error when the injection log is not kept -----------------------------------------------


def audit_copy(mode: str) -> Path:
    """A fresh copy of the checkout's AI-Agent folder with the injection log removed (a team clone after `enable`)."""
    t = Path(mkd(prefix="tm-audit-"))
    shutil.copytree(
        ROOT / "AI-Agent",
        t / "AI-Agent",
        ignore=shutil.ignore_patterns(
            "scratch", "pylib", "*.sqlite3", "legacy.jsonl", "__pycache__", "release-overlay"
        ),
    )
    shutil.copy(ROOT / "AGENTS.md", t / "AGENTS.md")
    txt = (t / "AI-Agent/owner.md").read_text(encoding="utf-8")
    txt = (
        re.sub(r"(?m)^- team mode\b[^\n]*$", f"- team mode (a team shares this vault, yes or no): {mode}", txt)
        if "team mode" in txt
        else txt + f"- team mode (a team shares this vault, yes or no): {mode}\n"
    )
    (t / "AI-Agent/owner.md").write_text(txt, encoding="utf-8")
    (t / "AI-Agent/state/injection-log.jsonl").unlink(missing_ok=True)
    git(t, "init", "-q")
    return t


def audit_errors(t: Path) -> list:
    r = run(
        [sys.executable, str(t / "AI-Agent/scripts/audit.py"), "--check", "g06,inj", "--min", "error", "--no-cache"],
        cwd=t,
        VAULT=t,
    )
    return [ln for ln in r.stdout.splitlines() if ln.startswith("error\t")]


def t5_audit_team() -> None:
    t = audit_copy("yes")
    errs = audit_errors(t)
    ok("T5-15-team-mode-g06-and-inj-give-no-error-without-the-log", errs == [], errs)


def t5_audit_solo() -> None:
    t = audit_copy("no")
    errs = audit_errors(t)
    ok("T5-16-solo-vault-still-errors-on-a-missing-log", any("G06-injection-log-missing" in e for e in errs), errs)


# ---- T-6: the pre-commit warning on a rule file staged by someone who is not the lead --------------------------------


PRE_COMMIT = PRIVACY.release_hook(ROOT, "pre-commit").file or HOOKS / "pre-commit"


def commit_line(script: Path = TM) -> str:
    """The step of team_mode.py in the hook: its line, and those that read its exit code, up to the next remark."""
    hook = PRE_COMMIT.read_text(encoding="utf-8").splitlines()
    at = [i for i, ln in enumerate(hook) if "team_mode.py" in ln and "check-staged" in ln and not ln.startswith("#")]
    assert len(at) == 1, at
    step = [hook[at[0]].replace(" AI-Agent/scripts/team_mode.py", " " + shlex.quote(str(script)))]
    for ln in hook[at[0] + 1 :]:
        if ln.startswith("#"):
            break
        step.append(ln)
    return "\n".join(step)


def staged_commit(mode: str, lead: str, user: str | None, files: dict) -> tuple:
    v = vault(mode, lead, user)
    hook = v / ".git/hooks/pre-commit"
    hook.write_text(
        '#!/bin/sh\ncd "$(git rev-parse --show-toplevel)" || exit 1\nVAULT="$PWD"; export VAULT\n'
        + f'PY="{sys.executable}"\n'
        + commit_line()
        + "\nexit 0\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    for rel, body in files.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text(body, encoding="utf-8")
    git(v, "add", "-A", "-f")
    head = git(v, "rev-parse", "HEAD").stdout
    r = git(v, "commit", "-q", "-m", "x")
    moved = git(v, "rev-parse", "HEAD").stdout != head
    return r.returncode, moved, [ln for ln in (r.stdout + r.stderr).splitlines() if ln.startswith("[team-mode] warn")]


def wired() -> bool:
    needs("pre-commit")
    return any("team_mode.py" in ln for ln in PRE_COMMIT.read_text(encoding="utf-8").splitlines())


def t6_member() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit("yes", "alice", "bob", {"AGENTS.md": "# changed\n"})
    ok(
        "T6-1-a-non-lead-staging-AGENTS-md-gets-one-warning-and-the-commit-passes",
        rc == 0 and moved and len(w) == 1 and "AGENTS.md" in w[0] and "alice" in w[0],
        w,
    )


def t6_lead() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit("yes", "alice", "alice", {"AGENTS.md": "# changed\n"})
    ok("T6-2-the-lead-gets-no-warning", rc == 0 and moved and w == [], w)


def t6_solo() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit("no", "none", "bob", {"AGENTS.md": "# changed\n"})
    ok("T6-3-solo-mode-gets-no-warning", rc == 0 and moved and w == [], w)


def t6_rule_files() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit(
        "yes",
        "alice",
        "bob",
        {
            "AI-Agent/skills/x/SKILL.md": "s\n",
            ".github/workflows/a.yml": "a\n",
            "AI-Agent/rules.md": "r\n",
            "AI-Agent/team-mode.md": "t\n",
            "AI-Agent/owner.md": owner_text("yes", "alice") + "\n",
        },
    )
    ok(
        "T6-4-skills-github-rules-and-owner-md-count-as-rule-files",
        rc == 0
        and len(w) == 1
        and all(
            x in w[0]
            for x in (
                "AI-Agent/skills/x/SKILL.md",
                ".github/workflows/a.yml",
                "AI-Agent/rules.md",
                "AI-Agent/team-mode.md",
                "AI-Agent/owner.md",
            )
        ),
        w,
    )


def t6_ordinary_note() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit("yes", "alice", "bob", {"02-Areas/a.md": "a\n"})
    ok("T6-5-an-ordinary-note-gets-no-warning", rc == 0 and moved and w == [], w)


def t6_letter_case() -> None:
    if not wired():
        return
    rc, moved, w = staged_commit("yes", "Alice", "alice", {"AGENTS.md": "# changed\n"})
    ok("T6-6-the-comparison-ignores-case", rc == 0 and w == [], w)


NEUTRAL = ("Stratum user", "stratum-user@vault.invalid")  # what setup fills in
OTHER = ("Eve", "5+eve-elm@users.noreply.github.com")
SAID = "stratum.identitySaid"


def scripts_with(who_changed: str | None) -> Path:
    """A folder with team_mode.py and what it needs, and who_changed.py with this text (None: without it)."""
    d = Path(mkd(prefix="tm-scripts-"))
    for name in ("team_mode.py", "owner_settings.py", "vault_remotes.py"):
        shutil.copy(HERE / name, d / name)
    if who_changed is not None:
        (d / "who_changed.py").write_text(who_changed, encoding="utf-8")
    return d


class Saver:
    """A vault with an `origin` on GitHub, whose saves run the hook's own step of team_mode.py."""

    def __init__(self, mode: str, who: tuple, scripts: Path = HERE, user: str = "bob") -> None:
        self.v = v = vault(mode, "alice" if mode == "yes" else "none", user)
        self.git("remote", "add", "origin", "git@github.com:oak-team/vault.git")
        self.be(*who)
        hook = v / ".git/hooks/pre-commit"
        hook.write_text(
            '#!/bin/sh\ncd "$(git rev-parse --show-toplevel)" || exit 1\nVAULT="$PWD"; export VAULT\n'
            f'PY="{sys.executable}"\n{commit_line(scripts / "team_mode.py")}\nexit 0\n',
            encoding="utf-8",
        )
        hook.chmod(0o755)

    def git(self, *a: str, **env: object) -> subprocess.CompletedProcess:
        """git with the member's own settings, and none of this computer's."""
        clean = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        return run(["git", "-C", str(self.v), *a], **{**clean, **env})

    def be(self, name: str, address: str) -> None:
        self.git("config", "user.name", name)
        self.git("config", "user.email", address)

    def save(self, rel: str = "note.md", **env: object) -> tuple:
        """(whether there is a new version, the lines that the save printed)"""
        with open(self.v / rel, "a", encoding="utf-8") as f:
            f.write("more\n")
        self.git("add", "-f", rel)
        head = self.git("rev-parse", "HEAD").stdout
        r = self.git("commit", "-q", "-m", "x", **env)
        return self.git("rev-parse", "HEAD").stdout != head, (r.stdout + r.stderr).splitlines()

    def said(self) -> list:
        return self.git("config", "--local", "--get-all", SAID).stdout.split()


def t95_member() -> None:
    """In a team the step also judges the name of the save (SHW-T95)."""
    if not wired():
        return
    s = Saver("yes", NEUTRAL)
    (saved, first), (again, second) = s.save(), s.save()
    ok(
        "T95-1-the-neutral-name-gets-one-line-once",
        saved and again and len(first) == 1 and "carry no account" in first[0] and second == [],
        (first, second),
    )
    s.be(*OTHER)
    saved, lines = s.save("AGENTS.md")
    ok(
        "T95-2-beside-the-warning-on-rule-files",
        saved and len(lines) == 2 and sum("[team-mode] warn" in x for x in lines) == 1
        and sum("names another login" in x for x in lines) == 1,
        lines,
    )  # fmt: skip


def t95_backup_of_the_plugin() -> None:
    if not wired():
        return
    s = Saver("yes", NEUTRAL)
    got = s.save(OBSIDIAN_GIT="1")
    ok("T95-3-the-plugins-save-says-and-remembers-nothing", got == (True, []) and not s.said(), (got, s.said()))
    ok("T95-4-the-next-save-has-the-line", len(s.save()[1]) == 1 and len(s.said()) == 1, s.said())


def t95_one_person() -> None:
    """A vault of one person: no line, no memory, and who_changed.py is not even loaded (condition 24)."""
    if not wired():
        return
    for who in (NEUTRAL, OTHER, ("Your Name", "you@example.com")):
        s = Saver("no", who)
        got = s.save()
        ok(f"T95-5-one-person-saves-as-before-{who[0]}", got == (True, []) and not s.said(), (got, s.said()))
    for mode, loaded in (("no", False), ("yes", True)):
        mark = Path(mkd(prefix="tm-mark-")) / "loaded"
        scripts = scripts_with(f"open({str(mark)!r}, 'w').close()\ndef before_save(root):\n    return 0\n")
        got = Saver(mode, NEUTRAL, scripts).save()
        ok(f"T95-6-team-mode-{mode}-loads-the-judgement-{loaded}", got == (True, []) and mark.exists() == loaded, got)


def t95_broken() -> None:
    if not wired():
        return
    for name, text in (
        ("missing", None),
        ("no-python", "this is no Python\n"),
        ("fails", "def before_save(root):\n    raise ValueError('x')\n"),
        ("older", "x = 1\n"),
    ):
        saved, lines = Saver("yes", NEUTRAL, scripts_with(text)).save("AGENTS.md")
        ok(
            f"T95-7-{name}-gives-one-warning-and-stops-no-save",
            saved and len(lines) == 2 and sum("who_changed.py" in x and "warning" in x for x in lines) == 1
            and sum("rule files" in x for x in lines) == 1,
            lines,
        )  # fmt: skip


def t95_stop() -> None:
    """The one switch of who_changed.py turns the line into a stop, and the hook hands it on."""
    if not wired():
        return
    text = (HERE / "who_changed.py").read_text(encoding="utf-8")
    scripts = scripts_with(text.replace("\nSTOPS_A_SAVE = False\n", "\nSTOPS_A_SAVE = True\n"))
    s = Saver("yes", NEUTRAL, scripts)
    got = [s.save(), s.save()]
    ok(
        "T95-8-a-stop-refuses-each-save",
        all(not saved and len(lines) == 1 and lines[0].startswith("refused:") for saved, lines in got),
        got,
    )
    s.be("Bob", "7+bob@users.noreply.github.com")
    ok("T95-9-and-lets-a-right-name-through", s.save() == (True, []))
    s = Saver("no", NEUTRAL, scripts)
    ok("T95-10-and-stops-nobody-who-works-alone", s.save() == (True, []))


def t95_enable() -> None:
    """The lead settles the name before the commit that turns team mode on."""
    if not wired():
        return
    line = "who_changed.py --identity"
    for name, who, wanted in (("neutral", NEUTRAL, 1), ("account", ("Alice", "7+alice@users.noreply.github.com"), 0)):
        s = Saver("no", who, user=None)
        env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_SSH_COMMAND": "false"}
        r = run([sys.executable, str(TM), "--vault", str(s.v), "enable", "--lead", "alice"], **env)
        told = r.stdout.splitlines()
        at = [i for i, x in enumerate(told) if line in x]
        commit = next((i for i, x in enumerate(told) if "git commit" in x), -1)
        first = len(at) == wanted and all(i < commit for i in at)
        ok(f"T95-11-enable-with-the-{name}-name", r.returncode == 0 and first, r.stdout + r.stderr)
        mine = (s.v / IGNORE_LOCAL).read_text(encoding="utf-8")
        question = re.search(r"^- identity_check \(.*\): \(ask\)$", mine, re.M)
        ok(f"T95-12-{name}-the-leads-file-has-the-question", question, mine)


def t6_wired() -> None:
    if wired():
        return
    ok("T6-0-team_mode-is-wired-into-the-overlay-pre-commit", False, "no team_mode.py line in the hook")


# ---- T-7: setup.sh reads core.hooksPath back ------------------------------------------------------------------


def setup_run(config_env: dict) -> tuple:
    """setup.sh in a copy with a stub uv and a .venv whose python is this interpreter; only the hooks step matters."""
    d = Path(mkd(prefix="tm-setup-"))
    shutil.copy(ROOT / "setup.sh", d / "setup.sh")
    (d / "uv.lock").write_text("lock\n", encoding="utf-8")
    shutil.copytree(ROOT / "src", d / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (d / ".githooks").mkdir()
    (d / "AI-Agent/scripts").mkdir(parents=True)
    git(d, "init", "-q")
    stub = d / "stubbin"
    stub.mkdir()
    (stub / "uv").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    py = d / ".venv/bin/python"
    py.parent.mkdir(parents=True)
    py.write_text(
        f'#!/bin/sh\nPYTHONPATH="{d}/src:$PYTHONPATH" exec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8"
    )
    py.chmod(0o755)
    (stub / "uv").chmod(0o755)
    return run(["sh", str(d / "setup.sh")], cwd=d, PATH=f"{stub}:{os.environ['PATH']}", **config_env), d


def t7_normal() -> None:
    if os.name == "nt":
        CASE.skipped.append("SKIP T7-1: on Windows setup.cmd sets the vault up, and setup.sh stops (SHW-T24)")
        return
    r, d = setup_run({})
    rb = git(d, "config", "core.hooksPath").stdout.strip()
    ok(
        "T7-1-a-normal-setup-sets-the-hooks-path-and-prints-no-warning",
        r.returncode == 0 and rb == ".githooks" and "commit check is off" not in r.stderr + r.stdout,
        (r.returncode, rb, r.stderr[-300:]),
    )


def t7_other_path() -> None:
    if os.name == "nt":
        CASE.skipped.append("SKIP T7-2: on Windows setup.cmd sets the vault up, and setup.sh stops (SHW-T24)")
        return
    r, d = setup_run(
        {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/elsewhere"}
    )
    msg = [ln for ln in (r.stderr + r.stdout).splitlines() if "commit check is off" in ln]
    ok(
        "T7-2-a-hooks-path-that-wins-elsewhere-prints-one-warning-and-setup-finishes",
        r.returncode == 0 and len(msg) == 1 and "core.hooksPath" in msg[0] and "setup: done" in r.stdout,
        (r.returncode, msg, r.stderr[-300:]),
    )


# ---- export: the release ships the pieces ---------------------------------------------------------------------------


def export() -> None:
    if not (HERE / "export_release.py").is_file() or not OVERLAY.is_dir():  # the export runs from the mother vault
        return
    out = Path(mkd(prefix="tm-export-")) / "rel"
    r = run([sys.executable, str(HERE / "export_release.py"), "--write", "--out", str(out)], VAULT=ROOT)
    ok("E-1-export-write-is-clean", r.returncode == 0, (r.stdout + r.stderr)[-300:])
    for rel in (
        "AI-Agent/owner.local.example.md",
        "AI-Agent/scripts/team_mode.py",
        "AI-Agent/scripts/team_mode-tests.py",
    ):
        ok(f"E-2-ships-{rel}", (out / rel).is_file(), rel)
    hook = out / ".githooks/pre-push"
    ok(
        "E-3-the-pre-push-hook-holds-the-team-check",
        hook.is_file() and "refs/heads/main" in hook.read_text(encoding="utf-8"),
        "",
    )
    gi = (out / ".gitignore").read_text(encoding="utf-8").splitlines() if (out / ".gitignore").is_file() else []
    ok("E-4-the-release-gitignore-ignores-owner-local-md", IGNORE_LOCAL in gi, "")
    own = (out / "AI-Agent/owner.md").read_text(encoding="utf-8") if (out / "AI-Agent/owner.md").is_file() else ""
    ok(
        "E-5-the-release-owner-md-has-the-two-team-lines-with-defaults",
        "(a team shares this vault, yes or no): no" in own and "(the lead's GitHub user, or none): none" in own,
        own[-300:],
    )
    ok(
        "E-6-the-release-owner-md-is-no-team-mode-by-default",
        not re.search(r"^- team mode\b[^\n]*: yes", own, re.M),
        "",
    )
    ag = (out / "AGENTS.md").read_text(encoding="utf-8") if (out / "AGENTS.md").is_file() else ""
    tm = (
        (out / "AI-Agent/team-mode.md").read_text(encoding="utf-8") if (out / "AI-Agent/team-mode.md").is_file() else ""
    )
    ok(
        "E-7-agents-md-points-to-the-team-rules-and-the-file-ships-them",
        "## Team mode" in ag and "AI-Agent/team-mode.md" in ag and "member/<github user>" in tm and "--theirs" in tm,
        "",
    )
    gs = (out / "GETTING-STARTED.md").read_text(encoding="utf-8") if (out / "GETTING-STARTED.md").is_file() else ""
    ok(
        "E-8-getting-started-has-the-team-section",
        "Sharing a vault with a team" in gs and "team_mode.py enable" in gs,
        "",
    )


# ---- enable and status say how main is founded and where a plain push goes (SHW-T06 step 6) -----------------------
FOUNDS = "the lead runs this once, not the agent"


def tm(v: Path, *a: str) -> subprocess.CompletedProcess:
    return run([sys.executable, str(TM), "--vault", str(v), *a], **OWN)


def local_user(v: Path) -> str:
    m = re.search(r"^- github user[^:\n]*: (.*)$", (v / IGNORE_LOCAL).read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def snapshot(v: Path) -> tuple:
    files = {str(p): p.read_bytes() for p in v.rglob("*") if p.is_file() and ".git/" not in str(p)}
    return files, mine(v, "config", "--list", "--local").stdout, mine(v, "ls-files", "-s").stdout


def c14() -> None:
    # condition 14: the lead who follows the tool is the lead for the hook
    v, bare = hooked("no", "none", "(ask)")
    r = tm(v, "enable", "--lead", "Alice")
    said = r.stdout
    ok(
        "C14a-enable-writes-the-lead-as-the-local-github-user",
        local_user(v) == "alice",
        (local_user(v), said, r.stderr),
    )
    mine(v, "add", ".gitignore", "AI-Agent/owner.md")
    mine(v, "commit", "-q", "-m", "team mode: on", "--no-verify")
    r = mine(v, "push", "-q", "origin", "HEAD:main")
    founded = r.returncode == 0 and "refs/heads/main" in remote_refs(bare)
    ok("C14b-and-the-printed-founding-push-succeeds", founded, r.stderr)
    ok(
        "C23a-with-no-main-enable-prints-the-founding-command-and-its-words",
        "git push origin HEAD:main" in said and FOUNDS in said and "HEAD:member/" not in said,
        said,
    )


def c14_user_stays() -> None:
    v, bare = hooked("no", "none", "bob")
    tm(v, "enable", "--lead", "alice")
    ok("C14c-a-github-user-that-is-set-stays", local_user(v) == "bob", local_user(v))


def c23_main() -> None:
    v, bare = team_repo(mode="no", user="(ask)")
    r = tm(v, "enable", "--lead", "alice")
    ok(
        "C23b-with-a-main-enable-prints-the-member-push",
        "git push origin HEAD:member/alice" in r.stdout and "HEAD:main" not in r.stdout,
        r.stdout,
    )


def c23_exact_name() -> None:
    v, bare = team_repo(mode="no", user="ann-lee")
    mine(v, "push", "-q", "--no-verify", "origin", "HEAD:member/Ann-Lee")
    mine(v, "fetch", "-q", "origin")
    r = tm(v, "enable", "--lead", "ann-lee")
    ok(
        "C23d-enable-prints-the-member-branch-as-origin-spells-it",
        "git push origin HEAD:member/Ann-Lee " in r.stdout and "member/ann-lee" not in r.stdout,
        r.stdout,
    )


def c23_origin_gone() -> None:
    v, bare = team_repo(mode="no", user="(ask)", main=False)
    mine(v, "remote", "set-url", "origin", str(bare) + "-gone")
    r = tm(v, "enable", "--lead", "alice")
    ok(
        "C23c-when-origin-cannot-be-asked-enable-prints-both-with-their-condition",
        all(x in r.stdout for x in ("has none", "git push origin HEAD:main", FOUNDS, "If it has", "HEAD:member/alice")),
        r.stdout,
    )


def c23_status_no_main() -> None:
    # condition 23: status
    v, bare = team_repo(main=False)
    before = snapshot(v)
    r = tm(v, "status")
    ok(
        "C23d-status-says-main-is-missing-and-the-plain-push-is-not-set",
        "origin main: missing" in r.stdout and "plain git push: no setting" in r.stdout and snapshot(v) == before,
        r.stdout,
    )


def c23_status() -> None:
    v, bare = team_repo()
    mine(v, "push", "-q", "origin", "HEAD:member/bob")
    before = snapshot(v)
    r = tm(v, "status")
    ok(
        "C23e-status-says-main-is-present-and-where-a-plain-push-goes",
        "origin main: present" in r.stdout
        and "plain git push: sends main to member/bob\n" in r.stdout
        and "fix:" not in r.stdout
        and snapshot(v) == before,
        r.stdout,
    )
    mine(v, "remote", "set-url", "origin", str(bare) + "-gone")
    r = tm(v, "status")
    ok("C23f-status-says-unknown-when-origin-does-not-answer", "origin main: unknown" in r.stdout, r.stdout)
    set_user(v, "carol")
    before = snapshot(v)
    r = tm(v, "status")
    ok(
        "C23g-a-changed-user-is-a-mismatch-with-the-command-that-fixes-it",
        "member/bob" in r.stdout
        and "carol" in r.stdout
        and "git config remote.origin.push refs/heads/main:refs/heads/member/carol" in r.stdout
        and snapshot(v) == before,
        r.stdout,
    )
    (v / "AI-Agent/owner.md").write_text(owner_text("no"), encoding="utf-8")
    before = snapshot(v)
    r = tm(v, "status")
    ok(
        "C23h-team-mode-off-is-a-mismatch-with-the-command-that-removes-it",
        "team mode is off" in r.stdout
        and "git config --unset remote.origin.push" in r.stdout
        and snapshot(v) == before,
        r.stdout,
    )
    mine(v, "config", "remote.origin.push", "refs/heads/main:refs/heads/backup")
    r = tm(v, "status")
    ok(
        "C23i-a-value-of-another-form-is-named-as-the-members-own",
        "refs/heads/main:refs/heads/backup" in r.stdout and "your own setting" in r.stdout and "fix:" not in r.stdout,
        r.stdout,
    )


LEAD_AR = "".join(chr(c) for c in (0x627, 0x644, 0x642, 0x627, 0x626, 0x62F))  # the Arabic word for «the lead»
# ---- S19d: the HALT wording names the lead in team mode (a release keeps state files add-only: checked at source) --


def s19d() -> None:
    if not OVERLAY.is_dir():  # the live checkout keeps its own copies (the README is in Arabic)
        return
    live = ROOT / "AI-Agent/state"
    for n in ("README.md", "kill-switch-state.json"):
        ok(
            f"S19d-halt-wording-overlay-{n}-names-the-lead",
            "lead" in (OVERLAY / "AI-Agent/state" / n).read_text(encoding="utf-8"),
            n,
        )
    ok(
        "S19d-halt-wording-live-copies-name-the-lead",
        "lead" in (live / "kill-switch-state.json").read_text(encoding="utf-8")
        and LEAD_AR in (live / "README.md").read_text(encoding="utf-8"),
        "",
    )


def each(fn: Callable, rows: Iterable) -> list:
    """One case for each row, under the name of the row."""
    return [(f"{fn.__name__}-{row[0]}", fn, tuple(row)) for row in rows]


def one(*fns: Callable) -> list:
    return [(fn.__name__, fn, ()) for fn in fns]


# (name, function, arguments), in the order of the lines
CASES = (
    *one(
        t2_reader,
        t2_values,
        t2_no_own_parser,
        t2_ledger_reads_it,
        t2_writer_id,
        t3_member,
        t3_no_user,
        t126_nobodys_branch,
        t3_solo,
        t3_other_hint,
        t3_lead,
        t3_project_remote,
        t3_before_the_marker,
        t51,
        t61_a_backup_of_the_plugin,
        c17,
        c18,
        c19_other_value,
        c19_no_user,
        c19_other_branch,
        w1_w2,
        w2_member_branch,
        w3_other_value,
        w3_team_mode_off,
        g9,
        c20_no_member_branch,
        c20_exact_name,
        c21_other_user,
        c21_team_mode_off,
        c22,
        c13_lead,
        c13_member,
    ),
    *each(c13_master, (("alice",), ("bob",))),
    *each(c16, (("alice",), ("bob",))),
    *each(c15, TABLE),
    *one(
        c15_no_user_and_no_lead,
        t5_script,
        t5_help,
        t5_enable,
        t5_solo_status,
        t5_gitignore,
        t5_no_team_lines,
        t5_no_repository,
        t5_audit_team,
        t5_audit_solo,
        t6_member,
        t6_lead,
        t6_solo,
        t6_rule_files,
        t6_ordinary_note,
        t6_letter_case,
        t6_wired,
        t95_member,
        t95_backup_of_the_plugin,
        t95_one_person,
        t95_broken,
        t95_stop,
        t95_enable,
        t7_normal,
        t7_other_path,
        export,
        c14,
        c14_user_stays,
        c23_main,
        c23_exact_name,
        c23_origin_gone,
        c23_status_no_main,
        c23_status,
        s19d,
    ),
)
ALONE = {"t2_writer_id"}  # it takes a value out of os.environ
LONG = {"export"}  # it builds a release: it starts first, so that the others run beside it


def collect(fn: Callable, args: tuple, results: list, skipped: list) -> None:
    CASE.results, CASE.skipped, CASE.hook = results, skipped, ""
    fn(*args)


def run_cases(cases: list, workers: int) -> dict:
    """{name: (results, skipped)}. A case that ends with an exception of any kind is a failure with its name."""
    out: dict = {name: ([], []) for name, _, _ in cases}
    with ThreadPoolExecutor(workers) as pool:
        jobs = {name: pool.submit(collect, fn, args, *out[name]) for name, fn, args in cases}
    for name, job in jobs.items():
        e = job.exception()
        if e is not None:
            out[name][0].append((f"{name.upper()}-ran", False, f"{type(e).__name__}: {e}"))
    return out


def leak_check() -> int:
    scratch = tempfile.mkdtemp(prefix="tm-leakcheck-")
    try:
        env = {**os.environ, "TMPDIR": scratch}
        r = subprocess.run([sys.executable, str(Path(__file__).resolve())], env=env, check=False)
        left = sorted(os.listdir(scratch))
        print(f"LEAK-CHECK suite exit {r.returncode}, left behind: {left}")
        return 1 if left or r.returncode else 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def main() -> int:
    if "--leak-check" in sys.argv:
        return leak_check()
    side_by_side = [c for c in CASES if c[0] not in ALONE]
    done = run_cases(sorted(side_by_side, key=lambda c: c[0] not in LONG), 4)
    done |= run_cases([c for c in CASES if c[0] in ALONE], 1)
    for name, _, _ in CASES:
        R.extend(done[name][0])
        SKIPPED.extend(done[name][1])
    failed = [r for r in R if not r[1]]
    for name, _, got in failed:
        print(f"FAIL {name}: {str(got)[:400]}")
    if any(PRIVACY.release_hook(ROOT, n).how == "unlisted" for n in ("pre-commit", "pre-push", PRIVACY.LIBRARY)):
        print(PRIVACY.NOT_OF_RELEASE)
    print("".join(f"{line}\n" for line in SKIPPED) + f"TEAM-MODE-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
