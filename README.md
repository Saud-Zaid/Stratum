# Stratum

An Obsidian vault for AI agents: PARA and Zettelkasten notes, checked by a commit gate instead of trust.

[![Release](https://img.shields.io/github/v/release/Saud-Zaid/Stratum?include_prereleases&label=release)](https://github.com/Saud-Zaid/Stratum/releases)
[![CI](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Obsidian 1.15.1 or later](https://img.shields.io/badge/Obsidian-%E2%89%A5%201.15.1-7c3aed)](GETTING-STARTED.md)

> **Beta.** `1.0.0-beta.10` is usable and tested, but commands, file layout and defaults may still change before `1.0.0`. Every change is listed in [CHANGELOG.md](CHANGELOG.md).

**Contents:** [Why Stratum](#why-stratum) · [What you will see](#what-you-will-see) · [Quickstart](#quickstart) · [What is inside](#what-is-inside) · [Plugins](#plugins) · [Using it with an agent](#using-it-with-an-agent) · [Getting help](#getting-help) · [Contributing and security](#contributing-and-security) · [Maintainer](#maintainer) · [License](#license)

## Why Stratum

An AI agent that edits your notes is fast, and it is also easy to trust too much: it can break links, invent frontmatter, or drop a rule it was given an hour ago. Stratum is for people who keep a second brain in [Obsidian](https://obsidian.md) and want an agent to work in it safely. Every change goes through a commit gate that checks the notes mechanically, so you review what failed instead of re-reading everything the agent touched.

It combines PARA (where things go) with Zettelkasten (how ideas grow), and adds a frontmatter schema, a trap registry, a set of agent skills and an update engine that keeps your edits when a new release arrives.

## What you will see

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/stratum-flow-dark.svg">
  <img src="docs/images/stratum-flow-light.svg" alt="How Stratum works: you or an agent edit notes in the vault; each commit passes the pre-commit gate (audit ratchet and tests) before it lands, and the update engine merges new releases into your edited vault." width="820">
</picture>

## Quickstart

**Requirements:** Obsidian **>= 1.15.1**, Git, and [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.13 for you).

```sh
git clone https://github.com/Saud-Zaid/Stratum.git stratum
cd stratum
./setup.sh
```

You will see `setup: done. Run: AI-Agent/vault-python AI-Agent/scripts/state.py` at the end. On Windows run `setup.ps1` in PowerShell (or `setup.cmd`) instead. Setup installs the pinned runtime into `.venv` with `uv sync --locked --no-dev --no-editable`, turns on the pre-commit hook and installs the [plugins](#plugins); a plugin it cannot fetch is listed with its retry command, and setup still finishes.

Then open Obsidian, choose **Open folder as vault**, and pick the `stratum` folder. Stratum is its own vault: do not copy it into one you already use. To bring your notes in, copy them into `00-Inbox/`.

Two commands tell you where you stand:

```sh
.venv/bin/stratum-state              # prints the vault's current state, derived from the files
.venv/bin/stratum-audit --ratchet    # prints GATE CLEAR when a commit may go in
```

To install from a release's `full.zip` instead of a clone, follow «Installing from the release zip» in [GETTING-STARTED.md](GETTING-STARTED.md).

## What is inside

| Path | What it is |
|---|---|
| `00-Inbox/` … `06-MOCs/` | the PARA and Zettelkasten folders ([user guide](03-Resources/Second-Brain-User-Guide.md)) |
| `AGENTS.md` | the one entry point for any agent (`CLAUDE.md` and `.cursor/rules/` point to it) |
| `AI-Agent/` | the agent layer: handoff, rules, skills, traps, schema and scripts |
| `.githooks/pre-commit` | the commit gate: the audit ratchet, then the tests of the staged files |
| `Templates/` | twelve Templater templates: projects, areas, people, literature, permanent and fleeting notes, and more |
| `Active-Work.base`, `Dashboard.md` | a Bases view and a Dataview dashboard of active work |

**Updates keep your edits.** `AI-Agent/scripts/upgrade_core.py` merges a new release into your vault: your own lines in notes and in `.gitignore` stay, a file you edited is never overwritten without a copy, and every update makes a backup that `AI-Agent/scripts/restore_pre_upgrade.py` can undo. See section 8 of [GETTING-STARTED.md](GETTING-STARTED.md).

## Plugins

Thirteen community plugins are enabled. Plugin code is not stored in this repository: `AI-Agent/scripts/install_plugins.py` fetches each plugin over HTTPS and checks its SHA-256 against `.obsidian/plugins.lock.json`. `mcp-tools-istefox` ships **disabled**: turn it on only when you want an MCP client to reach the vault (see [Agent Capabilities](03-Resources/Agent-Capabilities.md)).

| Plugin | What it does |
|---|---|
| `obsidian-git` | backup and sync (no automatic pull or commit unless you schedule it) |
| `templater-obsidian`, `quickadd` | templates and five capture shortcuts into the inbox |
| `dataview`, `obsidian-tasks-plugin` | queries over frontmatter and tasks |
| `tag-wrangler`, `colored-tags-wrangler` | tag renaming and colouring |
| `obsidian-linter` | formatting, YAML lists in block style |
| `obsidian-excalidraw-plugin` | drawings |
| `omnisearch` | full-text search |
| `advanced-rename-and-delete-handler` | links and attachments stay consistent on rename |
| `automatic-table-of-contents` | generated tables of contents |
| `stratum-iso-dates` | dates with ASCII digits whatever the interface language |

## Using it with an agent

Point your agent at `AGENTS.md`. Before it writes anything, it reads `AI-Agent/handoff.md`, runs `.venv/bin/stratum-state`, and checks a tool's `--help` or a skill's `SKILL.md` instead of trusting remembered commands. Every commit passes the pre-commit gate. At session start the agent runs `AI-Agent/scripts/update_check.py`, which looks for a newer release at most once a day and asks you before any update.

**Optional decision gate.** Design decisions end at a gate: a second written critique, or, if you add a key, a typed question to the Jev decision model. Setup, cost and calibration are in [docs/jev.md](docs/jev.md).

## Getting help

- **Questions and ideas:** open an [issue](https://github.com/Saud-Zaid/Stratum/issues/new/choose) with the *Idea* form, or start a [discussion](https://github.com/Saud-Zaid/Stratum/discussions).
- **Something broke:** use the *Bug report* form, and paste the output of `.venv/bin/stratum-state`.
- **First steps:** [GETTING-STARTED.md](GETTING-STARTED.md) walks through install, daily use and updates.

## Contributing and security

Contributions are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) first. Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes, never in a public issue.

## Maintainer

Stratum is written and maintained by [Saud Zaid](https://github.com/Saud-Zaid). Releases follow [Semantic Versioning](https://semver.org/); the beta line is tested on Linux, macOS and Windows in CI.

## License

Stratum is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). To cite Stratum, use [CITATION.cff](CITATION.cff).
