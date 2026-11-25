# Demo script — 1:50

Shot on the real [hono](https://github.com/honojs/hono) repository. Every number is
reproducible with `make graph`.

---

**0:00–0:18 — the problem**

> "You're about to change a function. Your agent greps for its name, finds the obvious
> callers, and tells you it's safe. It isn't — because the thing that actually breaks is
> four calls away, and nothing in the file you're editing mentions it."

Screen: `src/context.ts`, cursor on `text` at line 700.

**0:18–0:35 — what it is**

> "hindsight builds a graph of your repo — symbols, calls, tests, commits — inside Relate,
> an embedded graph database. No server. One file. The agent queries it over MCP."

Screen: `make graph` scrolling, ending on the summary:
`9,898 nodes / 22,365 relationships`.

**0:35–1:00 — query 1: what breaks**

```
$ make query SYM=text FILE=src/context.ts
blast radius of text  (src/context.ts:700)
  8 production callers · 411 tests will exercise it · 69.8ms
  ...
  4 hops — Hono    src/hono-base.ts:115
```

> "Eight production callers. The deepest is `Hono` itself — the framework's main class —
> four hops out. Grep cannot find that. Neither can embedding similarity. Seventy
> milliseconds."

**1:00–1:15 — query 2: what will catch it**

> "411 tests reach this symbol, by name, without running anything."

Screen: a few real test titles scrolling past.

**1:15–1:40 — query 3: has this broken before**

```
fix 212c64f2  fix(context): revert PR #4707
  ^ suspect a340a25f  perf(context): use createResponseInstance
    3.8d apart · heuristic · conventional-fix
```

> "A performance change, reverted 3.8 days later. Mined from 1,500 commits. It's labelled
> heuristic — git knows a commit said `fix:`, not that one caused the other. When hindsight
> watches a test actually go red and then green, that edge is labelled `measured` instead.
> The graph never blurs the two."

**1:40–1:50 — the graph itself**

Screen: the store summary, `COVERS 4,848 · FIXES 624 · confidence labelled 5,472/5,472`.

> "Every edge comes from a deterministic tool. No language model ever guessed one."

---

## Recording notes

- Record at 1280×720; terminal font large enough to read on a phone.
- Pre-build the store. Do not record `make graph` running for 15 seconds — cut to its last
  three lines.
- The 4-hop `Hono` line is the moment of the video. Pause a beat on it.
- Do not narrate the architecture. Judges can read the README.
