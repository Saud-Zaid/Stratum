---
name: vault-audit
description: "Structural validation, quality gate enforcement, and zero-regression checks using audit.py --ratchet. Trigger immediately on: verifying changes before git commit, checking schema compliance, link validation, trap registry verification, health audits. DO NOT trigger for: planning new features (use task-spec)."
tags:
  - ai-agent
  - skill
created: 2026-09-18
args:
  input: audit scope (ratchet baseline, links, trap registry, schema compliance)
  output: GATE CLEAR / GATE BLOCKED + error/warn counts vs audit_baseline.json
  consumer: pre-commit gate, weekly-review, task-spec cycles
---

# Vault Audit Skill

## Overview

This skill guides the execution and interpretation of the vault structural audit suite. Vault health is enforced via a ratchet mechanism that guarantees zero new errors and monotonic reduction of legacy warnings.

## Quality Gate Standards

- **Hard Failure (Error):** Any `error > 0` immediately blocks completion.
- **Ratchet Warning Gate:** Any `warn > 0` beyond the ratified baseline (`AI-Agent/audit_baseline.json`) constitutes a regression and must be corrected before concluding the session. A fault of form in a member's note is not one: see «Faults in a member's note».
- **Allowed Warnings:** Only historical legacy items codified in `AI-Agent/audit_baseline.json` are tolerated.

## Audit Execution

### Comprehensive Ratchet Audit (Standard Gate)
Run before submitting any multi-file changes or concluding a milestone:
```bash
.venv/bin/python AI-Agent/scripts/audit.py --ratchet
```
Expected output signature:
```text
SUMMARY error=0 warn=0 info=...
```

### Targeted Subtree Audit (Rapid Iteration)
When modifying a specific document or directory:
```bash
.venv/bin/python AI-Agent/scripts/audit.py --path "<path_prefix>"
```

### Focused Rule Checks
Target specific failure domains:
```bash
# Verify links and heading references
.venv/bin/python AI-Agent/scripts/audit.py --check links

# Verify heading uniqueness (R1-dup) and depth (R3)
.venv/bin/python AI-Agent/scripts/audit.py --check headings

# Verify frontmatter YAML parsing and schema compliance
.venv/bin/python AI-Agent/scripts/audit.py --check frontmatter,schema

# Check trap registry integrity
.venv/bin/python AI-Agent/scripts/audit.py --check registry
```

## Audit Rule Reference

| Rule Code | Severity | Description | Resolution |
| :--- | :--- | :--- | :--- |
| `LOCAL-slip` | Error, only in a member's note that is in the save and only with `markdown.faults_in_notes: warn` | A slip in `privacy: local`, such as `privacy: lokal` or `private: local`, so the note would be uploaded | Ask the person. To keep the note on this machine, write `privacy: local`. Then add the file again with `git add`: the save takes the text that was added, not the file. |
| `R1-dup` | Error; Warn in a member's note | Duplicate heading in the same file | Rename duplicate heading to be unique. In a member's note, leave it. |
| `R13-unbalanced` | Error; Warn in a member's note | Mismatched `[[` or `]]` brackets | Close all opened wikilinks. In a member's note, leave it. |
| `R13-glued` | Error; Warn in a member's note | Arabic or Latin letter touching `[[` or `]]` | Insert space between text and wikilink brackets. In a member's note, leave it. |
| `FM-yaml` | Error; Warn in a member's note where the schema asks for no header (`my-notes/`) | Malformed YAML frontmatter | Fix indentation or unquoted special characters. In such a note, leave it. |
| `R4-leaf` | Warn | Leaf section exceeds 4,000 bytes (non-atomic) | Decompose section into smaller H3/H4 subsections. |
| `R5-char` | Warn | Forbidden characters in heading (`:`, `?`, etc.) | Remove forbidden punctuation from heading title. |
| `R5-hash` | Warn | Bare `#` in heading | Remove `#` or wrap in backticks if code symbol. |
| `R7-h1` | Warn | More than one H1 heading in file | Demote secondary H1s to H2 (`##`). |
| `R14-table-alias`| Warn | Bare pipe in aliased link inside table | Escape pipe as `\|` inside table cell. |
| `RG-missing` | Error | Trap ID missing required fields | Add `id`, `rule`, `tools`, and `status`. |

## Faults in a member's note

- With `markdown.faults_in_notes: warn` in `AI-Agent/config/release_profile.yaml`, a fault of form in a member's note is a warning, and the save goes through: `R1-dup`, `R12-*`, `R13-*`, `FM-team-*`, `G13-*`, `D14-waiver-format`, `KATX-dollar` (a bare dollar sign), `FM-yaml` as the table says, and in the same folders `FM-unknown` in an old `AGENTS.md`. Such a header still stops the save of its own note when a line in it looks like a slip in `privacy: local`; the hook names the note and the line with `STOP`. Ask the person whether the note has to stay on this machine. The hook prints one `NOTE` line for each kind of fault in each note of the save.
- Leave the words of the note as they are. Change them only when the person asks for it.
- A note that git does not hold stops no save, whatever its fault is. `SECRET-*`, `BIDI-control` and `BOM-midfile` stop the save of a note that is staged or held.
- The files that the release ships, everything in `AI-Agent/` and the `AGENTS.md` and `CLAUDE.md` of the vault and of its projects keep every error.

## Baseline Maintenance Rule

- When fixing legacy warnings, the ratchet threshold should be updated:
  ```bash
  .venv/bin/python AI-Agent/scripts/audit.py --ratchet --update-baseline
  ```
- The baseline count may only decrease (ratcheting down debt); increasing the baseline count is strictly prohibited.
