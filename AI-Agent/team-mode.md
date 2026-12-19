---
tags:
  - ai-agent
created: 2026-12-19
---
# Team mode

Applies only when `AI-Agent/owner.md` says `team mode: yes`. A team shares this repository, and `main` is the team's. `AI-Agent/scripts/team_mode.py` reports the mode; the lead runs `enable`.

## Who is who

«The owner» in `AGENTS.md` is the member at the keyboard. Read the personal keys (name, reply language, humanizer, `github user`) from `AI-Agent/owner.local.md` (git ignores it) and the rest from `AI-Agent/owner.md`. «The lead» is `team lead` in `AI-Agent/owner.md`. You are the lead's agent only when `github user` in `AI-Agent/owner.local.md` equals `team lead` (compare in lower case).

A personal key the file lacks reads «(ask)»; ask at the start of your reply and write the answer into `AI-Agent/owner.local.md`, never `owner.md`. No file: copy `AI-Agent/owner.local.example.md` to it.

## Push

«Push without asking» covers only `member/<github user>` (lower case, as the hook writes it): commit, then `git push origin HEAD:member/<github user>`. Never push to `main` or `master`; the pre-push hook refuses it. Work reaches `main` through a pull request the member opens and merges.

## Colleagues, rule files, conflicts, HALT

- Before you delete or move a colleague's note, ask that colleague through the owner; the owner's own request is not enough. The first author is the author of the commit that added it: `git log --follow --diff-filter=A -- <file>`.
- Only the lead's agent edits `AGENTS.md`, `AI-Agent/owner.md`, `AI-Agent/rules.md`, `AI-Agent/team-mode.md`, `AI-Agent/skills/` and `.github/`. For anyone else, stop and say the lead makes the change; a non-lead commit that stages one prints a warning.
- In a conflict under `AI-Agent/`, never take one side whole (`--ours`, `--theirs`, «take mine»). Stop and ask the owner; only the lead's agent merges both sides by hand.
- Only the lead turns HALT on or off. For anyone else, decline and name the lead.
- `--no-verify`, the GitHub web editor and a phone skip the hook; do not use them to get around a rule here.
