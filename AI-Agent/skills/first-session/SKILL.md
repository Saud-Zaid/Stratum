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

4. **The first message.** Send the text of the next section as it stands, in the language of the person's own words. The sentence they pasted from the guide is English and does not count. When they wrote nothing else, send it in English and, below it, in the language of the system when that is another one. In a synced folder, «Your notes are only on this computer» is false: leave that sentence out and say what setup said about the place. With `team mode: yes` in `AI-Agent/owner.md`, make the changes under «In a team's vault» first.
5. **The answers.** Write each one in its place in `AI-Agent/owner.md`. «Default» is an answer and is written too: `none` for the name, which means that you use no name, and for the language the one the person writes in. When they gave a name and git's name in this folder is `Stratum user`, which setup filled in, set it to that name: `git config user.name "<name>"`. Then save a version, in a team's vault only after the last question of this step. In a team's vault (`team mode: yes`) the answers go into `AI-Agent/owner.local.md`, as `AI-Agent/team-mode.md` says, and `owner.md` stays as it is. Of the lines there, fill only those that say «(ask)», and leave every answer that stands there as it is: the third answer as `github user`, `none` on «default». Only where `humanizer` says «(ask)», write `yes` without asking. There, settle `identity_check` before the version is saved: run `AI-Agent/vault-python AI-Agent/scripts/who_changed.py --identity`. If it finds nothing to mend, write `yes` and ask nothing. Otherwise write `no`, so that no answer is a no, and ask once, with the login that it names: «Should your versions carry your GitHub account @NAME?» If it names no login, ask without one and show the person what it prints about finding the address; their login and that address go into the printed commands first, in place of `your login` and `that address`. On a yes run the commands that it printed, then write `yes`, and write that login as `github user` too, in place of a `none` that only stands for «default».
6. **The person skips the questions** and asks for something. Before that work, write `none` for the name and the language of their request, so that no «(ask)» is left; in a team's vault also `none` for `github user`, `yes` for `humanizer` and `no` for `identity_check`, without asking, each only where it says «(ask)». Then do what they asked. Do not ask again. After the work, say once what you assumed, and that «show my settings» changes it.
7. **Ask nothing else** before the first note is saved: nothing about git, a backup, an upload or an install. The exceptions, in a team's vault, are the third question and the account question of step 5.

## The first message

> Before we start, two quick questions. You can answer «default» to either one.
>
> 1. What should I call you? (for example: Sam. Default: no name.)
> 2. Which language should I answer in? (for example: English, or Arabic in the Najdi dialect. Default: the language you write to me in.)
>
> Three things to know. Your notes are only on this computer: if it is lost, they are lost too, until you ask me to set up a backup. Once a day Stratum looks on GitHub for a new version; it sends nothing about your notes, and «stop the update check» ends it. And the AI service that runs me reads what I read while I work for you.
>
> Every other setting already has a safe value. «Show my settings» lists them.

## In a team's vault

The folder is a clone of the team's repository. Six things change in the first message:

- «two quick questions» becomes «three quick questions».
- «to either one» becomes «to any of them».
- «Three things to know» becomes «Four things to know».
- After question 2 comes: «3. What is your GitHub user name? (for example: sam. What you save goes up to a branch with that name. Default: I ask again before the first upload.)»
- In place of the sentence that begins «Your notes are only on this computer» comes: «What you save goes up to your team's repository, where everyone in the team can read it; until it is uploaded, it is only on this computer.»
- After that sentence comes: «When you merge a pull request on GitHub, it writes an address of your account into that version; the guide says how to keep yours private.»

## After the first note

Say where the note is, that this version is saved, and the words that take it back: «Undo that».

If `AI-Agent/skills/move-chats/` is there, run `AI-Agent/vault-python AI-Agent/scripts/chat_import.py offer`. On any answer but `offer`, say nothing about old chats. On `offer` it has written the line `- chat import: offered` into `AI-Agent/owner.md`, in a team's vault into the member's `AI-Agent/owner.local.md`, so that the offer never comes twice, also when the person says nothing to it. Save a version when the file is tracked. Then say, in their language:

> Do you have old chats in the Claude app? Claude can search them and write down what each was about, and I put that into your vault. You see what comes before anything is written. Shall I show you how? If not now, say «bring my old chats» any time.

In a team's vault add: «This is a team's vault: the others could read what you bring.» On a yes follow `AI-Agent/skills/move-chats/SKILL.md`. On a no write `no` in place of `offered`.
