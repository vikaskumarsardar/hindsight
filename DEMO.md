# Every claim, and the command that reproduces it

Each number below was produced by the command beside it, against the committed
`demo-store/` (hono) or `hindsight-store/` (this repository). Nothing here is quoted from
an older run: if a figure drifts, the command is the authority, not this file.

Setup is one line, and needs no network after the clone:

```bash
pip install --target ./pylib "relate-db>=1.2,<2"
```

---

## The graph

| Claim | Command |
|---|---|
| 11,373 nodes · 25,403 relationships | `make inspect` |
| 627 files · 6,659 symbols · 2,587 tests · 1,500 commits | `make inspect` |
| 8,373 `CALLS` · 807 `IMPORTS` · 4,978 `COVERS` · 3,962 `TOUCHED` | `make inspect` |

```
$ make inspect
store ./demo-store:
  File         627
  Symbol       6,659
  Test         2,587
  Commit       1,500
  CALLS        8,373
  DEFINED_IN   6,659
  IMPORTS      807
  COVERS       4,978
  TOUCHED      3,962
  FIXES        624
  BROKE        0
  FIXED_BY     0
```

The node and relationship totals are the sums of those lines: 627 + 6,659 + 2,587 + 1,500
= **11,373 nodes**, and 8,373 + 6,659 + 807 + 4,978 + 3,962 + 624 = **25,403
relationships**.

## What breaks if I change `splitPath`

```bash
make inspect SYM=splitPath FILE=src/utils/url.ts
```

| Claim | Value |
|---|---|
| Production callers within 4 hops | **13** |
| Tests that reach it | **120** |
| Test helpers | **43** |
| Query time, five consecutive runs | **74.1 · 80.4 · 81.1 · 81.5 · 87.5 ms** |
| Deepest hop | **4** — `src/hono-base.ts:386`, `src/middleware/mount/index.ts:22` |

`splitPath` is eight lines in `src/utils/url.ts` that split a string on `/`. Four hops out
it reaches the router, three middlewares and the framework core, through files that never
mention it.

## Which tests catch you

`depth` is a real boundary, not a formality:

| Depth | Tests reached |
|---|---|
| 4 (default) | **120** |
| 5 | **136** — the extra 16 are `src/middleware/mount/index.test.ts` |

`blast_radius` and `tests_covering` use the same window, so their answers agree.

## Has it broken before

```bash
make inspect SYM=splitPath FILE=src/utils/url.ts     # prints prior breakages too
```

Three mined fix/suspect pairs on `src/utils/url.ts`, **every one labelled `heuristic`** —
git knows a commit message said `fix:`, not that one change caused the other. All three
are about neighbouring functions (`tryDecodeURIComponent`, `tryDecodeURI`, `getPath`)
rather than `splitPath` itself, and the output says so rather than hiding it.

## Measured, not mined

`demo-store/` holds **zero** `BROKE` / `FIXED_BY` edges. Those are written only when
`scripts/watch.py` observes a test go red then green, which means running the target
repository's suite — and hono's needs its dev dependencies installed. The real measured
pair is in `hindsight-store/`, from the watcher running this project's own tests:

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
{'edge': 'BROKE',    'confidence': 'measured', 'state': 'worktree:8aaaab4+1373cc18', ...}
{'edge': 'FIXED_BY', 'confidence': 'measured', 'state': 'worktree:8aaaab4+a5ac9b91', ...}
```

Two distinct working trees on the same HEAD. Keying on the sha alone would record one
commit as having both broken and fixed the same test.

## The gate

```bash
make gate
```

| Check | Result |
|---|---|
| Evidence edges labelled, `demo-store` | **5,602 / 5,602** |
| Evidence edges labelled, `hindsight-store` | **2 / 2** |
| Unit tests | **28 passed** |
| Native Relate gates (Python) | **8 passed, 0 failed** |
| WASM gates (Node) | **6 passed, 0 failed** |

It fails the build if an evidence edge reaches the store without a confidence property, if
a Relate API is used that no test in `phase0/` exercises, or if an LLM client is imported
anywhere in the ingest path. It checks the store, not the source text.

## The demo

```bash
make demo          # ~87 seconds, no typing
make render-demo   # the same, rendered to video on any display server
```
