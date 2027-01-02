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

This table lists every connection that Stratum's own scripts open, found by a search of the shipped files for 1.0.0-beta.18. The tests are not in it; some of them run these scripts. Your agent, Obsidian and its plugins, and GitHub's own checks on a pull request open connections of their own, which are not in it either. Nobody has measured what the plugins connect to. Whoever answers a connection sees your internet address, as with any website.

| When | Where | What is sent |
|---|---|---|
| By itself, at each session start (`state.py`) | port 443 of `1.1.1.1` (Cloudflare); if it does not answer, `8.8.8.8` (Google); then the same two companies over IPv6, `2606:4700:4700::1111` and `2001:4860:4860::8888` | Nothing. The connection is opened and closed, to learn whether the network is up. With `STRATUM_SKIP_NET=1` in the environment this check does not run |
| By itself, once a day, and again at the next session when GitHub did not answer (`update_check.py`), but not before the agent's two questions are answered | the releases feed of `Saud-Zaid/Stratum` on GitHub | A request for the page, with the program name `stratum-update-check`. Nothing about your vault. `update check: no` in `AI-Agent/owner.md` stops it |
| By itself, in team mode, at the team lead's session start (`team_watch.py`) | the team's own repository on GitHub | Git's request for `main` and, through GitHub's program `gh`, the ids of new commits, to learn who opened each pull request |
| When you run setup, also with `--repair` | `astral.sh`, only when you let it install uv; `releases.astral.sh`, for uv and for Python, which uv otherwise takes from GitHub; the servers uv uses for the packages; `openaipublic.blob.core.windows.net` for the tokenizer vocabulary; GitHub for the plugins | Requests for the files. The vocabulary and every plugin file are checked against a SHA-256 kept in the vault |
| When you accept an update | the release on GitHub, then the package servers | Requests for the files. The archive is checked against the release's `SHA256SUMS` |
| When you ask for a backup on GitHub, before your yes (`vault_backup.py --backup-github`) | GitHub, through its program `gh`, when it is installed | Whether `gh` is logged in and, when it is, whether your account has a repository with the backup's name: the one you give, else your vault folder's name or `my-vault`. `gh` uses the login it keeps, or a token in `GH_TOKEN` or `GITHUB_TOKEN`. This step creates, uploads and changes nothing |
| After your yes to it (`--yes`) | your account on GitHub | When no repository has that name, `gh` makes a private one and is asked what its visibility is. Git then sends your saved versions, except notes marked `privacy: local`, and fetches the last one back to compare |
| To learn whether strangers can read a backup: when you give its address (setup's `--backup-remote` too), at `--backup-check` and `--backup-visibility`, at `--backup-github` when a backup is there already, and before summaries of old chats are written (`chat_import.py move`), for every address that a push can go to | the host of the address, over https; then GitHub, for an address on github.com | First Git asks for the branches with no login, no token and none of your own Git settings: the host learns the repository's path. If the host refuses, one question with your login: through `gh`, or, without `gh`, to `api.github.com` with the token in `GH_TOKEN` or `GITHUB_TOKEN`. The script sends that token to no other host, also not after a redirect. The question changes nothing |
| When you name a backup, have it checked, and at each push | your own repository | Setup and the check (`restore_ready.py`) read its branches; setup also makes a trial push and, when the repository holds saves your vault lacks, fetches them into a temporary folder to compare. A push sends your saved versions, except notes marked `privacy: local`. `--backup-check` fetches the last save back. The check before a push may ask the repository for its branches |
| When you ask for a copy of a project repository | the address you give | Git's request for a clone |
| When the team lead turns team mode on, or anyone in the team asks for its status | the team's repository | Git's request for `main`. An issue about a finding is opened only when the lead asks |
| In a team's vault, when you or your agent ask which account your versions carry (`who_changed.py --identity`), or who changed a file with `--github` | GitHub, through `gh`, when it is installed | `--identity`, only when something is to be mended: which account `gh` is logged in to, with the login that it keeps. `--github`: the ids of the versions shown, and only to the repository that `origin` names. Both change nothing. The check at a save asks no network |
| When you ask for a problem report | GitHub, through `gh` | First only the question whether you are logged in, with the login that `gh` keeps. The report itself goes after your yes |
| When a design decision goes to Jev and you have set a key | OpenRouter; the package servers, when its two libraries are missing | The question, its options and the evidence, with your key ([docs/jev.md](docs/jev.md)) |

## Scope

In scope: the scripts under `AI-Agent/scripts/`, the setup scripts, the pre-commit hook, the plugin installer and its hash checks, and the release archives with their checksums and attestations. Obsidian itself and third-party plugins are out of scope; report those to their own projects.
