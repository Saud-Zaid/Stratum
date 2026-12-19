#!/usr/bin/env sh
# setup.sh - install the pinned runtime into .venv from uv.lock, then stamp the lock hash.
set -eu
cd "$(dirname "$0")"

# The vault is a git repository: without git, setup would finish and every later command would fail (S18 O2).
if ! command -v git >/dev/null 2>&1; then
  echo "setup: git is required (https://git-scm.com/downloads)" >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  for d in "$HOME/.local/bin" "$HOME/.cargo/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -x "$d/uv" ]; then PATH="$d:$PATH"; export PATH; break; fi
  done
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "setup: uv is required (https://docs.astral.sh/uv/getting-started/installation/)" >&2
  exit 1
fi

# The first setup downloads Python and the packages; a later one works offline from uv's cache (S18 O2).
if ! uv sync --locked --no-dev --no-editable; then
  echo "setup: uv could not install the runtime (see above). The first setup downloads Python and the packages:" \
    "if you are offline, run sh setup.sh again when you are online." >&2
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
PYTHONUTF8=1 .venv/bin/python -c "import stratum_cli.main" || { echo "setup: stratum_cli failed to import" >&2; exit 1; }
PYTHONUTF8=1 .venv/bin/stratum-state --help >/dev/null 2>&1 || echo "setup: warning: stratum-state --help did not run" >&2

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
echo "setup: done. Run: AI-Agent/vault-python AI-Agent/scripts/state.py"
