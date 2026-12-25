---
tags:
  - ai-agent
  - rules
created: 2026-12-16
---

# Rules Registry changelog

The change history of `AI-Agent/rules.md`, kept apart from it so the registry stays short. A data file: it instructs no agent.

## Changelog

- 2026-10-02 — the registry opened with its first rules; four carry their text here because they have no other home, the rest point to their source (maintainer)
- 2026-11-12 — release form: rules that govern the mother vault's own architecture work were left out; RL-0031 (live reference) added (maintainer)
- 2026-12-16 — the live-reference rule is now RL-0035, its id in the mother registry, where RL-0031 is a different rule (maintainer)
- 2026-12-16 — RL-0007 and RL-0009 keep their full text in `AGENTS.md`, which every agent reads first; copies of rule text in the handoff and the skills became pointers to the rule id (maintainer)
- 2026-12-16 — the owner's settings live in `AI-Agent/owner.md`; RL-0023, RL-0031 and RL-0033 joined with the mother registry's text (maintainer)
- 2026-12-23 — RL-0036 is new: a note or a file that the owner wants to keep off GitHub is marked with `privacy_local.py`, and the hooks keep its text and its name out of every commit and push (maintainer)
- 2026-12-24 — RL-0033 is now checked by the pre-commit hook: `AI-Agent/scripts/folder_check.py` warns about a new file or folder name with a non-English character, and refuses it under `AI-Agent/`; `- folder_check: block` in `AI-Agent/owner.md` refuses it everywhere. The rule's text did not change (maintainer)
- 2026-12-24 — RL-0023 says what holds while the owner has named no employer system: every system of work or school counts as one (maintainer)
