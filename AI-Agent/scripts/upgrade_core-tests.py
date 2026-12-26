# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests for upgrade_core.py and restore_pre_upgrade.py. Releases are built in memory, every case works in a temporary
vault, and nothing touches the network. Usage: AI-Agent/vault-python AI-Agent/scripts/upgrade_core-tests.py"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import blueprint as B
import privacy_local
import restore_pre_upgrade as RP
import upgrade_core as U
from _vaultlib import scrub_git_env

scrub_git_env()  # a hook's GIT_DIR and GIT_INDEX_FILE must not reach the temporary repositories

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
        wire = {"policy": "merge", "merge": "lines"} if pol == "lines" else {"policy": pol}  # lines travels as merge
        wire = {"policy": "add-only", "add_keys": True} if pol == "keys" else wire  # keys travels as add-only
        entries[rel] = {"sha256": U.sha256(text.encode("utf-8")), **wire}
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
    ok("H01-second-hop-applies-the-migration-then-the-content",
       (root / "lib/old_core.py").is_file() and read(root, "AI-Agent/core.py") == "core v3\n"
       and read(root, "lib/moved.py") == "core v3 moved\n", out)
    ok("H01b-a-delete-step-keeps-a-locally-merged-file-and-reports-it",
       (root / "cfg/app.json").is_file() and "CONFLICT cfg/app.json: orphan-kept" in out, out)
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

    # ---- S14 M41: renames against deletes, manifest modes, state never deleted, .gitignore lines
    def with_modes(src_dir: Path, modes: dict) -> object:
        m = json.loads((src_dir / "release_manifest.json").read_text(encoding="utf-8"))
        for rel, mode in modes.items():
            m["files"][rel]["mode"] = mode
        (src_dir / "release_manifest.json").write_text(json.dumps(m), encoding="utf-8", newline="")
        return U.Source.from_dir(src_dir)

    rm = tmp()
    v1 = {"T/Project.md": ("# P\nl1\nl2\nl3\n", "merge"), "T/Area.md": ("# A\n", "merge"),
          "state/log.jsonl": ("{}\n", "add-only"), ".gitignore": ("# r\n.venv/\n", "lines"),
          "keep.txt": ("k\n", "replace")}
    up(rm, release("1.0.0", v1)[0])
    (rm / "T/Project.md").write_text("# P\nl1\nl2\nl3\nmine\n", encoding="utf-8", newline="")
    (rm / ".gitignore").write_text("# r\n.venv/\nmy-private/\n", encoding="utf-8", newline="")
    v2 = {"T/Project-Note.md": ("# P\nl1 theirs\nl2\nl3\n", "merge"), "T/Area-Note.md": ("# A\n", "merge"),
          ".githooks/commit-msg": ("#!/bin/sh\nexit 0\n", "replace"), "keep.txt": ("k\n", "replace"),
          ".gitignore": ("# r\n.venv/\n07-Team/*/\n", "lines")}
    steps2 = [{"op": "rename", "from": "T/Project.md", "to": "T/Project-Note.md"},
              {"op": "rename", "from": "T/Area.md", "to": "T/Area-Note.md"}]
    _s2, _d2 = release("1.1.0", v2, migrations=[{"from": "1.0.0", "to": "1.1.0", "steps": steps2}])
    rcm, outm = up(rm, with_modes(_d2, {".githooks/commit-msg": "755"}))
    ok("M41a-an-unedited-renamed-file-moves-and-is-never-planned-as-removed",
       rcm == 0 and read(rm, "T/Area-Note.md") == "# A\n" and not (rm / "T/Area.md").exists()
       and "MIGRATE rename T/Area.md -> T/Area-Note.md" in outm and "DELETE  T/" not in outm, outm)
    ok("M41g-an-edited-renamed-file-stays-the-new-path-is-added-and-KEPT-OLD-PATH-is-printed",
       read(rm, "T/Project.md") == "# P\nl1\nl2\nl3\nmine\n"
       and read(rm, "T/Project-Note.md") == "# P\nl1 theirs\nl2\nl3\n"
       and "KEPT-OLD-PATH T/Project.md -> T/Project-Note.md" in outm and "CONFLICT" not in outm, outm)
    ok("M41b-a-new-file-gets-its-manifest-mode",
       os.name == "nt" or os.access(rm / ".githooks/commit-msg", os.X_OK), outm)
    ok("M41c-an-add-only-file-the-release-drops-is-kept-without-a-conflict",
       read(rm, "state/log.jsonl") == "{}\n" and "KEEP    state/log.jsonl" in outm, outm)
    ok("M41d-gitignore-lines-keep-the-member-line-and-take-the-release-line",
       read(rm, ".gitignore") == "# r\n.venv/\nmy-private/\n07-Team/*/\n", read(rm, ".gitignore"))
    (rm / ".githooks/commit-msg").chmod(0o644)
    _s3, _d3 = release("1.2.0", v2 | {"x.txt": ("x\n", "replace")})
    rc3m, out3m = up(rm, with_modes(_d3, {".githooks/commit-msg": "755"}))
    ok("M41e-an-unchanged-executable-without-its-bit-gets-it-back",
       os.name == "nt" or (os.access(rm / ".githooks/commit-msg", os.X_OK) and "MODE    .githooks/commit-msg" in out3m),
       out3m)
    ok("M41f-lines-keep-the-member-line-endings-and-drop-what-the-release-took-out",
       U._lines_merge(b"a\nold\n", b"a\r\nold\r\nmine\r\n", b"a\nnew\n") == b"a\r\nmine\r\nnew\r\n")

    # SHW-T75: the line on plugin settings reaches a .gitignore that the member changed, and wins over an older line
    _line = "**/.obsidian*/plugins/*/data.json"
    _ships = HERE.parent / "release-overlay/.gitignore"
    if not _ships.is_file():
        _ships = HERE.parent.parent / ".gitignore"
    _new = _ships.read_text(encoding="utf-8")
    _old = "".join(x for x in _new.splitlines(keepends=True) if x.strip() != _line)
    _mine = ["stratum-t75-own/", "!.obsidian/plugins/mine/data.json"]
    for _case, _from in (("with-a-base", _old.encode()), ("without-a-base", None)):
        _merged = U._lines_merge(_from, (_old + "\n".join(_mine) + "\n").encode(), _new.encode()).decode().splitlines()
        _repo = tmp()
        subprocess.run(["git", "init", "-q", str(_repo)], check=True)
        (_repo / ".gitignore").write_text("\n".join(_merged) + "\n", encoding="utf-8", newline="")
        _asked = [f".obsidian/plugins/{x}/data.json" for x in ("mine", "new-one")]
        _hid = subprocess.run(["git", "-C", str(_repo), "check-ignore", "--no-index", *_asked], capture_output=True,
                              text=True, encoding="utf-8", check=False).stdout.split()
        ok(f"T75-the-line-on-plugin-settings-reaches-a-changed-gitignore-{_case}",
           _hid == _asked and _merged.count(_line) == 1 and [x for x in _merged if x in _mine] == _mine
           and _merged[:3] == _old.splitlines()[:3], (_hid, _merged[-6:]))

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

    # ---- the ledger across an upgrade and its undo (beta.12 card 1)
    import hashlib
    import sqlite3

    LDB, LDIR = "AI-Agent/state/decision-ledger.sqlite3", "AI-Agent/state/ledger"
    OLD_TS = "2026-12-18T00:00:00+00:00"

    def row_hash(title: str) -> str:
        return hashlib.sha256(title.encode()).hexdigest()

    def old_hash(rows: list) -> str:
        blob = json.dumps([row_hash(t) for _, t in sorted(rows)], separators=(",", ":")).encode()
        return hashlib.sha256(blob).hexdigest()

    def old_db(root: Path, rows: list) -> None:
        """The ledger cache of a release before the JSONL ledger: ids as given, ledger_hash over them in id order."""
        f = root / LDB
        f.parent.mkdir(parents=True, exist_ok=True)
        f.unlink(missing_ok=True)
        con = sqlite3.connect(f)
        con.execute(
            "CREATE TABLE decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, session TEXT NOT NULL,"
            " kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, tokens_billed INTEGER NOT NULL,"
            " status TEXT NOT NULL DEFAULT 'active', content_hash TEXT NOT NULL)"
        )
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for rid, title in rows:
            con.execute(
                "INSERT INTO decisions VALUES (?, ?, 's', 'decision', ?, 'b', 1, 'active', ?)",
                (rid, OLD_TS, title, row_hash(title)),
            )
        con.execute("INSERT INTO meta VALUES ('ledger_version', '1.0.0')")
        con.execute("INSERT INTO meta VALUES ('ledger_hash', ?)", (old_hash(rows),))
        con.commit()
        con.close()

    def old_state(root: Path) -> tuple:
        con = sqlite3.connect(root / LDB)
        try:
            ids = [r[0] for r in con.execute("SELECT id FROM decisions ORDER BY id")]
            meta = dict(con.execute("SELECT key, value FROM meta"))
        finally:
            con.close()
        return ids, meta

    def after_update(root: Path) -> None:
        """What the first open of the new release leaves: legacy.jsonl, a member's file, a rebuilt cache with the
        JSONL keys, a lock and a journal."""
        (root / LDIR).mkdir(parents=True, exist_ok=True)
        with (root / LDIR / "legacy.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            for rid, title in ROWS:
                line = {"ts": OLD_TS, "session": "s", "kind": "decision", "title": title, "body": "b",
                        "tokens_billed": 1, "status": "active", "content_hash": row_hash(title),
                        "writer": "legacy", "legacy_id": rid}
                fh.write(json.dumps(line) + "\n")
        (root / LDIR / "host.jsonl").write_text('{"title": "written after the update"}\n', encoding="utf-8")
        con = sqlite3.connect(root / LDB)
        con.execute("DELETE FROM decisions")
        con.execute("INSERT INTO decisions VALUES (1, 'x', 's', 'decision', 'rebuilt', 'b', 1, 'active', 'h')")
        con.execute("INSERT INTO meta VALUES ('jsonl_fingerprint', 'fp')")
        con.execute("INSERT OR REPLACE INTO meta VALUES ('ledger_hash', 'not the old one')")
        con.commit()
        con.close()
        (root / (LDB + ".lock")).write_text("", encoding="utf-8")
        (root / (LDB + "-wal")).write_bytes(b"stale journal")

    ROWS = [(1, "seed"), (2, "member"), (4, "after a tombstone gap")]
    seed_rel = LDIR + "/release.jsonl"
    s_l100, _ = release("1.0.0", {"AI-Agent/core.py": ("core v1\n", "replace")})
    s_l110, _ = release("1.1.0", {"AI-Agent/core.py": ("core v2\n", "replace"), seed_rel: ("", "add-only")})

    # this engine: the backup holds the SQLite file; the undo gives it back byte for byte and moves the folder aside
    rl = tmp()
    up(rl, s_l100)
    old_db(rl, ROWS)
    db_bytes = (rl / LDB).read_bytes()
    rc, out = up(rl, s_l110)
    after_update(rl)
    msgs = []
    rc = RP.restore(rl, RP.backups(rl)[-1], out=msgs.append)
    ok("X01-the-undo-gives-the-ledger-file-back-byte-for-byte", rc == 0 and (rl / LDB).read_bytes() == db_bytes, msgs)
    aside = rl / ".vault-release/undone-ledger"
    ok(
        "X02-the-undo-moves-the-ledger-folder-aside-and-removes-lock-and-journal",
        not (rl / LDIR).exists()
        and not (rl / (LDB + ".lock")).exists()
        and not (rl / (LDB + "-wal")).exists()
        and aside.is_dir()
        and (next(aside.iterdir()) / "host.jsonl").is_file(),
        msgs,
    )

    # the backup of an engine from before this one: no SQLite file in it; the cache is rebuilt from legacy.jsonl
    rb = tmp()
    up(rb, s_l100)
    old_db(rb, ROWS)
    rc, out = up(rb, s_l110)
    bz = RP.backups(rb)[-1]
    with zipfile.ZipFile(bz) as zf:
        members = {n: zf.read(n) for n in zf.namelist() if n != "files/" + LDB}
    bj = json.loads(members["backup.json"])
    bj["files"].pop(LDB, None)
    bj.pop("ledger_folder", None)
    bj["added"] = sorted(set(bj["added"]) | {seed_rel})  # the old engine adds the seed file over the member's rows
    members["backup.json"] = json.dumps(bj).encode()
    with zipfile.ZipFile(bz, "w") as zf:
        for n, b in members.items():
            zf.writestr(n, b)
    (rb / seed_rel).parent.mkdir(parents=True, exist_ok=True)
    (rb / seed_rel).write_text("", encoding="utf-8")
    after_update(rb)
    msgs = []
    rc = RP.restore(rb, bz, out=msgs.append)
    ids, meta = old_state(rb)
    ok(
        "X03-an-old-backup-rebuilds-the-ledger-rows-with-their-ids-and-the-old-hash",
        rc == 0 and ids == [1, 2, 4] and meta == {"ledger_version": "1.0.0", "ledger_hash": old_hash(ROWS)},
        (rc, ids, meta, msgs),
    )
    ok(
        "X04-and-the-ledger-folder-is-moved-aside",
        not (rb / LDIR).exists() and not (rb / (LDB + "-wal")).exists(),
        msgs,
    )

    # a vault that already had the JSONL ledger: the undo restores the file and leaves the folder where it is
    rj = tmp()
    up(rj, s_l100)
    old_db(rj, ROWS)
    (rj / LDIR).mkdir(parents=True)
    (rj / LDIR / "host.jsonl").write_text("{}\n", encoding="utf-8")
    jb = (rj / LDB).read_bytes()
    rc, out = up(rj, s_l110)
    con = sqlite3.connect(rj / LDB)
    con.execute("DELETE FROM decisions")
    con.commit()
    con.close()
    rc = RP.restore(rj, RP.backups(rj)[-1], out=lambda *_: None)
    ok(
        "X05-a-vault-with-a-ledger-folder-keeps-it-and-gets-its-file-back",
        rc == 0 and (rj / LDB).read_bytes() == jb and (rj / LDIR / "host.jsonl").is_file(),
    )

    # ---- the undo after `ledger_migrate.py --untrack` takes one call (SHW-T17)
    OPS = "AI-Agent/state/operations.sqlite3"
    quiet = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    had = {k: os.environ.get(k) for k in quiet}
    os.environ.update(quiet)

    def run_git(root: Path, *a: str) -> subprocess.CompletedProcess:
        cmd = ["git", "-C", str(root), *a]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)

    def worktree(root: Path) -> dict:
        return {k: v for k, v in snapshot(root).items() if not k.startswith(".git/")}

    def head(root: Path) -> str:
        return run_git(root, "rev-parse", "HEAD").stdout.strip()

    def in_head(root: Path, rel: str) -> bool:
        return run_git(root, "cat-file", "-e", "HEAD:" + rel).returncode == 0

    def head_bytes(root: Path, rel: str) -> bytes:
        return subprocess.run(["git", "-C", str(root), "show", "HEAD:" + rel], capture_output=True, check=False).stdout

    def staged(root: Path) -> list:
        return run_git(root, "diff", "--cached", "--name-only").stdout.split()

    def touched(root: Path) -> list:
        return sorted(run_git(root, "show", "--name-only", "--format=", "HEAD").stdout.split())

    def untracked_vault(
        ops: bool = False, commit: bool = True, older_backup: bool = False, mixed: bool = False
    ) -> tuple:
        """A vault in git, updated, then `--untrack`: (root, the framework backup)."""
        root = tmp()
        up(root, s_l100)
        old_db(root, ROWS[:2] if older_backup else ROWS)
        if ops:
            con = sqlite3.connect(root / OPS)
            con.execute("CREATE TABLE runs(id INTEGER)")
            con.commit()
            con.close()
        (root / "note.md").write_text("a note\n", encoding="utf-8")
        (root / ".gitignore").write_text(".vault-release/backups/\n", encoding="utf-8")
        run_git(root, "init", "-q", "-b", "main")
        run_git(root, "config", "user.name", "t")
        run_git(root, "config", "user.email", "t@t")
        run_git(root, "config", "core.hooksPath", ".git/hooks")
        run_git(root, "add", "-A")
        run_git(root, "commit", "-qm", "ledger tracked")
        if older_backup:  # a row that no commit holds
            (root / LDB).unlink()
            old_db(root, ROWS)
        up(root, s_l110)
        backup = RP.backups(root)[-1]
        if older_backup:
            without_sqlite(root, backup)
        after_update(root)
        run_git(root, "rm", "-q", "--cached", "--ignore-unmatch", LDB, OPS)
        lines = "AI-Agent/state/decision-ledger.sqlite3*\nAI-Agent/state/operations.sqlite3*\n"
        (root / ".gitignore").write_text(".vault-release/backups/\n" + lines, encoding="utf-8")
        if mixed:  # as an automatic backup commits it: with the member's own writing
            (root / "note.md").write_text("a note, edited\n", encoding="utf-8")
            (root / "new.md").write_text("a new note\n", encoding="utf-8")
            run_git(root, "add", "-A")
        if commit:
            run_git(root, "add", ".gitignore")
            run_git(root, "commit", "-qm", "untrack")
        return root, backup

    def without_sqlite(root: Path, backup: Path) -> None:
        """The backup as an engine from before this one made it."""
        with zipfile.ZipFile(backup) as zf:
            kept = {n: zf.read(n) for n in zf.namelist() if n != "files/" + LDB}
        record = json.loads(kept["backup.json"])
        record["files"].pop(LDB, None)
        record.pop("ledger_folder", None)
        record["added"] = sorted(set(record["added"]) | {seed_rel})
        kept["backup.json"] = json.dumps(record).encode()
        with zipfile.ZipFile(backup, "w") as zf:
            for n, b in kept.items():
                zf.writestr(n, b)
        (root / seed_rel).parent.mkdir(parents=True, exist_ok=True)
        (root / seed_rel).write_text("", encoding="utf-8")

    def undo(root: Path, backup: Path) -> tuple:
        msgs = []
        rc = RP.restore(root, backup, out=msgs.append)
        return rc, "\n".join(msgs)

    rg, bk = untracked_vault(mixed=True)
    before = head(rg)
    rc, said = undo(rg, bk)
    ok(
        "X06-one-call-undoes-after-an-untrack-committed-with-the-members-notes",
        rc == 0
        and read(rg, "note.md") == "a note, edited\n"
        and read(rg, "new.md") == "a new note\n"
        and any((rg / ".vault-release/undone-ledger").glob("*/host.jsonl"))
        and in_head(rg, LDB)
        and run_git(rg, "rev-parse", "HEAD~1").stdout.strip() == before
        and touched(rg) == [LDB]
        and run_git(rg, "status", "--porcelain", "--", LDB).stdout == "",
        (rc, said, touched(rg)),
    )

    rg, bk = untracked_vault(older_backup=True)
    rc, said = undo(rg, bk)
    held = tmp() / "held.sqlite3"
    held.write_bytes(head_bytes(rg, LDB))
    ids, meta = old_state(rg)
    con = sqlite3.connect(held)
    held_ids = [r[0] for r in con.execute("SELECT id FROM decisions ORDER BY id")] if held.stat().st_size else []
    con.close()
    ok(
        "X07-an-older-backup-gives-every-row-on-disk-and-in-head",
        rc == 0
        and ids == [1, 2, 4]
        and held_ids == [1, 2, 4]
        and meta["ledger_hash"] == old_hash(ROWS)
        and held.read_bytes() == (rg / LDB).read_bytes(),
        (rc, ids, held_ids, said),
    )

    def later_commit(root: Path) -> None:
        (root / ".gitignore").write_text(".vault-release/backups/\nAI-Agent/state/*.sqlite3*\n", encoding="utf-8")
        run_git(root, "commit", "-qam", "tidy the ignore lines")

    def unstaged_ignore(root: Path) -> None:
        with (root / ".gitignore").open("a", encoding="utf-8") as fh:
            fh.write("*.tmp\n")

    def no_ignore_line(root: Path) -> None:
        (root / ".gitignore").write_text(".vault-release/backups/\n", encoding="utf-8")
        run_git(root, "commit", "-qam", "drop the ignore lines")

    def staged_note(root: Path) -> None:
        (root / "staged.md").write_text("staged\n", encoding="utf-8")
        run_git(root, "add", "staged.md")

    cases = (
        ("a-later-commit-on-the-ignore-lines", later_commit, True),
        ("an-unstaged-edit-of-gitignore", unstaged_ignore, True),
        ("a-ledger-neither-tracked-nor-ignored", no_ignore_line, True),
        ("a-staged-note", staged_note, True),
        ("an-untrack-that-was-never-committed", lambda _root: None, False),
    )
    for case, obstacle, committed in cases:
        rg, bk = untracked_vault(ops=True, commit=committed)
        obstacle(rg)
        mine = {k: v for k, v in worktree(rg).items() if k in (".gitignore", "note.md", "staged.md")}
        before, waiting = head(rg), [f for f in staged(rg) if not f.endswith(".sqlite3")]
        rc, said = undo(rg, bk)
        new_commit = head(rg) != before
        ok(
            f"X08-{case}-costs-no-second-step",
            rc == 0
            and {k: v for k, v in worktree(rg).items() if k in mine} == mine
            and in_head(rg, LDB)
            and in_head(rg, OPS)
            and staged(rg) == waiting
            and new_commit == committed
            and (not committed or touched(rg) == sorted([LDB, OPS]))
            and not list((rg / ".git").glob("index?*")),
            (rc, said, staged(rg), new_commit),
        )

    rg, bk = untracked_vault()
    run_git(rg, "config", "--unset", "user.name")
    run_git(rg, "config", "--unset", "user.email")
    run_git(rg, "config", "user.useConfigOnly", "true")
    as_it_was = worktree(rg), (rg / ".git/index").read_bytes(), head(rg)
    rc, said = undo(rg, bk)
    ok(
        "X09-with-no-name-and-email-nothing-changes-and-the-two-commands-are-printed",
        rc == 1
        and (worktree(rg), (rg / ".git/index").read_bytes(), head(rg)) == as_it_was
        and "git config user.name " in said
        and "git config user.email " in said,
        (rc, said),
    )
    run_git(rg, "config", "user.name", "t")
    run_git(rg, "config", "user.email", "t@t")
    rc, said = undo(rg, bk)
    ok("X10-after-them-one-call-is-enough", rc == 0 and in_head(rg, LDB), (rc, said))

    rg, bk = untracked_vault(ops=False)
    rc, said = undo(rg, bk)
    ok("X11-an-untrack-of-one-file-gives-a-commit-of-one", rc == 0 and touched(rg) == [LDB], touched(rg))
    rg, bk = untracked_vault(ops=True)
    rc, said = undo(rg, bk)
    ok("X12-an-untrack-of-both-files-puts-both-back", rc == 0 and touched(rg) == sorted([LDB, OPS]), touched(rg))

    rg = tmp()
    up(rg, s_l100)
    old_db(rg, ROWS)
    run_git(rg, "init", "-q", "-b", "main")
    run_git(rg, "config", "user.name", "t")
    run_git(rg, "config", "user.email", "t@t")
    run_git(rg, "add", "-A")
    run_git(rg, "commit", "-qm", "ledger tracked")
    up(rg, s_l110)
    after_update(rg)
    before = head(rg)
    rc, said = undo(rg, RP.backups(rg)[-1])
    ok("X13-without-an-untrack-the-restore-adds-no-commit", rc == 0 and head(rg) == before, (rc, said))

    hook = (
        "#!/bin/sh\n"
        "git cat-file -e HEAD:AI-Agent/state/decision-ledger.sqlite3 2>/dev/null || { echo no-ledger >&2; exit 1; }\n"
    )
    locks = (("the-index-is-locked", ".git/index.lock"), ("the-branch-is-locked", ".git/refs/heads/main.lock"))
    for case, lock in locks:
        rg, bk = untracked_vault()
        staged_note(rg)
        (rg / ".git/hooks").mkdir(exist_ok=True)
        (rg / ".git/hooks/pre-commit").write_text(hook, encoding="utf-8", newline="\n")
        (rg / ".git/hooks/pre-commit").chmod(0o755)
        (rg / lock).write_text("", encoding="utf-8")
        as_it_was = worktree(rg), head(rg)
        index = (rg / ".git/index").read_bytes()
        rc, said = undo(rg, bk)
        ok(
            f"X14-{case}-the-restore-stops-and-no-file-changes",
            rc == 1
            and (worktree(rg), head(rg)) == as_it_was
            and (lock != ".git/index.lock" or (rg / ".git/index").read_bytes() == index)
            and "run this again" in said
            and not re.search(r"\bgit (add|commit|update-ref|revert|reset)\b", said),
            (rc, said),
        )
        (rg / lock).unlink()
        rc, said = undo(rg, bk)
        waiting = "staged.md" in staged(rg)
        backup_commit = run_git(rg, "commit", "-qam", "backup")
        ok(
            f"X15-{case}-one-call-after-the-lock-and-the-next-backup-passes-the-hook",
            rc == 0 and waiting and backup_commit.returncode == 0 and in_head(rg, LDB),
            (rc, said, waiting, backup_commit.stderr),
        )

    for k, v in had.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    # ---- the install record an undo must not leave behind (SHW-T17, step 4)
    core = "AI-Agent/core.py"
    old_copy = "AI-Agent/scripts/restore_pre_upgrade.py"
    stand_in = (
        "import sys, zipfile, json\n"
        "from pathlib import Path\n"
        "root, backup = Path(sys.argv[1]), sys.argv[2]\n"
        "with zipfile.ZipFile(backup) as zf:\n"
        "    meta = json.loads(zf.read('backup.json'))\n"
        "    for rel in meta['files']:\n"
        "        (root / rel).parent.mkdir(parents=True, exist_ok=True)\n"
        "        (root / rel).write_bytes(zf.read('files/' + rel))\n"
        "for rel in meta['added']:\n"
        "    (root / rel).unlink(missing_ok=True)\n"
    )
    z1, z1_dir = release("1.0.0", {core: ("core v1\n", "replace"), old_copy: (stand_in, "replace")})
    z2, _ = release("1.1.0", {core: ("core v2\n", "replace"), old_copy: ("# the new restore\n", "replace")})
    z3, _ = release("1.2.0", {core: ("core v3\n", "replace"), old_copy: ("# a newer restore\n", "replace")})
    record = ".vault-release/installed.json"

    def from_zip() -> Path:
        """A tree as an unpacked release leaves it: the release's files and manifest, no install record."""
        root = tmp() / "vault"
        shutil.copytree(z1_dir, root)
        return root

    rz = from_zip()
    rc0, _ = up(rz, z2)
    rc, said = undo(rz, RP.backups(rz)[-1])
    gone = not (rz / record).exists()
    rc2, out2 = up(rz, z3)
    ok(
        "X16-the-undo-of-a-zip-install-removes-the-record-and-the-next-update-has-no-conflict",
        rc0 == 0 and rc == 0 and gone and f"REMOVED  {record}" in said and rc2 == 0 and "CONFLICT" not in out2,
        (rc0, rc, gone, rc2, out2),
    )

    # ---- the undo's own warning on local files (SHW-T05, condition 38)
    tool = "AI-Agent/scripts/privacy_local.py"
    p1, _ = release("1.0.0", {core: ("core v1\n", "replace")})
    p2, _ = release("1.1.0", {core: ("core v2\n", "replace"), tool: ("# the tool\n", "replace")})
    p3, _ = release("1.2.0", {core: ("core v3\n", "replace"), tool: ("# the tool\n", "replace")})

    def vault_with(count: int, *updates: U.Source) -> tuple:
        """A vault in git with `count` local files on its list, updated in turn; and its newest backup."""
        root = tmp()
        run_git(root, "init", "-q")
        for source in updates:
            up(root, source)
        privacy_local.write_file(
            root / ".git/info/exclude",
            privacy_local.write_block("*.log\n", [f"00-Inbox/n{i}.md" for i in range(count)]).encode(),
        )
        return root, RP.backups(root)[-1]

    def watched_undo(root: Path, backup: Path) -> tuple:
        """(exit code, lines, the core file's text when the first line was printed)."""
        lines, texts = [], []
        rc = RP.restore(root, backup, out=lambda line: (lines.append(line), texts.append(read(root, core))))
        return rc, lines, texts[0]

    tail = (
        " marked privacy: local. The release you are going back to does not know that value. Leave them where they "
        "are: a note that you rename, move or mark after this goes up with the next backup. Or do not push until you "
        "update again."
    )
    for count, start in ((1, "1 note here is"), (3, "3 notes here are")):
        rc, lines, then = watched_undo(*vault_with(count, p1, p2))
        ok(
            f"X18-the-undo-warns-first-and-last-with-{count}-local",
            rc == 0 and lines[0] == lines[-1] == start + tail and then == "core v2\n" and lines.count(lines[0]) == 2,
            (rc, lines, then),
        )
    rc, lines, _ = watched_undo(*vault_with(0, p1, p2))
    ok("X19-no-local-file-no-line", rc == 0 and "privacy: local" not in "\n".join(lines), (rc, lines))
    rp, bk = vault_with(1, p1, p2)
    (rp / ".git/info/exclude").unlink()
    (rp / ".git/info/exclude").mkdir()
    rc, lines, _ = watched_undo(rp, bk)
    ok(
        "X20-a-list-that-cannot-be-read-gives-the-line-without-a-number-and-the-undo-ends",
        rc == 0 and lines[0] == lines[-1] == "Some notes here may be" + tail and read(rp, core) == "core v1\n",
        (rc, lines),
    )
    rc, lines, _ = watched_undo(*vault_with(2, p1, p2, p3))
    ok("X21-a-release-that-has-the-tool-gives-no-line", rc == 0 and "privacy: local" not in "\n".join(lines), lines)

    rk = tmp()
    up(rk, z1)
    old_record = (rk / record).read_bytes()
    up(rk, z2)
    rc, said = undo(rk, RP.backups(rk)[-1])
    ok(
        "X17-a-record-that-was-there-before-comes-back-as-it-was",
        rc == 0 and (rk / record).read_bytes() == old_record and f"REMOVED  {record}" not in said,
        (rc, said),
    )

    rz = from_zip()
    up(rz, z2)
    bk = RP.backups(rz)[-1]
    write = RP.write_atomic

    def stops_after_the_old_copy(path: Path, data: bytes, **kw: bool) -> None:
        write(path, data, **kw)
        if path.name == "restore_pre_upgrade.py":
            raise OSError("a file is held open")

    RP.write_atomic = stops_after_the_old_copy
    try:
        undo(rz, bk)
        stopped = False
    except OSError:
        stopped = True
    finally:
        RP.write_atomic = write
    again = subprocess.run([sys.executable, str(rz / old_copy), str(rz), str(bk)], capture_output=True, check=False)
    gone = not (rz / record).exists()
    rc2, out2 = up(rz, z3)
    ok(
        "X18-a-restore-stopped-halfway-and-run-again-by-the-old-copy-leaves-no-record",
        stopped and again.returncode == 0 and gone and rc2 == 0 and "CONFLICT" not in out2,
        (stopped, again.returncode, gone, rc2, out2),
    )

    # a blueprint's own backup, made before the first update, holds no record either: restoring it must not remove one
    pk = tmp() / "demo"
    (pk / "files/Templates/Demo").mkdir(parents=True)
    (pk / "files/Templates/Demo/Note.md").write_text("# demo\n", encoding="utf-8", newline="")
    man = {
        "format": 1,
        "name": "demo",
        "version": "1.0.0",
        "requires": ">=1.0.0-beta.10",
        "title": {"en": "Demo"},
        "summary": {"en": "A demo pack"},
        "license": "MIT",
        "folders": [],
        "files": {"Templates/Demo/Note.md": {"policy": "merge"}},
        "schema": {},
        "obsidian_types": {},
    }
    (pk / "blueprint.json").write_text(json.dumps(man), encoding="utf-8")
    B.seal(pk)
    rz = from_zip()
    said = []
    rc0 = B.install(rz, str(pk), out=said.append)
    own = RP.backups(rz)
    bp_backup = own[-1] if own else None
    rc1, _ = up(rz, z2)
    kept = (rz / record).read_bytes()
    rc, out = undo(rz, bp_backup) if bp_backup else (1, "no blueprint backup")
    ok(
        "X19-a-blueprint-backup-from-before-the-first-update-leaves-the-record-alone",
        rc0 == 0
        and rc1 == 0
        and rc == 0
        and not (rz / "Templates/Demo/Note.md").exists()
        and (rz / record).is_file()
        and (rz / record).read_bytes() == kept
        and f"REMOVED  {record}" not in out,
        (rc0, rc1, rc, said, out),
    )

    # ---- only an update's backup touches the release (SHW-T43)
    types_json = ".obsidian/types.json"
    keep_line = f"KEPT {record} (the record of the release stays)"
    row = "  - {{path: {}, owner: me, review_by: 2030-01-01}}\n"
    reg_old = "files:\n" + row.format("AGENTS.md")
    reg_new = reg_old + row.format("AI-Agent/skills/zeta/SKILL.md")

    def types_text(**keys: str) -> str:
        return json.dumps({"types": keys}, indent=2) + "\n"

    def pack(name: str, keys: dict, version: str = "1.0.0", body: str = "a skill") -> str:
        """The folder of a sealed pack with one note, one skill and the given keys."""
        d, title = tmp() / name, B.title(name)
        texts = {
            f"Templates/{title}/Note.md": f"# {name} {body}\n",
            B.skill_rel(name): f"---\nname: bp-{name}\ndescription: {body}\n---\n\n# {name}\n",
        }
        for rel, text in texts.items():
            (d / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / "files" / rel).write_text(text, encoding="utf-8", newline="")
        doc = {
            **man,
            "name": name,
            "version": version,
            "files": {rel: {"policy": "merge"} for rel in texts},
            "obsidian_types": keys,
        }
        (d / "blueprint.json").write_text(json.dumps(doc), encoding="utf-8")
        B.seal(d)
        return str(d)

    def pack_run(root: Path, call: Callable[..., int], *args: str) -> tuple:
        """(exit code, the backup that the run of the pack tool made)."""
        had = set(RP.backups(root))
        rc = call(root, *args, out=lambda *_: None)
        return rc, next(iter(set(RP.backups(root)) - had), None)

    def shared(root: Path) -> tuple:
        """(the paths of the register's rows, the keys of types.json)."""
        rows = [m.group(2) for ln in read(root, B.REGISTER).splitlines() if (m := B.ROW.match(ln))]
        return rows, json.loads(read(root, types_json))["types"]

    def pack_status(root: Path) -> str:
        lines = []
        B.status(root, out=lines.append)
        return "\n".join(lines)

    def with_shared(version: str, text: str, register: str, **keys: str) -> tuple:
        return release(
            version,
            {
                core: (text, "replace"),
                "VERSION": (version + "\n", "replace"),
                B.REGISTER: (register, "lines"),
                types_json: (types_text(**keys), "json-merge"),
            },
        )

    q1, _ = with_shared("1.0.0", "core v1\n", reg_old, had="text")
    q2, _ = with_shared("1.1.0", "core v2\n", reg_new, had="text", fresh="date")

    # a cloned vault that was updated once has a record; a pack without a skill and a key, then an update, then the undo
    rq = tmp()
    up(rq, z1)
    rc0, bk = pack_run(rq, B.install, str(pk))
    rc1, _ = up(rq, z2)
    kept = (rq / record).read_bytes()
    rc, said = undo(rq, bk)
    last = said.splitlines()[-1]
    ok(
        "X22-the-undo-of-a-pack-keeps-the-record-of-the-update",
        (rc0, rc1, rc) == (0, 0, 0)
        and (rq / record).read_bytes() == kept
        and keep_line in said
        and f"RESTORED {record}" not in said
        and not (rq / "Templates/Demo/Note.md").exists()
        and read(rq, core) == "core v2\n",
        (rc0, rc1, rc, said),
    )
    ok(
        "X23-its-last-line-names-the-pack-and-the-release-that-stays",
        last == f"RESTORE done: the last run of pack demo is undone from {bk.name}; the release stays at 1.1.0",
        last,
    )
    ok(
        "X24-the-pack-tool-no-longer-names-the-undone-pack",
        "demo" not in pack_status(rq) and not (rq / B.STATE / "demo").exists(),
        pack_status(rq),
    )
    rc, said = up(rq, z3)
    ok("X25-the-next-update-installs-without-a-conflict", rc == 0 and "CONFLICT" not in said, (rc, said))

    # the ledger folder that an update brought stays when a pack's older backup says there was none
    rq = tmp()
    up(rq, s_l100)
    run_git(rq, "init", "-q", "-b", "main")
    run_git(rq, "config", "user.name", "t")
    run_git(rq, "config", "user.email", "t@t")
    rc0, bk = pack_run(rq, B.install, str(pk))
    with zipfile.ZipFile(bk) as zf:
        no_folder = json.loads(zf.read("backup.json"))["ledger_folder"] is False
    rc1, _ = up(rq, s_l110)
    run_git(rq, "add", "-A")
    run_git(rq, "commit", "-qm", "updated")
    before, folder = head(rq), sorted(p.name for p in (rq / RP.LEDGER_DIR).glob("*"))
    rc, said = undo(rq, bk)
    ok(
        "X26-the-undo-of-a-pack-leaves-the-ledger-where-it-is",
        (rc0, rc1, rc) == (0, 0, 0)
        and no_folder
        and folder
        and sorted(p.name for p in (rq / RP.LEDGER_DIR).glob("*")) == folder
        and "  MOVED " not in said
        and "REBUILT" not in said
        and head(rq) == before,
        (rc0, rc1, rc, no_folder, folder, said),
    )

    # an update's backup without release_manifest.json is still an update's
    rq = tmp()
    up(rq, q1)
    (rq / U.MANIFEST_NAME).unlink()
    up(rq, q2)
    bk = RP.backups(rq)[-1]
    with zipfile.ZipFile(bk) as zf:
        no_manifest = U.MANIFEST_NAME not in json.loads(zf.read("backup.json"))["files"]
    rc, said = undo(rq, bk)
    old_again = read(rq, "VERSION") == "1.0.0\n" and json.loads(read(rq, record))["version"] == "1.0.0"
    rc2, out2 = up(rq, q2)
    ok(
        "X27-an-update-in-a-vault-without-the-manifest-is-undone-whole-and-installs-again",
        no_manifest
        and rc == 0
        and old_again
        and f"RESTORE done: back to 1.0.0 from {bk.name}" in said.splitlines()
        and rc2 == 0
        and read(rq, core) == "core v2\n",
        (no_manifest, rc, old_again, said, rc2, out2),
    )

    # a note migration's backup is no update's either, in a vault with and without an older migration list
    def migrated(root: Path, mig: str, code: str) -> Path:
        """Apply one note migration with the tool itself and return its backup."""
        had = set(RP.backups(root))
        opts = {"yes": True, "ask": input, "disk_usage": shutil.disk_usage}
        U.NM.run(root, [U.NM.load_code(mig, code)], None, opts, lambda *_: None)
        made = next(iter(set(RP.backups(root)) - had))
        return made.rename(made.with_name(mig[:4] + "-" + made.name))  # two runs in one second share a name

    mig_two = MIG_ADD.replace("0001-add-reviewed-key", "0002-add-seen-key").replace("reviewed", "seen")
    rq = tmp()
    up(rq, z1)
    (rq / "00-Inbox").mkdir()
    (rq / "00-Inbox/a.md").write_text(NOTE, encoding="utf-8", newline="")
    first = migrated(rq, "0001-add-reviewed-key.py", MIG_ADD)
    once = read(rq, "00-Inbox/a.md")
    second = migrated(rq, "0002-add-seen-key.py", mig_two)
    rc1, _ = up(rq, z2)
    kept = (rq / record).read_bytes()
    for name, bk, text in (("second", second, once), ("first", first, NOTE)):
        rc, said = undo(rq, bk)
        ok(
            f"X28-the-undo-of-the-{name}-note-migration-keeps-the-record",
            (rc1, rc) == (0, 0)
            and read(rq, "00-Inbox/a.md") == text
            and (rq / record).read_bytes() == kept
            and keep_line in said
            and said.splitlines()[-1]
            == f"RESTORE done: the note migration is undone from {bk.name}; the release stays at 1.1.0"
            and "pack" not in said,
            (rc1, rc, said),
        )

    # the two files that a pack shares with the release, the member and the other packs
    alpha, beta = {"alpha-key": "text", "had": "text", "both": "text"}, {"beta-key": "number", "both": "text"}
    a1, b1 = pack("alpha", alpha), pack("beta", beta)
    a2 = pack("alpha", {**alpha, "alpha-two": "date"}, "1.1.0", "a newer skill")
    a_skill, b_skill = B.skill_rel("alpha"), B.skill_rel("beta")

    def two_packs(first_run: tuple) -> tuple:
        """A vault with pack alpha, the member's own key, an update that brings a row and a key, then pack beta:
        (root, the backup of the last run on alpha, the exit codes)."""
        root, codes, backup = tmp(), [], None
        up(root, q1)
        for call, *args in first_run:
            rc, backup = pack_run(root, call, *args)
            codes.append(rc)
        doc = json.loads(read(root, types_json))
        doc["types"]["mine"] = "checkbox"
        (root / types_json).write_text(json.dumps(doc), encoding="utf-8")
        codes.append(up(root, q2)[0])
        codes.append(pack_run(root, B.install, b1)[0])
        return root, backup, codes

    rq, bk, codes = two_packs(((B.install, a1),))
    had_before = shared(rq)
    rc, said = undo(rq, bk)
    rows, keys = shared(rq)
    ok(
        "X29-the-undo-of-an-install-takes-out-only-the-row-and-the-keys-of-that-pack",
        codes == [0, 0, 0]
        and rc == 0
        and a_skill in had_before[0]
        and "alpha-key" in had_before[1]
        and rows == ["AGENTS.md", b_skill, "AI-Agent/skills/zeta/SKILL.md"]
        and keys == {"beta-key": "number", "both": "text", "fresh": "date", "had": "text", "mine": "checkbox"}
        and not (rq / a_skill).exists()
        and (rq / b_skill).is_file(),
        (codes, rc, had_before, rows, keys, said),
    )

    rq, bk, codes = two_packs(((B.install, a1), (B.install, a2)))
    rc, said = undo(rq, bk)
    rows, keys = shared(rq)
    ok(
        "X30-the-undo-of-a-pack-update-takes-out-only-the-key-that-the-update-brought",
        codes == [0, 0, 0, 0]
        and rc == 0
        and a_skill in rows
        and b_skill in rows
        and "AI-Agent/skills/zeta/SKILL.md" in rows
        and "alpha-two" not in keys
        and {"alpha-key", "beta-key", "both", "fresh", "had", "mine"} <= set(keys)
        and "a skill" in read(rq, a_skill)
        and "alpha 1.0.0" in pack_status(rq),
        (codes, rc, rows, keys, said, pack_status(rq)),
    )

    rq, bk, codes = two_packs(((B.install, a1), (B.remove, "alpha")))
    gone = a_skill not in shared(rq)[0] and "alpha-key" not in shared(rq)[1]
    rc, said = undo(rq, bk)
    rows, keys = shared(rq)
    ok(
        "X31-the-undo-of-a-removal-adds-the-row-and-the-keys-and-drops-nothing",
        codes == [0, 0, 0, 0]
        and gone
        and rc == 0
        and {a_skill, b_skill, "AI-Agent/skills/zeta/SKILL.md"} <= set(rows)
        and {"alpha-key", "beta-key", "both", "fresh", "had", "mine"} <= set(keys)
        and "alpha 1.0.0" in pack_status(rq),
        (codes, gone, rc, rows, keys, said),
    )

    # a key the member changed stays, a file that both lacked is not removed whole, and a stopped undo can run again
    rq = tmp()
    up(rq, z1)
    rc0, bk = pack_run(rq, B.install, a1)
    doc = json.loads(read(rq, types_json))
    doc["types"]["alpha-key"] = "multitext"
    doc["types"]["mine"] = "checkbox"
    (rq / types_json).write_text(json.dumps(doc), encoding="utf-8")
    write = RP.write_atomic

    def stops_at_the_keys(path: Path, data: bytes, **kw: bool) -> None:
        if path.name == "types.json":
            raise OSError("a file is held open")
        write(path, data, **kw)

    RP.write_atomic = stops_at_the_keys
    try:
        rc1, halfway = undo(rq, bk)
    finally:
        RP.write_atomic = write
    rc, said = undo(rq, bk)
    left = read(rq, types_json) if (rq / types_json).is_file() else '{"types": "the file is gone"}'
    ok(
        "X32-a-stopped-undo-of-a-pack-says-so-and-runs-again-and-a-key-the-member-changed-stays",
        (rc0, rc1, rc) == (0, 1, 0)
        and "RESTORE stopped" in halfway
        and json.loads(left)["types"] == {"alpha-key": "multitext", "mine": "checkbox"}
        and "alpha" not in pack_status(rq),
        (rc0, rc1, halfway, rc, said, left),
    )

    # a backup whose pack name is no name refuses before anything changes
    rq = tmp()
    up(rq, z1)
    odd = U.make_backup(rq, [core], [], "bp-none")
    was = snapshot(rq)
    rc, said = undo(rq, odd)
    refused = rc == 1 and "RESTORE refused" in said
    ok("X33-a-pack-backup-that-names-no-pack-refuses", refused and snapshot(rq) == was, said)

    # the pack tool fails halfway through its own part: what is undone and what is not is said, and it can run again
    rq = tmp()
    up(rq, q1)
    rc0, bk = pack_run(rq, B.install, a1)
    whole = read(rq, types_json)
    (rq / types_json).write_text("{ not json", encoding="utf-8")
    rc1, halfway = undo(rq, bk)
    untouched = (rq / types_json).is_file() and read(rq, types_json) == "{ not json"
    (rq / types_json).write_text(whole, encoding="utf-8")
    rc, said = undo(rq, bk)
    ok(
        "X34-a-pack-tool-that-fails-halfway-gives-an-error-that-names-both-parts",
        (rc0, rc1, rc) == (0, 1, 0)
        and untouched
        and f"  Undone: its files, its row in {B.REGISTER}" in halfway.splitlines()
        and f"  Not undone, or not whole: its keys in {types_json}, its record" in halfway.splitlines()
        and "RESTORE done" not in halfway
        and shared(rq) == (["AGENTS.md"], {"had": "text"})
        and not (rq / B.STATE / "alpha").exists(),
        (rc0, rc1, halfway, rc, said),
    )

    # without the installed libraries a pack's backup changes nothing, and an update's restores as before
    rq = tmp()
    up(rq, q1)
    rc0, bk = pack_run(rq, B.install, a1)
    up(rq, q2)
    of_update = next(b for b in RP.backups(rq) if b.name.startswith("1.0.0-"))
    bare = tmp()
    (bare / "yaml.py").write_text("raise ModuleNotFoundError(\"No module named 'yaml'\")\n", encoding="utf-8")
    had_path = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = os.pathsep.join([str(bare), *filter(None, [had_path])])
    was = snapshot(rq)
    try:
        rc1, refused = undo(rq, bk)
        same = snapshot(rq) == was
        rc, said = undo(rq, of_update)
    finally:
        if had_path is None:
            del os.environ["PYTHONPATH"]
        else:
            os.environ["PYTHONPATH"] = had_path
    command = "AI-Agent/vault-python AI-Agent/scripts/restore_pre_upgrade.py --from .vault-release/backups/" + bk.name
    ok(
        "X35-without-the-libraries-the-undo-of-a-pack-changes-nothing-and-names-the-command",
        (rc0, rc1) == (0, 1) and same and "No module named 'yaml'" in refused and command in refused,
        (rc0, rc1, same, refused),
    )
    ok(
        "X36-without-the-libraries-the-undo-of-an-update-restores-as-before",
        rc == 0 and read(rq, "VERSION") == "1.0.0\n" and read(rq, core) == "core v1\n",
        (rc, said),
    )

    # a vault without Obsidian's folder: both ways of undoing a pack end clean and do not make the folder
    rq = tmp()
    up(rq, z1)
    rc0, first = pack_run(rq, B.install, a1)
    rc1, second = pack_run(rq, B.remove, "alpha")
    shutil.rmtree(rq / ".obsidian")
    rc, said = undo(rq, second)
    back = (rq / a_skill).is_file() and "alpha 1.0.0" in pack_status(rq) and not (rq / ".obsidian").exists()
    rc2, out2 = undo(rq, first)
    ok(
        "X37-without-the-obsidian-folder-the-undo-of-a-pack-ends-clean-and-makes-none",
        (rc0, rc1, rc, rc2) == (0, 0, 0, 0)
        and back
        and not (rq / a_skill).exists()
        and "alpha" not in pack_status(rq)
        and not (rq / ".obsidian").exists(),
        (rc0, rc1, rc, rc2, back, said, out2),
    )

    # the folders that an undo empties go too: skill_args takes every folder in AI-Agent/skills for a skill, so an
    # empty one refused the member's next save (checker-c, F1). A folder that holds anything stays.
    skills, a_note = "AI-Agent/skills", "Templates/Alpha/Note.md"
    rq = tmp()
    up(rq, z1)
    rc0, bk = pack_run(rq, B.install, a1)
    there = (rq / a_skill).is_file() and (rq / a_note).is_file()
    (rq / a_skill).unlink()   # as an undo that was cut between a file and its folder leaves it
    rc, said = undo(rq, bk)
    ok(
        "X38-the-undo-of-a-pack-leaves-no-empty-folder-also-after-a-cut",
        (rc0, rc) == (0, 0)
        and there
        and not (rq / a_skill).parent.exists()
        and not (rq / a_note).parent.exists()
        and (rq / skills).is_dir()
        and (rq / "Templates").is_dir(),
        (rc0, rc, there, sorted(p.relative_to(rq).as_posix() for p in rq.rglob("*") if p.is_dir()), said),
    )

    rq = tmp()
    up(rq, z1)
    rc0, bk = pack_run(rq, B.install, a1)
    (rq / a_note).with_name("Mine.md").write_text("mine\n", encoding="utf-8")
    ((rq / a_skill).parent / "my-empty-folder").mkdir()
    rc, said = undo(rq, bk)
    ok(
        "X39-a-folder-that-holds-anything-of-the-member-stays",
        (rc0, rc) == (0, 0)
        and not (rq / a_note).exists()
        and (rq / a_note).with_name("Mine.md").read_text(encoding="utf-8") == "mine\n"
        and ((rq / a_skill).parent / "my-empty-folder").is_dir(),
        (rc0, rc, said),
    )

    rq, new_skill = tmp(), f"{skills}/fresh/references/more.md"
    up(rq, release("1.0.0", {core: ("core v1\n", "replace")})[0])
    rc0, _ = up(rq, release("1.1.0", {core: ("core v2\n", "replace"), new_skill: ("new\n", "replace")})[0])
    there = (rq / new_skill).is_file()
    rc, said = undo(rq, RP.backups(rq)[-1])
    ok(
        "X40-the-undo-of-an-update-takes-the-folders-of-its-new-skill-with-it",
        (rc0, rc) == (0, 0) and there and not (rq / skills / "fresh").exists() and (rq / skills).is_dir(),
        (rc0, rc, there, said),
    )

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

    # ---- SHW-T61: the installed release's own file is not an edit, whatever the record says
    pre, hook_1, hook_2, hook_3 = ".githooks/pre-commit", "hook 1\n", "hook 2\n", "hook 3\n"

    def after_a_kept_edit(own: str = hook_2, with_list: bool = True) -> Path:
        """A vault at 1.1.0 whose member kept an edited hook, so the record holds the hash of 1.0.0; then `own` is put
        in its place."""
        root = tmp()
        up(root, release("1.0.0", {pre: (hook_1, "replace"), "a.md": ("a\n", "replace")})[0])
        (root / pre).write_text("my hook\n", encoding="utf-8", newline="")
        up(root, release("1.1.0", {pre: (hook_2, "replace"), "a.md": ("a\n", "replace")})[0])
        (root / pre).write_text(own, encoding="utf-8", newline="")
        if not with_list:
            (root / U.MANIFEST_NAME).unlink()
        return root

    next_hook = release("1.2.0", {pre: (hook_3, "replace"), "a.md": ("a\n", "replace")})[0]
    v61 = after_a_kept_edit()
    held = json.loads(read(v61, U.INSTALLED))["files"][pre] == U.sha256(hook_1.encode())
    (v61 / f".vault-release/conflicts/{pre}.upstream").unlink()
    rc61, out61 = up(v61, next_hook)
    parked61 = (v61 / f".vault-release/conflicts/{pre}.upstream").exists()
    ok(
        "T61-the-installed-releases-own-file-takes-the-next-one",
        held and rc61 == 0 and read(v61, pre) == hook_3 and "CONFLICT" not in out61 and not parked61,
        (held, rc61, out61),
    )
    ok(
        "T61-and-its-hash-is-recorded",
        json.loads(read(v61, U.INSTALLED))["files"][pre] == U.sha256(hook_3.encode()),
        read(v61, U.INSTALLED),
    )
    step61 = {"from": "1.1.0", "to": "1.2.0", "steps": [{"op": "rename", "from": pre, "to": "hooks/new"}]}
    renamed61 = release(
        "1.2.0", {"hooks/new": (hook_3, "replace"), "a.md": ("a\n", "replace")}, migrations=[step61]
    )[0]
    v61 = after_a_kept_edit()
    rc61, out61 = up(v61, renamed61)
    ok(
        "T61-the-same-for-a-file-that-is-renamed",
        rc61 == 0 and read(v61, "hooks/new") == hook_3 and not (v61 / pre).exists() and "KEPT-OLD-PATH" not in out61,
        (rc61, out61),
    )
    v61 = after_a_kept_edit()
    rc61, out61 = up(v61, release("1.2.0", {"a.md": ("a\n", "replace")})[0])
    ok("T61-the-same-for-a-file-that-is-removed", rc61 == 0 and not (v61 / pre).exists(), (rc61, out61))
    for case61, vault61 in (
        ("a-hook-with-a-line-of-the-member", after_a_kept_edit(hook_2 + "my line\n")),
        ("a-vault-without-a-list", after_a_kept_edit(with_list=False)),
    ):
        before61 = read(vault61, pre)
        rc61, out61 = up(vault61, next_hook)
        kept61 = read(vault61, pre) == before61 and read(vault61, f".vault-release/conflicts/{pre}.upstream") == hook_3
        ok(f"T61-{case61}-is-kept-and-parked-as-before", rc61 == 1 and kept61 and "CONFLICT" in out61, (rc61, out61))
    for bad61 in ("{", "[]", '{"files": 3}', '{"files": {".githooks/pre-commit": 7}}'):
        vault61 = after_a_kept_edit(with_list=False)
        (vault61 / U.MANIFEST_NAME).write_text(bad61, encoding="utf-8")
        rc61, out61 = up(vault61, next_hook)
        ok(f"T61-a-list-that-cannot-be-read-counts-as-none-{bad61}", rc61 == 1 and "CONFLICT" in out61, (rc61, out61))

    # ---- SHW-T61: the last line after the audit's own finding on local notes
    in_git, unread, other = (
        "BLOCK\\terror\\tLOCAL-in-git\\t00-Inbox/my health.md:1\\tmarked privacy: local",
        "BLOCK\\terror\\tLOCAL-unread\\t.githooks/pre-commit:1\\tthe notes could not be checked: the list is damaged",
        "BLOCK\\terror\\tFM-missing\\ta.md:1\\tno frontmatter",
    )
    for case61, lines61, restore61, words61 in (
        ("a-local-note-in-git", [in_git], False, ("in place", "00-Inbox/my health.md.", "vault_doctor.py --check")),
        ("two-local-notes", [in_git, in_git.replace("health", "bank")], False, ("my health.md, 00-Inbox/my bank.md",)),
        ("the-look-failed", [unread], True, ("the list is damaged",)),
        ("the-look-failed-and-a-note", [in_git, unread], True, ("the list is damaged",)),
        ("another-error-too", [in_git, other], True, ()),
        ("another-error", [other], True, ()),
    ):
        vault61 = tmp()
        up(vault61, s100)
        venv(vault61)
        (vault61 / "AI-Agent/scripts").mkdir(parents=True, exist_ok=True)
        (vault61 / "AI-Agent/scripts/audit.py").write_text(
            "import sys\n" + "".join(f'print("{line}")\n' for line in lines61) + "sys.exit(1)\n", encoding="utf-8"
        )
        rc61, out61 = up(vault61, sv, skip_verify=False)
        good61 = rc61 == 1 and ("Restore" in out61) == restore61 and all(w in out61 for w in words61)
        ok(f"T61-the-last-line-after-{case61}", good61, (rc61, out61))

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
ok("S4b-manifest-fallback-reports-version-source-policies-and-skips-keep-files",
   _got == {"version": "1.0.0-beta.1", "files": {"a.md": "aa"}, "policies": {"a.md": "replace", "k.md": "keep"},
            "source": "release_manifest"}, _got)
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

# S18 H3: the owner's settings merge by keys. A key is the text before its bracket hint, so a member's answer under the
# old hint stays; a new question arrives as `(ask)` after the release's previous key; a present key is never touched.
OWN_OLD = (
    "---\ntags:\n  - ai-agent\n---\n# Owner\n\n- name (what should I call you?): Sam\n- reply language: English\n"
    "- push without asking (yes or no): no\n- update check (once a day at session start, yes or no): no\n"
)
OWN_NEW = (
    "---\ntags:\n  - ai-agent\n---\n# Owner\n\n- name (what should I call you?): (ask)\n"
    "- reply language (and dialect, for example: English; Arabic, Najdi dialect): (ask)\n"
    "- humanizer (agents rewrite their text to read as written by a person, yes or no): (ask)\n"
    "- push without asking (yes or no): (ask)\n- update check (once a day at session start, yes or no): yes\n"
    "- web fetcher (the command that reads a URL, or none): none\n"
)
OWN_HZ = "- humanizer (agents rewrite their text to read as written by a person, yes or no): (ask)"
_km = U._keys_merge(OWN_OLD.encode(), OWN_NEW.encode()).decode()
_kl = _km.splitlines()
ok("H3a-keys-keep-the-answer-under-the-old-hint-and-add-no-second-reply-language-line",
   "- reply language: English" in _kl and sum(x.startswith("- reply language") for x in _kl) == 1, _km)
ok("H3b-keys-add-the-new-question-as-ask-right-after-the-release-previous-key",
   _kl[_kl.index("- reply language: English") + 1] == OWN_HZ and _kl[-1].startswith("- web fetcher"), _km)
ok("H3c-keys-never-touch-a-present-key-even-when-the-release-value-differs",
   "- update check (once a day at session start, yes or no): no" in _kl
   and "- push without asking (yes or no): no" in _kl
   and [x for x in OWN_OLD.splitlines() if x not in _kl] == [], _km)
ok("H3d-keys-merge-is-idempotent-and-a-complete-file-is-returned-byte-for-byte",
   U._keys_merge(_km.encode(), OWN_NEW.encode()) == _km.encode()
   and U._keys_merge(b"- reply language: x", b"- reply language (h): (ask)\n") == b"- reply language: x", _km)
ok("H3e-keys-keep-crlf-line-ends-and-append-when-no-setting-line-matches",
   U._keys_merge(b"# Owner\r\n- a: 1\r\n", b"- b (hint: x): (ask)\n")
   == b"# Owner\r\n- a: 1\r\n- b (hint: x): (ask)\r\n")
ok("H3f-an-add-only-entry-with-add-keys-reads-as-keys-and-a-plain-add-only-entry-stays-add-only",
   U._entry("o.md", {"sha256": "a" * 64, "policy": "add-only", "add_keys": True})["policy"] == "keys"
   and U._entry("o.md", {"sha256": "a" * 64, "policy": "add-only"})["policy"] == "add-only", "")
_ko_src, _ko_dir = release("1.0.0", {"AI-Agent/owner.md": (OWN_NEW.replace(OWN_HZ + "\n", ""), "add-only")})
_ko = tmp()
up(_ko, _ko_src)
(_ko / "AI-Agent/owner.md").write_text(OWN_OLD, encoding="utf-8", newline="")  # the member's beta.9 answers
_kn_src, _ = release("1.1.0", {"AI-Agent/owner.md": (OWN_NEW, "keys")})
_rc, _o = up(_ko, _kn_src)
_inst = json.loads((_ko / U.INSTALLED).read_text(encoding="utf-8"))
ok("H3g-an-update-keeps-the-member-answers-adds-the-humanizer-ask-line-and-reports-no-conflict",
   _rc == 0 and "CONFLICT" not in _o and read(_ko, "AI-Agent/owner.md") == _km
   and _inst["policies"]["AI-Agent/owner.md"] == "keys", (_rc, _o[-300:]))
_rc2, _o2 = up(_ko, _kn_src)
ok("H3h-a-second-run-changes-nothing", _rc2 == 0 and read(_ko, "AI-Agent/owner.md") == _km, (_rc2, _o2[-200:]))

for d in tmps:  # the temporary vaults made after the main block's cleanup
    shutil.rmtree(d, ignore_errors=True)
failed = [r for r in R if not r[1]]
for name, passed, got in R:
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
print(f"UPGRADE-CORE-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
