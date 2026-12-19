# Getting started

A first-run walkthrough. The first part, «Your first ten minutes», is what you will see, in plain words, from installing to undoing. «The details» after it are for your agent; you can skip them.

## Your first ten minutes

You talk to your agent; it does the rest. Below is a short first session, from your side of the chat. Your agent's words will differ; what it does should not.

**0. Install.** If you have not yet, paste this to your agent: «Install Stratum from https://github.com/Saud-Zaid/Stratum by following its Quickstart». It makes a new folder named `stratum`, outside any vault you already have, and tells you where. Stratum calls this folder the vault. It needs Git, the free tool that keeps the saved versions; ask the agent to tell you before it installs anything. Git is widely used free software; saying yes is safe. Linux and macOS are supported; Windows is experimental in this beta.

**1. Open your agent in the Stratum folder.** Start a new session of Claude Code, Cursor or Gemini CLI in the `stratum` folder. If you use Obsidian, also open the folder there as a new vault (*Open folder as vault*); your old vault, its plugins and settings stay as they were. Say:

> Read AGENTS.md and get started.

`AGENTS.md` is the rule file for your agent inside the folder; you never need to open it. The agent checks the folder, then asks a few questions before anything else: what to call you, which language to reply in, and where to back up. For the backup, answer «none» and your notes and their saved versions stay only on your computer, as safe as any other file there: if the computer is lost, so are they. Or name a private online repository (for example a private GitHub repository) if you want a copy elsewhere. It writes your answers into `AI-Agent/owner.md`, so it asks once.

**2. Bring in some notes.** Copy a few Markdown (`.md`) notes into the folder, for example into a new folder `my-notes`. Copy, do not move: your originals stay where they were. Start with a few; with hundreds, sort one folder at a time. Say:

> Sort my-notes into the vault folders. Show me the plan first.

The agent lists where each note would go: a plan in `01-Projects` (work with an end), a health note in `02-Areas` (parts of your life you keep up), a recipe in `03-Resources` (reference), last year's journal in `04-Archive` (done). This split is called PARA. It moves nothing until you say yes. When you agree, it moves the notes and saves a version. It also adds a few lines at the top of each note, between two `---` lines: its title, its type and its dates. Your own text is not changed. (Obsidian shows these lines as Properties.)

**3. Look at the result.** Open the folders in any editor, or ask:

> What did you change, note by note?

In the project's own test, 12 messy notes were sorted this way, every word was kept and no link broke.

**4. Undo, if you do not like it.** Say:

> Undo the sort.

The agent undoes that one task, and the notes are back in `my-notes`, as they were. What you did after it stays; if a later change touched the same note, the agent tells you. The same works for one note, deleted by you or by the agent: «Bring back the note about watering that was deleted yesterday.» Every saved version stays, weeks later too. The versions live in a hidden `.git` folder inside `stratum`. Leave it in place: if it is deleted, your notes stay, but the old versions are gone. A note you did not change takes no new space.

**5. When the check stops a save.** Before every save, a check looks at your notes: a link between notes (`[[like this]]`) that points nowhere, a note without its top lines (the sort adds them, so sorted notes pass), a password or key pasted into a note, which should never go into the saved versions. If it finds one, the save waits, nothing is lost, and the message names the note. Your agent fixes it and saves again, or tells you what it needs from you. You do not need to read the message yourself.

After that, keep asking in plain words: «Add a note: …», «What am I working on?», «Find my notes about the garden», «Archive the Q2 report». Each task ends with a saved version you can undo.

**Good to know.**

- **Privacy.** Stratum itself sends none of your notes anywhere. The notes you ask your agent to work on are sent to its AI provider, as with any file you open with that agent, and that counts toward your agent's usage like any other task.
- **Leaving.** Your notes are plain Markdown files. To move them into another vault or app, copy them out, or ask «Copy all my notes into one folder». To remove Stratum, copy your notes out and delete the `stratum` folder.
- **What it sorts.** This beta is built for Markdown (`.md`) notes. If you copy in images or other files, ask the agent to keep them next to the notes that use them. Plain-text (`.txt`) notes are planned for a later release.

## The details

Everything below is for your agent, or for you when you want the details. You can skip it.

## 1. Open the vault

The repository **is** the vault; there is nothing to import. Without Obsidian, skip items 2, 3 and 5 of this list. In order:

1. Clone the repository and run the setup script for your system (see the README), or install from a release zip (below).
2. In Obsidian **1.15.1 or newer** choose *Open folder as vault* and select the cloned folder. Do not clone it inside another vault.
3. When Obsidian asks, turn community plugins on.
4. Setup has installed the plugins already. Plugin code is not stored in the repository: `AI-Agent/scripts/install_plugins.py` downloads it over HTTPS from the allowed hosts and verifies every file's SHA-256 against `.obsidian/plugins.lock.json`. A plugin it cannot fetch (offline, or removed upstream) is left out whole, setup still finishes, and it prints one line per missing plugin, for example `retry: AI-Agent/vault-python AI-Agent/scripts/install_plugins.py --only dataview`. Run each such line when you are online. `.venv/bin/python AI-Agent/scripts/install_plugins.py --check` verifies the installed files without downloading.
5. Reload Obsidian (command palette, *Reload app without saving*) so the plugins load. Until step 4, the plugin list in Obsidian shows plugins that are enabled but not installed; that is expected.

Your existing notes are not touched. To bring them in, copy them into `00-Inbox/` and process them from there.

Windows support is experimental in this beta: the setup scripts and the whole test suite pass on Windows in the project's CI, but they have not been tried by hand on Windows hardware. Linux and macOS are the supported systems for now. On Windows replace `.venv/bin/python` with `.venv\Scripts\python.exe` and `.venv/bin/stratum-state` with `.venv\Scripts\stratum-state.exe` in the commands of this guide. Windows on ARM (`win_arm64`) is not supported yet: the pinned `tiktoken` release has no wheel for it, so the install would try to build it from source.

### Installing from the release zip

Download `full.zip` from the project's release page. It unpacks into one folder, `stratum-<version>/`; that folder is the vault. Unpack it outside any other vault: the outer vault's audit would check every note of the new one and block its commits. From a terminal in it:

```sh
git init
git add -A
git commit -m "Stratum as installed"
sh setup.sh            # Windows: setup.ps1
```

If `git commit` stops with «Please tell me who you are», git has no name and email for you yet: run the two `git config --global` lines it prints, with your own name and email, then commit again. Commit before you run anything else: some tests need a first commit.

Run setup with `sh setup.sh`, not `./setup.sh`. An unzip tool that drops file modes leaves the scripts without their executable bit, and git silently skips a hook that is not executable. Setup gives `.githooks/pre-commit`, `AI-Agent/vault-python` and itself their bits back. Those three files then show as changed in `git status` (a mode change only); your next commit records it.

Offline, run the tests through the wrapper, which points them at the tokenizer vocabulary setup fetched: `AI-Agent/vault-python AI-Agent/scripts/run_tests.py` (or set `TIKTOKEN_CACHE_DIR` yourself). The first setup downloads Python and the packages, so it needs the network; later runs work offline.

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

The first time an agent opens the vault, it reads `AI-Agent/owner.md`. Each setting there that says `(ask)` is a question for you. The agent asks all of them before it does anything else, writes your answers in place of `(ask)`, and commits the file through the hook. To change an answer later, edit its line and commit.

| Question | Why it matters |
| :--- | :--- |
| `name` | What the agent calls you. Nothing else depends on it. |
| `reply language`, with its dialect | Every reply comes in this language, even a short technical one. Add a dialect if you want one, for example «Arabic, Najdi dialect». Agent files stay in English. |
| `humanizer` (yes or no) | With `yes`, agents check what they write for you against `AI-Agent/skills/humanizer/SKILL.md`, in your reply language and dialect, so it reads as written by a person and keeps every fact. With `no`, or without the line, they do not load it. |
| `file language` | The language of notes written for you. Files written for agents stay in English, and new file names are English either way. |
| `push without asking` (yes or no) | With `yes`, the agent commits and pushes after each task that changed a file, without asking. With `no`, it commits and asks before it pushes. Work that is not pushed has no backup. |
| `backup remote` | The private repository your vault pushes to, or `none`. Your notes go there, so keep it private. While `push without asking` is `yes` and the vault has no remote, `.venv/bin/stratum-state` and `.venv/bin/python AI-Agent/scripts/project_repo.py doctor` print a warning. To clear it, add the remote (`git remote add origin <url>`) or answer `no`. |
| `employer systems` | Systems that hold your employer's data, or `none`. No agent writes to them on its own: it prepares the change and how to undo it, and you carry it out. |

Two settings come answered: `update check` is `yes` (see «The update check» in section 8) and `web fetcher` is `none`. Change them the same way.

## 6. Commit

```sh
git add -A
git commit -m "first note"
```

The pre-commit hook runs the audit and the tests of the files you staged. If it blocks, the message says which note or test to fix.

## 7. Syncing the vault between devices

The decision ledger is a folder of text files, `AI-Agent/state/ledger/`, with one file per person and device, so Git merges the rows that two devices wrote with no conflict. `decision-ledger.sqlite3` and `operations.sqlite3` are local caches that each device rebuilds; Git does not track them. A `social-ledger.sqlite3`, if you have one, is still a binary file tracked by Git: two devices that both write to it and then sync (for example with the Obsidian Git plugin) produce a conflict that cannot be merged automatically, so for it work on one device at a time, or sync only after the other device has committed and pushed.

**After updating from a release that kept the ledger in `decision-ledger.sqlite3`.** The first session moves the old ledger rows to `AI-Agent/state/ledger/legacy.jsonl` on its own. `state.py` then asks you to run `AI-Agent/vault-python AI-Agent/scripts/ledger_migrate.py --untrack` once and commit, which takes the two SQLite files out of Git and keeps them on disk. On a device that then pulls that commit, Git removes the two files from the disk, and the next session rebuilds the ledger cache from the text files.

If a link-repair plugin leaves a `consistency-report.md` in the vault root, delete it before committing: it has no frontmatter and the commit gate blocks it.

## 8. Updating to a new release

An update replaces the framework files you have not changed, merges the ones you have, and keeps your notes. A release can also carry note migrations: small changes that only add lines to your notes (for example a new frontmatter key). Nothing is written before the whole plan is known, and a migration that would remove or change a line in any note stops the update with nothing written. To hear of a new release, choose **Watch → Custom → Releases** on the project's GitHub page.

1. Close Obsidian and pause phone sync (Obsidian Sync, iCloud, Syncthing) until the update ends, or a synced device may write the old notes back.
2. Commit or set aside your own work, so `git status` is clean and you can see what the update changed.
3. From the vault folder, look at the plan first. It writes nothing and lists the files it would change, the notes a migration would change (with the diff), and the notes it skips and why:

   ```sh
   .venv/bin/python AI-Agent/scripts/upgrade_core.py --from <release.zip or folder> --dry-run
   ```

4. Run the update: the same command without `--dry-run`. Before the first write it saves what it will change in `.vault-release/backups/`.
5. Run setup once more: `sh setup.sh` (Windows: `setup.ps1`). It brings `.venv` in step with the new lock and gives the hook its executable bit back if an earlier unzip left it at 0644; an update does not rewrite a hook that did not change.
6. To check later whether notes still have a migration to apply (for example after an update made by an older copy of `upgrade_core.py`): `.venv/bin/python AI-Agent/scripts/note_migrate.py --check`. Run the new release's `upgrade_core.py` again to apply them.

**The update check.** At the start of a session your agent runs `.venv/bin/python AI-Agent/scripts/update_check.py` (step 2 of `AGENTS.md`). At most once a day it reads the project's releases feed on GitHub; when a newer release is published it prints an `UPDATE` block, and the agent asks you whether to update. It offers only the newest release. It sends nothing about your vault, and when the network is down it stays silent.

- **No:** the agent runs `update_check.py --refuse <version>`. That version is not offered again; a newer one will be.
- **Yes:** do steps 1 and 2 above first. The agent runs `update_check.py --update <version> --dry-run` to show you the plan, then `update_check.py --update <version>`: it reads the release's `SHA256SUMS` and runs this vault's `upgrade_core.py` on the release's `full.zip` with that checksum. Then run setup once more (step 5).
- **Off:** set the `update check` line of `AI-Agent/owner.md` to `no`. That line is the only off switch; no environment variable turns the check off. The check is also silent in a vault without a `VERSION` file.

**After a conflict on `AGENTS.md`.** A vault installed from a zip has no record of the files it started from, so its first update reports every framework file you edited as a conflict: it keeps your file and puts the release's copy in `.vault-release/conflicts/`. For `AGENTS.md`, keep your line and add the release's new list items by hand from that copy (1.0.0-beta.8 adds item 5, read `AI-Agent/owner.md`, and item 6, the update check).

**Updating from 1.0.0-beta.6.** Run beta.6's update with the vault's own Python, exactly as above: `.venv/bin/python AI-Agent/scripts/upgrade_core.py --from <full.zip> --yes` (Windows: `.venv\Scripts\python.exe`). Run with a bare `python3`, beta.6's check after the update cannot load its libraries and prints «verify FAILED» although the update was applied. If you saw that line, run `.venv/bin/stratum-audit --ratchet`: `GATE CLEAR` means there is nothing to restore.

**Undoing an update.** An update that changes notes makes two backups: one of the framework files, then one of the notes. It prints the two restore commands with the real backup names. Run them from the vault folder, each once, in this order:

```sh
.venv/bin/python AI-Agent/scripts/restore_pre_upgrade.py
.venv/bin/python AI-Agent/scripts/restore_pre_upgrade.py --from .vault-release/backups/<the framework backup>.zip
```

The first command restores the newest backup, the notes. Running that same command a second time restores the notes again; **it does not undo the framework**. Only the second command, which names the framework backup, does. Do not run the first command again after the second: it would put the new release's `.vault-release/installed.json` back over the restored framework. `restore_pre_upgrade.py --list` shows the backups, oldest first.

**The ledger and the undo.** The update that moves the ledger to JSONL is undone with the ledger: the restore rebuilds the two SQLite files and moves `AI-Agent/state/ledger/` to `.vault-release/undone-ledger/`. The rows you wrote since the update stay in that folder. If you already ran `ledger_migrate.py --untrack` and committed, the restore stops before it changes anything and prints one command, `git revert --no-edit <commit>`. Run it in a tree with no uncommitted changes, then run the restore again.

On a vault installed from a zip, an undone update cannot be installed again: the undo leaves the release's `.vault-release/installed.json` behind (`git status` shows it as untracked), so the same update then says «nothing to do». This is a known problem, to be fixed in a later release.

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

These guards keep each level's work in its own repository. Each one only warns until you switch it to `block` in `AI-Agent/owner.md`:

| Guard | What it reports | Switch line in `AI-Agent/owner.md` |
| :--- | :--- | :--- |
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

A team shares one vault in one private GitHub repository. Each member works on their own branch, and nobody pushes to `main`.

1. **Install by clone, not by zip.** The lead creates the private repository and pushes the vault to it. Each member clones that repository and runs `setup.sh` (or `setup.ps1` on Windows). `setup.sh` ends with a warning if the commit check is off, which happens when another git setting overrides `core.hooksPath`.
2. **The lead turns team mode on, once.** Run `AI-Agent/vault-python AI-Agent/scripts/team_mode.py enable --lead <your GitHub user>`. It edits `AI-Agent/owner.md`, which is a rule file, so only the lead runs it. It sets `team mode: yes`, takes `AI-Agent/last-runs.md` and `AI-Agent/state/injection-log.jsonl` out of git (they describe one machine; the files stay on disk), and creates your `AI-Agent/owner.local.md`. Commit and push the result; each member pulls it. `team_mode.py status` shows the state.
3. **Each member keeps personal answers local.** Name, reply language, humanizer and GitHub user live in `AI-Agent/owner.local.md`, which git ignores. In the first session the agent asks for them and writes them there. The team's own settings stay in `AI-Agent/owner.md`.
4. **Work on your branch.** Commit, then `git push origin HEAD:member/<your GitHub user>`, and open a pull request into `main`. The agent does the same with «push without asking: yes». The pre-push hook refuses a push to `main` or `master` and names your branch.
5. **The lead owns the rule files:** `AGENTS.md`, `AI-Agent/owner.md`, `AI-Agent/rules.md`, `AI-Agent/team-mode.md`, `AI-Agent/skills/` and `.github/`. A commit by anyone else that touches them prints a warning. Agents also ask before they delete or move a colleague's note, and they stop at a merge conflict under `AI-Agent/` instead of taking one side.
6. **The lead checks `main` at the start of each session.** The start routine runs `AI-Agent/scripts/team_watch.py` for the lead. It reads the new commits on `origin/main`, and for each one reports an audit error in a changed file (a credential is named and never printed), a rule file changed by anyone but the lead, and a push that came without a pull request. The author is the pull request's author, read through `gh`; without `gh` the author shows as unknown and the other checks still run. A finding stays in the report until `team_watch.py --issue` has put it into one GitHub issue. The agent shows you the report and asks before it opens the issue, and nothing is reverted by itself.

**What this does not stop.** `git push --no-verify`, the GitHub web editor and a phone skip the hook, so a push to `main` can still happen from them. The lead's check finds those afterwards (step 6). GitHub's CODEOWNERS file is documentation only on a free private repository, because the rule that enforces it needs a paid plan, so this release ships none.
