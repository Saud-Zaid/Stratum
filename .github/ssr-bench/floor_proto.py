"""Prototype of F (three hashed answers), M (same namespace, run(ns)) and Y (C YAML loader). proto.py <vault> F,M,Y"""
import sys
from pathlib import Path
v=Path(sys.argv[1])/'AI-Agent/scripts'; on=sys.argv[2].split(',')
def sub(f,a,b):
    p=v/f; s=p.read_text(encoding='utf-8'); assert a in s,(f,a); p.write_text(s.replace(a,b,1),encoding='utf-8',newline='\n')
if 'M' in on: sub('privacy_local.py','    """Entry point."""\n','''    """Entry point."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "message" and not args[1].startswith("-"):
        from types import SimpleNamespace
        for stream in (sys.stdout, sys.stderr):
            if getattr(stream, "reconfigure", None): stream.reconfigure(encoding="utf-8", errors="replace")
        try:
            return run(SimpleNamespace(root="", staged=False, command="message", path=args[1]))
        except (Refused, OSError, ValueError) as e:
            print(f"privacy_local: {shown(str(e))}", file=sys.stderr)
            return 1
''')
if 'F' in on:
    sub('_vaultlib.py','def code_fingerprint(entry: Path, extra: tuple = ()) -> str:','''def kept_answer(conn, kind, parts, make, good):
    """An answer kept under the hash of everything that decides it, its own code too; any doubt computes it."""
    import hashlib, json, sqlite3
    if conn is None: return make()
    h = hashlib.sha256(kind.encode())
    for p in parts: h.update(b"%d:" % len(p)); h.update(p)
    key = h.hexdigest()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS audit_answers (kind TEXT, key TEXT, value TEXT, PRIMARY KEY (kind, key))")
        row = conn.execute("SELECT value FROM audit_answers WHERE kind = ? AND key = ?", (kind, key)).fetchone()
        if row and good(v := json.loads(row[0])): return v
    except (sqlite3.Error, ValueError, TypeError): pass
    v = make()
    try:
        with conn: conn.execute("INSERT OR REPLACE INTO audit_answers VALUES (?, ?, ?)", (kind, key, json.dumps(v)))
    except sqlite3.Error: pass
    return v


def code_fingerprint(entry: Path, extra: tuple = (), conn=None) -> str:''')
    s=(v/'_vaultlib.py').read_text(encoding='utf-8')
    a=s.index('    seen: dict[str, bytes] = {}\n    stack = [entry.stem, *extra]'); b=s.index('    h = hashlib.sha1()\n    for name in sorted(seen)')
    body=s[a:b]; new='    def collect():\n'+''.join('    '+l if l.strip() else l for l in body.splitlines(True))+'        return sorted(seen)\n'
    new+='''    data = {n: p.read_bytes() for n, p in sorted(local.items())}
    parts = [str(entry).encode(), repr(extra).encode(), sys.version.encode(), *(x for n, d in data.items() for x in (n.encode(), d))]
    names = kept_answer(conn, "code", parts, collect, lambda x: type(x) is list and all(n in data for n in x) and entry.stem in x)
    seen = {n: data[n] for n in names}
'''
    (v/'_vaultlib.py').write_text(s[:a]+new+s[b:],encoding='utf-8',newline='\n')
    sub('audit.py','code_fingerprint(Path(__file__))','code_fingerprint(Path(__file__), conn=db_conn)')
    sub('audit.py','_dla.check()','_dla.check(db_conn)')
    sub('derive_live_arch.py','def ast_measured()','def ast_measured(conn=None)'); sub('derive_live_arch.py','def measured()','def measured(conn=None)')
    sub('derive_live_arch.py','        return ast_measured()','        return ast_measured(conn)'); sub('derive_live_arch.py','def check()','def check(conn=None)')
    sub('derive_live_arch.py','= measured()','= measured(conn)')
    sub('derive_live_arch.py','''    bad = 0
    for p in files:
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError):
            bad += 1
''','''    def count():
        bad = 0
        for p in files:
            try:
                ast.parse(p.read_text(encoding="utf-8"))
            except (SyntaxError, ValueError):
                bad += 1
        return bad
    import sys
    from _vaultlib import kept_answer
    parts = [sys.version.encode(), Path(__file__).read_bytes(), *(x for p in files for x in (p.name.encode(), p.read_bytes()))]
    bad = kept_answer(conn, "parse", parts, count, lambda x: type(x) is int and 0 <= x <= len(files))
''')
    sub('audit.py','''                        enc = tiktoken.get_encoding("o200k_base")
                        return len(enc.encode((VAULT / path).read_text(encoding="utf-8")))''','''                        from _vaultlib import kept_answer, _O200K_SHA256
                        text = (VAULT / path).read_text(encoding="utf-8")
                        return kept_answer(db_conn, "o200k", [Path(__file__).read_bytes(), tiktoken.__version__.encode(), _O200K_SHA256.encode(), text.encode("utf-8")],
                                           lambda: len(tiktoken.get_encoding("o200k_base").encode(text)), lambda x: type(x) is int and x >= 0)''')
if 'Y' in on:
    sub('_vaultlib.py','_YAML_LOADER = getattr','yaml.safe_load = lambda t: yaml.load(t, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))\n_c0 = yaml.compose\nyaml.compose = lambda t, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader): _c0(t, Loader)\n_YAML_LOADER = getattr')
