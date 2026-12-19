---
name: blueprints
description: "Blueprint pack files: install, update or remove a pack received as a .stratum-pack.zip file, and show the installed packs, with blueprint.py. Use when the owner asks to add, update or remove a blueprint or a pack file, or asks which blueprints are installed. DO NOT use to make a pack (GETTING-STARTED.md section 9) or to work inside an installed pack (its own bp-<name> skill)."
tags:
  - ai-agent
  - skill
  - blueprint
created: 2026-12-18
args:
  input: a request to add, update, remove or list a blueprint pack, usually with the path of a .stratum-pack.zip file
  output: the pack installed, updated or removed, and the change committed through the hook
  consumer: the agent
---

# Blueprints

The release ships no packs. A pack comes as one file, `<name>-<version>.stratum-pack.zip`, usually with `<name>-<version>.sha256` beside it. `AI-Agent/scripts/blueprint.py` is the only way to change packs: never unzip a pack file or copy its files by hand.

1. **Look first.** `AI-Agent/vault-python AI-Agent/scripts/blueprint.py status` lists the installed packs and the files the owner changed; `show <name>` shows one pack's files, folders and keys.
2. **Dry run.** Run the change with `--dry-run` and tell the owner what it will write: `install <file> --dry-run`, `update <file> --dry-run`, `remove <name> --dry-run`. Give the zip file's path as the owner gave it, and leave the `.sha256` file beside it. When the owner gives a hash instead, add `--sha256 <hex>`.
3. **Run it** without `--dry-run`. A `REFUSED` line means nothing was written: report the reason (no sha256 or a hash that does not match, a pack it needs that is missing, a pack that needs the one being removed, an entry outside the pack, a path the release or another pack owns, a key typed another way) and do not work around it; never add `--unverified` unless the owner asks. A `CONFLICT` on update means nothing was written: ask the owner whether to keep their file (`--keep <path>`).
4. **Commit** with explicit paths: `git add -A -- Templates 02-Areas 03-Resources AI-Agent/schema/blueprints AI-Agent/skills AI-Agent/config/instruction-files.yaml .obsidian/types.json .vault-release/blueprints`, then `git commit -m "<what changed>"`. The commit must pass the hook (rc 0). Never add the zip file itself to the vault.
   `.vault-release/base/`, `.vault-release/backups/` and `.vault-release/installed.json` are ignored on purpose, so leave them out of the commit and do not report them as a problem.
5. **A project.** Only when the owner asks: `project <name> "<Title>" --dry-run`, then without it.
6. **After a removal,** tell the owner which files were kept (`KEPT-EDITED`, `KEPT-LINKED`, `KEPT-KEYS`) and why.

An installed pack brings its own skill, `AI-Agent/skills/bp-<name>/`, which says where its notes go and which templates to use.
