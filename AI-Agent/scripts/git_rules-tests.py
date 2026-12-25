#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""git_rules-tests.py (SHW-T44): what git_rules.py refuses in a commit message, and what it lets pass.

Each case writes a message file as git does, in a repository of its own, and runs the tool on it. Every sample of an AI
co-author line stands in this file only. No network, no hook, no file of the vault is changed."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE / "git_rules.py"
os.environ.pop("OBSIDIAN_GIT", None)  # a save by Obsidian sets it, and it would reach every case
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PYTHONUTF8": "1"}
SCISSORS = "------------------------ >8 ------------------------"
ADDRESS = "<noreply@anthropic.com>"
ROBOT = "\U0001f916"
ARABIC = "".join(map(chr, (0x623, 0x636, 0x641, 0x62A, 0x20, 0x645, 0x644, 0x627, 0x62D, 0x638, 0x629)))

R: list = []


def ok(name: str, cond: object, got: object = "") -> None:
    """Record one check."""
    R.append((name, bool(cond), got))


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in a repository of this suite."""
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(
        ["git", *who, *args],
        cwd=repo,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def judge(repo: Path, message: str | bytes) -> tuple[int, str]:
    """(exit code, what it said) of the tool on this message."""
    file = repo / ".git" / "COMMIT_EDITMSG"
    file.write_bytes(message if isinstance(message, bytes) else message.encode("utf-8"))
    return run(repo, "message", str(file))


def run(repo: Path, *args: str) -> tuple[int, str]:
    """(exit code, what it said) of the tool."""
    said = subprocess.run(
        [sys.executable, str(TOOL), *args],
        cwd=repo,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return said.returncode, said.stdout + said.stderr


# (case, the line that is refused)
REFUSED = (
    ("history-sonnet", f"Co-Authored-By: Claude Sonnet 5.5 {ADDRESS}"),
    ("history-opus", f"Co-Authored-By: Claude Opus 5.5 {ADDRESS}"),
    ("history-fable", f"Co-Authored-By: Claude Fable 5.2 {ADDRESS}"),
    ("generated-with-emoji-and-link", f"{ROBOT} Generated with [Claude Code](https://claude.com/claude-code)"),
    ("generated-plain", "Generated with Claude Code"),
    ("generated-with-a-version", "Generated with Claude Code 2.1."),
    ("generated-link-only", f"{ROBOT} Generated with [Claude](https://claude.ai/code)"),
    ("name-alone-with-the-tools-address", f"Co-authored-by: Claude {ADDRESS}"),
    ("another-name-with-the-tools-address", f"Co-authored-by: My Helper {ADDRESS}"),
    ("version-and-unknown-address", "Co-authored-by: Claude Opus 5 <bot@example.invalid>"),
    ("version-only", "Co-authored-by: Claude 4.5 <bot@example.invalid>"),
    ("product-word-no-address", "Co-authored-by: Claude Code"),
    ("small-letters", "co-authored-by: claude haiku 5.5 <NoReply@Anthropic.com>"),
    ("space-before-the-colon", f"Co-Authored-By : Claude Opus 5.5 {ADDRESS}"),
)

# what Obsidian Git writes: one line for each changed file, so a note's name can stand at the start of a line
NAMES = (f"{REFUSED[4][1]}.md", "Generated with Claude 3 tips.md", "Generated with Claude 3.md")
FILES = "vault backup: 2026-12-25 10:00:00\n\nAffected files:\n" + "\n".join(NAMES) + "\n"

# (case, the whole message, which passes)
PASSES = (
    ("a-person", "Add a note\n\nCo-authored-by: Sara Ahmed <sara@example.invalid>\n"),
    ("a-person-with-the-tools-name", "Add a note\n\nCo-authored-by: Claude <claude@example.invalid>\n"),
    ("a-person-with-a-family-name", "Add\n\nCo-authored-by: Claude Monet <monet@example.invalid>\n"),
    ("a-body-about-a-model", "Compare the models\n\nClaude Opus 5.5 answered faster than Claude Sonnet 5.5.\n"),
    ("a-body-that-names-the-trailer", f"Rule\n\nNo line «Co-Authored-By: Claude Opus 5.5 {ADDRESS}» any more.\n"),
    ("generated-by-the-export-script", "Rebuild the index\n\nGenerated with the export script.\n"),
    ("generated-with-a-person", "Minutes\n\nGenerated with Claude, who keeps our books.\n"),
    ("generated-with-text-after-the-name", f"Table\n\n{REFUSED[4][1]} and then rewritten by hand\n"),
    ("generated-and-gone-from-the-footer", f"Footer\n\n«{REFUSED[4][1]}» is gone from the footer\n"),
    ("generated-in-a-bullet", f"Table\n\n- {REFUSED[4][1]}, checked by hand: prices\n"),
    ("generated-with-text-after-the-link", f"Table\n\n{REFUSED[3][1]} and checked by hand\n"),
    ("files-of-an-automatic-save", FILES),
    ("a-comment-line", f"Add a note\n\n# Co-Authored-By: Claude Opus 5.5 {ADDRESS}\n"),
    ("a-comment-line-of-the-other-form", f"Add a note\n\n# {REFUSED[4][1]}\n"),
    ("a-squash-merge", f"Squashed commit of the following:\n\n    Co-Authored-By: Claude Opus 5.5 {ADDRESS}\n"),
    ("arabic", ARABIC + "\n"),
    ("a-merge", "Merge branch 'notes' into main\n"),
    ("obsidian", "vault backup: 2026-12-24 10:00:00\n"),
    ("empty", ""),
    ("not-utf-8", b"note \xff\xfe\n"),
)


def test_refused(repo: Path) -> None:
    """Condition 1: each form stops the save, and the line's number is right."""
    for case, line in REFUSED:
        code, said = judge(repo, f"Add a note\n\nA body.\n{line}\n")
        ok(f"1-refused-{case}", code == 3 and "line 4 of this message" in said, (code, said))
    code, said = judge(repo, f"Add\r\n\r\n{REFUSED[0][1]}\r\n")
    ok("1-refused-with-windows-line-ends", code == 3 and "line 3 " in said, (code, said))
    code, said = judge(repo, f"\ufeff{REFUSED[1][1]}\n{REFUSED[4][1]}\n")
    ok("1-two-lines-are-counted", code == 3 and "lines 1 and 1 more" in said, (code, said))


def test_passes(repo: Path) -> None:
    """Condition 2: right work passes, and nothing is said about it."""
    for case, message in PASSES:
        code, said = judge(repo, message)
        ok(f"2-passes-{case}", (code, said) == (0, ""), (code, said))


def test_comment_character(repo: Path) -> None:
    """Condition 2: the repository's own comment character, and the diff of `git commit -v`."""
    trailer = REFUSED[1][1]
    for value, mark in (("", "#"), (";", ";"), ("auto", "%")):
        git(repo, "config", "core.commentChar", value) if value else None
        code, said = judge(repo, f"Add\n\n{mark} {trailer}\n{mark} {SCISSORS}\n{mark} Do not touch\n{trailer}\n")
        ok(f"2-passes-below-the-scissors-{value or 'default'}", code == 0, (code, said))
        code, said = judge(repo, f"Add\n\n{trailer}\n{mark} {SCISSORS}\ndiff\n")
        ok(f"1-refused-above-the-scissors-{value or 'default'}", code == 3, (code, said))
    git(repo, "config", "--unset", "core.commentChar")


def test_words(repo: Path) -> None:
    """Condition 3: the first line is whole by itself, short, and the same with Obsidian's variable set."""
    code, said = judge(repo, f"Add\n\n{REFUSED[0][1]}\n")
    first = said.split("\n")[0]
    want = "stratum: line 3 of this message names an AI tool as co-author. Remove that line and save again; "
    want += "nothing is lost."
    ok("3-the-first-line", code == 3 and first == want and len(first) < 160, first)
    ENV["OBSIDIAN_GIT"] = "1"
    again = judge(repo, f"Add\n\n{REFUSED[0][1]}\n")
    del ENV["OBSIDIAN_GIT"]
    ok("3-the-same-in-obsidian", again == (code, said), again)


def test_failures(repo: Path) -> None:
    """A failure of the tool is no refusal: its exit code is never 3."""
    code, said = run(repo, "message", str(repo / "gone"))
    ok("3-a-missing-file-is-a-failure", code == 1 and "was not read" in said, (code, said))
    ok("3-bad-arguments-are-a-failure", run(repo)[0] == 2 and run(repo, "other")[0] == 2)
    code, said = run(repo, "--help")
    ok("3-help-answers", code == 0 and "message" in said, (code, said))


def main() -> int:
    """Run the cases in one scratch repository."""
    with tempfile.TemporaryDirectory(prefix="git-rules-") as scratch:
        repo = Path(scratch).resolve()
        git(repo, "init", "-q")
        for test in (test_refused, test_passes, test_comment_character, test_words, test_failures):
            test(repo)
    failed = [r for r in R if not r[1]]
    for name, _, got in failed:
        print(f"FAIL {name} -> {got}")
    print(f"GIT-RULES-TESTS {len(R) - len(failed)}/{len(R)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
