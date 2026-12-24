# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for new_project (S11 M29), through the real entry point on a temporary vault that holds the real project
template: the new project has the project note <name>.md and the four template folders; every note carries the note
contract keys (type, privacy, created, tags, id) with today's date, a fresh uuid7 and the area link, and the project
note and the folder notes carry the project's own name; staged in a repository, the result gives no folder_check
warning; an existing folder, a name with a space, a -vN suffix or a non-ASCII letter, and an area with no note are
refused; the member overlay's template is byte-equal to the owner's. The N cases, by the numbers of the conditions of
the SHW-T02 plan: the templates of the files made when needed, the forms --idea, --research, --decision, --agents-file,
--report and --complete, and the help. They take section names from the template files and the profile of the vault
they run in, never as literals.
Usage: new_project-tests"""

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
import audit
import state
from _vaultlib import frontmatter, load_profile, parse

VAULT = HERE.parents[1]
TEMPLATE = VAULT / "AI-Agent/templates/project-template"
OVERLAY = VAULT / "AI-Agent/release-overlay/AI-Agent/templates/project-template"
R = []
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
UUID7 = re.compile(r"^id: [0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.M)
TODAY = datetime.date.today().isoformat()


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


def _U(s: str) -> str:
    """Decode an escaped literal: the shipped file keeps no Arabic text of its own."""
    return s.encode("ascii").decode("unicode_escape")


def run(root: Path, *a: str) -> tuple:
    r = subprocess.run(
        [sys.executable, str(HERE / "new_project.py"), *a, "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=False,
    )
    return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}


def git(root: Path, *a: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
        check=True,
    ).stdout


root = Path(tempfile.mkdtemp(prefix="np-"))
FILES, PROFILE = "AI-Agent/templates/project-files", "AI-Agent/config/release_profile.yaml"
shutil.copytree(TEMPLATE, root / "AI-Agent/templates/project-template")
if (VAULT / FILES).is_dir():
    shutil.copytree(VAULT / FILES, root / FILES)
(root / PROFILE).parent.mkdir(parents=True)
shutil.copy(VAULT / PROFILE, root / PROFILE)
(root / "02-Areas").mkdir()
(root / "02-Areas/Ops.md").write_text("# Ops\n", encoding="utf-8")
(root / "01-Projects/Existing").mkdir(parents=True)
(root / "01-Projects/Existing/Existing.md").write_text("# Existing\n", encoding="utf-8")
git(root, "init", "-q")
git(root, "add", "-A")
git(root, "commit", "-q", "-m", "base")

rc, out = run(root, "Vault-Rebuild", "--area", "Ops")
p = root / "01-Projects/Vault-Rebuild"
want = ["Vault-Rebuild.md", "decisions/about.md", "notes/about.md", "outputs/about.md", "research/about.md"]
got = sorted(f.relative_to(p).as_posix() for f in p.rglob("*") if f.is_file()) if p.is_dir() else []
ok("T1-project-note-and-four-template-folders", rc == 0 and got == want, (rc, out, got))
notes = {f: (p / f).read_text(encoding="utf-8") for f in got}
keys = ("type: ", "privacy: ", f"created: {TODAY}", "tags:", 'area: "[[Ops]]"')
ok(
    "T2-every-note-carries-the-contract-keys",
    notes and all(all(k in t for k in keys) and UUID7.search(t) for t in notes.values()),
    notes,
)
ids = {UUID7.search(t).group(0) for t in notes.values() if UUID7.search(t)}
ok("T3-five-distinct-fresh-ids", len(ids) == 5, ids)
pn = notes.get("Vault-Rebuild.md", "")
ok(
    "T4-own-name-written",
    pn.count("# Vault-Rebuild\n") == 1
    and "project-name" not in "".join(notes.values())
    and all('project: "[[Vault-Rebuild]]"' in t for f, t in notes.items() if f != "Vault-Rebuild.md")
    and f"- {TODAY} — project made from the template" in pn,
    pn[:400],
)
git(root, "add", "-A")
names = git(root, "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--diff-filter=A", "--no-renames")
r = subprocess.run(
    [sys.executable, str(HERE / "folder_check.py"), "--staged", "--root", str(root)],
    input=names,
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
ok("T5-result-passes-folder-check", r.returncode == 0 and r.stdout == "" and len(names.splitlines()) == 5, r.stdout)
rc, out = run(root, "Existing", "--area", "Ops")
ok("T6-refuses-an-existing-folder", rc == 2 and "already exists" in out.get("refused", ""), out)
bad = [run(root, n, "--area", "Ops") for n in ("New Project", "plan-v2", "Café")]
ok("T7-refuses-bad-names", all(rc == 2 and "kebab-case" in o.get("refused", "") for rc, o in bad), bad)
rc, out = run(root, "Other", "--area", "No-Such-Area")
ok(
    "T8-refuses-an-area-with-no-note",
    rc == 2 and "--area" in out.get("refused", "") and not (root / "01-Projects/Other").exists(),
    out,
)
if OVERLAY.is_dir():  # the owner's vault only: a member vault has no overlay, its template is the overlay copy
    same = sorted(f.relative_to(TEMPLATE).as_posix() for f in TEMPLATE.rglob("*") if f.is_file()) == sorted(
        f.relative_to(OVERLAY).as_posix() for f in OVERLAY.rglob("*") if f.is_file()
    ) and all(
        f.read_bytes() == (OVERLAY / f.relative_to(TEMPLATE)).read_bytes() for f in TEMPLATE.rglob("*") if f.is_file()
    )
    ok("T9-overlay-template-equals-the-owner-template", same, OVERLAY)

(root / "01-Projects/Team").mkdir(parents=True, exist_ok=True)
(root / "01-Projects/Team/.stratum-project").write_text("name: team\n", encoding="utf-8")
rc, out = run(root, "inner", "--area", "Ops", "--parent", "01-Projects/Team/sub")
ok("S16-refuses-a-folder-inside-a-project-repository", rc == 2 and "project repository" in out.get("refused", ""), out)


# ---- SHW-T02 --------------------------------------------------------------------------------------------------------
def h2(text: str) -> list:
    return [h.title.strip() for h in parse(text).headings if h.level == 2]


def first_heading(text: str) -> str:
    return next((h.title for h in parse(text).headings), "")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def tree(folder: Path) -> dict:
    """Every file under a folder with its bytes, git's own left out."""
    return {
        f.relative_to(folder).as_posix(): f.read_bytes()
        for f in folder.rglob("*")
        if f.is_file() and ".git" not in f.relative_to(folder).parts
    }


def refused(tag: str, *a: str, says: str = "") -> None:
    """The form exits 2 with a reason and leaves the vault as it was."""
    before = tree(root)
    rc, out = run(root, *a)
    why = out.get("refused", "")
    ok(tag, rc == 2 and why and says in why and tree(root) == before, (a, rc, out))


NAMES = load_profile(VAULT)["headings"]
NEXT, LOG = tuple(NAMES["next_steps"]), tuple(NAMES["progress_log"])
STEP = re.compile(r"(?m)^- \[ \] (\S.*)$")
FORMS = {n: read(VAULT / FILES / f"{n}.md") for n in ("ideas", "research-note", "decision-note", "agents-file")}

# 1: one project note, by the tool and by Obsidian
note = read(TEMPLATE / "project.md")
ok("N01-three-sections", h2(note) == ["Goal", "Next Steps", "Progress Log"], h2(note))
ok("N01-one-open-step-with-text", len(STEP.findall(note)) == 1, note)
own = read(VAULT / "Templates/Project.md")
heads = h2(own)
ok("N01-the-obsidian-template-has-the-same-sections", len(heads) == 3, heads)
ok("N01-under-names-of-the-profile", len(heads) == 3 and heads[1] in NEXT and heads[2] in LOG, (heads, NEXT, LOG))
dated = [ln for ln in own.splitlines() if ln.startswith("- <% tp.date.now")]
ok("N01-one-step-and-one-log-line", len(STEP.findall(own)) == 1 and len(dated) == 1, own)
over = VAULT / "AI-Agent/release-overlay/Templates/Project.md"
if over.is_file():
    body = read(over).split("\n---\n", 1)[1].lstrip("\n")
    body = body.replace("<% tp.file.title %>", "project-name").replace('<% tp.date.now("YYYY-MM-DD") %>', "2026-12-16")
    ok("N01-the-overlay-template-is-the-tools-note", body == note.split("\n---\n", 1)[1].lstrip("\n"), body)

# 2: the four files made when needed, in the vault and in the overlay
names = sorted(f.name for f in (VAULT / FILES).glob("*"))
ok("N02-four-templates", names == ["agents-file.md", "decision-note.md", "ideas.md", "research-note.md"], names)
twin = VAULT / "AI-Agent/release-overlay" / FILES
if OVERLAY.is_dir():
    ok("N02-the-same-names-in-the-overlay", sorted(f.name for f in twin.glob("*")) == names, twin)
    ok("N02-one-agents-file", FORMS["agents-file"] == read(twin / "agents-file.md"))
    for name in ("ideas", "research-note", "decision-note"):
        mine, theirs = FORMS[name], read(twin / f"{name}.md")
        same = frontmatter(mine) == frontmatter(theirs) and len(h2(mine)) == len(h2(theirs)) > 0
        ok(f"N02-same-keys-tags-and-section-count-{name}", same, (h2(mine), h2(theirs)))

# 3: state.py reads what the tool makes
ok("N03-the-profile-has-the-tools-names", "Next Steps" in NEXT and "Progress Log" in LOG, (NEXT, LOG))
text = read(p / "Vault-Rebuild.md")
steps = [m.group(1) for m in map(state.OPEN.match, state.section_lines(text, state.NEXT)) if m]
ok("N03-state-lists-the-one-step", steps == STEP.findall(note) and len(steps) == 1, steps)
lines = [ln for ln in state.section_lines(text, state.LOG) if ln.startswith("- ")]
ok("N03-state-finds-the-first-log-line", lines == [f"- {TODAY} — project made from the template"], lines)

# 4: an idea
IN = ("--in", "Vault-Rebuild")


def dollars(path: Path) -> list:
    """What the audit says about a bare dollar sign in the file."""
    kept, audit.VAULT = audit.VAULT, root
    rel = path.relative_to(root).as_posix()
    try:
        return audit.katex_findings([rel], {}, [rel])
    finally:
        audit.VAULT = kept


before = tree(p)
rc, out = run(root, "--idea", "First idea", *IN)
rc2, out2 = run(root, "--idea", "costs $5 or $HOME\nand\r\nmore", *IN)
ideas = read(p / "ideas.md")
fm = frontmatter(ideas)
ok("N04-both-runs", rc == rc2 == 0 and "refused" not in out | out2, (out, out2))
ok(
    "N04-the-first-makes-the-file",
    fm.get("privacy") == "private"
    and UUID7.search(ideas)
    and fm.get("area") == "[[Ops]]"
    and str(fm.get("created")) == TODAY
    and fm.get("project") == "[[Vault-Rebuild]]",
    ideas,
)
end = f"- {TODAY} — First idea\n- {TODAY} — costs \\$5 or \\$HOME and more\n"
after = ideas.partition(f"\n## {(h2(FORMS['ideas']) or ['?'])[0]}\n")[2]
under = [ln for ln in after.splitlines() if ln.startswith("- ")]
ok("N04-two-dated-lines-at-the-end-of-the-section", ideas.endswith(end) and "\n".join(under) + "\n" == end, ideas)
(root / "bare.md").write_text("costs $5 today\n", encoding="utf-8")
ok("N04-the-audit-does-see-a-bare-dollar", len(dollars(root / "bare.md")) == 1)
(root / "bare.md").unlink()
ok("N04-no-bare-dollar-for-the-audit", ideas and dollars(p / "ideas.md") == [], ideas)
ok("N04-no-other-file-changed", {k: v for k, v in tree(p).items() if k != "ideas.md"} == before)
refused("N04-an-empty-idea", "--idea", " \n ", *IN)
(p / "ideas.md").write_text(ideas + "\n## More\n\ntext after\n", encoding="utf-8")
rc, out = run(root, "--idea", "Third", *IN)
got = read(p / "ideas.md")
ok("N04-a-later-section-stays-below", rc == 0 and got == ideas + f"- {TODAY} — Third\n\n## More\n\ntext after\n", got)
(p / "ideas.md").write_text("# mine\n", encoding="utf-8")
refused("N04-a-file-without-the-section", "--idea", "x", *IN, says=(h2(FORMS["ideas"]) or ["?"])[0])
(p / "ideas.md").write_bytes(ideas.replace("\n", "\r\n").encode())
rc, out = run(root, "--idea", "Third", *IN)
raw = (p / "ideas.md").read_bytes()
ok("N04-windows-line-ends-stay", rc == 0 and raw.count(b"\n") == raw.count(b"\r\n") and b"Third\r\n" in raw, raw[-90:])

# 5 and 6: a research note and a decision note
for kind, folder in (("research", "research"), ("decision", "decisions")):
    n, form = "N05" if kind == "research" else "N06", FORMS[f"{kind}-note"]
    rc, out = run(root, f"--{kind}", "market-study", *IN, "--title", "Market study")
    text = read(p / folder / "market-study.md")
    fm = frontmatter(text)
    ok(f"{n}-made-with-the-sections", rc == 0 and h2(text) == h2(form) and len(h2(text)) == 4, (out, text))
    ok(f"{n}-with-the-tags", fm.get("tags") == ["project", kind] and UUID7.search(text), text)
    ok(f"{n}-with-its-title", first_heading(text) == "Market study" and "note-title" not in text, text)
    refused(f"{n}-an-existing-file", f"--{kind}", "market-study", *IN, says="already exists")
    for bad_name in ("Café", "two words", "plan-v2", "plan.md", "../plan", ""):
        refused(f"{n}-a-bad-name-{bad_name!r}", f"--{kind}", bad_name, *IN, says="kebab-case")
    rc, out = run(root, f"--{kind}", "costs", *IN, "--title", "From $5\nto $9 project-name")
    text = read(p / folder / "costs.md")
    ones = [h.title for h in parse(text).headings if h.level == 1]
    ok(f"{n}-a-title-on-one-line", rc == 0 and ones == ["From \\$5 to \\$9 project-name"], (out, text))
    ok(f"{n}-no-bare-dollar-in-it", text and dollars(p / folder / "costs.md") == [], text)
    rc, out = run(root, f"--{kind}", "bare-name", *IN)
    ok(f"{n}-without-a-title", rc == 0 and first_heading(read(p / folder / "bare-name.md")) == "bare-name", out)

# 7: the project's AGENTS.md
rc, out = run(root, "--agents-file", *IN)
text = read(p / "AGENTS.md")
ok("N07-no-frontmatter", rc == 0 and "cannot relax a rule" in text.partition("\n")[0], (out, text))
marked = any("(inferred)" in ln for ln in text.splitlines())
ok("N07-marked-and-two-sections", marked and h2(text) == h2(FORMS["agents-file"]) and len(h2(text)) == 2, text)
ok("N07-no-claude-file", "Vault-Rebuild" in text and not (p / "CLAUDE.md").exists(), text)
refused("N07-a-second-run", "--agents-file", *IN, says="already exists")


# 8: what a name and an area may be
def by_hand(name: str, area: str = '"[[Ops]]"', body: str = "# mine\n") -> Path:
    """A hand-made project folder that holds only its note."""
    folder = root / "01-Projects" / name
    folder.mkdir(parents=True)
    last = f"area: {area}" if area else "status: active"
    head = f"---\ntype: project\ntags:\n  - project\ncreated: 2026-01-01\n{last}\n"
    (folder / f"{name}.md").write_text(f"{head}---\n\n{body}", encoding="utf-8")
    return folder


by_hand("No-Area", "")
by_hand("Empty-Area", '""')
(root / "01-Projects/Team/sub/Inner").mkdir(parents=True)
(root / "01-Projects/Team/sub/Inner/Inner.md").write_text("# x\n", encoding="utf-8")
WAYS = (("--idea", "x"), ("--research", "x"), ("--decision", "x"), ("--agents-file",))
for way in WAYS:
    refused(f"N08-no-folder{way[0]}", *way, "--in", "Nowhere")
    refused(
        f"N08-in-a-repository{way[0]}", *way, "--in", "Inner", "--parent", "01-Projects/Team/sub", says="repository"
    )
    refused(f"N08-a-repository{way[0]}", *way, "--in", "Team", says="repository")
    refused(f"N08-no-area{way[0]}", *way, "--in", "No-Area", says="--area")
    refused(f"N08-an-empty-area{way[0]}", *way, "--in", "Empty-Area", says="--area")
    refused(f"N08-an-area-with-no-note{way[0]}", *way, "--in", "No-Area", "--area", "No-Such-Area", says="--area")
odd = ["../02-Areas", "Vault-Rebuild/notes", ".", "..", ""]
try:
    (root / "01-Projects/Linked").symlink_to(root / "02-Areas", target_is_directory=True)
    odd.append("Linked")
except OSError:  # Windows without the right to make links
    print("SKIP N08 a link: this system does not let the test make one")
for name in odd:
    for way in WAYS:
        refused(f"N08-odd-name-{name!r}{way[0]}", *way, "--in", name)
    refused(f"N08-odd-name-{name!r}--complete", "--complete", name, "--area", "Ops")
    if name:  # an empty name after --report is not a name
        refused(f"N08-odd-name-{name!r}--report", "--report", name)
rc, out = run(root, "--idea", "x", "--in", "No-Area", "--area", "Ops")
ok("N08-a-given-area-counts", rc == 0 and 'area: "[[Ops]]"' in read(root / "01-Projects/No-Area/ideas.md"), out)

# 9: the report
both = f"\n## {NEXT[0]}\n\n- [ ] x\n\n## {LOG[0]}\n\n- 2026-01-01 — y\n"
by_hand("Old-Bare")
(root / "01-Projects/Old-Bare/plan.md").write_text("# plan\n", encoding="utf-8")
(root / "01-Projects/Old-Bare/research").mkdir()
(root / "01-Projects/Old-Bare/research/found.md").write_text("# found\n", encoding="utf-8")
pack = {f"Templates/Demo-Pack/Project/{n}.md": f"# {n}\n" for n in ("project", "done", "remaining")}
pack |= {".vault-release/blueprints/demo-pack/installed.json": '{"version": "1.0.0", "files": {}}'}
pack |= {f"01-Projects/Packed/{n}.md": "# x\n" for n in ("Packed", "done", "remaining")}
for rel, text in pack.items():
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")
git(root, "add", "-A")
git(root, "commit", "-q", "-m", "old projects")
hand = by_hand("By-Hand", body="# mine\n" + both.replace(LOG[0], "Something else"))
before = tree(root)
rc, out = run(root, "--report")
rows = {r["project"].rsplit("/", 1)[1]: r for r in out.get("projects", [])}
ABOUT = [f"{d}/about.md" for d in ("decisions", "notes", "outputs", "research")]
ok("N09-the-tree-is-the-same", rc == 0 and tree(root) == before, out)
made = rows.get("Vault-Rebuild", {})
ok("N09-a-tool-made-project", made.get("on_template") is True and made["lacks"] == made["sections_missing"] == [], made)
ok("N09-it-needs-no-command", made and "complete" not in made and made["refused_next"] == [], made)
mine = rows.get("By-Hand", {})
ok("N09-a-hand-made-one-lacks-four", mine.get("on_template") is False and mine["lacks"] == ABOUT, mine)
lost = mine.get("sections_missing", [])
ok("N09-its-missing-section", len(lost) == 1 and all(n in lost[0] for n in LOG), lost)
told = [(r["rule"], r["path"]) for r in mine.get("refused_next", [])]
ok("N09-its-note-would-be-refused-next", told == [("TMPL", "01-Projects/By-Hand/By-Hand.md")], mine)
bare = rows.get("Old-Bare", {})
lost = bare.get("sections_missing", [])
ok("N09-both-sections", len(lost) == 2 and all(n in lost[0] for n in NEXT) and all(n in lost[1] for n in LOG), lost)
ok("N09-a-committed-note-is-not-listed", bare and bare["refused_next"] == [], bare)
ok("N09-no-row-for-a-repository-or-a-link", rows and "Team" not in rows and "Linked" not in rows, sorted(rows))
packed = rows.get("Packed", {})
ok("N09-a-pack-project", packed.get("pack") == "demo-pack" and "complete" not in packed, packed)
short = {n: r for n, r in rows.items() if r["lacks"]}
ok(
    "N09-each-incomplete-row-has-the-command",
    len(short) > 2 and all(f"--complete {n}" in r.get("complete", "") for n, r in short.items()),
    short,
)
rc, out = run(root, "--report", "By-Hand")
ok("N09-one-named-row", rc == 0 and out.get("projects") == [mine], out)
refused("N09-an-unknown-name", "--report", "Nowhere")

# 10: completing a project
before = tree(hand)
rc, out = run(root, "--complete", "By-Hand")
after = tree(hand)
ok("N10-adds-the-four-files", rc == 0 and sorted(set(after) - set(before)) == ABOUT, out)
ok("N10-touches-no-file", {k: after.get(k) for k in before} == before)
ok("N10-with-the-area-of-its-note", all(b'area: "[[Ops]]"' in after.get(f, b"") for f in ABOUT), after)
now = (run(root, "--report", "By-Hand")[1].get("projects") or [{}])[0]
ok("N10-the-report-then-says-so", now.get("on_template") is True, now)
rc, again = run(root, "--complete", "By-Hand")
ok("N10-a-second-run-adds-nothing", rc == 0 and again.get("added") == [] and tree(hand) == after, again)
arabic = _U(r"\u0645\u0634\u0631\u0648\u0639")  # "project"
other = by_hand(arabic)
rc, out = run(root, "--complete", arabic)
ok("N10-an-arabic-name", rc == 0 and sorted(set(tree(other)) - {f"{arabic}.md"}) == ABOUT, out)
(root / "01-Projects/No-Note").mkdir()
(root / "01-Projects/No-Note/plan.md").write_text("x\n", encoding="utf-8")
refused("N10-no-note-and-no-area", "--complete", "No-Note", says="--area")
refused("N10-an-empty-area", "--complete", "Empty-Area", says="--area")
refused("N10-a-pack-project", "--complete", "Packed", "--area", "Ops", says="demo-pack")
refused("N10-a-repository", "--complete", "Team", "--area", "Ops", says="repository")
rc, out = run(root, "--complete", "No-Note", "--area", "Ops")
ok("N10-the-note-is-made-too", rc == 0 and "No-Note.md" in "".join(out.get("added", [])), out)
ok("N10-and-its-root-note-is-listed", [r["rule"] for r in out.get("refused_next", [])] == ["PLACE"], out)
ok("N10-with-a-fix-line", all(r.get("fix") for r in out.get("refused_next", [{}])), out)
rc, out = run(root, "--complete", "Old-Bare")
ok("N10-an-old-project-has-an-empty-list", rc == 0 and out.get("refused_next") == [], out)
lone = Path(tempfile.mkdtemp(prefix="np-lone-"))
shutil.copytree(root / "AI-Agent", lone / "AI-Agent")
shutil.copytree(root / "02-Areas", lone / "02-Areas")
shutil.copytree(root / "01-Projects/Vault-Rebuild", lone / "01-Projects/Vault-Rebuild")
rc, out = run(lone, "--report")
ok("N10-the-report-works-with-no-git", rc == 0 and len(out.get("projects", [])) == 1, out)

# 12: the help, and the commands an agent reads when it needs them
r = subprocess.run(
    [sys.executable, str(HERE / "new_project.py"), "--help"],
    capture_output=True,
    text=True,
    encoding="utf-8",
    env=ENV,
    check=False,
)
wanted = ["--idea", "--research", "--decision", "--agents-file", "--report", "--complete"]
shown = [f for f in wanted if re.search(rf"(?m)^\s*e\.g\. new_project\.py {f}\b", r.stdout)]
ok("N12-each-form-has-an-example", r.returncode == 0 and shown == wanted, r.stdout)
rc, made = run(root, "Fresh", "--area", "Ops")
for tag, out, name in (("made", made, "Fresh"), ("completed", again, "By-Hand")):
    said = out.get("next", {})
    kinds = ("idea", "research", "decision")
    good = all(f"new_project.py --{k} " in said.get(k, "") and f"--in {name}" in said[k] for k in kinds)
    ok(f"N12-the-next-commands-{tag}", good and len(said) == 3, out)
USAGE = {
    "no-form": (),
    "two-forms": ("--idea", "x", "--complete", "By-Hand"),
    "a-name-and-a-form": ("Name", "--report"),
    "no-project": ("--idea", "x"),
    "no-area": ("Name",),
}
for tag, a in USAGE.items():
    r = subprocess.run(
        [sys.executable, str(HERE / "new_project.py"), *a, "--root", str(root)],
        capture_output=True,
        env=ENV,
        check=False,
    )
    ok(f"N12-usage-{tag}", r.returncode == 2 and not r.stdout, r.stdout)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"NEW-PROJECT-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
