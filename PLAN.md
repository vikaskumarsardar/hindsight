# hindsight — Relate by Neo4j Hackathon

**What it is:** a causal-memory and blast-radius graph for coding agents, built on Relate.
**Theme:** Context, Connected
**Window:** Nov 25 → Dec 11, 2026 (6PM PT) · **Target submit: Thu Dec 10**

---

## Stack — decided, verified, locked

| Layer | Tech | Why |
|---|---|---|
| Parser | **Node + `ts-morph`** | Real symbol resolution — `CALLS` edges are measured, not guessed |
| Boundary | **JSON facts file** | Clean seam; either side replaceable |
| Store + queries | **Python + `relate-db` 1.2.0** | Only path to latest Relate on this machine (see §Platform) |
| Agent surface | **Python MCP server**, `read_only=True` | G8b proves concurrent readers work |
| Stretch demo | **`@relate/relate-wasm`** in-browser | No native dep; unaffected by the glibc issue |

Node runs fine here — only Relate's *native library* won't load. `ts-morph` is unaffected.

### Platform note

`@relate/relate@1.2.0` needs glibc **2.39**; this machine (Ubuntu 22.04) has **2.35**.
`relate-db` on PyPI is manylinux2014 (**glibc 2.17**) and works. This is a packaging-policy
difference, not a language one, and **judges on current machines are unaffected**. Full
matrix and evidence: [VERIFIED.md](VERIFIED.md).

---

## 1. The anti-hallucination protocol

Applies to every phase, to you and to any AI assistant on this project.

1. **[VERIFIED.md](VERIFIED.md) is the single source of truth for Relate.** Every entry
   carries a citation: a docs URL, a path in the installed package, or a pasted smoke-test
   result from `phase0/`.
2. **No Relate API call is written unless it already appears in VERIFIED.md.** Need one
   that isn't there? Stop. Verify. Add it. Then continue.
3. **Graph edges come from deterministic tools, never from an LLM.** `ts-morph`, coverage
   output, `git log`. An LLM guessing "this function probably calls that one" poisons the
   graph and is exactly what a Neo4j judge will probe.
4. **Every phase ends with a runnable smoke test**, never a visual once-over.
5. **Never invent causal edges.** Heuristic edges are fine — they must be *labelled*
   heuristic in the schema and the README.
6. When an assistant hands you Relate code, ask which VERIFIED.md line it came from.
   No answer means it was invented.

---

## 2. Architecture

```
  TypeScript repo
        │
        ▼
  [ Node + ts-morph ]  ──►  facts.json   ──►  [ Python ingester ]  ──►  store.rl
   symbols, calls,          { nodes[],          batched UNWIND          (Relate)
   imports, coverage          edges[] }                                     │
        ▲                                                                   │
  [ git log miner ]  ─────────────────────────────────────────────────┘     │
   commits, fix: pairs                                                      ▼
                                                            [ Python MCP server ]
                                                              read_only=True
                                                                    │
                                                              Claude Code
```

### Schema

**Static (Phase 1)**
```
(:Symbol)-[:CALLS]->(:Symbol)
(:Symbol)-[:DEFINED_IN]->(:File)
(:File)-[:IMPORTS]->(:File)
(:Test)-[:COVERS]->(:Symbol)
(:Commit)-[:TOUCHED]->(:File)        # not Symbol: line numbers drift
```

**Causal (Phase 2)** — every edge carries `confidence: "measured" | "heuristic"`
```
(:Commit)-[:BROKE]->(:Test)
(:Test)-[:FIXED_BY]->(:Commit)
```

### The three money queries

Each is a beat in the demo video. Each is multi-hop and unanswerable by vector search.

1. **"What breaks if I change this?"** — transitive callers + every test covering them
2. **"Which tests actually exercise this symbol?"** — 3 hops, no CI run
3. **"Have we broken this before?"** — `Symbol → BROKE → Commit → FIXED_BY → Commit`

Measured: a 4-hop traversal over 50k nodes / 150k edges returns in **3ms**.

---

## 3. Phases

### ✅ Phase 0 — Ground truth · Day 1 (Nov 25) · **COMPLETE**

All seven gates pass. Evidence in `phase0/`, findings in VERIFIED.md.

- ✅ G1 install · ✅ G2 persistence (dir + single-file `.rl`) · ✅ **G3 variable-length paths**
- ✅ G6 MERGE/params/indexes · ✅ G7 bulk load + 3ms 4-hop · ✅ G8/G8b lease + readers

**G3 was the one fatal risk and it is dead.** Two design constraints surfaced:

- **Single-writer lease** — a second *writable* open is refused. MCP server opens read-only.
- **Bulk loads need `UNWIND $rows`** batched ~10k/statement. No per-node `CREATE` loops.

---

### ✅ Phase 1 — The static graph · **COMPLETE**

**Two target repos, not one** — you have no existing project, so this replaces it:

- **Target A — a mature OSS TypeScript repo.** Supplies depth: thousands of nodes, years
  of history, real break/fix cycles. This is what impresses when a judge inspects the store.
- **Target B — hindsight itself.** Supplies the live story: ground-truth edges captured as
  you work, and the agent actually using the tool. This is your video.

Having both beats having one mature repo of your own — you get scale *and* a live demo.

**Target A is `hono`** — decided on measured data, 2026-11-25:

| repo | src files | LOC | commits | conv. ratio | `fix:` commits | monorepo |
|---|---|---|---|---|---|---|
| **hono** | 296 | 31,837 | 2,970 | 0.75 | **302** | **no** |
| trpc | 1,137 | 127,603 | 5,329 | 0.89 | 282 | yes |
| zod | 311 | 52,241 | 3,286 | 0.62 | 196 | yes |

Not a monorepo means one tsconfig and no project references; it also has the most `fix:`
commits, which is what Phase 2 mines. The profiling script was deleted once the decision
was made — its output is this table.

Build:
- [x] `parser/` (Node, ts-morph) — symbols, `CALLS` via `findReferences()`, imports → `facts.json`
- [x] `ingest/history.py` — `git log --numstat` → `Commit`, `TOUCHED`
- [x] `ingest/coverage.py` — c8/vitest Istanbul JSON → `Test`, `COVERS`
- [x] `ingest/load.py` — batched `UNWIND` writer, built strictly from VERIFIED.md
- [x] `store/queries.py` — the three money queries

**Exit gate:** pick one symbol, compute its blast radius *by hand*, confirm the query
agrees. Disagreement means the parser is wrong — fix before Phase 2. Two of three money
queries working from the CLI by Nov 29.

> Nov 26 is US Thanksgiving. If it costs you a day, take it from Phase 2 Track A — never Phase 4.

---

### ✅ Phase 2 — The causal layer · **COMPLETE** (Track A mined, Track B observing)

The differentiator. Two tracks; **both now matter**, because Target B is too young alone.

**Track A — mine `fix:` conventional commits (promoted to mandatory).**
Conventional commits are near-universal in the TS ecosystem. A `fix:` commit touching
symbol X, preceded by the last commit that touched X, is a mineable break/fix pair.
Combined with reverts, this yields historical causal edges without replaying test suites.
- [x] Miner over Target A → `BROKE` / `FIXED_BY` with `confidence: "heuristic"`

**Track B — live capture on hindsight itself.**
- [x] Test-run wrapper writing edges with `confidence: "measured"`, running from Nov 30

**Exit gate:** one real end-to-end "this broke before, here's the fix" chain, on screen.

> The honest contrast — heuristic edges mined from history, measured edges captured live,
> both in one graph, clearly distinguished — is rigor most entries won't bother with. Say
> so explicitly in the README.

---

### ✅ Phase 3 — Agent surface · **COMPLETE**

Relate ships its own MCP server (`relate serve --mcp 7475`), so you build only the
*semantic* tools, not MCP plumbing.

- [x] `blast_radius(symbol)` → transitive callers + affected tests
- [x] `tests_covering(symbol)` → 3-hop traversal
- [x] `prior_breakages(symbol)` → the causal chain
- [x] `record_outcome(...)` → write-back (**needs a separate writer path — see lease constraint**)
- [x] Wired into Claude Code, confirmed working

Then **use it daily**. It generates the store judges inspect, and surfaces bugs no test will.

**Exit gate:** a session where the agent's behaviour visibly changed because of a tool
result. Record your screen from here on — your demo footage lives in these sessions.

---

### ◐ Phase 4 — Proof and packaging · **IN PROGRESS** (video outstanding)

**Budget a full day for the video.** Worth more than any feature you'd build instead.

- [ ] **The catch (Day 13).** A real change where the tool predicted the fallout, verified
      by running the tests. Don't stage a fake.
- [x] **README (Day 14).** Stranger running in 5 minutes. Test in a **fresh container**.
      Document the glibc/platform matrix so judges on any machine succeed.
- [ ] **Video, 1–2 min (Day 14–15).** Scripted:
      0:00 problem · 0:20 what it is · 0:35 three money queries + the catch · 1:35 the graph
- [ ] **Devpost writeup**, repo public and tagged `relate`
- [ ] Persistent `.rl` store committed or trivially reproducible
- [ ] *Stretch:* WASM browser demo on GitHub Pages — judges click a link, no install

---

### Phase 5 — Submit · Day 15 (Thu Dec 10)

- [ ] Submitted with a full day of margin
- [ ] Dec 11: public-vote outreach (separate community-favourite award, free once submitted)

---

## 4. Scope-cut ladder

Behind? Cut in exactly this order:

1. WASM browser demo
2. `record_outcome` write-back (read-only tools still win)
3. Track A historical mining
4. Coverage edges — ship `CALLS` + `TOUCHED` only
5. Any UI at all

**Never cut:** README · video · persistent store · one working multi-hop query.
An entry with those four and nothing else beats a feature-rich entry missing one.

---

## 5. Risk register

| Risk | Status | Mitigation |
|---|---|---|
| ~~No variable-length paths~~ | ✅ **dead** | G3 passed Day 1 |
| ~~Persistence unavailable~~ | ✅ **dead** | G2 passed Day 1 |
| glibc blocks Node native lib | ✅ **routed around** | Python owns Relate; judges unaffected |
| Lease conflict between ingester and MCP server | ⚠️ open | Read-only server; decide write-back path in Phase 3 |
| Two languages add friction | ⚠️ accepted | Single JSON seam; each side plays to strength |
| Crowded lane (code graphs are the obvious idea) | ⚠️ open | Causal layer + self-referential demo |
| Video rushed | ⚠️ open | Full day budgeted; cut features first |

---

## 6. Judging criteria → where earned

| Criterion | Earned in |
|---|---|
| Creativity | Phase 2 — the causal layer |
| Usefulness | Phase 3 — real agent integration, used daily |
| Completeness | Phase 4 + the scope-cut ladder |
| Clarity | Phase 4 — README and video |
| Effective use of connected context | Phases 1–2 — the three money queries |
| AI / agentic capability | Phase 3 — it *is* agent infrastructure |

---

## 7. Calendar

| Day | Date | Phase | Milestone |
|---|---|---|---|
| 1 | Wed Nov 25 | 0 | ✅ **All gates green · VERIFIED.md complete** |
| 2–5 | Thu Nov 26 – Sun Nov 29 | 1 | ✅ Static graph · all 3 money queries |
| 6–9 | Mon Nov 30 – Thu Dec 3 | 2 | ✅ Causal layer · 624 mined + measured pairs |
| 10–12 | Fri Dec 4 – Sun Dec 6 | 3 | ✅ MCP server live, 5 tools |
| 13–15 | Mon Dec 7 – Wed Dec 9 | 4 | The catch · README · video |
| 15 | Thu Dec 10 | 5 | **SUBMIT** |
| 16 | Fri Dec 11 | — | Public-vote outreach · deadline 6PM PT |

---

## 8. Reference

- Hackathon: https://relate.devpost.com/ · Relate: https://relatedb.ai · https://github.com/relatedb/relate
- Agent skill shipped in the package: `node_modules/@relate/relate/.agents/skills/relate/SKILL.md`
- Key dates (6PM PT): submissions close **Dec 11** · judging closes Dec 16 · winners Dec 17
