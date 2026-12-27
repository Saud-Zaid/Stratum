# Getting started

A first-run walkthrough. The first part, «Your first ten minutes», is what you will see, in plain words, from installing to undoing. «The details» after it are for your agent; you can skip them. One part is for you too: read «Notes that stay on this machine», in section 6, before you keep a private note here.

## Your first ten minutes

You talk to your agent; it does the rest. Below is a short first session, from your side of the chat. Your agent's words will differ; what it does should not.

**0. Install.** Get the folder in one of three ways; the result is the same.

- Paste this to your agent: «Install Stratum from https://github.com/Saud-Zaid/Stratum by following its Quickstart».
- Download `full.zip` from the release page and unpack it.
- Use GitHub's green *Code* button, *Download ZIP*, and unpack it.

Put the folder where it will stay: outside any vault you already have, and not in a synced folder such as OneDrive, Dropbox or iCloud. Stratum calls this folder the vault. You need no GitHub account. Linux and macOS are supported; Windows is experimental in this beta.

**1. Open the folder in your agent.** Start a new session of Claude Code, Cursor or another agent in the folder, and say:

> Read AGENTS.md and get started.

`AGENTS.md` is the rule file for your agent; you never need to open it. The first time, the agent tells you what it downloads and sets the folder up, which takes a few minutes. Then it asks two questions: what to call you, and which language to answer in. You can answer «default» to both, or skip them and ask for something. Nothing else is asked before your first note.

Your notes and their saved versions are only on this computer: if it is lost, so are they. When you want a copy elsewhere, say «Set up a backup». Say «Show my settings» to see every setting, and change one by saying so.

If you use Obsidian, also open the folder there as a new vault (*Open folder as vault*); your old vault, its plugins and settings stay as they were.

**If git is missing.** Git is the free program that keeps the saved versions, and it is the one thing you may have to install yourself. Your agent gives you the line for your system. Paste it into a terminal, press Enter, type your computer's password if it asks, and tell your agent «done».

**2. Bring in some notes.** Copy a few Markdown (`.md`) notes into the folder, for example into a new folder `my-notes`. Copy, do not move: your originals stay where they were. Start with a few; with hundreds, sort one folder at a time. Say:

> Sort my-notes into the vault folders. Show me the plan first.

The agent lists where each note would go: a plan in `01-Projects` (work with an end), a health note in `02-Areas` (parts of your life you keep up), a recipe in `03-Resources` (reference), last year's journal in `04-Archive` (done). This split is called PARA. A plan becomes a project folder in `01-Projects`: your note goes into the `notes` folder inside it, beside a few ready pages. It moves nothing until you say yes, and it may have a few questions. When you agree, it saves the notes, moves them and saves a new version. It also adds a few lines at the top of the notes it files outside the inbox, between two `---` lines, such as tags and a date. The text below them is not changed. (Obsidian shows these lines as Properties.) A note that the check does not take as it is, for example one with a property that Stratum does not know, may stay in `my-notes`, and the agent says so or asks you.

**3. Look at the result.** Open the folders in any editor, or ask:

> What did you change, note by note?

In the project's own test on 2026-12-23, an agent was given 14 messy notes to sort this way, twice. Each time it filed 13 of them and left one in `my-notes`. Every word of their text was kept and no link broke. In one of the two runs it removed two properties that a note already had and said so only afterwards, so check its answer for that.

**4. Undo, if you do not like it.** Say:

> Undo the sort.

The agent undoes that one task, and the notes are back in `my-notes` with their text as it was. If you said yes to a new name for a file, the file keeps that name. The same works for one note, deleted by you or by the agent: «Bring back the note about watering that was deleted yesterday.» Every saved version stays, weeks later too. The versions live in a hidden `.git` folder inside `stratum`. Leave it in place: if it is deleted, your notes stay, but the old versions are gone. A note you did not change takes no new space.

**5. When the check stops a save.** Before every save, a check looks at your notes. Two things most often make a save wait: a note without its top lines in a folder that asks for them, such as `01-Projects` or `02-Areas` (the sort adds them, so sorted notes pass), and a key or token that the check knows, pasted into a note, because the saved versions keep it for good. Nothing is lost, and the message names the note. A link between notes (`[[like this]]`) that points nowhere stops nothing; the agent sees it as a warning. Your agent fixes it and saves again, or tells you what it needs from you. You do not need to read the message yourself.

After that, keep asking in plain words: «Add a note: …», «What am I working on?», «Find my notes about the garden», «Archive the Q2 report». Each task ends with a saved version you can undo.

**Good to know.**

- **Privacy.** Stratum's own scripts send your notes nowhere unless you ask for it, for example with a backup on GitHub. The notes you ask your agent to work on are sent to its AI provider, as with any file you open with that agent, and that counts toward your agent's usage like any other task.
- **Leaving.** Your notes are plain Markdown files. To move them into another vault or app, copy them out, or ask «Copy all my notes into one folder». To remove Stratum, copy your notes out and delete the `stratum` folder; [Remove Stratum](docs/remove-stratum.md) has the steps.
- **What it sorts.** This beta is built for Markdown (`.md`) notes. If you copy in images or other files, ask the agent to keep them next to the notes that use them. Plain-text (`.txt`) notes are planned for a later release.

## The details

Everything below is for your agent, or for you when you want the details. You can skip it, except «Notes that stay on this machine» in section 6 if you want to keep a note out of your online copy.

## 1. Open the vault

The repository **is** the vault; there is nothing to import. Without Obsidian, skip items 2, 3 and 5 of this list. In order:

1. Clone the repository and run the setup script for your system (see the README), or install from a release zip (below).
2. In Obsidian **1.15.1 or newer** choose *Open folder as vault* and select the cloned folder. Do not clone it inside another vault.
3. When Obsidian asks, turn community plugins on.
4. Setup has installed the plugins already. Plugin code is not stored in the repository: `AI-Agent/scripts/install_plugins.py` downloads it over HTTPS from the allowed hosts and verifies every file's SHA-256 against `.obsidian/plugins.lock.json`. A plugin it cannot fetch (offline, or removed upstream) is left out whole, setup still finishes, and it prints one line per missing plugin, for example `retry: AI-Agent/vault-python AI-Agent/scripts/install_plugins.py --only dataview`. Run each such line when you are online. `.venv/bin/python AI-Agent/scripts/install_plugins.py --check` verifies the installed files without downloading.
5. Reload Obsidian (command palette, *Reload app without saving*) so the plugins load. Until step 4, the plugin list in Obsidian shows plugins that are enabled but not installed; that is expected.

Your existing notes are not touched. To bring them in, copy them into a folder of your own, such as `my-notes`, or into `00-Inbox/`, and ask your agent to sort them.

Windows support is experimental in this beta. On Windows, the project's CI installs the release, saves a first note, pushes a backup and updates from an earlier release. The tests pass there too, but some do not apply to Windows and are skipped. Nobody has tried it by hand on Windows hardware yet. Linux and macOS are the supported systems for now; [Supported systems](docs/supported-systems.md) says what was tested. On Windows replace `.venv/bin/python` with `.venv\Scripts\python.exe` and `.venv/bin/stratum-state` with `.venv\Scripts\stratum-state.exe` in the commands of this guide. Windows on ARM (`win_arm64`) is not supported yet: the pinned `tiktoken` release has no wheel for it, so the install would try to build it from source.

### Installing from the release zip

Download `full.zip` from the project's release page. It unpacks into one folder, `stratum-<version>/`; that folder is the vault. Put it where it will stay: outside any other vault (the outer vault's audit would check every note of the new one and block its commits), not in a temporary folder and not in a synced one (OneDrive, Dropbox, iCloud). From a terminal in it:

```sh
sh setup.sh --install-tools                # Linux and macOS
.\setup.cmd --install-tools                # Windows, in PowerShell
./setup.cmd --install-tools                # Windows, in Git Bash
```

Setup makes the git repository and the first commit, which holds the release's files and none of your notes. It asks nothing. If git has no name or no email for you, setup fills in a neutral one («Stratum user», and an address that belongs to nobody) for this vault only; your agent replaces the name with yours. To set them yourself, use `--git-name "Your Name" --git-email you@example.com`.

The ZIP of GitHub's *Download ZIP* button works the same way; its folder is named `Stratum-main`.

Run setup with `sh setup.sh`, not `./setup.sh`: an unzip tool that drops file modes leaves the scripts without their executable bit. Setup gives the bits back; without its bit, git skips a hook and says nothing.

Offline, run the tests through the wrapper, which points them at the tokenizer vocabulary setup fetched: `AI-Agent/vault-python AI-Agent/scripts/run_tests.py` (or set `TIKTOKEN_CACHE_DIR` yourself). The first setup downloads Python and the packages, so it needs the network; later runs work offline.

### A backup of your notes

You can use the vault without a GitHub account and without a backup. Your notes and their saved versions are then only on this computer. When you want a copy elsewhere, tell your agent «Set up a backup on GitHub» or «Set up a backup on my disk».

If you cloned Stratum, setup has already renamed the public project to `upstream`, which takes no push. Until you name a repository of your own, a plain `git push` has nowhere to go.

The rule for a good backup is three copies, on two kinds of storage, one of them away from home.

- **A private repository on GitHub or another git host.** This is the copy away from home. Your agent shows you what it would make and upload, and does it after your yes. By hand it takes two steps: make an empty private repository with no README, licence or `.gitignore`, then run `sh setup.sh --backup-remote <its address>` (Windows: `.\setup.cmd`, same argument). That command uploads nothing; it prints the two commands that finish the backup. Run them in a terminal or ask your agent: Obsidian cannot make the first upload, because its Git plugin pulls first and that pull stops while your repository is empty. From then on a plain `git push` goes to your repository, and the public project stays as `upstream`, which takes no push.
- **A second disk.** Your agent makes the copy in an empty folder of the disk. The copy is renewed only while the disk is plugged in. If you also have a host, a plain `git push` goes to the host, so plug the disk in now and then and say «Update my disk backup». Git may refuse a disk formatted as exFAT with the words «dubious ownership». If you want no account, keep a second disk in another place: that is your copy away from home.
- **A cloud folder.** Do not put the vault, or a backup made here, in a folder that Dropbox, iCloud or OneDrive syncs: two programs would then write the same files. `sh setup.sh --check` tells you when the vault lies in one.

A backup counts once it was read back. Your agent does that at the end of the setup, and again whenever you say «Check my backup»: it copies the backup into a temporary folder, compares it with your last saved version, and tells you how many notes it holds and from when.

**GitHub refuses the upload with «GH007».** Your notes are safe on this computer, but the backup stands still: your GitHub account blocks uploads that show your email address, and git still writes that address into your versions. The versions that wait hold the old address, and it goes up with them; in a private repository only the people with access see it.

- If that is all right, copy the private address from GitHub, Settings, Emails, run `sh setup.sh --git-email <that address>` (Windows: `.\setup.cmd`, same argument), save once more and push.
- If it is not, save nothing more and tell your agent. While only one version waits, the agent sets the private address and writes that version anew with `git commit --amend --no-edit --reset-author`. For several there is no ready way yet.

**To get your notes back,** make a copy with `git clone <address or folder> my-vault`, run `sh setup.sh` in it, open a note, and set the backup up again from there.

**No backup holds** a note marked `privacy: local`, a file that `.gitignore` leaves out, a project folder with a git history of its own, a change that was not saved as a version, or the store under `stratum-data/`, which has a backup command of its own.

### Checking, repairing and moving the vault

`sh setup.sh --check` (Windows: `.\setup.cmd --check`) looks only: it says what is wrong and how to fix each fault, and changes and downloads nothing. After you move or rename the vault folder, run `sh setup.sh --repair` (Windows: `.\setup.cmd --repair`): it builds `.venv` again, and keeps the old one if that fails. `--install-tools` installs uv with its official installer; setup never installs git. If a fault stays, say «Report this problem to Stratum»: [Report a problem](docs/report-a-problem.md) says what is sent.

If you unpacked the zip inside another git repository, setup stops. Move the folder out, or run `git init -b main` in the vault folder and run setup again.

Setup needs git 2.28 or newer. A Mac with no git gets it from `xcode-select --install`, or from `brew install git`. To update git: `brew install git` (macOS), `winget upgrade --id Git.Git -e` (Windows), or `sudo apt-get update && sudo apt-get install --only-upgrade git` (Debian and Ubuntu).

## 2. Check the state

```sh
.venv/bin/stratum-state
.venv/bin/stratum-audit --ratchet
```

`GATE CLEAR` means the vault is consistent. A blocking error stops commits until you fix it, so fix the note it names.

## 3. Capture your first note

Ask your agent «Add a note: …», or in Obsidian press the QuickAdd shortcut for a Fleeting note. Either way it lands in `00-Inbox/`. Capture first; classify later, when you process the inbox ([guide](03-Resources/Second-Brain-User-Guide.md)).

## 4. See active work

Ask your agent «What am I working on?». In Obsidian, `Active-Work.base` is a Bases view of the projects with `status: active`; `Dashboard.md` shows the same with Dataview. You can also query from a terminal with the Obsidian CLI (1.13.7 or newer):

```sh
obsidian base:query format=json
```

## 5. Work with an agent

Open the repository with your agent and tell it to read `AGENTS.md`. Ask it to run `.venv/bin/stratum-state` first. To let an MCP client reach the vault, run `.venv/bin/python AI-Agent/scripts/enable_mcp.py`; it turns on the connector plugin, writes a local `.mcp.json` (owner-readable only) for a `streamable-http` server on `127.0.0.1`, and keeps the plugin's own settings in step. Turn it off the same way.

### Your first session with an agent

The first time an agent opens the vault, it reads `AI-Agent/owner.md` and asks the two settings there that say `(ask)`: `name` and `reply language`. It writes your answers in their place and saves a version. If you answer «default» or ask for something else first, it uses the default and does not ask again. Every other setting comes with a safe value. To change one, tell your agent, for example «Set push without asking to yes», or edit its line and commit.

| Setting | What it means | Example | Comes as |
| :--- | :--- | :--- | :--- |
| `name` | What the agent calls you. | `Sam` | asked; on «default» `none`: no name |
| `reply language` | The language of every reply, with a dialect if you want one. | `Arabic, Najdi dialect` | asked; on «default» the language you write in |
| `humanizer` | The agent checks what it writes for you, so that it reads as written by a person and in plain words. No fact changes. | `no` | `yes` |
| `file language` | The language of the notes written for you. File names are English either way. | `English` | `the reply language` |
| `push without asking` | Whether the agent uploads each saved version to your online copy without asking. Without an online copy there is nothing to upload, and it does not ask. | `yes` | `no` |
| `backup remote` | The address of your private online copy, or the folder of your disk backup. Every file goes there except notes marked `privacy: local`, so keep it private. | `git@github.com:sam/my-notes.git` | `none` |
| `employer systems` | Systems of your work or school. The agent prepares a change there and you carry it out. While none is named, every such system counts, and the agent writes to one only when you ask for that very change. | `Jira, the HR portal` | `none` |
| `update check` | Once a day Stratum looks on GitHub for a new version. It sends nothing about your notes, and asks before it updates. | `no` | `yes` |
| `web fetcher` | The command that reads a web page for the agent. | `python3 my-fetcher.py <url>` | `none` |
| `team mode` | Whether a team shares this vault. | `yes` | `no` |
| `team lead` | The GitHub user name of the team's lead. | `sam` | `none` |

While `push without asking` is `yes` and the vault has no remote, `.venv/bin/stratum-state` and `.venv/bin/python AI-Agent/scripts/project_repo.py doctor` print a warning. To clear it, say «Set up a backup», or answer `no`.

### Bringing your old Claude chats

Say «Bring my old chats». Your agent gives you a text to paste in the Claude app, once in each project and once outside. Claude then searches its own chats and writes a summary of each: what you asked, what came of it, what was decided, what stayed open. You save the answer outside your vault, and a script takes it in. Your chats stay where they are.

**What you get:** a note for each chat that Claude found, under `03-Resources/AI-Chats/`, with its link; Claude's memory of you; and your instructions. You see the list first and leave out what you want. Nothing is written before your yes, and if others can read your backup on GitHub, or nobody can tell, the script refuses.

Know this before you say yes:

- **It is a summary from a search, and not the chat.** Chats can be missing, and a summary can be wrong. The number of chats is Claude's own word: compare it with the list in the app.
- **It needs a paid Claude plan** with «Search and reference chats» on. Incognito chats are never found.
- **It was tried with Claude Code only,** not with Antigravity or another agent. Answers can differ from one account to another; the script then names the line that does not fit.
- **A project's own memory.** The text for a project asks Claude for that project's memory only. This wording is untried, so read the memory before you say yes.
- **The script takes out keys that it recognises, not every secret.** A password told in a sentence stays in.
- **What was uploaded stays in the history** of your online copy, also when you delete the notes later. If you make that copy public one day, the notes are public too, and nothing warns you.
- **In a team's vault everybody can read what you bring.** You are asked twice, and nothing is chosen at the start.
- **In a company's account** the chats may belong to the company. Check that you may take this out.

To take the notes out again, say «Take my old chats out». Notes that you changed stay.

Not there yet: whole chats from the file that Claude exports, chats from ChatGPT and other services, and the files you uploaded.

## 6. Commit

```sh
git add -A
git commit -m "first note"
```

The pre-commit hook runs the audit and the tests of the files you staged that differ from the release. It also refuses a new project in `01-Projects/` that lacks the files of the project template or of an installed pack's scaffold. Two more refusals are for new notes in `01-Projects/`: a note put directly under it or directly in a project folder, where only the project's own pages belong, and a project page without the parts of its template. If it blocks, the message says which note, test or name to fix, and prints the commands that mend it. The `fix:` lines are commands for a POSIX shell (on Windows, Git Bash). A backup by the Obsidian Git plugin is warned, not refused.

A new file or folder whose name has a non-English character is saved, and the hook prints a line that names it, for up to 20 names in one save. A project folder in `01-Projects/` needs an English name. Elsewhere such a name is refused only under `AI-Agent/` and in a top-level folder that starts with a dot, except `.obsidian/`. A name that holds a hidden direction mark is refused everywhere, because it can read as another name.

A fault in the form of one of your own notes stops nothing. Examples are a heading that is there twice, a link to a heading that is gone, a `[[` without its `]]`, and, in a folder of your own such as `my-notes`, properties that cannot be read. The hook prints a line that starts with `NOTE`, with the note and the line number, and your words stay as they are. A link to a heading that is there twice leads to the first one. A note that was never saved does not hold back the others, whatever is in it. Two things still can: notes inside a code project that brings its own `.git` folder, and a folder in `01-Projects/` that has no page with its own name, as in `Trip/Trip.md`. In every folder, a line in the properties that looks like a slip in `privacy: local`, such as `privacy local` or `privacy: lokal`, stops the save of its note, because the note would be uploaded. When you save a note, a key or a password that the check knows, hidden direction signs or a byte-order mark in the middle of the text still stop the save.

### Notes that stay on this machine

This is for a vault with an online copy; if you answered «none», Stratum uploads none of your notes. To keep a note out of the online copy, ask your agent: «Keep my health note on this machine only.» The agent runs `AI-Agent/vault-python AI-Agent/scripts/privacy_local.py set <note>`, which writes `privacy: local` at the top of the note. You can also write that line yourself. From then on the commit hook leaves the note's text and its name out of every commit, and the rest of the vault is backed up as before.

- **It has no copy anywhere else.** If this computer is lost, so is the note. Keep a copy of your own.
- **A note that was uploaded or committed before.** The versions that are on GitHub already stay there; the next backup only takes the note out of the current files. If it was committed and never pushed, the next push is refused (see below).
- **Your other devices and your teammates.** When they pull that backup, git deletes the note from their disk. Copy it there first if it is needed.
- **Attachments.** An image or a PDF has no top lines, so use `privacy_local.py add <file>`. Marking a note does not mark the files it shows.
- **Moving or renaming.** The mark follows a file that you move or rename. If you also changed the file, save first (a commit, no upload needed) and then move it, or the changed file can be uploaded. If the next save cannot tell whether a new file is a local one, it leaves that file out, saves the rest and asks you. Answer with `privacy_local.py set <note>` or `add <file>` to keep it here, or `unset <file>` to back it up. A copy that you edit is a new file, so mark it too. A local file that is gone stays on the list until you run `unset` for it, and a new file under its old name may then stay here too.

### A key in a plugin's settings

An Obsidian plugin keeps its settings in `.obsidian/plugins/<plugin>/data.json`, and many plugins keep an API key or a password there as plain text. The settings of a plugin that you install are not backed up: they stay on this machine, so set the plugin up again on another device.

- **What is backed up all the same.** Git holds the settings of the plugins that come with Stratum, so that they reach your other devices, and every settings file that it held before you updated. Excalidraw can keep a key in its settings, so a new vault from the zip leaves that one file out. When the save finds something in one of them that looks like a key, it names the file and the field, and goes on.
- **To keep such a file here.** Run `AI-Agent/vault-python AI-Agent/scripts/privacy_local.py add <file>`. Your other devices lose the file at their next pull, so copy it there first. The choice is yours, and an agent asks you before it runs the command.
- **To back it up again.** Run `privacy_local.py unset <file>` and then `git add -f <file>`. A key in the file may then be uploaded, and the file replaces the one on your other devices. This too is your choice, and an agent asks first.
- **A pull that stops on this file.** Copy the file to another folder, run `git rm --cached <file>`, commit, and put your copy back.
- **A key that was uploaded.** Make a new one at its provider and delete the old one there. The old key stays in the history of your backup.
- **What this does not cover.** A settings folder whose name does not start with `.obsidian` is backed up with everything in it. A phone and a clone where setup did not run have no save check, so nothing names a key there; the settings of a new plugin still stay out.

### Local files: other clones, uploads and copies

- **A clone where setup did not run.** The hooks are off there, so nothing holds the note back. Run setup in every clone before you write in it.
- **A phone.** Git apps on a phone, and the GitHub website, run no hooks. Do not write a local note there.
- **The first upload and a refused push.** The first push sends every note but the local ones, with all its saved versions, so make sure the repository is private. A push is refused when a commit that was never pushed still holds a local note. Run `privacy_local.py clean-unpushed`: it asks first, then puts one new commit in place of the commits that were never pushed. The old commits stay on a branch on this machine, and it prints the branch's name; do not push that branch. A push can also be refused once after git itself merged two versions of a note at a path where a local note used to be; the same command clears it.
- **Project folders.** A folder with its own repository has its own backup, so `set` and `add` refuse a file in it. Move local notes out of a folder before `project_repo.py adopt`, which refuses a folder that holds one.
- **Where the name can still go up.** The hooks look at the note itself and at commit messages. A link to the note in another note, a sentence that names it, or a branch named after it goes up like any other text.
- **The copies.** At each commit the hook keeps a dated copy of a local file that changed, ten for each file, in `.git/stratum-local/copies/`; a file over 5 MB that is not a note has none. A copy of a plugin's settings holds the key too. `privacy_local.py restore-copy <file>` puts the newest one back. What you wrote since the last commit has no copy, and deleting that folder deletes them all.
- **How your agent finds it.** Some search tools skip files that git ignores. When a search finds nothing, the agent reads the files that `privacy_local.py list` prints. To make a note ordinary again, use `privacy_local.py unset <note>`.

## 7. Syncing the vault between devices

The decision ledger is a folder of text files, `AI-Agent/state/ledger/`, with one file per person and device, so Git merges the rows that two devices wrote with no conflict. `decision-ledger.sqlite3` and `operations.sqlite3` are local caches that each device rebuilds; Git does not track them. A `social-ledger.sqlite3`, if you have one, is still a binary file tracked by Git: two devices that both write to it and then sync (for example with the Obsidian Git plugin) produce a conflict that cannot be merged automatically, so for it work on one device at a time, or sync only after the other device has committed and pushed.

**After updating from a release that kept the ledger in `decision-ledger.sqlite3`.** The first session moves the old ledger rows to `AI-Agent/state/ledger/legacy.jsonl` on its own. `state.py` then asks you to run `AI-Agent/vault-python AI-Agent/scripts/ledger_migrate.py --untrack` once and commit, which takes the two SQLite files out of Git and keeps them on disk. On a device that then pulls that commit, Git removes the two files from the disk, and the next session rebuilds the ledger cache from the text files.

If a link-repair plugin leaves a `consistency-report.md` in the vault root, delete it before committing: the check only warns about it, and it would be saved with your notes.

## 8. Updating to a new release

An update replaces the framework files you have not changed, merges the ones you have, and keeps your notes. A release can also carry note migrations: small changes that only add lines to your notes (for example a new frontmatter key). Nothing is written before the whole plan is known, and a migration that would remove or change a line in any note stops the update with nothing written. To hear of a new release, choose **Watch → Custom → Releases** on the project's GitHub page.

1. Close Obsidian and pause phone sync (Obsidian Sync, iCloud, Syncthing) until the update ends, or a synced device may write the old notes back.
2. Commit or set aside your own work, so `git status` is clean and you can see what the update changed.
3. From the vault folder, look at the plan first. It writes nothing and lists the files it would change, the notes a migration would change (with the diff), and the notes it skips and why:

   ```sh
   .venv/bin/python AI-Agent/scripts/upgrade_core.py --from <release.zip or folder> --dry-run
   ```

4. Run the update: the same command without `--dry-run`. Before the first write it saves what it will change in `.vault-release/backups/`.
5. Run setup once more: `sh setup.sh` (Windows: `.\setup.cmd`; `setup.ps1` alone needs `powershell -ExecutionPolicy Bypass -File .\setup.ps1`). It brings `.venv` in step with the new lock and gives the hook its executable bit back if an earlier unzip left it at 0644; an update does not rewrite a hook that did not change.
6. To check later whether notes still have a migration to apply (for example after an update made by an older copy of `upgrade_core.py`): `.venv/bin/python AI-Agent/scripts/note_migrate.py --check`. Run the new release's `upgrade_core.py` again to apply them.

**The update check.** At the start of a session your agent runs `.venv/bin/python AI-Agent/scripts/update_check.py` (step 2 of `AGENTS.md`). It reads the project's releases feed on GitHub once a day, and it tries again at the next session when GitHub did not answer; when a newer release is published it prints an `UPDATE` block, and the agent asks you whether to update. It offers only the newest release. It sends nothing about your vault, and when the network is down it stays silent.

- **No:** the agent runs `update_check.py --refuse <version>`. That version is not offered again; a newer one will be.
- **Yes:** do steps 1 and 2 above first. The agent runs `update_check.py --update <version> --dry-run` to show you the plan, then `update_check.py --update <version>`: it reads the release's `SHA256SUMS` and runs this vault's `upgrade_core.py` on the release's `full.zip` with that checksum. Then run setup once more (step 5).
- **Off:** set the `update check` line of `AI-Agent/owner.md` to `no`. That line is the only off switch; no environment variable turns the check off. The check is also silent in a vault without a `VERSION` file.

**After a conflict on `AGENTS.md`.** A vault installed from a zip has no record of the files it started from, so its first update reports every framework file you edited as a conflict: it keeps your file and puts the release's copy in `.vault-release/conflicts/`. For `AGENTS.md`, keep your line and add the release's new list items by hand from that copy (1.0.0-beta.8 adds item 5, read `AI-Agent/owner.md`, and item 6, the update check).

**Updating from 1.0.0-beta.6.** Run beta.6's update with the vault's own Python, exactly as above: `.venv/bin/python AI-Agent/scripts/upgrade_core.py --from <full.zip> --yes` (Windows: `.venv\Scripts\python.exe`). Run with a bare `python3`, beta.6's check after the update cannot load its libraries and prints «verify FAILED» although the update was applied. If you saw that line, run `.venv/bin/stratum-audit --ratchet`: `GATE CLEAR` means there is nothing to restore.

**Local notes and the undo.** Version 1.0.0-beta.12 does not know `privacy: local`. After an undo to it, a note you marked stays out of the backup only while it keeps its name and its place. A note that you rename, move or mark after the undo goes up with the next backup, and that cannot be taken back. Until the next update, leave those notes as they are, or do not push. An undo to beta.12 prints the same warning when the vault has a local note. Version 1.0.0-beta.13 knows the mark. After an undo to it, a note that was already kept here stays here. But beta.13 does not read the mark in a note saved as UTF-16, as some Windows programs do: one that you write after the undo goes up with the next backup, and the undo does not warn you. Run `privacy_local.py set <note>` on it first.

**Undoing an update.** An update that changes notes makes two backups: one of the framework files, then one of the notes. It prints the two restore commands with the real backup names. Run them from the vault folder, each once, in this order:

```sh
.venv/bin/python AI-Agent/scripts/restore_pre_upgrade.py
.venv/bin/python AI-Agent/scripts/restore_pre_upgrade.py --from .vault-release/backups/<the framework backup>.zip
```

The first command restores the newest backup, the notes. Running that same command a second time restores the notes again; **it does not undo the framework**. Only the second command, which names the framework backup, does. Do not run the first command again after the second: it would put the new release's `.vault-release/installed.json` back over the restored framework. `restore_pre_upgrade.py --list` shows the backups, oldest first.

After an undo to beta.14, and before the next save, add `.obsidian/plugins/<plugin>/data.json` to `.gitignore` for each plugin you installed since the update: beta.14 backs these settings up, so a key in them would be uploaded.

**The ledger and the undo.** The update that moves the ledger to JSONL is undone with the ledger: the restore rebuilds the two SQLite files and moves `AI-Agent/state/ledger/` to `.vault-release/undone-ledger/`. The rows you wrote since the update stay in that folder. If you already ran `ledger_migrate.py --untrack`, the same command also puts those two files back into git, with one commit that holds nothing else. If you never committed the untrack, it only takes the removal back. Your notes and what you staged stay as they are. A framework file that the update changed goes back to its text from before the update, so save a later edit of it first. Git needs your name and email for that commit. Without them the restore changes nothing and prints the two commands that set them.

If the vault had no `.vault-release/installed.json` before the update (a vault installed from a zip has none until its first update), the undo also removes the one the update wrote, so you can install the update again later.

## 9. Blueprints

A blueprint is a pack of templates, a start note, a view and the frontmatter keys for one kind of work, for example research papers, code projects or trips. Each one only adds files under its own folders, named after the pack with a capital first letter (for `research`: `Templates/Research/`, `02-Areas/Research/`, `03-Resources/Research/`), so installing one never touches your notes.

The release ships the blueprint tool, `AI-Agent/scripts/blueprint.py`, but no packs. A pack comes to you as one file, `<name>-<version>.stratum-pack.zip`, usually with `<name>-<version>.sha256` beside it.

### Installing a pack file you received

Keep the two files side by side, anywhere outside your vault, then:

```sh
.venv/bin/python AI-Agent/scripts/blueprint.py install ~/Downloads/research-1.0.0.stratum-pack.zip --dry-run   # what it would write; writes nothing
.venv/bin/python AI-Agent/scripts/blueprint.py install ~/Downloads/research-1.0.0.stratum-pack.zip
.venv/bin/python AI-Agent/scripts/blueprint.py status                     # the installed packs and the files you changed
```

The tool checks the whole file before it writes anything. It refuses the file when it has no sha256 (put the `.sha256` file beside it, or give `--sha256 <hex>`; `--unverified` installs it anyway and marks the pack `UNVERIFIED`), when its sha256 does not match, when an entry would land outside the pack (an absolute path, `..`, a link), when an entry is not listed in the pack's `blueprint.json`, or when the file is unusually large. A refused file writes nothing.

You can also ask your agent: «Add this pack file: ~/Downloads/research-1.0.0.stratum-pack.zip». The `blueprints` skill (`AI-Agent/skills/blueprints/`) has it run the same commands, a dry run first, and commit the result. A pack can bring its own skill, `AI-Agent/skills/bp-<name>/`, which tells the agent where that pack's notes go and which templates to use. The install adds that skill to `AI-Agent/config/instruction-files.yaml`, the list of files that instruct agents, and takes it out again when a removal deletes the skill.

Commit after each install, as after any change. What to expect:

- **A file you already have is yours.** When a pack path already holds a file, the install skips it (`SKIP-EXISTS`) and never writes, records or removes it.
- **Refusals write nothing.** A pack is installed whole or not at all. It is refused when one of its paths belongs to the release or to another pack, when a key it adds already has another type, when a path sits inside a project repository folder, or when it needs a newer Stratum.
- **Updates merge.** When the author sends a newer file, `blueprint.py update <the new file>` merges your edits with the pack's new version, file by file. When both changed the same lines it stops and writes nothing; `--keep <path>` keeps your file and the pack lets it go. A pack file you deleted stays deleted.
- **Removing keeps your work.** `blueprint.py remove <name>` (try `--dry-run` first) removes only the files you never edited and nothing links to. It keeps a file you edited (`KEPT-EDITED`), a file your notes link to (`KEPT-LINKED`) and the keys your notes use (`KEPT-KEYS`), so the audit stays green.
- **A pack that needs another pack.** A pack can list the packs it needs, with an optional version range (`research>=1.2,<2`). The install and the update refuse when one is missing or out of range and name it. `remove` refuses while an installed pack needs the one you name; remove that pack first.
- **A project from the pack's scaffold.** When a pack ships `Templates/<Title>/Project/`, `blueprint.py project <name> "Team Test"` (or `install ... --project "Team Test"`) copies it into `01-Projects/Team-Test/`, filling the title, today's date and a note id. It never writes over a file you have (it lists what it skipped), and the files are yours: update and remove leave them alone.
- **The keys.** A pack's keys live in `AI-Agent/schema/blueprints/<name>.yaml`; the audit adds them to the schema without changing any key it already has. To turn that off while you look into a problem, add the line `- blueprint_schema: off` to `AI-Agent/owner.md` (notes that use pack keys then fail the commit until you turn it back on).

### Making a pack file from your own folders

A pack is a folder with a `blueprint.json` and a `files/` folder that holds each file at its vault path, for example `files/Templates/Research/Paper.md`. `blueprint.json` names the pack, its version, its files and its keys; it may also carry `author`, `license` and `homepage`. To share one:

```sh
.venv/bin/python AI-Agent/scripts/blueprint.py lint path/to/research             # the same checks the pack command runs
.venv/bin/python AI-Agent/scripts/blueprint.py pack path/to/research --out ~/packs
```

`lint` reports `missing-part` when a base pack lacks its area note, a file under `Templates/<Title>/`, its skill or a license; an add-on pack needs only its skill. `pack` first writes each file's sha256 into `blueprint.json` when a file changed, then runs the lint and refuses a pack with a finding. It writes `~/packs/research-1.0.0.stratum-pack.zip` and `~/packs/research-1.0.0.sha256`. The same folder always gives the same bytes, so the sha256 only changes when the pack does. Send both files; the receiver installs the zip as above. For a new version, raise `version` in `blueprint.json` and pack again.

Your own skills (`AI-Agent/skills/<yours>/`) and scripts (`AI-Agent/scripts/<yours>.py`) are yours too: the commit hook counts only the skills and scripts the release lists, so adding one does not block a commit.

## 10. Repositories inside the vault

A folder that holds a `.stratum-project` file is a project repository: it has its own git, and the vault's tools skip it. `AI-Agent/scripts/project_repo.py` makes one (`new`), clones one (`clone`) or turns a folder into one (`adopt`). Repositories can sit inside each other: your vault, a second Stratum copy inside it, and a code project inside that copy. The marker file holds a few `key: value` lines, all optional but `name`:

```text
name: my-site
visibility: private
remotes: git@github.com:me/my-site.git, https://git.example.org/me/my-site.git
level: 3
```

`visibility` is `private`, `shared` or `public`. `remotes` is a comma-separated list. `level` is 1 for your vault, 2 for a Stratum copy and 3 for a code project. A comment starts with `#`, on a line of its own or after a value with a space before it; a `#` with no space before it, as in a URL, stays part of the value. The nearest marker above a file decides for it. Your vault may hold one at its root, for example to list the remotes it may be pushed to.

These guards keep each level's work in its own repository. Each one only warns until you switch it to `block` in `AI-Agent/owner.md`, except the first two rows. Without a line, the first refuses a new project and warns about a name, and the second refuses:

| Guard | What it reports | Switch line in `AI-Agent/owner.md` |
| :--- | :--- | :--- |
| Names and new projects (pre-commit) | a new file or folder name with a non-English character, a new project that matches no accepted template; it also warns about a new top-level entry, a project folder outside the template and a `-vN` name | no line: a name warns, a project is refused, and a project folder needs an English name; `- folder_check: block` refuses both, `warn` only warns, `off` turns it off |
| Hidden notes (pre-commit) | a `.gitignore` that newly hides a note in `00-Inbox/` to `04-Archive/`: its name would still go up; use `privacy: local` | `- hidden_note_check: block` (or `warn`, `off`) |
| Commit (pre-commit) | a staged nested repository (gitlink), a staged file of a project repository, a commit started inside a project whose `.git` is missing | `- project_stage_check: warn` (or `block`, `off`) |
| Push (pre-push) | a push to a remote that is not on the `remotes:` line of the marker at the repository's root | `- project_push_guard: warn` |
| Another level's `VAULT` | a script started with `VAULT` set to the vault above or below its own copy | `- vault_override_guard: warn` |
| Agent commands | a git command of an agent that reaches another repository, `git clean` forced twice, `git add -A` over a child repository that is not ignored | `- repo_guard: warn` (or `STRATUM_REPO_GUARD`) |

Useful commands:

```sh
.venv/bin/python AI-Agent/scripts/project_repo.py ignore    # put every project folder of this level into its own .gitignore block
.venv/bin/python AI-Agent/scripts/project_repo.py doctor    # nested repositories without a marker, missing ignore lines, a project opened as its own Obsidian vault
```

If you mean to run a script on another level, set `STRATUM_ALLOW_VAULT_OVERRIDE=1` with `VAULT`. To give an agent one home repository, start it from that repository: with the agent's pre-tool hook, run `AI-Agent/scripts/repo_guard.py hook` for each shell command. Without one, start it through a launcher in `AI-Agent/agent-shims/` (`omp-guarded`, or the file named for your agent), which puts a `git` that runs the guard first on its `PATH`.

Each level has its own `AGENTS.md`. The vault's tells an agent to edit and commit only in the repository its session started in. When you ask for a change in another repository, the agent names that repository and asks you to start a session there. `project_repo.py new` writes the same rule into the new project's own `AGENTS.md`, with a list of the installed packs' skills. `project_repo.py clone` of a repository that has no `AGENTS.md` prints a suggested text and writes nothing: one member saves it in the shared repository.

## 11. Sharing a vault with a team

A team shares one vault in one private GitHub repository. Each member works on their own branch. The lead creates `main` once, and after that nobody pushes to it.

### Setting up the team vault

1. **The lead turns team mode on, then creates `main`.** Do this once, in this order:
   - Make an empty private repository on GitHub, without a README, and run `sh setup.sh --backup-remote <address>` in your vault (Windows: `.\setup.cmd`, same argument). Setup then prints two commands that finish the backup. For a team, do not run them: the push of `main` below is the first upload.
   - Run `AI-Agent/vault-python AI-Agent/scripts/team_mode.py enable --lead <your GitHub user>`. It edits `AI-Agent/owner.md`, which is a rule file, so only the lead runs it. It sets `team mode: yes`, takes `AI-Agent/last-runs.md` and `AI-Agent/state/injection-log.jsonl` out of git (they describe one machine; the files stay on disk), and creates your `AI-Agent/owner.local.md`. It also writes your GitHub user into that file, so the hook knows you are the lead.
   - If `enable` prints a line that names `who_changed.py --identity`, [settle the name in your versions](#who-changed-a-file) first. Then this commit already carries your account.
   - Commit the change with the line that `enable` prints.
   - Push that commit as `main` with `git push origin HEAD:main`, before anyone pushes a member branch, so that GitHub makes `main` the default branch. The push hook lets the lead create `main` once. If a member branch reached the repository first, also set `main` as the default branch in the repository's settings on GitHub.

   `team_mode.py status` shows the state. If the team's repository already has a `main`, the commit that turns team mode on goes through your own pull request, and the members pull after it is merged.
2. **Each member installs by clone, not by zip.** Clone the team's repository and run `sh setup.sh` (on Windows `.\setup.cmd`). `setup.sh` ends with a warning if the commit check is off, which happens when another git setting overrides `core.hooksPath`.

### Working in the team vault

3. **Each member keeps personal answers local.** Name, reply language, humanizer, GitHub user, and whether [your versions carry your GitHub account](#who-changed-a-file) live in `AI-Agent/owner.local.md`, which git ignores. In the first session the agent asks for them and writes them there. The team's own settings stay in `AI-Agent/owner.md`.
4. **Work on your branch.** Commit, then `git push origin HEAD:member/<your GitHub user>` (spelled as your branch is on GitHub; in lower case if it is new), and open a pull request into `main`. The agent does the same with «push without asking: yes». The pre-push hook refuses a push to `main` or `master` and names your branch. At your first push from `main` the hook writes one git setting in your clone. After it a plain `git push`, and the Obsidian backup, go to your branch.

   In a git worktree, run setup once before you commit there: a new worktree has no `.venv`, and the commit check needs one. A plain `git push` from it still sends `main`, and the hook says that the branch you are on was not pushed. Push that branch with `git push origin <your branch>`. The command at the start of this step would put it on your member branch instead.
5. **The lead owns the rule files:** `AGENTS.md`, `AI-Agent/owner.md`, `AI-Agent/rules.md`, `AI-Agent/team-mode.md`, `AI-Agent/skills/` and `.github/`. A commit by anyone else that touches them prints a warning. Agents also ask before they delete or move a colleague's note, and they stop at a merge conflict under `AI-Agent/` instead of taking one side.
6. **The lead checks `main` at the start of each session.** The start routine runs `AI-Agent/scripts/team_watch.py` for the lead. It reads the new commits on `origin/main`, and for each one reports an audit error in a changed file (a credential is named and never printed), a rule file changed by anyone but the lead, and a push that came without a pull request. The author is the pull request's author, read through `gh`; without `gh` the author shows as unknown and the other checks still run. A finding stays in the report until `team_watch.py --issue` has put it into one GitHub issue. The agent shows you the report and asks before it opens the issue, and nothing is reverted by itself. On a repository that has no `main` yet, the check says so and prints the command for the lead.

**What this does not stop.** `git push --no-verify`, the GitHub web editor and a phone skip the hook, so a push to `main` can still happen from them. The lead's check finds those afterwards (step 6). GitHub's CODEOWNERS file is documentation only on a free private repository, because the rule that enforces it needs a paid plan, so this release ships none.

### Who changed a file

This is for a team's vault. In a vault of one person the command says so in one line and does nothing.

Ask your agent «Who changed this note?», or run `AI-Agent/vault-python AI-Agent/scripts/who_changed.py <file>`. You get the last ten saved versions of the file, newest first: who, when, how many lines were added and removed, and the message. The changed lines of the newest version stand below them, and `--change 2` shows those of the one before. The command reads the history on this computer, changes nothing and asks no network.

- **Whose name it is.** A version saved on a computer carries the name and the address that git had there. A version that GitHub makes, such as the merge of a pull request, carries the profile name and an address of the account that pressed the button. If the address is GitHub's private one for an account, you see that account, such as `@sam`. Otherwise you see the typed name and the words «no GitHub account in the address». What an agent changes is saved under the name of the member whose git it uses.
- **What the name does not prove.** Anyone can type any name and address into git, and the command repeats what the version says. With `--github` it asks GitHub which account it ties each version to, but GitHub goes by the address too. A login that GitHub checked stands in the pull request and in the repository's activity view.
- **One question, when a member joins.** Setup gives a git without a name the neutral «Stratum user». Before a member's first version is saved, the agent runs `who_changed.py --identity`. If something is to be mended, it asks once: «Should your versions carry your GitHub account @sam?», with the login that it found. On a yes it runs the commands that were printed. On a no, or without an answer, the versions you save here carry no account and the agent does not ask again. A pull request that you merge on GitHub still names your account. The answer, `yes` or `no`, stands as `identity_check` beside your other personal answers (step 3). To change a no, write `yes` there, run `--identity` again and run the commands that it prints.
- **A fault is named once.** If a save would carry only the neutral name, the example from the help text, no name or address, or another login than yours, the commit check prints one line and the save goes on. The same fault is not named at a save again, and a backup by the Obsidian Git plugin prints nothing. To see it again, run `sh setup.sh --check` (Windows: `.\setup.cmd`, same argument) or `--identity`.
- **To set the account yourself.** With GitHub's program `gh` logged in, `--identity` prints the commands with your login and GitHub's private address for it. Without `gh`, copy that address from GitHub, Settings, Emails, and run `sh setup.sh --git-name "<your login>" --git-email <that address>` (Windows: `.\setup.cmd`, same arguments). Both set it for this vault only. The address goes up with every version, a private one too.
- **A team that is not on github.com** has no account to show. Each member sets a name and an address by hand with the same two arguments of setup. Whoever does not may stay «Stratum user», like every other member who did not.
- **Earlier versions keep the name they had,** also those from before the vault became a team's. Only new ones carry the account.
- **Merge a pull request with «Create a merge commit».** A squash makes one version out of all of them, and the authors of the single changes are lost. GitHub writes an address of your account into the merge, and everyone who can read the repository can see it. To keep yours private, do this in order. Turn on «Keep my email addresses private» in GitHub, Settings, Emails. Copy the private address from there and give it to git on every computer where you save (see «To set the account yourself»). Only then, if you want it, turn on «Block command line pushes that expose my email»: with it GitHub refuses a push, your backup too, while git still uses the old address (GH007).
