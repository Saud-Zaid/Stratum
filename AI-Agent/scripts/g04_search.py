# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""G04-a on-demand retrieval index (AD06 C6 F1): when a question exceeds the 443-token
permanent layer, search the split memory files and retrieve only matching sections
instead of inflating the layer. Read-only: prints, never writes.

The split memory files are the knowledge the permanent layer deliberately defers
(permanent-layer.md, "Explicitly deferred"): the operation log (operations.md), rules,
protocols, traps and the AD06 decision notes. None loads whole; the index is built in
memory per run and only matching units are printed, with byte cost so retrieval stays
measurable against loading the whole file. Sections larger than BLOCK_MAX bytes are split
into blank-line blocks first, so a flat log like operations.md yields one op block per
hit instead of the whole file.

Scope `all` is the whole vault, a member's own folders included. A word counts in the text, in a heading, in the file's
name and in the properties tags, aliases, title and author; Arabic letters match in any form. A note that holds every
word only in several parts comes after the parts that hold every word. What was not searched is said: other properties,
files that are not .md, linked and hidden folders, LICENSES and marked project folders.

Usage:
  g04-search <query> [--scope agent|ad06|stratum|all] [--top N] [--tokens]
Output rows: - <score> <relpath> :: <section> (L<start>+<nlines>, <bytes>B of <fbytes>B)
             snippet lines "  | <text>" (lines containing query terms)
             a local note has [stays on this machine] after its name
             final: G04A "<query>" -> <n> hits over <f> files
"""
from __future__ import annotations

import math
import os
import re
import sys
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from _vaultlib import (
    VAULT, VOCABULARY_MISSING, force_utf8_stdio, is_project_dir, locale_value, normalize_ar,
    o200k_cached, parse, read, standard_parser, walk_vault,
)

SCOPES = {
    "agent": ["AI-Agent"],
    **({"ad06": [locale_value("AD06_SCOPE")]} if locale_value("AD06_SCOPE") else {}),
    "stratum": ["AI-Agent", "01-Projects", "03-Resources", "Templates"],
    "all": [
        "AI-Agent", "01-Projects", "02-Areas", "03-Resources", "04-Archive",
        "05-Zettelkasten", "06-MOCs", "00-Inbox", "Templates", "card-template",
    ],
}
SKIP = ("/scratch/", "/fixtures/", "__pycache__", "/pylib/", "/state/")
SKIP_NAMES = frozenset(s.strip("/") for s in SKIP)
OWNER_LEAVES_OUT = locale_value("SEARCH_LEAVES_OUT", ())     # top folders of the mother vault; a release has none
TOP_LEAVES_OUT = ("LICENSES", *OWNER_LEAVES_OUT)
NOT_SEARCHED = ("other properties", "files that are not .md", "linked folders", "hidden folders", *TOP_LEAVES_OUT)
PROPERTIES = frozenset(("tags", "aliases", "title", "author"))   # the values of all of them push right answers down
BLOCK_MAX = 3000   # a section larger than this is searched block-by-block, not whole
TITLE_BONUS = 3.0
K1, B = 1.2, 0.75     # BM25 (AD13 B5): standard Robertson parameters
FILES_LISTED = 8       # narrowing line: the files holding the hits, with counts
TOP_DEFAULT = 5
SNIPPET_DEFAULT = 2
PROJECTS_LISTED = 5
PARTS_OF_ONE_FILE = 2  # in a release, among the parts shown
LOCAL_MARK = " [stays on this machine]"
LIST_UNREADABLE = ("the list of local notes could not be read: any hit may be local, so copy no text and no name of a "
                   "hit")
# Arabic letter forms as code points (a release script holds no Arabic): the alef forms, teh marbuta, alef maksura, waw
# and yeh with hamza, the Persian kaf and yeh, both sets of digits. The mother vault's own tables say the same.
FOLD = {0x623: 0x627, 0x625: 0x627, 0x622: 0x627, 0x671: 0x627, 0x629: 0x647, 0x649: 0x64A, 0x624: 0x648, 0x626: 0x64A,
        0x6A9: 0x643, 0x6CC: 0x64A,
        **{0x660 + i: 0x30 + i for i in range(10)}, **{0x6F0 + i: 0x30 + i for i in range(10)}}
LETTERS = [(chr(a), chr(b)) for a, b in FOLD.items()]
ARTICLE = chr(0x627) + chr(0x644)
HEADING_LINE = re.compile(r"^#{1,6}\s", re.MULTILINE)


@dataclass
class Told:
    """What a search says beside its hits: the project folders that it met, and how many notes it could not read."""

    projects: list = field(default_factory=list)
    not_read: int = 0


class Part(NamedTuple):
    """A piece of a note: the title that is shown, the words that count as its title, where it starts (0-based), its
    lines, its text, and the line to show when there is no text."""

    title: str
    words: str
    start: int
    nlines: int
    body: str
    heading: str


class Units(NamedTuple):
    """The parts that hold a word, and what the ranking needs to know of all parts."""

    cands: list
    df: list
    count: int
    words: int


def fold(text: str) -> str:
    """The text as it is compared: normalize_ar, then the letter forms, which only the mother vault's tables fold.
    No form is folded into another form of the list, so the order is free; `translate` takes twenty times as long."""
    text = normalize_ar(text)
    for form, letter in LETTERS:
        text = text.replace(form, letter)
    return text


def left_out(inside: tuple, scope: str) -> bool:
    """Whether the search does not enter this folder, given by its path inside the vault."""
    if scope != "all":
        return inside[-1] in SKIP_NAMES
    if inside[-1].startswith(".") or (len(inside) == 1 and inside[0] in TOP_LEAVES_OUT):
        return True
    return inside[0] == "AI-Agent" and inside[-1] in SKIP_NAMES


def iter_files(scope: str = "all", told: Told | None = None) -> list:
    """Every note of the scope; `all` is the whole vault. No system folder and no marked project folder is entered
    (S16); `told` gets the names of those projects."""
    out = set()
    for start in [""] if scope == "all" else SCOPES.get(scope, SCOPES["all"]):
        for folder, names, files in walk_vault(VAULT, start):
            here = Path(folder)
            inside = here.relative_to(VAULT).parts
            names[:] = [n for n in names if not left_out((*inside, n), scope)]
            if told is not None:
                told.projects += ["/".join((*inside, n)) for n in names if is_project_dir(here / n)]
            out.update(here / f for f in files if f.lower().endswith(".md") and (here / f).is_file())
    if told is not None:
        told.projects.sort()
    return sorted(out)


def read_note(path: Path) -> str | None:
    """The text of a note, or None when it cannot be opened or is not saved as UTF-8 (`read` would hide both)."""
    try:
        data = path.read_bytes()
        return None if b"\0" in data else data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeDecodeError):
        return None


# AD13 B retrofit: Lucene's Arabic light stemmer (ArabicStemmer.java, Apache-2.0: the prefixes and suffixes below, one of each at most,
# never leaving fewer than two letters), kept in `_locale_ar` (a release script holds no Arabic). Applied to QUERY terms only: matching
# here is by substring, so a stem finds every text form that contains it, and the index needs no change. Rules run after normalize_ar,
# which has already turned the teh marbuta into heh and the alef maksura into yeh, as Lucene's normalizer does.
_PREFIXES = locale_value("LIGHT_STEM_PREFIXES", ())      # the tables live in _locale_ar (the mother vault); a release has none
_SUFFIXES = locale_value("LIGHT_STEM_SUFFIXES", ())
_ARABIC_WORD = re.compile(locale_value("ARABIC_WORD", r"(?!)"))      # never matches without the locale: every term is left alone


def light_stem(term: str) -> str:
    """The term without one Arabic prefix and one suffix (the first that fits), or the term itself; Latin terms, short words and
    STRATUM_ARABIC_STEM=0 are left alone."""
    if os.environ.get("STRATUM_ARABIC_STEM") == "0" or len(term) < 4 or not _ARABIC_WORD.match(term):
        return term
    for p in _PREFIXES:
        if term.startswith(p) and len(term) >= len(p) + 2:
            term = term[len(p):]
            break
    for s in _SUFFIXES:
        if term.endswith(s) and len(term) >= len(s) + 2:
            term = term[:-len(s)]
            break
    return term


def without_article(term: str) -> str:
    """In a release, which has no word tables: the term without alef and lam at its start. It can only find more."""
    return term[2:] if not _PREFIXES and term.startswith(ARTICLE) and len(term) >= 5 else term


def terms(query: str) -> list:
    """Normalized query terms (fold unifies the letter forms, marks and digits; light_stem trims one Arabic affix)."""
    return [without_article(light_stem(t)) for t in re.split(r"[^\w]+", fold(query)) if t]


def folded_stats(title: str, body: str, qs: list) -> tuple:
    """(tf per term, length in words, title-hit count) of one unit whose title and body are folded already."""
    return [body.count(q) for q in qs], max(1, len(body.split())), sum(1 for q in qs if q in title)


def unit_stats(title: str, body: str, qs: list) -> tuple:
    """(tf per term, length in words, title-hit count) of one unit."""
    return folded_stats(fold(title), fold(body), qs)


def bm25_rank(cands: list, df: list, n_units: int, avgdl: float) -> None:
    """Set cand['score'] = BM25 over the terms plus the title bonus; df = units holding each term."""
    for c in cands:
        sc = 0.0
        for tf, d in zip(c["tfs"], df):
            idf = math.log(1 + (n_units - d + 0.5) / (d + 0.5))
            sc += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * c["dl"] / avgdl))
        c["score"] = sc + TITLE_BONUS * c["tt"]


def blocks_of(body_lines: list, start0: int) -> list:
    """(start0, text) per blank-line-separated block; start0 = file 0-based line index."""
    out, cur, cur_start = [], [], start0
    for idx, ln in enumerate(body_lines):
        if not ln.strip():
            if cur:
                out.append((cur_start, "\n".join(cur)))
                cur = []
            cur_start = start0 + idx + 1
        else:
            cur.append(ln)
    if cur:
        out.append((cur_start, "\n".join(cur)))
    return out


def snippet_of(body: str, qs: list) -> list:
    """The first lines of a part that hold one of the words, cut to 110 characters."""
    snip = []
    for ln in body.splitlines():
        n = fold(ln)
        if any(q in n for q in qs) and len(snip) < SNIPPET_DEFAULT:
            snip.append(ln[:110])
    return snip


def property_words(properties: dict) -> list:
    """The values of the few properties that are searched, without their names."""
    out = []
    for key, value in properties.items():
        if str(key).casefold() in PROPERTIES:
            out += [str(v) for v in (value if isinstance(value, list) else [value]) if v is not None]
    return out


def cut_part(title: str, words: str, start: int, lines: list, heading: str) -> Iterator[Part]:
    """One part, or its blank-line blocks when it is larger than BLOCK_MAX."""
    body = "\n".join(lines)
    if len(body.encode()) <= BLOCK_MAX:
        yield Part(title, words, start, len(lines), body, heading)
        return
    for at, text in blocks_of(lines, start):
        yield Part(title, words, at, len(text.splitlines()), text, heading)


def parts_of(text: str, name: str) -> Iterator[Part]:
    """The parts of a note. The first one runs to the first heading, and its title is the file's name with the values of
    the searched properties."""
    doc, lines = parse(text), text.splitlines()
    start, end = doc.body_start - 1, doc.headings[0].line - 1 if doc.headings else len(lines)
    yield from cut_part(name, " ".join([name, *property_words(doc.fm)]), start, lines[start:end], "")
    ends = [h.line - 1 for h in doc.headings[1:]] + [len(lines)]
    for h, end in zip(doc.headings, ends):
        yield from cut_part(h.title, h.title, h.line, lines[h.line:end], lines[h.line - 1])


def candidate(part: Part, tfs: list, dl: int, tt: int) -> dict:
    """A part that holds a word, as a hit. One without text shows its heading's line."""
    empty = not part.body.strip() and part.heading
    body = part.heading if empty else part.body
    return {"tfs": tfs, "dl": dl, "tt": tt, "title": part.title, "sline": part.start - 1 if empty else part.start,
            "nlines": 1 if empty else part.nlines, "bytes": len(body.encode()), "body": body}


def scan(qs: list, scope: str, told: Told) -> Units:
    """Every part that holds a word. A note is read as Markdown only when one of the words is in it or in its name; the
    others add only their words and heading lines to the counts."""
    cands, df, count, words = [], [0] * len(qs), 0, 0
    for path in iter_files(scope, told):
        text = read_note(path)
        if text is None:
            told.not_read += 1
            continue
        low, name = fold(text), fold(path.stem)
        if not any(q in low or q in name for q in qs):
            count += 1 + len(HEADING_LINE.findall(text))
            words += len(low.split())
            continue
        low_lines = low.splitlines()     # fold adds and removes no line, so a part has the same lines in both texts
        note = {"file": path.relative_to(VAULT).as_posix(), "fbytes": len(text.encode())}
        for part in parts_of(text, path.stem):
            title, end = fold(part.words), part.start + part.nlines
            tfs, dl, tt = folded_stats(title, "\n".join(low_lines[part.start:end]), qs)
            tfs = [tf + title.count(q) for tf, q in zip(tfs, qs)]
            count, words = count + 1, words + dl
            df = [d + (tf > 0) for d, tf in zip(df, tfs)]
            if any(tfs):
                cands.append({**note, **candidate(part, tfs, dl, tt)})
    return Units(cands, df, count, words)


def scattered(cands: list, whole: list, n_terms: int) -> list:
    """For each note that holds every word but in no single part: its part with the most of the words, and at the same
    number the one with more of them in its title."""
    done, by_file = {c["file"] for c in whole}, {}
    for c in cands:
        if c["file"] not in done:
            by_file.setdefault(c["file"], []).append(c)
    return [max(parts, key=lambda c: (sum(tf > 0 for tf in c["tfs"]), c["tt"])) for parts in by_file.values()
            if all(any(c["tfs"][i] for c in parts) for i in range(n_terms))]


def ranked(pool: list, units: Units) -> list:
    """These parts, the best first."""
    bm25_rank(pool, units.df, units.count, units.words / units.count if units.count else 1.0)
    return sorted(pool, key=lambda h: (-h["score"], h["file"], h["sline"]))


def search(query: str, scope: str = "all", top: int = TOP_DEFAULT, relaxed_out: list | None = None,
           told: Told | None = None) -> list:
    """Top units across the scope, ranked by BM25. A hit holds every term; a note that holds every term in several parts
    comes behind those, with one part. When no note does (a natural-language question carries words no note uses) the
    units holding at least half of the terms are ranked instead and `relaxed_out` (a list) receives [matched, total].
    Hit keys: file,title,sline,nlines,bytes,fbytes,score,snippet."""
    qs = terms(query)
    if not qs:
        return []
    units = scan(qs, scope, Told() if told is None else told)
    whole = [c for c in units.cands if 0 not in c["tfs"]]
    out = ranked(whole, units) + ranked(scattered(units.cands, whole, len(qs)), units)
    if not out and len(qs) > 1:
        need = -(-len(qs) // 2)
        out = ranked([c for c in units.cands if sum(tf > 0 for tf in c["tfs"]) >= need], units)
        if out and relaxed_out is not None:
            relaxed_out[:] = [need, len(qs)]
    out = out[:top]
    for h in out:
        h["snippet"] = snippet_of(h.pop("body"), qs)
    return out


def release_paths() -> set | None:
    """The release's own files, or None in a vault without that list, such as the mother vault."""
    from release_files import listed_paths
    return listed_paths(VAULT)


def to_show(hits: list, top: int) -> list:
    """The first `top` hits. In a release at most two parts of one file are among them while others are there, and when
    the member's own files have hits but none among them, the best one takes the last place."""
    ours = release_paths() if len(hits) > top else None
    if ours is None or top < 1:
        return hits[:top]
    seen, first, rest = {}, [], []
    for h in hits:
        seen[h["file"]] = seen.get(h["file"], 0) + 1
        (rest if len(first) >= top or seen[h["file"]] > PARTS_OF_ONE_FILE else first).append(h)
    first += rest[:top - len(first)]
    if all(h["file"] in ours for h in first):
        first[-1] = next((h for h in rest if h["file"] not in ours), first[-1])
    return first


def local_list() -> set | None:
    """The paths on the list of local files, or None when it cannot be read. Without a git repository there is none."""
    if not any((d / ".git").exists() for d in (VAULT, *VAULT.parents)):
        return set()
    import privacy_local
    try:
        return {unicodedata.normalize("NFC", p) for p in privacy_local.listed(VAULT)}
    except (OSError, ValueError, privacy_local.Refused):
        return None


def is_local(file: str, listed: set | None) -> bool | None:
    """Whether a note stays on this machine, by its own top lines or by the list; None when nothing can tell."""
    import privacy_local
    try:
        if privacy_local.read_header((VAULT / file).read_bytes()).state == "local":
            return True
    except OSError:
        return None
    return None if listed is None else unicodedata.normalize("NFC", file) in listed


def plain(text: str) -> str:
    """A name or a line on one printed line: a control character or a line break is a space, so nothing is forged."""
    return "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in text)


def file_counts(hits_all: list) -> list:
    """(file, its number of hits), most hits first."""
    counts = {}
    for h in hits_all:
        counts[h["file"]] = counts.get(h["file"], 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def files_line(hits_all: list, local: dict | None = None) -> str:
    """Narrowing line: files holding the hits, most hits first, capped; a local note is marked."""
    top = file_counts(hits_all)
    marks = {f: LOCAL_MARK for f, is_one in (local or {}).items() if is_one}
    shown = ", ".join(f"{plain(f)}({n}){marks.get(f, '')}" for f, n in top[:FILES_LISTED])
    return f"files {len(top)}: {shown}" + (f", +{len(top) - FILES_LISTED} more" if len(top) > FILES_LISTED else "")


def _cost_line(hit: dict) -> str:
    """The token cost of the top hit against its whole file, or why it is not measured."""
    if not o200k_cached():
        return f"cost: not measured ({VOCABULARY_MISSING})"
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    text = read(VAULT / hit["file"])
    sec = "\n".join(text.splitlines()[hit["sline"]:hit["sline"] + hit["nlines"]])
    return f"cost: top hit {len(enc.encode(sec))} tok vs whole file {len(enc.encode(text))} tok"


class Answer(NamedTuple):
    """One search as it is printed: the hits that are shown, all hits, what is local, and what was not searched."""

    query: str
    scope: str
    relaxed: list
    shown: list
    hits: list
    local: dict
    list_read: bool
    told: Told


def ask(query: str, scope: str, top: int) -> Answer:
    """Search, choose the parts to show, and look up which of the files that are named stay on this machine."""
    relaxed, told = [], Told()
    hits = search(query, scope, 10 ** 9, relaxed, told)
    shown = to_show(hits, top)
    listed = local_list() if hits else set()
    named = {h["file"] for h in shown} | {f for f, _n in file_counts(hits)[:FILES_LISTED]}
    local = {f: is_local(f, listed) for f in named}
    return Answer(query, scope, relaxed if hits else [], shown, hits, local, listed is not None, told)


def as_json(a: Answer) -> str:
    """The answer as one JSON object: the same hits in the same order as the text."""
    import json
    counts = file_counts(a.hits)
    out = {
        "query": a.query, "scope": a.scope,
        "relaxed": {"matched": a.relaxed[0], "total": a.relaxed[1]} if a.relaxed else None,
        "hits": [{"file": h["file"], "title": h["title"], "line": h["sline"] + 1, "lines": h["nlines"],
                  "bytes": h["bytes"], "file_bytes": h["fbytes"], "score": round(h["score"], 3),
                  "snippet": h["snippet"], "local": a.local[h["file"]]} for h in a.shown],
        "files": [{"file": f, "hits": n, "local": a.local[f]} for f, n in counts[:FILES_LISTED]],
        "files_total": len(counts),
        "not_searched": {"kinds": list(NOT_SEARCHED), "project_folders": a.told.projects},
        "not_read": a.told.not_read,
        "local_list": "read" if a.list_read else "unreadable",
    }
    return json.dumps(out, ensure_ascii=False)


def projects_line(projects: list) -> str:
    """The marked project folders, which are repositories of their own, at most five by name."""
    more = f", +{len(projects) - PROJECTS_LISTED} more" if len(projects) > PROJECTS_LISTED else ""
    return f"project folders, not searched: {', '.join(plain(p) for p in projects[:PROJECTS_LISTED])}{more}"


def closing_lines(a: Answer) -> Iterable[str]:
    """What stands under the hits: their files, and what was not searched or not read."""
    yield files_line(a.hits, a.local) if a.shown else "files 0"
    if a.relaxed or not a.hits:
        yield f"not searched: {', '.join(NOT_SEARCHED)}"
    if a.told.projects:
        yield projects_line(a.told.projects)
    if a.told.not_read:
        yield f"not read: {a.told.not_read} (no access, or not saved as UTF-8)"
    yield f"G04A \"{a.query}\" -> {len(a.shown)} hits"


def print_text(a: Answer, want_tokens: bool) -> None:
    """The answer as text lines."""
    if not a.list_read:
        print(LIST_UNREADABLE)
    if a.relaxed and a.shown:
        print(f"# no unit holds all {a.relaxed[1]} terms; showing units with at least {a.relaxed[0]} of them")
    for h in a.shown:
        name = plain(h["file"]) + (LOCAL_MARK if a.local[h["file"]] else "")
        print(f"- {h['score']:.1f} {name} :: {plain(h['title'])} (L{h['sline'] + 1}+{h['nlines']}, {h['bytes']}B of "
              f"{h['fbytes']}B)")
        for ln in h["snippet"]:
            print(f"  | {plain(ln)}")
    if want_tokens and a.shown:
        print(_cost_line(a.shown[0]))
    for line in closing_lines(a):
        print(line)


def main(argv: list) -> None:
    """Flag values are parsed, never leaked into the query."""
    force_utf8_stdio()
    ap = standard_parser(__doc__, "g04-search")
    ap.add_argument("query", nargs="*")
    ap.add_argument("--scope", default="all", choices=sorted(SCOPES))
    ap.add_argument("--top", type=int, default=TOP_DEFAULT)
    ap.add_argument("--tokens", action="store_true")
    ap.add_argument("--json", action="store_true",
                    help="one JSON object (query, scope, relaxed, hits, files, what was not searched) instead of the "
                         "text lines")
    args = ap.parse_args(argv)
    query = " ".join(args.query)
    if not query:
        print(__doc__)
        return
    answer = ask(query, args.scope, args.top)
    if args.json:
        print(as_json(answer))
    else:
        print_text(answer, args.tokens)


if __name__ == "__main__":
    main(sys.argv[1:])
