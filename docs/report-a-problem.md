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
- a password after a label in Arabic
- a password in a sentence with no `:` or `=` before it, with more than 40 characters between the word and the sign, or on the line after the sign
- a password after "pin", "pass", "passcode" or "pwd" when other words stand before the sign, as in "pin for the door: …", and after "token" or "secret" in a sentence
- a key when other words stand before the sign, as in "my key: …", "private key: …" or "API key for the site: …", unless the key has a form that the scanner knows
- a path behind a variable that the tool does not know, or behind a variable in quotes, as in `"$HOME"/x`, and a home written as `~name` with no slash behind it
- a path that is broken over two lines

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
