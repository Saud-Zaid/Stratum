# Changelog

All notable changes to this project are documented in this file. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0-beta.18] - 2027-01-02

### Changed
- **Saving a note starts fewer programs.** The checks that run on a save now share one Python process and ask git once for what they all need. No check was removed.
- The map of your folders that an agent reads at the start of a session is built by reading each folder once, and the longer it took before, the more you gain.
- The check keeps three of its answers between runs and counts them again when anything that decides them changes.
- The scripts that walk your vault no longer enter the worktrees under `.claude/worktrees`, `.venv`, `.vault-release`, `node_modules`, or a `.trash` or `.obsidian` folder inside another folder. A note in one of them is no longer checked or listed.

## [1.0.0-beta.17] - 2026-12-27

### Added
- **Bring what your old Claude chats were about into your vault.** Say «Bring my old chats», and your agent gives you a text to paste in the Claude app. Claude searches its chats and writes a summary of each, with its memory and your instructions, and a script puts them into notes. You see the list first, and nothing is written before your yes.
- The script takes out the keys that it recognises, and refuses when others can read your backup. A team's vault asks twice. «Take my old chats out» removes the notes that you did not change.
- These are summaries that Claude writes, not copies of the chats, and some may be missing. It needs a paid Claude plan with «Search and reference chats». It was tried with Claude Code only, not with Antigravity or another agent.
- Not tried: the wording that asks a project for its own memory only, and the offer in the first session with a model.
- Not there yet: whole chats from an export, ChatGPT and other services, and the files you uploaded.

### Fixed
- In a team's vault the agent, the guide and the printed command name your member branch as it is spelled on GitHub. Before, the text said lower case, and one person could get two branches, `member/Ann-Lee` and `member/ann-lee`.
- The release build no longer stops on a file of an installed vault in which only the end changed, such as a plugin's settings that Obsidian saved without the last newline.

## [1.0.0-beta.16] - 2026-12-26

### Added
- **In a team's vault you can ask who changed a note.** `who_changed.py <file>`, or «Who changed this note?» to your agent, lists the saved versions of a file: who, when, how many lines, and the message. It reads the history on your computer. A vault of one person is not asked anything new.
- When a member joins, the first session asks three questions, among them the GitHub user name, and says that what is saved goes to the team's repository.
- The agent also asks once, before the member's first saved version, whether the versions should carry their GitHub account. On a no, the versions saved on their computer carry none.

### Fixed
- In team mode a push to `member/none` or `member/(ask)` is refused: two members without a user name would have shared one branch.
- The guide no longer says that every version carries the name git had on your computer: a merge made on GitHub carries your account's name and an address of the account.
- The guide says what to do when GitHub refuses an upload with «GH007», and `who_changed.py --identity` prints the commands for it in a team's vault.

## [1.0.0-beta.15] - 2026-12-25

### Added
- **A backup on GitHub or on a disk, set up after your yes.** Setup first shows what it would make and upload, and does nothing until you run the printed command. A check reads the backup back and says whether it lacks a save. No GitHub account is needed to use Stratum.
- A commit whose message names an AI tool as co-author is refused.
- The session start says when saved work is not in your backup yet.

### Changed
- `report_issue.py` takes more out of a problem report: a path that begins with a variable such as `%TEMP%`, `$TMPDIR` or `%OneDrive%`, a home folder written as `~name/`, and a password in a sentence with `:` or `=` before it. Where it cannot tell the end, the rest of the line goes too. `docs/report-a-problem.md` lists what can still stay.
- **Saving your own notes takes seconds.** A save that holds only your notes runs the vault's check and none of the release's tests.
- Setup says what it is going to download, and from where, before the first download.
- The settings of an Obsidian plugin that you install are no longer backed up, because many plugins keep a key there as plain text. Set the plugin up again on another device.

### Fixed
- When the folder of one of the release's skills, or one of its scripts, is missing, the audit names it and gives the `git checkout` command that brings it back. Before, it stopped every save with the advice to update the map, which was wrong there.
- The runner of the test suites hands them no `GIT_` variable of the hook. Before, a suite could write to the vault's git during a save, for example set `core.bare`.
- `privacy_local.py` holds a local file in more cases after a move, a rename or a copy by hand: when it comes back at a later backup, when it is moved over an ordinary file, and when its lines go into a new note. The word of `unset` follows the file. A listed file stays local without `.git/stratum-local/state.json`, and a state file of a wrong form stops the save and the push.
- Backup, swap and lock files beside a local file stay out of the backup, and a sync program's «conflict» copy is held.
- `consumer_suites.py` runs the suites of a file that a save deletes, and a red one names the `git checkout` command that brings the file back.
- After an update, a hook that you edited no longer stops your save.
- Two programs that write one of Stratum's logs at the same time no longer lose lines.

### Security
- When the save finds something that looks like a key in a plugin's settings that git still holds, it names the file and the field and gives the command that keeps the file on this machine. That save still holds the key.
- Each file that you keep on this computer with `privacy_local.py add` now has dated copies, ten for each file, and `restore-copy` puts the newest back. A file over 5 MB has none.

## [1.0.0-beta.14] - 2026-12-25

### Added
- `report_issue.py` writes a problem report for you: say «Report this problem to Stratum» to your agent, or run `AI-Agent/vault-python AI-Agent/scripts/report_issue.py --what "The save stopped"`. It takes out the names of your notes, your name, email addresses, paths outside Stratum and anything that looks like a key, and shows you the whole report. It can miss something in your own words, so read it before you say yes. A sent report is a public issue under your GitHub account. `docs/report-a-problem.md` explains it.
- `docs/remove-stratum.md` says how to stop using Stratum and keep your notes, and `docs/supported-systems.md` lists the systems it was tested on.
- A person note can carry `aliases` for the person's name in another language or spelling, so that search and Obsidian's link picker find the note by it. The agent's writing skill tells it to put the other names there and to look for them before it makes a new note.

### Changed
- You no longer set Stratum up in a terminal. Open the folder in your agent and say «Read AGENTS.md and get started»: the agent sets the folder up and asks two questions, what to call you and which language to answer in; «default» answers both. If git is missing, the agent gives you one line to paste into a terminal. The other settings in `AI-Agent/owner.md` come with a value, and an update keeps the answers you gave. Where git has no name or email for you, setup fills in a neutral one for this folder only. The daily look for a new version waits until both questions are answered.
- GitHub's *Download ZIP* works as well as `full.zip` and a clone. In a clone, setup renames the public repository to `upstream`, which takes no push. On Windows, `setup.sh` in Git Bash stops and names `./setup.cmd`.
- The vault's search, `AI-Agent/scripts/g04_search.py`, which your agent uses to find notes, now covers the folders you made yourself, such as `my-notes`. It looks in the text, the headings, the file's name and the properties `tags`, `aliases`, `title` and `author`, and finds Arabic words in their different spellings. A note marked `privacy: local` is found too and is shown with `[stays on this machine]`. The result names what was not searched, such as hidden folders and code projects.
- The README is written for a person who does not use a terminal. The commands are in a folded part for the agent.

### Fixed
- After you undo a pack with `restore_pre_upgrade.py`, the next update of Stratum no longer ends with conflicts in the release's files, and the undo leaves the rows and properties of your other packs alone. It also removes the empty skill folder that made the next save fail.
- `blueprint.py remove` also removes the pack's skill, unless a note of yours links to it. When a skill's `SKILL.md` is missing or cannot be read, the save names the skill and what is wrong; for a deleted skill of the release it gives the command that brings it back, or says that the next update does.
- Windows: the optional agent guard (`repo_guard.py` as an agent's hook, with `repo_guard: block`) no longer lets a command through when it holds certain non-Latin letters, such as the Arabic letter fa. You no longer need `PYTHONUTF8=1` for it.
- The list of what connects to the network was not complete in beta.12 and beta.13. It is now, with a table in `SECURITY.md`.

### Security
- A note saved as UTF-16 with `privacy: local` typed into it now stays on this machine. In beta.13 it went up with your next push, unless you had marked it with `privacy_local.py set`. Windows PowerShell 5 writes such files with `>` and `Out-File`. If you typed the mark into such a note, look for the note on GitHub: the next save takes it out of the backup, but its earlier versions stay in the history. If you use the vault on a second device, copy the note there before you update, because the next pull removes it from that device. `privacy_local.py set` and `unset` now write into such a note, and one line asks you to save it as UTF-8.

## [1.0.0-beta.13] - 2026-12-24

### Added
- Mark a note `privacy: local`, or ask your agent to, and its text and its name stay out of every commit and push from this machine; your other notes are backed up as before. The command is `AI-Agent/vault-python AI-Agent/scripts/privacy_local.py set <note>`, and `add <file>` for an attachment. A note that is not saved as UTF-8 is kept by a list, and `set` writes nothing into it. The mark follows the file when you move its folder with `vault_move.py`. Such a note has no copy on GitHub, so keep one yourself. Versions that went up before you marked it stay in the repository's history. A link or a sentence in another note that names it still goes up.
- You can move or rename a local file by hand. The next save finds it at its new place by its content and keeps it on this machine. If you also edited it, or if a new file only could be the local one, that file stays out of the backup, everything else is saved, and one line asks you: `privacy_local.py set <note>` or `add <file>` keeps it here, `unset <file>` backs it up.
- A slip in the line `privacy: local`, such as `privacy: lokal`, `privacy local` or `private: local`, stops the save of that note, in every folder. The message starts with `STOP` and gives the note, the line and the right spelling. Correct the line, add the file again with `git add`, and save.
- A commit whose `.gitignore` newly hides a note in `00-Inbox/` to `04-Archive/` is refused, because the note's name would still go up. The message gives the command that keeps the note on this machine. Write `- hidden_note_check: warn` or `off` in `AI-Agent/owner.md` to change it.
- If you edited `pre-commit` or `pre-push` in an older release, an update keeps your file. A commit or push that would then take up a note marked `privacy: local` is stopped, with the commands that mend it. `sh setup.sh --check` and `state.py` name the old hook. Put the new hooks in place before you mark a note.
- `sh setup.sh --check` (Windows: `.\setup.cmd --check`) says what is wrong with an install and how to fix it, and changes nothing.
- `sh setup.sh --backup-remote <address>` sends a plain `git push` to your own private repository. The public project stays as `upstream` and takes no push.
- `sh setup.sh --repair` builds `.venv` again after you move or rename the vault folder, and keeps the old one if that fails. `--install-tools` installs uv when it is missing.
- `new_project.py` makes the other files of a project from their templates: `--idea`, `--research`, `--decision` and `--agents-file`. `--report` lists what each project lacks, and `--complete <name>` adds it without changing a file that is there.
- `archive_candidates.py --files` also judges single notes under `01-Projects/`, and `--stale` lists active projects whose log has gone quiet. Both only report.
- `state.py` names a new folder outside the vault's own folders that holds notes, for 14 days after its first save, and says how a sort starts. In a team vault it counts only your own unsaved notes. It leaves out notes that git ignores, such as a private folder in `.gitignore` or a note marked `privacy: local`.
- Every release is now installed, saved, pushed and updated from an earlier release on Ubuntu, macOS and Windows runners before it is published.

### Changed
- The commit check refuses a new project that does not match the project template or an installed pack; until now it warned. The message prints the commands that mend it. A new file or folder whose name has a non-English character is saved, with a line that names it; a project folder needs an English name. Two more kinds of name are refused: one that holds a hidden direction mark, and a non-English one under `AI-Agent/` or in a top-level folder that starts with a dot, except `.obsidian/`. A backup by the Obsidian Git plugin is warned, not refused. In `AI-Agent/owner.md`, `- folder_check: block` refuses every non-English name, `warn` only warns about projects too, and `off` turns the check off.
- In a project made with `new_project.py` the commit check also looks at each new or moved note. It refuses a note placed directly in the project folder, unless it is one of the few files that belong there, such as `ideas.md` or `AGENTS.md`; a research, decision or ideas note without its template's sections; and a new note placed directly under `01-Projects/`. Each refusal prints the command or the change that mends it. The same switch applies.
- A fault in the form of one of your own notes no longer stops the save: a heading that is there twice, a link to a heading that is gone, a `[[` without its `]]`, or, in a folder of your own such as `my-notes`, properties that cannot be read. The hook prints one line that starts with `NOTE`, and your words stay as they are. A note that was never saved holds back no other note. A credential the check knows and hidden direction signs still stop the save of the note they are in. To have the old rule back, write `faults_in_notes: error` under `markdown:` in `AI-Agent/config/release_profile.yaml`. Every save is then refused until none of your notes has such a fault, also a note that the save does not touch.
- Setup makes the git repository and the first commit of a zip install. You no longer run `git init`, `git add` and `git commit` yourself.
- Setup needs git 2.28 or newer, and prints the install line when git or uv is missing.
- On Windows, setup keeps uv's Python and cache in `.stratum-uv` in your user folder, unless `UV_PYTHON_INSTALL_DIR` and `UV_CACHE_DIR` are set. The first run after the update may download Python again.
- Saving works without the network. Only setup fetches the tokenizer vocabulary; without it the audit says that tokens are not measured, and the commit goes through.
- `AGENTS.md` tells an agent to stop and explain when a step fails twice or needs something the machine lacks.
- After `ledger_migrate.py --untrack`, `restore_pre_upgrade.py` undoes the update in one call: it puts the two SQLite files back into git with a commit that holds only them. It no longer asks for a `git revert`, which took back your own notes when they were in the same commit.
- `restore_pre_upgrade.py` warns when the vault has notes marked `privacy: local` and the release you go back to does not know that value.
- The release's GitHub workflows run their jobs in the project's own repository only. After you update and push, they no longer run in yours.
- The audit skips `.claude/worktrees/`, where a coding agent can keep working copies of the vault.
- The rules for agents are clearer for a sort: read the `vault-writer` skill before moving a note, save the folder before sorting it, and keep a property that you wrote unless you agree to lose it.
- The project and weekly templates follow the project folder: a task that outgrew its line in the weekly tracker becomes a project folder made with `new_project.py`.
- Team mode: after your first push, a plain `git push` goes to your member branch, and `git pull` still follows `main`. The hook writes one git setting in your clone for this, and corrects or removes it when your GitHub user or team mode changes.
- Team mode: on a repository with no `main`, the lead can create it once with `git push origin HEAD:main`. `team_mode.py enable --lead <user>` also saves that user as your GitHub user.
- `team_mode.py status` says whether origin has `main` and where a plain push goes.
- A new project repository made by `project_repo.py` starts on `main`.
- The guide sets up a team vault in the order that works: the lead runs `sh setup.sh --backup-remote <address>`, turns team mode on, and only then creates `main`; the members clone after that.
- In a team vault, a plain `git push` from a git worktree sends `main`, and it now says when the branch you are on was not pushed. Push that branch with `git push origin <branch>`.
- The files that instruct your agent agree in two places where they did not: it answers in the language that `AI-Agent/owner.md` names, and a subagent has one way into the vault. The skill for finding notes now names `AI-Agent/scripts/g04_search.py`.

### Fixed
- A bare dollar sign in a note of yours, such as in a price, no longer stops the save. The hook prints a line with the note and the place. With two such signs on one line Obsidian shows the text between them as a formula, and the hook prints no line for the pair; a backslash before each sign prevents that.
- On a vault installed from a zip, an undone update can be installed again: the undo removes the `.vault-release/installed.json` that the update wrote.
- A colon inside an unquoted value, such as `summary: Plan: the first step`, is still refused in the folders that ask for properties, such as `00-Inbox/`, but the message names the key and the line and gives the corrected line to paste.
- The lead of a team vault can save an update: a shipped test no longer refuses that commit.
- The lead's check no longer reports the release's credential pattern file, links to notes that exist, or the setup commits made before team mode was on. Findings saved by beta.12 are judged again at the next run that reaches GitHub.
- The plugin line of setup counts plugins and not files: 14 installed, 13 enabled.
- Setup downloads a damaged tokenizer vocabulary again. Until now you had to delete it by hand.
- The save after an update no longer runs the tests of files that are the release's own, unchanged; the project's CI ran them. A file you changed still runs its tests, and the audit checks every save.
- Windows: `.\setup.cmd` works in a PowerShell 7 terminal. Until now it could stop there because Windows PowerShell did not find its own commands, such as `Get-FileHash`.
- Windows: `vault_move.py`, which moves a whole area or project, no longer ends with an error after it moved a folder with an Arabic name. The move was done; only its report failed, when the tool ran on Windows' own Python.
- Windows: `AI-Agent/vault-python`, run in Git Bash, uses the vault's own Python. Until now it did not find `.venv\Scripts\python.exe`, asked for setup again and took another Python, which could lack the vault's libraries. It also finds the tokenizer vocabulary that setup downloaded, and works in a folder with an apostrophe or a bracket in its name.
- Windows: the decision ledger no longer loses a row when two processes write to it at the same moment. It now takes a real lock there, as it already did on Linux and macOS.
- Windows: a note with an Arabic name is moved and its links follow, also when `vault_mv.py` is started with Windows' own Python.

### Security
- On Windows, the optional agent guard (`repo_guard.py` as an agent's pre-tool hook, with `repo_guard: block`) can let a command through when the command holds certain non-Latin letters, for example the Arabic letter fa (U+0641). Until this is mended, start the hook with `PYTHONUTF8=1` in its environment. The release notes list the other known issues.

## [1.0.0-beta.12] - 2026-12-19

### Added
- Team mode, for a team that shares one private repository. Set `team mode: yes` and `team lead` in `AI-Agent/owner.md`, or run `AI-Agent/vault-python AI-Agent/scripts/team_mode.py enable --lead <GitHub user>`. Each member keeps their own answers in `AI-Agent/owner.local.md` (git ignores it; `owner.local.example.md` shows the shape) and pushes to a `member/<GitHub user>` branch; the pre-push hook refuses `main` and `master`. The two device logs, `AI-Agent/last-runs.md` and `AI-Agent/state/injection-log.jsonl`, leave git, and the commit hook warns when someone other than the lead stages a rule file. `AI-Agent/team-mode.md` holds the rules your agent follows. Without `team mode: yes` nothing changes. `GETTING-STARTED.md` section 11 explains it.
- `AI-Agent/scripts/team_watch.py`, the team lead's check of `main`. At the lead's session start it reads the new commits on `origin/main` and reports an audit error in a changed file (a credential is named, never printed), a rule file changed by anyone but the lead, and a commit that came without a pull request. The author is the pull request's author, read through `gh`. `--issue` opens one GitHub issue with the findings; the agent asks before it does. Nothing is reverted.
- `setup.sh` and `setup.ps1` read `core.hooksPath` back after setting it and warn when it is not `.githooks`, because then the commit check is off.
- `blueprint.py project <pack> "<Project Title>"`, and `blueprint.py install <pack> --project "<Project Title>"`, build a new project from an installed pack's `Templates/<Title>/Project/` folder. The files go to `01-Projects/<Project Title>/` with the title, the date and a fresh note id filled in; a file that already exists is listed as `SKIP-EXISTS` and never written. Add `--dry-run` to see the plan. The files are yours: updating or removing the pack leaves them alone.
- A pack's `depends` line takes version ranges: `research`, `research>=1.2` or `research>=1.2,<2`. `install` and `update` refuse a missing or out-of-range dependency, and `remove` refuses while another installed pack depends on the pack and names it.
- `blueprint.py lint` reports `missing-part` when a pack has no area note, no template folder, no skill or no license (an add-on pack needs only its skill).
- `project_repo.py clone` prints a suggested `AGENTS.md` when the cloned repository has none. It never writes one: one member saves the text in the shared repository. `project_repo.py new` adds a `## Pack skills` section to the project's `AGENTS.md` that lists each installed pack's skill.

### Changed
- The decision ledger is now a folder of JSONL files, `AI-Agent/state/ledger/`, one per person and device, so two devices that sync through Git no longer conflict on it. `decision-ledger.sqlite3` and `operations.sqlite3` become local caches that Git does not track. A vault updated from an earlier release moves its old rows to `ledger/legacy.jsonl` in its first session; run `AI-Agent/vault-python AI-Agent/scripts/ledger_migrate.py --untrack` once and commit (`GETTING-STARTED.md` section 7).
- `restore_pre_upgrade.py` also undoes the ledger move. An update now keeps the two SQLite files in its backup; an undo of the update from beta.11 rebuilds them from `legacy.jsonl`, moves `AI-Agent/state/ledger/` to `.vault-release/undone-ledger/` and removes the ledger lock, so the older release can commit again. After the `--untrack` commit it stops first and prints the `git revert` that puts the files back in Git. A vault updated from beta.11 no longer shows the release's three seed rows next to its own copies.
- The README shows a real blocked commit, lists the supported agents and the features new in beta.10, says what leaves your machine, gives the Windows commands and explains the license in one plain sentence. Three statements that did not match `AGENTS.md` are corrected.
- `blueprint.py install` and `update` refuse a pack file that has no sha256 and name the `<name>-<version>.sha256` file they looked for. `--unverified` installs it anyway; the result line ends `UNVERIFIED (no sha256 was checked)` and `installed.json` records it. A wrong sha256 still refuses.
- In team mode, `HALT` (the kill switch in `AI-Agent/state/`) is the lead's alone. The state file and its README now say «the owner, or in team mode the lead»; an existing install keeps the old wording until its owner edits it.
- The release's `vault-writer` skill and `AGENTS.md` are shorter, so a team session's start files stay under 3,000 tokens. The rules that the cut text repeated stay in `AGENTS.md`.

## [1.0.0-beta.11] - 2026-12-18

### Fixed
- Windows: removing a pack no longer counts a note saved with CRLF line endings as edited when only its frontmatter changed, so the note-migration hint shows.
- Windows: the git shim of `AI-Agent/agent-shims/` runs the repository guard with the vault's own Python (`.venv`) before `python3` or `python`, so a missing `python3` no longer skips the guard without a word.
- The test suite passes on Windows: file modes are checked only where they exist, temporary paths are compared by their real path, and the shim is tested through bash, as agents run it.

## [1.0.0-beta.10] - 2026-12-18

### Added
- `AI-Agent/scripts/archive_candidates.py`: lists the project folders whose status says they are finished (done, stopped or superseded), with the lessons files that name each one. It only reads; nothing moves.
- `AI-Agent/scripts/vault_move.py`: moves a file or folder and rewrites every link and path that pointed into it. Run it with `--dry-run` first; a real move asks for `--lessons-ack` (the note that holds the lessons, or `none: <reason>`), and `--commit` makes two commits you can undo with `git revert`.
- `AI-Agent/scripts/large_attachments.py`: a warn-only check in the commit hook. A commit that adds an attachment over 5 MB prints one line per file and is never blocked. Turn it off with `large_attachments: off` in `AI-Agent/owner.md`.
- `AI-Agent/scripts/readme_check.py`: checks the README (one-line description, sections in order, links, image alt text, code blocks, size, badges). Warn-only in the commit hook; release builds and CI refuse a README that fails it.
- `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), bug and idea issue forms, and `docs/jev.md`, which now holds the Jev decision gate's setup, cost and calibration.
- Blueprints: `AI-Agent/scripts/blueprint.py` installs, updates and removes packs of templates, a start note, a view and frontmatter keys. The release ships the tool and no packs: a pack comes to you as one file, `<name>-<version>.stratum-pack.zip`. Install it with `blueprint.py install <file>`; update it with `blueprint.py update <newer file>`. An install never writes over a file you have, writes nothing when it is refused, and a removal keeps the files you edited or link to and the keys your notes use. See `GETTING-STARTED.md`, section 9.
- `blueprint.py install` checks a pack file before it writes anything: it refuses a file whose sha256 does not match the `.sha256` beside it or `--sha256 <hex>`, an entry outside the pack (an absolute path, `..`, a link), an entry the pack does not list, and a file over the size limits.
- `blueprint.py pack <folder> --out <dir>` makes a pack file from your own pack folder: it runs the lint first, then writes the file and its `.sha256`. The same folder always gives the same bytes.
- The audit reads each installed pack's keys from `AI-Agent/schema/blueprints/` without changing any key the schema already has (a pack key typed another way is a warning). The `blueprint_schema` line of `AI-Agent/owner.md` turns this off.
- The `blueprints` skill: ask your agent «Add this pack file: <path>» and it installs the pack with `blueprint.py`, a dry run first, then commits through the hook. A pack can bring its own skill, `AI-Agent/skills/bp-<name>/`, which tells the agent where the pack's notes go and which templates to use.
- `blueprint.py install` adds a pack's own skill, `AI-Agent/skills/bp-<name>/SKILL.md`, to `AI-Agent/config/instruction-files.yaml`, the list of files that instruct agents; `remove` takes the row out again, even when you changed it, and leaves it while you keep an edited skill.
- Repositories inside each other (your vault, a Stratum copy, a code project): the `.stratum-project` file can name `visibility`, `remotes` and `level`, and the nearest one decides. See `GETTING-STARTED.md`, section 10.
- New warn-only guards for those repositories, each switched in `AI-Agent/owner.md`: the commit check also reports a commit started inside a project without its `.git` (`project_stage_check`, now also `block`); a new pre-push check for remotes not on the `remotes:` line (`project_push_guard`); a script started with another level's `VAULT` (`vault_override_guard`); and `AI-Agent/scripts/repo_guard.py`, which checks an agent's git commands against one home repository (`repo_guard`).
- `project_repo.py ignore` keeps each level's ignore block, and `doctor` reports a project registered as its own Obsidian vault.
- `vault_mv.py` and `vault_move.py` refuse a move into or out of a project repository.
- Agents keep to one repository: `AGENTS.md` tells an agent to edit and commit only in the repository its session started in, and to ask you to start a session in another repository when a change belongs there. `project_repo.py new` writes a new project's own `AGENTS.md` with the same rule.
- The `humanizer` skill, optional: your agent asks at setup whether it should rewrite its text to read as written by a person, and writes your answer in the new `humanizer` line of `AI-Agent/owner.md` (`yes` or `no`; a missing line means `no`). With `yes`, it writes in the language and dialect of your `reply language` line, which now asks for the dialect too. An update keeps every answer in `AI-Agent/owner.md` and adds a new question as `(ask)`; an update run by a copy of `upgrade_core.py` from before this release leaves the file as it is.
- A `backup remote` line in `AI-Agent/owner.md` names the private repository your vault pushes to. When `push without asking` is `yes` and the vault has no remote, the state check and `project_repo.py doctor` warn; they never block.
- `GETTING-STARTED.md` has a section «Your first session with an agent»: the questions the agent asks and what it writes.

### Changed
- The README is rewritten: why Stratum exists, a diagram of how it works, the quickstart with what you will see, where to get help, and who maintains it.
- Updates keep your edits in more cases. A file a release renames moves to its new path when you never edited it; when you did, your copy stays where it is, the release's copy is added at the new path, and the update prints `KEPT-OLD-PATH` with a pointer to `AI-Agent/scripts/vault_move.py`.
- `.gitignore` updates line by line: your own lines stay and the release's new lines are added.
- A release zip carries the merge base of every note it merges, so the first update after a zip install merges your edits instead of reporting `local-modified-no-base`. `.vault-release/base/` and `.vault-release/installed.json` are now ignored by Git in a zip install; a clone keeps the release's copies.

### Fixed
- An update gives every executable file its executable bit (the manifest records each one's mode), so a hook added or left at 0644 by an unzip runs again; `setup.sh` and `restore_pre_upgrade.py` do the same.
- A state file the new release no longer ships (`add-only`, such as a log) is kept, never deleted.
- The first commit of a fresh install prints no folder-check warnings.
- Adding your own skill folder or script no longer blocks the commit: the skills and tools counters and the live architecture figure count only what the release lists.
- The commit and push checks for project repositories block only when you switch them to `block`. If `AI-Agent/scripts/project_repo.py` itself fails (a crash or a missing library), the hook prints a warning and the commit or push goes on. Before, any failure stopped every commit, even in warn mode.
- At setup the agent asks the `(ask)` questions of `AI-Agent/owner.md` before any other work, at the start of its reply.
- Setup stops with a clear message when git is missing, and says that the first run needs the network.
- With `humanizer: yes`, `AGENTS.md` now tells the agent to read the humanizer card; before, no start file named it, so the switch had no effect.

## [1.0.0-beta.9] - 2026-12-17

### Added
- `AI-Agent/scripts/folder_check.py`: a warn-only check in the commit hook. A commit that adds a folder outside the folder rules prints one line per finding and is never blocked. Turn it off with `folder_check: off` in `AI-Agent/owner.md`.
- `AI-Agent/scripts/new_project.py` and `AI-Agent/templates/project-template/`: start a project folder with its note and subfolders in the expected shape.
- `AI-Agent/scripts/progress_check.py`: a warn-only check in the commit hook. A project that changes with no new dated progress line prints one warning. Turn it off with `progress_check: off` in `AI-Agent/owner.md`.
- `AI-Agent/scripts/review_list.py`: writes `00-Inbox/Review-Queue.md`, the notes waiting for your review (7 days by default).
- `stratum-data/`, the data store for run outputs and downloads. It is ignored by Git and by the Obsidian index. `state.py` warns once when the store exists and its backup is missing or older than 35 days, and stays silent otherwise.
- `AI-Agent/rules-changelog.md` holds the history of `AI-Agent/rules.md`, so the rules file stays short.
- `AI-Agent/config/instruction-files.yaml`: one row per file that instructs agents, with who answers for it and its next review date. Our test fails when an instruction file has no row or its review date has passed.
- `.gemini/settings.json` points Gemini at `AGENTS.md`.

### Changed
- Shorter start files. `AGENTS.md` is rewritten as a short start list and the rules that always hold. `AI-Agent/handoff.md` is now only the map of where things live (about a third of its old size), and `CLAUDE.md` is a one-line pointer to `AGENTS.md`.
- `AI-Agent/owner.md` has a `web fetcher` line, so agents read web pages only with the command you name there.
- The note schema knows a project folder's `AGENTS.md`.

## [1.0.0-beta.8] - 2026-12-16

### Added
- `AI-Agent/scripts/update_check.py`: at session start the agent checks, at most once a day, whether a newer release is published, and asks you before any update. It offers only the newest release and remembers a refusal (`--refuse`). On your yes it shows the plan (`--update <version> --dry-run`), then updates through this vault's own `upgrade_core.py` with the checksum from the release's `SHA256SUMS` (`--update <version>`). It is silent offline and when `update check` in `AI-Agent/owner.md` is `no`. See [GETTING-STARTED.md](GETTING-STARTED.md), section 8.
- `AI-Agent/owner.md`: the vault owner's settings (what to call you, reply language, file language, push without asking, employer systems, the update check), read at session start. An update adds it when it is missing and never overwrites it.
- The guide says what to do after a conflict on `AGENTS.md` in a vault installed from a zip: keep your line and add the release's new list items by hand from the copy in `.vault-release/conflicts/`.

## [1.0.0-beta.7] - 2026-12-16

### Added
- `jev_calibrate.py`, a question registry (`AI-Agent/config/jev-questions.yaml`) and a synthetic example case file: calibrate a recurring Jev question on your own labelled cases before relying on it (no false accept, at most 15% false rejects, a certified threshold from 29 deceptive cases). It plans and prices a run before sending anything.
- The Jev decision server `AI-Agent/scripts/jev_mcp.py` ships next to its client, and the README explains how to enable the Jev gate with one OpenRouter API key.
- Note migrations: a release can carry migrations in `AI-Agent/scripts/migrations/notes/` that only add lines to notes. `upgrade_core.py` rehearses them before it asks, shows the note diff and the skipped notes, applies them after the framework with their own backup, and records them in `.vault-release/note-migrations.json`. A migration that would remove or change a line stops the update with nothing written. `note_migrate.py` (also `stratum note_migrate`) lists pending migrations (`--check`), rehearses them into a folder outside the vault (`--rehearse`) and applies them (`--apply`).
- `add_only.py` and its tests ship: the check that a change to a note only adds lines.
- [GETTING-STARTED.md](GETTING-STARTED.md) has an «Updating to a new release» section: close Obsidian, pause phone sync, look at the dry run, and undo an update with two restores.
- Setup installs the Obsidian plugins from `.obsidian/plugins.lock.json` at its end. A plugin it cannot fetch (offline, or removed upstream) is left out and listed with its retry command, `retry: AI-Agent/vault-python AI-Agent/scripts/install_plugins.py --only <id>`; setup still finishes.
- The guide explains the install from a release zip (`git init`, a first commit, then `sh setup.sh`; the tests offline through `AI-Agent/vault-python`) and how to hear of a new release (**Watch → Custom → Releases**).
- CI runs a second job on Linux, macOS and Windows: it installs the last published release as a member does, updates it with the new engine, commits through the member's own hook, and checks that undoing the update gives the bytes from before.

### Changed
- After an update that changed notes, `upgrade_core.py` prints the two restore commands, in order, with the backup names. A bare `restore_pre_upgrade.py` always takes the newest backup (the notes), so the framework backup must be named with `--from`.
- The check after an update runs with the vault's `.venv` Python; without one it says «verify skipped: run setup first» instead of reporting a failure.
- `base.zip` and `full.zip` hold one root folder, `stratum-<version>/`, so unpacking never spills the vault into the folder you unpack it in. `upgrade_core.py --from` reads both shapes, and so does `1.0.0-beta.6`'s.
- `install_plugins.py` writes a plugin whole or not at all: when one of its files cannot be fetched or does not match the lock, none of its files is written.
- Setup gives `.githooks/pre-commit`, `AI-Agent/vault-python` and `setup.sh` their executable bits back, so a vault unpacked by a tool that drops file modes still runs its commit gate. Run `sh setup.sh` once after an update.
- **Updating from `1.0.0-beta.6`:** run beta.6's update with the vault's own Python, `.venv/bin/python AI-Agent/scripts/upgrade_core.py --from <full.zip> --yes` (Windows: `.venv\Scripts\python.exe`). With a bare `python3`, beta.6's check after the update cannot load its libraries and prints «verify FAILED» although the update was applied.
- The plugin lock pins `obsidian-git` 2.44.0, `obsidian-tasks-plugin` 8.7.0, `omnisearch` 1.32.0 and `advanced-rename-and-delete-handler` 3.7.2. Obsidian **1.15.1 or newer** is now required, because `advanced-rename-and-delete-handler` 3.7.2 needs it. After updating, run `sh setup.sh` (Windows: `setup.ps1`) to install the new plugin versions.

### Fixed
- `jev_client.py` passes `OPENROUTER_API_KEY` (and `JEV_MODEL`, `JEV_TIMEOUT`) to the server it starts, so a key exported in the shell works on any machine, and it runs the server with the locked environment when `--extra jev` is installed.
- A member's first commit is no longer blocked by the test «stdlib-only recovery scripts stay pure»: it now accepts sibling scripts that are themselves standard-library only, checked through their own imports.
- `AI-Agent/vault-python` follows a relative symbolic link from the link's own folder, and runs Python in UTF-8 mode (`PYTHONUTF8=1`) unless you set it otherwise.
- `install_plugins.py --check` brings a `main.js` that ends with an inline source map and then `/* nosourcemap */` to the same form as the copy Obsidian keeps after loading it, so `advanced-rename-and-delete-handler` 3.7.2 shows OK, not MODIFIED.

## [1.0.0-beta.6] - 2026-11-23

### Fixed
- `1.0.0-beta.5` was tagged but never published: two seeded files under `AI-Agent/state/` kept the previous release date while `release_manifest.json` listed the new one, so the release build refused the tree. This version publishes the same changes as `1.0.0-beta.5` with a matching manifest.
- The pull request list in release notes starts at the last published release, so a tag that was never published does not hide the pull requests merged before it.

## [1.0.0-beta.5] - 2026-11-23 [YANKED]

### Added
- `CONTRIBUTING.md` (how a change reaches `main`, how a release is made, and the release branch every version has from `1.0.0-beta.5` on) and `SECURITY.md` (private vulnerability reporting through GitHub).
- A pull request template, and a check that a pull request title reads `type: description` and that the pull request carries no AI co-author or attribution line.

### Changed
- CI builds a pushed branch only when it is `main`; a pull request runs its own build once instead of twice.
- Release notes are the version's section of this file followed by the merged pull requests, grouped by label.

## [1.0.0-beta.4] - 2026-11-20

### Added
- The `stratum-iso-dates` plugin (fourteen community plugins are enabled now). When the interface language prints Arabic-Indic or Persian digits, Obsidian's date formatting wrote the date `2026-11-19` in Arabic-Indic digits, a string that date queries skip; the plugin converts the digits of every formatted date to ASCII. Install it with `install_plugins.py`; it is MIT licensed and published at https://github.com/Saud-Zaid/stratum-iso-dates.

### Changed
- New Fleeting is `Mod+Shift+K` instead of `Mod+Shift+I`, which opens the developer tools on Windows and Linux. No Obsidian default or shipped plugin uses `Mod+Shift+K`; rebind it in Settings, Hotkeys if you prefer another key. A new install gets the new key; an upgrade leaves your own hotkeys file as it is, so an existing vault keeps `Mod+Shift+I` until you change it.

### Fixed
- The `vault_mv` tests no longer copy the runtime state folder, whose SQLite files another test may hold open on Windows.

## [1.0.0-beta.3] - 2026-11-20

### Added
- `enable_mcp.py --status` shows the port written to `.mcp.json` next to the port the plugin last bound, and warns when they differ (Obsidian rebinds within 27200 to 27212), so a stale connection URL is visible.

### Changed
- The audit runs about 20% faster on a warm cache: the architecture secret scan checks each note once before reading it line by line, and the deferral scan skips notes that cannot produce a finding. The findings are identical.

### Removed
- Optional tooling that is distributed separately, its tests and its CI step are no longer part of the free release. An upgrade removes the files that were not modified.

### Fixed
- An upgrade removes the empty folders that a file removed upstream leaves behind (a folder that still holds a local file stays).
- An upgrade also replaces the installed `release_manifest.json`; before, it kept the previous release's file list and version.
- A test of the test runner's lane order no longer loses a line when two scripts write at once on Windows.
- GETTING-STARTED says that the setup scripts and the whole test suite pass on Windows in CI.

## [1.0.0-beta.2] - 2026-11-19

### Added
- A privacy ratchet in the release export: a build fails when any file carries a personal path, a mother-vault name or a secret-shaped value.
- The release carries `.vault-release/installed.json` and `.vault-release/base/`, so an upgrade has a base to merge against from the first day.
- The audit rule `FM-nonlatin-digit`: a date key written with non-Latin digits is a string that date queries skip.
- The folders `Literature/`, `Experiments/` and `Permanent/` under `05-Zettelkasten/`.
- Regression guards in the test suite for editable installs, bare commands in the docs, raw SQLite file URIs, the paths that workflow steps run, and `requirements.txt` against `uv.lock`.
- CI steps for the setup scripts, a hidden `.venv` on macOS, a Windows run without UTF-8 mode, and the pre-commit hook.

### Changed
- Upgrading from 1.0.0-beta.1: run `git pull` first, then `upgrade_core.py`. The beta.1 copy of `upgrade_core.py` does not know the fixes below, so it must not be the one that performs the upgrade.
- A clone made with `git clone` has no `.vault-release/installed.json`; the upgrade now reads `release_manifest.json` instead and reports `source=release_manifest`.
- The runtime installs with `uv sync --locked --no-dev --no-editable` (setup scripts, upgrade and CI), so the fragile editable `.pth` file does not come back. `uv_build` may be any 0.12 to 0.14 release.
- `base.zip` is capped at 1 MB.
- The setup scripts look for `uv` in its usual folders, check that `stratum_cli` imports, and restore `PYTHONPATH` when they finish. `vault-python`, `vault-python.ps1` and the pre-commit hook set `PYTHONUTF8=1`; the hook no longer sets `PYTHONPATH`.
- The commands in the documentation use `.venv/bin/python` and `.venv/bin/stratum-*`; `GETTING-STARTED.md` gives the Windows equivalents and the `win_arm64` limit.
- The `Fleeting` template writes `created` as a plain date, like every other template.
- GitHub Actions use `actions/checkout@v7` and `astral-sh/setup-uv@v7`.

### Fixed
- `state.py` honours `STRATUM_SKIP_NET=1` (no network probes; the preflight line still prints `state=skipped`), skips the IPv6 probe once IPv4 answers, and reads dates written with any script's digits.
- Rotating the injection log keeps its `static_childhood` first line, so the ledger self-check still passes afterwards.
- The agent-config check finds the agent's Windows config folder.
- `tokmeter.py`, `mediator.py`, `audit.py` and `jev_client.py` open SQLite through a quoted file URI, so paths with spaces or drive letters work.
- `agent_digest.py`: home-folder scrubbing for `C--Users-<name>-` paths, POSIX paths for git, quoted Windows and macOS schedule templates, and a clear refusal when `.gitignore` ignores the archive.
- Test suites that failed on Windows (permission bits, symlink privilege, CRLF in shell hooks) and on a fresh release tree (optional extractor, finding floor, upgrade copy, a parallel race) now pass or skip with a stated reason.
- Every subprocess call in text mode names its UTF-8 encoding, and the git calls turn path quoting off, so output and non-ASCII file names no longer depend on the console code page.
- The front matter parser uses libyaml when the install has it, with the same results and a pure-Python fallback.
- Two audits started together on a new index store wait out each other's lock instead of dropping the cache (Windows ignores the busy timeout while a store switches to WAL).
- A corrupt vault index store is rebuilt on Windows too: no connection is left open on the file when it is deleted.
- `vault_mv.py` keeps CRLF line endings, so moving a note in a Windows vault no longer fails the apply guard.
- Tests that assumed Linux paths (`/proc`, `.local`, XDG) now follow the platform, so macOS and Windows runs measure the code and not the test.
- Five traps no longer cite fixture files that the release does not ship, and the `obsidian-markdown` skill no longer carries a placeholder link.

### Security
- The release export refuses to ship personal data, and its own tests carry no personal paths.

## [1.0.0-beta.1] - 2026-11-12

### Added
- The vault layout: PARA and Zettelkasten folders, twelve templates, a dashboard and an Active Work base.
- The agent layer: handoff, rules registry, sixteen skills, thirty-one documented traps, the frontmatter schema, and the decision ledger.
- The commit gate (`audit.py --ratchet`) and the pre-commit hook that also runs the tests of staged files.
- A shared command-line contract: every tool answers `--help` with exit code 0 and an unknown flag with exit code 2.
- Setup scripts for macOS, Linux and Windows, built on a locked `uv` environment.

### Security
- Plugin code is fetched over HTTPS and verified against pinned SHA-256 hashes; no plugin token is stored in the repository.

[Unreleased]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.18...HEAD
[1.0.0-beta.18]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.17...v1.0.0-beta.18
[1.0.0-beta.17]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.16...v1.0.0-beta.17
[1.0.0-beta.16]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.15...v1.0.0-beta.16
[1.0.0-beta.15]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.14...v1.0.0-beta.15
[1.0.0-beta.14]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.13...v1.0.0-beta.14
[1.0.0-beta.13]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.12...v1.0.0-beta.13
[1.0.0-beta.12]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.11...v1.0.0-beta.12
[1.0.0-beta.11]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.10...v1.0.0-beta.11
[1.0.0-beta.10]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.9...v1.0.0-beta.10
[1.0.0-beta.9]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.8...v1.0.0-beta.9
[1.0.0-beta.8]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.7...v1.0.0-beta.8
[1.0.0-beta.7]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.6...v1.0.0-beta.7
[1.0.0-beta.6]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.4...v1.0.0-beta.6
[1.0.0-beta.5]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.4...v1.0.0-beta.5
[1.0.0-beta.4]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.3...v1.0.0-beta.4
[1.0.0-beta.3]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.2...v1.0.0-beta.3
[1.0.0-beta.2]: https://github.com/Saud-Zaid/Stratum/compare/v1.0.0-beta.1...v1.0.0-beta.2
[1.0.0-beta.1]: https://github.com/Saud-Zaid/Stratum/releases/tag/v1.0.0-beta.1
