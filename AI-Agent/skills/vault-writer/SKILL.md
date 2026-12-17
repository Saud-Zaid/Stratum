---
name: vault-writer
description: "Safe vault editing, Fuzzy OCC concurrency, unique heading enforcement (R1-dup), raw ISO dates, and KaTeX dollar escaping. Trigger immediately on: creating notes, editing files, patch_vault_file, renaming headings, modifying frontmatter. Do not trigger for: large refactors affecting >=4 files (use task-spec first) or canvas files (use json-canvas)."
tags:
  - ai-agent
  - skill
created: 2026-09-18
args:
  input: vault file path + content/edit operation (create/patch/rename/heading/frontmatter) + expectedContent
  output: modified/created note with all invariants preserved (OCC, R1-dup, TR-0022, R14, schema v2)
  consumer: any write cycle, task-spec execution
---

# Vault Writer Skill

## Overview

This skill defines the mandatory write invariants for modifying or creating notes in this Obsidian vault. Every write operation must preserve structural integrity, avoid race conditions, and prevent silent syntax corruptions.

## Core Writing Invariants

### 1. Optimistic Concurrency Control (Fuzzy OCC)
- RL-0021: a replace or overwrite carries `expectedContent`; on a mismatch, never force it. Re-read the live text, reconcile, re-apply.

### 2. Heading Uniqueness (Rule R1-dup)
- RL-0013 (audit `R1-dup`); check a new heading against `AI-Agent/scripts/outline.py` first.

### 3. KaTeX Dollar Escaping (Trap TR-0022)
- RL-0012; the escapes (currency amounts, shell variables, regex backreferences) are in [[TR-0022]].

### 4. Frontmatter Invariants (Schema v2)
- All frontmatter keys must exist in `AI-Agent/schema/frontmatter.yaml`.
- `created`: Must be a raw ISO date (`YYYY-MM-DD`), never quoted strings or timestamps (ADR-010).
- Format lists in block style (`tags:\n  - item`), avoiding JSON-style single-line arrays for multi-item properties.
- `tags`: before adding a tag, check the live inventory (`list_tags`) and reuse the spelling that already exists; never introduce a variant (case, `_` vs `-`, plural vs singular). `audit.py` reports splits as `FM-tag-variant`.

### 4b. Progress Log (where the work lives, as it happens)
- RL-0011, full text in `AI-Agent/handoff.md` (Progress Log).

### 5. Table Pipe Escaping (Rule R14)
- When placing aliased wikilinks inside markdown tables, always escape the separator pipe:
  ```markdown
  | Concept | Reference |
  | :--- | :--- |
  | Audit Tool | [[audit|Audit Script]] |
  ```
  *(Note: escape pipe as `\|` inside actual table cells so table parser does not split the column).*

### 6. Post-Write Verification
- RL-0010, full text in `AI-Agent/handoff.md` (Verification Rule). Read the section back with `.venv/bin/python AI-Agent/scripts/section.py "<path>" "<heading>"`; after a heading rename, run `audit.py --check links` to find broken links (TR-0017, TR-0021).

### 7. Person Entity & Team Linking Invariant
- **Vault Owner Convention:** The vault owner is named in the `owner` block of `AI-Agent/config/release_profile.yaml`. As the subject of the PKM, the owner is referenced as plain text and does NOT have a note under `02-Areas/People/`.
- **External Collaborators & Teammates:** Every non-owner person listed in `team:` frontmatter or participating in projects/events must be a canonical wikilink (`[[Person Name]]`) resolving to a note under `02-Areas/People/<Person Name>.md`.
- **Pre-Creation Requirement:** If a person note does not exist when drafting or refactoring project/event notes, you must instantiate it immediately using `Templates/Person.md` before finalizing the project note.
- **YAML Quoting:** In frontmatter YAML, wikilinks must be enclosed in double quotes (e.g., `- "[[Jane-Doe]]"`) to prevent YAML parsers from interpreting brackets as nested flow lists.
- **Zero Bare Strings for Teammates:** Never record external teammates as unlinked bare strings in frontmatter `team:` properties.

### 8. Guarded Multi-Edit Writes and Paths
- **Guarded multi-edit writes:** `AI-Agent/vault-python AI-Agent/scripts/apply.py --plan - [--dry-run]` takes JSON ops (`edits` old/new blocks that must each match once, `section` + `newBody`, `ifMatch` sha256) and returns receipts; atomic per file, byte-exact line endings, whole batch aborts on any miss.
- **Paths and links:** a `[[link]]` needs a file of that name (an alias does not resolve it; audit R19). A backtick path that does not exist yet or any more carries a marker word on its line (planned, renamed, retired, or the Arabic equivalents) or audit R20 reports it. A Markdown link `[t](path)` needs a relative path that exists, written with `./` or `../` (Obsidian reads a bare path from the vault root); an absolute `file:///` path or a destination with a space or parenthesis is reported by R21 (use `[[wikilink]]` or `%20`).

