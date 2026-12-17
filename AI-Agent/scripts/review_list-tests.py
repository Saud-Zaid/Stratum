# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for review_list (S10 M26), through the real entry point on a temporary git repository (every GIT_*
variable stripped first): a note edited after its `reviewed:` date is listed; one reviewed on or after its last commit
is not; one with no `reviewed:` is listed; a note outside the scope or last committed before the cadence window is not
(negative controls); owner.md settings change the cadence and the scope; `--write` writes 00-Inbox/Review-Queue.md
whose frontmatter meets the vault schema (registered keys, the note contract's required keys and values) and that
keeps its id and created date on a rewrite and never lists itself; outside a repository the tool exits 1.
Usage: review_list-tests"""

from __future__ import annotations

import datetime
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from _vaultlib import class_of, load_frontmatter, resolve_classes, run_git, scrub_git_env

HERE = Path(__file__).resolve().parent
TOOL = HERE / "review_list.py"
SCHEMA = HERE.parent / "schema" / "frontmatter.yaml"
IDENT = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")
TODAY = datetime.date.today()
R: list[tuple[str, bool, object]] = []

scrub_git_env()  # a hook's GIT_DIR must never point the fixture repository at the vault
ROOT = Path(tempfile.mkdtemp(prefix="review-list-tests-"))


def ok(name: str, cond: object, got: object = "") -> None:
    """Record one test result."""
    R.append((name, bool(cond), got))


def day(offset: int) -> datetime.date:
    """Today shifted by `offset` days."""
    return TODAY + datetime.timedelta(days=offset)


def env_at(offset: int) -> dict:
    """A GIT_*-free environment plus only the two commit dates, set to noon `offset` days from today."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    stamp = f"{day(offset).isoformat()}T12:00:00"
    env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = stamp
    return env


def note(reviewed: datetime.date | None) -> str:
    """A small note, with a `reviewed:` date when one is given."""
    extra = f"reviewed: {reviewed.isoformat()}\n" if reviewed else ""
    return f"---\ntags:\n  - test\ncreated: 2026-01-01\n{extra}---\n\n# Note\n\nbody\n"


def commit(repo: Path, offset: int, files: dict[str, str]) -> None:
    """Write `files` and commit them with the commit date `offset` days from today."""
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    run_git(repo, *IDENT, "add", "-A", env=env_at(offset), check=True)
    run_git(repo, *IDENT, "commit", "-q", "-m", f"at {offset}", env=env_at(offset), check=True)


def cli(repo: Path, *args: str) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of review_list.py run on `repo` through VAULT."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["VAULT"] = str(repo)
    r = subprocess.run(
        [sys.executable, str(TOOL), *args],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )
    return r.returncode, r.stdout, r.stderr


def listed(out: str) -> set[str]:
    """The paths of the printed list."""
    return {ln.split("\t")[2] for ln in out.splitlines() if ln.count("\t") == 2}


def fixture() -> Path:
    """A repository whose history covers every case, oldest commit first."""
    repo = ROOT / "vault"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main", env=env_at(0), check=True)
    commit(repo, -20, {"03-Resources/old.md": note(None), "01-Projects/edited.md": note(None)})
    commit(repo, -3, {"01-Projects/reviewed.md": note(day(-1))})  # reviewed a day after its last commit
    commit(repo, -2, {"01-Projects/edited.md": note(day(-5)), "01-Projects/same-day.md": note(day(-2))})
    commit(
        repo,
        -1,
        {
            "02-Areas/unreviewed.md": note(None),
            "01-Projects/caf\u00e9 note.md": note(None),
            "05-Zettelkasten/outside.md": note(None),
            "01-Projects/data.txt": "not a note\n",
        },
    )
    return repo


def owner(repo: Path, lines: list[str]) -> None:
    """Write AI-Agent/owner.md with the given setting lines (uncommitted: the tool reads the file)."""
    p = repo / "AI-Agent" / "owner.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "---\ntags:\n  - ai-agent\n---\n# Owner\n\n- name (what should I call you?): T\n"
        + "".join(ln + "\n" for ln in lines),
        encoding="utf-8",
    )


def meta_of(text: str) -> dict:
    """The frontmatter mapping of a written file, {} when it has none."""
    m = re.match(r"---\n(.*?)^---$", text, re.S | re.M)
    return load_frontmatter(m.group(1))[0] if m else {}


def schema_problems(rel: str, text: str) -> list[str]:
    """What the vault's frontmatter schema refuses in one note: YAML, class keys, the contract's keys and values."""
    m = re.match(r"---\n(.*?)^---$", text, re.S | re.M)
    if not m:
        return ["no frontmatter block"]
    fm, err = load_frontmatter(m.group(1))
    schema = yaml.safe_load(SCHEMA.read_text(encoding="utf-8"))
    contract, keys = schema["contract"], schema["keys"]
    classes, _ = resolve_classes(schema["classes"])
    name = class_of(rel, fm, classes, schema.get("unclassed_ok", []))
    out = [f"yaml: {err}"] if err else []
    out += [f"unregistered key {k}" for k in fm if k not in keys]
    out += [f"missing contract key {k}" for k in contract["required"] if k not in fm]
    if name is None and not any(rel.startswith(p) for p in schema.get("unclassed_ok", [])):
        out.append("matches no class")
    if name is not None:
        allowed = set(classes[name].get("required", [])) | set(classes[name].get("optional", []))
        out += [f"key {k} not allowed for class {name}" for k in fm if k not in allowed]
    out += [] if fm.get("type") in contract["types"] else [f"type {fm.get('type')!r}"]
    out += [] if fm.get("privacy") in contract["privacy"] else [f"privacy {fm.get('privacy')!r}"]
    created = fm.get("created")
    out += (
        []
        if isinstance(created, datetime.date) and not isinstance(created, datetime.datetime)
        else ["created not a date"]
    )
    out += [] if isinstance(fm.get("tags"), list) and fm["tags"] else ["tags not a list"]
    out += [] if len(str(fm.get("summary", ""))) <= keys["summary"]["max_chars"] else ["summary too long"]
    out += (
        []
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", str(fm.get("id")))
        else ["id not uuid7"]
    )
    return out


def default_tests(repo: Path) -> None:
    """The defaults (no owner.md): cadence 7 days, scope 00-Inbox 01-Projects 02-Areas 03-Resources."""
    rc, out, err = cli(repo)
    got = listed(out)
    ok("T01-exit-0-and-header", rc == 0 and out.startswith("REVIEW-LIST 3 notes (cadence 7 days;"), (rc, out, err))
    ok("T02-edited-after-reviewed-is-listed", "01-Projects/edited.md" in got, got)
    ok("T03-reviewed-after-last-commit-is-not", "01-Projects/reviewed.md" not in got, got)
    ok("T04-no-reviewed-is-listed", "02-Areas/unreviewed.md" in got, got)
    ok("T05-non-ascii-path-read-whole", "01-Projects/caf\u00e9 note.md" in got, got)
    ok("T06-reviewed-same-day-as-commit-is-not", "01-Projects/same-day.md" not in got, got)
    ok("T07-outside-scope-is-not (control)", "05-Zettelkasten/outside.md" not in got, got)
    ok("T08-older-than-cadence-is-not (control)", "03-Resources/old.md" not in got, got)
    ok("T09-non-markdown-is-not", not any(p.endswith(".txt") for p in got), got)
    row = next((ln for ln in out.splitlines() if ln.endswith("\t01-Projects/edited.md")), "")
    ok("T10-row-shows-last-commit-and-reviewed", row == f"{day(-2)}\t{day(-5)}\t01-Projects/edited.md", row)
    ok("T11-plain-run-writes-nothing", not (repo / "00-Inbox" / "Review-Queue.md").exists(), "")


def owner_tests(repo: Path) -> None:
    """owner.md settings move the window and the scope; an «(ask)» or invalid value keeps the default."""
    owner(repo, ["- review_cadence_days (how many days back does the review list look?): 30"])
    got = listed(cli(repo)[1])
    ok("T12-owner-cadence-30-reaches-the-old-note", "03-Resources/old.md" in got, got)
    owner(repo, ["- review_scope (which folders does the review list cover?): `05-Zettelkasten`, 02-Areas/"])
    got = listed(cli(repo)[1])
    ok("T13-owner-scope-replaces-the-default", got == {"05-Zettelkasten/outside.md", "02-Areas/unreviewed.md"}, got)
    owner(repo, ["- review_cadence_days (how many days?): (ask)", "- review_scope (which folders?): (ask)"])
    rc, out, _ = cli(repo)
    ok(
        "T14-ask-values-keep-the-defaults",
        rc == 0 and "cadence 7 days; scope 00-Inbox/ 01-Projects/ 02-Areas/ 03-Resources/" in out,
        out,
    )
    owner(repo, ["- review_cadence_days (how many days?): 0"])
    ok("T15-invalid-cadence-keeps-the-default", "cadence 7 days" in cli(repo)[1], "")
    owner(repo, [])  # back to the defaults for the --write group


def write_tests(repo: Path) -> None:
    """--write: a schema-valid review view that lists the same notes, keeps its id and created, never lists itself."""
    rc, out, err = cli(repo, "--write")
    queue = repo / "00-Inbox" / "Review-Queue.md"
    text = queue.read_text(encoding="utf-8") if queue.is_file() else ""
    ok("T16-write-exit-0-and-file", rc == 0 and text and "wrote 00-Inbox/Review-Queue.md" in out, (rc, out, err))
    problems = schema_problems("00-Inbox/Review-Queue.md", text) if text else ["no file"]
    ok("T17-queue-frontmatter-meets-the-schema", not problems, problems)
    links = set(re.findall(r"\[\[([^\]]+)\]\]", text))
    want = {"01-Projects/edited", "02-Areas/unreviewed", "01-Projects/caf\u00e9 note"}
    sections = re.findall(r"(?m)^## (.+)$", text)
    ok(
        "T18-queue-links-the-listed-notes-by-folder",
        links == want and sections == ["01-Projects (2)", "02-Areas (1)"],
        (links, sections),
    )
    ok("T19-queue-has-no-arabic", not re.search(r"[\u0600-\u06ff]", text), "")
    first = meta_of(text)
    commit(repo, 0, {"00-Inbox/Review-Queue.md": text})
    rc, out, err = cli(repo, "--write")
    second = meta_of(queue.read_text(encoding="utf-8")) if queue.is_file() else {}
    ok(
        "T20-rewrite-keeps-id-and-created",
        first and (first.get("id"), first.get("created")) == (second.get("id"), second.get("created")),
        (first, second, err),
    )
    ok("T21-committed-queue-does-not-list-itself", rc == 0 and "00-Inbox/Review-Queue.md" not in listed(out), (rc, out))
    owner(repo, ["- review_scope (which folders?): 04-Archive"])
    rc, out, _ = cli(repo, "--write")
    empty = queue.read_text(encoding="utf-8")
    ok(
        "T22-empty-list-writes-a-valid-empty-view",
        rc == 0
        and out.startswith("REVIEW-LIST 0 notes")
        and "Nothing to review." in empty
        and not schema_problems("00-Inbox/Review-Queue.md", empty),
        (rc, out, empty),
    )
    owner(repo, [])


def edge_tests() -> None:
    """The CLI contract and a directory that is not a repository."""
    plain = ROOT / "plain"
    plain.mkdir()
    rc, out, err = cli(plain)
    ok("T23-outside-a-repository-exits-1", rc == 1 and "git" in err and not out, (rc, out, err))
    rc, out, _ = cli(plain, "--help")
    ok("T24-help-exits-0", rc == 0 and "review_list" in out, rc)
    rc, out, err = cli(plain, "--bogus")
    ok("T25-unknown-flag-exits-2", rc == 2 and not out and err, (rc, err))


def main() -> int:
    """Run every group and print REVIEW-LIST-TESTS P/N."""
    repo = fixture()
    default_tests(repo)
    owner_tests(repo)
    write_tests(repo)
    edge_tests()
    passed = sum(1 for _, c, _ in R if c)
    print(f"REVIEW-LIST-TESTS {passed}/{len(R)}")
    for name, c, got in R:
        if not c:
            print(f"FAIL {name} :: {got}")
    return 0 if passed == len(R) else 1


if __name__ == "__main__":
    sys.exit(main())
