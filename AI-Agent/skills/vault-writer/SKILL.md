---
name: vault-writer
description: "Safe vault editing: Fuzzy OCC, unique headings, raw ISO dates, KaTeX dollar escaping. Use when creating or editing notes, renaming headings or changing frontmatter. Not for 4+ file refactors (task-spec) or canvas files (json-canvas)."
tags:
  - ai-agent
  - skill
created: 2026-09-18
args:
  input: a note path and an edit
  output: the edited note, invariants kept
  consumer: any write cycle
---

# Vault Writer Skill

## Core Writing Invariants

### 1. Optimistic Concurrency Control
- RL-0021: a replace or overwrite carries `expectedContent`; on a mismatch, never force it. Re-read the live text, reconcile, re-apply.

### 2. Heading Uniqueness
- RL-0013 (audit `R1-dup`); check a new heading against `AI-Agent/scripts/outline.py` first.

### 3. KaTeX Dollar Escaping
- RL-0012; the escapes are in [[TR-0022]].

### 4. Frontmatter Invariants
- Every key you add exists in `AI-Agent/schema/frontmatter.yaml`. A key the owner wrote goes only after they say yes to losing it; else leave the note where it is. `created` is a raw ISO date (`YYYY-MM-DD`), never quoted (ADR-010). Lists use block style, never a one-line array.
- `tags`: reuse the spelling of an existing tag (`list_tags`); never add a variant (case, `_` vs `-`, plural).

### 5. Table Pipe Escaping
- Inside a Markdown table cell, write the pipe of an aliased wikilink as `\|`: `[[audit\|Audit Script]]`.

### 7. People
- The owner is plain text, with no note under `02-Areas/People/`. Every other person in `team:` or a project is a quoted wikilink (`- "[[Jane-Doe|J. Doe]]"`) to their one note there, named as the commit check accepts. Other names go in its `aliases`, not only the body; search names and `aliases` there before you create it from `Templates/Person.md`.

### 8. Guarded Multi-Edit Writes and Paths
- Commit a folder of notes before you sort it into the vault's folders. A project is a folder (`new_project.py --help`): research goes to `research/`, a decision to `decisions/`, any other note, unchanged, to `notes/`.
- `AI-Agent/vault-python AI-Agent/scripts/apply.py --plan - [--dry-run]` takes JSON ops (`edits` old/new blocks that each match once, `section` + `newBody`, `ifMatch` sha256), atomic per file; any miss aborts the batch.
- A `[[link]]` needs a file of that name (audit R19). A backtick path that does not exist carries a marker word (planned, renamed, retired) on its line (R20). A Markdown link needs a relative path written with `./` or `../`, with no space or parenthesis (R21).
