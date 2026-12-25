#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Skill args retrieval (2026-10-23, AD10 C12/R3, owner approval): the retrieval
consumer of the MCP-style skill argument contracts. Prints a skill's args block
(input/output/consumer) without loading the SKILL.md body -- agents route by
contract, not by reading whole skill files.

Usage:
  vault-python AI-Agent/scripts/skill_args.py <skill-name>      one skill
  vault-python AI-Agent/scripts/skill_args.py --all             every skill, one line each

A skill is a folder of AI-Agent/skills/ that holds a SKILL.md; any other folder there gets no line. A skill that cannot
give its three parts gets a line of two columns, its name and <the reason>.

Consumer: agents (retrieval path). Contract lives in each SKILL.md frontmatter;
this tool never invents values, it only reads them.
"""

import sys
import json
import os
from pathlib import Path

import yaml

VAULT = Path(__file__).resolve().parent.parent.parent
SKILLS = VAULT / "AI-Agent" / "skills"
PARTS = ("input", "output", "consumer")
# what yaml.safe_load raises on text that is no YAML, or on a value such as the date 2026-99-99
YAML_FAULTS = (yaml.YAMLError, ValueError, TypeError, ArithmeticError, LookupError, AttributeError, RecursionError)


def skill_names() -> list[str]:
    """The folders that hold a SKILL.md, sorted."""
    if not SKILLS.is_dir():
        return []
    return sorted(d.name for d in SKILLS.iterdir() if os.path.isfile(d / "SKILL.md"))


def shown(name: str) -> str:
    """A folder's name on one printed line."""
    if name.isprintable():
        return name
    from privacy_local import shown as escaped  # only for an odd name: the import is not free

    return escaped(name)


def read_args(name: str) -> tuple[object, str]:
    """(the args block, "") or (None, why there is none). Never raises."""
    p = SKILLS / name / "SKILL.md"
    if not os.path.isfile(p):
        return None, "it has no SKILL.md"
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, "its SKILL.md cannot be read as UTF-8"
    except OSError:
        return None, "its SKILL.md cannot be read"
    if "\0" in text:  # UTF-16 without its mark is valid UTF-8 full of zero bytes
        return None, "its SKILL.md cannot be read as UTF-8"
    if not text.startswith("---"):
        return None, "it has no `args`"
    end = text.find("\n---", 3)
    try:
        fm = yaml.safe_load(text[3:end]) if end != -1 else ""
    except YAML_FAULTS:
        fm = ""
    if fm is not None and not isinstance(fm, dict):
        return None, "its properties do not parse"
    args = (fm or {}).get("args")
    return (args, "") if args else (None, "it has no `args`")


def load_args(name: str) -> dict | None:
    """The args block of a skill, None when it has none that can be read."""
    args = read_args(name)[0]
    return args if isinstance(args, dict) else None


def contract(name: str) -> tuple[list[str], str]:
    """(the three parts, each one line of text, "") or ([], the reason)."""
    args, why = read_args(name)
    if why:
        return [], why
    values, bad = [], []
    for part in PARTS:
        value = args.get(part) if isinstance(args, dict) else None
        text = "" if value is None else str(value).strip().replace("\t", " ")
        values.append(text)
        if len(text.splitlines()) != 1:
            bad.append(f"`{part}`")
    if bad:
        return [], f"{', '.join(bad)} missing or not one line of text"
    return values, ""


def main() -> int:
    """The command line."""
    argv = sys.argv[1:]
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv and argv[0].startswith("--") and argv[0] != "--all":
        print(f"skill_args.py: unknown option {argv[0]}", file=sys.stderr)
        return 2
    if argv and argv[0] == "--all":
        for name in skill_names():
            values, why = contract(name)
            cells = [f"<{why}>"] if why else [f"{part}={v}" for part, v in zip(PARTS, values, strict=True)]
            print("\t".join([shown(name), *cells]))
        return 0
    if not argv:
        print("usage: skill_args.py <skill-name> | --all", file=sys.stderr)
        return 2
    a = load_args(argv[0])
    if a is None:
        print(json.dumps({"error": f"skill '{argv[0]}' not found or has no args"}))
        return 1
    print(json.dumps(a, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
