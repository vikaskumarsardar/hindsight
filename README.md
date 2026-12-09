# hindsight

**A graph that remembers what your code did to you.**

> Built for the [Relate by Neo4j Hackathon 2026](https://relate.devpost.com/) —
> theme: *Context, Connected*.
> **Judges:** a pre-built graph is committed, so you can query it in one command without
> building anything — see [Inspect the graph](#inspect-the-graph-without-building-anything).
> [DEMO.md](DEMO.md) lists every claim with the command that reproduces it, and
> [VERIFIED.md](VERIFIED.md) carries a citation for every statement made about Relate.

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
$ make query SYM=splitPath FILE=src/utils/url.ts

blast radius of splitPath  (src/utils/url.ts:8)
  13 production callers · 120 tests will exercise it · 43 test helpers · 74.3ms

  1 hop — 2 production callers
      src/router/trie-router/node.ts:86  search
      src/utils/url.ts:16  splitRoutingPath
  2 hops — 4 production callers
      src/helper/route/index.ts:107  basePath
      src/router/trie-router/node.ts:28  insert
      src/router/trie-router/router.ts:15  match
      src/utils/mount.ts:14  getPathPrefixLength
  3 hops — 4 production callers
      src/middleware/combine/index.ts:157  except
      src/middleware/method-not-allowed/index.ts:59  methodNotAllowed
      src/router/trie-router/router.ts:9  add
      src/utils/mount.ts:53  createMountedRequest
  4 hops — 3 production callers
      src/hono-base.ts:386  defaultReplaceRequest
      src/middleware/combine/index.ts:162  conditions
      src/middleware/mount/index.ts:22  defaultReplaceRequest

  tests reaching it: 120
```

A string-splitting utility, and changing it reaches the router, three middlewares and
`hono-base` — four calls away, through files that never mention `splitPath`. Grep will not
find that. Embedding similarity will not find it. A traversal finds it in 61 milliseconds,
because the answer lives in how the code connects, not in how it reads.

Three buckets, not two, and the distinction is load-bearing: the **13 production callers**
are what you have to think about, the **120 tests** are what will catch you if you get it
wrong, and the **43 test helpers** — `describe` blocks and fixture builders — are neither.
Counting helpers as tests inflated the figure by a third.

The whole graph of hono — 11,373 nodes, 25,403 relationships, 31k LOC of source and 1,500
commits of history — builds in about 15 seconds and loads in under one.

**TypeScript only.** Parsing is `ts-morph` over `.ts`, `.tsx` and `.mts`. Pointed at a
JavaScript codebase it produces an empty graph rather than a partial one.

**Read the caller count as a lower bound.** The parser resolves 28.1% of call sites to an
internal definition; 15.2% go to dependencies, and 51.2% the TypeScript checker cannot
resolve (dynamic dispatch, built-ins, type-only positions). Those are dropped rather than
guessed, so the graph under-reports rather than inventing. `node parser/parse.mjs` prints
the breakdown on every run.

## How it uses Relate

**Mode: directory store.** Not in-memory, and not a single-file `.rl`.

| | |
|---|---|
| Persistent store in this repo | **`demo-store/`** — hono, 11,373 nodes / 25,403 relationships, 896K |
| Second store, also committed | **`hindsight-store/`** — this repo's own measured break/fix pair, 52K |
| Binding | `relate-db` on PyPI, the PEP 249 DB-API — `relate.connect(path, read_only=…)` |
| Dialect | Cypher 25, including variable-length traversal `-[:CALLS*1..4]-` |

**Why a directory and not a single file.** Relate enforces a single-writer lease. The MCP
server has to keep answering an agent's questions *while* an ingest rewrites the graph,
so it opens the store read-only. A directory store accepts concurrent read-only readers;
a single-file `.rl` returns `storage locked` to them as well. We shipped `.rl` first and
every MCP call failed during an ingest. Measured both ways, written up in
[VERIFIED.md](VERIFIED.md), and a gate now pins the behaviour so it cannot regress.

**Why embedded at all.** The graph is files on disk — no server to deploy, no port, no
credentials. That is what lets the store be committed to the repository, so a judge can
clone and query it with no build and no network, and what lets a developer keep one graph
per project under `~/.hindsight/stores/` without running anything.

Relate also ships its own MCP server, which exposes Cypher. An agent does not want Cypher;
it wants the three questions that need a graph. hindsight is that layer.

## Trust: where every edge comes from

A graph is only worth as much as its worst edge. Nothing here is inferred by a language
model; every edge is produced by a deterministic tool, and anything less than certain is
labelled as such.

| Edge | Source | Confidence |
|---|---|---|
| `CALLS` | `ts-morph` symbol resolution — forward from each call site | measured |
| `DEFINED_IN`, `IMPORTS` | TypeScript AST | measured |
| `TOUCHED` | `git log --name-only` | measured |
| `COVERS` | the test's own resolved call graph | `confidence: "static"` |
| `BROKE` / `FIXED_BY` | a test observed going red, then green, by `scripts/watch.py` | `confidence: "measured"` |
| `FIXES` | `fix:` commits paired with the commit that last touched the same file | `confidence: "heuristic"` |

Two rules follow from this, and they are enforced, not aspirational:

- **An unresolvable call is dropped, not guessed.** A missing edge is recoverable; a wrong
  one silently corrupts every answer built on top of it.
- **`TOUCHED` lands on a File, never a Symbol.** Git knows which files a commit changed.
  Symbol line numbers come from HEAD and have drifted for any older commit, so a
  Commit→Symbol edge would be a guess dressed as a measurement.
- **A symbol's identity includes its start line.** Two classes in one file can each define
  `read()`; keying on `(file, name)` merged them and the survivor inherited the other's
  callers. On hono that silently merged 703 ids, one of them holding 179 declarations.
- **There is no runtime-coverage importer.** An earlier one read Istanbul statement
  *indices* as line numbers and stamped `measured` on code that never ran. It was deleted
  rather than patched. Every `COVERS` edge here is `static`, and says so.

`make gate` fails the build if an evidence edge reaches the store without a confidence
property, if any Relate API call is used that is not documented in `VERIFIED.md`, or if an
LLM client is ever imported into the ingest path. It checks the store, not just the source
text.

## See it run

```bash
make demo        # plays the whole thing, ~87 seconds, no typing
make record      # the same, screen-captured to ~/Videos/hindsight-demo.mp4 (X11 only)
make render-demo # renders the same output to video on any display server
```

## Inspect the graph without building anything

A pre-built store of [hono](https://github.com/honojs/hono) is committed as
`demo-store/` — 11,373 nodes and 25,403 relationships, 896K. Clone the repo and query it:

```bash
pip install --target ./pylib "relate-db>=1.2,<2"
make inspect SYM=splitPath FILE=src/utils/url.ts
```

Or go straight at it with Relate and your own Cypher, with none of this project's code
in the way:

```bash
PYTHONPATH=./pylib python3 - <<'EOF'
import relate
c = relate.connect("./demo-store", read_only=True)
print(c.execute("MATCH (n) RETURN count(n) AS nodes").fetchall())
print(c.execute("""MATCH (:Symbol {name:'splitPath'})<-[:CALLS*1..4]-(s:Symbol)
                   RETURN DISTINCT s.file, s.name LIMIT 20""").fetchall())
c.close()
EOF
```

Relate also ships a `relate` command-line client, but the PyPI wheel installed above is
the embedded library only — it provides no `relate` binary, so the snippets here use the
DB-API that `pip install relate-db` does give you.

Everything in the README is checkable that way. `make graph` rebuilds the same graph from
source into `hono-store/`; `demo-store/` is a frozen snapshot so a rebuild never churns
the repo.

### What is in each committed store

| Store | Built from | Measured causal edges (`BROKE` / `FIXED_BY`) |
|---|---|---|
| `demo-store/` | hono — 627 files, 6,659 symbols, 1,500 commits | **none** |
| `hindsight-store/` | this repository | **one pair**, observed by `scripts/watch.py` |

`demo-store` carries 624 `FIXES` edges and every one is `confidence: "heuristic"` — git
knows a commit message said `fix:`, not that one change caused the other. It carries
**zero** `BROKE` / `FIXED_BY` edges, because those are written only when
`scripts/watch.py` watches a test go red and then green, and that means running the target
repository's suite. hono's suite needs its dev dependencies installed, which would defeat
the point of a store you can clone and query with no build and no network.

So the measured pair lives in `hindsight-store/` instead, produced by running this
project's own tests under the watcher. It is committed too, at 52K:

```bash
PYTHONPATH=./pylib python3 - <<'EOF'
import relate
c = relate.connect("./hindsight-store", read_only=True)
for row in c.execute("""MATCH (t:Test)-[r:BROKE|FIXED_BY]-(k:Commit)
                        RETURN type(r) AS edge, r.confidence AS confidence,
                               k.id AS state, t.name AS test""").fetchall():
    print(row)
c.close()
EOF
```

```
{'edge': 'BROKE',     'confidence': 'measured', 'state': 'worktree:8aaaab4+1373cc18', ...}
{'edge': 'FIXED_BY',  'confidence': 'measured', 'state': 'worktree:8aaaab4+a5ac9b91', ...}
```

Note `state`, not a commit sha. Both of those working trees sit on the same HEAD, and an
earlier version keyed on the sha alone — which recorded *one commit* as having both broken
and fixed the same test, stamped `measured`. A break and its fix now get distinguishable
identities, so the graph cannot contradict itself.

One real measured edge pair, said plainly, beats a thousand fabricated ones. The runtime
coverage importer that invented `measured` evidence was deleted for the same reason.

## Quickstart

Requires Node 18+ and Python 3.9+.

```bash
make setup                 # npm + pip dependencies
make target                # clone hono into .targets/ (the demo repo)
make graph                 # parse, mine history, derive coverage, mine break/fix, load

make query SYM=splitPath FILE=src/utils/url.ts
make test                  # unit tests
make gate                  # the quality gate
```

Against your own repository:

```bash
make graph REPO=/path/to/your/repo STORE=./myrepo-store
make query SYM=yourSymbol STORE=./myrepo-store
```

No server, nothing to deploy — Relate runs in-process. **The store is a directory, not a
single `.rl` file**, and that is deliberate: Relate allows concurrent read-only readers
against a directory store but returns `storage locked` for a single file, so a `.rl` store
would make every MCP call fail while an ingest is running.

## Use it from a coding agent

hindsight ships an MCP server. `.mcp.json` wires it into Claude Code; point
`HINDSIGHT_STORE` at your store **directory** (not a `.rl` file — see the lease note below).

| Tool | Answers |
|---|---|
| `blast_radius(symbol, file_hint?, depth?)` | what breaks if I change this |
| `tests_covering(symbol, file_hint?, depth?)` | which named tests reach it (all `static`) |
| `prior_breakages(symbol, file_hint?)` | has this broken before, and what fixed it |
| `record_outcome(symbol, outcome, detail?)` | log what actually happened |
| `graph_summary()` | what is in the store |

`depth` defaults to 4 hops and is a real boundary, not a formality: `splitPath` reaches
120 tests at depth 4 and 136 at depth 5, the extra 16 being `src/middleware/mount`.
Both tools use the same window, so their answers agree — widen it when you want the
long tail.

Relate ships its own MCP server too, but it exposes Cypher. An agent does not want Cypher;
it wants the three questions that need a graph.

### Point it at your own project

hindsight lives in one checkout and serves any number of repositories, one store each.
From the hindsight directory:

```bash
make link REPO=~/code/my-project STORE=~/.hindsight/stores/my-project
```

That builds the graph at `STORE` and writes `~/code/my-project/.mcp.json` pointing at it,
with every path already absolute. Restart your agent in the project and the five tools
answer about your code.

**When your code changes,** re-run the same line. The config does not change, and the
rebuild swaps atomically, so an agent that is already connected keeps answering until it
reconnects. For automatic refresh, add it to a post-commit hook:

```bash
echo 'make -C /abs/path/to/hindsight link REPO=~/code/my-project STORE=~/.hindsight/stores/my-project >/dev/null 2>&1 &' \
  >> ~/code/my-project/.git/hooks/post-commit
chmod +x ~/code/my-project/.git/hooks/post-commit
```

The two paths are the only choices: `REPO` is the project you are coding in, `STORE` is
where its graph lives. One store per repository — pointing two projects at one store
merges their graphs and makes blast radius span both.

If you would rather write the config yourself, `make mcp-config STORE=... PROJECT=...`
prints it to stdout instead of installing it, and `make graph` builds the store alone.

**What to add to your project's `.gitignore`.** Only two files ever appear in your
project; the intermediate fact files are written into the hindsight checkout, which
ignores them already.

```gitignore
# hindsight
.hindsight-outcomes.jsonl   # per-developer journal, not shared state
.mcp.json                   # contains absolute paths; see below
*-store/                    # only if you keep the graph inside the project
```

`.mcp.json` is a judgement call. The paths in it are absolute, so a committed copy breaks
for every other developer and for CI. Ignore it, and commit a `mcp.json.example` with
placeholder paths if your team wants the config shared.

Keeping the store outside the project — `STORE=~/.hindsight/stores/your-project` — avoids
the third line entirely and keeps a regenerable, several-hundred-kilobyte directory out of
your working tree. The parent directories are created for you, and `~` works on the
`make` command line because your shell expands it before `make` runs.

`~` also works inside `.mcp.json`, because the server expands it — but nothing else in
that file does, so keep the path to `agent/server.py` fully absolute.

`REPO` and `STORE` can live anywhere: inside or outside your home directory, on different
filesystems from each other, and in paths containing spaces. They do not need to be near
the hindsight checkout or near each other.

**Prefer absolute paths, or `~`.** A relative `STORE` works but means two different
directories depending on who reads it: `make graph STORE=./x` resolves `./x` against the
*hindsight checkout*, because that is where `make` runs, while the MCP server resolves it
against wherever your agent starts it — usually your project root. The mismatch surfaces
as a confusing "no such database".

Rather than reason about it, let hindsight write the config:

```bash
make mcp-config STORE=~/.hindsight/stores/your-project PROJECT=~/code/your-project
```

That prints a complete `.mcp.json` with every path already absolute, and tells you on
stderr how to build the store if it does not exist yet.

**On the single-writer lease.** Relate refuses a second *writable* open, so the server
holds the store read-only — which means you can re-ingest while the agent keeps running.
This works only for a directory store; see above.

`record_outcome` therefore appends to a JSONL journal rather than writing to the graph.
`HINDSIGHT_JOURNAL` sets its path; the file and its directory are created on the first
call, and one line is appended per call:

```json
{"ts":"2026-11-30T14:12:00Z","symbol":"connect","fileHint":"","outcome":"broke",
 "detail":"changed the url format, listUsers started failing","selfReported":true}
```

`outcome` is one of `broke`, `fixed` or `verified`. Note `selfReported` rather than a
confidence label: an agent saying a change worked is a claim, not an observation. Only
`scripts/watch.py`, which actually runs the suite, writes `measured` edges.

**Nothing reads the journal back yet.** It is an append-only record for a human to read;
folding it into the graph is future work. If you never call `record_outcome`, the file is
never created and you can ignore `HINDSIGHT_JOURNAL` entirely.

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
