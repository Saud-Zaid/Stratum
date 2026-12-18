# Stratum

An Obsidian vault for AI agents: each change is checked before it is saved, and every note can be rolled back.

[![Release](https://img.shields.io/github/v/release/Saud-Zaid/Stratum?include_prereleases&label=release)](https://github.com/Saud-Zaid/Stratum/releases)
[![CI](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Obsidian 1.15.1 or later](https://img.shields.io/badge/Obsidian-%E2%89%A5%201.15.1-7c3aed)](GETTING-STARTED.md)

Stratum is a ready-made Obsidian vault for people who let an AI agent work in their notes. Two things protect your notes:

- **Every change is checked before it is saved.** A note with missing properties (frontmatter), broken YAML, an API key pasted into it, or hidden characters is refused, and the agent is told exactly what to fix.
- **Every saved version is kept.** The agent saves its work as a new version at the end of each task. The check does not judge what your text says, so if the agent spoils a note, ask it to bring back the earlier version.

When a check fails, the agent sees lines like these, then fixes the note and saves again:

```text
GATE BLOCKED blocking=3
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  type     class zettelkasten
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  tags     class zettelkasten
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  created  class zettelkasten
warn   R19-missing-note  05-Zettelkasten/meeting-ideas.md:3  Project Plan  no file with this name in the vault
```

> **Beta.** `1.0.0-beta.11` is usable and tested, but commands, file layout and defaults may still change before `1.0.0`. Every change is listed in [CHANGELOG.md](CHANGELOG.md). An update never overwrites a note you edited without keeping a copy.

**Contents:** [Why Stratum](#why-stratum) · [What you will see](#what-you-will-see) · [Quickstart](#quickstart) · [What is inside](#what-is-inside) · [Plugins](#plugins) · [Using it with an agent](#using-it-with-an-agent) · [Getting help](#getting-help) · [Contributing and security](#contributing-and-security) · [Maintainer](#maintainer) · [License](#license)

## Why Stratum

An AI agent that edits your notes is fast, and it is also easy to trust too much: it can break links, invent frontmatter, or drop a rule it was given an hour ago. Stratum is for people who keep a second brain in [Obsidian](https://obsidian.md) and want an agent to work in it safely. Every change goes through a commit gate that checks the notes mechanically, so you review what failed instead of re-reading everything the agent touched.

**The gate stops a commit that:**

- leaves out the frontmatter a note's folder requires, or breaks its YAML;
- puts an API key, a token or another credential into any note;
- hides bidirectional control characters, which make text read differently from how it displays;
- repeats a heading inside one note.

Broken links and overlong sections are listed as warnings and do not block.

The notes follow PARA (Projects, Areas, Resources, Archive: where a note goes) and Zettelkasten (small linked notes: how ideas grow). On top of that sit a frontmatter schema, a register of known agent mistakes (traps), skills the agent reads before a task, and an update engine that keeps your edits when a new release arrives. The agent talks to you in the language and dialect you choose, Arabic included.

## What you will see

Open the vault in Obsidian and you find the seven PARA and Zettelkasten folders, a dashboard of active work, twelve templates and five capture shortcuts into the inbox. Behind them, every commit runs through the gate:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/stratum-flow-dark.svg">
  <img src="docs/images/stratum-flow-light.svg" alt="How Stratum works: you or an agent edit notes in the vault; each commit passes the pre-commit gate (audit ratchet and tests) before it lands, and the update engine merges new releases into your edited vault." width="820">
</picture>

## Quickstart

**The easy way:** give your agent this address and ask it to install Stratum by following this Quickstart: `https://github.com/Saud-Zaid/Stratum`. It runs the commands below for you; you then open the folder in Obsidian.

**Requirements:** Obsidian **>= 1.15.1**, Git, and [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.13 for you). If Git or uv is missing, ask your agent to install it first. The first setup needs the network; later runs work offline.

```sh
git clone https://github.com/Saud-Zaid/Stratum.git stratum
cd stratum
./setup.sh
```

On Windows, run `setup.ps1` in PowerShell (or `setup.cmd`) instead. You will see `setup: done.` at the end. Setup installs the pinned runtime into `.venv`, turns on the commit gate and installs the [plugins](#plugins); a plugin it cannot fetch is listed with its retry command, and setup still finishes.

1. Open Obsidian, choose **Open folder as vault**, and pick the `stratum` folder. Stratum is its own vault: do not copy it into one you already use.
2. Start your agent in the folder. In its first session it asks the questions in `AI-Agent/owner.md` (your name, reply language, whether it may push, where your backup goes) before any other work. See «Your first session with an agent» in [GETTING-STARTED.md](GETTING-STARTED.md).
3. Check where you stand at any time:

```sh
.venv/bin/stratum-state              # the vault's current state, derived from the files
.venv/bin/stratum-audit --ratchet    # prints GATE CLEAR when a commit may go in
```

On Windows the same commands are `.venv\Scripts\stratum-state` and `.venv\Scripts\stratum-audit --ratchet`. To install from a release's `full.zip` instead of a clone, follow «Installing from the release zip» in [GETTING-STARTED.md](GETTING-STARTED.md).

**Your existing notes.** Your old vault stays as it is. Copy the notes you want into `00-Inbox/`: notes there need no properties, so they are accepted as they are, and links between them keep working while the file names stay the same. Your agent can then help you sort them into the other folders. Plugins and settings from your old vault are not copied.

## What is inside

| Path | What it is |
|---|---|
| `00-Inbox/` … `06-MOCs/` | the PARA and Zettelkasten folders ([user guide](03-Resources/Second-Brain-User-Guide.md)) |
| `AGENTS.md` | the one entry point for any agent |
| `AI-Agent/` | the agent layer: settings (`owner.md`), rules, skills, traps, schema and scripts |
| `.githooks/pre-commit` | the commit gate: the audit ratchet, then the tests of the staged files |
| `Templates/` | twelve Templater templates: projects, areas, people, literature, permanent and fleeting notes, and more |
| `Active-Work.base`, `Dashboard.md` | a Bases view and a Dataview dashboard of active work |

- **Updates keep your edits.** `AI-Agent/scripts/upgrade_core.py` merges a new release into your vault: your own lines in notes stay, a file you edited is never overwritten without a copy, and every update makes a backup that `AI-Agent/scripts/restore_pre_upgrade.py` can undo (section 8 of [GETTING-STARTED.md](GETTING-STARTED.md)).
- **Blueprints.** `AI-Agent/scripts/blueprint.py` adds a pack of templates and notes for one kind of work, and removes it again without touching what you edited (section 9).
- **Repositories inside the vault.** A code project can live in its own git repository inside the vault, and an agent started there edits only that repository (section 10).
- **Writing that reads as yours.** With `humanizer: yes` in `AI-Agent/owner.md`, the agent checks what it writes for you against a short card so it does not read as machine text.

## Plugins

Thirteen plugins are enabled: twelve from Obsidian's community list and `stratum-iso-dates`, written for Stratum. Plugin code is not stored in this repository: `AI-Agent/scripts/install_plugins.py` fetches each plugin over HTTPS and checks its SHA-256 against `.obsidian/plugins.lock.json`. `mcp-tools-istefox` ships **disabled**: turn it on only when you want an MCP client to reach the vault (see [Agent Capabilities](03-Resources/Agent-Capabilities.md)).

Each plugin and what it does is listed in the [user guide](03-Resources/Second-Brain-User-Guide.md#installed-plugins).

## Using it with an agent

Start the agent in the vault folder; it finds `AGENTS.md` on its own. Claude Code reads it through `CLAUDE.md`, Cursor through `.cursor/rules/stratum.mdc`, Gemini CLI through `.gemini/settings.json`, and an agent that reads `AGENTS.md` itself needs nothing more. For agents with no pre-tool hook, `AI-Agent/agent-shims/` has `omp-guarded` and `goose-guarded`, which start them with the repository guard in front of every git call.

At the start of a session the agent runs `AI-Agent/scripts/state.py` for the current state, opens `AI-Agent/handoff.md` when it needs a path, and reads a tool's `--help` or a skill's `SKILL.md` instead of trusting remembered commands. Every commit passes the gate.

**What leaves your machine.** Your notes go wherever your agent sends what it reads, which is its model provider; choose the agent with that in mind. Stratum's own scripts reach the network only in these cases:

- setup downloads Python, the packages, a tokenizer vocabulary and the plugins (each plugin checked against its SHA-256);
- the update check reads the project's releases feed on GitHub at most once a day and sends nothing about your vault. It runs while `AI-Agent/owner.md` says `update check: yes`, as it does after install; set it to `no` to stop it;
- an update you accept reads the release's `SHA256SUMS` and installs the release's `full.zip` with that checksum;
- the optional Jev decision gate sends a question's text to OpenRouter, and only when you set an OpenRouter key ([docs/jev.md](docs/jev.md)). Without a key, design decisions end at a second written critique instead.

Your vault is pushed only where git is told to push it: the agent uses the `backup remote` you name in `AI-Agent/owner.md`.

## Getting help

- **Questions and ideas:** open an [issue](https://github.com/Saud-Zaid/Stratum/issues/new/choose) with the *Idea* form, or start a [discussion](https://github.com/Saud-Zaid/Stratum/discussions).
- **Something broke:** use the *Bug report* form, and paste the output of `.venv/bin/stratum-state`.
- **First steps:** [GETTING-STARTED.md](GETTING-STARTED.md) walks through install, daily use and updates.

## Contributing and security

Contributions are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) first. Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes, never in a public issue.

## Maintainer

Stratum is written and maintained by [Saud Zaid](https://github.com/Saud-Zaid). Releases follow [Semantic Versioning](https://semver.org/); the beta line is tested on Linux, macOS and Windows in CI.

## License

Stratum is free for any noncommercial use: personal notes, study, research, hobby projects, and charities, schools and public bodies. Use for a business, or with a commercial aim, needs the maintainer's permission. The terms are the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). To cite Stratum, use [CITATION.cff](CITATION.cff).
