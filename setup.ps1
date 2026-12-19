# setup.ps1 - install the pinned runtime into .venv from uv.lock, then stamp the lock hash.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

# The vault is a git repository: without git, setup would finish and every later command would fail (S18 O2).
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Error "setup: git is required (https://git-scm.com/downloads)"
    exit 1
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    foreach ($d in @((Join-Path $HOME ".local\bin"), (Join-Path $HOME ".cargo\bin"), (Join-Path $(if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $HOME }) "Programs\uv"))) {
        if (Test-Path -LiteralPath (Join-Path $d "uv.exe")) { $env:PATH = "$d;$env:PATH"; break }
    }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "setup: uv is required (https://docs.astral.sh/uv/getting-started/installation/)"
    exit 1
}

# The first setup downloads Python and the packages; a later one works offline from uv's cache (S18 O2).
uv sync --locked --no-dev --no-editable
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine("setup: uv could not install the runtime (see above). The first setup downloads Python and the packages: if you are offline, run setup.ps1 again when you are online.")
    exit $LASTEXITCODE
}

# .venv\.stratum-lock-sha256 lets vault-python.ps1 and state.py notice a lock that moved after setup.
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath "uv.lock").Hash.ToLower()
Set-Content -LiteralPath ".venv\.stratum-lock-sha256" -Value $hash -NoNewline -Encoding ascii

# Tokenizer vocabulary: fetched once, hash-checked and time-bounded; offline runs fall back to estimates.
$prevPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = "AI-Agent\scripts"
$env:PYTHONUTF8 = "1"
try {
    & ".venv\Scripts\python.exe" -c "from _vaultlib import ensure_o200k_cache; print('tokenizer vocabulary:', 'ready' if ensure_o200k_cache() else 'unavailable (offline?)')"
    & ".venv\Scripts\python.exe" -c "import stratum_cli.main"
    if ($LASTEXITCODE -ne 0) { Write-Error "setup: stratum_cli failed to import"; exit 1 }
} finally {
    if ($null -eq $prevPythonPath) { Remove-Item Env:\PYTHONPATH -ErrorAction SilentlyContinue } else { $env:PYTHONPATH = $prevPythonPath }
}

if ((Test-Path ".git") -and (Test-Path ".githooks")) {
    git config core.hooksPath .githooks
    # Read the value back: a git setting that wins, or a failed git config, leaves the commit check off (S19b T-7).
    $hooksPath = (git config --get core.hooksPath 2>$null)
    if ($hooksPath -ne ".githooks") {
        $shown = if ($hooksPath) { $hooksPath } else { "nothing" }
        [Console]::Error.WriteLine("setup: warning: the commit check is off: core.hooksPath reads `"$shown`", not .githooks. Run: git config core.hooksPath .githooks, then git config --show-origin core.hooksPath to see which setting wins.")
    }
}

# Obsidian plugins from the lock, hash-checked. A plugin that cannot be fetched (offline, removed upstream) is left out
# whole and listed with its retry command; setup still finishes.
if (Test-Path -LiteralPath ".obsidian\plugins.lock.json") {
    $prevVault = $env:VAULT
    $env:VAULT = (Get-Location).Path
    try {
        & ".venv\Scripts\python.exe" "AI-Agent\scripts\install_plugins.py"
        if ($LASTEXITCODE -ne 0) { Write-Warning "setup: some plugins are not installed yet; the retry lines above install them later." }
    } finally {
        if ($null -eq $prevVault) { Remove-Item Env:\VAULT -ErrorAction SilentlyContinue } else { $env:VAULT = $prevVault }
    }
}
Write-Host "setup: done. Run: AI-Agent\vault-python.ps1 AI-Agent\scripts\state.py"
exit 0
