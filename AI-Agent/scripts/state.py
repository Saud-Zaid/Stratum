# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Derived session state (T25 / 2026-09-28): what is true NOW, computed from the vault, never stored.
Run it first in every session instead of trusting any written "current state".
Usage: state [--days N]   (default 7)"""
import datetime
import json
import importlib.util
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from _vaultlib import force_utf8_stdio, locale_value, standard_parser, VAULT, Pause, load_profile, frontmatter, iter_md, normalize_ar, parse, pause_window, read, rel as vrel, sections
from _vaultlib import is_project_dir, run_git

DAYS = 7
TODAY = datetime.date.today()
try:
    PROFILE = load_profile()
except ValueError:      # a broken profile is reported by `audit --check schema`; state still prints with the defaults
    PROFILE = load_profile(VAULT / "__no_profile__")
NEXT = tuple(PROFILE["headings"]["next_steps"]) or tuple(locale_value("NEXT_HEADINGS", ("Next Steps",)))   # open next steps, as `- [ ]` lines
LOG = tuple(PROFILE["headings"]["progress_log"]) or tuple(locale_value("LOG_HEADINGS", ("Progress Log", "Changelog")))   # dated progress lines, any order: latest() sorts by date
PENDING_REVIEW = ".vault-release/pending-review.json"   # written by the upgrade tool; state only reads it (U-46)


def check_on(name: str) -> bool:
    """False when the release profile switched the check off (arch, club, ...)."""
    return name not in PROFILE["checks"]["disabled"]
OPEN = re.compile(r"^\s*- \[ \]\s*(.+)$")
DEF_LINE = re.compile(r"^\s*- \[ \].*\[id::\s*(D-\d+)\]")
TAG_COUNT = re.compile(r'\[state::\s*"([\w/-]+) count >= (\d+)"\]')
MONTHS = dict(locale_value("MONTHS", {}))          # Arabic month names; empty in a release
def normalize_digits(s: str) -> str:
    """Every non-ASCII decimal digit (Arabic-Indic, Extended Arabic-Indic, Devanagari, ...) becomes its ASCII digit, in any locale."""
    return "".join(str(unicodedata.decimal(c)) if (not c.isascii() and c.isdecimal()) else c for c in s)


def _probe(host: str, port: int, af: int) -> bool:
    """N6: probe-based liveness (raw TCP connect, no DNS, no route assumption)."""
    s = socket.socket(af)
    try:
        s.settimeout(2.0)
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _net_preflight() -> str:
    """N1 mechanical net-preflight before the gate's audit.py call (ledger 304, A_adopt_mechanical).
    Probes are hard-bounded at 2s each; route presence alone is NOT IPv6 liveness (N6).
    Returns net state: up / v6-only / down. Logs one line to AI-Agent/state/net-preflight.log, or to $STRATUM_NET_LOG when set (N4)."""
    t0 = time.time()
    if os.environ.get("STRATUM_SKIP_NET") == "1":   # offline or CI: no probes at all; the state stays visible as `skipped`, never silent
        v4 = v6 = False
        state = "skipped"
    else:
        v4 = any(_probe(h, 443, socket.AF_INET) for h in ("1.1.1.1", "8.8.8.8"))
        v6 = v4 or any(_probe(h, 443, socket.AF_INET6) for h in ("2606:4700:4700::1111", "2001:4860:4860::8888"))   # IPv4 up: IPv6 is not needed
        state = "up" if v4 else ("v6-only" if v6 else "down")
    secs = round(time.time() - t0, 2)
    try:
        logp = Path(os.environ["STRATUM_NET_LOG"]) if os.environ.get("STRATUM_NET_LOG") else Path(__file__).resolve().parent.parent / "state" / "net-preflight.log"   # run_tests points it at a temp file
        sys.path.append(str(Path(__file__).resolve().parents[1] / "schema"))
        from file_lock import write_run_line

        now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        write_run_line(logp, f"{now}\tv4={v4}\tv6={v6}\t{state}\t{secs}s\n")
    except (ImportError, OSError):
        pass  # logging must never break the state script (a-4 blast-radius rule)
    print(f"PREFLIGHT\tv4={v4}\tv6={v6}\tstate={state}\t{secs}s")
    return state


def line_date(line: str):
    """ISO date (2026-09-28) or, where the Arabic locale is present, an Arabic-month date found in a line, else None."""
    s = normalize_digits(line)
    for m in re.finditer(r"(\d{4})-(\d{2})-(\d{2})", s):
        try:
            return datetime.date(*map(int, m.groups()))
        except ValueError:      # `2026-02-30` or a digit run such as 1234-56-78: not a date, and never a crash at session start
            continue
    m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{4})", s)
    if m and m.group(2) in MONTHS:
        try:
            return datetime.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
        except ValueError:
            return None
    return None


def latest(lines: list[str], n: int = 2) -> list[str]:
    """Newest progress lines by date, whatever the order in the note. A dated `### ` heading dates the lines under it."""
    current, dated = None, []
    for i, l in enumerate(lines):
        if l.lstrip().startswith("#"):
            current = line_date(l) or current
        elif l.lstrip().startswith("- "):
            dated.append((line_date(l) or current or datetime.date.min, i, l.strip()))
    return [l for _, _, l in sorted(dated)[-n:]]


STALE_DAYS = 21   # AD13 B2: a work stream with no log line for this long prints one line, not five (state.py is the mandatory session-start command)


def stale_state(log: list[str], today: datetime.date) -> tuple[datetime.date | None, bool]:
    """The newest dated line of `log` or None, and whether a stream with this log is stale on `today`."""
    last = max((line_date(ln) for ln in log if line_date(ln)), default=None)
    return last, not (last is not None and (today - last).days <= STALE_DAYS)


def active_rows(name: str, nxt: list[str], log: list[str], today: datetime.date, full: bool = False) -> list[str]:
    """Rows for one active work stream. Fresh streams print up to 3 next steps and the 2 latest log lines; a stream whose
    newest log line is older than STALE_DAYS (or has none) prints its open count, first next step and last date only."""
    last, stale = stale_state(log, today)
    head = f"- {name}\topen {len(nxt)}"
    if full or not stale:
        if full:      # --full is a superset of the default: the same last-date and stale marker (a fresh release has empty notes)
            head += f"\tlast {last or 'none'}" + (" (stale)" if stale else "")
        return [head] + [f"    next\t{t[:110]}" for t in nxt[:3]] + [f"    log\t{l[2:][:110]}" for l in log]
    hidden = len(nxt) > 1 or bool(log)      # the hint only when --full would show more
    row = head + f"\tlast {last or 'none'} (stale" + (", --full)" if hidden else ")")
    return [row] + ([f"    next\t{nxt[0][:110]}"] if nxt else [])


def git(*args) -> str:
    try:
        return subprocess.run(["git", "-C", str(VAULT), "-c", "core.quotepath=off", *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout
    except Exception:
        return ""


def section_lines(text: str, titles: tuple) -> list[str]:
    lines = text.splitlines()
    out = []
    for level, title, start, count in sections(text):
        if any(title.strip().startswith(t) for t in titles):
            out += lines[start: start - 1 + count]          # skip the heading line itself
    return [l for l in out if l.strip()]


def hubs(vault: Path = VAULT) -> list[Path]:
    """Project notes, folder notes, and Area notes: the places where a work stream's state lives."""
    found = []
    for p in sorted((vault / "01-Projects").glob("*.md")):
        if p.name != "README.md":
            found.append(p)
    homes = list(PROFILE["paths"]["system_homes"])
    if not homes and check_on("arch"):
        try:
            import arch_contract as C   # production systems keep their folder note in their home (AD02 D06)
            homes = list(C.SYSTEM_HOMES)
        except ImportError:
            homes = []
    for top in dict.fromkeys([vault / "01-Projects"] + [vault / h for h in homes]):
        subs = [x for x in top.iterdir() if x.is_dir() and not is_project_dir(x)] if top.is_dir() else []
        for d in sorted(subs):   # S16: a marked project folder is its own repository, not a vault system
            note = d / f"{d.name}.md"
            if note.is_file():
                found.append(note)
    for p in sorted((vault / "02-Areas").glob("*.md")):
        if p.is_file() and (frontmatter(read(p)) or {}).get("type") == "area":
            found.append(p)
    return found


def active_streams(vault: Path = VAULT) -> Iterator[tuple[Path, list[str], list[str]]]:
    """(path, open next steps, latest log lines) of every hub whose status is `active`; a dangling link is skipped."""
    for p in hubs(vault):
        if not p.is_file():
            continue
        text = read(p)
        if (frontmatter(text) or {}).get("status") != "active":
            continue
        nxt = [OPEN.match(ln).group(1) for ln in section_lines(text, NEXT) if OPEN.match(ln)]
        yield p, nxt, latest(section_lines(text, LOG))


def rel(p: Path) -> str:
    return str(p.relative_to(VAULT))


def club_module():
    """The mother vault's club section (club_state.py), or None in a tree that does not ship it (a release)."""
    try:
        import club_state
    except ImportError:
        return None
    return club_state


def delta_state(vault: Path = VAULT) -> str:
    """Stateless delta-only dashboard (<50 tokens, <0.15s, AD13 M01):
    Uncommitted files from git status, commits in last 48h, active projects with open tasks,
    and masked integrity findings count.
    """
    now = datetime.datetime.now().astimezone()

    # 1. Uncommitted files (git status -s)
    raw_status = git("status", "--short", "--", ".", ":(exclude).obsidian").splitlines()
    dirty = [l[3:].strip() for l in raw_status if l.strip()]
    if not dirty:
        d_str = "0"
    elif len(dirty) == 1:
        d_name = Path(dirty[0].strip('"\x27')).name[:20]
        d_str = d_name
    else:
        d_name = Path(dirty[0].strip('"\x27')).name[:15]
        d_str = f"{len(dirty)} ({d_name}, ...)"

    # 2. Commits of last 48 hours (git log --since="48 hours")
    raw_log = [l.strip() for l in git("log", "--since=48 hours", "--oneline").splitlines() if l.strip()]
    if not raw_log:
        c_str = "none"
    elif len(raw_log) == 1:
        c_str = raw_log[0][:35]
    else:
        first = raw_log[0][:22]
        c_str = f"{first}... (+{len(raw_log)-1} in 48h)"

    # 3. Active projects with open tasks only (ignore idle ones)
    OPEN_RE = re.compile(r"^\s*- \[ \]")
    active_pairs = []
    for p in sorted((vault / "01-Projects").glob("*.md")):
        if p.name == "README.md":
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        if "status: active" not in txt:
            continue
        m = re.search(r"^##\s+(?:%s).*?\n(.*?)(?=\n##|\Z)" % "|".join(re.escape(t) for t in NEXT), txt, re.S | re.M)
        if m:
            count = sum(1 for l in m.group(1).splitlines() if OPEN_RE.match(l))
            if count > 0:
                stem = p.stem.replace("01-Projects/", "")
                active_pairs.append((stem, count))

    if not active_pairs:
        a_str = "none"
    else:
        items = [f"{name[:8]}({c})" for name, c in active_pairs[:3]]
        more = len(active_pairs) - 3
        a_str = ", ".join(items) + (f" (+{more})" if more > 0 else "")

    # 4. Integrity masking (delta integrity)
    dirty_md = [vault / d.strip('"\x27') for d in dirty if d.strip('"\x27').endswith(".md")]
    out_finds = []
    try:
        import archops
        import yaml
        for p in dirty_md:
            if not p.is_file():
                continue
            rel_p = p.relative_to(vault).as_posix()
            if rel_p.startswith(archops.SKIP_TOP):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if text.startswith("---\n"):
                end = text.find("\n---", 4)
                try:
                    if end < 0:
                        raise yaml.YAMLError("frontmatter never closes")
                    yaml.safe_load(text[4:end])
                except yaml.YAMLError as e:
                    out_finds.append(f"{rel_p}: fm error")
            for n, ln in archops.C.readable_lines(text):
                m = archops.SHAPE_LIKE.match(ln)
                if m and not getattr(archops.C, archops.PARSERS[m.group(1)])(ln):
                    out_finds.append(f"{rel_p}:{n}: shape error")

        ops, steps = archops.operations(vault)
        for oid, o in sorted(ops.items()):
            if o["status"] == "open" and (now - archops.when(o["at"])).total_seconds() / 3600 > archops.OPEN_OP_HOURS:
                out_finds.append(f"{oid}: open")
        newest = {}
        for (oid, n), s in steps.items():
            newest[s["path"]] = max(newest.get(s["path"], ""), oid)
        for (oid, n), s in sorted(steps.items()):
            if s["after"] in ("pending",) or newest.get(s["path"]) != oid or ops.get(oid, {}).get("status") != "applied":
                continue
            if s["path"] in archops.MACHINE_LOGS:
                continue
            if archops.fingerprint(vault / s["path"]) != s["after"]:
                out_finds.append(f"{oid}: changed")
        used = set()
        for kind in ("AD", "RL", "TR", "R", "P", "LS"):
            used |= archops.existing(vault, kind, None)
        for r in archops.reservations(vault):
            e = r["id"].split(":")[-1]
            if e not in used and (now - archops.when(r["at"])).days > archops.RESERVATION_DAYS and not archops.C.in_system_home(r["file"]):
                out_finds.append(f"{r['id']}: unused")
    except Exception:
        pass

    if not out_finds:
        i_str = "integrity: ok (run archops check for details)"
    else:
        i_str = f"integrity: {len(out_finds)} findings (run archops check for details)"

    return f"dirty: {d_str}\ncommits: {c_str}\nactive: {a_str}\n{i_str}"


def run_delta_only():
    print(delta_state())


def upgrade_alerts(vault: Path = VAULT) -> list[str]:
    """Read-only (U-46): rows for `.vault-release/pending-review.json`, nothing when the file is absent.
    Format: {"pending": [{"id": str, "severity": "HIGH"|"WARN", "summary": str}]}."""
    f = vault / PENDING_REVIEW
    if not f.is_file():
        return []
    try:
        items = json.loads(f.read_text(encoding="utf-8")).get("pending", [])
        rows = [f"{str(i.get('severity', 'WARN')).upper()}\t{i.get('id', '?')}\t{str(i.get('summary', ''))[:110]}" for i in items]
    except (ValueError, AttributeError, TypeError) as e:
        return [f"WARN\tpending-review unreadable\t{type(e).__name__}"]
    return rows


VENV_STAMP = ".venv/.stratum-lock-sha256"   # setup writes sha256(uv.lock) here (U-49)


def venv_lock_alert(vault: Path = VAULT) -> list[str]:
    """One WARN row when the vault's own .venv is older than uv.lock. Silent without a .venv, a uv.lock or a stamp
    (a VAULT_PYLIB or /opt/pylib setup has none); the check is a single hash of one file, no network."""
    stamp, lock = vault / VENV_STAMP, vault / "uv.lock"
    if not (stamp.is_file() and lock.is_file()):
        return []
    import hashlib
    try:
        want = hashlib.sha256(lock.read_bytes()).hexdigest()
        have = stamp.read_text(encoding="utf-8").strip()
    except OSError:
        return []
    return [] if want == have else ["WARN\tvenv-stale\t.venv is older than uv.lock: run setup to refresh it"]


LEDGER_CACHES = ("AI-Agent/state/decision-ledger.sqlite3", "AI-Agent/state/operations.sqlite3")


def ledger_cutover_alert(vault: Path = VAULT) -> list[str]:
    """S19a (T-1): the first open moves a SQLite ledger from before T-1 to AI-Agent/state/ledger/legacy.jsonl; while
    git still tracks the SQLite files (now local caches), one WARN row names the step that takes them out of git."""
    sys.path.insert(0, str(vault / "AI-Agent" / "schema"))
    try:
        import decision_ledger

        decision_ledger.ensure_built(vault / LEDGER_CACHES[0])
    except (ImportError, ValueError, RuntimeError, OSError) as e:
        return [f"WARN\tledger\tthe decision ledger cannot be built: {type(e).__name__}: {e}"]
    tracked = run_git(vault, "ls-files", "--", *LEDGER_CACHES).stdout.split()
    if not tracked:
        return []
    return ["WARN\tledger\tgit still tracks the SQLite caches: run `AI-Agent/vault-python "
            "AI-Agent/scripts/ledger_migrate.py --untrack`, then commit"]


BACKUP_SUBJECT = "vault backup:"   # the subject the Obsidian Git autosave gives its commits
BACKUP_STALL_HOURS = 24


def backup_stall_alert(vault: Path = VAULT, now: float | None = None) -> list[str]:
    """One WARN row when the last autosave commit is older than BACKUP_STALL_HOURS while the index holds staged paths.

    That pattern means the pre-commit hook keeps refusing the autosave (2026-11-25 to 2026-12-07 it did, unseen, for
    12 days). Silent in a vault with no autosave commit or with an empty index.
    """
    log = run_git(vault, "log", "-n", "20", "--format=%ct%x09%s", f"--grep=^{BACKUP_SUBJECT}", check=False).stdout
    times = [int(t) for t, _, s in (row.partition("\t") for row in log.splitlines()) if s.startswith(BACKUP_SUBJECT)]
    staged = run_git(vault, "diff", "--cached", "--name-only", check=False).stdout.splitlines()
    if not times or not staged:
        return []
    hours = ((time.time() if now is None else now) - times[0]) / 3600
    if hours <= BACKUP_STALL_HOURS:
        return []
    return [f"WARN\tbackup-stalled\tlast '{BACKUP_SUBJECT}' commit {hours:.0f}h ago with {len(staged)} paths staged: "
            "the pre-commit hook is refusing the autosave; commit by hand to see why"]


STORE_DIR = "stratum-data"   # the data store datastore.py fills (S11 M28); git and Obsidian ignore it
STORE_BACKUP_JOB = "store-backup"
STORE_BACKUP_DAYS = 35
STORE_BACKUP_OK = re.compile(r"^\s*[-*]\s*\*\*last_run:\*\*\s*store-backup\s*·\s*(\d{4}-\d{2}-\d{2})\b[^·]*·\s*ok\b")
STORE_BACKUP_ANY = re.compile(r"^\s*[-*]\s*\*\*last_run:\*\*\s*store-backup\b.*$", re.M)   # blanked for the arch list


def store_backup_alert(vault: Path = VAULT, today: datetime.date | None = None) -> list[str]:
    """One WARN row when stratum-data/ exists and its newest ok store-backup line in AI-Agent/last-runs.md is missing
    or older than STORE_BACKUP_DAYS. The store is outside the git backup, so its tar is the only copy. Silent in a vault
    with no store (every vault that never ran `datastore.py apply`) and silent with a current backup."""
    if not (vault / STORE_DIR).is_dir():
        return []
    try:
        text = (vault / "AI-Agent/last-runs.md").read_text(encoding="utf-8")
    except OSError:
        text = ""
    days = [line_date(m.group(1)) for m in map(STORE_BACKUP_OK.match, text.splitlines()) if m]
    days = [d for d in days if d]
    age = ((today or TODAY) - max(days)).days if days else None
    if age is not None and age <= STORE_BACKUP_DAYS:
        return []
    when = "no ok backup recorded" if age is None else f"last ok backup {age} days ago"
    return [f"WARN\t{STORE_BACKUP_JOB}\t{STORE_DIR}/ is outside the git backup and {when}: "
            "run `datastore.py backup <folder outside the vault>`"]


def backup_remote_alert(vault: Path = VAULT) -> list[str]:
    """One WARN row when owner.md says push without asking: yes and the vault has no git remote (S18 O1); the same
    warning as `project_repo.py doctor`. It blocks nothing."""
    import project_repo
    warning = project_repo.backup_warning(vault)
    return [f"WARN\tbackup-remote\t{warning}"] if warning else []


NOT_BACKED_UP_HOURS = 1


def _pushes_alone(vault: Path) -> bool:
    """The owner lets an agent push without asking, and a plain push of this branch goes to no public repository."""
    import vault_doctor
    from owner_settings import owner_word
    remote = vault_doctor.push_remote(vault, vault_doctor.branch_of(vault))
    goes_to = [remote, *vault_doctor.push_addresses(vault, remote)]
    public = vault_doctor.remote_is_public(vault, remote) or any(map(vault_doctor.is_public, goes_to))
    return owner_word(vault, "push without asking") == "yes" and not public


def not_backed_up_alert(vault: Path = VAULT, now: float | None = None) -> list[str]:
    """SHW-T44: one WARN row when commits of this branch are on no branch of a remote that could be the backup, and the
    oldest of them is over an hour old, as git knows it without a fetch. A public remote is no backup. Before the first
    push it never says «push now»: the owner is asked first whether the repository is private (RL-0036), and there is no
    count, because a cloned vault holds the release's own commits too. Silent without such a remote (`backup-remote` and
    the doctor speak there), when the owner chose no backup remote, and in a linked worktree, whose branch is merged in
    the main checkout."""
    import vault_doctor
    from owner_settings import owner_word
    ask = ("rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
    folders = vault_doctor.out(vault, *ask).split("\n")
    if len(folders) != 2 or folders[0] != folders[1] or owner_word(vault, "backup remote") == "none":
        return []
    backups = [name for name in vault_doctor.remotes(vault) if not vault_doctor.remote_is_public(vault, name)]
    if not backups:
        return []
    known = [f"--remotes={name}" for name in backups]
    # rev-list, not log: with log.showSignature set, log writes the state of each signature between the times
    lines = vault_doctor.out(vault, "rev-list", "--timestamp", "HEAD", "--not", *known).splitlines()
    times = [int(line.split()[0]) for line in lines]
    hours = ((time.time() if now is None else now) - min(times)) / 3600 if times else 0
    if hours <= NOT_BACKED_UP_HOURS:
        return []
    if not vault_doctor.out(vault, "for-each-ref", "--count=1", *(f"refs/remotes/{name}" for name in backups)):
        return ["WARN\tnot-backed-up\tnothing of this vault is in the backup yet: tell the owner now"]
    many = "1 commit is" if len(times) == 1 else f"{len(times)} commits are"
    age = f"{hours:.0f} hour{'' if round(hours) == 1 else 's'}" if hours < 48 else f"{hours / 24:.0f} days"
    act = "push now" if _pushes_alone(vault) else "tell the owner now"
    return [f"WARN\tnot-backed-up\t{many} not in the backup; the oldest is {age} old: {act}"]


FOLDER_CHECK_DAYS = 7   # a path that entered longer ago is counted, not shown


def folder_check_alert(vault: Path = VAULT, now: float | None = None) -> list[str]:
    """SHW-T01: one WARN row when names or projects the commit check refuses are in the history all the same (an
    Obsidian backup, a commit no hook saw). Shows up to three paths of the last FOLDER_CHECK_DAYS days, a project first
    and then the newest; the older ones are one count. Silent when folder_check is off or git fails."""
    import folder_check
    try:
        found = [] if folder_check.setting(vault) == "off" else folder_check.report(vault)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if not found:
        return []
    since = (time.time() if now is None else now) - FOLDER_CHECK_DAYS * 86400
    recent = sorted((p for p in found if p.when >= since), key=lambda p: (p.finding.rule != "NEWP", -p.when))
    paths = list(dict.fromkeys(p.finding.path for p in recent))
    total = len({p.finding.path for p in found})
    parts = [", ".join(folder_check.shown(p) for p in paths[:3])] if paths else []
    if total > len(paths):
        parts.append(f"{total - len(paths)} older than {FOLDER_CHECK_DAYS} days")
    return [f"WARN\tfolder-check\t{total} name(s) or project(s) entered past the commit check: {'; '.join(parts)}. See "
            "`AI-Agent/vault-python AI-Agent/scripts/folder_check.py --report` and tell the owner"]


def team_watch_lines(vault: Path = VAULT, script: Path | None = None, timeout: int = 60) -> list[str]:
    """The lead's check of the new commits on main (S19c, T-4): team_watch.py's report under its own heading. Empty for
    anyone but the team lead. A crash, a timeout or an unexpected exit prints one warning; the start routine goes on."""
    from owner_settings import github_user, team_lead, team_mode_on
    try:
        lead = team_lead(vault)
        if not (team_mode_on(vault) and lead and github_user(vault) == lead):
            return []
    except OSError:
        return []
    tool = script or Path(__file__).with_name("team_watch.py")
    head = "## team watch (the lead's check of main; the agent shows findings and asks before --issue)"
    try:
        r = subprocess.run([sys.executable, str(tool), "--vault", str(vault)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, check=False,
                           env=dict(os.environ, VAULT=str(vault)))
    except (subprocess.SubprocessError, OSError) as exc:
        return [head, f"WARN\tteam_watch did not finish ({type(exc).__name__}); run team_watch.py by hand"]
    if r.returncode not in (0, 2):
        last = (r.stderr.strip().splitlines() or ["no message"])[-1][:200]
        return [head, f"WARN\tteam_watch failed (exit {r.returncode}): {last}"]
    return [head, *r.stdout.splitlines()]


def print_team_watch() -> None:
    """Print the lead's team_watch report and a blank line; print nothing for anyone else."""
    lines = team_watch_lines()
    print("".join(f"{x}\n" for x in lines) + ("\n" if lines else ""), end="")


def old_hooks_alert(vault: Path = VAULT) -> list[str]:
    """One line when a hook of this vault does not surely keep a note marked `privacy: local` on this machine: a member
    who edited a hook keeps the old file at an update (SHW-T51)."""
    import privacy_local
    if not (vault / ".git").exists():
        return []
    try:
        old = privacy_local.old_hooks(vault)
    except (privacy_local.Refused, OSError):
        return []
    if not old:
        return []
    names = ", ".join(f".githooks/{name}" for name in old)
    return [f"WARN\told hooks\ta note marked privacy: local can go up to GitHub, because {names} may not look "
            f"for such notes. Before the owner marks a note, run {privacy_local.DOCTOR} and do what it says about "
            "the hooks"]


OWN_FOLDERS = {"00-Inbox", "01-Projects", "02-Areas", "03-Resources", "04-Archive", "05-Zettelkasten", "06-MOCs",
               "AI-Agent", "Attachments", "Private", "Templates"}   # the vault's; the rest comes from the manifest
NEW_FOLDER_DAYS = 14   # a folder the owner keeps for good is named no longer than this after its first commit


def _git_said(vault: Path, *args: str) -> str:
    """What git prints for one question about paths; an OSError when it does not answer."""
    r = run_git(vault, *args)
    if r.returncode:
        raise OSError(r.stderr)
    return r.stdout


def _as_git_says(name: str) -> str:
    """A path as it compares between the disk and git's answer: a name in an old code page reads with the same
    replacement signs, and neither the two forms of a letter nor its case make a difference."""
    return unicodedata.normalize("NFC", os.fsencode(name).decode("utf-8", "replace")).casefold()


def _not_ignored(vault: Path, folder: str, notes: set[str]) -> set[str]:
    """`notes` without those that git ignores: no commit ever saves them (SHW-T67). A folder with a git of its own, at
    any depth, is one entry in git's answer, `Old Vault/`, or `Old Vault` once it is saved; so a note stays when the
    answer holds it or a folder above it, since the owner did not ask git to leave it out. `icase` finds a folder that
    git still knows by its name in other letters."""
    said = _git_said(vault, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                     f":(icase,literal){folder}")
    known = {_as_git_says(x).rstrip("/") for x in said.split("\0")}
    return {n for n in notes if any(_as_git_says(str(p)) in known for p in (n, *PurePosixPath(n).parents))}


def _new_folder_notes(vault: Path, folder: str, old: int) -> tuple[set[str], set[str]]:
    """The notes of a root folder and those of them that git has not saved; none when a commit of the folder is older
    than `old`. A README, an Excalidraw drawing and what git ignores are not counted."""
    from _vaultlib import is_readme, walk_vault
    try:
        notes = {(Path(at) / n).relative_to(vault).as_posix()
                 for at, _, names in walk_vault(vault, folder) for n in names
                 if n.endswith(".md") and not n.endswith(".excalidraw.md") and not is_readme(n)}
    except OSError:   # a folder that cannot be read is left out, never a failed start
        return set(), set()
    path = f":(literal){folder}"
    if not notes or _git_said(vault, "log", "--all", "-1", f"--before=@{old}", "--format=%h", "--", path).strip():
        return set(), set()
    notes = _not_ignored(vault, folder, notes)
    above = len(_git_said(vault, "rev-parse", "--show-prefix").strip())   # git's paths start at its repository's root
    status = _git_said(vault, "status", "--porcelain", "-z", "-uall", "--", path)
    new = {_as_git_says(x[3 + above:]) for x in status.split("\0")}
    return notes, {n for n in notes if _as_git_says(n) in new}


def _outside_row(found: dict[str, int], unsaved: int) -> str:
    """The NOTE row for the folders in `found`, each with its number of notes: the first three names and a count."""
    from folder_check import shown
    names = ", ".join(f"{shown(f)}/" for f in list(found)[:3])
    more = f" and {len(found) - 3} more" if len(found) > 3 else ""
    total, one = sum(found.values()), len(found) == 1
    return (f"NOTE\t{names}{more}\t{total} note{'' if total == 1 else 's'}{', not saved yet' if unsaved else ''}. "
            f"A sort that the owner asks for starts with a commit of {'this folder' if one else 'these folders'}. "
            "Then each note moves to 00-Inbox, 01-Projects, 02-Areas, 03-Resources or 04-Archive, "
            f"not to new folders in {'here' if one else 'them'}. "
            "The steps: AI-Agent/skills/vault-writer/SKILL.md, section 8.")


def outside_notes(vault: Path = VAULT, now: float | None = None) -> list[str]:
    """SHW-T36: one NOTE row for the notes in a new root folder that is not the vault's own. It states how a sort that
    the owner asks for goes (the save first, then the vault's folders), because an agent that only moves files does not
    open the writer skill. New means: no commit of the folder is older than NEW_FOLDER_DAYS. In a team vault only this
    member's unsaved notes count. Silent without a release manifest, which names the folders the release brought,
    and where git does not answer."""
    from owner_settings import team_mode_on
    from release_files import listed_paths
    found: dict[str, int] = {}
    unsaved = 0
    try:
        shipped = listed_paths(vault)
        if shipped is None:
            return []
        own = OWN_FOLDERS | {p.split("/", 1)[0] for p in shipped if "/" in p}
        team = team_mode_on(vault)
        old = int((time.time() if now is None else now) - NEW_FOLDER_DAYS * 86400)
        for d in sorted(vault.iterdir()):
            if d.name.startswith(".") or d.is_symlink() or not d.is_dir():
                continue
            if unicodedata.normalize("NFC", d.name) in own:
                continue
            notes, new = _new_folder_notes(vault, d.name, old)
            if n := len(new if team else notes):
                found[d.name] = n
                unsaved += len(new)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return [_outside_row(found, unsaved)] if found else []


def print_outside_notes() -> None:
    """Print the notes outside the vault's folders under a heading of their own; print nothing when there are none."""
    print("".join(f"{x}\n" for x in outside_notes() for x in ("## notes outside the vault's folders", x, "")), end="")


def print_local_files() -> None:
    """Print what happened to the notes marked `privacy: local` since the last start, each line once (SHW-T05). A vault
    with no such line, or with no git, prints nothing."""
    import privacy_local
    lines = privacy_local.session_lines(VAULT) if (VAULT / ".git").exists() else []
    if lines:
        print("\n".join(["## local files", *lines, ""]))


def run_default(days: int = 7, full: bool = False):
    alerts = upgrade_alerts() + venv_lock_alert() + ledger_cutover_alert() + backup_stall_alert()
    alerts += store_backup_alert() + backup_remote_alert() + not_backed_up_alert()
    alerts += folder_check_alert() + old_hooks_alert()
    if alerts:
        print("## upgrade alerts")
        for row in alerts:
            print(row)
        print()
    print_team_watch()
    print_local_files()
    print_outside_notes()
    # 1. Git: what changed, and when
    print(f"## git (last {days} days)")
    head = git("log", "-1", "--format=%h %ci %s").strip()
    print(f"head\t{head or 'unavailable'}")
    changed = [l for l in git("log", f"--since={days}.days", "--name-only", "--format=").splitlines() if l.endswith(".md")]
    counts = {}
    for f in changed:
        counts[f] = counts.get(f, 0) + 1
    for f, n in sorted(counts.items(), key=lambda x: -x[1])[:15]:
        print(f"changed\t{n}\t{f}")
    dirty = [l[3:] for l in git("status", "--short", "--", ".", ":(exclude).obsidian").splitlines()]
    print(f"uncommitted\t{len(dirty)}\t{', '.join(dirty[:6])}")
    import project_repo   # S16 P7/P8: a project repository at risk of loss, body links out of projects
    print("".join(f"{line}\n" for line in project_repo.state_lines(VAULT)), end="")

    # 2. Gate: will the next commit pass?
    # N1 net-preflight (ledger 304, A_adopt_mechanical): probe-based liveness BEFORE audit.py,
    # because audit.py stalls on network-dependent checks; dead network => hang, not fail.
    net_state = _net_preflight()
    aud_timeout = 120 if net_state in ("up", "skipped") else 20  # N6: down/v6-only => bound the audit tightly
    print(f"PREFLIGHT\taud_timeout={aud_timeout}s")
    try:
        aud = subprocess.run([sys.executable, str(Path(__file__).with_name("audit.py")), "--ratchet"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(VAULT), timeout=aud_timeout)
        for l in (aud.stdout + aud.stderr).splitlines():
            if l.startswith(("GATE", "BLOCK")):
                print(l)
    except subprocess.TimeoutExpired:   # the bound exists so a dead network cannot hang the session start; hitting it must not kill it either
        print(f"GATE UNKNOWN\taudit did not finish in {aud_timeout}s: run `audit.py --ratchet` before committing")

    # 3. Active work streams: next steps + latest progress, from the notes themselves
    print("\n## active work (status: active)")
    for p, nxt, log in active_streams():
        for row in active_rows(rel(p), nxt, log, datetime.date.today(), full):
            print(row)

    # 3b. The Stratum-Harness reference capture queue (stratum_reference.py update writes it; open items are "- [ ]")
    queue = VAULT / "01-Projects/Stratum-Harness/reference/ref-pending.md"
    if queue.is_file():
        print(f"reference\t{sum(1 for ln in read(queue).splitlines() if ln.startswith('- [ ]'))} items waiting for the reference\t{rel(queue)}")

    # 4. Due dates within a week
    print("\n## due (<= 7 days)")
    for p in sorted(iter_md(include_readme=True)):   # S16: no system folder, no marked project folder
        if ".obsidian" in p.parts or "fixtures" in p.parts or vrel(p).startswith("export/") or not p.is_file():   # not a file: a dangling symlink (read() raised)
            continue
        due = (frontmatter(read(p)) or {}).get("due")
        if isinstance(due, datetime.datetime):
            due = due.date()   # `due: 2026-11-20 10:00:00` is a datetime; subtracting a date from it raised TypeError (audit.py had the same fix)
        if isinstance(due, datetime.date) and (due - TODAY).days <= 7:
            print(f"due\t{due}\t{rel(p)}")

    # 4b. Deferrals due for attention (package Y): dated within a week, snoozed twice, or a computable state met
    print("\n## deferrals (package Y)")
    notes = [p for p in iter_md(include_readme=True) if "fixtures" not in p.parts and not vrel(p).startswith("export/")]
    tag_n = {}
    for p in notes:
        tags = (frontmatter(read(p)) or {}).get("tags") or []
        for t in (tags if isinstance(tags, list) else [tags]):
            tag_n[str(t)] = tag_n.get(str(t), 0) + 1
    for p in sorted(notes):
        if rel(p).startswith("04-Archive/"):
            continue
        for ln in read(p).splitlines():
            m = DEF_LINE.match(ln)
            if not m:
                continue
            why = []
            d = re.search(r"\U0001F4C5\s*(\d{4}-\d{2}-\d{2})", ln)
            if d and line_date(d.group(1)) and (line_date(d.group(1)) - TODAY).days <= 7:   # line_date: None for an impossible date
                why.append(f"dated {d.group(1)}")
            s = re.search(r"\[snoozed::\s*(\d+)\]", ln)
            if s and int(s.group(1)) >= 2:
                why.append("needs decision (snoozed x2)")
            c = TAG_COUNT.search(ln)
            if c and tag_n.get(c.group(1), 0) >= int(c.group(2)):
                why.append(f"condition met ({c.group(1)} = {tag_n[c.group(1)]})")
            if why:
                print(f"DEF\t{m.group(1)}\t{rel(p)}\t{' · '.join(why)}")

    # 4c. Error registry (D02, D11): a fixed error whose regression check fails is a warning (regress.py)
    if importlib.util.find_spec("regress"):   # the registry belongs to the mother vault; a release has none
        print("\n## regressions (error registry)")
        try:
            import regress
            rows = regress.results()
            for r in regress.failing_fixed(rows):
                print(f"WARN\t{r[0]}\tfixed error regressed ({r[1]})\t{r[3]}\t{r[4]}")
            print(f"checked\t{len(rows)}\tfixed_failing {len(regress.failing_fixed(rows))}")
        except Exception as e:  # state must still print the rest
            print(f"unavailable\t{type(e).__name__}: {e}")

    # 4d. Architecture (D03, D10, D14, P5; spec §3.22, §3.23): catalog, anchors, due cycles, last runs
    if check_on("arch"):
        print("\n## architecture")
        try:
            import archcatalog
            import archroute
            ents = archcatalog.collect(VAULT)
            cur = VAULT / archcatalog.CATALOG
            want = archcatalog.render(ents, archcatalog._created(VAULT))
            cstate = "missing" if not cur.is_file() else ("ok" if cur.read_text(encoding="utf-8") == want else "stale")
            print(f"catalog\t{cstate}\tentities={len(ents)}" + ("" if cstate == "ok" else "\trun `archcatalog check`; the next gate4: commit rewrites it"))
            for f in archcatalog.findings(ents):
                print(f"WARN\t{f}")
            for p in sorted((VAULT / "01-Projects").glob("AD*-canvas.md")):
                ad = p.name.split("-", 1)[0]
                st, why = archroute.canvas_check(VAULT, ad)
                if st == "upgrade":
                    print(f"WARN\t{ad} canvas must become a folder: {'; '.join(why)} (a move: commit first, RL-0004)")
        except Exception as e:  # state must still print the rest
            print(f"catalog unavailable\t{type(e).__name__}: {e}")
        try:
            import arch_hook
            for ad, status, _sha, _changed, miss in arch_hook.verify(VAULT, []):
                if status in ("tampered", "missing"):
                    print(f"HIGH\t{ad}\tapproved snapshot {status} (D03)")
                elif miss != "-":
                    print(f"HIGH\t{ad}\tapproved elements changed with no new D: {miss} (blocks the next Gate 4, D03)")
        except Exception as e:
            print(f"anchors unavailable\t{type(e).__name__}: {e}")
        try:
            import archdue
            for row in archdue.due(VAULT, TODAY):
                print("\t".join(str(x) for x in row))
        except Exception as e:
            print(f"due unavailable\t{type(e).__name__}: {e}")
        try:
            import archprep   # T-16: the due files the daily preparation wrote (D10, W17)
            for ad, s in sorted(archprep.read_due(VAULT).items()):
                frozen = s.get("frozen")
                print(("WARN\t" if frozen else "") + f"duefile\t{ad}\t{s.get('status')}\tsince {s.get('first_due')}"
                      f"\t{s.get('triggers')}" + (f"\tfrozen {frozen}" if frozen else "")
                      + f"\t{archprep.DUE_DIR}/{ad}{archprep.SUFFIX}")
        except Exception as e:
            print(f"duefile unavailable\t{type(e).__name__}: {e}")
        try:
            import arch_contract as C
            STALE_DAYS = {"daily-prep": 2, "restore-test": 35, "opens": 2}   # P5: daily task, monthly restore test (D10, D12); opens timer (AD02 D12)
            runs = {}
            lr = VAULT / "AI-Agent/last-runs.md"
            if lr.is_file():
                for _n, ln in C.readable_lines(STORE_BACKUP_ANY.sub("", read(lr))):   # store_backup_alert speaks for it
                    r = C.last_run(ln)
                    if r and (r["job"] not in runs or r["day"] >= runs[r["job"]]["day"]):
                        runs[r["job"]] = r
            if not runs:
                print("lastrun\tnone recorded yet (P5)")
            for job in ("restore-test", "daily-prep", "opens"):   # expected from T-16b, T-16 and AD02 D12 (P5)
                if job not in runs:
                    print(f"WARN\tlastrun\t{job}\tnever run (P5): see AI-Agent/last-runs.md")
            for job, r in sorted(runs.items()):
                age = (TODAY - datetime.date.fromisoformat(r["day"])).days
                limit = STALE_DAYS.get(job, 8)
                flag = "WARN\t" if r["status"] == "fail" or age > limit else ""
                print(f"{flag}lastrun\t{job}\t{r['day']}\t{r['status']}\t{age} days (stale after {limit})")
        except Exception as e:
            print(f"lastrun unavailable\t{type(e).__name__}: {e}")
        try:
            import archmap   # AD02 D08: the architecture index against what is really there; warn only
            if (VAULT / archmap.INDEX).is_file():
                mfinds = [f for f in archmap.check(VAULT) if f[0] == "warn"]
                for _sev, rule, where, detail in mfinds:
                    print(f"WARN\tmap\t{rule}\t{where}\t{detail}")
                print(f"map\t{'ok' if not mfinds else str(len(mfinds)) + ' finds'}")
            else:
                print(f"map\tnone\tno index yet ({archmap.INDEX})")
        except Exception as e:
            print(f"map unavailable\t{type(e).__name__}: {e}")
        try:
            import archops   # D12, spec §3.24: integrity at session start and other agents' live signals
            now = datetime.datetime.now().astimezone()
            finds = archops.check(VAULT, now)
            # Mask detailed integrity warnings to one summary line (AD13 M01)
            print(f"integrity: {'ok' if not finds else str(len(finds)) + ' findings'} (run archops check for details)")
            for ad, agent, at, age in archops.signals(VAULT, now):
                print(f"signal\t{ad}\t{agent} since {at} ({age}h): read the state note again before writing")
        except Exception as e:
            print(f"integrity unavailable\t{type(e).__name__}: {e}")

    # 4e. ExampleClub club (AD03 D10, M11): guest permission, F10 and the pause, warn only
    CS = club_module() if check_on("club") else None
    if CS:
        print("\n## club")
        try:
            pw = []
            for l in CS.club_lines(CS.club_docs(), TODAY, pause_window(warnings=pw), pw):
                print(l)
        except Exception as e:  # state must still print the rest
            print(f"club unavailable\t{type(e).__name__}: {e}")

    # 5. Staleness guard: any written state is suspect by definition
    h = VAULT / "AI-Agent/handoff.md"
    m = re.search(r"as of (\d{1,2} \w{3} \d{4})", read(h)) if h.is_file() else None
    if m:
        print(f"\nSTALE\thandoff.md still carries a written state ('as of {m.group(1)}'); trust this output instead")


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    if argv is None:
        argv = sys.argv[1:]
    ap = standard_parser(__doc__, "state")
    ap.add_argument("--club-selftest", action="store_true", help="run the club window self-test and exit")
    ap.add_argument("--delta-only", action="store_true", help="print only what changed since the last state")
    ap.add_argument("--full", action="store_true", help="print every active work stream in full (default: streams idle over %d days are one line)" % STALE_DAYS)
    ap.add_argument("--days", type=int, default=DAYS, help="git history window in days (default %d)" % DAYS)
    ns = ap.parse_args(argv)
    if ns.club_selftest:
        CS = club_module()
        if CS is None:
            print("club self-test: the club section is not part of this release")
            return 0
        return CS.club_selftest()
    if ns.delta_only:
        run_delta_only()
        return 0
    run_default(ns.days, ns.full)
    return 0


if __name__ == "__main__":
    sys.exit(main())
