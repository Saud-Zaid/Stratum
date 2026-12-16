# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""stratum-* commands: find the vault, then run the matching AI-Agent/scripts tool exactly as `python <script>` would."""
from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path


def find_vault(start: Path | None = None) -> Path:
    """$VAULT when set, else the nearest parent of the working directory that holds AI-Agent/scripts."""
    if os.environ.get("VAULT"):
        return Path(os.environ["VAULT"])
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / "AI-Agent" / "scripts").is_dir():
            return d
    raise SystemExit("stratum: no vault found (run inside a vault, or set VAULT)")


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _default_tiktoken_cache() -> None:
    if os.environ.get("TIKTOKEN_CACHE_DIR"):
        return
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(Path(base) / "tiktoken")


def _warn_stale_lock(vault: Path) -> None:
    """Same advisory as vault-python: a uv.lock newer than the setup stamp warns once and never blocks."""
    import hashlib
    stamp, lock = vault / ".venv" / ".stratum-lock-sha256", vault / "uv.lock"
    try:
        if stamp.is_file() and lock.is_file():
            want = hashlib.sha256(lock.read_bytes()).hexdigest()
            if want != stamp.read_text(encoding="ascii").strip():
                print("stratum: .venv is older than uv.lock - run setup to refresh it.", file=sys.stderr)
    except OSError:
        pass


def run_tool(script: str, argv: list[str] | None = None) -> None:
    vault = find_vault()
    path = vault / "AI-Agent" / "scripts" / script
    if not path.is_file():
        raise SystemExit(f"stratum: {path} not found")
    os.environ.setdefault("VAULT", str(vault))
    os.environ.setdefault("PYTHONUTF8", "1")
    _force_utf8_stdio()
    _default_tiktoken_cache()
    _warn_stale_lock(vault)
    sys.path.insert(0, str(path.parent))
    sys.argv = [str(path), *(sys.argv[1:] if argv is None else argv)]
    runpy.run_path(str(path), run_name="__main__")


def state() -> None: run_tool("state.py")
def audit() -> None: run_tool("audit.py")
def section() -> None: run_tool("section.py")
def outline() -> None: run_tool("outline.py")
def tool_gate() -> None: run_tool("tool_gate.py")
def restore_ready() -> None: run_tool("restore_ready.py")
def entry_map() -> None: run_tool("entry_map.py")


# The frozen command line, cli_version 1 (S2): stratum [--vault PATH] [--envelope] <tool> [tool arguments...].
# The old line, `vault-python AI-Agent/scripts/<tool>.py ...`, is untouched: this one runs the same script.
# Each tool's JSON mode for the envelope: "--json" is a flag that prints JSON, "file" means `--json PATH` writes it,
# None means the envelope carries the tool's stdout lines (data_format lines/1).
TOOLS: dict[str, str | None] = {
    "agent_adapters": None,
    "agent_digest": "--json",
    "apply": None,
    "archclaim": None,
    "archprint": "--json",
    "audit": None,
    "consumer_suites": None,
    "derive_live_arch": None,
    "enable_mcp": None,
    "entry_map": None,
    "export_release": "--json",
    "fx02_session_tax": None,
    "fx05_task_key": None,
    "g02_routing": None,
    "g03_session": None,
    "g04_search": "--json",
    "g07_tokens": None,
    "g10_operations": None,
    "harness": "--json",
    "install_plugins": None,
    "jev_calibrate": "file",
    "jev_client": None,
    "note_migrate": None,
    "outline": None,
    "restore_pre_upgrade": None,
    "restore_ready": None,
    "run_tests": None,
    "section": None,
    "session_analyzer": None,
    "session_budget": None,
    "skill_args": None,
    "state": None,
    "tokmeter": "file",
    "tool_gate": "--json",
    "upgrade_core": None,
    "vault_diagram": None,
    "vault_graph": "--json",
    "vault_mv": "--json",
    "vault_query": "--json",
}
NO_JSON_WITH = {"archprint": ("--against",)}  # options that exclude the tool's JSON flag: the envelope carries lines
CODE = Path(__file__).resolve().parents[2]  # the checkout this package runs from


def tool_script(vault: Path, tool: str) -> Path:
    """The vault's own AI-Agent/scripts/<tool>.py when it has one, else this package's copy (S2 D4)."""
    own = vault / "AI-Agent" / "scripts" / f"{tool}.py"
    return own if own.is_file() else CODE / "AI-Agent" / "scripts" / f"{tool}.py"


def _parser() -> argparse.ArgumentParser:
    from stratum_cli.envelope import CLI_VERSION  # imported here: cli_contract-tests loads this file by its path

    ap = argparse.ArgumentParser(
        prog="stratum",
        allow_abbrev=False,
        description=f"Run one vault tool over a vault (frozen command line, cli_version {CLI_VERSION}).",
        epilog="tools: " + ", ".join(TOOLS),
    )
    ap.add_argument("--vault", type=Path, help="the vault folder (default: $VAULT, else the nearest vault above here)")
    ap.add_argument("--envelope", action="store_true", help="print one JSON envelope instead of the tool's output")
    ap.add_argument("tool", choices=list(TOOLS), metavar="tool", help="one of the tools listed below")
    ap.add_argument("args", nargs=argparse.REMAINDER, help="the tool's own arguments, passed as they are")
    return ap


def stratum(argv: list[str] | None = None) -> None:
    """Parse the frozen options in front of the tool name, then run the tool, plain or in the JSON envelope."""
    ap = _parser()
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if a.vault is not None and not a.vault.is_dir():
        ap.error(f"--vault {a.vault}: not a folder")
    vault = a.vault.resolve() if a.vault is not None else find_vault()
    script = tool_script(vault, a.tool)
    if not a.envelope:
        env = dict(os.environ, VAULT=str(vault), PYTHONUTF8="1")
        raise SystemExit(subprocess.run([sys.executable, str(script), *a.args], env=env, check=False).returncode)
    from stratum_cli.envelope import wrap

    _force_utf8_stdio()
    mode = None if any(x in a.args for x in NO_JSON_WITH.get(a.tool, ())) else TOOLS[a.tool]
    rc, envelope = wrap(script, vault, a.tool, a.args, mode)
    print(json.dumps(envelope, ensure_ascii=False))
    raise SystemExit(rc)
