"""Load facts.json into Relate.

Batched UNWIND throughout: VERIFIED.md records the engine's guidance of a few tens of
thousands of rows per statement, and a per-node CREATE loop is orders of magnitude slower.
MERGE keeps the load idempotent, so re-running the parser on the same commit converges
instead of duplicating.
"""
import json, os, sys, time

# python3 -I ignores PYTHONPATH (deliberate: deps live in ./pylib, and -I also keeps the
# cwd off sys.path), so each entry point adds the paths it needs itself.
_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(_ROOT, "pylib"))
sys.path.insert(0, _ROOT)
import relate
from schema import EDGE_SPEC, NODE_LABELS

BATCH = 10000

NODE_CYPHER = {
    "File":   ("UNWIND $rows AS r MERGE (f:File {id: r.id}) "
           "SET f.path = r.path, f.loc = coalesce(r.loc, f.loc)"),
    "Symbol": ("UNWIND $rows AS r MERGE (s:Symbol {id: r.id}) "
               "SET s.name = r.name, s.file = r.file, s.line = r.line, "
               "s.exported = r.exported, s.kindOf = r.kindOf"),
    "Test":   "UNWIND $rows AS r MERGE (t:Test {id: r.id}) SET t.name = r.name, t.file = r.file",
    # coalesce on every optional field: a facts file that omits one must not blank a
    # value another file already established.
    "Commit": ("UNWIND $rows AS r MERGE (c:Commit {id: r.id}) "
               "SET c.sha = coalesce(r.sha, c.sha), c.ts = coalesce(r.ts, c.ts), "
               "c.subject = coalesce(r.subject, c.subject), "
               "c.conventional = coalesce(r.conventional, c.conventional), "
               "c.isRevert = coalesce(r.isRevert, c.isRevert)"),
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
    kind_of = {n["id"]: n["kind"] for n in facts["nodes"]}
    bad = [e for e in facts["edges"] if e["from"] not in kind_of or e["to"] not in kind_of]
    if bad:
        sample = "; ".join(f'{e["type"]} {e["from"]} -> {e["to"]}' for e in bad[:3])
        raise SystemExit(f"refusing to load: {len(bad)} edge(s) with a missing endpoint. {sample}")

    unknown = {e["type"] for e in facts["edges"]} - set(EDGE_SPEC)
    if unknown:
        raise SystemExit(f"refusing to load: unknown edge type(s) {sorted(unknown)}")

    # The write is `MATCH (a:Label {id}) ... MERGE`, so an endpoint of the wrong label
    # matches nothing: the edge is dropped with no error, while the summary still counts
    # it as written. Catching it here is the only place it is visible.
    mismatched = []
    for e in facts["edges"]:
        want_from, want_to = EDGE_SPEC[e["type"]]
        if kind_of[e["from"]] != want_from or kind_of[e["to"]] != want_to:
            mismatched.append(f'{e["type"]}: {kind_of[e["from"]]}->{kind_of[e["to"]]} '
                              f'(expected {want_from}->{want_to}) for {e["from"]}')
    if mismatched:
        raise SystemExit(f"refusing to load: {len(mismatched)} edge(s) with wrong endpoint "
                         f"labels. " + "; ".join(mismatched[:3]))
    return len(kind_of)


def load(facts_path, store):
    with open(facts_path, encoding="utf-8") as fh:
        facts = json.load(fh)
    n_ids = validate(facts)

    conn = relate.connect(store)
    try:
        return _load(conn, facts, store, n_ids)
    finally:
        conn.close()


def _load(conn, facts, store, n_ids):
    for label in NODE_LABELS:
        # IF NOT EXISTS keeps the loader re-runnable: several fact files load into
        # one store, and a bare CREATE INDEX throws IndexAlreadyExists on the second.
        conn.execute(f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.id)")

    t0 = time.time()
    written = {}
    for kind, cypher in NODE_CYPHER.items():
        rows = [dict(n["props"], id=n["id"]) for n in facts["nodes"] if n["kind"] == kind]
        for r in rows:                      # absent optional fields must bind as NULL
            for opt in ("loc", "line", "exported", "kindOf", "name", "file", "sha",
                        "ts", "subject", "conventional", "isRevert"):
                r.setdefault(opt, None)
        if not rows:
            continue
        for b in batches(rows):
            conn.execute(cypher, {"rows": b})
        written[kind] = len(rows)
    t_nodes = time.time() - t0

    t0 = time.time()
    for etype, (lfrom, lto) in EDGE_SPEC.items():
        selected = [e for e in facts["edges"] if e["type"] == etype]
        if not selected:
            continue
        # Edge properties carry the confidence distinction between measured and
        # heuristic evidence. Dropping them would make the two indistinguishable in
        # the store, which is the one thing the schema forbids.
        has_props = any(e.get("props") for e in selected)
        # confidence travels separately from the rest of the property map. `SET e += map`
        # followed by a CASE on e.confidence does NOT guard anything: SET clauses execute
        # in order, so the CASE reads what += just wrote. Excluding it from the map is the
        # only way the guard can see the stored value.
        rows = []
        for e in selected:
            props = dict(e.get("props") or {})
            rows.append({"f": e["from"], "t": e["to"],
                         "conf": props.pop("confidence", None), "props": props})
        cypher = f"UNWIND $rows AS r MATCH (a:{lfrom} {{id: r.f}}), (b:{lto} {{id: r.t}}) " \
                 f"MERGE (a)-[e:{etype}]->(b)"
        if has_props:
            # An observation must never be overwritten by an inference: once an edge is
            # "measured", a later static/heuristic load leaves its confidence alone.
            # NOTE the scope: `SET e += r.props` still refreshes the edge's OTHER
            # properties (observedAt, basis, gapDays). That is latent today because each
            # edge type has a single producer, but the invariant is about confidence
            # specifically, not the whole property map.
            cypher += (" SET e += r.props"
                       " SET e.confidence = CASE WHEN e.confidence = 'measured'"
                       " THEN 'measured' ELSE coalesce(r.conf, e.confidence) END")
        created = 0
        for b in batches(rows):
            cur = conn.execute(cypher, {"rows": b})
            try:
                created += int(dict(cur.stats).get("relationships_created", 0))
            except (TypeError, ValueError):
                pass
        # Report what the engine did, not how many rows we handed it: those differ
        # whenever an edge already existed or an endpoint failed to match.
        written[etype] = {"rows": len(rows), "created": created}
    t_edges = time.time() - t0

    conn.commit()
    conn.flush()
    counts = conn.execute(
        "MATCH (n) RETURN count(n) AS nodes").single()["nodes"]
    rels = conn.execute(
        "MATCH ()-[r]->() RETURN count(r) AS rels").single()["rels"]

    # Return the numbers; printing is the CLI's job. A library caller -- folding the
    # outcomes journal back in, for instance -- needs the counts, not stdout.
    return {
        "source": facts.get("source", {}),
        "inputNodes": n_ids,
        "inputEdges": len(facts["edges"]),
        "written": written,
        "storeNodes": int(counts),
        "storeRels": int(rels),
        "nodeSeconds": round(t_nodes, 2),
        "edgeSeconds": round(t_edges, 2),
    }


def _report(store, r):
    src = r["source"]
    print(f"loaded {src.get('repo', '?')}@{src.get('commit', '?')} -> {store}")
    print(f"  input: {r['inputNodes']} unique node ids, {r['inputEdges']} edges")
    print(f"  written: {json.dumps(r['written'])}")
    print(f"  store now holds {r['storeNodes']:,} nodes / {r['storeRels']:,} relationships")
    print(f"  nodes {r['nodeSeconds']:.2f}s · edges {r['edgeSeconds']:.2f}s")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/load.py <facts.json> <store>")
    _report(sys.argv[2], load(sys.argv[1], sys.argv[2]))
