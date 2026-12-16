# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests for upgrade_core.py and restore_pre_upgrade.py. Releases are built in memory, every case works in a temporary
vault, and nothing touches the network. Usage: AI-Agent/vault-python AI-Agent/scripts/upgrade_core-tests.py"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import restore_pre_upgrade as RP
import upgrade_core as U

R = []
HERE = Path(__file__).resolve().parent


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


tmps = []


def tmp():
    d = Path(tempfile.mkdtemp(prefix="upgrade-"))
    tmps.append(d)
    return d


def release(version, files, critical=(), migrations=(), breaking=(), cli=(), fv=2):
    """files: {rel: (text, policy)} -> a Source over an in-memory directory tree."""
    d = tmp()
    entries = {}
    for rel, (text, pol) in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(text.encode("utf-8"))   # bytes, so Windows does not turn \n into \r\n and break the hash
        entries[rel] = {"sha256": U.sha256(text.encode("utf-8")), "policy": pol}
    man = {"format_version": fv, "version": version, "files": entries, "critical": list(critical), "migrations": list(migrations),
           "breaking_changes": list(breaking), "cli_migrations": list(cli)}
    (d / "release_manifest.json").write_text(json.dumps(man), encoding="utf-8", newline="")
    return U.Source.from_dir(d), d


def up(root, src, **kw):
    lines = []
    rc = U.run_upgrade(root, src, out=lines.append, **kw)
    return rc, "\n".join(lines)


def read(root, rel):
    return (root / rel).read_text(encoding="utf-8")


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def venv(root: Path) -> None:
    """A stand-in for the vault's .venv: its python is this interpreter (D14: verify runs only with a .venv)."""
    if os.name == "nt":  # a linked python.exe cannot start outside its install on Windows: make a real venv
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root / ".venv")], check=True)
        return
    py = root / ".venv" / "bin/python"
    py.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(sys.executable, py)


def main_run(root: Path, *args: str) -> tuple[int, str]:
    """upgrade_core.main with VAULT=root: (exit code, stdout and stderr)."""
    buf, old = io.StringIO(), os.environ.get("VAULT")
    os.environ["VAULT"] = str(root)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = U.main(list(args))
    finally:
        if old is None:
            os.environ.pop("VAULT", None)
        else:
            os.environ["VAULT"] = old
    return rc, buf.getvalue()


def unbacked(root: Path) -> dict:
    """The snapshot without the backups folder (a restore leaves the backups in place)."""
    return {k: v for k, v in snapshot(root).items() if not k.startswith(".vault-release/backups/")}


NOTE_MIG = "AI-Agent/scripts/migrations/notes/"
NOTE = "---\ntitle: a\n---\nbody\n"
MIG_HEAD = 'ID = "{}"\nNEEDS_ID = False\nPREFIXES = ("00-Inbox/",)\n\n\ndef transform(rel, text):\n'
MIG_ADD = MIG_HEAD.format("0001-add-reviewed-key") + (
    "    lines = text.splitlines(keepends=True)\n"
    '    close = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")\n'
    '    if any(ln.startswith("reviewed:") for ln in lines[1:close]):\n'
    "        return text\n"
    '    return "".join(lines[:close] + ["reviewed: false\\n"] + lines[close:])\n'
)
MIG_BAD = MIG_HEAD.format("0001-bad-change") + '    return text.replace("title: a", "title: A")\n'


try:
    # ---- the line-based merge
    base = "a\nb\nc\nd\ne\nf\ng\n"
    t, n = U._pure_python_diff3(base, "A\nb\nc\nd\ne\nf\ng\n", "a\nb\nc\nd\ne\nf\nG\n")
    ok("M01-distant-edits-merge-cleanly", n == 0 and t == "A\nb\nc\nd\ne\nf\nG\n", (n, t))
    t, n = U._pure_python_diff3(base, "a\nX\nc\nd\ne\nf\ng\n", "a\nY\nc\nd\ne\nf\ng\n")
    ok("M02-same-line-two-edits-conflict-with-markers", n == 1 and "<<<<<<< local" in t and "||||||| base" in t and ">>>>>>> upstream" in t, t)
    t, n = U._pure_python_diff3(base, "a\nX\nc\nd\ne\nf\ng\n", "a\nX\nc\nd\ne\nf\nG\n")
    ok("M03-the-same-change-on-both-sides-is-not-a-conflict", n == 0 and t == "a\nX\nc\nd\ne\nf\nG\n", (n, t))
    t, n = U._pure_python_diff3(base, "a\nX\nc\nd\ne\nf\ng\n", "a\nb\nY\nd\ne\nf\ng\n")
    ok("M04-adjacent-hunks-count-as-overlapping", n == 1, (n, t))
    t, n = U._pure_python_diff3("", "x\n", "y\n")
    ok("M05-two-different-additions-to-an-empty-base-conflict", n == 1)
    t, n = U._pure_python_diff3(base, base, "a\nb\nc\nd\ne\nf\nG\n")
    ok("M06-an-unchanged-local-takes-upstream", n == 0 and t.endswith("G\n"))
    t2, n2, eng = U.merge3(base, "A\nb\nc\nd\ne\nf\ng\n", "a\nb\nc\nd\ne\nf\nG\n")
    ok("M07-merge3-engine-agrees-with-the-pure-python-result-on-a-clean-merge", n2 == 0 and t2 == "A\nb\nc\nd\ne\nf\nG\n", (eng, n2, t2))
    t2, n2, eng = U.merge3(base, "a\nX\nc\nd\ne\nf\ng\n", "a\nY\nc\nd\ne\nf\ng\n")
    ok("M08-merge3-reports-the-conflict", n2 >= 1 and "<<<<<<<" in t2, (eng, n2))

    # ---- fresh install, no-op, multi-hop
    v100 = {"AI-Agent/core.py": ("core v1\n", "replace"), "AI-Agent/notes.md": ("# n\nl1\nl2\nl3\nl4\nl5\nl6\n", "merge"),
            "AI-Agent/gone.txt": ("old\n", "replace"), "user.md": ("mine\n", "keep"), "seed.md": ("seed\n", "add-only"),
            "cfg/plugins.json": ('["a"]\n', "union"), "cfg/app.json": ('{"x": 1}\n', "json-merge")}
    s100, _ = release("1.0.0", v100)
    root = tmp()
    rc, out = up(root, s100)
    ok("U01-fresh-install-adds-everything-and-records-the-release", rc == 0 and read(root, "AI-Agent/core.py") == "core v1\n" and json.loads(read(root, U.INSTALLED))["version"] == "1.0.0" and not (root / "user.md").exists(), out)
    ok("U02-merge-files-get-a-base-copy", read(root, ".vault-release/base/AI-Agent/notes.md").startswith("# n"))
    rc, out = up(root, s100)
    ok("U03-same-version-is-a-no-op", rc == 0 and "nothing to do" in out)
    ok("U04-check-is-clean-right-after-an-install", U.check(root, out=lambda *_: None) == 0)

    (root / "AI-Agent/notes.md").write_text("# n\nL1 mine\nl2\nl3\nl4\nl5\nl6\n", encoding="utf-8", newline="")      # a local edit near the top
    (root / "user.md").write_text("my own note\n", encoding="utf-8", newline="")
    (root / "cfg/plugins.json").write_text('["a", "mine"]\n', encoding="utf-8", newline="")
    (root / "cfg/app.json").write_text('{"x": 9}\n', encoding="utf-8", newline="")
    v110 = {"AI-Agent/core.py": ("core v2\n", "replace"), "AI-Agent/notes.md": ("# n\nl1\nl2\nl3\nl4\nl5\nL6 theirs\n", "merge"),
            "user.md": ("SHOULD NOT LAND\n", "keep"), "seed.md": ("seed 2\n", "add-only"), "AI-Agent/new.py": ("new\n", "replace"),
            "cfg/plugins.json": ('["a", "b"]\n', "union"), "cfg/app.json": ('{"x": 1, "y": 2}\n', "json-merge")}
    s110, _ = release("1.1.0", v110)
    snap = snapshot(root)
    rc, out = up(root, s110, dry_run=True)
    ok("U05-dry-run-prints-the-plan-and-writes-nothing", rc == 0 and "UPDATE  AI-Agent/core.py" in out and snapshot(root) == snap, out)
    rc, out = up(root, s110)
    ok("U06-replace-updates-an-unmodified-file-and-adds-new-ones", rc == 0 and read(root, "AI-Agent/core.py") == "core v2\n" and read(root, "AI-Agent/new.py") == "new\n", out)
    ok("U07-merge-keeps-the-local-edit-and-takes-the-upstream-one", read(root, "AI-Agent/notes.md") == "# n\nL1 mine\nl2\nl3\nl4\nl5\nL6 theirs\n", read(root, "AI-Agent/notes.md"))
    ok("U08-keep-and-add-only-are-never-overwritten", read(root, "user.md") == "my own note\n" and read(root, "seed.md") == "seed\n")
    ok("U09-union-and-json-merge-keep-local-values-and-add-upstream-ones", json.loads(read(root, "cfg/plugins.json")) == ["a", "mine", "b"] and json.loads(read(root, "cfg/app.json")) == {"x": 9, "y": 2}, (read(root, "cfg/plugins.json"), read(root, "cfg/app.json")))
    ok("U10-removed-upstream-and-unmodified-is-deleted", not (root / "AI-Agent/gone.txt").exists(), out)

    # ---- a second hop with a rename, a deletion and a replace conflict
    (root / "AI-Agent/new.py").write_text("new, edited locally\n", encoding="utf-8", newline="")
    v120 = {"AI-Agent/core.py": ("core v3\n", "replace"), "AI-Agent/new.py": ("new v2\n", "replace"), "lib/moved.py": ("core v3 moved\n", "replace"),
            "AI-Agent/notes.md": ("# n\nl1\nl2\nl3\nl4\nl5\nL6 theirs\n", "merge")}
    mig = [{"from": "1.1.0", "to": "1.2.0", "steps": [{"op": "rename", "from": "AI-Agent/core.py", "to": "lib/old_core.py"}, {"op": "delete", "path": "cfg/app.json"}]}]
    s120, _ = release("1.2.0", v120, migrations=mig)
    rc, out = up(root, s120)
    ok("H01-second-hop-applies-the-migration-then-the-content", (root / "lib/old_core.py").is_file() and not (root / "cfg/app.json").exists() and read(root, "lib/moved.py") == "core v3 moved\n", out)
    ok("H02-a-locally-edited-replace-file-is-kept-and-the-upstream-copy-is-parked", read(root, "AI-Agent/new.py") == "new, edited locally\n" and read(root, ".vault-release/conflicts/AI-Agent/new.py.upstream") == "new v2\n" and rc == 1, out)
    (root / "orphan.txt").write_text("x\n", encoding="utf-8", newline="")
    r7 = tmp()
    so1, _ = release("1.0.0", {"keep_me.txt": ("v1\n", "replace"), "stay.txt": ("s\n", "replace")})
    up(r7, so1)
    (r7 / "keep_me.txt").write_text("edited locally\n", encoding="utf-8", newline="")
    so2, _ = release("1.1.0", {"stay.txt": ("s\n", "replace")})
    rc7, out7 = up(r7, so2)
    ok("H03-a-removed-upstream-file-that-was-modified-locally-is-kept-and-reported", read(r7, "keep_me.txt") == "edited locally\n" and "orphan-kept" in out7 and rc7 == 1, out7)
    ok("H04-installed-version-is-the-new-one-and-the-conflicted-file-stays-modified-against-its-base", json.loads(read(root, U.INSTALLED))["version"] == "1.2.0" and U.check(root, out=lambda *_: None) == 1)

    # ---- critical conflict: HIGH conflict-skew writes nothing
    r2 = tmp()
    up(r2, s100)
    (r2 / "AI-Agent/core.py").write_text("locally changed core\n", encoding="utf-8", newline="")
    sk, _ = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace")}, critical=["AI-Agent/core.py"])
    snap = snapshot(r2)
    rc, out = up(r2, sk, dry_run=True)
    rc2, out2 = up(r2, sk)
    ok("C01-a-modified-critical-file-stops-the-upgrade-with-nothing-written-to-the-tree", rc == 1 and rc2 == 1 and "HIGH conflict-skew" in out2 and read(r2, "AI-Agent/core.py") == "locally changed core\n" and not (r2 / ".vault-release/backups").exists(), out2)

    # ---- merge conflict
    r3 = tmp()
    up(r3, s100)
    (r3 / "AI-Agent/notes.md").write_text("# n\nL1 mine\nl2\nl3\nl4\nl5\nl6\n", encoding="utf-8", newline="")
    sc, _ = release("1.1.0", {"AI-Agent/notes.md": ("# n\nL1 theirs\nl2\nl3\nl4\nl5\nl6\n", "merge")})
    rc, out = up(r3, sc)
    parked = (r3 / ".vault-release/conflicts/AI-Agent/notes.md")
    ok("C02-an-overlapping-merge-keeps-local-and-parks-a-file-with-markers", rc == 1 and "L1 mine" in read(r3, "AI-Agent/notes.md") and "<<<<<<<" in parked.read_text(encoding="utf-8") and "CONFLICT" in out, out)

    # ---- tamper, Zip Slip, archives
    r4 = tmp()
    st, d = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace")})
    (d / "AI-Agent/core.py").write_text("evil\n", encoding="utf-8", newline="")
    try:
        up(r4, st)
        raised = False
    except U.UpgradeError:
        raised = True
    ok("S01-a-member-that-does-not-match-the-manifest-hash-stops-everything", raised and not (r4 / "AI-Agent").exists())
    for bad in ("../x", "/etc/passwd", "a\\b", "C:/x", ".git/config", ""):
        try:
            U.safe_rel(bad)
            refused = False
        except U.UpgradeError:
            refused = True
        ok(f"S02-safe_rel-refuses-{bad!r}", refused)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("rel/release_manifest.json", json.dumps({"format_version": 2, "version": "1.0.0", "files": {"../evil.txt": {"sha256": "0" * 64, "policy": "replace"}}}))
    try:
        U.Source.from_zip_bytes(buf.getvalue(), "evil.zip")
        raised = False
    except U.UpgradeError:
        raised = True
    ok("S03-a-zip-slip-path-in-the-manifest-is-rejected", raised)
    zp = tmp() / "rel.zip"
    sd = Path(s110.label)
    with zipfile.ZipFile(zp, "w") as z:
        for f in sorted(sd.rglob("*")):
            if f.is_file():
                z.write(f, "stratum-1.1.0/" + f.relative_to(sd).as_posix())
    zs = U.Source.open(str(zp))
    ok("S04-a-zip-with-one-top-folder-is-read-in-memory", zs.manifest["version"] == "1.1.0" and zs.read("AI-Agent/core.py") == b"core v2\n")
    for spec, kw in (("gh:v1.1.0", {}), ("https://evil.example.com/r.zip", {"expect_sha": "a" * 64}), ("https://github.com/o/r/r.zip", {}), ("http://github.com/o/r/r.zip", {"expect_sha": "a" * 64}), (str(zp), {"expect_sha": "0" * 64}), (str(tmp()), {})):
        try:
            U.Source.open(spec, **kw)
            refused = False
        except U.UpgradeError:
            refused = True
        ok(f"S05-source-refused-{spec[:34]}", refused)
    for bad in (
        {"format_version": 4, "version": "1.0.0", "files": {}},
        {"format_version": 2, "version": "x.y", "files": {}},
        {"format_version": 2, "version": "1.0.0", "files": {"a": {"sha256": "1", "policy": "replace"}}},
        {"format_version": 2, "version": "1.0.0", "files": {"a": {"sha256": "0" * 64, "policy": "run-it"}}},
        {
            "format_version": 2,
            "version": "1.0.0",
            "files": {},
            "migrations": [{"from": "1.0.0", "to": "1.1.0", "steps": [{"op": "python", "path": "x.py"}]}],
        },
    ):
        try:
            U.load_manifest(json.dumps(bad).encode())
            refused = False
        except U.UpgradeError:
            refused = True
        ok(f"S06-manifest-refused-{str(bad)[:44]}", refused)
    m1 = U.load_manifest(json.dumps({"format_version": 1, "version": "1.0.0", "files": {}, "breaking_changes": [{"id": "x"}]}).encode())
    ok("S07-a-v1-manifest-has-no-review-items", m1["breaking_changes"] == [] and m1["critical"] == [])
    m3 = U.load_manifest(
        json.dumps(
            {
                "format_version": 3,
                "version": "1.0.0",
                "files": {"a": {"sha256": "0" * 64}},
                "critical": ["a"],
                "breaking_changes": [{"id": "x"}],
            }
        ).encode()
    )
    ok(
        "S07b-a-v3-manifest-a-release-with-note-migrations-reads-as-v2",
        (m3["format_version"], m3["critical"], m3["breaking_changes"]) == (3, ["a"], [{"id": "x"}]),
        m3,
    )

    # ---- breaking changes need --ack
    r5 = tmp()
    up(r5, s100)
    sb, _ = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace")}, breaking=[{"id": "BC-1", "summary": "flag renamed"}], cli=[{"old": "--a", "new": "--b", "since": "1.1.0"}])
    rc, out = up(r5, sb)
    pr = json.loads(read(r5, ".vault-release/pending-review.json")) if (r5 / ".vault-release/pending-review.json").is_file() else {}
    ok("B01-breaking-changes-stop-the-upgrade-and-write-pending-review", rc == 1 and read(r5, "AI-Agent/core.py") == "core v1\n" and [i["kind"] for i in pr.get("items", [])] == ["breaking_change", "cli_migration"], out)
    rc, out = up(r5, sb, ack=True)
    ok("B02-ack-lets-it-through-and-clears-the-pending-file", rc == 0 and read(r5, "AI-Agent/core.py") == "core v2\n" and not (r5 / ".vault-release/pending-review.json").exists(), out)

    # ---- backup and restore
    r6 = tmp()
    up(r6, s100)
    (r6 / "AI-Agent/core.py").write_text("core v1\n", encoding="utf-8", newline="")
    before = snapshot(r6)
    rc, out = up(r6, s110)
    ok("R01-the-upgrade-made-a-backup-before-writing", rc == 0 and len(RP.backups(r6)) == 1, out)
    ok("R02-the-tree-changed", snapshot(r6) != before and (r6 / "AI-Agent/new.py").exists())
    rc = RP.restore(r6, RP.backups(r6)[-1], out=lambda *_: None)
    after = {k: v for k, v in snapshot(r6).items() if not k.startswith(".vault-release/backups/") and not k.startswith(".vault-release/conflicts/")}
    prev = {k: v for k, v in before.items() if not k.startswith(".vault-release/backups/")}
    ok("R03-restore-puts-back-every-changed-file-byte-for-byte-and-removes-added-ones", rc == 0 and after == prev, sorted(set(after) ^ set(prev)))
    bz = RP.backups(r6)[-1]
    data = bytearray(bz.read_bytes())
    with zipfile.ZipFile(bz) as zf:
        members = {n: zf.read(n) for n in zf.namelist()}
    members["files/AI-Agent/core.py"] = b"tampered backup\n"
    with zipfile.ZipFile(bz, "w") as zf:
        for n, b in members.items():
            zf.writestr(n, b)
    snap = snapshot(r6)
    msgs = []
    rc_t = RP.restore(r6, bz, out=lambda *a: msgs.append(" ".join(map(str, a))))
    now = snapshot(r6)
    ok("R04-a-tampered-backup-is-refused-and-nothing-is-changed", rc_t == 1 and now == snap, (rc_t, msgs[:2], sorted(set(now) ^ set(snap))[:3]))
    (bz).write_bytes(b"not a zip")
    ok("R05-a-corrupt-backup-is-refused", RP.restore(r6, bz, out=lambda *_: None) == 1)

    # ---- the closing verification gate
    rv = tmp()
    up(rv, s100)
    venv(rv)
    (rv / "AI-Agent/scripts").mkdir(parents=True, exist_ok=True)
    (rv / "AI-Agent/scripts/audit.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8", newline="")
    sv, _ = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace")})
    rcv, outv = up(rv, sv, skip_verify=False)
    ok("V01-a-passing-audit-closes-the-upgrade-clean", rcv == 0 and "GATE CLEAR" in outv, outv)
    rv2 = tmp()
    up(rv2, s100)
    venv(rv2)
    (rv2 / "AI-Agent/scripts").mkdir(parents=True, exist_ok=True)
    (rv2 / "AI-Agent/scripts/audit.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8", newline="")
    rcv2, outv2 = up(rv2, sv, skip_verify=False)
    ok("V02-a-failing-audit-exits-1-and-names-the-restore-command", rcv2 == 1 and "restore_pre_upgrade.py --from .vault-release/backups/" in outv2, outv2)
    ok("V03-the-named-backup-restores-the-tree-after-a-failed-verification", RP.restore(rv2, RP.backups(rv2)[-1], out=lambda *_: None) == 0 and read(rv2, "AI-Agent/core.py") == "core v1\n")
    rv3 = tmp()
    up(rv3, s100)
    (rv3 / "AI-Agent/scripts").mkdir(parents=True, exist_ok=True)
    (rv3 / "AI-Agent/scripts/audit.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8", newline="")
    rcv3, outv3 = up(rv3, sv, skip_verify=False)
    ok(
        "V04-verify-without-a-venv-says-skipped-not-failed",
        rcv3 == 0 and "verify skipped" in outv3 and "FAILED" not in outv3,
        outv3,
    )

    # ---- S3 B4: note migrations ride on the upgrade (D6, D10, D12, D14)
    def noted() -> Path:
        r = tmp()
        up(r, s100)
        (r / "00-Inbox").mkdir()
        (r / "00-Inbox/a.md").write_text(NOTE, encoding="utf-8", newline="")
        (r / "00-Inbox/loose.md").write_text("no frontmatter\n", encoding="utf-8", newline="")
        return r

    _, d_bad = release(
        "1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace"), NOTE_MIG + "0001-bad-change.py": (MIG_BAD, "replace")}
    )
    s_add, d_add = release(
        "1.1.0",
        {"AI-Agent/core.py": ("core v2\n", "replace"), NOTE_MIG + "0001-add-reviewed-key.py": (MIG_ADD, "replace")},
    )
    n1 = noted()
    snap1 = snapshot(n1)
    rc, o = main_run(n1, "--from", str(d_bad), "--yes", "--no-sync", "--skip-verify")
    ok(
        "N01-a-refused-note-migration-stops-before-any-framework-write",
        rc == 1 and "REFUSED" in o and snapshot(n1) == snap1,
        (rc, o[-400:]),
    )
    n2 = noted()
    snap2 = snapshot(n2)
    rc, o = main_run(n2, "--from", str(d_add), "--dry-run")
    ok(
        "N02-dry-run-prints-the-note-count-and-skip-list",
        rc == 0 and "1 note(s) to change" in o and "00-Inbox/loose.md: no frontmatter" in o,
        (rc, o[-600:]),
    )
    ok(
        "N03-dry-run-shows-the-note-diff-and-writes-nothing",
        "+reviewed: false" in o and snapshot(n2) == snap2,
        o[-400:],
    )
    n3 = noted()
    snap3 = unbacked(n3)
    rc, o = main_run(n3, "--from", str(d_add), "--yes", "--no-sync", "--skip-verify")
    ok(
        "N04-the-upgrade-applies-framework-then-notes",
        rc == 0 and read(n3, "AI-Agent/core.py") == "core v2\n" and "reviewed: false\n" in read(n3, "00-Inbox/a.md"),
        (rc, o[-400:]),
    )
    w = U.NM.SYNC_WARNING
    ok(
        "N04b-the-sync-warning-prints-once-before-any-write",
        o.count(w) == 1 and o.index(w) < o.index("UPGRADE applied"),
        o[-600:],
    )
    ok("N05-two-backups-one-per-half", len(RP.backups(n3)) == 2, RP.backups(n3))
    names = [b.relative_to(n3).as_posix() for b in RP.backups(n3)]
    steps = [ln for ln in o.splitlines() if ln.startswith(("  1. ", "  2. "))]
    ok(
        "N05b-the-run-prints-the-two-restores-with-the-zip-names-on-disk",
        len(names) == 2
        and len(steps) == 2
        and steps[0].split()[2:3] == ["AI-Agent/scripts/restore_pre_upgrade.py"]
        and f"(the notes: {names[1]})" in steps[0]
        and "--from" not in steps[0]
        and f"--from {names[0]} " in steps[1],
        (names, steps),
    )
    n7 = tmp()
    up(n7, release("1.0.9", {"AI-Agent/core.py": ("core v1\n", "replace")})[0])
    (n7 / "00-Inbox").mkdir()
    (n7 / "00-Inbox/a.md").write_text(NOTE, encoding="utf-8", newline="")
    stale = U.make_backup(n7, ["AI-Agent/core.py"], [], "0.9.0")  # an older update's backup, already on disk
    _, d10 = release(
        "1.0.10",
        {"AI-Agent/core.py": ("core v2\n", "replace"), NOTE_MIG + "0001-add-reviewed-key.py": (MIG_ADD, "replace")},
    )
    rc, o = main_run(n7, "--from", str(d10), "--yes", "--no-sync", "--skip-verify")
    new = [z for z in RP.backups(n7) if z != stale]
    frame = [z.relative_to(n7).as_posix() for z in new if z.name.startswith("1.0.9-")]
    notes = [z.relative_to(n7).as_posix() for z in new if z.name.startswith("1.0.10-")]
    ok(
        "N05c-the-printed-pair-is-this-run's-and-leaves-an-older-backup-out",
        rc == 0 and len(frame) == len(notes) == 1 and stale.name not in o and f"--from {frame[0]} " in o,
        (rc, frame, notes, o[-600:]),
    )
    t = new[0].stat().st_mtime  # a coarse-time file system: the two zips tie, so the name decides ("1.0.10" < "1.0.9")
    for z in new:
        os.utime(z, (t, t))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        U._undo_steps(n7, [stale], "1.0.10")
    tied = buf.getvalue()
    ok(
        "N05d-when-a-bare-restore-would-take-the-framework-zip-both-commands-name-their-zip",
        bool(frame)
        and RP.backups(n7)[-1].relative_to(n7).as_posix() == frame[0]
        and f"1. python AI-Agent/scripts/restore_pre_upgrade.py --from {notes[0]} " in tied
        and f"2. python AI-Agent/scripts/restore_pre_upgrade.py --from {frame[0]} " in tied,
        tied,
    )
    bk = RP.backups(n3)
    rr = [RP.restore(n3, b, out=lambda *_: None) for b in reversed(bk)] if len(bk) == 2 else []
    ok(
        "N06-two-restores-give-the-pre-update-bytes",
        rr == [0, 0] and unbacked(n3) == snap3,
        (rr, sorted(set(unbacked(n3)) ^ set(snap3))[:4]),
    )
    n4 = noted()
    up(n4, s_add)
    rc, o = main_run(n4, "--from", str(d_add), "--yes", "--no-sync", "--skip-verify")
    ok(
        "N07-an-old-engine-left-the-notes-pending-the-new-engine-applies-them",
        rc == 0 and "nothing to do" in o and "reviewed: false\n" in read(n4, "00-Inbox/a.md"),
        (rc, o[-400:]),
    )
    n5 = noted()
    s110, _ = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace")})
    up(n5, s110)
    _, d_old = release(
        "1.0.0",
        {"AI-Agent/core.py": ("core v1\n", "replace"), NOTE_MIG + "0001-add-reviewed-key.py": (MIG_ADD, "replace")},
    )
    snap5 = snapshot(n5)
    rc, o = main_run(n5, "--from", str(d_old), "--yes", "--no-sync", "--skip-verify")
    ok(
        "N08-an-older-release-never-migrates-the-notes-of-a-newer-install",
        rc == 0 and "nothing to do" in o and "NOTE-MIGRATE" not in o and snapshot(n5) == snap5,
        (rc, o[-400:]),
    )
    n6 = noted()
    _, d_brk = release(
        "1.1.0",
        {"AI-Agent/core.py": ("core v2\n", "replace"), NOTE_MIG + "0001-add-reviewed-key.py": (MIG_ADD, "replace")},
        breaking=[{"id": "BC-1", "summary": "flag renamed"}],
    )
    rc, o = main_run(n6, "--from", str(d_brk), "--yes", "--no-sync", "--skip-verify")
    ok(
        "N09-an-upgrade-stopped-for-review-leaves-the-notes-unmigrated",
        rc == 1
        and "pending-review.json" in o
        and read(n6, "00-Inbox/a.md") == NOTE
        and not (n6 / ".vault-release/note-migrations.json").exists(),
        (rc, o[-400:]),
    )

    # ---- CLI
    def cli(mod, *a, root=None):
        return subprocess.run([sys.executable, str(HERE / mod), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ, VAULT=str(root or tmp())), timeout=60)
    ok("X01-help-rc0-unknown-flag-rc2-for-both-tools", all(cli(m, "--help").returncode == 0 and cli(m, "--bogus").returncode == 2 for m in ("upgrade_core.py", "restore_pre_upgrade.py")))
    rr = tmp()
    c = cli("upgrade_core.py", "--from", s100.label, "--yes", "--no-sync", "--skip-verify", root=rr)
    ok("X02-cli-installs-a-release-directory", c.returncode == 0 and (rr / "AI-Agent/core.py").is_file(), c.stdout[-200:] + c.stderr[-200:])
    ok("X03-cli-check-and-bad-source-exit-codes", cli("upgrade_core.py", "--check", root=rr).returncode == 0 and cli("upgrade_core.py", "--from", "/nonexistent", "--yes", root=rr).returncode == 2 and cli("upgrade_core.py", root=rr).returncode == 2)
    ok("X04-restore-cli-lists-and-reports-no-backup", cli("restore_pre_upgrade.py", "--list", root=rr).returncode == 0 and cli("restore_pre_upgrade.py", "--yes", root=rr).returncode == 1)
    # ---- versions: SemVer precedence with pre-releases
    V = U.vtuple
    chain_ = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.1.0", "2.0.0"]
    ok("V01-semver-precedence-order", sorted(chain_, key=V) == chain_, sorted(chain_, key=V))
    bad_v = []
    for v_ in ("1.0", "1.0.0-", "1.0.0+build", "v1.0.0", "1.0.0-beta..1", "x.y.z", ""):
        try:
            V(v_)
            bad_v.append(v_)
        except U.UpgradeError:
            pass
    ok("V02-malformed-versions-are-refused", bad_v == [], bad_v)
    sb1, _ = release("1.0.0-beta.1", {"core.txt": ("b1\n", "replace")})
    sfin, _ = release("1.0.0", {"core.txt": ("final\n", "replace")})
    rb = tmp()
    rc1, _ = up(rb, sb1)
    rc2, _ = up(rb, sfin)
    ok("V03-a-beta-installs-then-the-final-release-upgrades-it", rc1 == 0 and rc2 == 0 and read(rb, "core.txt") == "final\n"
       and json.loads(read(rb, U.INSTALLED))["version"] == "1.0.0", (rc1, rc2))
    rc3, out3 = up(rb, sb1)
    ok("V04-an-older-beta-does-not-downgrade-a-final-release", read(rb, "core.txt") == "final\n", out3[-150:])

    # ---- Step 1: executable bit preservation & restore + transient PermissionError retry
    rx = tmp()
    sx1, _ = release("1.0.0", {"setup.sh": ("#!/bin/sh\necho v1\n", "replace"), ".githooks/pre-commit": ("#!/bin/sh\n# v1\nexit 0\n", "replace"), "plain.txt": ("a\n", "replace")})
    up(rx, sx1)
    sx2, _ = release("1.1.0", {"setup.sh": ("#!/bin/sh\necho v2\n", "replace"), ".githooks/pre-commit": ("#!/bin/sh\n# v2\nexit 0\n", "replace"), "plain.txt": ("b\n", "replace")})
    up(rx, sx2)
    if os.name != "nt":
        import stat as _st
        _sh_mode = _st.S_IMODE((rx / "setup.sh").stat().st_mode)
        _hk_mode = _st.S_IMODE((rx / ".githooks/pre-commit").stat().st_mode)
        _pl_mode = _st.S_IMODE((rx / "plain.txt").stat().st_mode)
        (rx / ".githooks/pre-commit").chmod(0o600)
        RP.restore(rx, RP.backups(rx)[-1], out=lambda *_: None)
        _hk_restored = _st.S_IMODE((rx / ".githooks/pre-commit").stat().st_mode)
        ok("E01-executable-bits-preserved-across-upgrade-and-restore",
           bool(_sh_mode & 0o100) and bool(_hk_mode & 0o100) and not (_pl_mode & 0o100) and bool(_hk_restored & 0o100),
           (oct(_sh_mode), oct(_hk_mode), oct(_pl_mode), oct(_hk_restored)))
    _orig_rep, _tries = os.replace, [0]
    def _flaky_rep_uc(a, b):
        _tries[0] += 1
        if _tries[0] < 3:
            raise PermissionError("busy")
        return _orig_rep(a, b)
    try:
        os.replace = _flaky_rep_uc
        U.write_atomic(rx / "retry.txt", b"ok\n", retries=4, sleeper=lambda _: None)
    finally:
        os.replace = _orig_rep
    ok("E02-write-atomic-retries-permission-error-and-cleans-temp",
       _tries[0] == 3 and (rx / "retry.txt").read_bytes() == b"ok\n" and not list(rx.glob(".upgrade-*")),
       (_tries[0], list(rx.glob(".upgrade-*"))))
finally:
    for d in tmps:
        shutil.rmtree(d, ignore_errors=True)

# Step 4: a git-clone install has no installed.json; read_installed falls back to release_manifest.json
_fr = tmp()
ok("S4a-no-installed-and-no-manifest-is-None", U.read_installed(_fr) is None)
(_fr / "release_manifest.json").write_text(json.dumps({"version": "1.0.0-beta.1", "files": {
    "a.md": {"sha256": "aa", "policy": "replace"}, "k.md": {"sha256": "kk", "policy": "keep"}}}), encoding="utf-8")
_got = U.read_installed(_fr)
ok("S4b-manifest-fallback-reports-version-source-and-skips-keep-files",
   _got == {"version": "1.0.0-beta.1", "files": {"a.md": "aa"}, "source": "release_manifest"}, _got)
(_fr / "release_manifest.json").write_text("{not json", encoding="utf-8")
ok("S4c-a-broken-manifest-is-None-not-a-crash", U.read_installed(_fr) is None)

# Step 4 end to end: a git-clone tree (release_manifest.json, no installed.json) upgrades like a tracked install
_old_src, _old_dir = release("1.0.0-beta.1", {"a.md": ("one\n", "replace"), "b.md": ("b\n", "replace")})
_clone = tmp()
for _f in ("a.md", "b.md", "release_manifest.json"):
    shutil.copy(_old_dir / _f, _clone / _f)
(_clone / "b.md").write_text("b edited by the owner\n", encoding="utf-8", newline="")   # a local edit must be kept, not overwritten
_new_src, _ = release("1.0.0-beta.2", {"a.md": ("two\n", "replace"), "b.md": ("b2\n", "replace")})
_rc, _o = up(_clone, _new_src)
ok("S4d-clone-without-installed-json-upgrades-and-reports-the-owner-edit-as-a-conflict-rc1", _rc == 1 and "CONFLICT b.md" in _o and read(_clone, "a.md") == "two\n" and
   json.loads((_clone / U.INSTALLED).read_text(encoding="utf-8"))["version"] == "1.0.0-beta.2", (_rc, _o[-300:]))
ok("S4e-and-keeps-the-owner-edit-as-a-conflict-not-an-overwrite", read(_clone, "b.md") == "b edited by the owner\n", read(_clone, "b.md"))

# a file removed upstream leaves no empty folder behind, and a folder that still holds a local file stays
_o_src, _o_dir = release("1.0.0-beta.1", {"keep.md": ("k\n", "replace"), "gone/a.md": ("a\n", "replace"), "deep/er/b.md": ("b\n", "replace"), "mixed/c.md": ("c\n", "replace")})
_o_root = tmp()
for _f in ("keep.md", "gone/a.md", "deep/er/b.md", "mixed/c.md", "release_manifest.json"):
    (_o_root / _f).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(_o_dir / _f, _o_root / _f)
(_o_root / "mixed" / "mine.md").write_text("my own note\n", encoding="utf-8")
_n_src, _ = release("1.0.0-beta.2", {"keep.md": ("k\n", "replace")})
_rc, _o = up(_o_root, _n_src)
ok("S4f-removed-upstream-files-leave-no-empty-folders", _rc == 0 and not (_o_root / "gone").exists() and not (_o_root / "deep").exists(), (_rc, _o[-200:], sorted(p.name for p in _o_root.iterdir())))
ok("S4g-a-folder-holding-a-local-file-is-kept", (_o_root / "mixed" / "mine.md").is_file() and not (_o_root / "mixed" / "c.md").exists())
ok("S4h-the-installed-manifest-becomes-the-new-release-manifest", json.loads((_o_root / "release_manifest.json").read_text(encoding="utf-8"))["version"] == "1.0.0-beta.2", (_o_root / "release_manifest.json").read_text(encoding="utf-8")[:80])

failed = [r for r in R if not r[1]]
for name, passed, got in R:
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
print(f"UPGRADE-CORE-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
