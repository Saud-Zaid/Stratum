# AGENTS.md — entry point for any AI agent working in this vault

This file is a door, not a rulebook. The rules live in one place, `AI-Agent/`, shared by every agent (Claude, Gemini, Codex, Cursor). `CLAUDE.md` and `.cursor/rules/stratum.mdc` are thin pointers to this file. Which files may instruct an agent is RL-0015, full text in `AI-Agent/handoff.md` (Instruction Files); extend those files, never add another.

## Agent launch (RL-0030)

Before any subagent launch (`delegate`, a recipe, a parallel fleet), invoke the `agent-launch` skill: RL-0030, full text in `AI-Agent/skills/agent-launch/SKILL.md`.

## Before writing anything

1. Read `AI-Agent/handoff.md` — invariants, and where everything lives.
2. Read `AI-Agent/skills/vault-writer/SKILL.md` — how to write a note (frontmatter, tags, headings, progress log).
3. Run `.venv/bin/stratum-state` (or `.venv/bin/python AI-Agent/scripts/state.py`) — the current state, derived from the vault. Never trust a state written in prose.
4. Live reference (RL-0035): before a tool or skill, its `--help` (exit 0) or its `SKILL.md`, plus `.vault-release/pending-review.json` if present; never a command recalled from a note under `01-Projects/` or from compressed memory.
5. Read `AI-Agent/owner.md` — the owner's settings (RL-0007); they come before the reply line below.
6. Run `.venv/bin/python AI-Agent/scripts/update_check.py`; if it prints `UPDATE`, ask the owner as it says.

Every commit runs `audit.py --ratchet` through the pre-commit hook (`.githooks/pre-commit`). A note whose frontmatter breaks `AI-Agent/schema/frontmatter.yaml` blocks the commit, so the vault's backup stops until it is fixed.

Agent files are written in English. Reply to the vault owner in the language the owner writes in.
