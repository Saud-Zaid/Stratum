# Remove Stratum

Your notes are plain Markdown files, and removing Stratum changes none of them. No command on this page deletes a note. The one step that takes the folder away is yours, by hand, after you have checked your copy.

The folder is called `stratum` here. If you installed from the zip, yours is called `stratum-` and the version.

## What you keep

- **Your notes and files:** everything that you copy out, with the lines at the top of each note.
- **The saved versions:** only with a copy of the whole folder. They live in a hidden folder in it, `.git`.
- **Not kept:** the check at each save, the rules, the plugins and Stratum's runtime.

**Do not count on the online copy alone.** It lacks what was not saved or not pushed, notes marked `privacy: local`, files that Git leaves out (such as `stratum-data/` and the agent's drafts), and project folders with a repository of their own. The full copy of step 1 has all of that.

## Before you copy

A copy of the folder cannot hold what lies outside it. Ask your agent: «Before I remove Stratum, tell me what lies outside this folder. Change no note.»

<details><summary>For the agent: three looks</summary>

Run them in the vault folder. They change no file in it.

```sh
git fetch
git log --remotes --not --branches --oneline
git worktree list
find . -type l -not -path '*/.venv/*'
```

- `git fetch` and `git log`: a line is something that another computer pushed and this folder does not have. Skip both when there is no online copy.
- `git worktree list`: more than one line means a second working folder, with notes that may not be saved.
- `find`, on Linux and macOS: a line is a link to a file or folder elsewhere. On Windows, ask the person.

If a look finds something, tell the person. With their yes, bring those notes into this folder and save them.

</details>

If you linked a folder from elsewhere into the vault, copy that folder too: the copy of the vault holds only the link.

## Step 1: copy the whole folder

Close Obsidian and the agent. In your file manager, copy the whole `stratum` folder under a name that is not taken, on the same disk. From there you can copy it on to an external disk.

Then check the copy. Show hidden files, open the properties of both folders, compare the number of files and the size, and see that `.git` is in the copy.

On Linux and macOS a terminal does it better. Run this in the folder that holds `stratum`:

```sh
cp -Rp stratum stratum-copy
diff -r stratum stratum-copy
```

`diff` prints nothing when both are equal. If `stratum-copy` is there already, choose another name, or the copy lands inside it.

An error about `.venv` does not matter. Any other error, or a message about a skipped file, means that the copy is not complete.

The copy has the same online address as the original, so work in only one of the two.

## Step 2: take your notes out

Make a **new, empty folder**, for example `from-stratum`. Copy into it:

- every folder of the vault except `AI-Agent`, `docs`, `src`, `LICENSES` and the hidden ones, whose names begin with a dot;
- the notes and pictures that lie loose at the top.

Two hidden folders can hold notes: `.trash`, with what you deleted in Obsidian, and one that you made yourself. Copy those only if you want them. **Never take `.git` along:** the new folder would then be tied to your online copy.

**Never copy them straight into a vault that you already have.** A note of the same name there would be replaced, and some file managers replace the whole folder. If your computer asks whether to replace or merge, stop.

From the new folder, move notes into another vault by hand. If a name is taken there, give your note another one. Links between notes work while the file names stay the same.

A backup of the new place does not know the mark `privacy: local`: it takes those notes like any other.

## Step 3: look before you let go

Open a few notes in the new folder: one that you changed today, and one with a picture.

## Step 4: the folder

When you have checked the copy, move the `stratum` folder to the trash in your file manager. Do this yourself, not through an agent.

- **The copy is your safety, not the trash.** Keep it for as long as you may want an old version.
- In a synced folder, this takes the folder away on your other devices too.
- If your computer says that it will delete at once and not use the trash, stop.

## What stays on the computer

Other programs may use these. Remove only what nothing else needs. The trial named at the end showed the first two rows. The others were not tried: they come from Stratum's code and the tools' own pages.

| What | Linux and macOS | Windows | How to remove it |
| :--- | :--- | :--- | :--- |
| uv's cache | `~/.cache/uv` | `%USERPROFILE%\.stratum-uv\cache` | see below |
| Python 3.13 from uv | `~/.local/share/uv/python` | `%USERPROFILE%\.stratum-uv\python` | see below |
| uv | `~/.local/bin` | `%USERPROFILE%\.local\bin` | [uv's own page](https://docs.astral.sh/uv/getting-started/installation/#uninstallation) |
| A word list for counting tokens, 4 MB | `~/.cache/tiktoken` | `%LOCALAPPDATA%\tiktoken` | by hand |
| Git, and the login to GitHub that Git or `gh` keeps | | | as for any program |
| The vault's name in Obsidian's list | | | in Obsidian's list of vaults |
| A Jev key, if you set one | your shell's profile | your user variables | the line `OPENROUTER_API_KEY` |
| A weekly job, only if you made one | `agent-digest` | `AgentDigest` | in the system's scheduler |
| The agent's records | see below | see below | see below |
| Your private online repository | on GitHub | on GitHub | see below |

- **The agent's records** can hold text of your notes. Claude Code keeps them in `~/.claude/projects`, one folder for each project. Only the one whose name carries this vault's path is meant. Never remove `projects` itself: it holds all your other projects. The vault's folder also holds `memory/`, what the agent noted about you, and that is saved nowhere else.
- **The online repository** can go only when the look before step 1 showed nothing new there and you no longer want the saved versions. That cannot be undone.

uv's cache and Python come last.

**On Linux and macOS** these two commands remove them. Other projects may use what they remove:

```sh
uv cache clean
uv python uninstall 3.13
```

If your computer does not find `uv`, write `~/.local/bin/uv` in its place.

**On Windows** do not run these commands: they work on uv's usual folders, which belong to your other projects. Move the folder `.stratum-uv` in your user folder to the trash by hand. Every Stratum vault on this computer uses it, so keep it while you have another one. If you installed a version before 1.0.0-beta.13, its cache and Python are in `%LOCALAPPDATA%\uv\cache` and `%APPDATA%\uv\data\python`, together with those of other projects.

After this step you can still read your copy of the vault, but not save in it until `sh setup.sh --repair` (on Windows `.\setup.cmd --repair`) has run there with a network.

## What was tried

The steps and the commands of this page were run in this order on Linux (Ubuntu 26.04.1 LTS, Git 2.56.1) on 2026-12-24, in a new vault and without a network. A move into another folder stood for the trash, and `--repair` with a network was not run. On macOS and Windows the page follows the code and the tools' own pages; nobody has tried it there.
