# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""G02 routing tag (AD06 C6 F3): per-task model routing lives as kind="routing" rows in
the decision ledger (body JSON: task, decision_type, model_proposed, model_approved;
approved=null = pending owner). Read-only: prints, never writes — writes go through the
sanctioned ledger API only (append_decision kind="routing").

Usage:
  g02-routing [--all]
Output: - RT<id> <date> <decision_type> proposed=<p> approved=<a|pending> :: <task>
        final: G02ROUTING <n> routing rows
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "schema"))
import decision_ledger as dl


def main(argv: list) -> None:
    rows = [e for e in dl.entries() if e["kind"] == "routing"]
    if "--all" not in argv:
        rows = rows[-10:]
    for r in rows:
        b = json.loads(r["body"])
        approved = b.get("model_approved") or "pending"
        print(f"- RT{r['id']} {r['ts'][:10]} {b.get('decision_type', '?')} "
              f"proposed={b.get('model_proposed')} approved={approved} :: {b.get('task')}")
    print(f"G02ROUTING {len(rows)} routing rows")


def _front_args(argv: list[str], flags: tuple = (), valued: tuple = ()) -> int | None:
    """The command-line contract (S2 D9): -h/--help prints the usage on stdout (exit 0); an option this tool does not
    know exits 2 with the message on stderr; None lets the tool run. `valued` options take the next argument."""
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    it = iter(argv)
    for a in it:
        if a in valued:
            next(it, None)
        elif a.startswith("-") and a not in flags:
            print(f"g02_routing: unknown option {a} (-h for help)", file=sys.stderr)
            return 2
    return None


if __name__ == "__main__":
    _rc = _front_args(sys.argv[1:], ("--all",))
    if _rc is not None:
        sys.exit(_rc)
    main(sys.argv[1:])
