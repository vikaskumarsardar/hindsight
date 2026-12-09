# Devpost submission — hindsight

## Elevator pitch

A graph that remembers what your code did to you: blast radius, test reachability, and
mined break/fix history for coding agents, on an embedded Relate database.

## Inspiration

Coding agents are confident about change impact and have no way to actually know it. They
grep, they embed, they guess. Both techniques answer "what *looks like* this?" when the
question is "what *depends on* this?" — and that second question is a graph traversal, not
a similarity search.

## What it does

hindsight builds a graph of a TypeScript repository — symbols, calls, imports, tests,
commits — in Relate, and exposes three questions over MCP:

1. **What breaks if I change this?** Transitive callers with hop distance, production
   callers separated from the tests that will catch you.
2. **Which tests exercise this?** Named tests, reached through the call graph, without
   running anything.
3. **Has this broken before, and what fixed it?** Break/fix commit pairs mined from
   history.

On hono: 11,373 nodes, 25,403 relationships, built in ~15 seconds. The blast radius of
`splitPath` — eight lines that split a string on `/` — returns in 74-88ms across runs and reaches the
router, three middlewares and the framework core four hops away, through files that never
mention it.

## How we built it

Relate runs embedded, so the graph is just files on disk with no server. (A directory store, not a single `.rl` file: only the directory mode accepts read-only readers while an ingest writes.) Node and
`ts-morph` do the parsing, because TypeScript's checker resolves *symbols* rather than
matching names — two functions sharing a name become different nodes, and an unresolvable
call is dropped rather than guessed. Python owns the store and the MCP server.

The split is not a preference. Relate's prebuilt Node binary needs glibc 2.39; the PyPI
wheel is manylinux2014 (glibc 2.17) and runs much further back. That is a packaging-policy
difference, measured and documented rather than assumed.

## How the trust model is enforced, not just claimed

Rules a reader has to take on faith are worth little, so three of them are machine-checked
by `make gate` on every run:

- **No Relate API may be used unless a test in `phase0/` actually exercises it.** VERIFIED.md
  carries a machine-readable list; using anything outside it fails the build. Being
  documented by the vendor does not count as evidence that it works here.
- **No LLM client may be imported anywhere in the ingest path.** Graph edges come from the
  TypeScript checker, coverage output and git — never from a model.
- **Every evidence edge must carry a `confidence` property, checked in the store rather
  than in the source text.** An earlier version of this check only grepped for the word
  and passed while the loader silently discarded the property.

## The embedded-database engineering

Relate enforces a single-writer lease, so the MCP server opens the store read-only and an
ingest can run while an agent keeps querying. That works **only for a directory store**: a
single-file `.rl` returns `storage locked` to read-only readers too. We shipped `.rl`
first, and the gate could not catch it because the lease smoke test asserted nothing and
printed PASS unconditionally. Both are fixed, and a gate now pins the `.rl` behaviour so
it cannot regress back into the served configuration.

Re-ingest needed the same care. Symbol ids embed the declaration line and loading is
`MERGE`-only, so re-running over an edited repo left every moved symbol behind at its old
line, still answering queries. `make graph` now builds into a scratch store and swaps it
in atomically, which also keeps a connected reader alive on the old directory.

A 4-hop traversal over 11,373 nodes returns in 74-88ms over five runs, and the whole graph builds in
roughly 15 seconds.

## Scope and limits

- **TypeScript only.** Parsing is `ts-morph` over `.ts`/`.tsx`/`.mts`. A JavaScript
  codebase produces an empty graph, not a partial one.
- **Caller counts are a floor.** 28.1% of call sites resolve to an internal definition;
  the rest go to dependencies or cannot be resolved by the checker (dynamic dispatch,
  dependency injection, event emitters). Those are dropped rather than guessed, so the
  graph under-reports rather than inventing. Every run prints the breakdown.
- **The committed hono store has no `measured` causal edges.** `demo-store/` carries 624
  `FIXES` edges, all `heuristic` — mined from commit messages. `BROKE` / `FIXED_BY` are
  written only when `scripts/watch.py` watches a test go red then green, which means
  running the target repo's suite; hono's needs its dev dependencies, and a store that
  clones and queries with no build and no network is worth more. The real measured pair is
  in `hindsight-store/`, committed at 52K, produced by the watcher on this project's own
  tests. We would rather ship one observed edge and label the rest honestly.

- **`record_outcome` journals but does not yet fold back.** `scripts/watch.py` is what
  currently produces `measured` edges, by observing real test runs.

## Challenges we ran into

**Trust was the whole problem.** A graph is worth as much as its worst edge, and wrong
edges look exactly like right ones. Two independent reviews — run by agents that never saw
the authoring rationale — found bugs that all produced confident, plausible, wrong answers:

- Calls inside `it()` callbacks were dropped, because the callback is anonymous and had no
  named enclosing symbol. "Which tests cover this?" was answering with *fixtures*.
  `compose.test.ts` calls `compose` 34 times and the graph held zero edges for it.
- Symbol identity was `(file, name)`, so two classes in one file each defining `read()`
  merged into one node and the survivor inherited the other's callers. On hono that
  silently merged 703 ids — one of them holding 179 declarations.
- A coverage importer read Istanbul statement *indices* as line numbers, stamping
  `measured` on code the report said never ran. We deleted it rather than patched it: code
  that can invent measured evidence is worse than no code.

The most instructive one: our headline demo was "`Context.text` affects the `Hono` class
four hops away." After fixing symbol identity, that chain vanished — it only ever existed
because a class property and a module-level constant with the same name had been merged.
The demo number was an artifact of the bug. We found a real five-hop chain instead, and
hand-verified it against the source.

## Accomplishments that we're proud of

- **It runs for a judge in three commands**, with no API key, no account and no network
  after the clone. The Relate store is committed, so there is nothing to build.
- **11,373 nodes and 25,403 relationships** built from hono in about 15 seconds, and a
  4-hop traversal answers in 74-88ms.
- **The trust rules are enforced by `make gate`, not promised in a README.** It fails the
  build if an evidence edge reaches the store without a confidence label, if a Relate API
  is used that no test exercises, or if an LLM client is imported into the ingest path —
  and it checks the store, not the source text.
- **We deleted the runtime-coverage importer rather than patch it** when it turned out to
  be stamping `measured` on code that never ran. Code that can invent evidence is worse
  than no code.
- **Two independent reviews found 35 defects and every one was fixed**, including a
  symbol-identity bug that had been silently merging 703 ids on hono — one of them holding
  179 declarations.

## What we learned

Separate what you observed from what you inferred, and never let one overwrite the other.
Mined break/fix pairs are `heuristic`; a test watched going red then green is `measured`.
They are different edge types, and the loader refuses to downgrade an observation into an
inference on reload.

That guard was itself wrong on the first attempt — `SET e += props` followed by a `CASE`
on the same property reads the value `+=` just wrote, because Cypher `SET` clauses execute
in order. It looked correct and did nothing. It now has a regression test that loads a
real store twice and asserts the result.

## What's next for hindsight

Per-test runtime coverage with real attribution; a WebAssembly build so the graph opens in
a browser tab with no install; folding the agent's own `record_outcome` journal back into
the graph as measured evidence.

## Setup instructions (for a judge)

Requires Python 3.9+ and, only if you want to rebuild the graph, Node 18+.
No API key, no account, no network after the clone.

**Fastest path — query the committed graph, nothing to build:**

```bash
git clone https://github.com/vikaskumarsardar/hindsight && cd hindsight
pip install --target ./pylib "relate-db>=1.2,<2"
make inspect SYM=splitPath FILE=src/utils/url.ts
```

That reads `demo-store/`, a Relate directory store of [hono](https://github.com/honojs/hono)
committed to the repo — 11,373 nodes, 25,403 relationships, 896K.

**See the whole thing, 87 seconds, no typing:**

```bash
make demo
```

**Rebuild from source, or point it at your own repository:**

```bash
make setup                  # npm + pip dependencies
make link REPO=/path/to/your/repo STORE=~/.hindsight/stores/yourrepo
```

`make link` builds the graph and writes that project's `.mcp.json`, so an MCP-capable
agent started in it gets the five tools immediately.

**Verify the claims rather than trusting them:**

```bash
make gate                   # fails the build if any evidence edge is unlabelled,
                            # if an undocumented Relate API is used, or if an LLM
                            # client is imported into the ingest path
```

## AI tools the project uses

**None, and no API keys are needed.** hindsight calls no LLM and no paid service, so there
is nothing for a judge to sign up for and no key to enter anywhere. Every graph edge comes
from the TypeScript checker, git history, or an observed test run. `make gate` fails the
build if an LLM client is imported anywhere in the ingest path — that check exists because
"no model guessed this edge" is the project's central claim, and a claim a reader has to
take on faith is worth little.

The demo store is committed to the repository, so `make demo` runs with no build, no
network, and no credentials.

## AI used to build it

**Claude Code (Claude Opus 5)** wrote most of the source in this repository, working from
`PLAN.md` phase by phase under direction. Two further review passes were run by agents
given the code but not the authoring rationale; they found 35 defects, and the three most
instructive are written up under *Challenges* above. The design decisions, the trust model,
and the choice to delete rather than patch the coverage importer are recorded in
`VERIFIED.md` and the commit history, which is deliberately legible.

## Built with

Relate (`relate-db`, pinned `>=1.2,<2`; verified on 1.2.0 and 1.3.0) · Python PEP 249 DB-API · Node 24 + ts-morph · MCP 2.x · Cypher 25
