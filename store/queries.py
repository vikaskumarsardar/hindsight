"""The money queries.

Each is multi-hop by nature: the answer lives in how things connect, not in any single
row. That is the whole claim of this project, so these stay small and readable -- the
Cypher sits next to the code that interprets its rows rather than in a constants file,
because they change together.
"""
import os, sys, time

_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(_ROOT, "pylib"))
sys.path.insert(0, _ROOT)
import relate
from schema import EDGE_SPEC, NODE_LABELS, is_test_callback, is_test_path


def open_store(path):
    """Open a store for reading.

    Always read-only: a second *writable* open is refused by the single-writer lease
    (VERIFIED.md G8), so a writable handle here would fight the ingester. There is
    deliberately no override -- writes go through ingest/load.py.
    """
    return relate.connect(path, read_only=True)


def find_symbol(conn, name, file_hint=None, line=None):
    """Resolve a human-typed name to candidate symbols. Names are not unique across a
    repo, so callers decide -- guessing here would silently answer about the wrong one."""
    q = ("MATCH (s:Symbol) WHERE s.name = $name "
         + ("AND s.file CONTAINS $hint " if file_hint else "")
         + ("AND s.line = $line " if line is not None else "")
         + "RETURN s.id AS id, s.name AS name, s.file AS file, s.line AS line, "
           "s.kindOf AS kindOf ORDER BY s.file LIMIT 26")   # 26 so callers can say ">25"
    params = {"name": name}
    if file_hint:
        params["hint"] = file_hint
    if line is not None:
        params["line"] = int(line)
    return conn.execute(q, params).fetchall()


MAX_DEPTH = 10


def _depth(depth):
    """Bound the traversal depth.

    depth=0 compiles to `*1..0`, which matches nothing and therefore reads as "nothing
    breaks" -- a confident wrong answer for a symbol with callers. Negative or very large
    values raise engine errors that reach an agent as opaque tracebacks.
    """
    d = int(depth)
    if d < 1 or d > MAX_DEPTH:
        raise ValueError(f"depth must be between 1 and {MAX_DEPTH}, got {d}")
    return d


def blast_radius(conn, symbol_id, depth=4):
    """Everything that transitively calls this symbol, with how far away it is.

    Bounded depth matters: call graphs contain cycles, and an unbounded traversal over a
    cyclic graph is a good way to wait forever. Depth also *is* the signal -- a direct
    caller is a different risk from one four hops out.
    """
    rows = conn.execute(
        f"MATCH path = (caller:Symbol)-[:CALLS*1..{_depth(depth)}]->(target:Symbol {{id: $id}}) "
        # a CALLS cycle otherwise makes a symbol its own caller
        "WHERE caller.id <> $id "
        "RETURN DISTINCT caller.id AS id, caller.name AS name, caller.file AS file, "
        "caller.line AS line, min(length(path)) AS hops "
        "ORDER BY hops, file", {"id": symbol_id}).fetchall()
    return rows


def split_callers(rows):
    """Split callers into (production, tests, test_helpers).

    Production callers answer "what breaks"; tests answer "what will catch it". Mixing
    them buries the first in the second. The third bucket matters too: a `describe` block
    or a fixture builder living in a test file is neither production code nor a test, and
    counting it as a test inflated the headline figure by 43 of 140 on hono's splitPath.
    """
    prod, tests, helpers = [], [], []
    for r in rows:
        if not is_test_path(r["file"]):
            prod.append(r)
        elif is_test_callback(r["name"]):
            tests.append(r)
        else:
            helpers.append(r)
    return prod, tests, helpers


def tests_covering(conn, symbol_id, depth=4):
    """Tests that reach this symbol, directly or through the call graph.

    COVERS edges are derived statically by ingest/coverage.py from the test's own resolved
    call graph; there is no runtime-coverage importer. Returns empty until those are
    ingested.
    """
    # DISTINCT on (name, file) collapsed tests sharing a title in one file -- 83 rows
    # for 97 distinct Test ids, undoing the per-line ids ingest assigns precisely so two
    # same-named tests stay apart.
    return conn.execute(
        f"MATCH (t:Test)-[:COVERS]->(s:Symbol)-[:CALLS*0..{_depth(depth)}]->(target:Symbol {{id: $id}}) "
        "RETURN DISTINCT t.id AS id, t.name AS test, t.file AS file ORDER BY file, test",
        {"id": symbol_id}).fetchall()


def prior_breakages(conn, symbol_id, limit=10):
    """Fix/suspect commit pairs touching the file this symbol lives in.

    These edges are heuristic by construction -- git knows a commit said `fix:` and which
    commit last touched the same file, not that one caused the other. The confidence
    property rides along so a caller can never mistake this for a measured test failure.
    """
    return conn.execute(
        "MATCH (s:Symbol {id: $id})-[:DEFINED_IN]->(f:File) "
        "MATCH (fix:Commit)-[r:FIXES]->(suspect:Commit) WHERE r.file = f.path "
        "RETURN fix.sha AS fixSha, fix.subject AS fixSubject, fix.ts AS fixTs, "
        "suspect.sha AS suspectSha, suspect.subject AS suspectSubject, "
        "r.gapDays AS gapDays, r.confidence AS confidence, r.basis AS basis "
        f"ORDER BY fix.ts DESC LIMIT {max(1, min(int(limit), 500))}", {"id": symbol_id}).fetchall()


def summary(conn):
    out = {}
    # Driven by the schema, so a new node label or edge type is reported automatically.
    for label in NODE_LABELS:
        out[label] = conn.execute(
            f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
    for rel in EDGE_SPEC:
        out[rel] = conn.execute(
            f"MATCH ()-[r:{rel}]->() RETURN count(r) AS n").single()["n"]
    return out


USAGE = """usage: queries.py <store> [symbol] [file-hint]

  <store>      path to a Relate store directory (e.g. ./hono-store)
  [symbol]     a symbol name; omit for a summary of the store
  [file-hint]  substring of the defining file, to disambiguate a repeated name
"""


def main(argv):
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(USAGE)
        return 0
    store = argv[1] if len(argv) > 1 else "./hono-store"
    name = argv[2] if len(argv) > 2 else None
    hint = argv[3] if len(argv) > 3 else None

    conn = open_store(store)
    try:
        return _run(conn, store, name, hint)
    finally:
        conn.close()


def _run(conn, store, name, hint):
    if not name:
        print(f"store {store}:")
        for k, v in summary(conn).items():
            print(f"  {k:12s} {int(v):,}")
        return 0

    hits = find_symbol(conn, name, hint)
    if not hits:
        print(f"no symbol named {name!r}", file=sys.stderr)
        return 1
    if len(hits) > 1:
        print(f"{len(hits)} symbols named {name!r}:")
        for h in hits:
            print(f"  {h['file']}:{h['line']}  [{h['kindOf']}]")
        print(f"\nusing {hits[0]['file']}:{hits[0]['line']}\n")
    target = hits[0]

    t0 = time.time()
    rows = blast_radius(conn, target["id"])
    ms = (time.time() - t0) * 1000

    prod, test_callers, helpers = split_callers(rows)
    print(f"blast radius of {target['name']}  ({target['file']}:{target['line']})")
    print(f"  {len(prod)} production callers · {len(test_callers)} tests will exercise it"
          + (f" · {len(helpers)} test helpers" if helpers else "")
          + f" · {ms:.1f}ms\n")
    by_hop = {}
    for r in prod:
        by_hop.setdefault(int(r["hops"]), []).append(r)
    for hop in sorted(by_hop):
        print(f"  {hop} hop{'s' if hop > 1 else ''} — {len(by_hop[hop])} production callers")
        for r in by_hop[hop][:8]:
            print(f"      {r['file']}:{r['line']}  {r['name']}")
        if len(by_hop[hop]) > 8:
            print(f"      … {len(by_hop[hop]) - 8} more")

    covering = tests_covering(conn, target["id"])
    print(f"\n  tests reaching it: {len(covering)}"
          + ("  (no COVERS edges ingested yet)" if not covering else ""))

    prior = prior_breakages(conn, target["id"])
    print(f"\n  prior breakages in {target['file']}: {len(prior)}"
          + ("  (no FIXES edges ingested yet)" if not prior else ""))
    for r in prior[:5]:
        print(f"      fix {r['fixSha']}  {str(r['fixSubject'])[:62]}")
        print(f"        ^ suspect {r['suspectSha']}  {str(r['suspectSubject'])[:52]}")
        print(f"          {r['gapDays']}d apart · {r['confidence']} · {r['basis']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
