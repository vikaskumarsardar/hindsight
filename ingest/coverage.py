"""Produce Test nodes and COVERS edges.

Two modes, and the difference between them is recorded on every edge rather than
smoothed over:

  measured  an Istanbul/v8 coverage JSON says the test actually executed the code
  static    the test file's symbols call the symbol, per the parser's resolved call graph

Static edges are real evidence -- they come from the same symbol resolution as CALLS, not
from guesswork -- but "is reachable from this test" is a weaker claim than "this test ran
this line". Conflating them would overstate what the graph knows, so `confidence`
distinguishes them and the README says which you are looking at.
"""
import json, os, sys

TEST_RE = (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.mts")


def is_test_file(path):
    return any(path.endswith(ext) for ext in TEST_RE)


def static_covers(facts):
    """Derive COVERS from the parsed call graph: a test file's symbols call source symbols."""
    nodes_by_id = {n["id"]: n for n in facts["nodes"]}
    sym_file = {n["id"]: n["props"]["file"]
                for n in facts["nodes"] if n["kind"] == "Symbol"}

    test_nodes, edges, seen = [], [], set()
    for e in facts["edges"]:
        if e["type"] != "CALLS":
            continue
        src_file = sym_file.get(e["from"])
        dst_file = sym_file.get(e["to"])
        if not src_file or not dst_file:
            continue
        if not is_test_file(src_file) or is_test_file(dst_file):
            continue                      # only test -> production edges count

        tid = f"test:{src_file}"
        if tid not in seen:
            seen.add(tid)
            test_nodes.append({
                "kind": "Test", "id": tid,
                "props": {"name": os.path.basename(src_file), "file": src_file},
            })
        edges.append({"type": "COVERS", "from": tid, "to": e["to"],
                      "props": {"confidence": "static"}})

    # Dedupe: many call sites in one file reach the same symbol.
    uniq, out = set(), []
    for e in edges:
        k = (e["from"], e["to"])
        if k in uniq:
            continue
        uniq.add(k)
        out.append(e)
    return test_nodes, out


def measured_covers(cov_json, facts):
    """Map an Istanbul coverage report onto symbols by line containment."""
    syms = [n for n in facts["nodes"] if n["kind"] == "Symbol"]
    by_file = {}
    for s in syms:
        by_file.setdefault(s["props"]["file"], []).append(s)

    test_nodes, edges, seen = [], [], set()
    for abs_path, entry in cov_json.items():
        rel = entry.get("path", abs_path)
        rel = rel.split("/")[-1] if rel.startswith("/") and rel not in by_file else rel
        candidates = by_file.get(rel)
        if not candidates:
            continue
        covered_lines = {int(ln) for ln, hits in entry.get("s", {}).items() if hits}
        stmt_map = entry.get("statementMap", {})
        hit_lines = {stmt_map[k]["start"]["line"]
                     for k, hits in entry.get("s", {}).items()
                     if hits and k in stmt_map}
        covered_lines |= hit_lines
        for s in candidates:
            if s["props"]["line"] in covered_lines:
                tid = f"test:{rel}"
                if tid not in seen:
                    seen.add(tid)
                    test_nodes.append({"kind": "Test", "id": tid,
                                       "props": {"name": os.path.basename(rel), "file": rel}})
                edges.append({"type": "COVERS", "from": tid, "to": s["id"],
                              "props": {"confidence": "measured"}})
    return test_nodes, edges


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/coverage.py <facts.json> <out.json> [coverage-final.json]")
    facts = json.load(open(sys.argv[1], encoding="utf-8"))
    out = sys.argv[2]

    if len(sys.argv) > 3 and os.path.isfile(sys.argv[3]):
        cov = json.load(open(sys.argv[3], encoding="utf-8"))
        test_nodes, edges = measured_covers(cov, facts)
        mode = "measured"
    else:
        test_nodes, edges = static_covers(facts)
        mode = "static"

    # Edge endpoints must exist in the same facts file, so carry the symbols through.
    referenced = {e["to"] for e in edges}
    carried = [n for n in facts["nodes"] if n["id"] in referenced]

    json.dump({
        "version": 1,
        "source": dict(facts["source"], generator=f"ingest/coverage.py@0.1.0:{mode}"),
        "nodes": test_nodes + carried,
        "edges": edges,
    }, open(out, "w", encoding="utf-8"), indent=1)
    print(f"{mode} coverage: {len(test_nodes)} test files, {len(edges)} COVERS edges -> {out}")
