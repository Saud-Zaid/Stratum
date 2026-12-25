# setup.ps1 - set up or repair this vault: the tools, a repository, the pinned runtime in .venv (from uv.lock), the
# commit check, the plugins, the first commit and, when asked, your own private repository. It can be run again without
# harm. Run it as .\setup.cmd: a normal Windows machine does not run a script file by itself.
# It mirrors setup.sh step for step; what Python can do is in AI-Agent\scripts\vault_doctor.py. It declares no
# parameters on purpose: the two-dash arguments are read from the list as they are written.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$UvVersion = "0.12.10"

$Usage = @"
usage: .\setup.cmd [--check | --dry-run] [--repair] [--install-tools] [--git-name <name>] [--git-email <email>]
                   [--backup-remote <address>] [--help]
  --check, --dry-run         look only: say what is wrong and how to fix it, change nothing
  --repair                   build the runtime (.venv) again
  --install-tools            install uv when it is missing, with its official installer
  --git-name <name>          the name for this repository's commits
  --git-email <email>        the email for this repository's commits
  --backup-remote <address>  your own private repository: a plain git push then goes there
  --help                     this text
"@

$argv = @($args)
$check = $false; $repair = $false; $install = $false; $hasRemote = $false
$name = ""; $email = ""; $remote = ""
for ($i = 0; $i -lt $argv.Count; $i++) {
    $arg = [string]$argv[$i]
    if ($arg -ceq "--check" -or $arg -ceq "--dry-run") { $check = $true }
    elseif ($arg -ceq "--repair") { $repair = $true }
    elseif ($arg -ceq "--install-tools") { $install = $true }
    elseif (@("--git-name", "--git-email", "--backup-remote") -ccontains $arg) {
        if ($i + 1 -ge $argv.Count) { [Console]::Error.WriteLine($Usage); exit 2 }
        $i++
        if ($arg -ceq "--git-name") { $name = [string]$argv[$i] }
        elseif ($arg -ceq "--git-email") { $email = [string]$argv[$i] }
        else { $remote = [string]$argv[$i]; $hasRemote = $true }
    }
    elseif ($arg -ceq "--help") { Write-Host $Usage; exit 0 }
    else {
        # no value is printed: an address given this way may hold a token
        if ($arg -clike "--*") {
            [Console]::Error.WriteLine("setup: unknown argument: " + [regex]::Match($arg, "^[-a-zA-Z0-9]*").Value)
        }
        else { [Console]::Error.WriteLine("setup: setup takes no argument without an option") }
        [Console]::Error.WriteLine($Usage)
        exit 2
    }
}

# A finding of the shell part: on standard output in the look-only mode, else on standard error.
function Say([string]$line) {
    if ($check) { Write-Host $line } else { [Console]::Error.WriteLine($line) }
}

# Run a native command for its exit code only. Under "Stop", a redirected error line would end the script.
function Test-Quietly([scriptblock]$command) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $command *> $null; return ($LASTEXITCODE -eq 0) }
    catch { return $false }
    finally { $ErrorActionPreference = $previous }
}

# The vault is a git repository: without git, setup would finish and every later command would fail (S18 O2).
# Setup never installs git: it prints the line for this system.
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Say "STOP [git-missing] setup: git is required (https://git-scm.com/downloads)"
    Say "     fix: winget install Git.Git"
    exit 1
}

# uv keeps its Python and its cache under AppData by default, and some apps redirect that folder to one of their own.
$uvHome = Join-Path $HOME ".stratum-uv"
$moved = $false
if (-not $env:UV_PYTHON_INSTALL_DIR) { $env:UV_PYTHON_INSTALL_DIR = Join-Path $uvHome "python"; $moved = $true }
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $uvHome "cache"; $moved = $true }
if ($moved -and -not $check) { Write-Host "setup: uv keeps its Python and its cache in $uvHome, outside AppData" }

function Find-Uv {
    if (Get-Command uv -ErrorAction SilentlyContinue) { return $true }
    $folders = @((Join-Path $HOME ".local\bin"), (Join-Path $HOME ".cargo\bin"),
        (Join-Path $(if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $HOME }) "Programs\uv"))
    if ($env:XDG_BIN_HOME) { $folders = @($env:XDG_BIN_HOME) + $folders }
    foreach ($d in $folders) {
        if (Test-Path -LiteralPath (Join-Path $d "uv.exe")) { $env:PATH = "$d;$env:PATH"; return $true }
    }
    return $false
}

# Say what this run downloads, before the first download. The texts are in one list; a part that is here already is left
# out. Each look works without a network and prints nothing; one that cannot run counts as "not here". It stands after
# the two folders of uv are set, or it would look for Python in another place. A fault in
# here is said in one line and never ends setup.
$list = "AI-Agent/config/setup-downloads.txt"
$noList = "setup: $list is missing or not complete, so setup cannot list every download."
function Show-Downloads {
    $python = ".venv\Scripts\python.exe"
    $parts = @()
    if (Find-Uv) {
        if (-not (Test-Quietly { uv -q --no-cache --no-python-downloads python find --system })) { $parts += "python" }
        if ($repair -or -not (Test-Quietly { uv sync --locked --no-dev --no-editable --check --offline })) { $parts += "packages" }
    }
    elseif ($install) { $parts += @("uv", "python", "packages") }
    else { return }   # setup stops below and downloads nothing
    $before = @($env:PYTHONPATH, $env:PYTHONUTF8, $env:VAULT)
    try {
        $env:PYTHONPATH = "AI-Agent\scripts"
        $env:PYTHONUTF8 = "1"
        $env:VAULT = (Get-Location).Path
        $look = "import sys; from _vaultlib import o200k_cached; sys.exit(not o200k_cached())"
        if (-not (Test-Quietly { & $python -B -c $look })) { $parts += "tokenizer" }
        if ((Test-Path -LiteralPath ".obsidian\plugins.lock.json") -and
            -not (Test-Quietly { & $python -B "AI-Agent\scripts\install_plugins.py" --check })) { $parts += "plugins" }
    } finally {
        # nothing in a variable of the environment removes it, so each one is as it was
        $env:PYTHONPATH = $before[0]; $env:PYTHONUTF8 = $before[1]; $env:VAULT = $before[2]
    }
    if ($parts.Count -eq 0) { return }
    $rows = @()
    try { $rows = @(Get-Content -LiteralPath $list) } catch { }
    $found = @()
    $keys = @("head", "uv", "python", "packages", "tokenizer", "plugins")
    foreach ($row in $rows) {
        $field = ([string]$row).Split([char[]]"|", 3)
        if ($field.Count -ne 3 -or $keys -cnotcontains $field[0] -or -not $field[2].Trim()) { continue }
        $found += $field[0]
        if ($field[0] -ceq "head") { Write-Host $field[2] }
        elseif ($parts -ccontains $field[0]) { Write-Host ("  " + $field[2]) }
    }
    if (@($keys | Where-Object { $found -cnotcontains $_ }).Count -gt 0) {
        Write-Host $noList
    }
}
if (-not $check) { try { Show-Downloads } catch { Write-Host $noList } }

# uv's own installer at one fixed version. It changes no profile and no PATH, and needs no administrator.
if (-not (Find-Uv) -and $install -and -not $check) {
    $env:UV_NO_MODIFY_PATH = "1"
    try { Invoke-RestMethod "https://astral.sh/uv/$UvVersion/install.ps1" | Invoke-Expression }
    catch { [Console]::Error.WriteLine("STOP [uv-install-failed] setup: uv's installer did not finish: $_") }
}
if (-not (Find-Uv)) {
    Say "STOP [uv-missing] setup: uv is required (https://docs.astral.sh/uv/getting-started/installation/)"
    Say "     fix: .\setup.cmd --install-tools"
    exit 1
}

# The look-only mode: nothing is downloaded and nothing is written, in the vault or in uv's cache.
if ($check) {
    if (-not (Test-Path -LiteralPath "AI-Agent\scripts\vault_doctor.py")) { exit 0 }
    if (-not (Test-Quietly { uv -q --no-cache --no-python-downloads python find --system })) {
        Say "STOP [python-missing] setup: no Python that .python-version asks for is here"
        Say "     fix: .\setup.cmd"
        exit 1
    }
    uv run -q --no-cache --no-python-downloads --no-project --isolated AI-Agent\scripts\vault_doctor.py --check
    exit $LASTEXITCODE
}

$offline = "setup: uv could not install the runtime (see above). The first setup downloads Python and the packages: if you are offline, run .\setup.cmd again when you are online."

if (-not (Test-Quietly { uv -q python find --system })) {
    uv -q python install
    if ($LASTEXITCODE -ne 0) { [Console]::Error.WriteLine($offline); exit 1 }
}

# The tool runs outside .venv (--isolated), so that it can move .venv. A tree without it keeps the runtime steps.
# Its exit code is left in $LASTEXITCODE.
function Invoke-Doctor {
    if (-not (Test-Path -LiteralPath "AI-Agent\scripts\vault_doctor.py")) { $global:LASTEXITCODE = 0; return }
    uv run -q --no-project --isolated AI-Agent\scripts\vault_doctor.py @args
}

Invoke-Doctor --recover
if ($LASTEXITCODE -ne 0) { exit 1 }
Invoke-Doctor --prepare
if ($LASTEXITCODE -ne 0) { exit 1 }

if ($repair) {
    Invoke-Doctor --set-aside
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

function Restore-Runtime {
    if ($repair) {
        Invoke-Doctor --restore
        [Console]::Error.WriteLine("setup: the old runtime is back. Fix the fault above, then run .\setup.cmd --repair again.")
    }
}

# The first setup downloads Python and the packages; a later one works offline from uv's cache (S18 O2).
uv sync --locked --no-dev --no-editable
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine($offline)
    Restore-Runtime
    exit 1
}

# .venv\.stratum-lock-sha256 lets vault-python.ps1 and state.py notice a lock that moved after setup.
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath "uv.lock").Hash.ToLower()
Set-Content -LiteralPath ".venv\.stratum-lock-sha256" -Value $hash -NoNewline -Encoding ascii

# Tokenizer vocabulary: fetched once, hash-checked and time-bounded; offline runs fall back to estimates.
$prevPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = "AI-Agent\scripts"
$env:PYTHONUTF8 = "1"
$imported = $false
try {
    & ".venv\Scripts\python.exe" -c "from _vaultlib import ensure_o200k_cache; print('tokenizer vocabulary:', 'ready' if ensure_o200k_cache() else 'unavailable (offline?)')"
    # Smoke test: the installed package imports and the entry point runs.
    & ".venv\Scripts\python.exe" -c "import stratum_cli.main"
    $imported = ($LASTEXITCODE -eq 0)
} finally {
    if ($null -eq $prevPythonPath) { Remove-Item Env:\PYTHONPATH -ErrorAction SilentlyContinue } else { $env:PYTHONPATH = $prevPythonPath }
}
if (-not $imported) {
    [Console]::Error.WriteLine("setup: stratum_cli failed to import")
    Restore-Runtime
    exit 1
}
if (-not (Test-Quietly { & ".venv\Scripts\stratum-state.exe" --help })) {
    [Console]::Error.WriteLine("setup: warning: stratum-state --help did not run")
}
if ($repair) { Invoke-Doctor --drop-old }

# A file on Windows has no executable bit: setup.sh gives the bits back here, and this script has nothing to do.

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

# The identity, the first commit and the backup remote.
$finish = @("--finish")
if ($name) { $finish += "--git-name=$name" }
if ($email) { $finish += "--git-email=$email" }
if ($hasRemote) { $finish += "--backup-remote=$remote" }
Invoke-Doctor @finish
$status = if ($LASTEXITCODE -ne 0) { 1 } else { 0 }

# One summary: done, or the steps still open, each with its command. Only a STOP finding or an unfinished step fails.
Invoke-Doctor --summary
$found = $LASTEXITCODE
if ($found -ne 0 -and $found -ne 3) {
    Write-Host "setup: not finished: fix the STOP lines above, then run .\setup.cmd again. Look again: .\setup.cmd --check"
    exit 1
}
if ($found -eq 3 -or $status -ne 0) {
    Write-Host "setup: done, with the steps above still open."
} else {
    Write-Host "Now tell your agent: Read AGENTS.md and get started."
    Write-Host "setup: done. Run: AI-Agent\vault-python.ps1 AI-Agent\scripts\state.py"
}
Write-Host "To look for faults at any time: .\setup.cmd --check"
exit $status
