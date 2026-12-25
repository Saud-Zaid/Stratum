#!/usr/bin/env sh
# setup.sh - set up or repair this vault: the tools, a repository, the pinned runtime in .venv (from uv.lock), the
# commit check, the plugins, the first commit and, when asked, your own private repository. It can be run again without
# harm. setup.ps1 mirrors it step for step; what Python can do is in AI-Agent/scripts/vault_doctor.py.
set -eu
cd "$(dirname "$0")"

UV_VERSION=0.12.10

usage() {
  cat <<'USAGE'
usage: sh setup.sh [--check | --dry-run] [--repair] [--install-tools] [--git-name <name>] [--git-email <email>]
                   [--backup-remote <address>] [--help]
  --check, --dry-run         look only: say what is wrong and how to fix it, change nothing
  --repair                   build the runtime (.venv) again
  --install-tools            install uv when it is missing, with its official installer
  --git-name <name>          the name for this repository's commits
  --git-email <email>        the email for this repository's commits
  --backup-remote <address>  your own private repository: a plain git push then goes there
  --help                     this text
USAGE
}

check='' repair='' install='' name='' email='' remote='' has_remote=''
while [ $# -gt 0 ]; do
  case "$1" in
    --check | --dry-run) check=1 ;;
    --repair) repair=1 ;;
    --install-tools) install=1 ;;
    --git-name | --git-email | --backup-remote)
      if [ $# -lt 2 ]; then usage >&2; exit 2; fi
      case "$1" in
        --git-name) name=$2 ;;
        --git-email) email=$2 ;;
        --backup-remote) remote=$2 has_remote=1 ;;
      esac
      shift
      ;;
    --help) usage; exit 0 ;;
    *)
      # no value is printed: an address given this way may hold a token
      case "$1" in
        --*) echo "setup: unknown argument: ${1%%[!-a-zA-Z0-9]*}" >&2 ;;
        *) echo "setup: setup takes no argument without an option" >&2 ;;
      esac
      usage >&2
      exit 2
      ;;
  esac
  shift
done

# A finding of the shell part: on standard output in the look-only mode, else on standard error.
say() {
  if [ -n "$check" ]; then echo "$1"; else echo "$1" >&2; fi
}

os=$(uname -s 2>/dev/null || echo Linux)

# Git Bash on Windows: the runtime there is .venv\Scripts, which this script does not make. Its twin does.
case "$os" in
  MINGW* | MSYS* | CYGWIN*)
    say "STOP [windows-shell] setup: on Windows, setup.cmd sets Stratum up. Nothing was changed."
    say "     fix: ./setup.cmd --install-tools"
    exit 1
    ;;
esac

# The vault is a git repository: without git, setup would finish and every later command would fail (S18 O2).
# Setup never installs git: it prints the line for this system.
# A new Mac has a `git` that only stands in for it and fails, so git has to answer, not only be there.
if ! git --version >/dev/null 2>&1; then
  say "STOP [git-missing] setup: git is required (https://git-scm.com/downloads)"
  case "$os" in
    Darwin) say "     fix: xcode-select --install || brew install git" ;;
    *)
      say "     fix (Debian, Ubuntu): sudo apt-get install git"
      say "     fix (Fedora): sudo dnf install git"
      ;;
  esac
  exit 1
fi

find_uv() {
  command -v uv >/dev/null 2>&1 && return 0
  for d in "${XDG_BIN_HOME:-$HOME/.local/bin}" "$HOME/.local/bin" "$HOME/.cargo/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -x "$d/uv" ]; then PATH="$d:$PATH"; export PATH; return 0; fi
  done
  return 1
}

# uv's own installer at one fixed version. It changes no shell profile and no PATH, and needs no administrator.
install_uv() {
  installer=$(mktemp)
  url="https://astral.sh/uv/$UV_VERSION/install.sh"
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf "$url" -o "$installer" || return 1
  elif command -v wget >/dev/null 2>&1; then
    wget -qO "$installer" "$url" || return 1
  else
    return 1
  fi
  UV_NO_MODIFY_PATH=1 sh "$installer" || return 1
  rm -f "$installer"
}

# Say what this run downloads, before the first download. The texts are in one list; a part that is here already is left
# out. Each look works without a network and prints nothing; one that cannot run counts as not here. The body is a
# subshell, and the call has its own `||`: a fault in here is said in one line and never ends setup.
list=AI-Agent/config/setup-downloads.txt
no_list="setup: $list is missing or not complete, so setup cannot list every download."
say_downloads() (
  parts='' found=''
  if find_uv; then
    if ! uv -q --no-cache --no-python-downloads python find --system >/dev/null 2>&1; then parts=' python'; fi
    if [ -n "$repair" ] || ! uv sync --locked --no-dev --no-editable --check --offline >/dev/null 2>&1; then
      parts="$parts packages"
    fi
  elif [ -n "$install" ]; then
    parts=' uv python packages'
  else
    exit 0   # setup stops below and downloads nothing
  fi
  if ! PYTHONPATH="AI-Agent/scripts" .venv/bin/python -B -c \
    "import sys; from _vaultlib import o200k_cached; sys.exit(not o200k_cached())" >/dev/null 2>&1; then
    parts="$parts tokenizer"
  fi
  if [ -f .obsidian/plugins.lock.json ] && ! VAULT="$(pwd)" PYTHONUTF8=1 .venv/bin/python -B \
    AI-Agent/scripts/install_plugins.py --check >/dev/null 2>&1; then
    parts="$parts plugins"
  fi
  if [ -z "$parts" ]; then exit 0; fi
  if [ -f "$list" ] && [ -r "$list" ]; then
    cr=$(printf '\r')
    while IFS='|' read -r key _ text || [ -n "$key" ]; do
      text=${text%"$cr"}
      case "$key" in head | uv | python | packages | tokenizer | plugins) ;; *) continue ;; esac
      if [ -z "$text" ]; then continue; fi
      found="$found $key"
      if [ "$key" = head ]; then echo "$text"; fi
      case "$parts " in *" $key "*) echo "  $text" ;; esac
    done < "$list"
  fi
  for key in head uv python packages tokenizer plugins; do
    case "$found " in
      *" $key "*) ;;
      *)
        echo "$no_list"
        break
        ;;
    esac
  done
)
if [ -z "$check" ]; then say_downloads || echo "$no_list"; fi

if ! find_uv && [ -n "$install" ] && [ -z "$check" ]; then
  install_uv || echo "STOP [uv-install-failed] setup: uv's installer did not finish (see above)" >&2
fi
if ! find_uv; then
  say "STOP [uv-missing] setup: uv is required (https://docs.astral.sh/uv/getting-started/installation/)"
  say "     fix: sh setup.sh --install-tools"
  exit 1
fi

# The look-only mode: nothing is downloaded and nothing is written, in the vault or in uv's cache.
if [ -n "$check" ]; then
  [ -f AI-Agent/scripts/vault_doctor.py ] || exit 0
  if ! uv -q --no-cache --no-python-downloads python find --system >/dev/null 2>&1; then
    echo "STOP [python-missing] setup: no Python that .python-version asks for is here"
    echo "     fix: sh setup.sh"
    exit 1
  fi
  status=0
  uv run -q --no-cache --no-python-downloads --no-project --isolated AI-Agent/scripts/vault_doctor.py --check ||
    status=$?
  exit "$status"
fi

offline="setup: uv could not install the runtime (see above). The first setup downloads Python and the packages: if \
you are offline, run sh setup.sh again when you are online."

if ! uv -q python find --system >/dev/null 2>&1; then
  if ! uv -q python install; then
    echo "$offline" >&2
    exit 1
  fi
fi

# The tool runs outside .venv (--isolated), so that it can move .venv. A tree without it keeps the runtime steps.
doctor() {
  [ -f AI-Agent/scripts/vault_doctor.py ] || return 0
  uv run -q --no-project --isolated AI-Agent/scripts/vault_doctor.py "$@"
}

doctor --recover
doctor --prepare || exit 1

if [ -n "$repair" ]; then
  doctor --set-aside || exit 1
fi

give_back() {
  if [ -n "$repair" ]; then
    doctor --restore || true
    echo "setup: the old runtime is back. Fix the fault above, then run sh setup.sh --repair again." >&2
  fi
}

# The first setup downloads Python and the packages; a later one works offline from uv's cache (S18 O2).
if ! uv sync --locked --no-dev --no-editable; then
  echo "$offline" >&2
  give_back
  exit 1
fi

# .venv/.stratum-lock-sha256 lets vault-python and state.py notice a lock that moved after setup (U-49).
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum uv.lock | cut -d' ' -f1 > .venv/.stratum-lock-sha256
else
  shasum -a 256 uv.lock | cut -d' ' -f1 > .venv/.stratum-lock-sha256
fi

# Fetch the tokenizer vocabulary once, hash-checked and time-bounded; offline runs fall back to estimates.
PYTHONPATH="AI-Agent/scripts" .venv/bin/python -c "from _vaultlib import ensure_o200k_cache; print('tokenizer vocabulary:', 'ready' if ensure_o200k_cache() else 'unavailable (offline?)')" || true

# Smoke test: the installed package imports and the entry point runs.
if ! PYTHONUTF8=1 .venv/bin/python -c "import stratum_cli.main"; then
  echo "setup: stratum_cli failed to import" >&2
  give_back
  exit 1
fi
PYTHONUTF8=1 .venv/bin/stratum-state --help >/dev/null 2>&1 || echo "setup: warning: stratum-state --help did not run" >&2
if [ -n "$repair" ]; then
  doctor --drop-old
fi

# An extractor that drops file modes (Python's zipfile, some unzip tools) leaves executables at 0644, and git then skips
# a hook without a word: give the bit back to the four below and to every file release_manifest.json marks 755,
# before the hook is switched on.
{
  printf '%s\n' .githooks/pre-commit .githooks/pre-push AI-Agent/vault-python setup.sh
  [ -f release_manifest.json ] && PYTHONUTF8=1 .venv/bin/python -c "import json; m = json.load(open('release_manifest.json', encoding='utf-8')); print('\n'.join(r for r, e in m['files'].items() if e.get('mode') == '755'))"
} | while IFS= read -r f; do
  if [ -f "$f" ]; then chmod +x "$f"; fi
done

# -e (not -d): .git is a file in a worktree or submodule.
if [ -e .git ] && [ -d .githooks ]; then
  git config core.hooksPath .githooks || true
  # Read the value back: a git setting that wins over this repository's (an environment or global override), or a
  # git config that failed, leaves the commit check off without a word (S19b T-7). Setup still finishes.
  hooks_path="$(git config --get core.hooksPath 2>/dev/null || true)"
  if [ "$hooks_path" != ".githooks" ]; then
    echo "setup: warning: the commit check is off: core.hooksPath reads \"${hooks_path:-nothing}\", not .githooks." \
      "Run: git config core.hooksPath .githooks, then git config --show-origin core.hooksPath to see which setting wins." >&2
  fi
fi

# Obsidian plugins from the lock, hash-checked. A plugin that cannot be fetched (offline, removed upstream) is left out
# whole and listed with its retry command; setup still finishes.
if [ -f .obsidian/plugins.lock.json ]; then
  VAULT="$(pwd)" PYTHONUTF8=1 .venv/bin/python AI-Agent/scripts/install_plugins.py || echo "setup: some plugins are not installed yet; the retry lines above install them later." >&2
fi

# The identity, the first commit and the backup remote, once the executable bits are back.
set -- --finish
if [ -n "$name" ]; then set -- "$@" "--git-name=$name"; fi
if [ -n "$email" ]; then set -- "$@" "--git-email=$email"; fi
if [ -n "$has_remote" ]; then set -- "$@" "--backup-remote=$remote"; fi
status=0
doctor "$@" || status=1

# One summary: done, or the steps still open, each with its command. Only a STOP finding or an unfinished step fails.
found=0
doctor --summary || found=$?
if [ "$found" != 0 ] && [ "$found" != 3 ]; then
  echo "setup: not finished: fix the STOP lines above, then run sh setup.sh again. Look again: sh setup.sh --check"
  exit 1
fi
if [ "$found" = 3 ] || [ "$status" != 0 ]; then
  echo "setup: done, with the steps above still open."
else
  echo "Now tell your agent: Read AGENTS.md and get started."
  echo "setup: done. Run: AI-Agent/vault-python AI-Agent/scripts/state.py"
fi
echo "To look for faults at any time: sh setup.sh --check"
exit "$status"
