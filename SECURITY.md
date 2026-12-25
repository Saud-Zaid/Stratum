# Security policy

## Supported versions

Stratum is in beta. Only the latest release receives security fixes; upgrade to it before you report.

| Version | Supported |
|---|---|
| latest `1.0.0-beta` release | yes |
| earlier betas | no |

## Reporting a vulnerability

Report it privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue, pull request or discussion for it.

Include what is affected (file, script or setting), the steps to reproduce it, and what an attacker gains. The maintainer aims to acknowledge a report within a week, agrees a disclosure date with you, and credits you in the release notes unless you prefer otherwise.

## What Stratum's scripts connect to

This table lists every connection that Stratum's own scripts open, found by a search of the shipped files for 1.0.0-beta.14. The tests are not in it; some of them run these scripts. Your agent, Obsidian and its plugins, and GitHub's own checks on a pull request open connections of their own, which are not in it either. Nobody has measured what the plugins connect to. Whoever answers a connection sees your internet address, as with any website.

| When | Where | What is sent |
|---|---|---|
| By itself, at each session start (`state.py`) | port 443 of `1.1.1.1` (Cloudflare); if it does not answer, `8.8.8.8` (Google); then the same two companies over IPv6, `2606:4700:4700::1111` and `2001:4860:4860::8888` | Nothing. The connection is opened and closed, to learn whether the network is up. With `STRATUM_SKIP_NET=1` in the environment this check does not run |
| By itself, once a day, and again at the next session when GitHub did not answer (`update_check.py`), but not before the agent's two questions are answered | the releases feed of `Saud-Zaid/Stratum` on GitHub | A request for the page, with the program name `stratum-update-check`. Nothing about your vault. `update check: no` in `AI-Agent/owner.md` stops it |
| By itself, in team mode, at the team lead's session start (`team_watch.py`) | the team's own repository on GitHub | Git's request for `main` and, through GitHub's program `gh`, the ids of new commits, to learn who opened each pull request |
| When you run setup, also with `--repair` | `astral.sh`, only when you let it install uv; `releases.astral.sh`, for uv and for Python, which uv otherwise takes from GitHub; the servers uv uses for the packages; `openaipublic.blob.core.windows.net` for the tokenizer vocabulary; GitHub for the plugins | Requests for the files. The vocabulary and every plugin file are checked against a SHA-256 kept in the vault |
| When you accept an update | the release on GitHub, then the package servers | Requests for the files. The archive is checked against the release's `SHA256SUMS` |
| When you name a backup, have it checked, and at each push | your own repository | Setup and the check (`restore_ready.py`) read its branches; setup also makes a trial push. A push sends your saved versions, except notes marked `privacy: local`. The check before a push may ask the repository for its branches |
| When you ask for a copy of a project repository | the address you give | Git's request for a clone |
| When the team lead turns team mode on, or anyone in the team asks for its status | the team's repository | Git's request for `main`. An issue about a finding is opened only when the lead asks |
| When you ask for a problem report | GitHub, through `gh` | First only the question whether you are logged in, with the login that `gh` keeps. The report itself goes after your yes |
| When a design decision goes to Jev and you have set a key | OpenRouter; the package servers, when its two libraries are missing | The question, its options and the evidence, with your key ([docs/jev.md](docs/jev.md)) |

## Scope

In scope: the scripts under `AI-Agent/scripts/`, the setup scripts, the pre-commit hook, the plugin installer and its hash checks, and the release archives with their checksums and attestations. Obsidian itself and third-party plugins are out of scope; report those to their own projects.
