# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Tests for install_plugins.py. No network: the downloader is injected, and every case works in a temporary vault.
Usage: AI-Agent/vault-python AI-Agent/scripts/install_plugins-tests.py"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import install_plugins as IP
from _vaultlib import scrub_git_env

scrub_git_env()  # hook variables must not reach the temporary repository of T22 (impact T53)

R = []
HERE = Path(__file__).resolve().parent


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


MAIN = b"console.log('plugin');\n"
MANI = b'{"id":"demo","version":"1.0.0"}\n'
URL = "https://github.com/o/demo/releases/download/1.0.0/"
lock = {"lock_version": 1, "plugins": {"demo": {"version": "1.0.0", "files": {
    "main.js": {"url": URL + "main.js", "sha256": IP.sha256(MAIN), "normalized_sha256": IP.sha256(IP.normalize_main(MAIN))},
    "manifest.json": {"url": URL + "manifest.json", "sha256": IP.sha256(MANI)}}}}}
ASSETS = {URL + "main.js": MAIN, URL + "manifest.json": MANI}
calls = []


def fetcher(url):
    calls.append(url)
    return ASSETS[url]


tmps = []


def vault():
    d = Path(tempfile.mkdtemp(prefix="instplug-"))
    tmps.append(d)
    return d


try:
    v = vault()
    rows = IP.run(v, lock, fetcher=fetcher)
    ok("T01-installs-every-file-and-writes-exactly-the-bytes", [r[2] for r in rows] == ["INSTALLED", "INSTALLED"] and (v / ".obsidian/plugins/demo/main.js").read_bytes() == MAIN)
    calls.clear()
    rows = IP.run(v, lock, fetcher=fetcher)
    ok("T02-second-run-is-a-no-op-without-network", [r[2] for r in rows] == ["OK", "OK"] and not calls, (rows, calls))

    v2 = vault()
    bad = dict(ASSETS)
    bad[URL + "main.js"] = MAIN + b"evil();"
    rows = IP.run(v2, lock, fetcher=lambda u: bad[u])
    ok(
        "T03-a-tampered-download-is-refused-and-no-file-of-that-plugin-is-written",
        rows[0][2].startswith("REFUSED hash mismatch")
        and rows[1][2].startswith("REFUSED not written")
        and not (v2 / ".obsidian/plugins/demo").exists(),
        rows,
    )
    ok("T04-no-temp-file-is-left-behind", not list((v2 / ".obsidian/plugins/demo").glob(".install-*")))

    v3 = vault()
    rows = IP.run(v3, lock, fetcher=lambda u: (_ for _ in ()).throw(OSError("offline")))
    ok("T05-a-download-failure-is-reported-not-raised", all(r[2].startswith("REFUSED download failed") for r in rows), rows)

    v4 = vault()
    IP.run(v4, lock, fetcher=fetcher)
    (v4 / ".obsidian/plugins/demo/manifest.json").write_bytes(b"{}")
    (v4 / ".obsidian/plugins/demo/main.js").unlink()
    ok("T06-check-reports-missing-and-modified-without-network", [r[2] for r in IP.run(v4, lock, check=True, fetcher=lambda u: (_ for _ in ()).throw(AssertionError("network used")))] == ["MISSING", "MODIFIED"])

    v5 = vault()
    IP.run(v5, lock, fetcher=fetcher)
    (v5 / ".obsidian/plugins/demo/main.js").write_bytes(MAIN + b"\n\n/* nosourcemap */")
    ok("T07-obsidians-nosourcemap-suffix-is-tolerated", IP.file_state(v5, "demo", "main.js", lock["plugins"]["demo"]["files"]["main.js"]) == "OK")
    (v5 / ".obsidian/plugins/demo/main.js").write_bytes(MAIN + b"evil();\n/* nosourcemap */")
    ok("T08-but-a-changed-body-with-the-suffix-is-still-modified", IP.file_state(v5, "demo", "main.js", lock["plugins"]["demo"]["files"]["main.js"]) == "MODIFIED")
    sm = b"body();\n//# sourceMappingURL=data:application/json;base64,AAAA"
    ok("T09-an-inline-source-map-is-normalised-away", IP.normalize_main(sm) == b"body();" and IP.normalize_main(b"body();\n\n/* nosourcemap */") == b"body();")
    ok("T10-sourcemap-marker-inside-code-is-not-cut", IP.normalize_main(b"x='//# sourceMappingURL=';\ny();") == b"x='//# sourceMappingURL=';\ny();")
    pub = b"body();\n//# sourceMappingURL=data:application/json;base64,AAAA\n/* nosourcemap */"
    obs = (
        b"body();\n\n/* nosourcemap */\n/* nosourcemap */"  # Obsidian empties the map line and appends one more comment
    )
    ok(
        "T10b-published-map-then-comment-and-obsidians-copy-normalise-alike",
        IP.normalize_main(pub) == IP.normalize_main(obs) == b"body();",
        [IP.normalize_main(pub)[-40:], IP.normalize_main(obs)[-40:]],
    )
    cs = b"body();\n/* nosourcemap */\n//# sourceMappingURL=data:application/json;base64,AAAA"
    ok(
        "T10c-comment-then-map-line-is-normalised-away",
        IP.normalize_main(cs) == b"body();",
        IP.normalize_main(cs)[-40:],
    )

    v6 = vault()
    rows = IP.run(v6, lock, dry_run=True, fetcher=fetcher)
    ok("T11-dry-run-writes-nothing", [r[2] for r in rows] == ["WOULD-INSTALL"] * 2 and not (v6 / ".obsidian").exists())
    ok("T12-only-filters-by-plugin-id", IP.run(v6, lock, only="other", dry_run=True) == [])

    for u in ("http://github.com/a", "https://evil.example.com/a", "https://user:pw@github.com/a", "ftp://github.com/a", "file:///etc/passwd", "https://github.com.evil.example/a"):
        try:
            IP.check_url(u)
            refused = False
        except ValueError:
            refused = True
        ok(f"T13-refuses-{u}", refused)
    ok("T14-allows-the-release-hosts", all(IP.check_url(u) is None for u in ("https://github.com/o/r/releases/download/1/main.js", "https://objects.githubusercontent.com/x")))

    class R404:  # a redirect to a disallowed host is refused by the handler
        pass
    try:
        IP._SafeRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.example.com/x")
        redirected = True
    except ValueError:
        redirected = False
    ok("T15-a-redirect-to-a-disallowed-host-is-refused", not redirected)

    p = v / "lock.json"
    for name, mutate in (("T16a-lock-with-a-path-traversal-id", lambda l: l["plugins"].__setitem__("../x", l["plugins"]["demo"])),
                         ("T16b-lock-with-an-unknown-file-name", lambda l: l["plugins"]["demo"]["files"].__setitem__("evil.exe", {"url": URL + "e", "sha256": "0" * 64})),
                         ("T16c-lock-with-a-short-hash", lambda l: l["plugins"]["demo"]["files"]["main.js"].__setitem__("sha256", "abc")),
                         ("T16d-lock-with-a-non-github-url", lambda l: l["plugins"]["demo"]["files"]["main.js"].__setitem__("url", "https://evil.example.com/main.js"))):
        broken = json.loads(json.dumps(lock))
        mutate(broken)
        p.write_text(json.dumps(broken), encoding="utf-8")
        try:
            IP.load_lock(p)
            refused = False
        except ValueError:
            refused = True
        ok(name, refused)
    p.write_text(json.dumps(lock), encoding="utf-8")
    ok("T17-a-valid-lock-loads", IP.load_lock(p)["plugins"].keys() == {"demo"})

    _orig_rep, _tries = os.replace, [0]
    def _flaky_rep_ip(a, b):
        _tries[0] += 1
        if _tries[0] < 3:
            raise PermissionError("busy")
        return _orig_rep(a, b)
    _rt = vault()
    try:
        os.replace = _flaky_rep_ip
        IP.write_atomic(_rt / "f.bin", b"abc", retries=4, sleeper=lambda _: None)
    finally:
        os.replace = _orig_rep
    ok("T17b-write-atomic-retries-permission-error",
       _tries[0] == 3 and (_rt / "f.bin").read_bytes() == b"abc" and not list(_rt.glob(".install-*")))

    # an unreachable proxy makes every download fail at once, on every system, with no network used
    OFFLINE = {"https_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}

    def cli(*a: str, root: Path | None = None, extra: dict | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ, VAULT=str(root or v), **(extra or {}))
        return subprocess.run(
            [sys.executable, str(HERE / "install_plugins.py"), *a],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=60,
            check=False,
        )

    ok("T18-cli-check-exit-codes", cli("--check", "--lock", str(p), root=v5).returncode == 1 and cli("--check", "--lock", str(p), root=v).returncode == 0, cli("--check", "--lock", str(p), root=v).stdout[-120:])
    ok("T19-cli-help-rc0-unknown-flag-rc2-broken-lock-rc2", cli("--help").returncode == 0 and cli("--bogus").returncode == 2 and cli("--lock", str(v / "nope.json")).returncode == 2)

    # S6 B2 (D5): a plugin is written whole or not at all, and each plugin left out gets a retry line
    v7 = vault()
    rows = IP.run(
        v7, lock, fetcher=lambda u: ASSETS[u] if u.endswith("main.js") else (_ for _ in ()).throw(OSError("gone"))
    )
    ok(
        "T20-a-failed-manifest-leaves-no-file-of-its-plugin",
        [r[2].split(":")[0] for r in rows] == ["REFUSED not written", "REFUSED download failed"]
        and not (v7 / ".obsidian/plugins/demo").exists(),
        rows,
    )
    two = json.loads(json.dumps(lock))
    two["plugins"]["dead"] = json.loads(json.dumps(lock["plugins"]["demo"]))
    (v / "lock2.json").write_text(json.dumps(two), encoding="utf-8")
    _r = cli("--lock", str(v / "lock2.json"), root=v, extra=OFFLINE)
    ok(
        "T21-one-unreachable-plugin-is-named-with-an-only-retry-line",
        _r.returncode == 1
        and "install_plugins.py --only dead" in _r.stdout
        and "--only demo" not in _r.stdout
        and ["OK", "demo/main.js"] in [ln.split()[:2] for ln in _r.stdout.splitlines()],
        (_r.returncode, _r.stdout[-400:], _r.stderr[-200:]),
    )

    # SHW-T04: one line that counts plugins and files and says how many are enabled, each read from its own list
    v8 = vault()
    pair = json.loads(json.dumps(lock))
    pair["plugins"]["off"] = json.loads(json.dumps(lock["plugins"]["demo"]))
    for pid in pair["plugins"]:
        (v8 / ".obsidian/plugins" / pid).mkdir(parents=True)
        (v8 / ".obsidian/plugins" / pid / "main.js").write_bytes(MAIN)
        (v8 / ".obsidian/plugins" / pid / "manifest.json").write_bytes(MANI)
    (v8 / "lock.json").write_text(json.dumps(pair), encoding="utf-8")

    def count_line(*enabled: str) -> str:
        """The count line of --check when community-plugins.json enables `enabled`."""
        (v8 / ".obsidian/community-plugins.json").write_text(json.dumps(list(enabled)), encoding="utf-8")
        out = cli("--check", "--lock", str(v8 / "lock.json"), root=v8).stdout.splitlines()
        return next((ln for ln in out if ln.startswith("INSTALL-PLUGINS ")), "")

    ok4 = "4 files: ok"
    got = count_line("demo", "not-in-the-lock")
    ok("T23-the-line-counts-plugins-enabled-and-files", got == f"INSTALL-PLUGINS 2 plugins (1 enabled), {ok4}", got)
    got = count_line("demo", "off")
    ok("T24-the-enabled-number-follows-the-enabled-list", got == f"INSTALL-PLUGINS 2 plugins (2 enabled), {ok4}", got)
    (v8 / ".obsidian/plugins/off/main.js").unlink()
    (v8 / ".obsidian/plugins/off/manifest.json").unlink()
    got = count_line("demo")
    ok(
        "T25-a-failed-plugin-is-counted-as-one-plugin",
        got == "INSTALL-PLUGINS 2 plugins (1 enabled), 4 files: 1 plugin failed",
        got,
    )

    # S6 B2 (D5, D14): setup offline on a tree whose modes were dropped (a zipfile extract) finishes, lists the retry
    # and leaves the hook, the wrapper and setup itself executable; uv and the venv's Python are stand-ins
    if os.name != "nt" and shutil.which("sh") and shutil.which("git"):
        st, stub = vault(), vault()
        shutil.copy(HERE.parents[1] / "setup.sh", st / "setup.sh")
        (st / "uv.lock").write_text("lock\n", encoding="utf-8")
        for rel in (".githooks/pre-commit", "AI-Agent/vault-python"):
            (st / rel).parent.mkdir(parents=True, exist_ok=True)
            (st / rel).write_text("#!/bin/sh\n", encoding="utf-8")
        for rel in (".githooks/pre-commit", "AI-Agent/vault-python", "setup.sh"):
            os.chmod(st / rel, 0o644)
        (st / "AI-Agent/scripts").mkdir()
        shutil.copy(HERE / "install_plugins.py", st / "AI-Agent/scripts/install_plugins.py")
        (st / ".obsidian").mkdir()
        (st / ".obsidian/plugins.lock.json").write_text(json.dumps(lock), encoding="utf-8")
        (st / ".venv/bin").mkdir(parents=True)
        (st / ".venv/bin/python").write_text(
            f'#!/bin/sh\ncase "$*" in *stratum_cli*) exit 0 ;; esac\nexec "{sys.executable}" "$@"\n', encoding="utf-8"
        )
        (stub / "uv").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(st / ".venv/bin/python", 0o755)
        os.chmod(stub / "uv", 0o755)
        senv = {k: x for k, x in os.environ.items() if k != "VAULT"}
        senv.update(OFFLINE, PATH=f"{stub}{os.pathsep}{os.environ.get('PATH', '')}")
        subprocess.run(["git", "init", "-q"], cwd=st, env=senv, check=True, timeout=60)
        _s = subprocess.run(
            ["sh", "setup.sh"],
            cwd=st,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=senv,
            timeout=300,
            check=False,
        )
        _x = {
            rel: os.access(st / rel, os.X_OK) for rel in (".githooks/pre-commit", "AI-Agent/vault-python", "setup.sh")
        }
        _hp = subprocess.run(
            ["git", "config", "core.hooksPath"],
            cwd=st,
            env=senv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        ).stdout.strip()
        ok(
            "T22-offline-setup-on-a-0644-tree-exits-0-lists-the-retry-and-makes-the-hook-executable",
            _s.returncode == 0
            and "install_plugins.py --only demo" in _s.stdout
            and all(_x.values())
            and _hp == ".githooks",
            (_s.returncode, _x, _hp, _s.stdout[-400:], _s.stderr[-300:]),
        )
finally:
    for d in tmps:
        shutil.rmtree(d, ignore_errors=True)

failed = [r for r in R if not r[1]]
for name, passed, got in R:
    print(("PASS " if passed else "FAIL ") + name + ("" if passed else f" -> {got}"))
print(f"INSTALL-PLUGINS-TESTS {len(R) - len(failed)}/{len(R)}")
sys.exit(1 if failed else 0)
