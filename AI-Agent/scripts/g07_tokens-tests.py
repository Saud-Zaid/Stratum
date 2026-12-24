# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for g07_tokens (2026-10-23, AD10 C15 stage 4): the named token counter
(tiktoken o200k_base). Tests tokens_of on controlled strings (including Arabic),
file_tokens on a temp file, and main() output shape with --total. No vault writes.
Usage: g07_tokens-tests"""
import contextlib
import io
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from _vaultlib import VOCABULARY_MISSING, ConnectionGuard, o200k_cached

# Without the vocabulary the cases that count are skipped, and no program may try to fetch it (SHW-T15). The guard
# starts before the import below, so it sees that one too.
GUARD = None if o200k_cached() else ConnectionGuard()
import g07_tokens as T

R = []


def ok(name, cond, got=""):
    R.append((name, bool(cond), got))


e = None if GUARD else T.enc()


def vok(name: str, case: Callable[[], tuple]) -> None:
    """ok(), run only where the tokenizer vocabulary is installed; case() gives (condition, what was got)."""
    if GUARD:
        print(f"SKIP {name}: {VOCABULARY_MISSING}")
    else:
        ok(name, *case())


def printed(*args: str) -> str:
    """What main() prints for these arguments."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        T.main(list(args))
    return buf.getvalue()


def count(text: str) -> int:
    return T.tokens_of(text, e)


# T1: encoding is o200k_base (first-party method, re-baselines g06 if changed)
ok("T1-encoding", T.ENCODING == "o200k_base", T.ENCODING)

# T2: empty string -> 0 tokens
vok("T2-empty", lambda: (count("") == 0, count("")))

# T3: ASCII word counts > 0 and deterministic
vok("T3-ascii", lambda: (0 < count("hello world") == count("hello world"), count("hello world")))

# T4: plain text counts > 0
vok("T4-text", lambda: (count("the first section") > 0, count("the first section")))

# T5: longer text -> more tokens
vok("T5-monotonic", lambda: (count("hello " * 10) > count("hello"), "not monotonic"))

# T6: file_tokens reads a temp file (utf-8, errors=replace)
TMP = Path(tempfile.mkdtemp())
f = TMP / "sample.md"
f.write_text("# Headings\nSome content\n", encoding="utf-8")
vok("T6-file", lambda: (T.file_tokens(f, e) > 0, T.file_tokens(f, e)))

# T7: default encoding arg (no _e passed) gives the same count for the same string
vok("T7-default-enc", lambda: (T.tokens_of("hello world") == count("hello world"), T.tokens_of("hello world")))

# T8: main() prints "<tokens> <path>" per file, with --total a TOTAL row
one, two = TMP / "one.md", TMP / "two.md"
one.write_text("hello world", encoding="utf-8")
two.write_text("second file content", encoding="utf-8")
vok("T8-total-row", lambda: (printed(str(one), "--total").splitlines()[-1].startswith("TOTAL "),
                             printed(str(one), "--total")))

# T9: per-file row shows the same count as file_tokens
vok("T9-per-file", lambda: (int(printed(str(one), "--total").split()[0]) == T.file_tokens(one, e),
                            printed(str(one), "--total")))


def _total_is_the_sum() -> tuple[bool, list[str]]:
    rows = printed(str(one), str(two), "--total").strip().splitlines()
    return int(rows[-1].split()[1]) == sum(int(row.split()[0]) for row in rows[:-1]), rows


# T10: TOTAL equals sum of per-file rows
vok("T10-sum", _total_is_the_sum)

# T11: no args -> docstring, no crash
ok("T11-noargs", "G07" in printed() or "tokens" in printed().lower(), printed()[:60])

# T12: main() with non-absolute path resolves against VAULT (uses existing vault file, read-only)
vok("T12-vault-rel", lambda: ("AI-Agent/handoff.md" in printed("AI-Agent/handoff.md"), printed("AI-Agent/handoff.md")))

# T13-T14 (T-02d, U-45): an unavailable vocabulary fails fast with a clear error instead of hanging on the network
_saved_ready = T._vocab_ready
T._vocab_ready = lambda: False
try:
    T.enc(); _raised = False
except RuntimeError as _e:
    _raised = "vocabulary unavailable" in str(_e)
ok("T13-unavailable-vocab-raises", _raised)
T._vocab_ready = _saved_ready
vok("T14-available-vocab-works", lambda: (T.tokens_of("hello world") == count("hello world"), ""))
T._vocab_ready.cache_clear()
vok("T15-vocab-ready-true-with-real-cache", lambda: (T._vocab_ready() is True, ""))

if GUARD:
    ok("guard: the counter itself finds no vocabulary", T._vocab_ready() is False)
    ok("guard: a connection of a started program is counted", GUARD.catches_child())
    ok("guard: nothing connected while the vocabulary is missing", not GUARD.requests, GUARD.requests)

F, P = sum(1 for _, c, _ in R if not c), sum(1 for _, c, _ in R if c)
print(f"G07-TESTS {P}/{len(R)}")
for name, c, got in R:
    if not c:
        print(f"FAIL {name} :: {got}")
sys.exit(1 if F else 0)
