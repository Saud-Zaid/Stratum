---
name: first-session
description: "The first session in a new Stratum folder: set the folder up, ask the two questions, save the first note. Use when a value in AI-Agent/owner.md is «(ask)», or when the state command did not start, failed or said that the folder is not set up. DO NOT use once the folder is set up and both questions are answered: a later change of a setting is an ordinary edit of AI-Agent/owner.md."
tags:
  - ai-agent
  - skill
  - first-session
created: 2026-12-24
args:
  input: a folder that is not set up yet, or an owner.md with an open question
  output: the folder set up, name and reply language answered in AI-Agent/owner.md, and the first note saved
  consumer: the agent
---

# First session

The person may never have used a terminal. They type no command, unless git is missing (step 2). Say what happens in everyday words, and do the steps in this order.

## Set the folder up

1. **The folder is not set up.** The state command did not start, or it said that the folder is not set up. First tell the person, in their language: «I am setting Stratum up in this folder now. It downloads a small installer (uv), Python, a few libraries and the Obsidian plugins from the sites of the people who make them, takes a few minutes, and needs no administrator password.» Then run the one command for this system, and after it the state command again:
   - Linux and macOS: `sh setup.sh --install-tools`
   - Windows, in PowerShell: `.\setup.cmd --install-tools`
   - Windows, in Git Bash: `./setup.cmd --install-tools`

   This step takes the place of what `AGENTS.md` says for a state command that fails: do not run `entry_map.py`, and report no broken step. When the folder is set up and the state command fails for another reason, this step does not apply: do what `AGENTS.md` says, run `entry_map.py` and tell the person which step broke.
2. **Git is missing.** Setup says so and prints the line for this system. Tell the person that one program is missing, give them that line, and say that this is the one step they do themselves and that it may ask for their password. Wait. On Linux setup prints one line for each kind of system: give them the one that fits theirs. When they say it is done, run setup again. On Windows a program that was open before does not see the new git: when setup still misses it, ask them to close you and open you again in this folder. Do not install git yourself.
3. **Setup ends another way.** It can stop or warn: no download, a git that is too old, or a folder that is temporary, synced or under Windows' AppData. Say in plain words what setup said and what the person can do, and take no other way round it. A warning about the place comes before the two questions, because moving the folder later is harder.

## Ask the two questions

4. **The first message.** Send the text of the next section as it stands, in the language of the person's own words. The sentence they pasted from the guide is English and does not count. When they wrote nothing else, send it in English and, below it, in the language of the system when that is another one. In a synced folder, «Your notes are only on this computer» is false: leave that sentence out and say what setup said about the place.
5. **The answers.** Write each one in its place in `AI-Agent/owner.md`. «Default» is an answer and is written too: `none` for the name, which means that you use no name, and for the language the one the person writes in. When they gave a name and git's name in this folder is `Stratum user`, which setup filled in, set it to that name: `git config user.name "<name>"`. Then save a version. In a team's vault (`team mode: yes`) the answers go into `AI-Agent/owner.local.md`, as `AI-Agent/team-mode.md` says, and `owner.md` stays as it is.
6. **The person skips the questions** and asks for something. Before that work, write `none` for the name and the language of their request, so that no «(ask)» is left. Then do what they asked. Do not ask again. After the work, say once what you assumed, and that «show my settings» changes it.
7. **Ask nothing else** before the first note is saved: nothing about git, a backup, an upload or an install.

## The first message

> Before we start, two quick questions. You can answer «default» to either one.
>
> 1. What should I call you? (for example: Sam. Default: no name.)
> 2. Which language should I answer in? (for example: English, or Arabic in the Najdi dialect. Default: the language you write to me in.)
>
> Three things to know. Your notes are only on this computer: if it is lost, they are lost too, until you ask me to set up a backup. Once a day Stratum looks on GitHub for a new version; it sends nothing about your notes, and «stop the update check» ends it. And the AI service that runs me reads what I read while I work for you.
>
> Every other setting already has a safe value. «Show my settings» lists them.

## After the first note

Say where the note is, that this version is saved, and the words that take it back: «Undo that».
