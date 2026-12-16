# Getting started

A first-run walkthrough. It assumes you finished the Quickstart in [README.md](README.md).

## 1. Open the vault

The repository **is** the vault; there is nothing to import. In order:

1. Clone the repository and run the setup script for your system (see the README), or install from a release zip (below).
2. In Obsidian **1.15.1 or newer** choose *Open folder as vault* and select the cloned folder. Do not clone it inside another vault.
3. When Obsidian asks, turn community plugins on.
4. Setup has installed the plugins already. Plugin code is not stored in the repository: `AI-Agent/scripts/install_plugins.py` downloads it over HTTPS from the allowed hosts and verifies every file's SHA-256 against `.obsidian/plugins.lock.json`. A plugin it cannot fetch (offline, or removed upstream) is left out whole, setup still finishes, and it prints one line per missing plugin, for example `retry: AI-Agent/vault-python AI-Agent/scripts/install_plugins.py --only dataview`. Run each such line when you are online. `.venv/bin/python AI-Agent/scripts/install_plugins.py --check` verifies the installed files without downloading.
5. Reload Obsidian (command palette, *Reload app without saving*) so the plugins load. Until step 4, the plugin list in Obsidian shows plugins that are enabled but not installed; that is expected.

Your existing notes are not touched. To bring them in, copy them into `00-Inbox/` and process them from there.

Windows support is experimental in this beta: the setup scripts and the whole test suite pass on Windows in the project's CI, but they have not been tried by hand on Windows hardware. Linux and macOS are the supported systems for now. On Windows replace `.venv/bin/python` with `.venv\Scripts\python.exe` and `.venv/bin/stratum-state` with `.venv\Scripts\stratum-state.exe` in the commands of this guide. Windows on ARM (`win_arm64`) is not supported yet: the pinned `tiktoken` release has no wheel for it, so the install would try to build it from source.

### Installing from the release zip

Download `full.zip` from the project's release page. It unpacks into one folder, `stratum-<version>/`; that folder is the vault. From a terminal in it:

```sh
git init
git add -A
git commit -m "Stratum as installed"
sh setup.sh            # Windows: setup.ps1
```

Commit before you run anything else: some tests need a first commit. Run setup with `sh setup.sh`, not `./setup.sh`: an unzip tool that drops file modes leaves the scripts without their executable bit, and setup gives `.githooks/pre-commit`, `AI-Agent/vault-python` and itself their bits back (git skips a hook that is not executable without a word). Those three files then show as changed in `git status` (a mode change only); your next commit records it. Offline, run the tests through the wrapper, which points them at the tokenizer vocabulary setup fetched: `AI-Agent/vault-python AI-Agent/scripts/run_tests.py` (or set `TIKTOKEN_CACHE_DIR` yourself).

## 2. Check the state

```sh
.venv/bin/stratum-state
.venv/bin/stratum-audit --ratchet
```

`GATE CLEAR` means the vault is consistent. A blocking error stops commits until you fix it, so fix the note it names.

## 3. Capture your first note

Press the QuickAdd shortcut for a Fleeting note (it lands in `00-Inbox/`). Capture first; classify later, when you process the inbox ([guide](03-Resources/Second-Brain-User-Guide.md)).

## 4. See active work

`Active-Work.base` is an Obsidian Bases view of the projects with `status: active`; `Dashboard.md` shows the same with Dataview. You can also query from a terminal with the Obsidian CLI (1.13.7 or newer):

```sh
obsidian base:query format=json
```

## 5. Work with an agent

Open the repository with your agent and tell it to read `AGENTS.md`. Ask it to run `.venv/bin/stratum-state` first. To let an MCP client reach the vault, run `.venv/bin/python AI-Agent/scripts/enable_mcp.py`; it turns on the connector plugin, writes a local `.mcp.json` (owner-readable only) for a `streamable-http` server on `127.0.0.1`, and keeps the plugin's own settings in step. Turn it off the same way.

## 6. Commit

```sh
git add -A
git commit -m "first note"
```

The pre-commit hook runs the audit and the tests of the files you staged. If it blocks, the message says which note or test to fix.

## 7. Syncing the vault between devices

The ledgers in `AI-Agent/state/` (`decision-ledger.sqlite3`, `operations.sqlite3`, `social-ledger.sqlite3`) are binary SQLite files tracked by Git. Two devices that both write to them and then sync (for example with the Obsidian Git plugin) produce a conflict that cannot be merged automatically. Work on one device at a time, or sync only after the other device has committed and pushed.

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

**The update check.** At the start of a session your agent runs `.venv/bin/python AI-Agent/scripts/update_check.py` (step 6 of `AGENTS.md`). At most once a day it reads the project's releases feed on GitHub; when a newer release is published it prints an `UPDATE` block, and the agent asks you whether to update. It offers only the newest release. It sends nothing about your vault, and when the network is down it stays silent.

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

On a vault installed from a zip, an undone update cannot be installed again: the undo leaves the release's `.vault-release/installed.json` behind (`git status` shows it as untracked), so the same update then says «nothing to do». This is a known problem, to be fixed in a later release.
