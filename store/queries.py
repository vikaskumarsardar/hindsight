"""The money queries.

Each is multi-hop by nature: the answer lives in how things connect, not in any single
row. That is the whole claim of this project, so these stay small and readable -- the
Cypher sits next to the code that interprets its rows rather than in a constants file,
because they change together.
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pylib"))
import relate


TEST_SUFFIXES = (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.mts")


def is_test_path(path):
    return any((path or "").endswith(x) for x in TEST_SUFFIXES)


def open_store(path, read_only=True):
    """Readers open read-only: a second *writable* open is refused by the single-writer
    lease (VERIFIED.md G8), so the MCP server and the ingester would otherwise fight."""
    return relate.connect(path, read_only=read_only)


def find_symbol(conn, name, file_hint=None):
    """Resolve a human-typed name to candidate symbols. Names are not unique across a
    repo, so callers decide -- guessing here would silently answer about the wrong one."""
    q = ("MATCH (s:Symbol) WHERE s.name = $name "
         + ("AND s.file CONTAINS $hint " if file_hint else "")
         + "RETURN s.id AS id, s.name AS name, s.file AS file, s.line AS line, "
           "s.kindOf AS kindOf ORDER BY s.file LIMIT 26")   # 26 so callers can say ">25"
    params = {"name": name}
    if file_hint:
        params["hint"] = file_hint
    return conn.execute(q, params).fetchall()


def blast_radius(conn, symbol_id, depth=4):
    """Everything that transitively calls this symbol, with how far away it is.

    Bounded depth matters: call graphs contain cycles, and an unbounded traversal over a
    cyclic graph is a good way to wait forever. Depth also *is* the signal -- a direct
    caller is a different risk from one four hops out.
    """
    rows = conn.execute(
        f"MATCH path = (caller:Symbol)-[:CALLS*1..{int(depth)}]->(target:Symbol {{id: $id}}) "
        # a CALLS cycle otherwise makes a symbol its own caller
        "WHERE caller.id <> $id "
        "RETURN DISTINCT caller.id AS id, caller.name AS name, caller.file AS file, "
        "caller.line AS line, min(length(path)) AS hops "
        "ORDER BY hops, file", {"id": symbol_id}).fetchall()
    return rows


def split_callers(rows):
    """Production callers answer "what breaks"; test callers answer "what will catch it".

    Mixing them buries the first in the second -- changing a popular symbol surfaces
    hundreds of test callbacks and a handful of production ones, and the handful is the
    part a human has to think about.
    """
    prod, tests = [], []
    for r in rows:
        (tests if is_test_path(r["file"]) else prod).append(r)
    return prod, tests


def tests_covering(conn, symbol_id, depth=4):
    """Tests that reach this symbol, directly or through the call graph.

    Needs COVERS edges from a coverage run; returns empty until those are ingested.
    """
    return conn.execute(
        f"MATCH (t:Test)-[:COVERS]->(s:Symbol)-[:CALLS*0..{int(depth)}]->(target:Symbol {{id: $id}}) "
        "RETURN DISTINCT t.name AS test, t.file AS file ORDER BY file, test",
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
        f"ORDER BY fix.ts DESC LIMIT {int(limit)}", {"id": symbol_id}).fetchall()


def summary(conn):
    out = {}
    for label in ("File", "Symbol", "Test", "Commit"):
        out[label] = conn.execute(
            f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
    for rel in ("CALLS", "DEFINED_IN", "IMPORTS", "COVERS", "TOUCHED",
                "FIXES", "BROKE", "FIXED_BY"):
        out[rel] = conn.execute(
            f"MATCH ()-[r:{rel}]->() RETURN count(r) AS n").single()["n"]
    return out


if __name__ == "__main__":
    store = sys.argv[1] if len(sys.argv) > 1 else "./hono-store"
    name = sys.argv[2] if len(sys.argv) > 2 else None
    conn = open_store(store)

    if not name:
        print(f"store {store}:")
        for k, v in summary(conn).items():
            print(f"  {k:12s} {int(v):,}")
        raise SystemExit(0)

    hits = find_symbol(conn, name, sys.argv[3] if len(sys.argv) > 3 else None)
    if not hits:
        raise SystemExit(f"no symbol named {name!r}")
    if len(hits) > 1:
        print(f"{len(hits)} symbols named {name!r}:")
        for h in hits:
            print(f"  {h['file']}:{h['line']}  [{h['kindOf']}]")
        print(f"\nusing {hits[0]['file']}:{hits[0]['line']}\n")
    target = hits[0]

    import time
    t0 = time.time()
    rows = blast_radius(conn, target["id"])
    ms = (time.time() - t0) * 1000

    prod, tests = split_callers(rows)
    print(f"blast radius of {target['name']}  ({target['file']}:{target['line']})")
    print(f"  {len(prod)} production callers · {len(tests)} tests will exercise it "
          f"· {ms:.1f}ms\n")
    by_hop = {}
    for r in prod:
        by_hop.setdefault(int(r["hops"]), []).append(r)
    for hop in sorted(by_hop):
        print(f"  {hop} hop{'s' if hop > 1 else ''} — {len(by_hop[hop])} production callers")
        for r in by_hop[hop][:8]:
            print(f"      {r['file']}:{r['line']}  {r['name']}")
        if len(by_hop[hop]) > 8:
            print(f"      … {len(by_hop[hop]) - 8} more")

    tests = tests_covering(conn, target["id"])
    print(f"\n  tests reaching it: {len(tests)}" + ("  (no COVERS edges ingested yet)" if not tests else ""))

    prior = prior_breakages(conn, target["id"])
    print(f"\n  prior breakages in {target['file']}: {len(prior)}"
          + ("  (no FIXES edges ingested yet)" if not prior else ""))
    for r in prior[:5]:
        print(f"      fix {r['fixSha']}  {str(r['fixSubject'])[:62]}")
        print(f"        ^ suspect {r['suspectSha']}  {str(r['suspectSubject'])[:52]}")
        print(f"          {r['gapDays']}d apart · {r['confidence']} · {r['basis']}")
    conn.close()
