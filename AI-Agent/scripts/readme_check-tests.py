#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""readme_check-tests.py: the README checks on a passing README, on one fault at a time, and on the shipped README."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import readme_check as RC

R: list[tuple[str, bool, object]] = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), got))


ONE = "A vault for agents, checked by a gate."
BODY = "\n\n".join(f"## {s}\n\nText for {s}." for s in RC.SECTIONS)
GOOD = (
    f"# Stratum\n\n{ONE}\n\n"
    "[![CI](https://github.com/Saud-Zaid/Stratum/actions/workflows/ci.yml/badge.svg)](LICENSE)\n\n"
    "See [the license](LICENSE), [help](#getting-help) and ![a diagram](docs/d.svg).\n\n"
    '<picture><source srcset="docs/d.svg"><img src="docs/d.svg" alt="A diagram"></picture>\n\n'
    "```sh\n./setup.sh\nAI-Agent/scripts/tool.py --help\n```\n\n" + BODY + "\n"
)
tmps: list[Path] = []


def tree(readme: str, abstract: str = ONE) -> Path:
    d = Path(tempfile.mkdtemp(prefix="readme-check-"))
    tmps.append(d)
    (d / "docs").mkdir()
    (d / "AI-Agent/scripts").mkdir(parents=True)
    for f in ("LICENSE", "setup.sh", "docs/d.svg", "AI-Agent/scripts/tool.py"):
        (d / f).write_text("x\n", encoding="utf-8")
    (d / "CITATION.cff").write_text(f'title: "Stratum"\nabstract: "{abstract}"\n', encoding="utf-8")
    (d / "README.md").write_text(readme, encoding="utf-8", newline="")
    return d


def faults(readme: str, abstract: str = ONE) -> list[str]:
    return RC.check(tree(readme, abstract))


try:
    ok("T01-a-good-readme-passes", faults(GOOD) == [], faults(GOOD))
    long = GOOD.replace(ONE, "x" * 130)
    ok("T02-a-one-liner-of-120-characters-or-more-fails", any("under 120" in f for f in faults(long, "x" * 130)))
    ok("T03-a-one-liner-unlike-the-citation-abstract-fails", any("abstract" in f for f in faults(GOOD, "Other words.")))
    ok(
        "T04-a-missing-section-fails",
        "section missing: ## Maintainer" in faults(GOOD.replace("## Maintainer", "## Owner")),
    )
    swapped = (
        GOOD.replace("## Plugins", "## TMP").replace("## Quickstart", "## Plugins").replace("## TMP", "## Quickstart")
    )
    ok("T05-sections-out-of-order-fail", any("out of order" in f for f in faults(swapped)), faults(swapped))
    ok("T06-a-dead-relative-link-fails", "link does not resolve: NOPE.md" in faults(GOOD + "[x](NOPE.md)\n"))
    ok("T07-a-dead-anchor-fails", "link does not resolve: #nowhere" in faults(GOOD + "[x](#nowhere)\n"))
    ok("T08-an-image-without-alt-text-fails", any("alt text" in f for f in faults(GOOD.replace("![a diagram]", "![]"))))
    ok(
        "T09-an-img-tag-without-alt-fails",
        any("<img> without" in f for f in faults(GOOD.replace(' alt="A diagram"', ""))),
    )
    ok(
        "T10-a-code-block-without-a-language-fails",
        any("names no language" in f for f in faults(GOOD.replace("```sh", "```"))),
    )
    ok(
        "T11-a-shell-block-naming-a-missing-script-fails",
        any("gone.py does not exist" in f for f in faults(GOOD.replace("tool.py", "gone.py"))),
    )
    ok("T12-a-readme-over-12-kb-fails", any("over the" in f for f in faults(GOOD + "<!-- " + "x" * 13000 + " -->\n")))
    bad_badge = GOOD.replace("](LICENSE)\n\nSee", "](https://example.org)\n\nSee").replace(
        "github.com/Saud-Zaid/Stratum/", "x.org/"
    )
    ok("T13-a-badge-pointing-elsewhere-fails", any("badge" in f for f in faults(bad_badge)), faults(bad_badge))
    d = tree(GOOD.replace("## Maintainer", "## Owner"))
    warn = subprocess.run(
        [sys.executable, str(HERE / "readme_check.py"), "--root", str(d), "--warn"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    block = subprocess.run(
        [sys.executable, str(HERE / "readme_check.py"), "--root", str(d)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    ok(
        "T14-warn-form-exits-0-and-blocking-form-exits-1",
        warn.returncode == 0 and block.returncode == 1 and "[readme-check] warn" in warn.stdout,
        (warn.stdout, block.stdout),
    )
    ov = HERE.parent / "release-overlay"
    if (ov / "README.md").is_file():
        ok("T15-the-shipped-readme-passes", RC.check(ov, [HERE.parents[1]]) == [], RC.check(ov, [HERE.parents[1]]))
    else:
        ok("T15-the-shipped-readme-passes", RC.check(HERE.parents[1]) == [], RC.check(HERE.parents[1]))
finally:
    for t in tmps:
        shutil.rmtree(t, ignore_errors=True)

print(f"README-CHECK-TESTS {sum(c for _, c, _ in R)}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(0 if all(c for _, c, _ in R) else 1)
