---
type: project
privacy: private
id: <% tp.user.uuid7() %>
status: active
area: ""
tags:
  - project
created: <% tp.date.now("YYYY-MM-DD") %>
---

# <% tp.file.title %>

<!-- Where things go in this project: an idea to ideas.md, a research note to research/, a decision to decisions/, working notes to notes/, deliverables to outputs/. The project's own rules for agents, if it has any, are in AGENTS.md. One command makes each file from its template: AI-Agent/vault-python AI-Agent/scripts/new_project.py --help -->

## Goal

<!-- What does success look like for this project, and how is it measured? -->

## Next Steps

- [ ] Write the goal and the first real step

## Progress Log

<!-- One line per checkpoint (a decision, a finished step, a blocker) as it happens, not at the end of a conversation: - YYYY-MM-DD — what happened (author) -->
- <% tp.date.now("YYYY-MM-DD") %> — project made from the template

<!-- When the project is closed, the three questions (problem / solution / lesson) are mandatory: add them in a "Lessons learned" section here at that point (see the guide). -->
