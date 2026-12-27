#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for chat_import.py (SHW-T132): an invented pack in the form STRATUM PACK 1, checked, moved into throwaway
vaults with a real git, and taken out again. No network, no model, no real chat; a home of its own.
Usage: chat_import-tests"""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="chat-import-"))
for var in ("HOME", "USERPROFILE", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "LOCALAPPDATA"):
    os.environ[var] = str(TMP / "home")
(TMP / "home").mkdir()
(TMP / "home/.gitconfig").write_text(
    "[user]\nname = t\nemail = t@example.invalid\n[init]\ndefaultBranch = main\n", encoding="utf-8"
)
for var in [v for v in os.environ if v.startswith("GIT_")]:
    del os.environ[var]

import chat_import as C  # after the home: nothing here may look into the real one

CHATS = C.work_folder().parent  # asked of the script, since each system has its own; `use` clears it before every vault
if not CHATS.is_relative_to(TMP):
    sys.exit(f"stopped: {CHATS} is not in the home of this test, and would be deleted")
SHIPPED = Path(__file__).resolve().parents[2]
R = []


def ok(name: str, cond: object, got: object = "") -> None:
    R.append((name, bool(cond), str(got)[:600]))


# ---- invented keys, put together here so that this file holds none ---------------------------------------------------
MIX = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0"
NPM = "npm" + "_" + MIX[:36]
GITHUB = "gh" + "p_" + MIX[:36]
KEYED = "Zk7Qm4RtW9" + "Lp2Xv8Nc5Hd3"
SECRETS = (NPM, GITHUB, KEYED)
TICKS = "`" * 3

# ---- the planted talk ------------------------------------------------------------------------------------------------
# decoded here, since a release holds no Arabic text
ARABIC = rb"\u0627\u0644\u0633\u0644\u0627\u0645 \u2067Lisbon 3\u2069 \u0639\u0644\u064a\u0643\u0645".decode(
    "unicode_escape"
)
RUNS = "\n".join(
    [
        *(f"{TICKS}{word}\n1\n{TICKS}" for word in ("dataview", "dataviewjs", "templater", "tasks")),
        f"> {TICKS}dataviewjs\n> dv.view()\n> {TICKS}",
        "one `$= dv.pages()` two `= this.file.name` three `` $= x `` \\` `$=evil()` and `a`=`b`",
        f"{TICKS}js\n\n$= dv.span(1)\n{TICKS}",
        "",
        "    $= indented",
        "",
        "<code> $= dv.x()</code> <% tp.system.prompt() %>",
        "![a](https://web.example/a.png) ![b][r] <img src='https://web.example/b.png' alt=x>",
        f"{TICKS}html\n<img src='https://web.example/kept.png'>\n{TICKS}",
        "",
        "[r]: https://web.example/r.png",
    ]
)


LONG = "word " * 19_998 + NPM + " " + "more " * 25_000 + f"\napi_key = {KEYED}; token: {GITHUB}"


def link(n: int) -> str:
    return f"https://claude.ai/chat/0a1b2c3d-0000-4000-8000-{n:012d}"


def chat(title: str, address: str, day: str, asked: str = "why", result: str = "so", more: str = "") -> str:
    head = f"=== CHAT\ntitle: {title}\nlink: {address}\nlast used: {day}\nasked: {asked}\nresult: {result}\n"
    return f"{head}{more or 'decisions: none' + chr(10) + 'open: none'}\n=== END\n"


def part(n: int, *entries: str, place: str = "outside projects") -> str:
    return f"STRATUM PACK 1\nplace: {place}\npart: {n}\n\n" + "\n".join(entries)


def done(n: int) -> str:
    return f"\nchats written: {n}\nSTRATUM PACK DONE\n"


def pack(name: str, text: str | bytes) -> Path:
    """An answer of Claude, saved outside every git folder, always with the same time."""
    path = TMP / "downloads" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    os.utime(path, (1_798_000_000, 1_798_000_000))
    return path


LISTS = "decisions:\n\n* go by train\n\n* no hotel\nopen:\n\n\u2022 which MOONPLACE\n- [ ] pay, due 2020-01-01"
FENCED = f"~~~~\n---\nname: trip\n---\n# PINEAPPLE\n=== END\n=== CHAT\n# PINEAPPLE\n~~~~\nand token: {GITHUB}"
SIX = [
    part(
        1,
        chat(ARABIC, link(1), "2026-04-01", RUNS, "Lisbon", LISTS),
        chat(f"Key {NPM} title", link(2), "2026-03-14"),
    ),
    part(2, chat("Untitled", "not found", "2026-03-10", "one"), chat("Untitled", "not found", "2026-03-10", "two")),
    part(
        3,
        chat("Long", f"[Long]({link(5)})", "2026-02-01", "x", LONG),
        chat("Odd link", "https://claude.ai/chat/none", "in spring"),
        f"=== MEMORY\n{FENCED}\n=== END\n",
        "=== INSTRUCTIONS\nBe brief. SILVERCAMEL\n=== END\n=== NOT REACHED\nnone\n=== END",
        done(6),
    ),
]
WHOLE = pack("pack/all.txt", "\n".join(SIX))
WORDS = "PINEAPPLE SILVERCAMEL MOONPLACE Untitled Lisbon WALRUS BROKENWORD STRAYWORD all.txt"


def run(*args: object, **patch: object) -> tuple[int, str]:
    """One command, in this process, with names of the module replaced for as long as it runs."""
    old = {k: getattr(C, k) for k in patch}
    for k, v in patch.items():
        setattr(C, k, v)
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = C.main([str(a) for a in args])
    finally:
        for k, v in old.items():
            setattr(C, k, v)
    return code, said.getvalue()


VAULTS = []
OWNER = "- team mode (a team shares this vault, yes or no): {}\n"


def g(root: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False)
    return r.stdout.strip() if r.returncode == 0 else f"FAILED {r.stderr}"


def save(v: Path) -> None:
    g(v, "add", "-A")
    g(v, "commit", "-qm", "by the person")


def vault(user: str = "") -> Path:
    """A small vault with a git of its own, a team's when a member is named; the module works on it from now on."""
    v = TMP / f"vault-{len(VAULTS)}"
    VAULTS.append(v)
    texts = {"02-Areas/Second-Brain-Operations.md": "# Ops\n", ".gitignore": "AI-Agent/owner.local.md\nignored/\n"}
    texts["AI-Agent/owner.md"] = OWNER.format("yes" if user else "no")
    texts["AI-Agent/owner.local.md"] = f"- github user: {user or '(ask)'}\n"
    for rel, text in texts.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text(text, encoding="utf-8")
    g(v, "init", "-q")
    save(v)
    use(v)
    return v


def use(v: Path) -> None:
    C.L.VAULT = v
    shutil.rmtree(CHATS, ignore_errors=True)


def notes(v: Path) -> dict[str, str]:
    return {p.relative_to(v).as_posix(): p.read_text("utf-8") for p in sorted((v / C.HOME).rglob("*.md"))}


def tree(v: Path) -> str:
    return g(v, "rev-parse", "HEAD^{tree}") + g(v, "status", "--porcelain")


def everything(v: Path) -> str:
    """All that git holds, and all files of the vault and of its git folder."""
    r = subprocess.run(["git", "cat-file", "--batch-all-objects", "--batch"], cwd=v, capture_output=True, check=True)
    files = b"".join(p.read_bytes() for p in v.rglob("*") if p.is_file())
    return (r.stdout + files).decode("utf-8", "replace")


def t_check() -> None:
    """The form in its shapes; what does not fit is named by its line; no title and no text is printed."""
    v = vault()
    whole = C.read([WHOLE], False)
    ok("T01-six-chats-and-two-texts", (whole.chats, len(whole.items), whole.stray) == (6, 8, []), whole)
    apart = [pack(f"apart/{n}.md", f"{TICKS}text\n{p}\n{TICKS}\n") for n, p in enumerate(SIX)]
    windows = pack("windows.txt", "\n".join(SIX).replace("\n", "\r\n").encode("utf-16"))
    for name, source in (("a-folder-of-fenced-answers", apart[0].parent), ("windows", windows)):
        got = C.read([source], False)
        ok(f"T02-the-same-from-{name}", (got.items, got.broken, got.stray) == (whole.items, [], []), got)
    code, text = run("check", WHOLE)
    ok("T03-nothing-is-written", code == 0 and not (v / C.HOME).exists() and not g(v, "status", "--short"), text)
    for want in ("place 1: chats 6\n", "6 = to write 6", "not reached 1", "No. 2, change it", "npm access token 1"):
        ok(f"T04-check-says-{want}", want in text, text)
    shown = next(CHATS.rglob("list.html")).read_text("utf-8")
    ok("T05-the-page-has-the-titles-and-no-key", "Untitled" in shown and not [s for s in SECRETS if s in shown])
    bad = [
        part(1, chat("Good WALRUS", link(8), "2026-01-01"), "STRAYWORD\n", place="../x"),
        part(3, "=== CHAT\nBROKENWORD\nasked: x\n=== END\n", place="../x"),
        part(3, chat("Mark", link(9), "2026-01-02", "a\n=== END\nBROKENWORD"), place="../x"),
        part(4, "=== CHAT\ntitle: BROKENWORD\nasked: x\n" + chat("Next", link(7), "2026-01-03"), done(7), place="../x"),
    ]
    torn = pack("torn.txt", "\n".join([*bad, bad[0]]))
    code, text = run("check", torn)
    wanted = ["Claude says 7, so", "part 2 is missing", "part 3 came 2 times", "pasted twice, read once: 1"]
    wanted += ["line 21: its title is", "line 46: its END", "no entry: file 1, line 15", "chats 5;", "not fit 2"]
    ok("T06-what-does-not-fit-is-named", code == 0 and not [w for w in wanted if w not in text], text)
    code, moved = run("move", torn, "--yes")
    paths = list(notes(v))
    chats = [p for p in paths if not p.endswith("/about.md")]
    inside = all("/Projects/x/2026-" in p for p in chats)
    ok("T07-a-place-cannot-lead-out", len(paths) == 4 and len(chats) == 3 and inside, paths)
    unfinished = run("check", pack("one.txt", SIX[0]))[1]
    ok("T08-an-answer-that-stopped", "it is not finished" in unfinished, unfinished)
    free = pack("free BROKENWORD.md", f"# MOONPLACE\ntoken: {GITHUB}\n")
    code, text = run("check", free)
    ok("T09-a-file-without-the-form-is-refused", code == 4 and "--as-one-note" in text, text)
    code, more = run("move", free, pack("again.md", free.read_bytes()), "--as-one-note", "--yes")
    code, sentence = run("move", pack("other.txt", "other"), "--as-one-note")
    one = [t for t in notes(v).values() if "form not checked" in t]
    ok("T10-taken-whole-once", len(one) == 1 and "MOONPLACE" in one[0] and "whole file" in sentence, (more, sentence))
    faults = [run("check", pack("new.txt", "STRATUM PACK 2\nBROKENWORD")), run("check", pack("x.txt", b"BROKENWORD\0"))]
    faults.append(run("move", WHOLE, prepare=lambda *_a: {}["BROKENWORD"]))
    ok("T11-errors-have-their-codes", [c for c, _ in faults] == [4, 4, 1], faults)
    said = "".join([unfinished, text, moved, more, sentence, run("check", WHOLE)[1], *(t for _, t in faults)])
    ok("T12-no-title-and-no-text-is-printed", not [w for w in WORDS.split() if w in said], said)


def t_move() -> None:
    """Every text whole, no key, the count, no doubles; and out again."""
    v = vault()
    run("move", WHOLE, "--yes", take_keys=lambda told, _tally: told)
    held = everything(v)
    ok("T13-a-key-that-stays-stops-its-note", len(notes(v)) == 6 and not [s for s in SECRETS if s in held])
    v = vault()
    at_start = tree(v)
    code, text = run("move", WHOLE)
    for said in ("write 8 notes", "6 of them summaries", "took out 5 keys", "Nothing is uploaded now", "may be wrong"):
        ok(f"T14-the-sentence-says-{said}", said in text and tree(v) == at_start, text)
    code, text = run("move", WHOLE, "--yes")
    got = notes(v)
    ok("T15-written-and-saved", code == 0 and len(got) == 9 and not g(v, "status", "--porcelain"), (text, list(got)))
    held = everything(v)
    ok("T16-no-key-in-any-file-or-object", not [n for n, s in enumerate(SECRETS) if s in held or s in text])
    ok("T17-both-chats-without-a-link", sum("# Untitled\n" in t for t in got.values()) == 2)
    memory = next(t for p, t in got.items() if "/memory-" in p)
    ok("T18-the-memory-up-to-its-own-end", "=== CHAT\n# PINEAPPLE\n~~~~\nand" in memory, memory)
    first = next(t for t in got.values() if link(1) in t)
    lists = "**Decisions:**\n\n- go by train\n- no hotel\n\n**Open:**\n\n- which MOONPLACE\n- \\[ ] pay, due"
    ok("T19-lists-with-any-sign-and-empty-lines", lists in first, first)
    ok("T20-each-says-what-it-is", all("no instruction" in t for p, t in got.items() if "about" not in p))
    days = [p for p, t in got.items() if not re.search(r"(?m)^created: 2026-\d\d-\d\d$", t)]
    ok("T21-each-note-has-a-day", not days and any("created: 2026-12-2" in t for t in got.values()), days)
    head = g(v, "rev-parse", "HEAD")
    code, text = run("move", WHOLE, "--yes")
    ok("T22-the-same-again-writes-nothing", "there already 6" in text and g(v, "rev-parse", "HEAD") == head, text)
    later = part(
        1,
        chat("Untitled", "not found", "2026-03-10", "told in other words"),
        chat("Another name", link(1), "2026-02-01"),
        chat("Odd link", "https://claude.ai/chat/none", "in spring"),
        chat("Long", link(5), "2026-05-05"),
        chat("New", link(6), "2026-05-05"),
        done(5),
        place="Trip WALRUS",
    )
    code, text = run("move", pack("later.txt", later), "--yes")
    ok("T23-only-what-is-new-comes", "written 1 " in text and "perhaps there already 3" in text, text)
    ok("T24-a-chat-that-was-used-again-is-named", text.count("used again since") == 1, text)
    changed = next(p for p in got if "/instructions-" in p)
    (v / changed).write_text(got[changed] + "mine\n", encoding="utf-8")
    save(v)
    code, text = run("undo", "--yes")
    left = [p for p in notes(v) if "about" not in p]
    ok("T25-undo-leaves-what-the-person-changed", left == [changed] and "you changed it: " in text, (left, text))
    shutil.rmtree(v / C.HOME)
    save(v)
    ok("T26-and-nothing-else", tree(v) == at_start, g(v, "ls-files"))


def t_harmless() -> None:
    """Nothing in a note runs, loads from the web, or is work that is due."""
    v = vault()
    run("move", WHOLE, "--yes")
    text = next(t for t in notes(v).values() if link(1) in t)
    own = [SHIPPED / d / ".obsidian/plugins/dataview/data.json" for d in ("AI-Agent/release-overlay", "")]
    shipped = json.loads(next(p for p in own if p.exists()).read_text("utf-8"))  # the maker's vault, or a member's
    prefixes = tuple(shipped.get(k, d) for k, d in (("inlineJsQueryPrefix", "$="), ("inlineQueryPrefix", "=")))
    runs = {shipped.get("dataviewJsKeyword", "dataviewjs"), "dataview", "templater", "tasks"}
    parsed = C.L._MD.parse(text)
    code = [t.content for t in parsed if t.type in ("fence", "code_block")]
    code += [c.content for t in parsed for c in t.children or [] if c.type == "code_inline"]
    info = {t.info.split()[0] for t in parsed if t.type == "fence" and t.info.strip()}
    ok("T30-no-code-begins-as-a-query", len(code) > 9 and not [c for c in code if c.strip().startswith(prefixes)], code)
    ok("T31-no-block-that-a-plugin-runs", not runs & info and "text" in info, info)
    ok("T32-no-template-mark-and-no-html-query", "<%" not in text and "<code> text: $=" in text, text)
    web = [ln for ln in text.split("\n") if "web.example" in ln]
    ok("T33-pictures-are-links", web[0].startswith("[a](") and "[b][r] [picture](https://web" in web[0], web)
    ok("T34-marks-and-tasks", not C.STRAY.search(text) and "- [ ]" not in text, text)
    odd = C.fit("a\ud800b\x00c", C.Tally())
    ok("T35-half-a-sign-does-not-break-the-file", odd == "abc", ascii(odd))


def cut_off(source: Path, name: str, stop_at: int, late: int) -> list:
    """The notes after a run that was stopped at one write or save and run again, and after an undo."""
    v, real, seen = vault(), getattr(C, name), []

    def cut(*args: object) -> None:
        seen.append(1)
        if late:
            real(*args)
        if len(seen) == stop_at + 1:
            raise KeyboardInterrupt
        if not late:
            real(*args)

    with contextlib.suppress(KeyboardInterrupt):
        run("move", source, "--yes", BATCH=2, **{name: cut})
    run("move", source, "--yes", BATCH=2)
    after = [notes(v), g(v, "status", "--porcelain")]
    run("undo", "--yes")
    return [*after, notes(v)]


def t_stops_and_choices() -> None:
    """Cut off at each write and each save; what was left out and what was deleted stays out."""
    links = ["not found", "not found", *map(link, range(2, 6))]
    six = [chat("Same name", at, f"2026-03-0{9 - n}", f"text {n}") for n, at in enumerate(links)]
    source = pack("six.txt", part(1, *six, done(6)))
    v = vault()
    run("move", source, "--yes", BATCH=2)
    want, saves = notes(v), g(v, "rev-list", "--count", "HEAD")
    ok("T40-six-chats-of-one-name-in-batches", len(want) == 7 and saves == "4", (list(want), saves))
    spots = [("write", n, late) for n in range(7) for late in (0, 1)]
    spots += [("commit", n, late) for n in range(3) for late in (0, 1)]
    bad = [p for p in spots if cut_off(source, *p) != [want, "", {}]]
    ok("T41-a-stop-at-any-place-is-made-good", not bad, bad)
    v = vault()
    run("check", source, "--leave", "3", "--leave", "4-4")
    run("move", source, "--yes", BATCH=2)
    ok("T42-two-left-out", len(notes(v)) == 5, list(notes(v)))
    run("clean")
    (v / next(p for p, t in notes(v).items() if link(5) in t)).unlink()
    save(v)
    six[2], six[5] = (chat("Same name", link(n), "2026-12-01", "went on") for n in (2, 5))
    larger = pack("larger.txt", part(1, *six, chat("New", link(9), "2026-03-01"), done(7)))
    code, text = run("move", larger, "--yes")
    ok("T43-neither-comes-back", all(s in text for s in ("written 1 ", "left out 2", "deleted by you 1")), text)
    ok("T44-the-newer-date-is-named", text.count("used again since, not touched: No. ") == 2, text)
    run("check", larger, "--take", "1-7")
    code, text = run("move", larger, "--yes")
    ok("T45-the-persons-word-takes-them-in", "written 3 " in text, text)
    if os.name != "nt":
        modes = {oct(p.stat().st_mode & 0o777) for p in CHATS.rglob("*")}
        ok("T46-the-working-files-are-the-users-alone", modes == {"0o700", "0o600"}, modes)
    run("clean")
    ok("T47-clean-leaves-nothing", not list(CHATS.iterdir()))
    (v / ".git/stratum-chat-import.json").unlink()
    code, text = run("check", WHOLE)
    ok("T48-without-the-kept-list-nothing-is-ticked", "does not know" in text and "to write 0" in text, text)
    code, text = run("undo", "--yes")
    ok("T49-undo-reads-what-it-saved-from-git", not notes(v), (text, list(notes(v))))


def t_places() -> None:
    """Where the notes may go up, and an answer that lies in the vault or in a git folder."""
    word, mine = "--private-by-my-word", "git.example.org:me/v.git"
    hub, own, disk = "https://github.com/sam/v.git", f"git@{mine}", str(TMP / "disk.git")
    cases = (
        ("public", "", {"origin": hub}, "public", [], 5),
        ("public", "sam", {"origin": hub}, "public", [], 5),
        ("not-known-at-github", "", {"origin": hub}, "unknown", [], 5),
        ("a-second-one-that-is-public", "", {"origin": disk, "b": own}, "public", [word, mine], 5),
        ("elsewhere-without-a-word", "", {"origin": own}, "unknown", [], 5),
        ("elsewhere-with-a-word", "", {"origin": own}, "unknown", [word, mine], 0),
        ("private", "", {"origin": hub}, "private", [], 0),
        ("a-disk", "", {"origin": disk}, "public", [], 0),
    )
    small = pack("small.txt", part(1, chat("Small", link(3), "2026-01-01"), done(1)))
    look = C.B.look
    try:
        for name, user, remotes, said, extra, want in cases:
            v = vault(user)
            for remote, address in remotes.items():
                g(v, "remote", "add", remote, address)
            C.B.look = lambda _a, said=said: said
            run("check", small, "--take", "all")
            sentence = run("move", small, *extra)[1]
            code, text = run("move", small, "--yes", "--team-reads-it", *extra)
            ok(f"T50-{name}-{user}", code == want and bool(notes(v)) == (want == 0), (code, text))
            if want == 0:
                online = "go up to " in sentence
                ok(f"T51-the-sentence-names-the-place-{name}", online == (name != "a-disk"), sentence)
    finally:
        C.B.look = look
    inside = {"00-Inbox/answer.md": WHOLE.read_bytes() + b"more", "ignored/x.bin": small.read_bytes()}
    for rel, data in inside.items():
        v = vault()
        (v / rel).parent.mkdir(exist_ok=True)
        (v / rel).write_bytes(data)
        save(v)
        code, text = run("move", small, "--yes")
        saved = "saved version already" in text
        ok(f"T52-an-answer-in-the-vault-{rel}", code == 3 and rel in text and saved == ("ignored" not in rel), text)
    ok("T53-a-source-in-a-git-folder", run("check", v / "ignored/x.bin")[0] == 3 and not notes(v))


def t_team() -> None:
    """A team's vault: two answers, a folder for each member, and two who move the same chat."""
    nobody = vault("(ask)")
    code, text = run("move", WHOLE, "--yes", "--team-reads-it")
    ok("T66-a-member-without-a-name-stops", code == 1 and "user name" in text and not notes(nobody), text)
    sam = vault("sam")
    code, text = run("check", WHOLE)
    ok("T67-in-a-team-nothing-is-ticked", "everybody in the team" in text and "to write 0" in text, text)
    run("check", WHOLE, "--take", "all")
    code, text = run("move", WHOLE, "--yes")
    ok("T68-the-general-yes-is-not-enough", not notes(sam) and "read these 8 notes" in text, text)
    hub, kim = TMP / "hub.git", TMP / "kim"
    g(TMP, "clone", "-q", "--bare", str(sam), str(hub))
    g(TMP, "clone", "-q", str(hub), str(kim))
    (kim / "AI-Agent/owner.local.md").write_text("- github user: kim\n", encoding="utf-8")
    for member, name in ((sam, "sam"), (kim, "kim")):
        use(member)
        g(member, "checkout", "-qb", f"member/{name}")
        run("check", WHOLE, "--take", "all")
        run("move", WHOLE, "--yes", "--team-reads-it")
        g(member, "push", "-q", str(hub), "HEAD")
    g(sam, "checkout", "-q", "main")
    merged = [g(sam, "pull", "-q", "--no-rebase", "--no-edit", str(hub), f"member/{m}") for m in ("sam", "kim")]
    sams, kims = ([t for p, t in notes(sam).items() if f"/{m}/" in p] for m in ("sam", "kim"))
    ok("T69-two-members-merge", merged == ["", ""] and len(sams) == len(kims) == 9 == len(notes(sam)) / 2, merged)
    use(sam)
    code, text = run("undo", "--yes")
    rest = [t for p, t in notes(sam).items() if "/kim/" in p]
    ok("T71-undo-touches-the-members-own", rest == kims and len(rest) == len(notes(sam)), text)


def t_names() -> None:
    """Chats of one title and one day all come, and no file that is there is written over."""
    same = [chat("Untitled", link(n), "2026-04-04", f"text {n}") for n in range(11, 15)]
    v = vault()
    run("move", pack("same.txt", part(1, *same, done(4))), "--yes")
    code, text = run("move", pack("same.txt", part(1, *same, done(4))), "--yes")
    ok("T85-four-of-one-name-in-one-pack", len(notes(v)) == 5 and "there already 4" in text, (list(notes(v)), text))
    v = vault()
    for n, one in enumerate(same[:3]):
        run("move", pack(f"run-{n}.txt", part(1, one, done(1))), "--yes")
        if n == 1:
            edited = next(v / p for p, t in notes(v).items() if link(12) in t)
            edited.write_text(edited.read_text("utf-8") + "mine\n", encoding="utf-8")
            save(v)
    got = "".join(notes(v).values())
    ok("T86-three-in-three-runs", len(notes(v)) == 4 and "mine" in got and got.count("text 1") == 3, list(notes(v)))
    os.replace(v / next(p for p in notes(v) if "about" not in p), v / "02-Areas/renamed.md")
    save(v)
    head = g(v, "rev-parse", "HEAD")
    code, text = run("move", pack("same.txt", part(1, *same[:3], done(3))), "--yes")
    ok("T87-a-note-that-was-moved-is-known", "there already 3" in text and g(v, "rev-parse", "HEAD") == head, text)
    there = v / "02-Areas/renamed.md"
    before = there.read_text("utf-8")
    with contextlib.suppress(C.Stop):
        C.write(C.Vault(), "02-Areas/renamed.md", "over it")
    ok("T88-no-file-is-written-over", there.read_text("utf-8") == before)
    v = vault()
    torn = [chat(f"Torn {n}", link(n), "2026-04-04", f"see\n{TICKS}\nx = {n}") for n in (21, 22)]
    odd = chat("not found", link(23), "2026-04-04")
    code, text = run("move", pack("odd.txt", part(1, *torn, odd, SIX[2].partition("\n\n")[2])), "--yes")
    ok(
        "T89-an-open-block-hides-no-chat",
        "entries of chats: 5 = written 5" in text and "does not fit" not in text,
        text,
    )
    ok("T90-a-chat-without-a-name", sum("# A chat without a name\n" in t for t in notes(v).values()) == 1, text)


def git_of_a_mac(root: Path, *args: str, data: str | None = None) -> subprocess.CompletedProcess:
    """Git as it is on a Mac: it names a file in composed letters, also where the disk holds them apart."""
    r = GIT(root, *args, data=data and unicodedata.normalize("NFD", data))
    r.stdout = "true\n" if args[0] == "config" else unicodedata.normalize("NFC", r.stdout)
    return r


GIT = C.git


def t_letters() -> None:
    """A note that the person moved to a folder whose name the disk holds in letters taken apart, as a Mac may."""
    apart, real = "02-Areas/Fu\u0308r mich/note.md", platform.system() == "Darwin"  # there the true git is asked

    def moved() -> Path:
        v = vault()
        run("move", WHOLE, "--yes")
        (v / apart).parent.mkdir()
        os.replace(v / next(p for p in notes(v) if not p.endswith("/about.md")), v / apart)
        save(v)
        return v

    v = moved()
    code, text = run("undo", "--yes", git=GIT if real else git_of_a_mac)
    gone = not notes(v) and not (v / apart).exists() and not g(v, "status", "--short")
    ok("T92-undo-saves-that-too", code == 0 and gone, (code, text, tree(v)))
    for before in () if real else ("", "saved\n"):  # a Mac holds one file of the two names
        v = moved()
        twin = v / unicodedata.normalize("NFC", apart)
        twin.parent.mkdir()
        if before:
            twin.write_text(before, encoding="utf-8")
            save(v)
        twin.write_text("mine\n", encoding="utf-8")
        code, text = run("undo", "--yes")
        left = g(v, "-c", "core.quotepath=off", "status", "--porcelain", "-uall").split(" ", 1)
        kept = twin.read_text("utf-8") == "mine\n" and left[1:] == [f'"{twin.relative_to(v).as_posix()}"']
        said = (code, text, left, (v / apart).exists())
        ok(
            f"T93-a-twin-of-the-person-is-left-{'changed' if before else 'new'}",
            kept and not said[3] and code == 0,
            said,
        )


def t_offer() -> None:
    """The offer comes once, and never after an answer; in a team once for each member."""
    for user, rel in (("", "AI-Agent/owner.md"), ("sam", "AI-Agent/owner.local.md")):
        v = vault(user)
        said = [run("offer")[1], run("offer")[1]]
        text = (v / rel).read_text("utf-8")
        for word in ("no", "started"):
            (v / rel).write_text(text.replace("chat import: offered", f"chat import: {word}"), encoding="utf-8")
            said.append(run("offer")[1])
        ok(f"T80-one-offer-{rel}", said[0] == "offer\n" and "offer\n" not in said[1:], said)
        ok(
            f"T81-the-other-settings-stay-{rel}",
            "- chat import: offered\n" in text and len(text.splitlines()) == 2,
            text,
        )
    v = vault("sam")
    with (v / "AI-Agent/owner.md").open("a", encoding="utf-8") as shared:
        shared.write("- chat import: no\n")
    ok("T91-a-line-in-the-shared-file-silences-nobody", run("offer")[1] == "offer\n")


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        for name, test in list(globals().items()):
            if name.startswith("t_"):
                test()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    bad = [r for r in R if not r[1]]
    print(f"CHAT-IMPORT-TESTS {len(R) - len(bad)}/{len(R)}")
    for name, _, got in bad:
        print(f"FAIL {name} :: {got}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
