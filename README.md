# Stratum

A notes and projects folder your AI agent keeps in order: every change is checked, every saved version can come back.

[![Release](https://img.shields.io/github/v/release/Saud-Zaid/Stratum?include_prereleases&label=release)](https://github.com/Saud-Zaid/Stratum/releases)
[![CI](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Obsidian optional, 1.15.1 or later](https://img.shields.io/badge/Obsidian-optional%2C%20%E2%89%A5%201.15.1-7c3aed)](GETTING-STARTED.md)

Stratum is a ready-made folder (a vault) for your notes and projects, kept in order by an AI agent such as Claude Code, Cursor or Gemini CLI. You talk to the agent; it runs the commands and reads the error messages, so you never need to. Your notes stay plain Markdown files: open them in [Obsidian](https://obsidian.md) if you like, or in any editor. Obsidian is only a window; the agent does not need it.

- **Your agent sorts your notes.** Say «Sort my-notes into the vault folders. Show me the plan first.» After your yes it saves the notes, then moves them into Projects (work with an end, each in its own folder), Areas (ongoing parts of your life), Resources (reference) or Archive (done), adds properties and keeps their links working. A note it cannot place waits in the inbox. «Undo the sort» puts them back in `my-notes`. A file it renamed with your yes keeps that name.

- **Every change is checked before it is saved.** If the agent leaves out a note's properties (frontmatter), pastes an API key into a note, or adds hidden characters, the save is refused and the agent is told what to fix.
- **Every saved version is kept, on your computer.** The agent saves a new version of your notes at the end of each task. If it spoils or deletes a note, say: «Bring back yesterday's version of my note on X». You can go back to any version it saved, with no GitHub account. They live in a hidden `.git` folder inside the `stratum` folder, so another agent, or a Git app, can bring them back too. If a task goes wrong halfway, the last saved version still holds every note as it was.

The check does not judge what your text says: it catches broken notes, not bad edits, and the saved versions are there for those. The agent's rules forbid it to skip the check; that is a rule it follows, not a lock it cannot open.

**Try it without risk.** Install Stratum as a new folder and copy in a few notes, in your own folders if you like: notes there need no properties, so a missing one gives a warning, not a refusal. Your old notes stay exactly where they are. Your notes remain plain Markdown files, so leaving means copying them back.

> **Beta.** `1.0.0-beta.13` passes its tests on Linux, macOS and Windows. Its own names and commands may change until 1.0, due February 2027 ([plan](https://github.com/Saud-Zaid/Stratum/discussions/20), [changes](CHANGELOG.md)). No update touches your notes without a backup it can undo.

## Why Stratum

An AI agent that edits your notes is fast, and easy to trust too much: it can break links, invent frontmatter, or drop a rule it was given an hour ago. Stratum is for people who keep notes and projects as Markdown files, in Obsidian or any editor, and want an agent to keep them in order safely. Every change the agent saves goes through a check. You see what failed instead of re-reading everything the agent touched.

**The check refuses a save that:**

- leaves out the frontmatter a note's folder requires, or breaks its YAML;
- puts an API key, a token or another credential into a note; or
- hides bidirectional control characters, which make text read differently from how it displays.

Broken links, repeated headings and overlong sections are listed as warnings and do not block.

The agent talks to you in the language and dialect you choose, Arabic included.

## What you will see

You get seven ready folders (use them or your own) and, in Obsidian, a dashboard, twelve templates and five capture shortcuts. A real test, run twice:

```text
Before                       After
my-notes/garden app plan.md  01-Projects/garden-app/notes/garden app plan.md
my-notes/health.md           02-Areas/health.md
my-notes/old/journal-jan.md  04-Archive/journal-jan.md
my-notes/untitled 2.md       00-Inbox/untitled 2.md
```

Both times all 14 notes kept every word and no link broke. In one run the agent removed two properties of a note and said so only later.

<details><summary>What the agent sees when a save is refused</summary>

```text
GATE BLOCKED blocking=3
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  type     class zettelkasten
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  tags     class zettelkasten
error  FM-required       05-Zettelkasten/meeting-ideas.md:1  created  class zettelkasten
warn   R19-missing-note  05-Zettelkasten/meeting-ideas.md:3  Project Plan  no file with this name in the vault
```

The agent reads this list and fixes the note; you do not need to.

</details>


<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/stratum-flow-dark.svg">
  <img src="docs/images/stratum-flow-light.svg" alt="How Stratum works: you or an agent edit notes in the vault; each saved change passes the check and the tests before it is kept, and the update engine merges new releases into your edited vault." width="820">
</picture>

## Quickstart

**The easy way:** paste this to your agent: «Install Stratum from https://github.com/Saud-Zaid/Stratum by following its Quickstart». Keep the `stratum` folder out of OneDrive, Dropbox and iCloud. Then keep talking to the agent; open the folder in Obsidian only to browse it.

**What it puts on your computer.** Git keeps the saved versions; uv installs the Python that Stratum's scripts run on. Stratum's own runtime sits in a `.venv` folder inside the `stratum` folder. To remove Stratum, copy your notes out and delete the folder; Git, uv and uv's downloads stay unless you remove them.

<details><summary>For the agent: requirements and commands</summary>

**Requirements:** Git 2.28 or newer and [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.13). Setup prints the install line for a missing one. The first setup needs the network. Obsidian **>= 1.15.1** is optional: it adds a dashboard, templates and capture shortcuts.

Clone it where it will stay, not in a temporary or synced folder.

```sh
git clone https://github.com/Saud-Zaid/Stratum.git stratum
cd stratum
sh setup.sh
```

On Windows run `.\setup.cmd` instead (`setup.ps1` alone needs `powershell -ExecutionPolicy Bypass -File .\setup.ps1`). It ends with `setup: done`. To look for faults later, run `sh setup.sh --check`; it changes nothing. For a `full.zip` install, see [GETTING-STARTED.md](GETTING-STARTED.md).

</details>

1. If you use Obsidian, choose **Open folder as vault** and pick the `stratum` folder. Stratum is its own vault: do not copy it into one you already use.
2. Start your agent in the folder. In its first session it asks the questions in `AI-Agent/owner.md` (your name, reply language, whether it may keep a backup copy online, and where; answer «none» to keep everything on your computer) before any other work. See «Your first session with an agent» in [GETTING-STARTED.md](GETTING-STARTED.md).

**Your existing notes** stay where they are. Copy them into `00-Inbox/` or folders of your own: they need no properties, and links between them work while file names stay. Then ask the agent to sort them, and work in the new folder from then on; the old one is your backup. If you use Obsidian, its settings do not come along; add your plugins from its settings.

## What is inside

The vault holds the note folders, `AGENTS.md` (the one entry point for any agent), `AI-Agent/` (settings, rules, skills, schema and scripts), twelve templates and a dashboard of active work. See the [user guide](03-Resources/Second-Brain-User-Guide.md).

- **Updates keep your edits:** your own lines stay, and every update makes a backup it can undo (section 8 of [GETTING-STARTED.md](GETTING-STARTED.md)).
- **A team can share one vault.** In team mode each member has their own branch and settings, and the lead checks `main` (section 11).
- **Blueprints and code repositories.** `blueprint.py` adds or removes a pack of templates for one kind of work, and a code project can live in its own repository inside the vault (sections 9 and 10).

## Plugins

Obsidian users get thirteen plugins; without Obsidian they do nothing.

<details><summary>How the plugins are installed</summary>

Setup installs fourteen plugins and enables thirteen: twelve from Obsidian's community list and `stratum-iso-dates`, written for Stratum. `install_plugins.py` fetches each plugin over HTTPS and checks its SHA-256 against `.obsidian/plugins.lock.json`. `mcp-tools-istefox` ships **disabled** ([Agent Capabilities](03-Resources/Agent-Capabilities.md)).

Each plugin is listed in the [user guide](03-Resources/Second-Brain-User-Guide.md#installed-plugins).

</details>

## Using it with an agent

Start the agent in the vault folder; it finds `AGENTS.md` on its own. Claude Code reads it through `CLAUDE.md`, Cursor through `.cursor/rules/stratum.mdc`, Gemini CLI through `.gemini/settings.json`, and an agent that reads `AGENTS.md` itself needs nothing more.

<details><summary>For developers: omp and Goose, and every network call</summary>

omp and Goose have no hook that checks a command before it runs, so start them with `omp-guarded` or `goose-guarded` from `AI-Agent/agent-shims/`: every git command then passes the repository guard, which flags work outside the repository the session started in.

**What leaves your machine.** Your notes go wherever your agent sends what it reads, which is its model provider; choose the agent with that in mind. Stratum's own scripts reach the network only in these cases:

- setup downloads Python, the packages, a tokenizer vocabulary and the plugins (each plugin checked against its SHA-256);
- the update check reads the project's releases feed on GitHub at most once a day and sends nothing about your vault. It runs while `AI-Agent/owner.md` says `update check: yes`, as it does after install; set it to `no` to stop it;
- an update you accept reads the release's `SHA256SUMS` and installs the release's `full.zip` with that checksum;
- Jev, an optional second opinion from an AI model on design decisions, sends a question's text to OpenRouter, and only when you set an OpenRouter key ([docs/jev.md](docs/jev.md)). Without a key, design decisions end at a second written critique instead.

</details>

A copy of your vault goes online only if you name a private online repository (for example on GitHub) as the `backup remote` in `AI-Agent/owner.md`. With `none`, the vault stays only on your computer.

## Getting help

- **Questions and ideas:** open an [issue](https://github.com/Saud-Zaid/Stratum/issues/new/choose) with the *Idea* form, or start a [discussion](https://github.com/Saud-Zaid/Stratum/discussions).
- **Something broke:** use the *Bug report* form, and paste the output of `.venv/bin/stratum-state`.
- **First steps:** [GETTING-STARTED.md](GETTING-STARTED.md) walks through install, daily use and updates.

## Contributing and security

Contributions are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) first. Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes, never in a public issue.

## Maintainer

Stratum is written and maintained by [Saud Zaid](https://github.com/Saud-Zaid). Releases follow [Semantic Versioning](https://semver.org/).

## License

Stratum is free for any noncommercial use: personal notes, study, research, hobby projects, and charities, schools and public bodies. Use for a business, or with a commercial aim, needs the maintainer's permission. The terms are the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). To cite Stratum, use [CITATION.cff](CITATION.cff).
