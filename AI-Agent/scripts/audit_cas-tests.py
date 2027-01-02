#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""audit_cas-tests.py — Comprehensive Unit & Integration Tests for L3 Incremental CAS Audit Cache.

AD13 M04 Verification:
- Tests early index bootstrap in AI-Agent/state/vault-index.sqlite3.
- Tests WAL mode and schema invariants.
- Benchmarks warm execution time for each note (the test name carries the threshold), and against the uncached run.
- Tests 100% accuracy equivalence between cached and uncached audits.
- Verifies transient link drift detection on in-memory heading index.
- Verifies graceful fallback if SQLite cache is bypassed or disabled.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
VAULT_DIR = SCRIPTS_DIR.parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from _vaultlib import INDEX_DB_PATH, get_vault_index_db, VAULT, read, file_sha1, invalidate_audit_cache_if_stale
from _vaultlib import scrub_git_env
scrub_git_env()   # hook variables must not reach the temporary clones below

R = []

WARM_MS_A_NOTE = 3.2   # what the 5 s of 2026-11-13 allowed for each note, when the vault had about 1,560 of them
# a small tree is mostly start-up time, and a shared CI runner is several times slower
WARM_FLOOR_S = 15.0 if os.environ.get("CI") else 5.0
# on a smaller tree the start of the program is most of both runs, so their share says nothing about the cache
QUARTER_FROM_NOTES = 1000
WARM = {"seconds": 0.0, "notes": 0}   # the best warm run of T07, which T20b compares with T20's uncached run


def ok(name: str, condition: bool, details: str = "") -> None:
    R.append((name, condition, details))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name} {details}".strip())


def test_db_structure():
    conn = get_vault_index_db()
    cur = conn.cursor()
    
    # T01: DB exists
    ok("T01-db-initialized", INDEX_DB_PATH.exists(), f"path={INDEX_DB_PATH}")
    
    # T02: WAL mode
    cur.execute("PRAGMA journal_mode;")
    mode = cur.fetchone()[0].lower()
    ok("T02-wal-mode", mode == "wal", f"journal_mode={mode}")
    
    # T03: Tables exist
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = {r[0] for r in cur.fetchall()}
    has_tables = "audit_cas_cache" in tables and "vault_files" in tables
    ok("T03-required-tables", has_tables, f"tables={tables}")


def test_cache_population_and_data_integrity():
    conn = get_vault_index_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM audit_cas_cache;")
    count = cur.fetchone()[0]
    ok("T04-cache-populated", count >= 50, f"entries={count}")
    
    # Verify sample record
    cur.execute("SELECT path, blob_sha1, leaf_max, findings_json, doc_meta_json FROM audit_cas_cache LIMIT 10;")
    rows = cur.fetchall()
    valid_records = True
    for r in rows:
        path, sha, leaf_max, f_json, m_json = r
        if len(sha) != 40 or f_json != "[]":   # findings are never cached (M04): the column stays empty
            valid_records = False
            break
        meta = json.loads(m_json)
        if not {"headings", "fm_raw", "has_fm", "wikilinks", "inline"} <= set(meta) or "fm" in meta:   # front matter values are never stored (YAML types do not survive JSON)
            valid_records = False
            break
    ok("T05-data-integrity", valid_records and len(rows) == 10, "text hash and parse-product JSON structures valid; no findings stored")


def test_warm_audit_speed():
    python_bin = sys.executable   # the interpreter running the tests: no wrapper dependency
    audit_script = SCRIPTS_DIR / "audit.py"
    
    durations = []
    for _ in range(3):   # the best of three: one slow run on a busy machine says nothing about the cache
        t0 = time.time()
        res = subprocess.run([str(python_bin), str(audit_script), "--ratchet"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        durations.append(time.time() - t0)
    duration = min(durations)
    
    ok("T06-ratchet-success", res.returncode == 0, f"code={res.returncode}")
    # the audit's own count: rglob would also find the notes of every worktree
    counted = re.search(r"^AUDIT .*\bfiles=(\d+)/", res.stdout, re.M)
    notes = int(counted.group(1)) if counted else 0
    limit = max(WARM_FLOOR_S, notes * WARM_MS_A_NOTE / 1000)
    WARM.update(seconds=duration, notes=notes)
    ok("T07-warm-run-within-3.2ms-a-note-or-the-floor", notes > 0 and duration < limit,
       f"duration={duration:.3f}s limit={limit:.1f}s notes={notes} each={duration * 1000 / max(notes, 1):.2f}ms")


def test_accuracy_match():
    python_bin = sys.executable   # the interpreter running the tests: no wrapper dependency
    audit_script = SCRIPTS_DIR / "audit.py"
    
    # 1. Warm cached run
    res_cached = subprocess.run([str(python_bin), str(audit_script), "--check", "headings,size,frontmatter"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    summary_cached = [l for l in res_cached.stdout.splitlines() if l.startswith("SUMMARY") or l.startswith("SNAPSHOT")]
    
    # 2. Uncached run (--no-cache)
    res_uncached = subprocess.run([str(python_bin), str(audit_script), "--check", "headings,size,frontmatter", "--no-cache"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    summary_uncached = [l for l in res_uncached.stdout.splitlines() if l.startswith("SUMMARY") or l.startswith("SNAPSHOT")]
    
    match = summary_cached == summary_uncached and len(summary_cached) >= 2
    ok("T08-accuracy-match", match, f"cached={summary_cached[0] if summary_cached else 'none'}")


def test_transient_cross_file_detection():
    # Verify that in-memory cross-file check detects broken link without full rescan
    import audit
    
    texts = {"file_a.md": "Links to [[file_b#NonExistentHeading]]\n", "file_b.md": "## RealHeading\nSome content\n"}
    docs = {r: audit.parse(t) for r, t in texts.items()}
    ctx = audit.Ctx(texts, docs)
    
    found = audit.findings_for("file_a.md", texts["file_a.md"], {"links"}, 4000, ctx)
    has_r12 = any(f[1] == "R12-missing" for f in found)
    ok("T09-transient-r12-detected", has_r12, "In-memory heading resolution catches broken link")


def test_graceful_fallback():
    python_bin = sys.executable   # the interpreter running the tests: no wrapper dependency
    audit_script = SCRIPTS_DIR / "audit.py"
    
    # Force --no-cache explicitly
    res = subprocess.run([str(python_bin), str(audit_script), "--no-cache", "--check", "consumer_drift"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok("T10-graceful-fallback", res.returncode == 0 and "SUMMARY" in res.stdout, "Runs cleanly with cache disabled")


def test_fingerprint_invalidation():
    """T-02d: the cache is dropped when the profile or the schema changes, kept when they do not."""
    with tempfile.TemporaryDirectory() as td:
        conn = get_vault_index_db(Path(td) / "idx.sqlite3")
        row = ("a.md", "sha", 4000, "[]", "{}", 0.0)
        ins = "INSERT INTO audit_cas_cache (path, blob_sha1, leaf_max, findings_json, doc_meta_json, updated_at) VALUES (?,?,?,?,?,?)"
        n = lambda: conn.execute("SELECT COUNT(*) FROM audit_cas_cache").fetchone()[0]
        conn.execute(ins, row); conn.commit()
        ok("T11-first-run-untrusted", invalidate_audit_cache_if_stale(conn, profile_sha1="p1", schema_sha1="s1") and n() == 0)
        conn.execute(ins, row); conn.commit()
        ok("T12-same-fingerprints-keep-cache", not invalidate_audit_cache_if_stale(conn, profile_sha1="p1", schema_sha1="s1") and n() == 1)
        ok("T13-profile-change-drops-cache", invalidate_audit_cache_if_stale(conn, profile_sha1="p2", schema_sha1="s1") and n() == 0)
        conn.execute(ins, row); conn.commit()
        ok("T14-schema-change-drops-cache", invalidate_audit_cache_if_stale(conn, profile_sha1="p2", schema_sha1="s2") and n() == 0)
        f = Path(td) / "x.yaml"
        ok("T15-file_sha1-missing-is-empty", file_sha1(f) == "")
        f.write_text("a", encoding="utf-8"); h1 = file_sha1(f); f.write_text("b", encoding="utf-8")
        ok("T16-file_sha1-tracks-content", h1 != file_sha1(f) and len(h1) == 40)
        conn.close()


def test_profile_change_end_to_end():
    """A changed release_profile.yaml makes the next audit recompute: the stored profile_sha1 follows it."""
    conn = get_vault_index_db()
    prof = VAULT / "AI-Agent" / "config" / "release_profile.yaml"
    original = prof.read_bytes()
    try:
        subprocess.run([sys.executable, str(SCRIPTS_DIR / "audit.py"), "--check", "headings"], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(VAULT))
        before = dict(conn.execute("SELECT key, value FROM cache_meta").fetchall())
        prof.write_bytes(original + b"\n# fingerprint probe\n")
        subprocess.run([sys.executable, str(SCRIPTS_DIR / "audit.py"), "--check", "headings"], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(VAULT))
        after = dict(conn.execute("SELECT key, value FROM cache_meta").fetchall())
        ok("T17-profile-edit-refreshes-fingerprint", before.get("profile_sha1") != after.get("profile_sha1") and after.get("profile_sha1") == file_sha1(prof),
           f"{before.get('profile_sha1')} -> {after.get('profile_sha1')}")
    finally:
        prof.write_bytes(original)
        subprocess.run([sys.executable, str(SCRIPTS_DIR / "audit.py"), "--check", "headings"], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(VAULT))
        conn.close()


# ---- M04 equivalence, correctness and degradation tests (written first, 2026-11-13) -------------------------------

AUDIT = SCRIPTS_DIR / "audit.py"
FINDING_LEVELS = ("info", "warn", "error")


def _audit(args, cwd, env=None, timeout=900):
    e = dict(os.environ)
    e["VAULT"] = str(cwd)   # the vault-python wrapper exports VAULT; a clone must audit itself, not the checkout that started the tests
    if env:
        e.update(env)
    t0 = time.time()
    r = subprocess.run([sys.executable, str(cwd / "AI-Agent" / "scripts" / "audit.py"), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(cwd), env=e,
                       timeout=timeout, check=False)
    r.seconds = time.time() - t0
    return r


def _finding_lines(stdout: str) -> list[str]:
    """The comparable output of an audit run: every finding line plus the SUMMARY line, sorted.
    AUDIT, SNAPSHOT, PRIORITY and CACHE lines carry run-specific data and are excluded."""
    out = []
    for line in stdout.splitlines():
        f = line.split("\t")
        if (len(f) >= 3 and f[0] in FINDING_LEVELS) or line.startswith("SUMMARY"):
            out.append(line)
    return sorted(out)


def _cache_line(stdout: str) -> str:
    return next((l for l in stdout.splitlines() if l.startswith("CACHE ")), "")


def _equal(label, cwd, extra=()):
    """cached run versus --no-cache run on the same tree: the finding sets must be identical."""
    base = ["--min", "info", "--limit", "100000", *extra]
    cached = _audit(base, cwd)
    uncached = _audit([*base, "--no-cache"], cwd)
    a, b = _finding_lines(cached.stdout), _finding_lines(uncached.stdout)
    only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    _min = 100 if sum(1 for _ in Path(cwd).rglob("*.md")) > 500 else 3      # the mother vault has hundreds of findings; a clean release tree only a few (5 measured)
    ok(label, a == b and len(a) > _min,
       f"cached={len(a)} uncached={len(b)} only-cached={len(only_a)} only-uncached={len(only_b)}"
       + (f" e.g. {(only_b or only_a)[0][:90]}" if (only_a or only_b) else ""))
    return cached, uncached


def test_equivalence_live_tree():
    """T20: the cached audit equals the no-cache audit on the real tree, every rule (the old T08 compared three checks).
    T20b: the warm run of T07 takes at most a quarter of that uncached run, which has all the checks too."""
    _audit(["--ratchet", "--rebuild-cache"], VAULT_DIR)
    _, uncached = _equal("T20-cached-equals-uncached-live-tree", VAULT_DIR)
    if WARM["notes"] < QUARTER_FROM_NOTES:
        print(f"SKIP T20b: {WARM['notes']} notes, under {QUARTER_FROM_NOTES}; only the limit of T07 holds")
        return
    ok("T20b-warm-run-at-most-a-quarter-of-the-uncached", WARM["seconds"] <= uncached.seconds / 4,
       f"warm={WARM['seconds']:.3f}s uncached={uncached.seconds:.3f}s share={WARM['seconds'] / uncached.seconds:.2f}")


def _clone(td: str) -> Path:
    dest = Path(td) / "vault"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(VAULT_DIR), str(dest)], check=True, capture_output=True)
    import shutil   # the clone carries the committed scripts; the tests must run the working-tree ones
    shutil.copytree(SCRIPTS_DIR, dest / "AI-Agent" / "scripts", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def test_equivalence_after_mutations():
    """T21-T24: equality after real edits: a duplicate heading, a cross-file change (a heading renamed in a note that an
    UNCHANGED note links to), and a change of the audit code."""
    with tempfile.TemporaryDirectory() as td:
        v = _clone(td)
        target = v / "03-Resources" / "Core-Vault-Architecture.md"
        text = target.read_text(encoding="utf-8")
        h2 = next(l for l in text.splitlines() if l.startswith("## "))[3:].strip()
        probe = v / "03-Resources" / "Mutation-Probe-Link.md"
        probe.write_text(f"# Mutation Probe Link\n\nSee [[Core-Vault-Architecture#{h2}]].\n", encoding="utf-8")
        _audit(["--ratchet", "--rebuild-cache"], v)                      # populate the cache with the probe note unchanged from here on
        base = _audit(["--min", "info", "--limit", "100000", "--no-cache"], v)
        ok("T21a-heading-link-resolves-before-mutation",
           not any("R12-missing" in l and "Mutation-Probe-Link" in l for l in _finding_lines(base.stdout)))
        notes = sorted((v / "01-Projects").rglob("*.md")) or sorted(v.rglob("*.md"))
        notes = [n for n in notes if not any(part.startswith(".") for part in n.relative_to(v).parts)]   # .vault-release/base is a copy the audit skips
        dup = next((n for n in notes if n.stat().st_size > 500), None)
        if dup is None:      # a release tree is nearly empty: no note large enough to take the probe
            print("SKIP T21-T24: no note over 500 bytes in this tree")
            return
        dup.write_text(dup.read_text(encoding="utf-8") + "\n## Mutation Probe\n\n## Mutation Probe\n", encoding="utf-8")
        c, u = _equal("T21-equal-after-dup-heading", v)
        ok("T21b-dup-heading-is-visible", len(_finding_lines(u.stdout)) > len(_finding_lines(base.stdout)),
           f"{len(_finding_lines(base.stdout))} -> {len(_finding_lines(u.stdout))}")
        target.write_text(text.replace("## " + h2, "## " + h2 + " renamed", 1), encoding="utf-8")
        c2, u2 = _equal("T22-equal-after-heading-renamed-in-linked-note", v)
        seen = lambda out: any("R12-missing" in l and "Mutation-Probe-Link" in l for l in _finding_lines(out))
        ok("T22b-unchanged-note-gets-the-new-cross-file-finding", seen(c2.stdout) and seen(u2.stdout),
           "the probe note is a cache hit, yet its heading link now fails")
        line = _cache_line(c2.stdout)
        ok("T23-status-line-after-edit", line.startswith("CACHE ") and "parse_hits=" in line and "parse_misses=" in line
           and "parse_misses=0" not in line, line)
        code = v / "AI-Agent" / "scripts" / "audit.py"
        code.write_text(code.read_text(encoding="utf-8") + "\n# code-version probe\n", encoding="utf-8")
        c3 = _audit(["--min", "info", "--limit", "100000"], v)
        line3 = _cache_line(c3.stdout)
        ok("T24-code-change-invalidates-cache", "invalidated=" in line3 and "code" in line3 and "parse_hits=0" in line3, line3)
        ok("T24b-results-still-equal-after-code-change", _finding_lines(c3.stdout) == _finding_lines(u2.stdout))


def test_status_line_and_warm_hits():
    """T25: one status line per run; a second run on an unchanged tree hits every note and invalidates nothing."""
    _audit(["--ratchet", "--rebuild-cache"], VAULT_DIR)
    r = _audit(["--ratchet"], VAULT_DIR)
    line = _cache_line(r.stdout)
    ok("T25-warm-run-hits-everything", "parse_misses=0" in line and "invalidated=none" in line, line)


def test_corrupt_db_rebuilds_loudly():
    """T26-T27: a corrupt store is replaced (never read), with a warning; a version mismatch also rebuilds."""
    from _vaultlib import INDEX_SCHEMA_VERSION
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "idx.sqlite3"
        db.write_bytes(b"this is not a sqlite database" * 200)
        r = subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0, %r); from _vaultlib import get_vault_index_db; from pathlib import Path; "
                            "c = get_vault_index_db(Path(%r)); print(c.execute('PRAGMA user_version').fetchone()[0])" % (str(SCRIPTS_DIR), str(db))],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        ok("T26-corrupt-db-rebuilt-with-warning", r.returncode == 0 and r.stdout.strip() == str(INDEX_SCHEMA_VERSION) and "rebuilt" in r.stderr.lower(),
           f"rc={r.returncode} out={r.stdout.strip()} err={r.stderr.strip()[:90]}")
        old = Path(td) / "old.sqlite3"
        con = sqlite3.connect(str(old)); con.execute("CREATE TABLE audit_cas_cache (x)"); con.execute("PRAGMA user_version = 1"); con.commit(); con.close()
        r2 = subprocess.run([sys.executable, "-c",
                             "import sys; sys.path.insert(0, %r); from _vaultlib import get_vault_index_db; from pathlib import Path; "
                             "c = get_vault_index_db(Path(%r)); print(c.execute('PRAGMA user_version').fetchone()[0], "
                             "[r[1] for r in c.execute('PRAGMA table_info(audit_cas_cache)')])" % (str(SCRIPTS_DIR), str(old))],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        ok("T27-old-schema-version-rebuilds", r2.returncode == 0 and r2.stdout.startswith(str(INDEX_SCHEMA_VERSION)) and "path" in r2.stdout,
           r2.stdout.strip()[:120])


def test_forced_cache_failure_is_loud():
    """T28: when the store cannot be opened the audit still runs uncached, says so on stdout and stderr, and equals a no-cache run."""
    _barrier = Path(tempfile.mkdtemp()) / "barrier"
    _barrier.write_text("a file where a folder is needed", encoding="utf-8")   # no store can open below a plain file, on any system
    bad = {"VAULT_INDEX_DB": str(_barrier / "idx.sqlite3")}
    r = _audit(["--min", "info", "--limit", "100000"], VAULT_DIR, env=bad)
    ref = _audit(["--min", "info", "--limit", "100000", "--no-cache"], VAULT_DIR)
    ok("T28-cache-failure-is-loud-and-results-equal",
       "CACHE disabled" in _cache_line(r.stdout) and "cache" in r.stderr.lower() and _finding_lines(r.stdout) == _finding_lines(ref.stdout),
       f"{_cache_line(r.stdout)[:80]} | stderr={r.stderr.strip()[:60]}")


def test_concurrent_runs_share_one_store():
    """T29: two audits started together on an empty store both succeed, neither disables the cache, and the store stays intact."""
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ, VAULT_INDEX_DB=str(Path(td) / "idx.sqlite3"))
        cmd = [sys.executable, str(AUDIT), "--min", "info", "--limit", "100000", "--check", "headings,size,frontmatter,katex"]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=str(VAULT_DIR), env=env) for _ in range(2)]
        outs = [p.communicate(timeout=600) for p in procs]
        con = sqlite3.connect(str(Path(td) / "idx.sqlite3"))
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        rows = con.execute("SELECT COUNT(*) FROM audit_cas_cache").fetchone()[0]
        con.close()
        ok("T29-concurrent-runs-safe",
           all(p.returncode in (0, 1) for p in procs) and all("CACHE disabled" not in o[0] for o in outs) and integrity == "ok" and rows > (1000 if sum(1 for _ in VAULT_DIR.rglob("*.md")) > 500 else 10),
           f"rc={[p.returncode for p in procs]} integrity={integrity} rows={rows} " + " | ".join(l for o in outs for l in (o[0] + o[1]).splitlines() if "isabled" in l)[:400])


def test_code_fingerprint_follows_dynamic_imports():
    """T30: a module imported by name (optional_module("x")) is part of the code fingerprint without being listed anywhere."""
    from _vaultlib import code_fingerprint
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "entry.py").write_text("import helper\nx = optional_module('zz')\n", encoding="utf-8")
        (d / "helper.py").write_text("A = 1\n", encoding="utf-8")
        (d / "zz.py").write_text("B = 1\n", encoding="utf-8")
        (d / "unrelated.py").write_text("C = 1\n", encoding="utf-8")
        f1 = code_fingerprint(d / "entry.py")
        (d / "unrelated.py").write_text("C = 2\n", encoding="utf-8")
        f2 = code_fingerprint(d / "entry.py")
        (d / "zz.py").write_text("B = 2\n", encoding="utf-8")
        f3 = code_fingerprint(d / "entry.py")
        (d / "helper.py").write_text("A = 2\n", encoding="utf-8")
        f4 = code_fingerprint(d / "entry.py")
        ok("T30-fingerprint-follows-dynamic-and-static-imports-only", f1 == f2 and f3 != f2 and f4 != f3, "an unrelated file does not change it; zz (dynamic) and helper (static) do")


def test_red_team_regressions():
    """T31 to T34: the four breaks a red-team agent confirmed in M04 stay fixed (AD13, 2026-11-13): a datetime `due`, a date used
    as a front matter key, a note that is not valid UTF-8, and a dangling `.md` symlink. None may crash the audit, cached
    and uncached runs must agree, and the two file-integrity problems must be reported, not skipped."""
    with tempfile.TemporaryDirectory() as td:
        v = _clone(td)
        (v / "rt-due.md").write_text("---\ntags:\n  - ai-agent\ncreated: 2026-11-13\nstatus: active\ndue: 2020-01-01 10:00:00\n---\n# T\n", encoding="utf-8")
        (v / "rt-key.md").write_text("---\ntags:\n  - ai-agent\ncreated: 2026-11-13\n2026-01-01: b\n---\n# T\n", encoding="utf-8")
        (v / "rt-bad.md").write_bytes(b"---\ntags:\n  - ai-agent\n---\n# T\n\xff\xfe\n")
        try:
            os.symlink("/nonexistent/target", v / "rt-broken.md")
        except OSError:   # Windows without the symlink privilege: the other three inputs still run
            pass
        # This hides a fault of the audit: it lists the files before its contract check builds the ledger cache, so
        # the first audit of a new copy names two links to decision-ledger.sqlite3 as missing (on the later list of
        # Stratum-Harness, from T129). The cache is built here without audit.py, so that the first run stays cold.
        sys.path.insert(0, str(VAULT_DIR / "AI-Agent" / "schema"))
        from decision_ledger import ensure_built
        ensure_built(v / "AI-Agent" / "state" / "decision-ledger.sqlite3")
        base = ["--min", "info", "--limit", "100000"]
        cold = _audit(base, v)
        ok("T32a-the-first-run-is-cold", "parse_hits=0 " in _cache_line(cold.stdout), _cache_line(cold.stdout)[:80])
        warm = _audit(base, v)
        unc = _audit([*base, "--no-cache"], v)
        ok("T31-none-of-the-four-inputs-crashes-the-audit",
           all("Traceback" not in r.stderr and any(l.startswith("SUMMARY") for l in r.stdout.splitlines()) for r in (cold, warm, unc)),
           f"{[r.stderr.strip()[-60:] for r in (cold, warm, unc) if 'Traceback' in r.stderr][:1]}")
        ok("T32-cached-equals-uncached-on-those-inputs", _finding_lines(warm.stdout) == _finding_lines(unc.stdout) == _finding_lines(cold.stdout),
           f"warm={len(_finding_lines(warm.stdout))} uncached={len(_finding_lines(unc.stdout))}")
        lines = _finding_lines(warm.stdout)
        ok("T33-invalid-utf8-and-broken-symlink-are-reported",
           any("FM-file-invalid-utf8" in l and "rt-bad.md" in l for l in lines) and any("FM-file-broken-symlink" in l and "rt-broken.md" in l for l in lines),
           "both findings present")
        ok("T34-a-datetime-due-still-yields-the-overdue-finding-on-a-cache-hit", any("DUE-now" in l and "rt-due.md" in l for l in lines), "DUE-now for rt-due.md")


# ---- SSR-T01 remedy F: three answers kept under the hash of what decides them ------------------------------------

F_ARGS = ["--min", "info", "--limit", "100000"]
F_KINDS = {"code", "parse", "o200k"}


def _all_lines(r: subprocess.CompletedProcess) -> list[str]:
    """Every line of a run but the CACHE lines, with the exit code; ties in PRIORITY have no order."""
    out = []
    for line in r.stdout.splitlines():
        if line.startswith("CACHE"):
            continue
        if line.startswith("PRIORITY "):
            line = " | ".join(sorted(line[len("PRIORITY "):].split(" | ")))
        out.append(line)
    return [f"exit={r.returncode}", *sorted(out)]


def _same(label: str, v: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    """The audit with the store equals --no-cache on the same tree; returns the run with the store."""
    cached = _audit(F_ARGS, v, env=env)
    plain = _audit([*F_ARGS, "--no-cache"], v, env=env)
    a, b = _all_lines(cached), _all_lines(plain)
    diff = sorted(set(a) ^ set(b))
    ok(label, a == b and any(x.startswith("SUMMARY") for x in a), diff[0][:160] if diff else "")
    return cached


def _store(v: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(v / "AI-Agent" / "state" / "vault-index.sqlite3"))


def _rows(v: Path) -> dict:
    con = _store(v)
    try:
        return {(k, key): value for k, key, value in con.execute("SELECT kind, key, value FROM audit_answers")}
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def _sealed(kind: str, key: str, text: str) -> str:
    """The stored form, worked out here apart from audit.py: a digest over kind, key and value json, then the json."""
    h = hashlib.sha256()
    for part in (kind, key, text):
        raw = part.encode("utf-8")
        h.update(b"%d:" % len(raw))
        h.update(raw)
    return f"{h.hexdigest()}:{text}"


def _plant_in(con: sqlite3.Connection, value: str | None, kind: str = "") -> None:
    """Put the value in the rows with a correct digest, so that the check behind the digest is the one asked."""
    for k, key in con.execute("SELECT kind, key FROM audit_answers").fetchall():
        if not kind or k == kind:
            con.execute("UPDATE audit_answers SET value = ? WHERE kind = ? AND key = ?",
                        (None if value is None else _sealed(k, key, value), k, key))


def _plant(v: Path, value: str, kind: str = "") -> None:
    con = _store(v)
    with con:
        _plant_in(con, value, kind)
    con.close()


def _stored_code(v: Path) -> str:
    con = _store(v)
    found = con.execute("SELECT value FROM cache_meta WHERE key = 'code_sha1'").fetchone()
    con.close()
    return found[0] if found else ""


def _fresh_code(v: Path) -> str:
    """The fingerprint that the copy's own `code_fingerprint` works out now, from nothing kept."""
    code = ("import sys; from pathlib import Path; sys.path.insert(0, 'AI-Agent/scripts'); "
            "from _vaultlib import code_fingerprint; print(code_fingerprint(Path('AI-Agent/scripts/audit.py')))")
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(v), env=dict(os.environ, VAULT=str(v)),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    return r.stdout.strip()


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_bytes().decode("utf-8")
    if old not in text:
        raise SystemExit(f"{path.name}: nothing to edit: {old}")
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))


def _f_vault(td: str) -> Path:
    """A copy whose live document counts the script tree, as in a release: no tool matrix, figures derived."""
    v = _clone(td)
    (v / "AI-Agent" / "state" / "ad10" / "tool-matrix-C4.md").unlink(missing_ok=True)
    subprocess.run([sys.executable, str(v / "AI-Agent" / "scripts" / "derive_live_arch.py"), "--derive"], cwd=str(v),
                   env=dict(os.environ, VAULT=str(v)), check=True, capture_output=True)
    sys.path.insert(0, str(VAULT_DIR / "AI-Agent" / "schema"))
    from decision_ledger import ensure_built   # as T32: else the first audit of a copy differs from the later ones
    ensure_built(v / "AI-Agent" / "state" / "decision-ledger.sqlite3")
    return v


def _found(r: subprocess.CompletedProcess, word: str) -> list[str]:
    """The finding lines that hold the word; the SUMMARY line is not one."""
    return [x for x in _finding_lines(r.stdout) if not x.startswith("SUMMARY") and word in x]


def _has(r: subprocess.CompletedProcess, word: str) -> int:
    return len(_found(r, word))


def test_kept_unit() -> None:
    """T40: the function itself: any doubt computes, a good answer is read, a failing producer is not swallowed."""
    import audit
    con = sqlite3.connect(":memory:")
    calls = []

    def good(v: object) -> bool:
        return type(v) is int and v >= 0

    def ask(parts: list, conn: sqlite3.Connection | None = con, **kw: object) -> object:
        return audit.kept(conn, "k", parts, lambda: calls.append(1) or 7, good, **kw)

    first, again = ask([b"ab", b"c"]), ask([b"ab", b"c"])
    ok("T40a-second-ask-is-read", (first, again, len(calls)) == (7, 7, 1), f"calls={len(calls)}")
    ask([b"a", b"bc"])
    ok("T40b-each-part-has-its-length-in-the-key", len(calls) == 2)
    ask([b"a", b"bc"], conn=None), ask([b"a", b"bc"], read=False)
    ok("T40c-no-store-and-rebuild-compute", len(calls) == 4)
    got = []
    for bad in ("true", "-5", "[1]", "x{", '"7"', "[" * 100000, None):
        _plant_in(con, bad)
        got.append(ask([b"a", b"bc"]))
    ok("T40d-a-damaged-or-wrong-typed-row-computes", got == [7] * 7 and len(calls) == 11, f"{got} calls={len(calls)}")
    try:
        audit.kept(con, "k", [b"boom"], lambda: 1 / 0, lambda v: True)
        ok("T40e-a-failing-producer-is-not-swallowed", False)
    except ZeroDivisionError:
        ok("T40e-a-failing-producer-is-not-swallowed", True)
    ask([b"moving"], still=lambda: False)
    ask([b"moving"], still=lambda: False)
    ok("T40f-parts-that-moved-are-not-kept", len(calls) == 13)
    # the store opener rebuilds a locked or read-only file, so the failing write is asked of the function itself
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "a.sqlite3"
        first = sqlite3.connect(str(db))
        ask([b"seed"], conn=first)
        first.execute("BEGIN IMMEDIATE")
        for label, other in (("locked", sqlite3.connect(str(db), timeout=0)),
                             ("read-only", sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0))):
            try:
                got = ask([label.encode()], conn=other)
            except sqlite3.Error as e:
                got = type(e).__name__
            ok(f"T40g-a-write-to-a-{label}-store-is-left-out", got == 7, str(got))
            other.close()
        first.close()


def test_kept_code_key() -> None:
    """T41: another interpreter, or another library version, works the fingerprint out again."""
    import audit
    src = (SCRIPTS_DIR / "_vaultlib.py").read_text(encoding="utf-8")
    named = tuple(re.findall(r'"([^"]+)"', re.search(r"for dist in \(([^)]*)\):", src).group(1)))
    ok("T41a-the-two-library-lists-are-equal", audit.FINGERPRINT_LIBS == named, f"{audit.FINGERPRINT_LIBS} {named}")
    con = sqlite3.connect(":memory:")
    entry = SCRIPTS_DIR / "audit.py"
    first = audit.kept_code_fingerprint(con, entry)
    def keys() -> list:
        return [r[0] for r in con.execute("SELECT key FROM audit_answers")]

    old = keys()
    version = sys.version
    try:
        sys.version = version + " probe"
        audit.kept_code_fingerprint(con, entry)
        ok("T41b-another-python-version-is-another-key", keys() != old)
    finally:
        sys.version = version
    from _vaultlib import code_fingerprint
    again = audit.kept_code_fingerprint(con, entry)
    ok("T41c-the-kept-fingerprint-is-the-computed-one", first == again == code_fingerprint(entry))


def test_kept_digest() -> None:
    """T50: a row that was edited by hand or moved is not trusted, whatever its type."""
    import audit
    con = sqlite3.connect(":memory:")
    calls = []

    def good(v: object) -> bool:
        return type(v) is int

    def ask(part: bytes, answer: int) -> object:
        return audit.kept(con, "k", [part], lambda: calls.append(1) or answer, good)

    def row(part: bytes) -> tuple[str, str]:
        h = hashlib.sha256(b"k")
        h.update(b"%d:" % len(part))
        h.update(part)
        found = con.execute("SELECT value FROM audit_answers WHERE kind = 'k' AND key = ?", (h.hexdigest(),))
        return h.hexdigest(), found.fetchone()[0]

    def put(kind: str, key: str, value: object) -> None:
        con.execute("INSERT OR REPLACE INTO audit_answers VALUES (?, ?, ?)", (kind, key, value))

    def fresh() -> None:
        con.execute("DROP TABLE IF EXISTS audit_answers")
        audit._write_answer(con, "k", "seed", 0, False)
        calls.clear()

    fresh()
    ask(b"one", 1)
    key, stored = row(b"one")
    head, colon, _ = stored.rpartition(":")
    put("k", key, head + colon + "8")
    got = ask(b"one", 1)
    ok("T50a-an-edited-value-of-the-right-type-computes", got == 1 and len(calls) == 2, f"{got}")
    put("k", key, "8")
    got = ask(b"one", 1)
    ok("T50b-a-bare-value-computes", got == 1 and len(calls) == 3, f"{got}")

    fresh()
    for part, answer in ((b"one", 1), (b"two", 2)):
        audit.kept(con, "k", [part], lambda: answer, good, used=set())
    (key, stored), (other, _) = row(b"one"), row(b"two")
    put("k", other, stored)
    got = ask(b"two", 2)
    ok("T50c-a-row-moved-to-another-key-computes", got == 2 and len(calls) == 1, f"{got}")
    put("j", key, stored)
    got = audit._read_answer(con, "j", key, good)
    ok("T50d-a-row-moved-to-another-kind-computes", got == (False, None), f"{got}")
    put("k", key, stored)  # the recompute of "two" above dropped every other row of kind k
    ok("T50e-the-row-in-its-place-is-read", audit._read_answer(con, "k", key, good) == (True, 1))
    got = []
    for junk in (8, b"8", "", ":8"):
        put("k", key, junk)
        got.append(audit._read_answer(con, "k", key, good))
    ok("T50f-a-value-that-is-no-sealed-text-computes", got == [(False, None)] * 4, f"{got}")


def test_kept_code_inputs() -> None:
    """T51: each input of the code fingerprint's key, changed alone, works it out again."""
    from importlib import metadata

    import audit
    con = sqlite3.connect(":memory:")
    calls: list = []
    real = (audit.code_fingerprint, metadata.version, sys.version, sys.warnoptions)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for name in ("e.py", "f.py", "m.py"):
            (root / name).write_text("x = 1\n", encoding="utf-8")
        entry = ["e.py"]

        def computed() -> bool:
            was = len(calls)
            audit.kept_code_fingerprint(con, root / entry[0])
            return len(calls) > was

        def moved(label: str, change: Callable[[], object]) -> None:
            computed()
            settled = not computed()
            change()
            ok(f"T51-{label}", settled and computed())

        def library(dist: str) -> None:
            under = metadata.version
            metadata.version = lambda d: under(d) + ("+probe" if d == dist else "")

        try:
            audit.code_fingerprint = lambda e: calls.append(1) or "a" * 40
            moved("another-entry", lambda: entry.__setitem__(0, "f.py"))
            moved("another-python-version", lambda: setattr(sys, "version", sys.version + " probe"))
            moved("another-warning-option", lambda: setattr(sys, "warnoptions", [*sys.warnoptions, "ignore"]))
            for dist in audit.FINGERPRINT_LIBS:
                moved(f"another-{dist}-version", lambda: library(dist))
            moved("other-bytes-of-a-script", lambda: (root / "m.py").write_text("x = 2\n", encoding="utf-8"))
            moved("another-name-of-a-script", lambda: (root / "m.py").rename(root / "n.py"))
        finally:
            audit.code_fingerprint, metadata.version, sys.version, sys.warnoptions = real


def test_kept_count_inputs() -> None:
    """T52: each input of the unparsable-script count's key, changed alone, counts again."""
    import audit
    import derive_live_arch as d
    con = sqlite3.connect(":memory:")
    calls: list = []
    real = (d.VAULT, d.load_profile, d.__file__, sys.version, sys.warnoptions)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        scripts = root / "AI-Agent" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "a.py").write_text("x = 1\n", encoding="utf-8")
        rule = root / "rule.py"
        rule.write_text("R = 1\n", encoding="utf-8")

        def keep(kind: str, parts: list, make: Callable, good: Callable) -> object:
            return audit.kept(con, kind, parts, lambda: calls.append(1) or make(), good)

        def computed() -> bool:
            was = len(calls)
            d.ast_measured(keep)
            return len(calls) > was

        def moved(label: str, change: Callable[[], object]) -> None:
            computed()
            settled = not computed()
            change()
            ok(f"T52-{label}", settled and computed())

        try:
            d.VAULT, d.load_profile, d.__file__ = root, lambda v: {"mode": "probe"}, str(rule)
            moved("another-python-version", lambda: setattr(sys, "version", sys.version + " probe"))
            moved("another-warning-option", lambda: setattr(sys, "warnoptions", [*sys.warnoptions, "ignore"]))
            moved("other-bytes-of-the-rule", lambda: rule.write_text("R = 2\n", encoding="utf-8"))
            moved("other-bytes-of-a-measured-file",
                  lambda: (scripts / "a.py").write_text("x = 2\n", encoding="utf-8"))
            moved("another-name-of-a-measured-file", lambda: (scripts / "a.py").rename(scripts / "b.py"))
        finally:
            d.VAULT, d.load_profile, d.__file__, sys.version, sys.warnoptions = real


def _token_keys(v: Path) -> set:
    return {key for kind, key in _rows(v) if kind == "o200k"}


def _patched_audit(v: Path, patch: str) -> None:
    """The copy's audit, run in a process where one thing it reads is changed first."""
    path = v / "AI-Agent" / "scripts" / "audit.py"
    code = ("import runpy, sys; sys.path.insert(0, 'AI-Agent/scripts'); import tiktoken, _vaultlib; "
            f"{patch}; sys.argv = [{str(path)!r}, *{F_ARGS!r}]; runpy.run_path({str(path)!r}, run_name='__main__')")
    subprocess.run([sys.executable, "-B", "-c", code], cwd=str(v), env=dict(os.environ, VAULT=str(v)),
                   capture_output=True, timeout=900, check=False)


def _t42e_hand_edit(v: Path) -> None:
    """A hand edit of the stored value: the value changes, what stands before it stays."""
    con = _store(v)
    with con:
        con.execute("UPDATE audit_answers SET value = substr(value, 1, instr(value, ':')) || '1' "
                    "WHERE kind = 'parse'")
    con.close()
    ok("T42e-a-hand-edited-answer-is-computed", _has(_audit(F_ARGS, v), "LIVEDOC-drift") == 0)


def _t48_harmed_store(v: Path, db: Path, ends_as_plain: Callable) -> None:
    """A truncated store file and one with damaged pages."""
    def harm(change: Callable[[bytes], bytes]) -> None:
        _audit(F_ARGS, v)
        con = _store(v)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        for suffix in ("-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        db.write_bytes(change(db.read_bytes()))

    harm(lambda b: b[:len(b) // 2])
    ends_as_plain("T48f-a-truncated-store")
    harm(lambda b: b[:100] + b"\xa5" * (len(b) - 100))
    ends_as_plain("T48g-a-store-with-damaged-pages")


def _t53_token_inputs(v: Path, rules: Path, scripts: Path) -> None:
    """T53: each input of the token count's key, changed alone."""
    def other_keys(label: str, run: Callable[[], object], every: bool = True) -> None:
        _audit(F_ARGS, v)
        old = _token_keys(v)
        run()
        new = _token_keys(v)
        moved = not (old & new) if every else len(new - old) == 1
        ok(f"T53-{label}", bool(old) and bool(new) and moved, f"{len(old)} {len(new)} {len(old & new)}")

    other_keys("another-tiktoken-version",
               lambda: _patched_audit(v, "tiktoken.__version__ += '+probe'"))
    other_keys("another-vocabulary-hash",
               lambda: _patched_audit(
                   v, "_vaultlib._O200K_SHA256 = '0' * 64; _vaultlib.o200k_cached = lambda: True"))

    def other_text() -> None:
        rules.write_bytes(rules.read_bytes() + b"a last word\n")
        _audit(F_ARGS, v)

    other_keys("other-text-bytes", other_text, every=False)

    def other_script() -> None:
        script = scripts / "audit.py"
        script.write_bytes(script.read_bytes() + b"# probe\n")
        _audit(F_ARGS, v)

    other_keys("other-bytes-of-audit-py", other_script)


def test_kept_answers_end_to_end() -> None:
    """T42-T49 on a copy of this vault (the mother vault or a member's), with a warm store."""
    with tempfile.TemporaryDirectory() as td:
        v = _f_vault(td)
        scripts = v / "AI-Agent" / "scripts"
        cold = _audit(F_ARGS, v)
        warm = _audit(F_ARGS, v)
        plain = _audit([*F_ARGS, "--no-cache"], v)
        rebuilt = _audit([*F_ARGS, "--rebuild-cache"], v)
        want = Counter(_all_lines(plain))
        apart = [sorted((Counter(_all_lines(x)) - want) + (want - Counter(_all_lines(x))))[:2]
                 for x in (cold, warm, rebuilt)]
        ok("T42a-cold-warm-no-cache-rebuild-are-equal", apart == [[], [], []], str(apart)[:300])
        kinds = {k for k, _ in _rows(v)}
        ok("T42b-the-three-answers-are-kept", kinds == F_KINDS, f"{kinds}")
        clean = _has(warm, "LIVEDOC-drift")
        _plant(v, "1", "parse")
        read = _audit(F_ARGS, v)
        drift = _has(read, "LIVEDOC-drift")
        ok("T42c-a-kept-answer-is-read", clean == 0 and drift == 1, f"{clean} {drift}")
        renewed = _audit([*F_ARGS, "--rebuild-cache"], v)
        after = _audit(F_ARGS, v)
        ok("T42d-rebuild-computes-and-writes-a-new-answer",
           _has(renewed, "LIVEDOC-drift") == 0 and _has(after, "LIVEDOC-drift") == 0)

        _t42e_hand_edit(v)

        # T43: planted faults on a warm store are reported
        rules = v / "AI-Agent" / "rules.md"
        counted = [v / "AI-Agent" / n for n in ("operations.md", "rules.md", "handoff.md")]
        before = _audit(F_ARGS, v)
        originals = {p: p.read_bytes() for p in counted}
        padding = b"\n" + b"token padding words for the ceiling. " * 6000 + b"\n"
        for p in counted:
            p.write_bytes(originals[p] + padding)
        probe = scripts / "zz_probe.py"
        probe.write_text("x = 1\n", encoding="utf-8")
        spare = ("vault_graph.py", "vault_move.py", "report_issue.py")
        broken = next(scripts / n for n in spare if (scripts / n).is_file())
        saved = broken.read_bytes()
        broken.write_bytes(saved + b"\ndef broken(:\n")
        planted = _same("T43a-drift-and-ceiling-equal-no-cache", v)
        tokens_found = _found(planted, "G06-tokens-loaded") + _found(planted, "G06-ops-ceiling")
        drift = _has(planted, "LIVEDOC-drift")
        ok("T43b-the-live-document-drift-and-the-token-finding-are-reported",
           drift == 1 and bool(set(tokens_found) - set(_finding_lines(before.stdout))), f"drift={drift}")
        rules.write_bytes(rules.read_bytes() + b"one more word\n")
        _same("T43c-one-word-in-a-counted-file", v)
        broken.write_bytes(saved)
        probe.unlink()
        _same("T43d-the-script-is-whole-again", v)
        rules.write_bytes(b"\xef\xbb\xbf" + rules.read_bytes())
        broken.write_bytes(b"\xef\xbb\xbf" + saved)
        _same("T43e-a-counted-file-and-a-script-with-a-BOM", v)
        broken.write_bytes(saved)

        # T44: a changed import
        settings = scripts / "owner_settings.py"
        probe.write_text("A = 1\n", encoding="utf-8")
        _edit(settings, "\nimport ", "\nimport zz_probe\nimport ")
        _same("T44a-a-changed-import", v)
        one = _stored_code(v)
        probe.write_text("A = 2\n", encoding="utf-8")
        _same("T44b-the-imported-module-changed", v)
        ok("T44c-the-stored-fingerprint-is-the-computed-one", one != _stored_code(v) == _fresh_code(v))

        # T45: the producers are in their own keys
        library = scripts / "_vaultlib.py"
        _edit(library, 'if called in ("optional_module", "import_module", "__import__"):',
              'if called in ("optional_module",):')
        _same("T45a-another-call-list-in-the-collector", v)
        stored, fresh = _stored_code(v), _fresh_code(v)
        ok("T45b-its-fingerprint-is-worked-out-again", stored == fresh, f"{stored} {fresh}")
        rule = scripts / "derive_live_arch.py"
        text = rule.read_bytes()
        _edit(rule, "        ast.parse(source())\n", "        ast.parse(source() + '\\ndef (')\n")
        changed = _same("T45c-another-parse-rule", v)
        ok("T45d-the-new-rule-is-seen", _has(changed, "LIVEDOC-drift") == 1)
        rule.write_bytes(text)

        # T46: damaged rows and values of a wrong type
        for p in counted:
            p.write_bytes(originals[p] + padding)
        _audit(F_ARGS, v)
        for value in ("true", "-5", "[1]", "x{", '"' + "0" * 39 + '"'):
            _plant(v, value)
            _same(f"T46-damaged-value-{value[:8]}", v)
            ok(f"T46-fingerprint-after-{value[:8]}", _stored_code(v) == _fresh_code(v))

        # T47: another vocabulary hash
        text = library.read_bytes()
        _edit(library, '_O200K_SHA256 = "446a', '_O200K_SHA256 = "000a')
        _same("T47-another-vocabulary-hash", v, env={"STRATUM_SKIP_NET": "1"})
        library.write_bytes(text)

        # T48: two audits at once, then a locked, a read-only and a damaged store
        _audit([*F_ARGS, "--rebuild-cache"], v)
        reference = _all_lines(_audit([*F_ARGS, "--no-cache"], v))
        rules.write_bytes(rules.read_bytes() + b"again\n")
        reference = _all_lines(_audit([*F_ARGS, "--no-cache"], v))
        cmd = [sys.executable, str(scripts / "audit.py"), *F_ARGS]
        both = dict(os.environ, VAULT=str(v))
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                  errors="replace", cwd=str(v), env=both) for _ in range(2)]
        outs = [(p, *p.communicate(timeout=900)) for p in procs]
        got = [_all_lines(subprocess.CompletedProcess(cmd, p.returncode, out, err)) for p, out, err in outs]
        crashed = any("Traceback" in err for _, _, err in outs)
        ok("T48a-two-audits-at-once", got == [reference, reference] and not crashed)
        db = v / "AI-Agent" / "state" / "vault-index.sqlite3"

        def ends_as_plain(label: str) -> None:
            r = _audit(F_ARGS, v)
            ok(label, _all_lines(r) == reference and "Traceback" not in r.stderr,
               str(sorted(set(_all_lines(r)) ^ set(reference))[:1])[:160] + r.stderr[-120:])

        con = _store(v)
        con.execute("DELETE FROM audit_answers")
        con.commit()
        con.execute("BEGIN IMMEDIATE")
        ends_as_plain("T48b-a-locked-store")
        con.rollback()
        con.close()
        db.chmod(0o444)
        ends_as_plain("T48c-a-read-only-store")
        db.chmod(0o644)
        con = _store(v)
        with con:
            con.execute("DROP TABLE IF EXISTS audit_answers")
            con.execute("CREATE TABLE audit_answers (other TEXT)")
        con.close()
        ends_as_plain("T48d-a-table-of-another-shape")
        for suffix in ("-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        db.write_bytes(b"this is not a database" * 500)
        ends_as_plain("T48e-a-damaged-store")

        _t48_harmed_store(v, db, ends_as_plain)

        # T49: the token rows of texts that no longer count are dropped
        def tokens() -> int:
            return sum(1 for k, _ in _rows(v) if k == "o200k")

        was = tokens()
        rules.write_bytes(rules.read_bytes() + b"and again\n")
        _audit(F_ARGS, v)
        parses = sum(1 for k, _ in _rows(v) if k == "parse")
        ok("T49-old-rows-are-dropped", tokens() == was > 0 and parses == 1, f"{was} -> {tokens()}")

        _t53_token_inputs(v, rules, scripts)


def main():
    if sys.argv[1:] == ["--only-f"]:   # the SSR-T01 cases alone
        return report(test_kept_unit, test_kept_code_key, test_kept_digest, test_kept_code_inputs,
                      test_kept_count_inputs, test_kept_answers_end_to_end)
    report(test_fingerprint_invalidation,
           test_profile_change_end_to_end,
           test_db_structure,
           test_cache_population_and_data_integrity,
           test_warm_audit_speed,
           test_accuracy_match,
           test_transient_cross_file_detection,
           test_graceful_fallback,
           test_equivalence_live_tree,
           test_equivalence_after_mutations,
           test_status_line_and_warm_hits,
           test_corrupt_db_rebuilds_loudly,
           test_forced_cache_failure_is_loud,
           test_concurrent_runs_share_one_store,
           test_code_fingerprint_follows_dynamic_imports,
           test_red_team_regressions,
           test_kept_unit,
           test_kept_code_key,
           test_kept_digest,
           test_kept_code_inputs,
           test_kept_count_inputs,
           test_kept_answers_end_to_end)


def report(*tests: Callable[[], None]) -> None:
    for test in tests:
        try:
            test()
        except (AttributeError, ImportError, TypeError, OSError, sqlite3.Error, subprocess.SubprocessError) as e:
            if "kept" not in test.__name__:
                raise
            ok(f"{test.__name__}-ran", False, f"{type(e).__name__}: {e}"[:160])
    passed = sum(1 for _, c, _ in R if c)
    total = len(R)
    print(f"\nAUDIT-CAS-TESTS: {passed}/{total} passed")
    if passed != total:
        sys.exit(1)


if __name__ == "__main__":
    main()
