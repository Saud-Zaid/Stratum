# Stratum

A notes and projects folder your AI agent keeps in order: its changes are checked, every saved version can come back.

[![Release](https://img.shields.io/github/v/release/Saud-Zaid/Stratum?include_prereleases&label=release)](https://github.com/Saud-Zaid/Stratum/releases)
[![CI](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml/badge.svg)](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Obsidian optional, 1.15.1 or later](https://img.shields.io/badge/Obsidian-optional%2C%20%E2%89%A5%201.15.1-7c3aed)](GETTING-STARTED.md)

Are your notes all over the place, and are you wary of letting an AI near them? Stratum is a ready-made folder (a vault) for your notes and projects that an AI agent keeps in order. An agent is an AI program that can open and change files on your computer. You tell it what you want in plain words; it runs the commands and reads the error messages.

**What it sorts today:** notes in Markdown, which are plain text files whose names end in `.md`. It does not sort Word files, phone notes or photos of paper. You can also start with new notes.

**What you need:** an AI agent on your computer, which may cost money; a chat on a website is not enough ([details](#what-you-need)).

- **Your agent sorts your notes.** Copy some into a folder `my-notes` inside Stratum and say «Sort my-notes into the vault folders. Show me the plan first.». After your yes it saves the notes, then moves them into Projects (work with an end, each in its own folder), Areas (ongoing parts of your life), Resources (reference) or Archive (done), adds a few lines at the top, such as tags and a date, and keeps their links working. A note it cannot place waits in the inbox. «Undo the sort» puts them back in `my-notes`. The undo keeps any new file name you agreed to.
- **Changes are checked before they are saved.** For the faults [listed below](#why-stratum) the save is refused, and the agent is told what to fix.
- **Every saved version is kept, on your computer.** The agent saves one at the end of each task. If it spoils or deletes a note, say: «Bring back yesterday's version of my note on X». You can go back to any version it saved, with no GitHub account. They live in a hidden folder, `stratum/.git`, so another agent, or an app for Git (the free program that keeps them), can bring them back too. If a task goes wrong halfway, the last saved version still holds every note as it was.

**What it does not do.** The check does not judge what your text says: it catches broken notes, not bad edits; the saved versions are for those. The agent's rules forbid it to skip the check, but it still could. What the agent reads goes to the company that runs it. Your notes and their saved versions are only on this computer: if it is lost, so are they, until you have a backup. For one, copy the whole `stratum` folder to another disk now and then. Or, with a GitHub account, first make a private repository there (an empty online folder that only you can open), then say «Set up a backup on GitHub».

**Try it with copies.** Your old notes stay exactly where they are. The copies remain plain text files, so leaving means copying them back. You can read them in [Obsidian](https://obsidian.md), a notes app, or in any editor; the agent needs neither.

> **Beta.** `1.0.0-beta.14` passes its tests on Linux, macOS and Windows. Its names and commands may change until 1.0, due February 2027 ([plan](https://github.com/Saud-Zaid/Stratum/discussions/20), [changes](CHANGELOG.md)). No update touches your notes without a backup it can undo.

## Why Stratum

An AI agent that edits your notes is fast, and easy to trust too much: it can break links, invent a note's properties (the lines at its top), or drop a rule it was given an hour ago.

**The check refuses a save that:**

- leaves out the properties (frontmatter) that a note's folder requires at its top, or breaks the format they are written in (YAML);
- puts an API key (a password for a program), a token or another credential into a note; or
- hides bidirectional control characters, which make text read differently from how it displays.

Broken links, repeated headings and overlong sections are listed as warnings and do not block.

The agent talks to you in the language and dialect you choose, Arabic included.

## What you will see

You get seven ready folders (use them or your own) and, in Obsidian, a dashboard, twelve templates and five capture shortcuts. A test, run twice:

```text
Before                       After
my-notes/garden app plan.md  01-Projects/garden-app/notes/garden app plan.md
my-notes/health.md           02-Areas/health.md
my-notes/old/journal-jan.md  04-Archive/journal-jan.md
my-notes/untitled 2.md       00-Inbox/untitled 2.md
```

Both times all 14 notes kept every word and no link broke. In one run the agent removed two properties of a note and said so only later.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/stratum-flow-dark.svg">
  <img src="docs/images/stratum-flow-light.svg" alt="How Stratum works: changes to your notes pass the check before they are kept, and updates keep your edits." width="820">
</picture>

## Quickstart

### What you need

- **A computer.** Linux and macOS are supported; Windows is experimental.
- **An AI agent:** a program on your computer, with its own account. If you have none, start with the [Claude desktop app](https://code.claude.com/docs/en/desktop-quickstart): it needs a paid plan, and on Linux it is a beta for Ubuntu and Debian. Others, such as Cursor, read the same rules; the test above used Claude Code. Without an agent, Stratum is not for you today.

### Three steps to a first note

1. **Install.** Make a new folder where Stratum will stay, outside OneDrive, Dropbox and iCloud: they can lock or remove its files, and if setup warns of such a place, start again in another. In the Claude app, open the *Code* tab at the top of the sidebar. By the message box, choose *Local*, then *Open folder…*, and pick that folder. Say: «Install Stratum from https://github.com/Saud-Zaid/Stratum by following its Quickstart». It puts a folder named `stratum` there. The app may ask for your yes before a step. Go to step 2 once the agent says setup is done; if it does not, ask «Is setup done?»
2. **Open the `stratum` folder** the same way, in a new session (a new chat), and say: «Read AGENTS.md and get started.» The agent asks what to call you and which language to answer in; «default» answers both.
3. **Save a note.** Say «Add a note: …», with your words for the dots. The note is a file in the folder `00-Inbox`; any text editor, such as Notepad, opens it.

With a ZIP file of Stratum, unpack it where it will stay and begin at step 2.

**What it puts on your computer.** Git, which keeps the saved versions; uv, which installs the Python for Stratum's scripts; and, in `stratum/.venv`, the runtime (what Stratum needs to run). If Git is missing, the agent gives you one line for a terminal, the window for typed commands: ask it how to open one, paste it, press Enter, type your computer's password if it asks, and tell the agent «done». To remove Stratum, copy your notes out and delete the folder; Git, uv and uv's downloads stay unless you remove them.

<details><summary>For the agent: requirements and commands</summary>

**Requirements:** Git 2.28 or newer and [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.13). `--install-tools` installs a missing uv; for a missing Git, setup prints the line. The first setup needs the network. Obsidian **>= 1.15.1** is optional.

Clone it where it will stay, not in a temporary or synced folder.

```sh
git clone https://github.com/Saud-Zaid/Stratum.git stratum
cd stratum
sh setup.sh --install-tools
```

On Windows run `.\setup.cmd --install-tools` instead (`setup.ps1` alone needs `powershell -ExecutionPolicy Bypass -File .\setup.ps1`). It ends with `setup: done`. To look for faults, run `sh setup.sh --check`; it changes nothing. From a ZIP, run only the last line, in the unpacked folder.

</details>

**Your existing notes** stay where they are. Copy them into `00-Inbox/` or a folder of your own, such as `my-notes`: they need no properties (lines at the top) there, and their links work while file names stay. Then ask the agent to sort them; the old folder is your backup.

**If you use Obsidian,** choose **Open folder as vault** (its word for a notes folder) and pick `stratum`. Do not copy Stratum into a vault, or notes folder, that you already use. Obsidian's settings do not come along; add your plugins from its settings.

## What is inside

The note folders, `AGENTS.md` (the one entry point for any agent), `AI-Agent/` (settings, rules, skills, schema and scripts). See the [user guide](03-Resources/Second-Brain-User-Guide.md).

An update keeps your own lines and makes a backup it can undo ([GETTING-STARTED.md](GETTING-STARTED.md), section 8). Sections 9 to 11 cover template packs, code projects and teams.

## Plugins

Obsidian users get thirteen plugins ([the list](03-Resources/Second-Brain-User-Guide.md#installed-plugins)); without Obsidian they do nothing. `mcp-tools-istefox` ships **disabled**.

## Using it with an agent

The agent finds `AGENTS.md` on its own: Claude Code through `CLAUDE.md`, Cursor through `.cursor/rules/stratum.mdc`, Gemini CLI (for personal use, only with a paid API key) through `.gemini/settings.json`. Others read it directly.

<details><summary>For developers: omp and Goose, and every network call</summary>

omp and Goose have no hook that checks a command before it runs; start them with `omp-guarded` or `goose-guarded` from `AI-Agent/agent-shims/`: a guard then flags git commands outside the session's own repository.

**What leaves your machine.** Your notes go wherever your agent sends what it reads: its model provider. Stratum's scripts use the network in these cases ([details](SECURITY.md)).

By themselves:

- each session start tests the network: it opens and closes a connection to Cloudflare or Google, without sending data;
- the update check reads GitHub's releases feed once a day, or again if that fails, and sends nothing about your vault; `update check: no` in `AI-Agent/owner.md` stops it;
- in team mode, the lead's session start reads the team repository.

When you ask or agree:

- setup downloads uv, Python, packages, a tokenizer file and plugins; an update, the release and packages;
- a backup, a project clone and team mode use the repository you name;
- a problem report asks GitHub if you are logged in, and is sent only after your yes;
- [Jev](docs/jev.md), an optional second AI opinion, sends questions to OpenRouter, only with your key.

</details>

Your vault goes online only if you name a private online repository as the `backup remote` in `AI-Agent/owner.md`.

## Getting help

- **Questions and ideas:** open an [issue](https://github.com/Saud-Zaid/Stratum/issues/new/choose) with the *Idea* form, or start a [discussion](https://github.com/Saud-Zaid/Stratum/discussions).
- **Something broke:** say «Report this problem to Stratum.» Your agent shows you the whole report. After your yes it sends it, or gives you a link. It becomes a public issue under your GitHub account.
- **First steps:** [GETTING-STARTED.md](GETTING-STARTED.md) covers install, daily use and updates.

## Contributing and security

To contribute, read [CONTRIBUTING.md](CONTRIBUTING.md). Follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes, never in a public issue.

## Maintainer

Stratum is written and maintained by [Saud Zaid](https://github.com/Saud-Zaid).

## License

Stratum is free for any noncommercial use: personal notes, study, research, hobby projects, and charities, schools and public bodies. Use for a business, or with a commercial aim, needs the maintainer's permission. The terms are the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). To cite Stratum, use [CITATION.cff](CITATION.cff).
