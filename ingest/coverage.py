"""Derive Test nodes and COVERS edges from the parsed call graph.

COVERS here means: *this test's body calls that symbol*, resolved by ts-morph, at
`confidence: "static"`. That is a real, measured property of the code -- it is not a
guess -- but it is a weaker claim than "a coverage run observed this line execute", and
the label says so.

WHY THERE IS NO MEASURED MODE. An earlier version read Istanbul `coverage-final.json`
and stamped edges `confidence: "measured"`. Review found it had never produced a single
edge (it compared absolute report paths against repo-relative keys and silently matched
nothing), and that when it did match it read Istanbul statement *indices* as line numbers
-- fabricating "measured" evidence for code the report said never ran. Code that can
invent measured evidence is worse than no code, so it is gone rather than patched behind
a flag. If runtime coverage is wanted later, it needs per-test attribution
(`--coverage.reporter=json` per test file), not an aggregate report.
"""
import json, os, sys

_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, _ROOT)
from schema import TEST_CALLBACK_PREFIXES, is_test_path, write_facts

def is_test_symbol(props):
    """A named test callback, as opposed to a helper that merely lives in a test file."""
    return (is_test_path(props.get("file", ""))
            and props.get("name", "").startswith(TEST_CALLBACK_PREFIXES))


def static_covers(facts):
    """COVERS edges from each test to the production symbols its body reaches.

    Granularity is per test, not per file: `test:<file>#<title>`, matching
    docs/facts-schema.md. File-level answers were a visibly weaker demo and contradicted
    the contract.
    """
    sym = {n["id"]: n["props"] for n in facts["nodes"] if n["kind"] == "Symbol"}

    test_nodes, edges, seen_tests, seen_edges = [], [], set(), set()
    for e in facts["edges"]:
        if e["type"] != "CALLS":
            continue
        src, dst = sym.get(e["from"]), sym.get(e["to"])
        if not src or not dst:
            continue
        if not is_test_symbol(src) or is_test_path(dst.get("file", "")):
            continue                      # only named test -> production edges count

        title = src["name"].split(" ", 1)[1] if " " in src["name"] else src["name"]
        # Carry the declaration line, as Symbol ids do: two tests in one file may share a
        # title, and merging their COVERS sets would misattribute coverage.
        line = src.get("line")
        tid = f"test:{src['file']}#{title}" + (f"@{line}" if line is not None else "")
        if tid not in seen_tests:
            seen_tests.add(tid)
            test_nodes.append({"kind": "Test", "id": tid,
                               "props": {"name": title, "file": src["file"]}})
        key = (tid, e["to"])
        if key in seen_edges:
            continue
        seen_edges.add(key)
        edges.append({"type": "COVERS", "from": tid, "to": e["to"],
                      "props": {"confidence": "static"}})
    return test_nodes, edges


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/coverage.py <facts.json> <out.json>")
    with open(sys.argv[1], encoding="utf-8") as fh:
        facts = json.load(fh)
    test_nodes, edges = static_covers(facts)

    # Edge endpoints must exist in the same facts file -- load.py refuses danglers.
    referenced = {e["to"] for e in edges}
    carried = [n for n in facts["nodes"] if n["id"] in referenced]

    write_facts(sys.argv[2], facts["source"], test_nodes + carried, edges,
                "ingest/coverage.py@0.2.0:static")
    print(f"static coverage: {len(test_nodes)} tests, {len(edges)} COVERS edges -> {sys.argv[2]}")
