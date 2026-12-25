# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 Saud Zaid
"""Self-tests for g04_search (term scoring, title bonus, all-in rule, scope filter, block
splitting of flat logs, live smoke on the real vault); run after any change to g04_search.py.
Usage: g04-search-tests"""

from __future__ import annotations

def _U(s):
    """ASCII-escaped test data: the shipped sources hold no Arabic literal."""
    return s.encode("ascii").decode("unicode_escape")

import os

import g04_search as G

T = []


def ok(name, cond, got=""):
    T.append((name, bool(cond), got))


HAS_AR = bool(G.locale_value("NORMALIZE", {}))


def aok(name, cond, got=""):
    """ok(), run only where the Arabic locale tables exist."""
    if HAS_AR:
        ok(name, cond, got)
    else:
        print(f"SKIP {name}: no Arabic locale in this tree")


# terms(): normalization folds hamza/diacritics so variants unify (-> is normalize_ar's real behavior)
ok("terms: hamza/diacritic variants unify", G.terms(_U(r"\u0628\u0650\u0633\u0652\u0645")) == G.terms(_U(r"\u0628\u0633\u0645")), G.terms(_U(r"\u0628\u0650\u0633\u0652\u0645")))
aok("terms: normalized token shapes", G.terms(_U(r"\u0627\u0644\u0637\u0628\u0642\u0629 \u0627\u0644\u062f\u0627\u0626\u0645\u0629 443")) == [_U(r"\u0637\u0628\u0642"), _U(r"\u062f\u0627\u064a\u0645"), "443"], G.terms(_U(r"\u0627\u0644\u0637\u0628\u0642\u0629 \u0627\u0644\u062f\u0627\u0626\u0645\u0629 443")))

# unit_stats() and bm25_rank() (AD13 B5): tf, length, title hits; rare terms outrank common ones, short beats long, tf saturates
def _rank(units, qs):
    cs = []
    df = [0] * len(qs)
    for title, body in units:
        tfs, dl, tt = G.unit_stats(title, body, qs)
        for k, tf in enumerate(tfs):
            df[k] += tf > 0
        cs.append({"tfs": tfs, "dl": dl, "tt": tt})
    G.bm25_rank(cs, df, len(units), sum(c["dl"] for c in cs) / len(cs))
    return [c["score"] for c in cs]


ok("bm25: stats count tf and flag a missing term", G.unit_stats("t", "a a b", ["a", "z"])[0] == [2, 0])
s_rare, s_common = _rank([("t", "rare common"), ("t", "common common"), ("t", "common x")], ["rare"])[0], _rank([("t", "rare common"), ("t", "common common"), ("t", "common x")], ["common"])[0]
ok("bm25: a rare term outscores a common one", s_rare > s_common, (s_rare, s_common))
sc = _rank([("t", "a " + "w " * 5), ("t", "a " + "w " * 200), ("t", "w")], ["a"])
ok("bm25: a short unit beats a long one with equal tf", sc[0] > sc[1], sc)
sc = _rank([("t", "a " * 5), ("t", "a " * 10), ("t", "a " * 20 + "x"), ("t", "w")], ["a"])
ok("bm25: tf saturates (doubling tf less than doubles the score)", sc[1] < 2 * sc[0], sc)
sc = _rank([("a", "a x"), ("t", "a x"), ("t", "w")], ["a"])
ok("bm25: title hit adds the bonus", abs((sc[0] - sc[1]) - G.TITLE_BONUS) < 1e-9, sc)
ok("bm25: empty query has no stats to rank", G.terms("") == [])
ok("files_line: counts, orders and caps", G.files_line([{"file": "b"}, {"file": "a"}, {"file": "a"}]) == "files 2: a(2), b(1)"
   and G.files_line([{"file": f"f{i}"} for i in range(10)]).endswith("+2 more"))

# relaxed fallback (AD13 A3 finding): a question with a word no note uses still finds units; a full match never relaxes
_rx = []
_h = G.search("commit gate zzqqxxnoword", "agent", 3, _rx)
ok("relaxed: unmatched word falls back to partial units", bool(_h) and _rx == [2, 3], (_rx, len(_h)))
_rx2 = []
G.search("commit gate", "agent", 3, _rx2)
ok("relaxed: a full match never relaxes", _rx2 == [], _rx2)
_rx3 = []
ok("relaxed: a single missing term stays empty", G.search("zzqqxxnoword", "agent", 3, _rx3) == [] and _rx3 == [])

# blocks_of(): flat bodies split on blank lines with correct 0-based line anchors
bodies = G.blocks_of([_U(r"\u0623"), _U(r"\u0628"), "", _U(r"\u062c")], 10)
ok("blocks: two blocks split on blank", len(bodies) == 2 and bodies[0][0] == 10 and bodies[1][0] == 13, bodies)
ok("blocks: single block keeps text", G.blocks_of([_U(r"\u0623"), _U(r"\u0628")], 5) == [(5, _U(r"\u0623\n\u0628"))], G.blocks_of([_U(r"\u0623"), _U(r"\u0628")], 5))
ok("blocks: blank head starts next block", G.blocks_of(["", _U(r"\u0623")], 0) == [(1, _U(r"\u0623"))], G.blocks_of(["", _U(r"\u0623")], 0))

MOTHER = (G.VAULT / "AI-Agent/config/export-manifest.yaml").is_file()   # the mother vault holds the AD06 notes and the operations history


def mok(name, cond, got=""):
    """ok(), run only against the mother vault's own content."""
    if MOTHER:
        ok(name, cond, got)
    else:
        print(f"SKIP {name}: the mother vault's content is not part of this tree")


# scope filter: real vault directories resolve and stay clean of excluded trees
ok("scope: agent files exist", len(G.iter_files("agent")) > (100 if MOTHER else 20), len(G.iter_files("agent")))
ok("scope: no scratch/fixtures/state leaks",
   not any(s in str(f) for f in G.iter_files("agent") for s in ("/scratch/", "/fixtures/", "/state/")))
mok("scope: ad06 hits the project dir",
   any("AD06" in str(f) for f in G.iter_files("ad06")), len(G.iter_files("ad06")))
mok("scope: operation log is indexed",
   any(str(f).endswith("AI-Agent/operations.md") for f in G.iter_files("agent")))

# search(): live smoke on the real vault, read-only
r1 = G.search("rolled_back", "agent")
mok("live: rolled_back -> operations.md", len(r1) > 0 and any("operations.md" in h["file"] for h in r1),
   [h["file"] for h in r1][:2])
r2 = G.search("OP-0002", "agent")
op_hits = [h for h in r2 if "operations.md" in h["file"]]
mok("live: OP-0002 -> one op block, not the 80KB log",
   len(op_hits) > 0 and all(h["bytes"] < 5000 for h in op_hits), [(h["bytes"]) for h in op_hits])
r3 = G.search("prefix caching", "ad06")
mok("live: prefix caching -> AD06 notes", len(r3) > 0, [h["file"] for h in r3][:2])
ok("live: gibberish -> no hits", G.search("xyzzyqq nonexistentzz") == [])
ok("live: top cap respected", len(G.search(_U(r"\u0627\u0644\u0637\u0628\u0642\u0629"), "agent", top=3)) <= 3)

# scope "stratum" is a real scope, only existing dirs are walked, hits carry forward-slash paths
ok("scope: stratum defined", "stratum" in G.SCOPES and set(G.SCOPES["stratum"]) <= set(G.SCOPES["all"]), G.SCOPES.get("stratum"))
ok("scope: stratum files are inside it", all(p.relative_to(G.VAULT).parts[0] in G.SCOPES["stratum"] for p in G.iter_files("stratum")))
ok("live: hit paths use /", all("\\" not in h["file"] for h in G.search(_U(r"\u0627\u0644\u0637\u0628\u0642\u0629"), "agent", top=3)))

# AD13 B retrofit: Lucene's Arabic light stemmer on query terms (Arabic written as escapes)
_LS = lambda s: G.light_stem(G.normalize_ar(_U(s)))
aok("stem: the article and the wa+article go", _LS(r"\u0627\u0644\u062d\u0627\u0631\u0633") == _U(r"\u062d\u0627\u0631\u0633") and _LS(r"\u0648\u0627\u0644\u062d\u0627\u0631\u0633") == _U(r"\u062d\u0627\u0631\u0633"))
aok("stem: one suffix goes (her, plural at)", _LS(r"\u062d\u0627\u0631\u0633\u0647\u0627") == _U(r"\u062d\u0627\u0631\u0633") and _LS(r"\u0627\u0644\u0645\u0643\u062a\u0628\u0627\u062a") == _U(r"\u0645\u0643\u062a\u0628"))
aok("stem: short words and words that would keep under two letters are left alone", _LS(r"\u0639\u0644\u0645") == _U(r"\u0639\u0644\u0645") and _LS(r"\u0648\u0632\u0646") == _U(r"\u0648\u0632\u0646") and _LS(r"\u0627\u0644\u0628") == _U(r"\u0627\u0644\u0628"))
aok("stem: a prefix that would leave one letter is skipped for the next rule", _LS(r"\u0648\u0627\u0644\u0628") == _U(r"\u0627\u0644\u0628"), _LS(r"\u0648\u0627\u0644\u0628"))
aok("stem: negative control, distinct roots stay distinct", _LS(r"\u0639\u0644\u0645") != _LS(r"\u0639\u0627\u0644\u0645") and _LS(r"\u0643\u062a\u0627\u0628") != _LS(r"\u0643\u0627\u062a\u0628"))
ok("stem: Latin and mixed tokens are untouched", G.terms("Search tools v2") == ["search", "tools", "v2"] and G.light_stem("ab12") == "ab12")
aok("terms: the query with the article equals the bare query", G.terms(_U(r"\u0627\u0644\u062d\u0627\u0631\u0633 \u0627\u0644\u0642\u0631\u0627\u0621\u0629")) == G.terms(_U(r"\u062d\u0627\u0631\u0633 \u0642\u0631\u0627\u0621")))
_body = _U(r"\u062d\u0627\u0631\u0633 \u0627\u0644\u0642\u0631\u0627\u0621\u0629 \u064a\u0639\u0645\u0644 \u0647\u0646\u0627")
_q = _U(r"\u0627\u0644\u062d\u0627\u0631\u0633 \u0627\u0644\u0642\u0631\u0627\u0621\u0629")
aok("recall: an article the text lacks no longer hides the unit", all(tf > 0 for tf in G.unit_stats("", _body, G.terms(_q))[0]), G.unit_stats("", _body, G.terms(_q)))
os.environ["STRATUM_ARABIC_STEM"] = "0"
_off = G.unit_stats("", _body, G.terms(_q))[0]
del os.environ["STRATUM_ARABIC_STEM"]
aok("kill switch: with STRATUM_ARABIC_STEM=0 the old behaviour returns", _off[0] == 0 and _off[1] > 0, _off)
_roots = G.unit_stats("", _U(r"\u0639\u0644\u0645 \u0627\u0644\u0646\u0627\u0633"), G.terms(_U(r"\u0639\u0627\u0644\u0645")))[0]
aok("precision: a different root does not match", _roots == [0], _roots)

# AD13 B retrofit: --json (qmd, grepdown and kbx have a machine-readable output for agents); the text output is untouched
import json as _json
import subprocess as _sp
import sys as _sys
_run = lambda *a: _sp.run([_sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "g04_search.py"), *a], capture_output=True, text=True, encoding="utf-8")
_pj = _run("--json", "--scope", "agent", "--top", "3", "ratchet", "commit")
try:
    _jo = _json.loads(_pj.stdout)
except ValueError:
    _jo = {}
ok("json: one parsable object with the documented keys", _pj.returncode == 0 and _jo.get("query") == "ratchet commit"
   and {"query", "scope", "relaxed", "hits", "files", "files_total"} <= set(_jo), _pj.stdout[:200])
ok("json: hits carry file, title, 1-based line, lines, scores in descending order, at most --top",
   0 < len(_jo.get("hits", [])) <= 3 and all({"file", "title", "line", "lines", "bytes", "file_bytes", "score", "snippet"} <= set(h) and h["line"] >= 1 for h in _jo["hits"])
   and [h["score"] for h in _jo["hits"]] == sorted((h["score"] for h in _jo["hits"]), reverse=True), _jo.get("hits", [])[:1])
_pt = _run("--scope", "agent", "--top", "3", "ratchet", "commit")
ok("json: the same hits in the same order as the text output", [h["file"] for h in _jo.get("hits", [])] == [l.split(" ")[2] for l in _pt.stdout.splitlines() if l.startswith("- ")][:len(_jo.get("hits", []))], (_pt.stdout[:160],))
import re as _re
_tx = [(int(m.group(1)), int(m.group(2))) for l in _pt.stdout.splitlines() if l.startswith("- ") for m in [_re.search(r"\(L(\d+)\+(\d+),", l)] if m]
ok("json: line and lines equal the L<line>+<lines> of the text output", [(h["line"], h["lines"]) for h in _jo.get("hits", [])] == _tx[:len(_jo.get("hits", []))] and bool(_tx), (_tx, [(h["line"], h["lines"]) for h in _jo.get("hits", [])]))
ok("json: the text output has no JSON and keeps its summary line", "G04A" in _pt.stdout and not _pt.stdout.lstrip().startswith("{"))
_pr = _run("--json", "--scope", "agent", "zzqxunmatchableone zzqxunmatchabletwo")
ok("json: a query with no hit is an empty list, not an error", _pr.returncode == 0 and _json.loads(_pr.stdout)["hits"] == [] and _json.loads(_pr.stdout)["relaxed"] is None, _pr.stdout[:160])
_pa = _run("--json", "--scope", "agent", "--top", "5", "ratchet", "zzqxunmatchable")
_ja = _json.loads(_pa.stdout)
ok("json: the relaxed fallback is reported as matched and total", _ja["relaxed"] == {"matched": 1, "total": 2} and _ja["hits"], _pa.stdout[:200])

# SHW-T73: a member's vault, asked through the command. The scripts are copied without `_locale_ar`, as a release has
# them, so the same checks run in the mother vault and in a release.
import shutil as _sh
import tempfile as _tmp
from pathlib import Path as _P

from _vaultlib import scrub_git_env

scrub_git_env()  # a hook's GIT_* must not reach the temporary repository

_HERE = _P(__file__).resolve().parent
_BOX = _P(_tmp.mkdtemp(prefix="g04-"))
_BIN = _BOX / "bin" / "AI-Agent" / "scripts"
_BIN.mkdir(parents=True)
for _n in ("g04_search", "_vaultlib", "privacy_local", "owner_settings", "release_files"):
    _sh.copy(_HERE / f"{_n}.py", _BIN)
_W = _BOX / "state" / "scratch" / "v"          # condition 3: the vault itself lies in folders with these names


def put(name: str, text: "str | bytes", root: _P = _W) -> _P:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def cmd(*args: str, root: _P = _W, scripts: _P = _BIN) -> str:
    env = {**os.environ, "VAULT": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
    done = _sp.run([_sys.executable, str(scripts / "g04_search.py"), *args], capture_output=True, text=True,
                   encoding="utf-8", env=env, check=False)
    return done.stdout + done.stderr


def js(*args: str, root: _P = _W) -> dict:
    try:
        return _json.loads(cmd("--json", *args, root=root))
    except ValueError:
        return {}


def top_hit(word: str) -> dict:
    return next(iter(js(word).get("hits", [])), {})


def files_of(out: dict) -> list:
    return [h["file"] for h in out.get("hits", [])]


_sp.run(["git", "init", "-q", str(_W)], check=True)
FOUND = {
    "zqtagb": ("02-Areas/tagb.md", "---\ntags:\n  - zqtagb\n---\n\n# T\n\ntext\n"),
    "zqtagi": ("02-Areas/tagi.md", "---\ntags: [one, zqtagi]\n---\n\n# T\n\ntext\n"),
    "zqauthor": ("02-Areas/auth.md", "---\nauthor: Zqauthor\n---\n\n# T\n\ntext\n"),
    "zqalias": ("02-Areas/al.md", "---\naliases:\n  - zqalias\n---\n\n# T\n\ntext\n"),
    "zqtitle": ("02-Areas/ti.md", "---\ntitle: The zqtitle\n---\ntext\n"),
    "zqown": ("my-notes/a.md", "# Trip\n\nzqown stands here.\n"),
    "zqdeep": ("my-notes/deep/er/d.md", "# Trip\n\nzqdeep stands here.\n"),
    "zqnohead": ("02-Areas/plain.md", "zqnohead stands in a note without a heading.\n"),
    "zqpre": ("02-Areas/pre.md", "zqpre stands before it.\n\n# Later\n\ntext\n"),
    "zqheading": ("02-Areas/head.md", "# Zqheading\n\ntext\n"),
    "zqempty": ("02-Areas/empty.md", "# One\n\ntext\n\n## Zqempty\n"),
    "zqfilename": ("02-Areas/zqfilename.md", "# T\n\ntext\n"),
    "zqstate": ("my-notes/state/s.md", "# T\n\nzqstate\n"),
    "zqarea": ("02-Areas/scratch/s.md", "# T\n\nzqarea\n"),
    "zqroot": ("quick.md", "# T\n\nzqroot\n"),
    "zqupper": ("my-notes/U.MD", "# T\n\nzqupper\n"),
    "zqcrlf": ("my-notes/crlf.md", "---\r\ntags: [zqcrlf]\r\n---\r\n\r\n# T\r\n\r\ntext\r\n"),
    "zqbom": ("my-notes/bom.md", b"\xef\xbb\xbf---\ntags: [zqbom]\n---\n\n# T\n\ntext\n"),
}
for _word, (_name, _text) in FOUND.items():
    put(_name, _text)
for _word, (_name, _text) in FOUND.items():
    ok(f"T73-found-{_word}", files_of(js(_word)) == [_name], files_of(js(_word)))
_e = top_hit("zqempty")
ok("T73-a-part-without-text-shows-its-heading", (_e.get("line"), _e.get("snippet")) == (5, ["## Zqempty"]), _e)
_e = top_hit("zqpre")
ok("T73-the-line-of-the-first-part-is-true", _e.get("line") == 1, _e)

HIDDEN = [".hidden/h.md", ".venv/h.md", ".obsidian/h.md", ".trash/h.md", "node_modules/h.md", ".vault-release/h.md",
          "LICENSES/h.md", "AI-Agent/scratch/h.md", "AI-Agent/scripts/fixtures/h.md", "AI-Agent/state/h.md",
          "01-Projects/app/h.md"]
put("01-Projects/app/.stratum-project", "")
for _name in HIDDEN:
    put(_name, "# T\n\nzqhidden plan\n")
_e = js("zqhidden")
ok("T73-the-folders-that-stay-out", _e.get("hits") == [] and _e.get("files_total") == 0, files_of(_e))
ok("T73-a-miss-names-the-project-folder", "project folders, not searched: 01-Projects/app" in cmd("zqhidden"))
put("my-notes/plan.md", "# Plan\n\nplan of the week\n")
_e = cmd("zqhidden", "plan")
ok("T73-so-does-a-half-hit", "# no unit holds all 2 terms" in _e and "searched: 01-Projects/app" in _e, _e)
_e = cmd("zqown")
ok("T73-and-a-full-hit", "searched: 01-Projects/app" in _e and "not searched: other properties" not in _e, _e)
_e = cmd("zqnowhere")
ok("T73-files-0-stands-on-its-own-line", "files 0" in _e.splitlines(), _e)
ok("T73-a-miss-says-what-was-not-searched",
   "not searched: other properties, files that are not .md, linked folders, hidden folders, LICENSES" in _e, _e)
ok("T73-json-always-says-it", js("zqown").get("not_searched", {}).get("project_folders") == ["01-Projects/app"]
   and "other properties" in js("zqown").get("not_searched", {}).get("kinds", []), js("zqown").get("not_searched"))
put("my-notes/st.md", "---\nstatus: zqstatus\ncourse: zqcourse\n---\n\n# T\n\ntext\n")
ok("T73-no-other-property-and-no-name-of-one", js("zqstatus").get("hits") == [] and js("aliases").get("hits") == [],
   (files_of(js("zqstatus")), files_of(js("aliases"))))

# the parts are counted in the folded text by line number, so folding must keep every line
_odd = "a\u200b\n\u200b\nb\x0bc\x0cd\x1ce\x85f\u2028g\u2029h\n\u0301i\n\ufb01\n\u2100\n\n"
ok("T73-folding-keeps-the-lines", len(G.fold(_odd).splitlines()) == len(_odd.splitlines())
   if hasattr(G, "fold") else False)

_table = getattr(G, "FOLD", {})
ok("T73-no-form-is-folded-into-another", bool(_table) and not set(_table) & set(_table.values()))

# letters: each form finds the other, with and without the marks, all three sets of digits, a combining hamza
PAIRS = [
    (r"\u0623\u0628\u0647\u0627", r"\u0627\u0628\u0647\u0627"),
    (r"\u0631\u062d\u0644\u0629", r"\u0631\u062d\u0644\u0647"),
    (r"\u0645\u0628\u0646\u0649", r"\u0645\u0628\u0646\u064a"),
    (r"\u0645\u0624\u0645\u0646", r"\u0645\u0648\u0645\u0646"),
    (r"\u0642\u0627\u0626\u0645", r"\u0642\u0627\u064a\u0645"),
    (r"\u06a9\u062a\u0628", r"\u0643\u062a\u0628"),
    (r"\u0641\u06cc\u0644", r"\u0641\u064a\u0644"),
    (r"\u0643\u064e\u062a\u064e\u0628\u064e", r"\u0643\u062a\u0628"),
    (r"\u0627\u0654\u0628\u062f", r"\u0623\u0628\u062f"),
    (r"\u0664\u0665\u0666\u0667", "4567"),
    (r"\u06f4\u06f5\u06f6\u06f8", "4568"),
]
for _i, (_a, _b) in enumerate(PAIRS):
    for _j, (_note, _q) in enumerate(((_a, _b), (_b, _a))):
        _v = _BOX / f"letters{_i}{_j}"
        put("02-Areas/n.md", f"# T\n\n{_U(_note)}\n", _v)
        ok(f"T73-letters-{_i}-{_j}", files_of(js(_U(_q), root=_v)) == ["02-Areas/n.md"], (_note, _q))
_v = _BOX / "article"
put("02-Areas/n.md", _U(r"# T\n\n\u0631\u062d\u0644\u0629 \u0637\u0648\u064a\u0644\u0629\n"), _v)
_e = js(_U(r"\u0627\u0644\u0631\u062d\u0644\u0629"), root=_v)
ok("T73-a-word-with-its-article", files_of(_e) == ["02-Areas/n.md"], files_of(_e))
if HAS_AR:
    _table = getattr(G, "FOLD", {})
    _maps = {**str.maketrans(G.locale_value("NORMALIZE")), **str.maketrans(G.locale_value("PERSIAN_FOLD"))}
    ok("T73-the-table-equals-the-mother-vaults", _table == {k: ord(v) for k, v in _maps.items()}, "")
    ok("T73-it-changes-no-folded-word", all(chr(c) == G.normalize_ar(chr(c)) for c in _table.values()))
    _out = G.locale_value("SEARCH_LEAVES_OUT", ())
    _top = {p.relative_to(G.VAULT).parts[0] for p in G.iter_files("all")}
    ok("T73-the-owners-folders-stay-out", len(_out) == 6 and not _top & set(_out), len(_out))

# a local note is marked wherever its name stands; an unreadable list says so
put("02-Areas/loc.md", "---\nprivacy: local\n---\n\n# T\n\nzqlocal one\n")
put("02-Areas/listed.md", "# T\n\nzqlocal two\n")
put("02-Areas/open.md", "# T\n\nzqlocal three\n")
_ex = _W / ".git/info/exclude"
import privacy_local as _PL
_ex.write_text(_PL.write_block("", ["02-Areas/listed.md"]), encoding="utf-8")
_MARK = "[stays on this machine]"
_e = cmd("zqlocal")
_hit = {n: any(ln.startswith("- ") and f"{n} {_MARK} ::" in ln for ln in _e.splitlines())
        for n in ("02-Areas/loc.md", "02-Areas/listed.md", "02-Areas/open.md")}
ok("T73-the-mark-on-the-hits-line", list(_hit.values()) == [True, True, False], _e)
_line = next((ln for ln in _e.splitlines() if ln.startswith("files 3")), "")
ok("T73-the-mark-in-the-files-line",
   f"02-Areas/loc.md(1) {_MARK}" in _line and f"02-Areas/listed.md(1) {_MARK}" in _line
   and "02-Areas/open.md(1)" in _line and _line.count(_MARK) == 2, _line)
_e = js("zqlocal")
for _key in ("hits", "files"):
    ok(f"T73-local-in-json-{_key}", {h["file"]: h.get("local") for h in _e.get(_key, [])} == {
        "02-Areas/loc.md": True, "02-Areas/listed.md": True, "02-Areas/open.md": False}, _e.get(_key))
ok("T73-the-list-was-read", _e.get("local_list") == "read", _e.get("local_list"))
_ex.rename(_ex.with_name("aside"))
_ex.mkdir()
_e, _t = js("zqlocal"), cmd("zqlocal")
ok("T73-an-unreadable-list-in-json", _e.get("local_list") == "unreadable" and {
    h["file"]: h.get("local") for h in _e.get("hits", [])} == {"02-Areas/loc.md": True, "02-Areas/listed.md": None,
                                                     "02-Areas/open.md": None}, _e)
ok("T73-an-unreadable-list-in-text", _t.count("the list of local notes could not be read: any hit may be local") == 1
   and "02-Areas/open.md" in _t, _t)
_ex.rmdir()
_ex.with_name("aside").rename(_ex)

# what cannot be read is counted, on a hit and on a miss; the names of notes forge no line
put("my-notes/u16.md", "# T\n\nzqsixteen\n".encode("utf-16"))
put("my-notes/u16le.md", "# T\n\nzqsixteen\n".encode("utf-16-le"))
put("my-notes/c1256.md", _U(r"# T\n\n\u0645\u0631\u062d\u0628\u0627\n").encode("cp1256"))
_n = 3
if hasattr(os, "geteuid") and os.geteuid() != 0:
    put("my-notes/shut.md", "# T\n\nzqshut\n").chmod(0)
    _n = 4
_line = f"not read: {_n} (no access, or not saved as UTF-8)"
ok("T73-not-read-on-a-miss", _line in cmd("zqsixteen") and js("zqsixteen").get("not_read") == _n, cmd("zqsixteen"))
ok("T73-not-read-on-a-hit", _line in cmd("zqown") and js("zqown").get("not_read") == _n, cmd("zqown"))
if os.name == "posix":
    _bad = f"my-notes/a\nfiles 9: b\x1b[2K {_MARK}.md"
    put(_bad, "# T \x1b[2K\n\nzqforged \x1b[2K here\n")
    _e = cmd("zqforged")
    ok("T73-a-name-forges-no-line", "\x1b" not in _e and not any(ln.startswith("files 9") for ln in _e.splitlines())
       and sum(ln.startswith("- ") for ln in _e.splitlines()) == 1, _e)
    ok("T73-json-keeps-the-true-name", files_of(js("zqforged")) == [_bad], js("zqforged"))

# a note that holds the words in two parts stands behind a part that holds both
put("my-notes/two.md", "# Zqhealth\n\ntext\n\n## Later\n\nzqiron and zqiron\n")
put("my-notes/one.md", "# T\n\n" + "word " * 60 + "zqhealth zqiron\n")
_e = js("zqhealth zqiron")
ok("T73-two-parts-stand-behind-one",
   files_of(_e) == ["my-notes/one.md", "my-notes/two.md"] and not _e.get("relaxed"), _e)
put("my-notes/more.md", "# T\n\nzqa1\n\n## Second\n\nzqb1 zqc1\n")
_e = js("zqa1 zqb1 zqc1")
ok("T73-its-line-shows-the-part-with-more-words", [h["title"] for h in _e.get("hits", [])] == ["Second"], _e)
_e = js("zqown zqdeep")
ok("T73-half-of-the-words-as-today", (_e.get("relaxed") or {}).get("matched") == 1 and len(_e.get("hits", [])) == 2, _e)

# a release: at most two parts of one file, and one place for the member
_R = _BOX / "release"
for _i in range(6):
    put(f"AI-Agent/p{_i}.md", "# Zqcommon\n\nzqcommon zqcommon zqcommon\n", _R)
put("03-Resources/long.md", "".join(f"## Part {i} zqlong\n\nzqlong zqlong\n\n" for i in range(6)), _R)
put("my-notes/long.md", "# T\n\n" + "word " * 80 + "zqlong\n", _R)
put("my-notes/long2.md", "# T\n\n" + "word " * 90 + "zqlong\n", _R)
put("my-notes/m.md", "# T\n\n" + "word " * 80 + "zqcommon\n", _R)
put("release_manifest.json", _json.dumps({"files": {**{f"AI-Agent/p{i}.md": "" for i in range(6)},
                                                   "03-Resources/long.md": ""}}), _R)
_e = js("zqcommon", root=_R)
ok("T73-one-place-for-the-member", files_of(_e)[-1:] == ["my-notes/m.md"] and len(files_of(_e)) == 5
   and _e.get("files_total") == 7, files_of(_e))
ok("T73-the-text-shows-the-same", "my-notes/m.md ::" in cmd("zqcommon", root=_R), cmd("zqcommon", root=_R))
_e = files_of(js("--top", "4", "zqlong", root=_R))
ok("T73-two-parts-of-one-file", _e.count("03-Resources/long.md") == 2 and len(_e) == 4, _e)
_e = files_of(js("zqlong", root=_R))
ok("T73-a-free-place-is-filled", _e.count("03-Resources/long.md") == 3 and len(_e) == 5, _e)
(_R / "release_manifest.json").unlink()
_e = files_of(js("zqcommon", root=_R))
ok("T73-no-such-rule-without-the-list", "my-notes/m.md" not in _e and len(_e) == 5, _e)


def tree(root: _P) -> list:
    return sorted((str(p), p.lstat().st_mtime_ns) for p in root.rglob("*"))


_before = tree(_BOX)
cmd("zqown"), cmd("--json", "zqlocal"), cmd("zqnowhere")
ok("T73-a-search-writes-nothing", tree(_BOX) == _before)
_sh.rmtree(_BOX)

FAILS = [t for t in T if not t[1]]
for name, cond, got in T:
    print(("PASS" if cond else "FAIL") + f" {name}" + (f" [{got}]" if got and not cond else ""))
print(f"G04-TESTS {len(T) - len(FAILS)}/{len(T)}")
if FAILS:
    raise SystemExit(1)
