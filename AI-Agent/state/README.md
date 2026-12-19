# state/ — the official state container

- `ledger/` — the billed decision ledger (conditions 7 and 11, CF2): append-only JSONL files, one per writer (`<github-user>-<host>.jsonl`), so Git merges the rows of several people and devices with no conflict. `release.jsonl` holds the release's opening rows and `legacy.jsonl` the rows of a ledger that was kept in `decision-ledger.sqlite3`; both are frozen. Refer to a row by the first 12 hex digits of its `content_hash`: the numeric id is local to one device and can change after a merge.
- `decision-ledger.sqlite3` — a local cache of `ledger/`, rebuilt when the files change. Git does not track it.
- `operations.sqlite3` — a local cache of `AI-Agent/operations.md`. Git does not track it.
- `injection-log.jsonl` — the session injection log tied to the g06 check in pre-commit.
- `team-watch.json` — the lead's check of `main` (`team_watch.py`): the last commit checked and the findings no issue holds yet. Git does not track it.
- `kill-switch-state.json` — RUN/HALT; only the owner, or in team mode the lead, turns it to HALT.
