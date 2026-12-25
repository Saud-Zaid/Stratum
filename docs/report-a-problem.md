# Report a problem

Something in Stratum does not work? One command writes the report for you, and you see all of it before anything is sent.

## Ask your agent

Say: "Report this problem to Stratum." Your agent runs the command below, shows you the whole report, and waits for your yes.

## Or run it yourself

```sh
AI-Agent/vault-python AI-Agent/scripts/report_issue.py --what "The save stopped"
```

Add `--command "git commit -m x"` for the command that failed, and `--log error.txt` for a file with the error text. The command is not run again.

## What the report holds

The Stratum version, your system, the versions of Python, git and uv, the findings of the install check, and what you gave. From the error text only known lines stay: a check with its rule and place, a finding's id, the steps of a Python error, and the product's own sentences.

It takes out the names of your notes, your name, your computer's name, email addresses, full paths outside Stratum (those of the system, such as `/usr`, stay), and anything that looks like a key. Where it cannot tell the end of a path or a password, the rest of the line goes too. The last line counts what went.

It can miss something in your own words, so read the report. These can stay:

- the web address of a private repository, when it does not end in `.git`
- a key inside a web address, as in a webhook link
- a password after a label in Arabic, or in a sentence with no `:` or `=` before it
- a password with other words between it and the colon, as in «Password for the wifi: …»
- a path behind `%TEMP%`, `$TMPDIR` or another person's `~name/`
- a path in a rare form, such as one that is broken over two lines

If something is private, take it out:

```sh
AI-Agent/vault-python AI-Agent/scripts/report_issue.py --from CODE --leave-out "the words"
```

`CODE` is the eight letters under the report.

## Send it

- **With the GitHub program `gh`:** the command asks you, and only `yes` sends. Your agent uses `--send CODE` after your yes.
- **In the browser:** `--link CODE` prints a link to the filled form. Opening the link already sends the text to GitHub, and **Submit** makes it public.

The report becomes a public issue. Anyone can read it, it stays, and it carries the name of your GitHub account.

## A security problem

Do not report it here. [SECURITY.md](../SECURITY.md) names the private channel.
