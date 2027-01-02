#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""project_repo-tests -- project repositories inside the vault (S16 P6-P8; the R6 cases of the plan).

Each case builds a throwaway vault with git under the system temp folder; nothing outside it is read or written. The
Arabic folder name is written with escapes (the shipped tree holds no Arabic literal).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import privacy_local as PL  # noqa: E402
import project_repo as PR  # noqa: E402

ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(
    GIT_AUTHOR_NAME="t",
    GIT_AUTHOR_EMAIL="t@example.invalid",
    GIT_COMMITTER_NAME="t",
    GIT_COMMITTER_EMAIL="t@example.invalid",
    GIT_CONFIG_NOSYSTEM="1",
    LC_ALL="C.UTF-8",
)
os.environ.update(ENV)
for k in [k for k in os.environ if k.startswith("GIT_") and k not in ENV]:
    os.environ.pop(k)
R: list = []
TMP: list = []


def _U(s: str) -> str:  # noqa: N802
    """ASCII-escaped test data: the shipped sources hold no Arabic literal."""
    return s.encode("ascii").decode("unicode_escape")


AR = "01-Projects/" + _U(r"\u0625\u062f\u0627\u0631\u0629-\u0645\u0634\u0631\u0648\u0639")  # decomposes under NFD


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def git(root: Path, *a: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", "-C", str(root), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    ).stdout


def cli(vault: Path, *a: str, stdin: str | None = None) -> tuple:
    r = subprocess.run(
        [sys.executable, str(HERE / "project_repo.py"), "--vault", str(vault), *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        input=stdin,
        check=False,
    )
    return r.returncode, r.stdout + r.stderr


def vault() -> Path:
    root = Path(tempfile.mkdtemp(prefix="pr-"))
    TMP.append(root)
    files = {
        "Home.md": "# Home\n",
        "02-Areas/People/Rakan.md": "# Rakan\n",
        "02-Areas/Ops.md": "# Ops\n",
        "AI-Agent/owner.md": "# Owner\n",
        "AI-Agent/config/instruction-files.yaml": "files:\n  - {path: AGENTS.md, owner: o, review_by: 2027-01-01}\n"
        "  - {path: 01-Projects/Urban/AGENTS.md, owner: o, review_by: 2027-01-01}\n",
        "01-Projects/Urban/AGENTS.md": "# rules\n",
        "01-Projects/Urban/notes/plan.md": '---\narea: "[[Ops]]"\n---\n# Plan\n'
        "with [[Rakan]] and [[Ops]] and [[site]]\nsee [ops](../../../02-Areas/Ops.md)\n",
        "01-Projects/Urban/notes/site.md": "# Site\n",
        "01-Projects/Urban/data/a.json": "{}\n",
        ".gitignore": ".obsidian/workspace.json\r\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        with open(root / rel, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    (root / "01-Projects/Urban/notes/site.md").write_text("# Site\nsecond\n", encoding="utf-8")
    git(root, "commit", "-q", "-am", "vault work on the project")
    return root


# T1-T3: new, the ignore block, list with a readable Arabic name, check-ignore on the NFD spelling (R6)
v = vault()
rc, out = cli(v, "new", AR, "--remote", "https://example.invalid/p.git")
proj = v / AR
ok(
    "T4-new-prints-the-push-and-runs-none",
    "push -u origin HEAD" in out
    and "gh repo create" not in out
    and git(proj, "rev-list", "--count", "HEAD", "--not", "--remotes").strip() == "1",
    out,
)
ok(
    "T1-new-makes-a-marked-repository",
    rc == 0
    and (proj / PR.PROJECT_MARKER).is_file()
    and (proj / ".git").is_dir()
    and git(proj, "log", "--oneline").count("\n") == 1,
    out,
)
tracked = git(proj, "ls-files").split()
ok(
    "T1b-new-commits-the-level's-own-AGENTS.md",
    "AGENTS.md" in tracked and "One home repository" in (proj / "AGENTS.md").read_text(encoding="utf-8"),
    tracked,
)
with open(v / ".gitignore", encoding="utf-8", newline="") as _f:
    gi = _f.read()
ok(
    "T2-ignore-block-kept-and-crlf-line-kept",
    gi.startswith(".obsidian/workspace.json\r\n")
    and f"{PR.BEGIN}\n{AR}/\n{PR.END}\n" in gi
    and "gh repo create" not in gi,
    gi,
)
rc, out = cli(v, "list")
ok("T3-list-prints-the-readable-name", rc == 0 and AR in out and "\\3" not in out, out)
nfd = unicodedata.normalize("NFD", AR)
ok(
    "T3b-the-ignore-line-matches-the-nfd-spelling-too",
    subprocess.run(["git", "-C", str(v), "check-ignore", "-q", AR + "/README.md"], env=ENV, check=False).returncode == 0
    and git(v, "status", "--porcelain").strip() == "M .gitignore",
    (nfd != AR, git(v, "status", "--porcelain")),
)
rc, out = cli(v, "new", AR + "/inner")
ok("T5-new-refuses-a-folder-inside-a-project", rc == 2 and "inside the project repository" in out, out)

# T6-T8: status and state lines (P8): unpushed + dirty -> one line; clean -> none; cost per project
bare = Path(tempfile.mkdtemp(prefix="pr-remote-"))
TMP.append(bare)
git(bare, "init", "-q", "--bare")
git(proj, "remote", "set-url", "origin", str(bare))
git(proj, "push", "-q", "origin", "HEAD")
lines = PR.state_lines(v)
ok("T6-a-clean-pushed-project-prints-nothing", lines == [], lines)
(proj / "x.md").write_text("x\n", encoding="utf-8")
git(proj, "add", "x.md")
git(proj, "commit", "-q", "-m", "x")
(proj / "README.md").write_text("changed\n", encoding="utf-8")
lines = PR.state_lines(v)
ok(
    "T7-unpushed-and-dirty-print-one-line",
    lines == [f"project\t{AR}\t1 unpushed commit(s), 1 uncommitted file(s)"],
    lines,
)
# The state line runs at each session start, once for each project. Its cost is the number of git calls and the work
# beside them, so the calls are counted. The time is held to 100 ms or, where git itself starts slowly (Windows, or a
# machine with other suites beside this one), to twice what as many of the plainest git calls take there.
calls: list = []
real_git = PR.git


def counted(*a: object, **k: object) -> str:
    calls.append(a)
    return real_git(*a, **k)


def seconds(fn: Callable) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


PR.git = counted
try:
    PR.status(proj)
finally:
    PR.git = real_git
ok("T8-status-takes-at-most-three-git-calls", 0 < len(calls) <= 3, calls)
rounds = [(seconds(lambda: PR.status(proj)), seconds(lambda: real_git(proj, "--version"))) for _ in range(5)]
per, plain = (min(column) for column in zip(*rounds, strict=True))  # the quietest of five: load only adds time
limit = max(0.1, 2 * 3 * plain)
ok("T8-status-under-100-ms-per-project", per < limit, f"{per * 1000:.1f} ms (limit {limit * 1000:.0f} ms)")
rc, out = cli(v, "status")
ok("T8b-status-table", rc == 0 and f"{AR}\t" in out and "\t1\t1\t" in out, out)

# T9-T12: adopt (P6): dry run, refused without the typed name, apply keeps the disk, the vault untracks, row optional
rc, out = cli(v, "adopt", "01-Projects/Urban")
ok(
    "T9-dry-run-lists-untrack-and-no-change",
    rc == 0
    and "4 file(s) to untrack in the vault, 0 to change on disk" in out
    and "optional\t01-Projects/Urban/AGENTS.md" in out
    and git(v, "ls-files", "01-Projects/Urban").count("\n") == 4,
    out,
)
rc, out = cli(v, "adopt", "01-Projects/Urban", "--apply", stdin="")
ok(
    "T10-apply-refused-without-the-typed-name",
    rc == 2 and "--confirm" in out and not (v / "01-Projects/Urban/.git").exists(),
    out,
)
git(v, "commit", "-q", "-am", "keep the vault clean before adopt")
before = PR.tree_hash(v / "01-Projects/Urban")
rc, out = cli(v, "adopt", "01-Projects/Urban", "--apply", "--confirm", "Urban")
u = v / "01-Projects/Urban"
ok(
    "T11-apply-untracks-and-keeps-the-disk",
    rc == 0
    and "disk hash unchanged" in out
    and PR.tree_hash(u) == before
    and git(v, "ls-files", "01-Projects/Urban") == ""
    and git(u, "ls-files").count("\n") == 5
    and git(u, "rev-list", "--count", "HEAD").strip() == "1",
    out,
)
yaml = (v / PR.INSTRUCTION_FILES).read_text(encoding="utf-8")
ok(
    "T12-instruction-row-optional",
    "01-Projects/Urban/AGENTS.md, owner: o, review_by: 2027-01-01, optional: true}" in yaml
    and "{path: AGENTS.md, owner: o, review_by: 2027-01-01}" in yaml,
    yaml,
)
st = git(v, "status", "--porcelain", "--untracked-files=all")
ok("T12b-vault-status-shows-no-project-file", "Urban/" not in st.replace("D  01-Projects/Urban/", ""), st)

# T13: --keep-history splits the vault's commits of the folder
w = vault()
rc, out = cli(w, "adopt", "01-Projects/Urban", "--keep-history", "--apply", "--confirm", "Urban")
ok(
    "T13-keep-history-carries-the-vault-commits",
    rc == 0
    and "disk hash unchanged" in out
    and git(w / "01-Projects/Urban", "rev-list", "--count", "HEAD").strip() == "3",
    (out, git(w / "01-Projects/Urban", "log")),
)

# T13b (SHW-T05): a folder that holds a local file is not adopted; the refusal names it
w = vault()
note = w / "01-Projects/Urban/notes/health.md"
note.write_text("---\ntype: note\nprivacy: local\n---\nmine\n", encoding="utf-8")
before = (git(w, "ls-files"), PR.tree_hash(w / "01-Projects/Urban"))
rc, out = cli(w, "adopt", "01-Projects/Urban", "--apply", "--confirm", "Urban")
ok(
    "T13b-a-folder-with-a-local-note-is-refused-by-name",
    rc != 0
    and "01-Projects/Urban/notes/health.md" in out
    and not (w / "01-Projects/Urban/.git").exists()
    and (git(w, "ls-files"), PR.tree_hash(w / "01-Projects/Urban")) == before,
    (rc, out),
)
note.unlink()
scan = w / "01-Projects/Urban/scan.pdf"
scan.write_bytes(b"%PDF")
exclude = w / ".git/info/exclude"
exclude.parent.mkdir(exist_ok=True)
exclude.write_text(PL.write_block("", ["01-Projects/Urban/scan.pdf"]), encoding="utf-8")
rc, out = cli(w, "adopt", "01-Projects/Urban")
ok("T13c-a-listed-attachment-is-refused-too", rc != 0 and "01-Projects/Urban/scan.pdf" in out, (rc, out))

# T14-T16: doctor (P6/P7): an unmarked nested .git, the link guard, people named apart, frontmatter not counted, off
(v / "03-Resources/clone").mkdir(parents=True)
git(v / "03-Resources/clone", "init", "-q")
rc, out = cli(v, "doctor")
links = [x for x in out.splitlines() if x.startswith("link\t")]
ok("T14-doctor-names-an-unmarked-nested-repository", rc == 0 and "unmarked\t03-Resources/clone" in out, out)
ok(
    "T15-link-guard-body-links-people-apart",
    sorted(links)
    == sorted(
        [
            "link\t01-Projects/Urban/notes/plan.md:5\t02-Areas/People/Rakan.md\tperson",
            "link\t01-Projects/Urban/notes/plan.md:5\t02-Areas/Ops.md",
            "link\t01-Projects/Urban/notes/plan.md:6\t02-Areas/Ops.md",
        ]
    ),
    links,
)
ok(
    "T15b-state-counts-the-links",
    any(x.startswith("project-links\t3 body link(s)") and "(1 to people notes)" in x for x in PR.state_lines(v)),
    PR.state_lines(v),
)
m = u / PR.PROJECT_MARKER
m.write_text(m.read_text(encoding="utf-8").replace("links: warn", "links: off"), encoding="utf-8")
rc, out = cli(v, "doctor")
ok("T16-links-off-in-the-marker-silences-the-guard", "link\t" not in out, out)
m.write_text(m.read_text(encoding="utf-8").replace("links: off", "links: warn"), encoding="utf-8")
(v / "AI-Agent/owner.md").write_text("# Owner\n- project_link_guard (S16): off\n", encoding="utf-8")
rc, out = cli(v, "doctor")
ok("T16b-owner-switch-off-silences-the-guard", "link\t" not in out, out)

# T17: case-insensitive name: the line is written from the folder's real name (R6)
(v / "01-Projects/Team-Site").mkdir()
rc, out = cli(v, "new", "01-Projects/team-site")
ok(
    "T17-ignore-line-uses-the-name-on-disk",
    rc == 0 and "01-Projects/Team-Site/\n" in (v / ".gitignore").read_text(encoding="utf-8"),
    out,
)

# T18-T19: the pre-commit warning (P9): a project file forced into the vault's index, a gitlink; the switch off
(v / "01-Projects/Bare").mkdir()
(v / "01-Projects/Bare" / PR.PROJECT_MARKER).write_text("name: Bare\n", encoding="utf-8")
(v / "01-Projects/Bare/n.md").write_text("n\n", encoding="utf-8")
git(v, "add", "-f", "--", "01-Projects/Bare")
(v / "03-Resources/clone/c.md").write_text("c\n", encoding="utf-8")
git(v / "03-Resources/clone", "add", "c.md")
git(v / "03-Resources/clone", "commit", "-q", "-m", "c")
git(v, "add", "03-Resources/clone")
rc, out = cli(v, "staged")
warn = [x for x in out.splitlines() if x.startswith("warning (S16)")]
ok(
    "T18-staged-project-file-and-gitlink-warn",
    rc == 0
    and len(warn) == 2
    and "01-Projects/Bare:" in warn[0]
    and any("gitlink" in x and "03-Resources/clone" in x for x in warn),
    out,
)
with open(v / "AI-Agent/owner.md", "a", encoding="utf-8") as _f:
    _f.write("- project_stage_check: off\n")
rc, out = cli(v, "staged")
ok("T19-switch-off-is-quiet", rc == 0 and out == "", out)

# T20: an error in the project lines never stops state.py: it becomes one line
_orig = PR.projects
PR.projects = lambda vault: (_ for _ in ()).throw(OSError("boom"))
lines = PR.state_lines(v)
PR.projects = _orig
ok("T20-an-error-becomes-one-unavailable-line", lines == ["projects\tunavailable: OSError: boom"], lines)

# T21-T23 (S16c N1): the marker fields, their defaults, and the nearest marker winning in three levels
v = vault()
lvl = v / "01-Projects/Stack"
(lvl / "code/src").mkdir(parents=True)
(v / ".stratum-project").write_text("name: v\nlevel: 1\nvisibility: private\nremotes: git@a:me/v.git\n", "utf-8")
(lvl / ".stratum-project").write_text(
    "# a Stratum copy\nname: stack\nlevel: 2\nvisibility: Public\nremotes: https://h/x.git, git@h:x.git\n",
    encoding="utf-8",
)
(lvl / "code/.stratum-project").write_text("name: code\nlinks: off\n", encoding="utf-8")
f2, f3 = PR.marker_fields(lvl), PR.marker_fields(lvl / "code")
want2 = {"name": "stack", "links": "warn", "visibility": "public", "remotes": ["https://h/x.git", "git@h:x.git"]}
ok("T21-marker-fields-are-read", f2 == {**want2, "level": 2}, f2)
want3 = {"name": "code", "links": "off", "visibility": "", "remotes": [], "level": None}
ok("T21b-absent-fields-take-their-defaults", f3 == want3, f3)
near = [PR.nearest_marker(p) for p in (lvl / "code/src", lvl / "notes", v / "02-Areas", lvl / "code")]
ok("T22-the-nearest-marker-wins", near == [lvl / "code", lvl, v, lvl / "code"], near)
(lvl / ".stratum-project").write_text("name: stack\nlevel: two\nvisibility: secret\n", encoding="utf-8")
rc, out = cli(v, "doctor")
ok("T23-doctor-names-unreadable-fields", rc == 0 and "level 'two'" in out and "visibility 'secret'" in out, out)
# T24 (S16c N5): doctor warns when a marked folder is registered as an Obsidian vault; the vault itself is fine
cfg = v / "obsidian.json"
cfg.write_text(json.dumps({"vaults": {"a": {"path": str(v), "ts": 1}, "b": {"path": str(lvl), "open": True}}}), "utf-8")
ENV["STRATUM_OBSIDIAN_CONFIG"] = str(cfg)
rc, out = cli(v, "doctor")
ENV.pop("STRATUM_OBSIDIAN_CONFIG")
obs = [x.split("\t")[1] for x in out.splitlines() if x.startswith("obsidian\t")]
ok("T24-doctor-names-a-project-registered-in-obsidian", rc == 0 and obs == ["01-Projects/Stack"], out)
# T25 (S16d K3, S16c critique 9): a trailing ` # comment` is not part of a value; a '#' inside a value stays
(lvl / ".stratum-project").write_text(
    "name: stack # the copy\nvisibility: private  # only me\nlevel: 3\t# code\n"
    "remotes: https://h/a.git#keep, git@h:b.git # the mirror\n",
    encoding="utf-8",
)
f25 = PR.marker_fields(lvl)
want25 = {"name": "stack", "links": "warn", "visibility": "private", "remotes": ["https://h/a.git#keep", "git@h:b.git"]}
ok(
    "T25-a-trailing-comment-is-stripped-from-marker-values",
    f25 == {**want25, "level": 3} and PR.marker_problems(lvl) == [],
    (f25, PR.marker_problems(lvl)),
)

# T26-T31 (S18 O1): push without asking is yes and the vault has no git remote: doctor prints one warning that names
# the fix, and blocks nothing. A member owner.md without the backup remote line works as before.
OWN = (
    "# Owner\n\n- name (what should I call you?): Sam\n- push without asking (yes or no): {push}\n"
    "- backup remote (the private repository your vault pushes to, or none): {backup}\n"
)


def backup_lines(vault_dir: Path, owner: str) -> tuple:
    (vault_dir / "AI-Agent/owner.md").write_text(owner, encoding="utf-8")
    rc, out = cli(vault_dir, "doctor")
    return rc, [x for x in out.splitlines() if x.startswith("backup\t")]


v = vault()
rc, bl = backup_lines(v, OWN.format(push="yes", backup="none"))
ok(
    "T26-doctor-warns-once-when-push-is-yes-and-there-is-no-remote",
    rc == 0
    and len(bl) == 1
    and "git remote add origin" in bl[0]
    and "push without asking" in bl[0]
    and " no " in bl[0]
    and "privacy: local" in bl[0]
    and "ask the owner whether that repository is private" in bl[0],
    (rc, bl),
)
rc, bl = backup_lines(v, OWN.format(push="yes", backup="git@example.invalid:sam/vault.git"))
ok("T27-the-fix-names-the-backup-remote-of-owner-md", len(bl) == 1 and "git@example.invalid:sam/vault.git" in bl[0], bl)
rc, bl = backup_lines(v, OWN.format(push="no", backup="none"))
rc2, bl2 = backup_lines(v, OWN.format(push="(ask)", backup="(ask)"))
ok("T28-silent-when-push-is-not-yes", rc == rc2 == 0 and bl == bl2 == [], (bl, bl2))
old = "# Owner\n\n- name (what should I call you?): Sam\n- push without asking (yes or no): yes\n"
rc, bl = backup_lines(v, old)
ok("T29-an-owner-md-without-the-backup-line-still-gets-the-warning", rc == 0 and len(bl) == 1, (rc, bl))
git(v, "remote", "add", "origin", "https://example.invalid/vault.git")
rc, bl = backup_lines(v, old)
rc2, bl2 = backup_lines(v, OWN.format(push="yes", backup="https://example.invalid/vault.git"))
ok("T30-silent-with-a-remote", rc == rc2 == 0 and bl == bl2 == [], (bl, bl2))
nogit = Path(tempfile.mkdtemp(prefix="pr-nogit-"))
TMP.append(nogit)
(nogit / "AI-Agent").mkdir()
(nogit / "AI-Agent/owner.md").write_text(old, encoding="utf-8")
ok("T31-silent-outside-git", PR.backup_warning(nogit) == "", PR.backup_warning(nogit))


# ---- S19d S-7: clone prints the suggested AGENTS.md, never writes it; S-1: it lists the packs' skills ----
BEGIN_TXT, END_TXT = "--- suggested AGENTS.md (not written) ---", "--- end of suggested AGENTS.md ---"


def install_pack(root: Path, name: str, skill: bool = True) -> None:
    """A pack as the engine leaves it: its installed.json, and its skill file in the vault."""
    st = root / ".vault-release/blueprints" / name
    st.mkdir(parents=True, exist_ok=True)
    (st / "installed.json").write_text(json.dumps({"name": name, "version": "1.0.0", "files": {}}), encoding="utf-8")
    if skill:
        f = root / f"AI-Agent/skills/bp-{name}/SKILL.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"---\nname: bp-{name}\n---\n# bp-{name}\n", encoding="utf-8")


def source_repo(with_agents: bool) -> Path:
    """A shared project repository (marker committed) with or without an AGENTS.md."""
    src = Path(tempfile.mkdtemp(prefix="pr-src-"))
    TMP.append(src)
    git(src, "init", "-q")
    (src / PR.PROJECT_MARKER).write_text("name: Shared\nlinks: warn\n", encoding="utf-8")
    (src / "README.md").write_text("# Shared\n", encoding="utf-8")
    if with_agents:
        (src / "AGENTS.md").write_text("# AGENTS.md: Shared\n\nTheir own rules.\n", encoding="utf-8")
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "shared")
    return src


def suggested(out: str) -> str:
    """The text between the two marker lines of a clone's output ('' when there are none)."""
    lines = out.splitlines()
    if BEGIN_TXT not in lines or END_TXT not in lines:
        return ""
    return "\n".join(lines[lines.index(BEGIN_TXT) + 1 : lines.index(END_TXT)]) + "\n"


v = vault()
rc, out = cli(v, "clone", str(source_repo(False)), "01-Projects/Same")
cloned = v / "01-Projects/Same"
at = out.find(BEGIN_TXT)
ok(
    "S7-clone-without-AGENTS-md-prints-the-text-between-markers",
    rc == 0 and at > 0 and END_TXT in out and "One home repository" in suggested(out),
    out,
)
before = out[:at].rstrip().splitlines()[-1] if at > 0 else ""
ok(
    "S7-one-line-before-it-says-not-written-and-who-saves-it",
    "not written" in before and "one member" in before,
    before,
)
ok(
    "S7-clone-never-writes-it-and-the-repository-stays-clean",
    not (cloned / "AGENTS.md").exists() and git(cloned, "status", "--porcelain").strip() == "",
    git(cloned, "status", "--porcelain"),
)
v = vault()
rc, out = cli(v, "clone", str(source_repo(True)), "01-Projects/Same")
ok(
    "S7-clone-with-AGENTS-md-prints-nothing-extra",
    rc == 0 and BEGIN_TXT not in out and END_TXT not in out and "AGENTS" not in out.replace("AGENTS.md", ""),
    out,
)
ok(
    "S7-their-AGENTS-md-is-untouched",
    "Their own rules." in (v / "01-Projects/Same/AGENTS.md").read_text(encoding="utf-8"),
)

# S-1: new and the printed text list the installed packs' skills, relative to the project folder
v = vault()
rc, out = cli(v, "new", "01-Projects/Same")
text = (v / "01-Projects/Same/AGENTS.md").read_text(encoding="utf-8")
ok("S1-no-packs-no-list-and-no-empty-heading", "bp-" not in text and "skill" not in text.lower(), text)
v = vault()
install_pack(v, "research")
rc, out = cli(v, "new", "01-Projects/Same")
text = (v / "01-Projects/Same/AGENTS.md").read_text(encoding="utf-8")
ok(
    "S1-one-pack-lists-its-skill-relative-to-the-project",
    "`../../AI-Agent/skills/bp-research/SKILL.md`" in text and "read the one that fits the task" in text,
    text,
)
v = vault()
install_pack(v, "capstone")
install_pack(v, "capstone-en")
install_pack(v, "noskill", skill=False)
rc, out = cli(v, "new", "01-Projects/Group/Same")
text = (v / "01-Projects/Group/Same/AGENTS.md").read_text(encoding="utf-8")
want = ["`../../../AI-Agent/skills/bp-capstone/SKILL.md`", "`../../../AI-Agent/skills/bp-capstone-en/SKILL.md`"]
ok(
    "S1-capstone-packs-list-the-right-paths-and-skip-a-pack-with-no-skill",
    all(w in text for w in want) and "noskill" not in text and text.index(want[0]) < text.index(want[1]),
    text,
)
for rel in ("../../../AI-Agent/skills/bp-capstone/SKILL.md", "../../../AI-Agent/skills/bp-capstone-en/SKILL.md"):
    ok(f"S1-path-resolves-{rel.split('/')[-2]}", (v / "01-Projects/Group/Same" / rel).resolve().is_file(), rel)
a = vault()
install_pack(a, "capstone")
cli(a, "new", "01-Projects/Same")
b = vault()
install_pack(b, "capstone")
rc, out = cli(b, "clone", str(source_repo(False)), "01-Projects/Same")
ok(
    "S7-the-printed-text-is-the-text-new-writes",
    suggested(out) == (a / "01-Projects/Same/AGENTS.md").read_text(encoding="utf-8")
    and "bp-capstone/SKILL.md" in suggested(out),
    suggested(out),
)

# SHW-T06 step 7: the first branch of a project repository is main, whatever git's own default is
home = Path(tempfile.mkdtemp(prefix="pr-home-"))
TMP.append(home)
(home / ".gitconfig").write_text("[init]\n\tdefaultBranch = master\n", encoding="utf-8")
before_env = {k: ENV.get(k) for k in ("HOME", "XDG_CONFIG_HOME")}
ENV.update(HOME=str(home), XDG_CONFIG_HOME=str(home))


def branch(p: Path) -> str:
    return git(p, "symbolic-ref", "--short", "HEAD").strip()


probe = home / "probe"
git(home, "init", "-q", str(probe))
ok("B0-git-alone-would-name-it-master", branch(probe) == "master", branch(probe))
v = vault()
rc, out = cli(v, "new", "01-Projects/fresh")
ok("B1-new-names-the-first-branch-main", rc == 0 and branch(v / "01-Projects/fresh") == "main", out)
rc, out = cli(v, "adopt", "01-Projects/Urban", "--apply", "--confirm", "Urban")
ok("B2-adopt-of-a-folder-with-no-git-names-it-main", rc == 0 and branch(v / "01-Projects/Urban") == "main", out)
v = vault()
rc, out = cli(v, "adopt", "01-Projects/Urban", "--keep-history", "--apply", "--confirm", "Urban")
u = v / "01-Projects/Urban"
ok(
    "B3-adopt-with-keep-history-names-it-main-and-carries-the-split",
    rc == 0 and branch(u) == "main" and git(u, "rev-list", "--count", "main").strip() == "3",
    (out, git(u, "branch", "-a")),
)
for label, extra in (("plain", []), ("keep-history", ["--keep-history"])):
    v = vault()
    u = v / "01-Projects/Urban"
    git(u, "init", "-q")
    git(u, "symbolic-ref", "HEAD", "refs/heads/trunk")
    rc, out = cli(v, "adopt", "01-Projects/Urban", *extra, "--apply", "--confirm", "Urban")
    ok(f"B4-a-folder-with-its-own-git-keeps-its-branch-{label}", rc == 0 and branch(u) == "trunk", (out, branch(u)))
for k, val in before_env.items():
    ENV.pop(k, None) if val is None else ENV.update({k: val})


# ---- SSR-T02 P8: a nested repository without a marker is still listed, and so is a worktree
v = vault()
git(v, "init", "-q", str(v / "nested"))
(v / ".claude/worktrees/w1").mkdir(parents=True)
(v / ".claude/worktrees/w1/.git").write_text("gitdir: elsewhere\n", encoding="utf-8")
got = sorted(x.split("\t")[1] for x in PR.unmarked_repos(v, set()))
ok("P8-unmarked-repos-lists-the-repository-and-the-worktree", got == [".claude/worktrees/w1", "nested"], got)

# ---- SSR-T02 P11: a marked project inside a worktree is still reported, and one walk finds both
v = vault()
inside = ".claude/worktrees/w1/01-Projects/P"
for rel in ("01-Projects/Q", inside):
    p = v / rel
    p.mkdir(parents=True)
    (p / PR.PROJECT_MARKER).write_text("name: x\n", encoding="utf-8")
    git(p, "init", "-q")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "only here")
real_projects = PR.projects
walked: list = []
PR.projects = lambda *a: (walked.append(a), real_projects(*a))[1]
try:
    lines = PR.state_lines(v)
finally:
    PR.projects = real_projects
told = {x.split("\t")[1] for x in lines if x.startswith("project\t")}
ok("P11-state-lines-names-both", {"01-Projects/Q", inside} <= told, lines)
ok("P11-one-walk-in-a-state-lines-run", len(walked) == 1, len(walked))
for word in ("status", "doctor"):
    rc, out = cli(v, word)
    ok(f"P11-{word}-names-both", "01-Projects/Q" in out and inside in out, out)
ok("P11-the-backup-notice-list-holds-both", {"01-Projects/Q", inside} <= set(PR.projects(v)), PR.projects(v))

for t in TMP:
    shutil.rmtree(t, ignore_errors=True)
F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"PROJECT-REPO-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
