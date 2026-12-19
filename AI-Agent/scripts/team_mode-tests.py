# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for team mode (S19b: T-2 owner.local.md, T-3 member branches and the pre-push guard, T-5 device logs
out of git, T-6 the lead's rule files, T-7 the setup check). Every case builds its own temporary repository; every
git call runs without GIT_*. The pre-push and pre-commit cases run the very hook files of the release overlay.
Usage: team_mode-tests [--leak-check]  (the flag runs the suite with its own TMPDIR; fails if anything is left)"""

import atexit
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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

scrub_git_env()
if "--leak-check" in sys.argv:
    scratch = tempfile.mkdtemp(prefix="tm-leakcheck-")
    try:
        env = {**os.environ, "TMPDIR": scratch}
        r = subprocess.run([sys.executable, str(Path(__file__).resolve())], env=env, check=False)
        left = sorted(os.listdir(scratch))
        print(f"LEAK-CHECK suite exit {r.returncode}, left behind: {left}")
        sys.exit(1 if left or r.returncode else 0)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
TEAM_LINES = (
    "- team mode (a team shares this vault, yes or no): {mode}\n- team lead (the lead's GitHub user, or none): {lead}\n"
)
IGNORE_LOCAL = "AI-Agent/owner.local.md"
IGNORE_DEVICE = ("AI-Agent/last-runs.md", "AI-Agent/state/injection-log.jsonl")
IGNORE_WATCH = "AI-Agent/state/team-watch.json"


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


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
ok("T2-1-owner-settings-has-the-one-reader", callable(ov) and callable(ots), "owner_value/team_mode_on missing")
if callable(ov) and callable(ots):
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

# no script keeps its own owner.md parser: the readers go through _vaultlib.owner_value (the files that move the
# settings file as a file, and the one that only lists its path, are the exceptions)
EXEMPT = {"_vaultlib.py", "owner_settings.py", "export_release.py", "upgrade_core.py", "datastore.py", "team_mode.py"}
left = []
for p in sorted(HERE.glob("*.py")):
    if p.name.endswith("-tests.py") or p.name in EXEMPT:
        continue
    text = p.read_text(encoding="utf-8")
    if re.search(r"[\"'](?:[\w.-]+/)*owner\.md[\"']", text):
        left.append(p.name)
ok("T2-12-no-script-reads-owner-md-by-its-own-parser", not left, left)
dl = (ROOT / "AI-Agent/schema/decision_ledger.py").read_text(encoding="utf-8")
ok("T2-13-writer-id-reads-the-local-github-user-first", "owner_settings" in dl, "decision_ledger.py")
if callable(ov):
    sys.path.insert(0, str(ROOT / "AI-Agent/schema"))
    import decision_ledger as DL

    v = vault("yes", "alice", "Bob-Dev")
    os.environ.pop("STRATUM_LEDGER_WRITER", None)
    wid = DL.writer_id(v)
    ok("T2-14-writer-id-takes-github-user-from-owner-local", wid.startswith("bob-dev-"), wid)

# ---- T-3: the pre-push guard -----------------------------------------------------------------------------------------


def hooked(mode: str, lead: str = "alice", user: str | None = "bob", extra_owner: str = "") -> tuple:
    """A work clone whose hooks are the overlay's three files, and its bare remote."""
    v = vault(mode, lead, user)
    if extra_owner:
        with open(v / "AI-Agent/owner.md", "a", encoding="utf-8") as f:
            f.write(extra_owner)
    (v / ".githooks").mkdir()
    for n in ("pre-push", "stratum-hooklib.sh"):
        shutil.copy(HOOKS / n, v / ".githooks" / n)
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


v, bare = hooked("yes")
r = push(v, "main")
ok("T3-1-team-mode-refuses-main", r.returncode != 0 and "refs/heads/main" not in remote_refs(bare), r.stderr[-300:])
ok("T3-2-the-refusal-names-the-member-branch", "member/bob" in r.stderr and r.stderr.count("\n") <= 3, r.stderr[-300:])
r = push(v, "refs/heads/master")
ok("T3-3-team-mode-refuses-master", r.returncode != 0 and "refs/heads/master" not in remote_refs(bare), r.stderr[-300:])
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
v2, bare2 = hooked("yes", user=None)
r = push(v2, "main")
ok("T3-7-without-a-github-user-the-line-says-so", r.returncode != 0 and "member/" in r.stderr, r.stderr[-300:])
v3, bare3 = hooked("no")
r = push(v3, "main")
ok(
    "T3-8-outside-team-mode-main-is-allowed",
    r.returncode == 0 and "refs/heads/main" in remote_refs(bare3),
    r.stderr[-300:],
)
v4, bare4 = hooked("no")
(v4 / "AI-Agent/owner.md").write_text(
    owner_text("no").replace("(a team shares this vault, yes or no)", "(x)"), encoding="utf-8"
)
r = push(v4, "main")
ok("T3-9-a-different-hint-text-still-reads-the-switch", r.returncode == 0, r.stderr[-300:])
v5, bare5 = hooked("yes", user="alice")
(v5 / "AI-Agent/owner.md").write_text(owner_text("yes", "alice").replace("yes, or no", "yes or no"), encoding="utf-8")
r = push(v5, "main")
ok("T3-10-the-lead-is-refused-too", r.returncode != 0 and "member/alice" in r.stderr, r.stderr[-300:])
# the project remote check keeps its behaviour: a remote off the marker's list blocks with project_push_guard: block
v6, bare6 = hooked("no", extra_owner="- project_push_guard (warn, block or off): block\n")
(v6 / ".stratum-project").write_text("name: p\nremotes: git@example.invalid:other/p.git\n", encoding="utf-8")
r = push(v6, "main")
ok(
    "T3-11-the-stratum-project-remote-check-still-blocks",
    r.returncode != 0 and "remotes:" in r.stderr and "refs/heads/main" not in remote_refs(bare6),
    r.stderr[-300:],
)
v7, bare7 = hooked("yes", extra_owner="- project_push_guard (warn, block or off): block\n")
(v7 / ".stratum-project").write_text(f"name: p\nremotes: {bare7}\n", encoding="utf-8")
r = push(v7, "main")
ok("T3-12-the-team-check-runs-before-the-marker-exit", r.returncode != 0 and "member/bob" in r.stderr, r.stderr[-300:])
r = push(v7, "member/bob")
ok("T3-13-a-listed-remote-and-the-member-branch-pass", r.returncode == 0, r.stderr[-300:])

# ---- T-5: team_mode.py enable and status ----------------------------------------------------------------------
TM = HERE / "team_mode.py"
ok("T5-0-the-script-exists", TM.is_file(), str(TM))
if TM.is_file():
    h = run([sys.executable, str(TM), "--help"])
    ok(
        "T5-1-help-says-it-is-the-leads-command-and-names-both-verbs",
        h.returncode == 0 and "lead" in h.stdout.lower() and "enable" in h.stdout and "status" in h.stdout,
        h.stdout[:300],
    )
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
    s0 = vault("no", "none", None)
    s = run([sys.executable, str(TM), "--vault", str(s0), "status"])
    ok(
        "T5-11-status-on-a-solo-vault-says-no-and-changes-nothing",
        s.returncode == 0 and "team mode: no" in s.stdout and git(s0, "status", "--porcelain").stdout == "",
        s.stdout[-300:],
    )
    v = vault("no", "none", "bob", gitignore=(SRC / ".gitignore").read_text(encoding="utf-8"))
    before = (v / ".gitignore").read_text(encoding="utf-8")
    run([sys.executable, str(TM), "--vault", str(v), "enable"])
    added = [x for x in (v / ".gitignore").read_text(encoding="utf-8").splitlines() if x not in before.splitlines()]
    ok(
        "T5-12-the-shipped-gitignore-already-has-owner-local-and-gets-only-the-two-logs",
        sorted(added) == sorted(IGNORE_DEVICE),
        added,
    )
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


t = audit_copy("yes")
errs = audit_errors(t)
ok("T5-15-team-mode-g06-and-inj-give-no-error-without-the-log", errs == [], errs)
t = audit_copy("no")
errs = audit_errors(t)
ok("T5-16-solo-vault-still-errors-on-a-missing-log", any("G06-injection-log-missing" in e for e in errs), errs)

# ---- T-6: the pre-commit warning on a rule file staged by someone who is not the lead --------------------------------


def commit_line() -> str:
    hook = (HOOKS / "pre-commit").read_text(encoding="utf-8")
    lines = [ln for ln in hook.splitlines() if "team_mode.py" in ln and not ln.startswith("#")]
    assert len(lines) == 1, lines
    return lines[0].replace(" AI-Agent/scripts/team_mode.py", " " + shlex.quote(str(TM)))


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


if TM.is_file() and any("team_mode.py" in ln for ln in (HOOKS / "pre-commit").read_text(encoding="utf-8").splitlines()):
    rc, moved, w = staged_commit("yes", "alice", "bob", {"AGENTS.md": "# changed\n"})
    ok(
        "T6-1-a-non-lead-staging-AGENTS-md-gets-one-warning-and-the-commit-passes",
        rc == 0 and moved and len(w) == 1 and "AGENTS.md" in w[0] and "alice" in w[0],
        w,
    )
    rc, moved, w = staged_commit("yes", "alice", "alice", {"AGENTS.md": "# changed\n"})
    ok("T6-2-the-lead-gets-no-warning", rc == 0 and moved and w == [], w)
    rc, moved, w = staged_commit("no", "none", "bob", {"AGENTS.md": "# changed\n"})
    ok("T6-3-solo-mode-gets-no-warning", rc == 0 and moved and w == [], w)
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
    rc, moved, w = staged_commit("yes", "alice", "bob", {"02-Areas/a.md": "a\n"})
    ok("T6-5-an-ordinary-note-gets-no-warning", rc == 0 and moved and w == [], w)
    rc, moved, w = staged_commit("yes", "Alice", "alice", {"AGENTS.md": "# changed\n"})
    ok("T6-6-the-comparison-ignores-case", rc == 0 and w == [], w)
else:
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


r, d = setup_run({})
rb = git(d, "config", "core.hooksPath").stdout.strip()
ok(
    "T7-1-a-normal-setup-sets-the-hooks-path-and-prints-no-warning",
    r.returncode == 0 and rb == ".githooks" and "commit check is off" not in r.stderr + r.stdout,
    (r.returncode, rb, r.stderr[-300:]),
)
r, d = setup_run({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/elsewhere"})
msg = [ln for ln in (r.stderr + r.stdout).splitlines() if "commit check is off" in ln]
ok(
    "T7-2-a-hooks-path-that-wins-elsewhere-prints-one-warning-and-setup-finishes",
    r.returncode == 0 and len(msg) == 1 and "core.hooksPath" in msg[0] and "setup: done" in r.stdout,
    (r.returncode, msg, r.stderr[-300:]),
)

# ---- export: the release ships the pieces ---------------------------------------------------------------------------
if (HERE / "export_release.py").is_file() and OVERLAY.is_dir():  # the export runs from the mother vault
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

LEAD_AR = "".join(chr(c) for c in (0x627, 0x644, 0x642, 0x627, 0x626, 0x62F))  # the Arabic word for «the lead»
# ---- S19d: the HALT wording names the lead in team mode (a release keeps state files add-only: checked at source) --
if OVERLAY.is_dir():  # the live checkout keeps its own copies (the README is in Arabic)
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

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
for name, c, got in R:
    if not c:
        print(f"FAIL {name}: {str(got)[:400]}")
print(f"TEAM-MODE-TESTS {P}/{len(R)}")
sys.exit(1 if F else 0)
