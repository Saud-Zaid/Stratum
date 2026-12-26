# Supported systems

Each row uses three words, and each has one meaning:

- **Tested:** a run is on record. The row names what ran.
- **Expected:** the code or the tool's own page says that it works. Nobody ran it.
- **Does not work:** a part is missing for it, or a run failed.

The rows on systems rest on [run 51657676399](https://github.com/Saud-Zaid/Stratum/actions/runs/51657676399) on GitHub, on 2026-12-24, of version 1.0.0-beta.13. On all three systems setup ran, and then Stratum's own tests. A trial also played a new user there, once from a clone and once from the zip: it installed Stratum, saved a note, pushed a backup and cloned it again.

Two test files were skipped on Linux and macOS, and three on Windows. Python's UTF-8 mode was on for Linux and macOS.

## Systems

| System | State | What ran, or what is missing |
| :--- | :--- | :--- |
| Linux on x86-64 | Tested | Ubuntu 26.04.1, `setup.sh`: the 75 test files that ran passed. |
| Linux, other distributions | Expected | |
| Linux on ARM | Expected | Every library has a build for it. |
| macOS on Apple silicon | Tested | macOS 26.7.3, `setup.sh`: the 75 test files that ran passed. |
| macOS on Intel | Expected | The optional [Jev part](jev.md) lacks a ready build of one library. |
| Windows on x86-64, experimental | Tested | Windows Server 2025, `setup.ps1` in PowerShell 7 and `setup.cmd`: the 74 test files that ran passed, with Python's UTF-8 mode on and without it. |
| Windows 10 and 11 | Expected | Nobody has tried Stratum by hand on a Windows computer. |
| Windows on ARM | Does not work | The library `tiktoken` has no ready build for it. |
| Phones | Does not work | Setup and the check at each save do not run there. You can read notes on a phone. |

An update to 1.0.0-beta.16 from 1.0.0-beta.13, 1.0.0-beta.14 or 1.0.0-beta.15, and back again with its undo, is Tested on Linux and Windows before this release; the public run is linked on its release page. On macOS it is expected. An update from 1.0.0-beta.12 or older: expected.

## Tools

| Tool | State | Notes |
| :--- | :--- | :--- |
| Git 2.56.1 | Tested | On all three systems. |
| Git 2.28 up to 2.56.0 | Expected | Setup stops below 2.28. |
| [uv](https://docs.astral.sh/uv/) | Tested | Versions 0.14.0 and 0.12.10. When uv is missing, setup prints the line that installs it: setup with `--install-tools`, which brings 0.12.10. |
| Python 3.13 from uv | Tested on Linux | On macOS and Windows: expected. The computers of the run had Python 3.13 already. |
| Obsidian 1.15.1 or newer | Expected | Optional. Setup, the check and the scripts work without it. |

## Agents

| Agent | How it finds the rules | What checks its Git commands | State |
| :--- | :--- | :--- | :--- |
| Claude Code | `CLAUDE.md` | nothing, unless you [add the hook](../GETTING-STARTED.md#10-repositories-inside-the-vault) | Tested on Linux only, see below |
| Cursor | `.cursor/rules/stratum.mdc` | nothing | Expected |
| Gemini CLI | `.gemini/settings.json` | nothing | Expected |
| omp and Goose | `AGENTS.md` | their launcher in `AI-Agent/agent-shims/` | Expected |
| Another agent that reads `AGENTS.md` | `AGENTS.md` | nothing | Expected |
| An agent in the cloud, on its own clone | as above | nothing | Expected, once setup has run in that clone |
| A chat page with no access to the folder | | | Does not work |

**Claude Code** was tried on Linux on 2026-12-23 with one small model. It sorted 14 notes and undid the sort; one file kept its new name. The first session with its questions was tried on Linux only, for 1.0.0-beta.14, by a simulated person. Not tried: macOS and Windows.

**The check at each save** is a different thing. It runs for every agent that saves with Git in a folder where setup has run. A new clone has no check until you run setup in it. A save through the GitHub website or an agent's GitHub connection skips the check, and so does `--no-verify`.

## Places to avoid

Do not put the vault in a temporary folder or in a synced one, such as OneDrive, Dropbox or iCloud. Setup warns when it sees one, and also about a folder under `AppData` on Windows. Inside another repository, setup stops. The guide has the details: [Open the vault](../GETTING-STARTED.md#1-open-the-vault).
