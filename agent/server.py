"""hindsight MCP server — the agent surface.

Relate ships its own MCP server (`relate serve --mcp`), but that exposes Cypher. An agent
does not want Cypher; it wants answers to the three questions that need a graph. These
tools are those questions, and nothing else.

STORE LIFECYCLE. Relate enforces a single-writer lease (VERIFIED.md G8): a second
*writable* open is refused. This server opens read-only, which works while an ingester
holds the store -- but ONLY for a directory store. A single-file `.rl` returns
"storage locked" to a read-only reader as well, which would make every tool call fail
during `make graph`. Both modes were measured; see VERIFIED.md. Point HINDSIGHT_STORE at
a directory store.

That leaves write-back with nowhere to go, so `record_outcome` appends to a JSONL journal
instead of writing to the graph. It is the simplest thing that respects the lease and it
is crash-safe (append-only). NOTHING READS THE JOURNAL BACK YET -- folding it in is future
work; `scripts/watch.py` is what currently produces measured edges, by observing real test
runs. The alternative -- having the server own all writes -- would mean stopping the agent
to re-parse the repo, which is exactly backwards for a tool meant to run all day.

NOTE: this package is deliberately NOT called `mcp`; that would shadow the installed SDK.
"""
import json, os, sys, time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pylib"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from mcp.server.mcpserver import MCPServer
from store import queries

# expanduser because these come from .mcp.json, which is JSON, not shell: a "~/..." value
# is passed through literally and would otherwise be read as a directory named "~"
# relative to wherever the agent happened to start the server.
STORE = os.path.expanduser(os.environ.get("HINDSIGHT_STORE", "./hono-store"))
JOURNAL = os.path.expanduser(os.environ.get("HINDSIGHT_JOURNAL", "./outcomes.jsonl"))

server = MCPServer(
    name="hindsight",
    instructions=(
        "Graph of a TypeScript repo: symbols, calls, tests, commits, and mined break/fix "
        "pairs. Use blast_radius before changing a symbol, tests_covering to find which "
        "tests exercise it, and prior_breakages to see whether its file has a history of "
        "regressions. Edges marked confidence='heuristic' are mined from commit messages "
        "and are evidence, not proof."
    ),
)


def _conn():
    """One read-only connection per call. Relate is in-process, so opening is cheap, and
    a fresh handle means a crashed call cannot poison later ones."""
    return queries.open_store(STORE)


def _resolve(conn, symbol, file_hint=None, line=None):
    hits = queries.find_symbol(conn, symbol, file_hint, line)
    if not hits:
        return None, {"error": f"no symbol named {symbol!r}",
                      "hint": "names are case-sensitive; pass file_hint to disambiguate"}
    if len(hits) > 1:
        # A hint that still matches several symbols is not a choice. Answering about
        # hits[0] would be a confident wrong answer -- file_hint="src" used to return an
        # unrelated arrow function from a test file.
        return None, {
            # Overloads and repeated local names put several declarations in ONE file,
            # so no file_hint can separate them. `line` is the selector that always can.
            "error": f"{len(hits)} symbols named {symbol!r}"
                     + (f" match file_hint {file_hint!r}" if file_hint else "")
                     + "; pass `line` (from candidates below) or a narrower file_hint",
            "candidates": [{"file": h["file"], "line": int(h["line"]), "kind": h["kindOf"]}
                           for h in hits[:10]],
        }
    return hits[0], None


def blast_radius(symbol: str, file_hint: str = "", depth: int = 4, line: int = 0) -> dict:
    """What breaks if this symbol changes: every transitive caller, with hop distance.

    Hop distance is the risk signal -- a direct caller is a different proposition from one
    four hops away. Call this before editing a symbol you did not write.
    """
    conn = _conn()
    try:
        target, err = _resolve(conn, symbol, file_hint or None, line or None)
        if err:
            return err
        t0 = time.time()
        try:
            rows = queries.blast_radius(conn, target["id"], depth)
        except ValueError as e:
            return {"error": str(e)}
        prod, tests, helpers = queries.split_callers(rows)
        fmt = lambda rs: [{"name": r["name"], "file": r["file"],
                           "line": int(r["line"]), "hops": int(r["hops"])} for r in rs]
        return {
            "symbol": {"name": target["name"], "file": target["file"],
                       "line": int(target["line"])},
            # Production callers are what breaks; test callers are what will catch it.
            # Reported separately because a popular symbol has hundreds of the latter.
            "productionCallerCount": len(prod),
            "testCallerCount": len(tests),
            # neither production nor a test: `describe` blocks and fixture builders
            "testHelperCount": len(helpers),
            "maxHops": max((int(r["hops"]) for r in rows), default=0),
            "elapsedMs": round((time.time() - t0) * 1000, 1),
            "productionCallers": fmt(prod)[:200],
            "testCallers": fmt(tests)[:50],
        }
    finally:
        conn.close()


def tests_covering(symbol: str, file_hint: str = "", depth: int = 4, line: int = 0) -> dict:
    """Which tests reach this symbol, directly or through the call graph.

    Answers "what should I run?" without running anything.

    Every COVERS edge is `static`: the test's resolved call graph reaches the symbol. That
    is measured from the code, not guessed -- but it is a weaker claim than "a coverage
    run observed this line execute", and no runtime-coverage importer exists.
    """
    conn = _conn()
    try:
        target, err = _resolve(conn, symbol, file_hint or None, line or None)
        if err:
            return err
        try:
            rows = queries.tests_covering(conn, target["id"], depth)
        except ValueError as e:
            return {"error": str(e)}
        return {
            "symbol": {"name": target["name"], "file": target["file"]},
            "testCount": len(rows),
            "tests": [{"test": r["test"], "file": r["file"]} for r in rows[:200]],
        }
    finally:
        conn.close()


def prior_breakages(symbol: str, file_hint: str = "", limit: int = 10, line: int = 0) -> dict:
    """Has this code broken before, and what fixed it.

    Pairs a `fix:` commit with the commit that last touched the same file. These are
    HEURISTIC: git knows a commit said fix: and what preceded it, not that one caused the
    other. Treat a pair as a lead worth reading, never as proof.
    """
    conn = _conn()
    try:
        target, err = _resolve(conn, symbol, file_hint or None, line or None)
        if err:
            return err
        rows = queries.prior_breakages(conn, target["id"], limit)
        return {
            "symbol": {"name": target["name"], "file": target["file"]},
            "pairCount": len(rows),
            "confidence": "heuristic",
            "pairs": [{
                "fix": {"sha": r["fixSha"], "subject": r["fixSubject"]},
                "suspect": {"sha": r["suspectSha"], "subject": r["suspectSubject"]},
                "gapDays": float(r["gapDays"]) if r["gapDays"] is not None else None,
                "basis": r["basis"],
            } for r in rows],
        }
    finally:
        conn.close()


def record_outcome(symbol: str, outcome: str, detail: str = "", file_hint: str = "") -> dict:
    """Record what actually happened after a change -- "broke", "fixed" or "verified".

    Appended to a journal rather than written to the graph, because the graph is held
    read-only here (see the module docstring). The journal is not yet read back into the
    graph; it is a record for a human, and an agent's self-report would in any case be a
    claim rather than a measurement.
    """
    if outcome not in ("broke", "fixed", "verified"):
        return {"error": "outcome must be one of: broke, fixed, verified"}
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol, "fileHint": file_hint,
        "outcome": outcome, "detail": detail[:2000],
        # Deliberately NOT "confidence": an agent saying a change worked is a self-report,
        # not an observation. Only scripts/watch.py, which runs the suite, writes measured.
        "selfReported": True,
    }
    try:
        # The journal is configured by HINDSIGHT_JOURNAL and may point somewhere that
        # does not exist yet. Create the directory rather than throwing a raw
        # FileNotFoundError at the agent, and turn any other IO failure into a tool
        # error it can act on -- a traceback tells a model nothing useful.
        parent = os.path.dirname(os.path.abspath(JOURNAL))
        os.makedirs(parent, exist_ok=True)
        with open(JOURNAL, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError as e:
        return {"error": f"could not write the journal at {JOURNAL!r}: {e.strerror}",
                "hint": "set HINDSIGHT_JOURNAL to a writable path"}
    return {"recorded": entry, "journal": os.path.abspath(JOURNAL)}


def graph_summary() -> dict:
    """What is in the graph: node and edge counts by type. Useful for sanity-checking
    that the store is loaded before trusting an empty answer."""
    conn = _conn()
    try:
        return {"store": os.path.abspath(STORE),
                "counts": {k: int(v) for k, v in queries.summary(conn).items()}}
    finally:
        conn.close()


for fn in (blast_radius, tests_covering, prior_breakages, record_outcome, graph_summary):
    server.add_tool(fn)


if __name__ == "__main__":
    if not os.path.exists(STORE):
        print(f"hindsight: store {STORE!r} not found. Run `make graph` first.", file=sys.stderr)
        sys.exit(1)
    server.run(transport="stdio")
