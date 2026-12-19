---
tags:
  - ai-agent
created: 2026-12-16
---
# Owner

The settings the rules read (RL-0003, RL-0007, RL-0023, RL-0031, RL-0033). A value «(ask)»: after the start routine and before any other work, even a question you could answer by reading, ask the owner every such question at the start of your reply; then write each answer in its place and commit.

- name (what should I call you?): (ask)
- reply language (and dialect, for example: English; Arabic, Najdi dialect): (ask)
- humanizer (agents rewrite their text to read as written by a person, yes or no): (ask)
- file language (for notes you read): (ask)
- push without asking (yes or no): (ask)
- backup remote (the private repository your vault pushes to, or none): (ask)
- employer systems (sensitive; agents never write to them alone; or none): (ask)
- update check (once a day at session start, yes or no): yes
- web fetcher (the command that reads a URL, or none): none
- team mode (a team shares this vault, yes or no): no
- team lead (the lead's GitHub user, or none): none
