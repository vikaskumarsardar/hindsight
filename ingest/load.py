"""Load facts.json into Relate.

Batched UNWIND throughout: VERIFIED.md records the engine's guidance of a few tens of
thousands of rows per statement, and a per-node CREATE loop is orders of magnitude slower.
MERGE keeps the load idempotent, so re-running the parser on the same commit converges
instead of duplicating.
"""
import json, os, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pylib"))
import relate

BATCH = 10000

NODE_CYPHER = {
    "File":   "UNWIND $rows AS r MERGE (f:File {id: r.id}) SET f.path = r.path, f.loc = r.loc",
    "Symbol": ("UNWIND $rows AS r MERGE (s:Symbol {id: r.id}) "
               "SET s.name = r.name, s.file = r.file, s.line = r.line, "
               "s.exported = r.exported, s.kindOf = r.kindOf"),
    "Test":   "UNWIND $rows AS r MERGE (t:Test {id: r.id}) SET t.name = r.name, t.file = r.file",
    "Commit": ("UNWIND $rows AS r MERGE (c:Commit {id: r.id}) "
               "SET c.sha = r.sha, c.ts = r.ts, c.subject = r.subject, "
               "c.conventional = r.conventional, c.isRevert = r.isRevert"),
}

# Endpoint labels are pinned per edge type so MERGE cannot invent a node of the wrong
# label when a fact file is malformed.
EDGE_SPEC = {
    "CALLS":      ("Symbol", "Symbol"),
    "DEFINED_IN": ("Symbol", "File"),
    "IMPORTS":    ("File",   "File"),
    "COVERS":     ("Test",   "Symbol"),
    "TOUCHED":    ("Commit", "Symbol"),
}


def batches(seq, n=BATCH):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def validate(facts):
    """Reject dangling edges before writing anything.

    MERGE on a missing endpoint silently creates an empty phantom node, and every
    traversal afterwards is wrong in a way nothing surfaces. Refusing the file is the
    only safe response.
    """
    ids = {n["id"] for n in facts["nodes"]}
    bad = [e for e in facts["edges"] if e["from"] not in ids or e["to"] not in ids]
    if bad:
        sample = "; ".join(f'{e["type"]} {e["from"]} -> {e["to"]}' for e in bad[:3])
        raise SystemExit(f"refusing to load: {len(bad)} edge(s) with a missing endpoint. {sample}")
    unknown = {e["type"] for e in facts["edges"]} - set(EDGE_SPEC)
    if unknown:
        raise SystemExit(f"refusing to load: unknown edge type(s) {sorted(unknown)}")
    return len(ids)


def load(facts_path, store):
    facts = json.load(open(facts_path, encoding="utf-8"))
    n_ids = validate(facts)

    conn = relate.connect(store)
    for label in ("File", "Symbol", "Test", "Commit"):
        conn.execute(f"CREATE INDEX FOR (n:{label}) ON (n.id)")

    t0 = time.time()
    written = {}
    for kind, cypher in NODE_CYPHER.items():
        rows = [dict(n["props"], id=n["id"]) for n in facts["nodes"] if n["kind"] == kind]
        if not rows:
            continue
        for b in batches(rows):
            conn.execute(cypher, {"rows": b})
        written[kind] = len(rows)
    t_nodes = time.time() - t0

    t0 = time.time()
    for etype, (lfrom, lto) in EDGE_SPEC.items():
        rows = [{"f": e["from"], "t": e["to"]} for e in facts["edges"] if e["type"] == etype]
        if not rows:
            continue
        cypher = (f"UNWIND $rows AS r MATCH (a:{lfrom} {{id: r.f}}), (b:{lto} {{id: r.t}}) "
                  f"MERGE (a)-[:{etype}]->(b)")
        for b in batches(rows):
            conn.execute(cypher, {"rows": b})
        written[etype] = len(rows)
    t_edges = time.time() - t0

    conn.commit()
    conn.flush()
    counts = conn.execute(
        "MATCH (n) RETURN count(n) AS nodes").single()["nodes"]
    rels = conn.execute(
        "MATCH ()-[r]->() RETURN count(r) AS rels").single()["rels"]
    conn.close()

    print(f"loaded {facts['source']['repo']}@{facts['source']['commit']} -> {store}")
    print(f"  input: {n_ids} unique node ids, {len(facts['edges'])} edges")
    print(f"  written: {json.dumps(written)}")
    print(f"  store now holds {nodes_fmt(counts)} nodes / {nodes_fmt(rels)} relationships")
    print(f"  nodes {t_nodes:.2f}s · edges {t_edges:.2f}s")


def nodes_fmt(v):
    return f"{int(v):,}"


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/load.py <facts.json> <store>")
    load(sys.argv[1], sys.argv[2])
