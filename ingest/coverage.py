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


MAX_HELPER_HOPS = 4


def static_covers(facts):
    """COVERS edges from each test to the production symbols it reaches.

    Granularity is per test, not per file: `test:<file>#<title>@<line>`, matching
    docs/facts-schema.md.

    A test reaches production either directly or **through helpers that live in test
    files** -- `makeFixture()`, `setupApp()`, builders. Those hops are not themselves
    tests, and discarding the edge at the first test-to-test step meant a test written
    the normal way contributed no coverage at all. So the walk passes *through*
    test-file symbols and records the production symbols on the far side.
    """
    sym = {n["id"]: n["props"] for n in facts["nodes"] if n["kind"] == "Symbol"}

    calls = {}
    for e in facts["edges"]:
        if e["type"] == "CALLS":
            calls.setdefault(e["from"], []).append(e["to"])

    def production_reached(start_id):
        """Production symbols reachable from `start_id` via test-file helpers only."""
        out, seen, frontier = set(), {start_id}, [(start_id, 0)]
        while frontier:
            node, hops = frontier.pop()
            for nxt in calls.get(node, ()):
                props = sym.get(nxt)
                if not props:
                    continue
                if not is_test_path(props.get("file", "")):
                    out.add(nxt)                      # production: record, stop here
                elif hops < MAX_HELPER_HOPS and nxt not in seen:
                    seen.add(nxt)
                    frontier.append((nxt, hops + 1))  # helper: keep walking through it
        return out

    test_nodes, edges, seen_tests = [], [], set()
    for sid, props in sym.items():
        if not is_test_symbol(props):
            continue
        reached = production_reached(sid)
        if not reached:
            continue
        title = props["name"].split(" ", 1)[1] if " " in props["name"] else props["name"]
        line = props.get("line")
        tid = f"test:{props['file']}#{title}" + (f"@{line}" if line is not None else "")
        if tid not in seen_tests:
            seen_tests.add(tid)
            test_nodes.append({"kind": "Test", "id": tid,
                               "props": {"name": title, "file": props["file"]}})
        for target in sorted(reached):
            edges.append({"type": "COVERS", "from": tid, "to": target,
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
