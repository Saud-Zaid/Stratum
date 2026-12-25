---
type: handoff
status: active
updated_by: AI-Agent
tags:
  - ai-agent
  - handoff
created: 2026-09-18
---

## What this file is

The map of where things live, read on demand. The rules that hold in every session are in `AGENTS.md`; this file adds none. It keeps no state or counts: run `state.py` (`AGENTS.md`, Start).

## Subagent entry (paste into every launch, through `agent-launch`)

> You are working in an Obsidian vault. Its rules are in `AGENTS.md` at the vault root: read it first, since a subagent may not load it. Your assigned path: `<PROJECT-PATH>`. If that project folder has a reviewed `AGENTS.md`, read it next. Before naming a tool, check its `SKILL.md` «Use when» or its `--help`.

## Where Master Documents Live

- **Architecture index:** `03-Resources/Core-Vault-Architecture.md`; open it when this list does not answer. Diagrams: `03-Resources/Interactive-Vault-Architecture.md`. Decisions, newest first: `03-Resources/Architecture-Decision-Records.md`.
- **Schema, skills, traps, scripts:** `AI-Agent/schema/frontmatter.yaml` · `AI-Agent/skills/` · `AI-Agent/traps/` (index `06-MOCs/MOC - Traps.md`) · `AI-Agent/scripts/` (each answers `--help`)
- **Capabilities and task spec:** `03-Resources/Agent-Capabilities.md` · `Templates/Task-Spec.md`
- **The user says «Report this problem to Stratum»:** do what `docs/report-a-problem.md` says. **Jev gate (optional) and setup:** `docs/jev.md`; `./setup.sh` creates `.venv` and enables the pre-commit hook.
