#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests of note_migrate.py (Stratum-Harness S3 B2): migrations and vaults live in temporary folders.

Every refusal case asserts the exit code, the REFUSED verdict and an unchanged vault, so a crash never passes as a
refusal. Usage: AI-Agent/vault-python AI-Agent/scripts/note_migrate-tests.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import note_migrate as NM
import restore_pre_upgrade as RP

TOOL = HERE / "note_migrate.py"
SHIPPED = HERE / "migrations" / "notes"
LEDGER = ".vault-release/note-migrations.json"
R: list[tuple[str, bool, str]] = []
TMP = Path(tempfile.mkdtemp(prefix="note-migrate-tests-"))
ERRORS = (NotImplementedError, OSError, LookupError, TypeError, ValueError, AttributeError, RuntimeError)
FREE = shutil.disk_usage(TMP).__class__

NOTES = {
    "00-Inbox/plain.md": b"---\ntitle: a\n---\nbody\n",
    "00-Inbox/Spaced name.md": b"---\ntype: note\ntags:\n  - x\n---\n\nbody\n",
    "05-Zettelkasten/with-id.md": b"---\nid: 0192f0c1-0000-7000-8000-000000000001\ntitle: b\n---\nbody\n",
    "00-Inbox/no-fm.md": b"just a body\n",
    "00-Inbox/crlf.md": b"---\r\ntitle: c\r\n---\r\nbody\r\n",
    "00-Inbox/bom.md": "\ufeff---\ntitle: d\n---\n".encode(),
    "00-Inbox/latin1.md": b"---\ntitle: caf\xe9\n---\n",
    "00-Inbox/unclosed.md": b"---\ntitle: e\nbody\n",
    "00-Inbox/flow.md": b"---\n{a: 1}\n---\n",
    "AI-Agent/outside.md": b"---\ntitle: f\n---\n",
}
LINK = "00-Inbox/link.md"
REASONS = {
    "00-Inbox/no-fm.md": "no frontmatter",
    "00-Inbox/crlf.md": "CR line ends",
    "00-Inbox/bom.md": "byte-order mark",
    "00-Inbox/latin1.md": "not UTF-8",
    "00-Inbox/unclosed.md": "frontmatter not closed",
    "00-Inbox/flow.md": "frontmatter not a plain block mapping",
    LINK: "symlink",
    "05-Zettelkasten/with-id.md": "has id",
}
CHANGED = {"00-Inbox/plain.md", "00-Inbox/Spaced name.md"}

HEAD = 'ID = "{id}"\nNEEDS_ID = {needs}\nPREFIXES = ("00-Inbox/", "05-Zettelkasten/")\n\n\ndef transform(rel, text):\n'
CLOSE = (
    "    lines = text.splitlines(keepends=True)\n"
    '    close = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")\n'
)
ADD_KEY = CLOSE + (
    '    if any(ln.startswith("{key}:") for ln in lines[1:close]):\n'
    "        return text\n"
    '    return "".join(lines[:close] + ["{key}: {value}\\n"] + lines[close:])\n'
)
BODIES = {
    "change": '    return text.replace("title: a\\n", "title: A\\n")\n',
    "remove": CLOSE + '    return "".join(lines[: close - 1] + lines[close:])\n',
    "twice": CLOSE + '    return "".join(lines[:close] + ["n: 1\\n"] + lines[close:])\n',
    "raise": '    raise ValueError("boom")\n',
}


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), str(got)[:800]))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def mig(mid: str, needs: bool = False, body: str = "", key: str = "reviewed", value: str = "false") -> tuple[str, str]:
    """(file name, source) of one migration; the default body adds `key: value` before the closing fence."""
    text = HEAD.format(id=mid, needs=needs) + (body or ADD_KEY.format(key=key, value=value))
    return f"{mid}.py", text


ADD = mig("0001-add-reviewed-key")


def vault(name: str) -> Path:
    v = TMP / name
    for rel, data in NOTES.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_bytes(data)
    os.symlink("plain.md", v / LINK)
    return v


def migdir(name: str, *files: tuple[str, str]) -> Path:
    d = TMP / f"migs-{name}"
    d.mkdir()
    for fname, text in files:
        (d / fname).write_text(text, encoding="utf-8")
    return d


def never(_prompt: str) -> str:
    raise RuntimeError("the tool asked for a confirmation")


def answer(word: str) -> Callable[[str], str]:
    def ask(_prompt: str) -> str:
        return word

    return ask


def eof(_prompt: str) -> str:
    raise EOFError


def run(v: Path, migs: Path, *args: str, ask: Callable[[str], str] = never, free: int | None = None) -> tuple[int, str]:
    """note_migrate.main in process: (exit code, printed lines); a crash returns -1 so it never counts as a refusal."""
    lines: list[str] = []

    def du(path: Path) -> object:
        return FREE(10**12, 10**12 - free, free) if free is not None else shutil.disk_usage(path)

    argv = ["--vault", str(v), "--migrations", str(migs), *args]
    try:
        rc = NM.main(argv, out=lines.append, ask=ask, disk_usage=du)
    except ERRORS as e:
        return -1, f"CRASH {e!r} " + "\n".join(lines)
    return rc, "\n".join(lines)


def snap(v: Path) -> dict[str, str]:
    """Every file and link of the vault (the backups folder aside): rel -> sha256 or link target."""
    out = {}
    for p in sorted(v.rglob("*")):
        rel = p.relative_to(v).as_posix()
        if rel.startswith(".vault-release/backups"):
            continue
        if p.is_symlink():
            out[rel] = "link:" + os.readlink(p)
        elif p.is_file():
            out[rel] = sha(p.read_bytes())
    return out


def refused(name: str, rc: int, text: str, before: dict, v: Path) -> None:
    ok(name, rc == 1 and "REFUSED" in text and snap(v) == before and not (v / ".vault-release").exists(), (rc, text))


def c_bad_migration_file() -> None:
    v = vault("badid")
    before = snap(v)
    rc, t = run(
        v, migdir("badid", ("0001-a.py", HEAD.format(id="0002-b", needs=False) + "    return text\n")), "--check"
    )
    ok("L1-a-migration-whose-ID-is-not-its-file-name-stops-with-rc-2", rc == 2 and "note_migrate:" in t, (rc, t))
    ok("L1-and-writes-nothing", snap(v) == before)


def c_rehearse() -> None:
    v, dest = vault("reh"), TMP / "reh-out"
    before = snap(v)
    rc, t = run(v, migdir("reh", ADD), "--rehearse", str(dest))
    ok("T4-rehearsal-rc-0", rc == 0, (rc, t))
    ok("T4-rehearsal-writes-nothing-to-the-vault", snap(v) == before)
    patch = (dest / "diff.patch").read_text(encoding="utf-8")
    ok("T4-patch-shows-each-added-line", patch.count("\n+reviewed: false") == len(CHANGED), patch)
    ok("T4-patch-names-each-changed-note", all(f"+++ b/{rel}" in patch for rel in CHANGED), patch)
    copies = {p.relative_to(dest / "notes").as_posix() for p in (dest / "notes").rglob("*.md")}
    ok("T4-rehearsal-holds-only-the-touched-notes", copies == CHANGED, copies)
    rows = [ln.split("\t") for ln in (dest / "skip-list.tsv").read_text(encoding="utf-8").splitlines()]
    got = {r[1]: r[2] for r in rows if len(r) == 3}
    ok("T3-skip-list-file-has-each-reason", got == REASONS, got)
    for rel, why in REASONS.items():
        ok(f"T3-skip-printed-{why.replace(' ', '-')}", f"{rel}: {why}" in t, t)
    ok("T4-out-of-prefix-note-untouched", "AI-Agent/outside.md" not in patch + t)


def c_rehearse_inside_vault() -> None:
    v = vault("rehin")
    before = snap(v)
    rc, t = run(v, migdir("rehin", ADD), "--rehearse", str(v / "rehearsal"))
    ok("T4-rehearsal-folder-inside-the-vault-refused-rc-2", rc == 2 and snap(v) == before, (rc, t))


def c_needs_id() -> None:
    v, dest = vault("needid"), TMP / "needid-out"
    rc, t = run(
        v,
        migdir("needid", mig("0002-add-source-key", needs=True, key="source", value="vault")),
        "--rehearse",
        str(dest),
    )
    rows = [ln.split("\t") for ln in (dest / "skip-list.tsv").read_text(encoding="utf-8").splitlines()]
    got = {r[1]: r[2] for r in rows if len(r) == 3}
    ok(
        "D7-needs-id-skips-and-lists-notes-without-id",
        rc == 0 and {got.get(r) for r in CHANGED} == {"no id"},
        (rc, got),
    )
    ok("D7-needs-id-changes-the-note-with-id", (dest / "notes" / "05-Zettelkasten/with-id.md").is_file(), t)


def c_refusals() -> None:
    for kind, body in BODIES.items():
        v = vault(f"bad-{kind}")
        before = snap(v)
        rc, t = run(v, migdir(f"bad-{kind}", mig(f"0001-bad-{kind}", body=body)), "--apply", "--yes")
        refused(f"T2-{kind}-migration-refused-rc-1-REFUSED-nothing-written", rc, t, before, v)
    v, dest = vault("bad-reh"), TMP / "bad-reh-out"
    before = snap(v)
    rc, t = run(v, migdir("bad-reh", mig("0001-bad-change", body=BODIES["change"])), "--rehearse", str(dest))
    refused("T2-refused-rehearsal-rc-1-REFUSED", rc, t, before, v)
    ok("T2-refused-rehearsal-writes-no-folder", not dest.exists())


def ledger(v: Path) -> dict:
    return json.loads((v / LEDGER).read_text(encoding="utf-8"))


def c_apply_restore() -> None:
    v, m, dest = vault("apply"), migdir("apply", ADD), TMP / "apply-out"
    run(v, m, "--rehearse", str(dest))
    before = snap(v)
    rc, t = run(v, m, "--apply", "--yes")
    ok("T1-apply-rc-0", rc == 0, (rc, t))
    same = all((v / rel).read_bytes() == (dest / "notes" / rel).read_bytes() for rel in CHANGED)
    ok("D8-applied-bytes-equal-the-rehearsal-copies", same)
    entry = (ledger(v).get("applied") or [{}])[0]
    want = {rel: {"before": sha(NOTES[rel]), "after": sha((v / rel).read_bytes())} for rel in CHANGED}
    ok(
        "D5-ledger-entry-keeps-each-note-sha-before-and-after",
        entry.get("id") == ADD[0][:-3] and entry.get("notes") == want,
        entry,
    )
    ok("S3-1-end-line-names-the-restore-command", "restore_pre_upgrade.py --from .vault-release/backups/" in t, t)
    applied = snap(v)
    rc2, t2 = run(v, m, "--apply", "--yes")
    ok("D5-a-ledger-entry-stops-a-re-run", rc2 == 0 and "nothing to do" in t2, (rc2, t2))
    ok("D5-the-re-run-writes-nothing", snap(v) == applied and len(RP.backups(v)) == 1, RP.backups(v))
    lines: list[str] = []
    rrc = RP.restore(v, RP.backups(v)[-1], out=lines.append)
    ok("T1-backup-then-restore-gives-identical-bytes", rrc == 0 and snap(v) == before, (rrc, lines))


def c_idempotent() -> None:
    cases = [("fixture", ADD)]
    if SHIPPED.is_dir():
        cases += [(p.stem, (p.name, p.read_text(encoding="utf-8"))) for p in sorted(SHIPPED.glob("[0-9]*.py"))]
    for name, file in cases:
        v, m = vault(f"idem-{name}"), migdir(f"idem-{name}", file)
        rc, t = run(v, m, "--apply", "--yes")
        (v / LEDGER).rename(TMP / f"idem-{name}-ledger.json")
        p = NM.plan(v, NM.load_dir(m), NM.load_ledger(v))
        ok(
            f"D15-{name}-without-the-ledger-a-second-run-gives-0-changes",
            rc == 0 and p["changes"] == {},
            (rc, t, p.get("changes")),
        )


def c_reverted() -> None:
    v, m = vault("rev"), migdir("rev", ADD)
    run(v, m, "--apply", "--yes")
    edited = (v / "00-Inbox/Spaced name.md").read_bytes() + b"a line the user wrote\n"
    (v / "00-Inbox/plain.md").write_bytes(NOTES["00-Inbox/plain.md"])
    (v / "00-Inbox/Spaced name.md").write_bytes(edited)
    rc, t = run(v, m, "--check")
    ok(
        "S3-3-check-reports-the-reverted-note",
        rc == 1 and "REVERTED 00-Inbox/plain.md" in t and "0 pending, 1 reverted" in t,
        (rc, t),
    )
    ok("S3-3-check-does-not-call-a-user-edit-reverted", "Spaced name" not in t, t)
    rc, t = run(v, m, "--apply", "--yes")
    got = (v / "00-Inbox/plain.md").read_bytes()
    ok(
        "S3-3-apply-re-applies-the-note-with-its-before-hash",
        rc == 0 and sha(got) == ledger(v)["applied"][0]["notes"]["00-Inbox/plain.md"]["after"],
        (rc, t),
    )
    ok("S3-3-a-user-edited-note-is-left-alone", (v / "00-Inbox/Spaced name.md").read_bytes() == edited)
    ok("S3-3-one-ledger-entry-after-the-re-apply", len(ledger(v)["applied"]) == 1, ledger(v))
    rc, t = run(v, m, "--check")
    ok("S3-3-check-clean-after-the-re-apply", rc == 0 and "0 pending, 0 reverted" in t, (rc, t))


def c_free_space() -> None:
    v = vault("free")
    before = snap(v)
    rc, t = run(v, migdir("free", ADD), "--apply", "--yes", free=1000)
    refused("S3-1-free-space-refusal-rc-1-REFUSED-nothing-written", rc, t, before, v)
    ok("S3-1-free-space-refusal-says-why", "free space" in t, t)


def c_confirm() -> None:
    for name, ask in (("no", answer("n")), ("eof", eof)):
        v = vault(f"ask-{name}")
        before = snap(v)
        rc, t = run(v, migdir(f"ask-{name}", ADD), "--apply", ask=ask)
        ok(
            f"S3-3-answer-{name}-cancels-rc-1-nothing-written",
            rc == 1 and "cancelled" in t and snap(v) == before,
            (rc, t),
        )
        ok(f"S3-3-sync-warning-before-the-prompt-{name}", "pause" in t.lower() and "sync" in t.lower(), t)
    v = vault("ask-yes")
    rc, t = run(v, migdir("ask-yes", ADD), "--apply", ask=answer("y"))
    ok("S3-3-answer-y-applies", rc == 0 and (v / LEDGER).is_file(), (rc, t))
    v = vault("ask-flag")
    rc, t = run(v, migdir("ask-flag", ADD), "--apply", "--yes")
    ok("S3-3-yes-flag-applies-without-asking", rc == 0 and (v / LEDGER).is_file(), (rc, t))
    ok(
        "S3-3-sync-warning-before-the-writes-with-yes",
        "pause phone sync" in t and t.index("pause phone sync") < t.index("NOTE-MIGRATE applied"),
        t,
    )


def c_check() -> None:
    v, m = vault("check"), migdir("check", ADD)
    rc, t = run(v, m, "--check")
    ok("CHK-pending-listed-rc-1", rc == 1 and "PENDING  0001-add-reviewed-key" in t and "1 pending" in t, (rc, t))
    run(v, m, "--apply", "--yes")
    rc, t = run(v, m, "--check")
    ok("CHK-clean-after-apply-rc-0", rc == 0 and "0 pending, 0 reverted" in t, (rc, t))


def c_chain() -> None:
    v, m = vault("chain"), migdir("chain", ADD, mig("0002-add-status-key", key="status", value="draft"))
    before = snap(v)
    rc, t = run(v, m, "--apply", "--yes")
    text = (v / "00-Inbox/plain.md").read_text(encoding="utf-8")
    want = "---\ntitle: a\nreviewed: false\nstatus: draft\n---\nbody\n"
    ok("CH-two-pending-migrations-apply-in-order", rc == 0 and text == want, (rc, t, text))
    ok(
        "CH-ledger-records-both",
        [e["id"] for e in ledger(v)["applied"]] == ["0001-add-reviewed-key", "0002-add-status-key"],
    )
    RP.restore(v, RP.backups(v)[-1], out=lambda _s: None)
    ok("CH-one-restore-returns-both", snap(v) == before)


def c_projects() -> None:
    """S16 P3: a folder holding .stratum-project is a project repository: nothing under it is planned or written, at
    any depth; the plan names each project once for two migrations; the vault's notes beside it are migrated."""
    v = vault("proj")
    planted = {
        "00-Inbox/team-site/.stratum-project": b"name: team-site\n",
        "00-Inbox/team-site/notes/meeting.md": b"---\ntitle: m\n---\nbody\n",
        "00-Inbox/team-site/README.md": b"---\ntitle: r\n---\n",
        "05-Zettelkasten/a/b/.stratum-project": b"name: b\n",
        "05-Zettelkasten/a/b/c/deep.md": b"---\ntitle: d\n---\n",
    }
    for rel, data in planted.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_bytes(data)
    before = {rel: sha(data) for rel, data in planted.items()}
    rc, t = run(v, migdir("proj", ADD, mig("0002-add-seen-key", key="seen")), "--apply", "--yes")
    ok("P3-apply-rc-0", rc == 0, (rc, t))
    ok("P3-project-files-unchanged", {rel: sha((v / rel).read_bytes()) for rel in planted} == before, t)
    ok("P3-vault-note-beside-it-migrated", b"seen: false" in (v / "00-Inbox/plain.md").read_bytes(), t)
    once = all(t.count(f"PROJECT {p}:") == 1 for p in ("00-Inbox/team-site", "05-Zettelkasten/a/b"))
    ok("P3-plan-names-each-project-once", once and "team-site/" not in t and "a/b/c" not in t, t)


def proc(*args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(TOOL), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def c_process() -> None:
    v, m = vault("proc"), migdir("proc", ADD)
    r = proc("--vault", str(v), "--migrations", str(m), "--check")
    ok(
        "P1-imports-and-runs-on-the-standard-library-alone",
        r.returncode == 1 and "NOTE-MIGRATE check" in r.stdout,
        r.stdout + r.stderr,
    )
    before = snap(v)
    r = proc("--vault", str(v), "--migrations", str(m), "--apply", stdin="n\n")
    ok(
        "P2-a-real-prompt-answered-n-cancels",
        r.returncode == 1 and "cancelled" in r.stdout and snap(v) == before,
        r.stdout + r.stderr,
    )
    bad = migdir("proc-bad", mig("0001-bad-change", body=BODIES["change"]))
    r = proc("--vault", str(v), "--migrations", str(bad), "--apply", "--yes")
    refused("P3-a-real-process-refusal-rc-1-REFUSED", r.returncode, r.stdout + r.stderr, before, v)


CASES = [
    c_bad_migration_file,
    c_rehearse,
    c_rehearse_inside_vault,
    c_needs_id,
    c_refusals,
    c_apply_restore,
    c_idempotent,
    c_reverted,
    c_free_space,
    c_confirm,
    c_check,
    c_chain,
    c_projects,
    c_process,
]

try:
    for case in CASES:
        try:
            case()
        except ERRORS as e:
            ok(f"{case.__name__}-ran-without-a-crash", False, repr(e))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

failed = [r for r in R if not r[1]]
for name, _, got in failed:
    print(f"FAIL {name} -> {got}")
print(f"NOTE-MIGRATE-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
