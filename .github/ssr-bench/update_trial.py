#!/usr/bin/env python3
"""A member's update from a published release to the next one, with the member's own edits (SSR-T01, condition 14).

Usage:
  update_trial.py --tree <release tree> --folder <folder on disk> [--from-release v1.0.0-beta.17]
                  [--release-url URL] [--offline] [case ...]

The tree is copied, its VERSION set to the next one and its manifest rewritten as ci.yml does for N+1. Then the tree's
own member_trial.py runs `update` once for each case: plain, edited-pre-commit, edited-library, autocrlf. In the last
three, the member edits the file (or sets core.autocrlf=true) before the first notes; after the update a note is saved,
the update is undone, and one more note is saved. After the update and after the undo, the audit that uses its store,
cold and warm, must print what `--no-cache` prints (SSR-T01 condition 18). With --offline nothing is fetched from outside this machine: uv uses
its cache, and setup leaves out the plugins it cannot get. Exit 0 when every case passed, 1 otherwise, 2 for bad usage.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

CASES = ("plain", "edited-pre-commit", "edited-library", "autocrlf")
BUMP = """
import re, sys
from pathlib import Path
tree = Path(sys.argv[1])
sys.path.insert(0, str(tree / "AI-Agent/scripts"))
import export_release as E
head, n = re.match(r"^(.*?)(\\d+)$", (tree / "VERSION").read_text(encoding="utf-8").strip()).groups()
(tree / "VERSION").write_text(f"{head}{int(n) + 1}\\n", encoding="utf-8", newline="")
E.write_manifest(tree)
E.build_archives(tree, Path(sys.argv[2]))
print("next version", (tree / "VERSION").read_text(encoding="utf-8").strip())
"""


def next_tree(tree: Path, folder: Path) -> tuple[Path, Path]:
    """A copy of the tree that calls itself the next version, and its full.zip."""
    target = folder / "next"
    shutil.copytree(tree, target, symlinks=True, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
    # the exporter needs the tree's libraries, which uv brings, as in ci.yml
    command = ["uv", "run", "--quiet", "--no-dev", "python", "-c", BUMP, str(target), str(folder / "dist")]
    subprocess.run(command, cwd=target, check=True)
    shutil.rmtree(target / ".venv", ignore_errors=True)
    return target, folder / "dist" / "full.zip"


def trial_module(tree: Path) -> ModuleType:
    """The tree's member_trial.py as a module."""
    spec = importlib.util.spec_from_file_location("member_trial", tree / ".github/scripts/member_trial.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["member_trial"] = module
    spec.loader.exec_module(module)
    return module


EXPECTED = {  # (hook, path, exit code) of the runner at the save after the update
    "plain": {("pre-commit", "fast", "10"), ("commit-msg", "fast", "10")},
    "edited-pre-commit": {("commit-msg", "fast", "10")},  # the member's hook of beta.17 stays, and asks no runner
    "edited-library": {("pre-commit", "chain", "4"), ("commit-msg", "chain", "4")},
    "autocrlf": {("pre-commit", "fast", "10"), ("commit-msg", "fast", "10")},
}
EDITS = {  # case -> (file of .githooks, text that is there, what the member makes of it)
    "edited-pre-commit": ("pre-commit", "\nexit 0\n", "\necho member-line >&2\nexit 0\n"),
    "edited-library": ("stratum-hooklib.sh", "the commit goes on", "the commit goes on, as I like it,"),
}


def traced_save(m: ModuleType, trial: object, vault: Path, message: str) -> tuple[str, set]:
    """A commit through the hook: what it printed, and which paths the runner says decided."""
    trace = trial.folder / "trace.txt"
    trace.unlink(missing_ok=True)
    trial.env["STRATUM_HOOK_TRACE"] = str(trace)
    text = m.save(trial, vault, message)
    lines = trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []
    return text, {tuple(line.split("\t")[:3]) for line in lines}


def audits_equal(m: ModuleType, trial: object, vault: Path, when: str) -> None:
    """The audit cold, warm and with --no-cache: the same findings, summary and exit code."""
    for store in (vault / "AI-Agent/state").glob("vault-index.sqlite3*"):
        store.unlink()
    command = [m.vault_python(vault), "-B", "AI-Agent/scripts/audit.py", "--min", "info", "--limit", "100000"]
    seen = []
    for extra in ([], [], ["--no-cache"]):
        r = trial.run([*command, *extra], vault, want=None, VAULT=str(vault))
        found = sorted(x for x in r.text.splitlines() if x.split("\t")[0] in ("info", "warn", "error") or x.startswith("SUMMARY"))
        seen.append((r.code, found))
    trial.check(f"the audit with its store equals --no-cache {when}, cold and warm",
                seen[0] == seen[1] == seen[2] and any(x.startswith("SUMMARY") for x in seen[2][1]),
                sorted(set(seen[0][1]) ^ set(seen[2][1]) | set(seen[1][1]) ^ set(seen[2][1]))[:3])


def with_checks(m: ModuleType, case: str) -> type:
    """member_trial's update with the trace of the runner, and a commit after the undo."""

    class Checked(m.Update):
        def save_after(self) -> None:
            super().save_after()
            # a note that the trial's undo already counts as written after the update
            m.write(self.vault / "00-Inbox/private-two.md", m.note("Private note two", "Again.", "privacy: private"))
            text, paths = traced_save(m, self.t, self.vault, "a traced note")
            self.t.check(f"the paths are {sorted(EXPECTED[case])}", paths == EXPECTED[case], sorted(paths))
            self.t.check("no warning of a broken runner", "hook_run.py failed" not in text, text[-600:])
            audits_equal(m, self.t, self.vault, "after the update")

        def run(self) -> None:
            super().run()
            self.t.stage("one more commit after the undo", self.once_more, ("undo the update",))

        def once_more(self) -> None:
            m.write(self.vault / "00-Inbox/after-undo.md", m.note("After the undo", "Still works."))
            text, _ = traced_save(m, self.t, self.vault, "a note after the undo")
            self.t.check("no warning of a broken runner after the undo", "hook_run.py failed" not in text)
            audits_equal(m, self.t, self.vault, "after the undo")

    return Checked


def edited_update(m: ModuleType, case: str) -> type:
    """The same, for a member who edited a hook or the library, or who has core.autocrlf=true."""

    class Edited(with_checks(m, case)):
        def first_notes(self) -> None:
            vault = self.vault
            if case == "autocrlf":
                self.t.git(vault, "config", "core.autocrlf", "true")
            else:
                name, old, new = EDITS[case]
                file = vault / ".githooks" / name
                text = file.read_bytes().decode("utf-8")
                self.t.check(f"{name} holds the text to edit", old in text)
                m.write(file, text.replace(old, new, 1))
            super().first_notes()

        def update(self) -> None:
            # a file that the member edited is kept, so the plain trial's «same as the release» checks do not hold
            t, vault = self.t, self.vault
            folder = vault / ".vault-release/backups"
            there = set(folder.glob("*.zip"))
            engine = [m.vault_python(vault), "-B", "AI-Agent/scripts/upgrade_core.py", "--from", self.args.archive]
            r = t.run([*engine, "--yes"], vault, want=None, VAULT=str(vault))
            self.backups = set(folder.glob("*.zip")) - there
            self.after = m.version_of(vault)
            t.check(f"the update changed the version {self.before}", self.after != self.before, r.text[-300:])
            t.check("the update ended with GATE CLEAR", "UPGRADE verify: GATE CLEAR" in r.text)
            kept = EDITS.get(case, ("",))[0]
            conflicts = [
                line.split()[1].rstrip(":") for line in r.text.splitlines() if line.split()[:1] == ["CONFLICT"]
            ]
            wanted = [f".githooks/{kept}"] if kept else []
            t.check(f"the update kept only the member's file: {wanted}", conflicts == wanted, conflicts)
            t.check("its exit code says so", r.code == (1 if kept else 0), r.code)

        def save_after(self) -> None:
            t, vault = self.t, self.vault
            self.saved = t.git(vault, "rev-parse", "HEAD")
            for name in ("pre-commit", "commit-msg", "stratum-hooklib.sh"):
                ours = (vault / ".githooks" / name).read_bytes().replace(b"\r", b"")
                new = (self.new / "release" / ".githooks" / name).read_bytes().replace(b"\r", b"")
                kept = EDITS.get(case, ("",))[0] == name
                t.check(
                    f"{name} is {'the edited one' if kept else 'the one of the new release'}", (ours != new) == kept
                )
            m.write(vault / "00-Inbox/private-two.md", m.note("Private note two", "Mine too.", "privacy: private"))
            m.write(vault / "00-Inbox/local-note.md", m.note("Local note", m.SECRET, "privacy: local"))
            text, paths = traced_save(m, t, vault, "the update and two notes")
            t.check(f"the paths are {sorted(EXPECTED[case])}", paths == EXPECTED[case], sorted(paths))
            t.check("no warning of a broken runner", "hook_run.py failed" not in text, text[-600:])
            if case == "edited-pre-commit":
                t.check("the member's line ran", "member-line" in text)
            audits_equal(m, t, vault, "after the update")

    return Edited


def one_case(m: ModuleType, case: str, built: tuple[Path, Path], folder: Path, args: argparse.Namespace) -> int:
    """Run one case through member_trial's own command."""
    update = m.Update
    m.Update = with_checks(m, case) if case == "plain" else edited_update(m, case)
    (folder / case).mkdir(parents=True)
    try:
        command = ["update", "--from-release", args.from_release, "--release-url", args.release_url]
        command += ["--tree", str(built[0]), "--archive", str(built[1]), "--folder", str(folder / case)]
        return m.main(command)
    finally:
        m.Update = update


def main() -> int:
    """See the module text."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--folder", required=True, type=Path)
    ap.add_argument("--from-release", default="v1.0.0-beta.17")
    ap.add_argument("--release-url", default="https://github.com/Saud-Zaid/Stratum/releases/download")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("cases", nargs="*", choices=[*CASES, []], help="default: all")
    args = ap.parse_args()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.pop("PYTHONUTF8", None)  # a member has none
    if args.offline:
        closed = "http://127.0.0.1:9"  # nothing listens there
        os.environ.update(UV_OFFLINE="1", HTTP_PROXY=closed, HTTPS_PROXY=closed, NO_PROXY="127.0.0.1,localhost")
    built = next_tree(args.tree.resolve(), folder)
    module = trial_module(built[0])
    results = {case: one_case(module, case, built, folder, args) for case in args.cases or CASES}
    print("UPDATE-TRIAL " + " ".join(f"{case}={code}" for case, code in results.items()))
    shutil.rmtree(built[0], ignore_errors=True)
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
