# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for state (2026-10-23, AD10 C15 stage 3): validates the state.py
helpers on controlled data -- date parsing (ISO + Arabic), latest() sorting,
deferral line regexes, section extraction, and club selftest integration.
Usage: state-tests"""

def _U(s):
    """ASCII-escaped test data: the shipped sources hold no Arabic literal."""
    return s.encode("ascii").decode("unicode_escape")

import sys
import datetime
from pathlib import Path

import state as S
from _vaultlib import rmtree_force

# The notices about local files are shown once and then cleared. Some cases print the whole report on this vault, and
# its owner would lose them, so only T97-T99 of state_local-tests.py call the real function, on a vault of their own.
S.print_local_files = lambda: None

R = []


def _sweep(folder: str | Path) -> None:
    """Remove the folder of some cases at their end. On Windows another program may still hold a file of it; that
    leaves the folder to the test runner and must not end the suite before its verdict."""
    try:
        rmtree_force(folder)
    except OSError as e:
        print(f"LEFT {folder}: {e}")


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


RELEASE = S.PROFILE.get("mode") == "release"   # a release has English headings and no architecture or club sections
HAS_AR = bool(S.locale_value("NORMALIZE", {}))


def aok(name, cond, got=""):
    """ok(), run only where the Arabic locale tables exist."""
    if HAS_AR:
        ok(name, cond, got)
    else:
        print(f"SKIP {name}: no Arabic locale in this tree")


# --- line_date ---
# T1: ISO date parses
ok("T1-iso", S.line_date("updated 2026-09-28 done") == datetime.date(2026, 9, 28), str(S.line_date("updated 2026-09-28 done")))

# T2: Arabic date (day month year) parses
aok("T2-arabic", S.line_date(_U(r"28 \u0633\u0628\u062a\u0645\u0628\u0631 2026")) == datetime.date(2026, 9, 28), str(S.line_date(_U(r"28 \u0633\u0628\u062a\u0645\u0628\u0631 2026"))))

# T3: Arabic-Indic digits are translated
aok("T3-arabic-digits", S.line_date(_U(r"\u0662\u0660\u0662\u0666-\u0660\u0669-\u0662\u0668")) == datetime.date(2026, 9, 28), str(S.line_date(_U(r"\u0662\u0660\u0662\u0666-\u0660\u0669-\u0662\u0668"))))

# T4: no date -> None
ok("T4-none", S.line_date("no date here") is None, str(S.line_date("no date here")))

# T5: unknown month name -> None
ok("T5-unknown-month", S.line_date("28 NotAMonth 2026") is None, str(S.line_date("28 NotAMonth 2026")))

# --- latest ---
# T6: newest progress lines sorted ascending by date (newest is last, n=2)
lines = ["- 2026-09-01 first", "- 2026-10-15 newest", "- 2026-09-20 middle"]
ok("T6-latest", S.latest(lines) == ["- 2026-09-20 middle", "- 2026-10-15 newest"], str(S.latest(lines)))

# T7: n=1 returns only the newest
ok("T7-latest-n1", S.latest(lines, n=1) == ["- 2026-10-15 newest"], str(S.latest(lines, 1)))

# T8: undated lines get the date of the nearest preceding ### heading (newest is last)
lines2 = ["### 2026-09-25 dated heading", "- undated line under it", "- 2026-10-01 explicitly dated"]
ok("T8-heading-date", S.latest(lines2)[-1] == "- 2026-10-01 explicitly dated" and S.latest(lines2)[0] == "- undated line under it", str(S.latest(lines2)))

# T9: input order does not matter (sorted internally)
lines3 = ["- 2026-10-15 newest", "- 2026-09-01 first", "- 2026-09-20 middle"]
ok("T9-order-independent", S.latest(lines3) == S.latest(lines), str(S.latest(lines3)))

# --- deferral line regexes ---
# T10: DEF_LINE captures the id from a deferral line
m = S.DEF_LINE.match("- [ ] Review architecture plan [id:: D-101]")
ok("T10-defline", m is not None and m.group(1) == "D-101", str(m.groups()) if m else "no match")

# T11: DEF_LINE does not match a checked-off line
m = S.DEF_LINE.match("- [x] Review architecture plan [id:: D-101]")
ok("T11-defline-checked", m is None, str(m))

# T12: TAG_COUNT captures tag name and threshold
m = S.TAG_COUNT.search('[state:: "opens count >= 2"]')
ok("T12-tagcount", m is not None and m.group(1) == "opens" and m.group(2) == "2", str(m.groups()) if m else "no match")

# --- section_lines ---
TEXT = _U(r"## \u0627\u0644\u062e\u0637\u0648\u0627\u062a \u0627\u0644\u0642\u0627\u062f\u0645\u0629\n- [ ] task A\n- [ ] task B\n\n## \u0633\u062c\u0644 \u0627\u0644\u062a\u0642\u062f\u0645\n- 2026-10-01 did X\n")
# T13: extracts lines under a matching heading
got = S.section_lines(TEXT, (_U(r"\u0627\u0644\u062e\u0637\u0648\u0627\u062a \u0627\u0644\u0642\u0627\u062f\u0645\u0629"),))
ok("T13-section-lines", len(got) == 2 and all(l.strip().startswith("- [ ]") for l in got), str(got))

# T14: no match -> empty
ok("T14-no-section", S.section_lines(TEXT, ("nonexistent",)) == [], str(S.section_lines(TEXT, ("nonexistent",))))

# --- club_selftest integration ---
# T15: club_selftest runs and reports all PASS (0 failures)
_CS = S.club_module()
if _CS is None:
    print("SKIP T15-club-selftest: the club section is not part of this tree")
else:
    result = _CS.club_selftest()
    ok("T15-club-selftest", result == 0, f"exit={result}")


# --- delta-only tests (AD13 M01) ---
import time
t0 = time.time()
delta_out = S.delta_state()
elapsed = time.time() - t0

# T16: delta_state returns non-empty string
ok("T16-delta-output", isinstance(delta_out, str) and len(delta_out) > 0, delta_out[:50])

# T17: contains required stateless sections
has_sections = all(k in delta_out for k in ("dirty:", "commits:", "active:", "integrity:"))
ok("T17-delta-sections", has_sections, delta_out)

# T18: integrity is masked to single line format
integ_lines = [l for l in delta_out.splitlines() if l.startswith("integrity:")]
ok("T18-integrity-masked", len(integ_lines) == 1 and "run archops check for details" in integ_lines[0], str(integ_lines))

# T19: output size is strictly < 50 tokens (using len//4 and word count)
tok_est = max(1, len(delta_out) // 4)
ok("T19-token-count", tok_est < 50, f"tokens={tok_est}, chars={len(delta_out)}")

# T20: --delta-only stays quick. The ceiling is generous on purpose: it guards against a scan of the whole vault (seconds), not
# against a cold disk or a long Git history, which made a 0.15s limit fail on a fresh clone.
ok("T20-exec-time", elapsed < 1.5, f"{elapsed:.4f}s")

# T21: main(["--delta-only"]) exits cleanly with 0
ret = S.main(["--delta-only"])
ok("T21-main-delta", ret == 0, f"exit={ret}")

# --- T-02c: upgrade alerts (read-only), profile-driven headings, check_on, hubs without arch_contract ---
import json
import tempfile

_tmp = Path(tempfile.mkdtemp(prefix="state-t02c-"))
try:
    ok("T22-alerts-absent-file-is-silent", S.upgrade_alerts(_tmp) == [])
    (_tmp / ".vault-release").mkdir()
    _pr = _tmp / S.PENDING_REVIEW
    _pr.write_text(json.dumps({"pending": [{"id": "conflict-skew", "severity": "high", "summary": "base moved"},
                                           {"id": "cli-1", "summary": "flag renamed"}]}), encoding="utf-8")
    _rows = S.upgrade_alerts(_tmp)
    ok("T23-alerts-rows", _rows == ["HIGH\tconflict-skew\tbase moved", "WARN\tcli-1\tflag renamed"], _rows)
    _before = _pr.read_bytes()
    S.upgrade_alerts(_tmp)
    ok("T24-alerts-read-only", _pr.read_bytes() == _before)
    _pr.write_text("{not json", encoding="utf-8")
    ok("T25-alerts-malformed-no-crash", S.upgrade_alerts(_tmp)[0].startswith("WARN\tpending-review unreadable"), S.upgrade_alerts(_tmp))
    _pr.write_text('["a"]', encoding="utf-8")
    ok("T26-alerts-wrong-shape-no-crash", S.upgrade_alerts(_tmp)[0].startswith("WARN\t"), S.upgrade_alerts(_tmp))
finally:
    _sweep(_tmp)

if RELEASE:
    ok("T27-default-headings-unchanged", S.NEXT == ("Next Steps",) and S.LOG == ("Progress Log", "Changelog"), (S.NEXT, S.LOG))
else:
    ok(
        "T27-default-headings-unchanged",
        S.NEXT
        == (
            _U(r"\u0627\u0644\u062e\u0637\u0648\u0627\u062a \u0627\u0644\u0642\u0627\u062f\u0645\u0629"),
            "Next Steps",
        )
        and S.LOG
        == (
            _U(r"\u0633\u062c\u0644 \u0627\u0644\u062a\u0642\u062f\u0645"),
            _U(r"\u0633\u062c\u0644 \u0627\u0644\u062a\u063a\u064a\u064a\u0631\u0627\u062a"),
            "Progress Log",
        ),
        (S.NEXT, S.LOG),
    )
ok("T28-check_on-default-true", (not S.check_on("arch") and not S.check_on("club")) if RELEASE else (S.check_on("arch") and S.check_on("club")))
_saved = S.PROFILE
try:
    S.PROFILE = {**_saved, "checks": {"disabled": ["arch"]}}
    ok("T29-check_on-disabled", not S.check_on("arch") and S.check_on("club"))
    # hubs() with arch disabled and no system_homes must not import arch_contract
    import sys as _s
    _s.modules.pop("arch_contract", None)
    S.hubs()
    ok("T30-hubs-arch-off-no-import", "arch_contract" not in _s.modules)
    import contextlib
    import io
    S.PROFILE = {**_saved, "checks": {"disabled": ["arch", "club"]}}
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        S.run_default(1)
    _o = _buf.getvalue()
    ok("T32-run-default-skips-disabled-sections", "## architecture" not in _o and "## club" not in _o and "## active work" in _o)
    S.PROFILE = {**_saved}
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        S.run_default(1)
    ok("T33-run-default-keeps-sections-when-enabled", RELEASE or ("## architecture" in _buf.getvalue() and "## club" in _buf.getvalue()))
    S.PROFILE = {**_saved, "paths": {**_saved["paths"], "system_homes": ["02-Areas"]}}
    _s.modules.pop("arch_contract", None)
    ok("T31-hubs-profile-homes-no-import", bool(S.hubs()) and "arch_contract" not in _s.modules)
finally:
    S.PROFILE = _saved

# T34-T38 (T-02d, U-49): .venv lock stamp
import hashlib as _hl
_v = Path(tempfile.mkdtemp(prefix="state-venv-"))
try:
    ok("T34-venv-alert-silent-without-venv", S.venv_lock_alert(_v) == [])
    (_v / "uv.lock").write_text("lock-v1", encoding="utf-8")
    ok("T35-venv-alert-silent-without-stamp", S.venv_lock_alert(_v) == [])
    (_v / ".venv").mkdir()
    (_v / S.VENV_STAMP).write_text(_hl.sha256(b"lock-v1").hexdigest() + "\n", encoding="utf-8")
    ok("T36-venv-alert-silent-when-current", S.venv_lock_alert(_v) == [])
    (_v / "uv.lock").write_text("lock-v2", encoding="utf-8")
    _a = S.venv_lock_alert(_v)
    ok("T37-venv-alert-warns-when-stale", len(_a) == 1 and _a[0].startswith("WARN\tvenv-stale"), _a)
    (_v / S.VENV_STAMP).write_text(_hl.sha256(b"lock-v2").hexdigest(), encoding="utf-8")
    ok("T38-venv-alert-clears-after-refresh", S.venv_lock_alert(_v) == [])
finally:
    _sweep(_v)

# T-05: the net-preflight line goes to $STRATUM_NET_LOG when it is set, and the default log is left alone
import os as _os
import tempfile as _tf
_nl = Path(_tf.mkdtemp()) / "net.log"
_os.environ["STRATUM_NET_LOG"] = str(_nl)
try:
    S._probe = lambda host, port, af: False   # no network is touched
    S._net_preflight()
    ok("T-05-net-log-override-is-written", _nl.is_file() and _nl.read_text(encoding="utf-8").count("\n") == 1, _nl.exists())
finally:
    _os.environ.pop("STRATUM_NET_LOG", None)

# STRATUM_SKIP_NET=1: no probe is made, the line stays visible as `skipped`, and IPv6 is not probed once IPv4 answers
_nl2 = Path(_tf.mkdtemp()) / "net2.log"
_os.environ["STRATUM_NET_LOG"] = str(_nl2)
_calls = []
try:
    _os.environ["STRATUM_SKIP_NET"] = "1"
    S._probe = lambda host, port, af: _calls.append(af) or True
    ok("T-06-skip-net-makes-no-probe-and-reports-skipped", S._net_preflight() == "skipped" and not _calls, _calls)
    ok("T-06b-skip-net-still-writes-the-log-line", "skipped" in _nl2.read_text(encoding="utf-8"))
    _os.environ.pop("STRATUM_SKIP_NET")
    _calls.clear()
    import socket as _sk
    ok("T-06c-ipv4-up-skips-the-ipv6-probe", S._net_preflight() == "up" and set(_calls) == {_sk.AF_INET}, _calls)
finally:
    _os.environ.pop("STRATUM_NET_LOG", None)
    _os.environ.pop("STRATUM_SKIP_NET", None)

# Step 5: digits of any script normalise to ASCII with no locale data, and dates written with them parse
ok("T-07-normalize-digits-handles-arabic-indic-extended-and-devanagari", S.normalize_digits(_U(r"\u0662\u0660\u0662\u0666-\u06f1\u06f1-\u0967\u096f ok 7")) == "2026-11-19 ok 7", S.normalize_digits(_U(r"\u0662\u0660\u0662\u0666-\u06f1\u06f1-\u0967\u096f ok 7")))
ok("T-07b-line-date-reads-an-arabic-indic-iso-date", S.line_date(_U(r"- \u0662\u0660\u0662\u0666-\u0661\u0661-\u0661\u0669 done")) == datetime.date(2026, 11, 19), S.line_date(_U(r"- \u0662\u0660\u0662\u0666-\u0661\u0661-\u0661\u0669 done")))

# AD13 B2: stale active work streams print one line; fresh ones keep full detail
_today = datetime.date(2026, 11, 15)
_nxt = ["first step", "second step", "third step", "fourth step"]
_fresh_log = ["- 2026-11-10 - did a thing", "- 2026-11-14 - did another"]
_stale_log = ["- 2026-09-01 - old", "- 2026-09-02 - older"]
_r = S.active_rows("p.md", _nxt, _fresh_log, _today)
ok("T60-fresh-full-detail", len(_r) == 1 + 3 + 2 and _r[0] == "- p.md\topen 4", _r)
_r = S.active_rows("p.md", _nxt, _stale_log, _today)
ok("T61-stale-one-line-plus-first-next", len(_r) == 2 and "stale" in _r[0] and "last 2026-09-02" in _r[0] and "first step" in _r[1], _r)
_r = S.active_rows("p.md", [], [], _today)
ok("T62-no-log-no-next-is-one-line", len(_r) == 1 and "last none" in _r[0] and "open 0" in _r[0], _r)
_r = S.active_rows("p.md", _nxt, _stale_log, _today, full=True)
ok("T63-full-flag-restores-detail", len(_r) == 1 + 3 + 2, _r)
_edge = (_today - datetime.timedelta(days=S.STALE_DAYS)).isoformat()
ok("T64-boundary-day-is-fresh", len(S.active_rows("p.md", _nxt, ["- %s - x" % _edge], _today)) == 1 + 3 + 1)
_over = (_today - datetime.timedelta(days=S.STALE_DAYS + 1)).isoformat()
ok("T65-day-after-boundary-is-stale", len(S.active_rows("p.md", _nxt, ["- %s - x" % _over], _today)) == 2)
import subprocess as _sp
_code = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); import state as S; "
    "S.print_local_files = lambda: None; sys.exit(S.main(sys.argv[1:]))"
)


def _report(*args: str) -> str:
    """What state.py prints on this vault, without the notices about local files."""
    cmd = [sys.executable, "-c", _code, str(Path(S.__file__).parent), *args]
    return _sp.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False).stdout


_d, _f = _report(), _report("--full")
_nt = lambda o: "\n".join(l for l in o.splitlines() if not l.startswith("PREFLIGHT"))      # the preflight line carries a timing whose digits differ between two runs
ok("T66-cli-full-not-smaller-than-default", len(_nt(_f)) >= len(_nt(_d)) and "## active work" in _d and "## active work" in _f, (len(_nt(_d)), len(_nt(_f))))
# 2026-11-19 (Stratum): in a fresh release the notes are empty; --full must still be a superset of the default for every stream shape
for _nm, _n, _l in (("empty", [], []), ("next only", ["a step"], []), ("stale log", ["a step"], _stale_log), ("fresh log", ["a step"], _fresh_log)):
    _dflt = "\n".join(S.active_rows("p.md", _n, _l, _today))
    _full = "\n".join(S.active_rows("p.md", _n, _l, _today, full=True))
    ok(f"T66b-full-row-not-shorter-than-default ({_nm})", len(_full) >= len(_dflt), (len(_dflt), len(_full)))



# --- Fable review: a malformed date in one note must not crash the session-start script ---
def _noexc(fn):
    try:
        return fn()
    except Exception as exc:   # noqa: BLE001
        return exc


def _state_cli(notes, *args):
    """Run the real entry point on a temporary vault; returns (exit code, stdout + stderr)."""
    root = Path(tempfile.mkdtemp(prefix="state-cli-"))
    try:
        for name, body in notes.items():
            f = root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            if body is None:
                f.symlink_to(root / "gone-target.md")
            else:
                f.write_text(body, encoding="utf-8")
        env = dict(_os.environ, VAULT=str(root), STRATUM_NET_LOG=str(root / "net.log"))
        r = _sp.run([sys.executable, S.__file__, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
        return r.returncode, r.stdout + r.stderr
    finally:
        _sweep(root)


ok("T70-line-date-impossible-iso-is-none", _noexc(lambda: S.line_date("- 2026-02-30 typo")) is None, repr(_noexc(lambda: S.line_date("- 2026-02-30 typo"))))
ok("T71-line-date-skips-a-digit-run-and-finds-the-real-date", _noexc(lambda: S.line_date("ticket 1234-56-78 closed 2026-10-01")) == datetime.date(2026, 10, 1),
   repr(_noexc(lambda: S.line_date("ticket 1234-56-78 closed 2026-10-01"))))
aok("T72-line-date-impossible-arabic-day-is-none", _noexc(lambda: S.line_date(_U(r"31 \u0633\u0628\u062a\u0645\u0628\u0631 2026"))) is None,
    repr(_noexc(lambda: S.line_date(_U(r"31 \u0633\u0628\u062a\u0645\u0628\u0631 2026")))))
_ll = ["- 2026-13-01 typo", "- 2026-10-01 real"]
ok("T73-latest-survives-an-impossible-date", _noexc(lambda: S.latest(_ll)) == _ll, repr(_noexc(lambda: S.latest(_ll))))
_rc, _out = _state_cli({"n.md": "# n\n\n- [ ] later [id:: D-01] \U0001F4C5 2026-02-30\n- [ ] soon [id:: D-02] \U0001F4C5 2020-01-01\n"})
ok("T74-cli-deferral-with-impossible-date-does-not-crash", _rc == 0 and "Traceback" not in _out and "DEF\tD-02\tn.md\tdated 2020-01-01" in _out, _out[-400:])

_rc, _out = _state_cli({"n.md": "---\ndue: 2020-01-01 10:00:00\n---\n# n\n", "d.md": "---\ndue: 2020-01-02\n---\n# d\n"})
ok("T75-cli-due-with-a-time-does-not-crash-and-is-listed", _rc == 0 and "Traceback" not in _out and "due\t2020-01-01\tn.md" in _out and "due\t2020-01-02\td.md" in _out, _out[-400:])

_rc, _out = _state_cli({"d.md": "---\ndue: 2020-01-02\n---\n# d\n", "dangling.md": None})   # None: a .md symlink whose target is gone
ok("T76-cli-dangling-md-symlink-does-not-crash", _rc == 0 and "Traceback" not in _out and "due\t2020-01-02\td.md" in _out and "## deferrals" in _out, _out[-400:])

# the gate's audit is bounded by a timeout (20s when the network is down); running out of time must be reported, not raised
_real_run, _saved = S.subprocess.run, S.PROFILE


def _slow_audit(cmd, *a, **kw):
    if any(str(x).endswith("audit.py") for x in cmd):
        raise _sp.TimeoutExpired(cmd, kw.get("timeout", 0))
    return _real_run(cmd, *a, **kw)


try:
    S.subprocess.run = _slow_audit
    S.PROFILE = {**_saved, "checks": {"disabled": ["arch", "club"]}}
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        _exc = _noexc(lambda: S.run_default(1))
    _o = _buf.getvalue()
    ok("T77-audit-timeout-is-reported-and-the-rest-still-prints", _exc is None and "GATE UNKNOWN" in _o and "## active work" in _o and "## due" in _o, (repr(_exc), _o[-300:]))
finally:
    S.subprocess.run, S.PROFILE = _real_run, _saved

# T78-T81 (Code-Quality-Gate, ledger 9760): the backup-stall warning, on a temporary repository; GIT_* dropped first so
# a pre-commit run of this suite never touches the vault's own index
from _vaultlib import scrub_git_env

scrub_git_env()
_bk = Path(tempfile.mkdtemp(prefix="state-backup-"))
_T0 = 1_800_000_000


def _bgit(*args: str, when: int = 0) -> None:
    env = {**_os.environ, "GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000"} if when else None
    _sp.run(["git", "-C", str(_bk), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
             "-c", "core.hooksPath=/dev/null", *args], capture_output=True, check=True, env=env)


try:
    _bgit("init", "-q")
    (_bk / "a.md").write_text("a\n", encoding="utf-8")
    _bgit("add", "a.md")
    _bgit("commit", "-q", "-m", "first, no autosave yet", when=_T0)
    (_bk / "b.md").write_text("b\n", encoding="utf-8")
    _bgit("add", "b.md")
    ok("T78-backup-silent-without-an-autosave-commit", S.backup_stall_alert(_bk, now=_T0 + 3 * 86400) == [])
    _bgit("commit", "-q", "-m", "vault backup: 2026-12-07 (1 files)", when=_T0)
    ok("T79-backup-silent-with-an-empty-index", S.backup_stall_alert(_bk, now=_T0 + 3 * 86400) == [])
    (_bk / "c.md").write_text("c\n", encoding="utf-8")
    _bgit("add", "c.md")
    _w = S.backup_stall_alert(_bk, now=_T0 + 3 * 86400)
    ok("T80-backup-warns-when-stale-with-staged-paths", len(_w) == 1 and _w[0].startswith("WARN\tbackup-stalled\t")
       and "72h ago with 1 paths staged" in _w[0], _w)
    ok("T81-backup-silent-within-24-hours", S.backup_stall_alert(_bk, now=_T0 + 23 * 3600) == [])
finally:
    _sweep(_bk)

# T82-T86 (S11 B1a, M28): the store-backup warning speaks only when stratum-data/ exists and its last ok backup line is
# missing or older than 35 days
_sv = Path(tempfile.mkdtemp(prefix="state-store-"))
(_sv / "AI-Agent").mkdir()
_day = S.datetime.date(2026, 12, 16)
_line = "- **last_run:** store-backup · {} 10:00 · {} · 3 files\n"
_lr = _sv / "AI-Agent/last-runs.md"
_lr.write_text("# Last runs\n\n## Runs\n" + _line.format("2026-12-01", "ok"), encoding="utf-8")
ok("T82-store-alert-silent-without-a-store", S.store_backup_alert(_sv, _day) == [])
(_sv / "stratum-data").mkdir()
ok("T83-store-alert-silent-with-a-current-backup", S.store_backup_alert(_sv, _day) == [])
_w = S.store_backup_alert(_sv, S.datetime.date(2027, 1, 6))
ok(
    "T84-store-alert-warns-after-35-days",
    len(_w) == 1 and _w[0].startswith("WARN\tstore-backup\t") and "36 days ago" in _w[0],
    _w,
)
_lr.write_text("# Last runs\n\n## Runs\n" + _line.format("2026-12-15", "fail"), encoding="utf-8")
_w = S.store_backup_alert(_sv, _day)
ok("T85-store-alert-a-fail-line-is-not-a-backup", len(_w) == 1 and "no ok backup recorded" in _w[0], _w)
_sv2 = Path(tempfile.mkdtemp(prefix="state-store-"))
(_sv2 / "stratum-data").mkdir()
ok("T86-store-alert-warns-without-last-runs", len(S.store_backup_alert(_sv2, _day)) == 1)
# T87-T89 (S18 O1): stratum-state prints one WARN row when push without asking is yes and the vault has no git remote
_bv = Path(tempfile.mkdtemp(prefix="state-remote-"))
(_bv / "AI-Agent").mkdir()
(_bv / "AI-Agent/owner.md").write_text("# Owner\n\n- push without asking (yes or no): yes\n", encoding="utf-8")
try:
    _sp.run(["git", "-C", str(_bv), "init", "-q"], capture_output=True, check=True)
    _w = S.backup_remote_alert(_bv)
    ok("T87-remote-alert-warns-once-without-a-remote", len(_w) == 1 and _w[0].startswith("WARN\tbackup-remote\t")
       and "git remote add origin" in _w[0], _w)
    (_bv / "AI-Agent/owner.md").write_text("# Owner\n\n- push without asking (yes or no): no\n", encoding="utf-8")
    ok("T88-remote-alert-silent-when-push-is-no", S.backup_remote_alert(_bv) == [])
    (_bv / "AI-Agent/owner.md").write_text("# Owner\n\n- push without asking (yes or no): yes\n", encoding="utf-8")
    _sp.run(["git", "-C", str(_bv), "remote", "add", "origin", "https://example.invalid/v.git"], check=True)
    ok("T89-remote-alert-silent-with-a-remote", S.backup_remote_alert(_bv) == [])
finally:
    _sweep(_bv)


# T115-T129 (SHW-T44): commits that are in no backup give one row, and it never says «push now» toward a public remote
_nv = Path(tempfile.mkdtemp(prefix="state-unpushed-")).resolve()
_PUBLIC = "https://github.com/Saud-Zaid/stratum.git"


def _ngit(at: Path, *args: str, when: int = 0) -> None:
    dates = {"GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000"} if when else {}
    who = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")
    _sp.run(["git", "-C", str(at), *who, *args], capture_output=True, check=True, env={**_os.environ, **dates})


def _nvault(name: str, *hours: float, push: str = "yes", backup: str = "(ask)") -> Path:
    """A vault with these settings and one commit for each age in hours before _T0."""
    at = _nv / name
    (at / "AI-Agent").mkdir(parents=True)
    said = f"# Owner\n\n- push without asking (yes or no): {push}\n- backup remote (a repository, or none): {backup}\n"
    (at / "AI-Agent/owner.md").write_text(said, encoding="utf-8")
    _ngit(at, "init", "-q", "-b", "main")
    _ngit(at, "add", ".")
    _nsaves(at, *hours)
    return at


def _nsaves(at: Path, *hours: float) -> None:
    """One commit for each age in hours before _T0."""
    for age in hours:
        _ngit(at, "commit", "-q", "--allow-empty", "-m", "a save", when=int(_T0 - age * 3600))


def _nremote(at: Path, name: str = "origin", url: str = "") -> None:
    """Give the vault a remote: this address, or an empty bare folder of its own."""
    if not url:
        url = str(_nv / f"{at.name}-{name}.git")
        _sp.run(["git", "init", "-q", "--bare", url], capture_output=True, check=True)
    _ngit(at, "remote", "add", name, url)


try:
    _first = ["WARN\tnot-backed-up\tnothing of this vault is in the backup yet: tell the owner now"]
    _n = _nvault("two", 99)
    _nremote(_n)
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T130-unpushed-never-push-now-before-the-first-push", _w == _first, _w)
    _ngit(_n, "push", "-q", "origin", "main")
    _nsaves(_n, 2, 0.5)
    _w = S.not_backed_up_alert(_n, now=_T0)
    _want = "WARN\tnot-backed-up\t2 commits are not in the backup; the oldest is 2 hours old: push now"
    ok("T115-unpushed-one-row-with-count-and-age", _w == [_want], _w)
    _raw = _sp.run(["git", "-C", str(_n), "cat-file", "commit", "HEAD"], capture_output=True, check=True).stdout
    _sig = b"\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\n"
    _made = _sp.run(["git", "-C", str(_n), "hash-object", "-t", "commit", "-w", "--stdin"], capture_output=True,
                    check=True, input=_raw.replace(b"\n\n", _sig, 1)).stdout.decode().strip()
    _ngit(_n, "update-ref", "HEAD", _made)
    _ngit(_n, "config", "log.showSignature", "true")
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T131-unpushed-reads-signed-commits-that-git-is-set-to-check", _w == [_want], _w)
    _n = _nvault("asks", 99, push="no")
    _nremote(_n)
    _ngit(_n, "push", "-q", "origin", "main")
    _nsaves(_n, 5)
    _w = S.not_backed_up_alert(_n, now=_T0)
    _want = "WARN\tnot-backed-up\t1 commit is not in the backup; the oldest is 5 hours old: tell the owner now"
    ok("T116-unpushed-tells-the-owner-when-push-is-no", _w == [_want], _w)
    _n = _nvault("mixed", 99)
    _nremote(_n, url=_PUBLIC)
    _nremote(_n, "backup")
    _ngit(_n, "update-ref", "refs/remotes/origin/main", "HEAD")
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T132-unpushed-a-public-branch-is-no-first-push", _w == _first, _w)
    _ngit(_n, "push", "-q", "backup", "main")
    _nsaves(_n, 72)
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T117-unpushed-never-push-now-to-a-public-remote", len(_w) == 1 and "push now" not in _w[0]
       and _w[0].endswith("3 days old: tell the owner now"), _w)
    _ngit(_n, "update-ref", "refs/remotes/origin/main", "HEAD")
    ok("T118-unpushed-a-public-branch-is-no-backup", S.not_backed_up_alert(_n, now=_T0) == _w)
    _ngit(_n, "push", "-q", "backup", "main")
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T119-unpushed-silent-when-another-remote-has-them", _w == [], _w)
    _n = _nvault("pushurl", 99)
    _nremote(_n)
    _ngit(_n, "push", "-q", "origin", "main")
    _nsaves(_n, 3)
    _ngit(_n, "remote", "set-url", "--push", "origin", _PUBLIC)
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T120-unpushed-sees-a-public-push-address", len(_w) == 1 and _w[0].endswith("tell the owner now"), _w)
    _n = _nvault("done", 9)
    _nremote(_n)
    _ngit(_n, "push", "-q", "origin", "main:notes")
    _w = S.not_backed_up_alert(_n, now=_T0)
    ok("T121-unpushed-silent-when-pushed-under-another-name", _w == [], _w)
    _ngit(_n, "commit", "-q", "--allow-empty", "-m", "a new save", when=_T0 - 600)
    ok("T122-unpushed-silent-for-ten-minutes-old", S.not_backed_up_alert(_n, now=_T0) == [])
    _ngit(_n, "push", "-q", "origin", "main")
    ok("T123-unpushed-silent-when-all-is-pushed", S.not_backed_up_alert(_n, now=_T0 + 9 * 3600) == [])
    _n = _nvault("alone", 9)
    _w = (S.not_backed_up_alert(_n, now=_T0), len(S.backup_remote_alert(_n)))
    ok("T124-unpushed-silent-without-a-remote-where-the-other-row-speaks", _w == ([], 1), _w)
    _n = _nvault("home", 9, backup="none")
    _nremote(_n)
    ok("T125-unpushed-silent-when-the-owner-keeps-it-at-home", S.not_backed_up_alert(_n, now=_T0) == [])
    for _p in ("(ask)", "yes"):
        _n = _nvault(f"clone-{_p.strip('()')}", 9, push=_p)
        _nremote(_n, url=_PUBLIC)
        ok(f"T126-unpushed-silent-for-a-public-clone-{_p}", S.not_backed_up_alert(_n, now=_T0) == [])
    _n = _nvault("main-checkout", 0.1)
    _nremote(_n)
    _ngit(_n, "worktree", "add", "-q", "-b", "side", str(_nv / "linked"))
    _ngit(_nv / "linked", "commit", "-q", "--allow-empty", "-m", "side work", when=_T0 - 7200)
    ok("T127-unpushed-silent-in-a-linked-worktree", S.not_backed_up_alert(_nv / "linked", now=_T0) == [])
    ok("T128-unpushed-silent-without-git", S.not_backed_up_alert(_nv, now=_T0) == [])
    _n = _nvault("empty")
    _nremote(_n)
    ok("T129-unpushed-silent-before-the-first-commit", S.not_backed_up_alert(_n, now=_T0) == [])
finally:
    rmtree_force(_nv)

# T90-T91 (SPT-T01): active_streams and stale_state name the rule run_default had inline
_old = []
for _p in S.hubs():
    _text = S.read(_p)
    if (S.frontmatter(_text) or {}).get("status") != "active":
        continue
    _old.append((
        _p,
        [S.OPEN.match(x).group(1) for x in S.section_lines(_text, S.NEXT) if S.OPEN.match(x)],
        S.latest(S.section_lines(_text, S.LOG)),
    ))
ok("T90-active-streams-equal-the-old-inline-loop", list(S.active_streams()) == _old, len(_old))
_day = S.datetime.date(2026, 12, 22)
ok(
    "T91-stale-state-boundary",
    S.stale_state(["- 2026-12-01 - x"], _day) == (S.datetime.date(2026, 12, 1), False)      # 21 days
    and S.stale_state(["- 2026-11-30 - x"], _day) == (S.datetime.date(2026, 11, 30), True)  # 22 days
    and S.stale_state(["- no date"], _day) == (None, True)
    and S.stale_state([], _day) == (None, True),
)

# T92-T96 (SHW-T01): one folder-check row for the names and projects that entered past the commit check
import os
import folder_check as FC
_genv = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _fgit(root: Path, *a: str, when: int = 0) -> None:
    """git in the scratch vault, past every hook; `when` sets the commit's time."""
    extra = {"GIT_COMMITTER_DATE": f"{when} +0000", "GIT_AUTHOR_DATE": f"{when} +0000"} if when else {}
    who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.hooksPath=/dev/null")
    _sp.run(["git", "-C", str(root), *who, *a], capture_output=True, check=True, env=_genv | extra)


def _fcommit(root: Path, when: int, *paths: str) -> None:
    """One commit that adds the paths at a given time."""
    for p in paths:
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text("x\n", encoding="utf-8")
    _fgit(root, "add", "-A")
    _fgit(root, "commit", "-q", "-m", "c", when=when)


_fv = Path(tempfile.mkdtemp(prefix="state-folder-"))
_fnow, _fday = 1_800_000_000, 86400
_fw = [_U(r"\u0645\u0644\u0627\u062d\u0638\u0629") + str(i) for i in range(6)]
try:
    _fgit(_fv, "init", "-q")
    (_fv / "AI-Agent/scripts").mkdir(parents=True)
    (_fv / FC.SCRIPT).write_text(f"# {FC.MARKER}\n", encoding="utf-8")
    _fcommit(_fv, _fnow - 30 * _fday, "03-Resources/keep.md")
    ok("T92-folder-alert-silent-with-no-finding", S.folder_check_alert(_fv, _fnow) == [])
    _fcommit(_fv, _fnow - 20 * _fday, f"03-Resources/{_fw[5]}.md")
    _w = S.folder_check_alert(_fv, _fnow)
    ok("T93-folder-alert-counts-an-old-finding-without-its-path", len(_w) == 1 and "1 older than 7 days" in _w[0]
       and _w[0].startswith("WARN\tfolder-check\t1 ") and _fw[5] not in _w[0], _w)
    _fcommit(_fv, _fnow - 3 * _fday, "01-Projects/By-Hand/plan.md")
    for _i in range(4):
        _fcommit(_fv, _fnow - 2 * _fday + _i, f"03-Resources/{_fw[_i]}.md")
    _w = S.folder_check_alert(_fv, _fnow)
    ok("T94-folder-alert-one-row-the-project-first-then-the-newest", len(_w) == 1
       and _w[0].startswith("WARN\tfolder-check\t6 ") and "folder_check.py --report" in _w[0]
       and f": 01-Projects/By-Hand, 03-Resources/{_fw[3]}.md, 03-Resources/{_fw[2]}.md; 1 older" in _w[0], _w)
    (_fv / "AI-Agent/owner.md").write_text("# Owner\n\n- folder_check: off\n", encoding="utf-8")
    ok("T95-folder-alert-silent-when-the-switch-is-off", S.folder_check_alert(_fv, _fnow) == [])
finally:
    _sweep(_fv)
_fv = Path(tempfile.mkdtemp(prefix="state-folder-"))
ok("T96-folder-alert-silent-where-git-fails", S.folder_check_alert(_fv, _fnow) == [])
_sweep(_fv)

# T97-T101 are in state_local-tests.py (SHW-T121): a save of privacy_local.py runs them without this suite.
import contextlib
import io

# T102-T114 (SHW-T36): the notes in a new root folder are told once, with what a sort of them starts with
_uv = Path(tempfile.mkdtemp(prefix="state-outside-")).resolve() / "vault"
_ar = _U(r"\u0648\u0635\u0641\u0627\u062a")
_unow, _uday = 1_800_000_000, 86400


def _put(path: str, text: str = "x\n") -> None:
    """One file of the scratch vault, with its folders."""
    (_uv / path).parent.mkdir(parents=True, exist_ok=True)
    (_uv / path).write_text(text, encoding="utf-8")


def _told(now: int = _unow) -> str:
    """The row for the scratch vault, or nothing; two rows are a fault."""
    rows = S.outside_notes(_uv, now)
    return rows[0] if len(rows) == 1 else "".join(map(repr, rows))


try:
    _put("my-notes/a.md")
    _put("release_manifest.json", '{"files": {"docs/jev.md": {}, "README.md": {}}}')
    ok("T102-outside-silent-without-git", _told() == "", _told())
    _fgit(_uv, "init", "-q")
    (_uv / "release_manifest.json").rename(_uv / "kept.json")
    _w = _told()
    (_uv / "kept.json").rename(_uv / "release_manifest.json")
    ok("T114-outside-silent-without-a-release-manifest", _w == "", _w)
    ok("T103-outside-one-note-before-the-first-commit",
       _told().startswith("NOTE\tmy-notes/\t1 note, not saved yet. A sort")
       and "a commit of this folder. Then each note moves to 00-Inbox, 01-Projects," in _told()
       and "not to new folders in here. " in _told() and "vault-writer/SKILL.md, section 8." in _told()
       and "\n" not in _told(), _told())
    rmtree_force(_uv / "my-notes")
    for _f in ("00-Inbox/a.md", "05-Zettelkasten/a.md", "06-MOCs/a.md", "Private/a.md", "Templates/a.md", "docs/jev.md",
               ".hidden/a.md", "root.md", "code/README.md", "code/a.py", "Excalidraw/d.excalidraw.md",
               "repo/.stratum-project", "repo/a.md"):
        _put(_f)
    try:
        (_uv / "linked").symlink_to(_uv / "00-Inbox", target_is_directory=True)
    except OSError:
        print("SKIP the linked folder of T104: this system makes no link")
    ok("T104-outside-silent-for-the-vault's-own-and-what-holds-no-note", _told() == "", _told())
    _put("my-notes/a.md")
    _put("my-notes/old/b.md")
    _fgit(_uv, "add", "-A")
    _fgit(_uv, "commit", "-q", "-m", "c", when=_unow)
    ok("T105-outside-saved-notes-are-not-called-unsaved",
       _told().startswith("NOTE\tmy-notes/\t2 notes. A sort"), _told())
    ok("T106-outside-fourteen-days-then-silent",
       _told(_unow + 14 * _uday - 1) != "" and _told(_unow + 14 * _uday) == "",
       (_told(_unow + 14 * _uday - 1), _told(_unow + 14 * _uday)))
    _put("my-notes/c.md")
    ok("T107-outside-an-old-folder-stays-silent-with-a-new-note", _told(_unow + 20 * _uday) == ""
       and "3 notes, not saved yet" in _told(), (_told(_unow + 20 * _uday), _told()))
    _put("AI-Agent/owner.md", "# Owner\n\n- team mode: yes\n")
    _w = _told()
    (_uv / "my-notes/c.md").unlink()
    ok("T108-outside-in-a-team-only-this-member's-unsaved-notes",
       "\t1 note, not saved yet" in _w and _told() == "", (_w, _told()))
    (_uv / "AI-Agent/owner.md").unlink()
    _put(f"{_ar}/b.md")
    ok("T109-outside-one-line-for-two-and-an-arabic-name", f"\tmy-notes/, {_ar}/\t3 notes, not saved yet. " in _told()
       and "a commit of these folders. " in _told() and "new folders in them. " in _told(), _told())
    _put("n1/c.md")
    _put("n2\nGATE CLEAR/c.md") if os.name != "nt" else _put("n2/c.md")
    ok("T110-outside-three-names-and-no-raw-line-break", "\n" not in _told() and "\tmy-notes/, n1/, n2" in _told()
       and "/ and 1 more\t5 notes, " in _told() and _ar not in _told(), _told())
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        (_uv / "n1").chmod(0)
        try:
            _w = _told()
        finally:
            (_uv / "n1").chmod(0o755)
        ok("T111-outside-a-folder-that-cannot-be-read-is-left-out", "n1/" not in _w and "\t4 notes, " in _w, _w)
    _own = S.outside_notes
    try:
        with contextlib.redirect_stdout(io.StringIO()) as _said:
            for S.outside_notes in (lambda: [], lambda: ["ROW"]):
                S.print_outside_notes()
    finally:
        S.outside_notes = _own
    ok("T112-outside-a-heading-of-its-own-only-with-a-row",
       _said.getvalue() == "## notes outside the vault's folders\nROW\n\n", _said.getvalue())
    _fgit(_uv.parent, "init", "-q")
    rmtree_force(_uv / ".git")
    ok("T113-outside-unsaved-also-in-a-vault-below-another-repository", ", not saved yet. " in _told(), _told())
finally:
    _sweep(_uv.parent)

# T115-T129 (SHW-T67): what git ignores is never saved, so it is not named; every other new folder still is
_uv = Path(tempfile.mkdtemp(prefix="state-ignored-")).resolve() / "vault"
_ulater = _unow + 400 * _uday


def _named(folder: str, notes: str) -> bool:
    """True when the row names this one folder with this number of notes, today and 400 days ahead."""
    return all(_told(at).startswith(f"NOTE\t{folder}/\t{notes}") for at in (_unow, _ulater))


try:
    _put("release_manifest.json", '{"files": {"docs/jev.md": {}}}')
    _put(".gitignore", "/secret/\nvenv/\nnode_modules/\n/mixed/off/\n/mixed/b.md\n")
    _fgit(_uv, "init", "-q")
    for _f in ("secret/a.md", "venv/lib/a.md", "node_modules/x/a.md"):
        _put(_f)
        ok(f"T115-ignored-folder-is-not-named-{_f.split('/')[0]}", _told() == _told(_ulater) == "", _told())
    _put("own/health.md", "---\nprivacy: local\n---\nx\n")
    _w = _told()
    _put(".git/info/exclude", "/own/health.md\n")
    ok("T116-ignored-a-local-note-that-the-hook-took-out", "\town/\t1 note, " in _w and _told() == _told(_ulater) == "",
       (_w, _told()))
    _put("my-notes/a.md")
    ok("T117-ignored-an-unsaved-folder-is-still-named", _named("my-notes", "1 note, not saved yet. "), _told())
    _w = _sp.run([sys.executable, S.__file__], capture_output=True, text=True, encoding="utf-8", errors="replace",
                 env=_genv | {"VAULT": str(_uv), "STRATUM_NET_LOG": str(_uv.parent / "net.log")},
                 timeout=120, check=False)
    ok("T118-outside-the-whole-script-prints-the-row", _w.returncode == 0
       and "## notes outside the vault's folders\nNOTE\tmy-notes/\t1 note, not saved yet. " in _w.stdout,
       (_w.stdout + _w.stderr)[-600:])
    rmtree_force(_uv / "my-notes")
    for _f in ("mixed/a.md", "mixed/b.md", "mixed/off/c.md"):
        _put(_f)
    _w = _named("mixed", "1 note, not saved yet. ")
    _fgit(_uv, "add", "-f", "mixed/b.md")
    ok("T119-ignored-notes-are-not-counted-but-a-saved-one-is", _w and _named("mixed", "2 notes, "), _told())
    _fgit(_uv, "rm", "-q", "--cached", "mixed/b.md")
    rmtree_force(_uv / "mixed")
    _put(f"{_ar}/{_ar}.md")
    ok("T120-ignored-an-arabic-folder-is-still-named", _named(_ar, "1 note, not saved yet. "), _told())
    rmtree_force(_uv / _ar)
    for _f in ("Old Vault/a.md", "Old Vault/sub/b.md"):
        _put(_f)
    _fgit(_uv / "Old Vault", "init", "-q")
    _w = _named("Old Vault", "2 notes")
    _fgit(_uv / "Old Vault", "add", "-A")
    _fgit(_uv / "Old Vault", "commit", "-q", "-m", "c", when=_unow)
    ok("T121-ignored-an-old-vault-with-its-own-git-is-still-named", _w and _named("Old Vault", "2 notes"), _told())
    _fgit(_uv, "add", "-A")
    _fgit(_uv, "commit", "-q", "-m", "c", when=_unow)
    ok("T122-ignored-the-same-after-the-vault's-own-save", "\tOld Vault/\t2 notes" in _told(), _told())
    _put(".gitignore", "/secret/\nvenv/\nnode_modules/\n/Old Vault/\n")
    _fgit(_uv, "rm", "-q", "--cached", "Old Vault")
    ok("T123-ignored-an-old-vault-that-the-owner-ignores", _told() == "", _told())
    _put("Letters/a.md")
    _fgit(_uv, "add", "-A")
    _fgit(_uv, "commit", "-q", "-m", "c", when=_unow)
    _fgit(_uv, "config", "core.ignorecase", "true")
    (_uv / "Letters").rename(_uv / "l")
    (_uv / "l").rename(_uv / "letters")
    ok("T124-ignored-a-folder-renamed-in-case-only-is-still-named", "\tletters/\t1 note. " in _told(), _told())
    (_uv / "letters/a.md").rename(_uv / "letters/n")
    (_uv / "letters/n").rename(_uv / "letters/A.md")
    ok("T125-ignored-so-is-a-note-renamed-in-case-only", "\tletters/\t1 note. " in _told(), _told())
    rmtree_force(_uv / "letters")
    ok("T126-ignored-the-two-forms-of-a-letter-are-one",
       S._as_git_says(_U(r"e\u0301/\u0627\u0654.md")) == S._as_git_says(_U(r"\u00c9/\u0623.md")), "")
    _put("my-notes/Old Vault/a.md")
    _put("my-notes/Old Vault/sub/b.md")
    _fgit(_uv / "my-notes/Old Vault", "init", "-q")
    _w = _named("my-notes", "2 notes")
    _fgit(_uv / "my-notes/Old Vault", "add", "-A")
    _fgit(_uv / "my-notes/Old Vault", "commit", "-q", "-m", "c", when=_unow)
    _fgit(_uv, "add", "-A")
    _fgit(_uv, "commit", "-q", "-m", "c", when=_unow)
    ok("T128-ignored-an-old-vault-with-its-own-git-deeper-in-a-new-folder", _w and "\tmy-notes/\t2 notes" in _told(),
       (_w, _told()))
    if os.name != "nt":   # Windows takes no star in a name
        _put("ab/a.md")
        _fgit(_uv, "add", "-A")
        _fgit(_uv, "commit", "-q", "-m", "c", when=_unow)
        _put("a*/a.md")
        ok("T129-outside-a-star-in-a-name-is-not-a-pattern", "\ta*/\t1 note, not saved yet. " in _told(_ulater),
           _told(_ulater))
        rmtree_force(_uv / "a*")
    if sys.platform == "linux":   # the only system here that takes a name in an old code page
        _w = os.fsdecode(b"\xe6\xd5\xdd")
        (_uv / _w).mkdir()
        (_uv / _w / f"{_w}.md").write_text("x\n", encoding="utf-8")
        ok("T127-ignored-a-name-in-an-old-code-page-is-still-named",
           "\t1 note, not saved yet. " in _told(_ulater), ascii(_told(_ulater)))
finally:
    _sweep(_uv.parent)


# --- two programs at once, and a log that another program holds (SHW-T108)
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402

SCHEMA = Path(S.__file__).resolve().parents[1] / "schema"
_ledger_tests = (SCHEMA / "ledger-tests.py").read_text(encoding="utf-8")
SLOW = _ledger_tests.split('TWO_STEPS = """')[1].split('"""')[0]      # Windows' two steps of an append, made slow
WRITER = """
import json
sys.path.insert(0, sys.argv[2])
os.environ.update(STRATUM_NET_LOG=sys.argv[3], STRATUM_SKIP_NET="1")
import state as S
S.print = lambda *_: None
import file_lock
count, said = int(sys.argv[5]), []
print("ready", flush=True)
sys.stdin.readline()
t0 = time.monotonic()
for i in range(count):
    said.append(S._net_preflight())
print(json.dumps([time.monotonic() - t0, said]))
"""


def writers(log: Path, tags: str, count: int) -> list[tuple]:
    """One program for each tag, all started together, each writing `count` lines: exit code, seconds and answers."""
    pipes = {
        "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
        "text": True, "encoding": "utf-8", "errors": "replace",
    }
    args = [sys.executable, "-c", SLOW + WRITER, str(SCHEMA), str(Path(S.__file__).resolve().parent), str(log)]
    env2 = {k: v for k, v in os.environ.items() if k != "GATE_LOG"}
    ps = [subprocess.Popen([*args, t, str(count)], env=env2, **pipes) for t in tags]
    for q in ps:
        q.stdout.readline()
    for q in ps:
        q.stdin.write("go\n")
        q.stdin.flush()
    out = [q.communicate(timeout=300) for q in ps]
    return [(q.returncode, *(json.loads(o) if o.strip() else (0, e[-300:]))) for q, (o, e) in zip(ps, out, strict=True)]

sys.path.append(str(SCHEMA))
from file_lock import exclusive  # noqa: E402

_two = Path(_tf.mkdtemp())
try:
    got = writers(_two / "two.log", "pq", 40)
    _lines = (_two / "two.log").read_text(encoding="utf-8").splitlines()
    _whole = [x for x in _lines if x.count("\t") == 4]
    ok("T128-two-programs-leave-80-whole-lines", len(_lines) == len(_whole) == 80, (len(_lines), len(_whole), got))
    free = writers(_two / "free.log", "p", 5)[0]
    held = _two / "held.log"
    held.write_bytes(b"")
    fd = os.open(held, os.O_RDWR)
    try:
        with exclusive(fd, held):
            kept = writers(held, "p", 5)[0]
    finally:
        os.close(fd)
    _goes_on = kept[0] == 0 and kept[2] == free[2] == ["skipped"] * 5
    ok("T129-a-held-log-is-given-up-and-state-goes-on", _goes_on and held.read_bytes() == b"", kept)
    ok("T130-five-lines-wait-for-one-limit", kept[1] < free[1] + 4, (kept[1], free[1]))
    print(f"held {kept[1]:.2f} s, free {free[1]:.2f} s")
finally:
    _sweep(_two)



# SSR-T02 P10: the due list reads the vault and not a worktree's copy
_rc, _out = _state_cli({"d.md": "---\ndue: 2020-01-02\n---\n# d\n",
                        ".claude/worktrees/w1/w.md": "---\ndue: 2020-01-03\n---\n# w\n"})
ok("P10-due-of-the-vault-note-and-none-of-the-worktree",
   _rc == 0 and "due\t2020-01-02\td.md" in _out and "2020-01-03" not in _out, _out[-400:])

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"STATE-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
