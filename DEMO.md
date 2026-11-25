# Demo script — 1:50

Shot on the real [hono](https://github.com/honojs/hono) repository. Every number below is
reproducible from a clean checkout with `make setup && make target && make graph`.

---

**0:00–0:18 — the problem**

> "You're about to change a function. Your agent greps for its name, finds the obvious
> callers, and says it looks safe. It isn't — because the thing that actually breaks is
> four calls away, in a file that never mentions the function you touched."

Screen: `src/utils/url.ts`, cursor on `splitPath` at line 8 — eight lines that split a
string on `/`.

**0:18–0:35 — what it is**

> "hindsight builds a graph of your repo — symbols, calls, tests, commits — inside Relate,
> an embedded graph database. No server. It runs in your process, and your agent queries
> it over MCP."

Screen: tail of `make graph`, ending on `11,373 nodes / 25,403 relationships`.

**0:35–1:05 — query 1: what breaks**

```
$ make query SYM=splitPath FILE=src/utils/url.ts

blast radius of splitPath  (src/utils/url.ts:8)
  13 production callers · 140 tests will exercise it · 60.7ms
  ...
  4 hops — defaultReplaceRequest   src/hono-base.ts:386
           conditions              src/middleware/combine/index.ts:163
```

> "Thirteen production callers. A string utility reaches the router, three middlewares,
> and the framework core — four hops out. Sixty milliseconds. And separately: 140 tests
> will exercise this change, which is what you actually want to run."

**1:05–1:20 — query 2: which tests**

> "Eighty-three named tests reach it. By name, through the call graph, without running
> anything."

Screen: real test titles scrolling.

**1:20–1:42 — query 3: has this broken before**

```
fix 212c64f2  fix(context): revert PR #4707
  ^ suspect a340a25f  perf(context): use createResponseInstance
    3.8d apart · heuristic · conventional-fix
```

> "A performance change, reverted 3.8 days later. Mined from 1,500 commits. It's labelled
> *heuristic* — git knows a commit said `fix:`, not that one caused the other. When
> hindsight watches a test actually go red and then green, that edge is labelled
> *measured*. The graph never blurs the two."

**1:42–1:50 — trust, enforced**

Screen: `make gate` scrolling its checks, ending on `PASS`.

> "Every edge comes from the TypeScript checker, coverage or git — never from a model.
> That is not a promise, it is a build check: the gate fails if an LLM is imported into
> the ingest path, if an evidence edge reaches the store without a confidence label, or if
> any Relate API is used that no test actually exercises. Unresolvable calls are dropped,
> so these numbers are a floor, not a guess."

---

## Recording notes

- 1280×720; terminal font large enough to read on a phone.
- Pre-build the store. Cut to the last three lines of `make graph`, don't film 15 seconds
  of scrolling.
- The 4-hops beat is the moment of the video. Pause on it.
- Don't narrate architecture. Judges can read the README.
