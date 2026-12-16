#!/usr/bin/env sh
# setup.sh - install the pinned runtime into .venv from uv.lock, then stamp the lock hash.
set -eu
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  for d in "$HOME/.local/bin" "$HOME/.cargo/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -x "$d/uv" ]; then PATH="$d:$PATH"; export PATH; break; fi
  done
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "setup: uv is required (https://docs.astral.sh/uv/getting-started/installation/)" >&2
  exit 1
fi

uv sync --locked --no-dev --no-editable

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

# An extractor that drops file modes (Python's zipfile, some unzip tools) leaves these at 0644, and git then skips the
# hook without a word: give them back their executable bits before the hook is switched on.
for f in .githooks/pre-commit AI-Agent/vault-python setup.sh; do
  if [ -f "$f" ]; then chmod +x "$f"; fi
done

# -e (not -d): .git is a file in a worktree or submodule.
if [ -e .git ] && [ -d .githooks ]; then
  git config core.hooksPath .githooks
fi

# Obsidian plugins from the lock, hash-checked. A plugin that cannot be fetched (offline, removed upstream) is left out
# whole and listed with its retry command; setup still finishes.
if [ -f .obsidian/plugins.lock.json ]; then
  VAULT="$(pwd)" PYTHONUTF8=1 .venv/bin/python AI-Agent/scripts/install_plugins.py || echo "setup: some plugins are not installed yet; the retry lines above install them later." >&2
fi
echo "setup: done. Run: AI-Agent/vault-python AI-Agent/scripts/state.py"
