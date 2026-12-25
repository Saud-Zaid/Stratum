# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for the temp-folder cleanup of the two heavy suites (S19c step 0).

ledger_migrate-tests copies a 91 MB ledger and vault_mv-tests copies the whole vault (up to 525 MB, some read-only).
Each suite runs with its own empty TMPDIR; afterwards that folder must be empty.
Usage: tmp_cleanup-tests"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _vaultlib import rmtree_force

T: list[tuple[str, bool, object]] = []


def ok(name: str, cond: object, got: object = "") -> None:
    T.append((name, bool(cond), got))


def leftovers(suite: str) -> tuple[int, list[str], str]:
    tmp = Path(tempfile.mkdtemp(prefix="tmpclean-"))
    try:
        env = dict(os.environ, TMPDIR=str(tmp), PYTHONUTF8="1")
        r = subprocess.run(
            [sys.executable, str(HERE / suite)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )
        return r.returncode, sorted(p.name for p in tmp.iterdir()), r.stdout
    finally:
        rmtree_force(tmp)


# read-only folders and files are removed
d = Path(tempfile.mkdtemp(prefix="tmpclean-ro-"))
(d / "a" / "b").mkdir(parents=True)
(d / "a" / "b" / "f.txt").write_text("x", encoding="utf-8")
(d / "a" / "b" / "f.txt").chmod(stat.S_IRUSR)
(d / "a" / "b").chmod(stat.S_IRUSR | stat.S_IXUSR)
(d / "a").chmod(stat.S_IRUSR | stat.S_IXUSR)
rmtree_force(d)
ok("C1-read-only-tree-removed", not d.exists(), d)
rmtree_force(d)  # a folder that is already gone is fine
ok("C2-missing-folder-is-fine", True)

for suite in ("ledger_migrate-tests.py", "vault_mv-tests.py"):
    rc, left, out = leftovers(suite)
    ok(f"C3-{suite}-ran-and-leaves-nothing", rc == 0 and bool(out.strip()) and left == [], (rc, left))

bad = [t for t in T if not t[1]]
for n, c, g in T:
    print(("PASS" if c else "FAIL") + f" {n}" + (f" [{g}]" if not c else ""))
print(f"TMP-CLEANUP-TESTS {len(T) - len(bad)}/{len(T)}")
sys.exit(1 if bad else 0)
