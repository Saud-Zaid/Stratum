#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""update_check.py - the session-start update check: at most once a day, ask the owner before updating.

Usage:
  .venv/bin/python AI-Agent/scripts/update_check.py
      the check: prints one UPDATE block when a newer release is published and not refused, else nothing
  .venv/bin/python AI-Agent/scripts/update_check.py --refuse VERSION
      the owner said no: VERSION is not offered again
  .venv/bin/python AI-Agent/scripts/update_check.py --update VERSION [--dry-run]
      the owner said yes: reads the release's SHA256SUMS, then runs this vault's upgrade_core.py on its full.zip
(Windows: .venv\\Scripts\\python.exe AI-Agent\\scripts\\update_check.py ...)

Silent (exit 0, no output) when the vault has no VERSION (it was not installed from a release), AI-Agent/owner.md says
"update check ...: no" (the only off switch), the last check is under 24 hours old (unless --force), the network
fails, or the newest published version is not newer than VERSION or was refused. Only the newest version is ever
offered. It reads only https://github.com/Saud-Zaid/Stratum (the releases feed; on --update the release's SHA256SUMS)
and sends no cookie and nothing about the vault or its owner. From the feed it takes version strings only; nothing
else of it is printed. State: AI-Agent/scratch/update-check.json (ignored by git, this machine only).
Exit: 0; 1 --update failed (no release files yet, network, or upgrade_core's own exit code); 2 a usage error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from owner_settings import owner_word

REPO = "https://github.com/Saud-Zaid/Stratum"
FEED = REPO + "/releases.atom"
DOWNLOAD = REPO + "/releases/download"
STATE = "AI-Agent/scratch/update-check.json"
DAY = dt.timedelta(hours=24)
TIMEOUT = 5
MAX_BYTES = 1_000_000
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([a-z]+)\.(\d+))?")
# an entry id «tag:github.com,2008:Repository/<n>/v<version>», followed by «</id>» in the raw XML, or straight by the
# entry's date in the text a page reader gives
TAG = re.compile(r"Repository/\d+/v(\d+\.\d+\.\d+(?:-[a-z]+\.\d+?)?)(?=</id>|\d{4}-\d\d-\d\dT)")
FULL_SUM = re.compile(r"(?m)^([0-9a-f]{64}) [ *]full\.zip\s*$")


def vkey(v: str) -> tuple | None:
    """1.0.0-beta.8 -> (1, 0, 0, 0, 'beta', 8): a final release sorts after its pre-releases; None for a non-version."""
    m = VERSION.fullmatch(v)
    if not m:
        return None
    a, b, c, pre, n = m.groups()
    return (int(a), int(b), int(c), 0 if pre else 1, pre or "", int(n or 0))


def installed(root: Path) -> str:
    """The vault's VERSION; '' when it has none (not installed from a release) or it is not a version."""
    try:
        v = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return v if vkey(v) else ""


def switched_off(root: Path) -> bool:
    """The off switch (D5): «update check ...: no» in the owner's settings; no environment variable turns it off."""
    return owner_word(root, "update check") == "no"


def first_questions_open(root: Path) -> bool:
    """True while the owner has not answered the two questions of the first session: no news of an update then."""
    return any(owner_word(root, key) == "(ask)" for key in ("name", "reply language"))


def load_state(root: Path) -> dict:
    """The check's state (the last check, the refused versions); {} when it is missing or broken."""
    try:
        st = json.loads((root / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def save_state(root: Path, st: dict) -> None:
    """Best effort: a state that cannot be written costs one repeated check, never the session."""
    p = root / STATE
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass


def recent(st: dict, now: dt.datetime) -> bool:
    """True when the last check is under 24 hours old."""
    try:
        return now - dt.datetime.fromisoformat(str(st.get("checked_at", ""))) < DAY
    except (TypeError, ValueError):
        return False


def get(url: str) -> tuple[int, bytes]:
    """(HTTP status, body); status 0 when the network fails. No cookie, no query, nothing about the vault."""
    req = urllib.request.Request(url, headers={"User-Agent": "stratum-update-check"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (a fixed https URL of the release repo)
            return r.status, r.read(MAX_BYTES)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (OSError, ValueError):
        return 0, b""


def read_feed(feed_file: str) -> str | None:
    """The releases feed as text (from --feed-file when given); None when it cannot be read."""
    if feed_file:
        try:
            return Path(feed_file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    status, body = get(FEED)
    return body.decode("utf-8", "replace") if status == 200 else None


def newest_offer(text: str, have: str, refused: list) -> str:
    """The newest published version when it is newer than `have` and not refused (D6), else ''."""
    seen = [v for v in set(TAG.findall(text)) if vkey(v)]
    if not seen or not vkey(have):
        return ""
    top = max(seen, key=vkey)
    return top if vkey(top) > vkey(have) and top not in refused else ""


def command(windows: bool) -> str:
    """This script in the vault's own Python (the one setup made), as the owner's agent runs it."""
    if windows:
        return r".venv\Scripts\python.exe AI-Agent\scripts\update_check.py"
    return ".venv/bin/python AI-Agent/scripts/update_check.py"


def offer_lines(v: str, have: str, windows: bool) -> list[str]:
    """The UPDATE block: the offer, the guide section to read before yes, and the yes and no commands."""
    cmd = command(windows)
    return [
        f"UPDATE Stratum {v} is published (this vault: {have}). Ask the owner whether to update now; "
        "update only after a yes.",
        "  before yes: GETTING-STARTED.md section 8 (close Obsidian, pause sync, a clean `git status`)",
        f"  yes: {cmd} --update {v} --dry-run, show the owner the plan, then {cmd} --update {v}",
        f"  no: {cmd} --refuse {v}",
    ]


def check(a: argparse.Namespace, root: Path, now: dt.datetime) -> int:
    """The daily check: silent unless a newer release waits for the owner's answer."""
    have = installed(root)
    if not have or switched_off(root) or first_questions_open(root):
        return 0
    st = load_state(root)
    if not a.force and recent(st, now):
        return 0
    text = read_feed(a.feed_file)
    if text is None:
        return 0
    st["checked_at"] = now.isoformat(timespec="seconds")
    save_state(root, st)
    v = newest_offer(text, have, st.get("refused", []))
    if v:
        print("\n".join(offer_lines(v, have, os.name == "nt")))
    return 0


def refuse(root: Path, v: str) -> int:
    """The no path: VERSION joins the refused list, so the check stays silent until a newer one is out."""
    if not vkey(v):
        print("update_check: --refuse takes a version such as 1.0.0-beta.8", file=sys.stderr)
        return 2
    st = load_state(root)
    kept = {x for x in st.get("refused", []) if isinstance(x, str) and vkey(x)}
    st["refused"] = sorted(kept | {v}, key=vkey)
    save_state(root, st)
    print(f"UPDATE {v} refused: not offered again")
    return 0


def release_sum(base: str, v: str) -> tuple[str, str]:
    """(the SHA-256 of v's full.zip from its SHA256SUMS, '') or ('', why not)."""
    status, body = get(f"{base}/v{v}/SHA256SUMS")
    if status == 404:
        return "", f"no release files yet for {v} (its SHA256SUMS is not published)"
    if status != 200:
        return "", f"could not read the SHA256SUMS of {v} (network or HTTP {status})"
    m = FULL_SUM.search(body.decode("utf-8", "replace"))
    return (m.group(1), "") if m else ("", f"the SHA256SUMS of {v} names no full.zip")


def update(a: argparse.Namespace, root: Path) -> int:
    """The yes path (D7): upgrade_core refuses an https source without its SHA-256, so read it first."""
    v = a.update
    if not vkey(v):
        print("update_check: --update takes a version such as 1.0.0-beta.8", file=sys.stderr)
        return 2
    base = a.download_base.rstrip("/")
    sha, why = release_sum(base, v)
    if not sha:
        print(f"UPDATE {v}: {why}; nothing changed")
        return 1
    engine = str(root / "AI-Agent" / "scripts" / "upgrade_core.py")
    cmd = [sys.executable, engine, "--from", f"{base}/v{v}/full.zip", "--sha256", sha]
    cmd.append("--dry-run" if a.dry_run else "--yes")  # the owner's yes was asked for before this run
    return subprocess.run(cmd, cwd=root, env=dict(os.environ, VAULT=str(root)), check=False).returncode


def parse(argv: list[str] | None) -> argparse.Namespace:
    """The command line; --refuse and --update exclude each other."""
    ap = argparse.ArgumentParser(
        prog="update_check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--vault", default=os.environ.get("VAULT") or str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--force", action="store_true", help="check even when the last check is under 24 hours old")
    ap.add_argument("--feed-file", default="", help="read the releases feed from this file (tests)")
    ap.add_argument("--now", default="", help="the time as ISO 8601 (tests)")
    one = ap.add_mutually_exclusive_group()
    one.add_argument("--refuse", metavar="VERSION", help="the owner said no to VERSION")
    one.add_argument("--update", metavar="VERSION", help="the owner said yes: update to VERSION")
    ap.add_argument("--dry-run", action="store_true", help="with --update: show the plan, change nothing")
    ap.add_argument("--download-base", default=DOWNLOAD, help="where the release files are (tests)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the check, the no path or the yes path."""
    a = parse(argv)
    root = Path(a.vault)
    if a.refuse is not None:
        return refuse(root, a.refuse)
    if a.update is not None:
        return update(a, root)
    try:
        now = dt.datetime.fromisoformat(a.now) if a.now else dt.datetime.now(dt.timezone.utc)
    except ValueError:
        print("update_check: --now takes an ISO 8601 time", file=sys.stderr)
        return 2
    return check(a, root, now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc))


if __name__ == "__main__":
    sys.exit(main())
