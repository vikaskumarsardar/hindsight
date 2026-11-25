# hindsight

**A graph that remembers what your code did to you.**

hindsight builds a graph of a TypeScript repository — symbols, calls, tests, commits — in
[Relate](https://relatedb.ai), an embedded graph database, so a coding agent can answer
questions that retrieval cannot:

> *What breaks if I change this?*
> *Which tests actually exercise this symbol?*
> *Have we broken this before, and what fixed it?*

The last one is why it is called hindsight.

## Why a graph

Ask a vector store "what breaks if I change `Context.text`?" and it returns things that
*look like* `Context.text`. Ask hindsight, on the real [hono](https://github.com/honojs/hono)
codebase:

```
blast radius of text  (src/context.ts:700)
  8 production callers · 411 tests will exercise it · 69.8ms

  1 hop  — notFoundHandler, errorHandler    src/hono-base.ts:33,37
           blockError                       src/middleware/ip-restriction/index.ts:231
           methodNotAllowed                 src/middleware/method-not-allowed/index.ts:64
  2 hops — #handleError                     src/hono-base.ts:418
           ipRestriction                    src/middleware/ip-restriction/index.ts:238
  3 hops — #dispatch                        src/hono-base.ts:425
  4 hops — Hono                             src/hono-base.ts:115
```

`Hono` — the framework's main class — is affected, four hops away. Grep will not find it.
Embedding similarity will not find it. A traversal finds it in 70 milliseconds, because
the answer lives in how the code connects, not in how it reads.

Production callers and test callers are reported separately on purpose: the eight are what
you have to think about, the 411 are what will catch you if you get it wrong.

The whole graph of hono — 9,898 nodes, 22,365 relationships, 31k LOC of source and 1,500
commits of history — builds in about 15 seconds and loads into the store in under one.

## Trust: where every edge comes from

A graph is only worth as much as its worst edge. Nothing here is inferred by a language
model; every edge is produced by a deterministic tool, and anything less than certain is
labelled as such.

| Edge | Source | Confidence |
|---|---|---|
| `CALLS` | `ts-morph` symbol resolution — forward from each call site | measured |
| `DEFINED_IN`, `IMPORTS` | TypeScript AST | measured |
| `TOUCHED` | `git log --name-only` | measured |
| `COVERS` | Istanbul/v8 coverage report | `confidence: "measured"` |
| `COVERS` | test file's resolved call graph, when no coverage run is available | `confidence: "static"` |

Two rules follow from this, and they are enforced, not aspirational:

- **An unresolvable call is dropped, not guessed.** A missing edge is recoverable; a wrong
  one silently corrupts every answer built on top of it.
- **`TOUCHED` lands on a File, never a Symbol.** Git knows which files a commit changed.
  Symbol line numbers come from HEAD and have drifted for any older commit, so a
  Commit→Symbol edge would be a guess dressed as a measurement.

A `scripts/gate_checks.py` run fails the build if an edge is written without a confidence
property, if any Relate API call is used that is not documented in `VERIFIED.md`, or if an
LLM client is ever imported into the ingest path.

## Quickstart

Requires Node 18+ and Python 3.9+.

```bash
npm install
pip install --target ./pylib relate-db

# 1. parse a TypeScript repo into facts
node parser/parse.mjs /path/to/repo out-facts.json

# 2. mine its git history
python3 -I ingest/history.py /path/to/repo out-history.json 1500

# 3. derive test coverage edges
python3 -I ingest/coverage.py out-facts.json out-coverage.json

# 4. load everything into one Relate store
for f in out-facts.json out-history.json out-coverage.json; do
  python3 -I ingest/load.py "$f" ./repo.rl
done

# 5. ask it something
python3 -I store/queries.py ./repo.rl                      # store summary
python3 -I store/queries.py ./repo.rl text src/context.ts  # blast radius
```

The store is a single `.rl` file. No server, nothing to deploy — Relate runs in-process.

## Use it from a coding agent

hindsight ships an MCP server. `.mcp.json` wires it into Claude Code; point
`HINDSIGHT_STORE` at your `.rl` file.

| Tool | Answers |
|---|---|
| `blast_radius(symbol, file_hint?, depth?)` | what breaks if I change this |
| `tests_covering(symbol, file_hint?)` | which tests exercise it |
| `prior_breakages(symbol, file_hint?)` | has this broken before, and what fixed it |
| `record_outcome(symbol, outcome, detail?)` | log what actually happened |
| `graph_summary()` | what is in the store |

Relate ships its own MCP server too, but it exposes Cypher. An agent does not want Cypher;
it wants the three questions that need a graph.

**On the single-writer lease.** Relate refuses a second *writable* open, so the server
holds the store read-only — which means you can re-ingest while the agent keeps running.
`record_outcome` therefore appends to a JSONL journal rather than writing to the graph;
it is crash-safe and folds in on the next ingest as `measured` evidence. Having the server
own all writes would mean stopping your agent to re-parse the repo, which is backwards for
a tool meant to run all day.

## Platform note

Relate's prebuilt **Node** native library requires glibc 2.39 (Ubuntu 24.04 era). The
**Python** wheel is manylinux2014 (glibc 2.17) and works much further back. That is why
Python owns the store and Node owns the parsing: it is a packaging-policy difference, not
a language preference. On a current machine either works. `VERIFIED.md` has the measured
matrix.

## Project layout

```
parser/      Node + ts-morph — symbol and call extraction
  parse.mjs      the parser
ingest/      Python — git history, coverage, and the Relate loader
store/       the queries
docs/        facts-schema.md — the parser/ingester contract
phase0/      runnable evidence for every claim in VERIFIED.md
VERIFIED.md  every Relate fact, with a citation
PLAN.md      the build plan
```

## License

Apache-2.0
