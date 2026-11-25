# facts.json — the parser/ingester contract

One file, written by Node (`parser/`), read by Python (`ingest/`). It exists so each side
stays independently runnable: the parser can be tested without a database, and the
ingester can be tested without TypeScript.

Everything here is **measured**. No field is ever filled by a model — see rule 3 in PLAN.md.

## Shape

```json
{
  "version": 1,
  "source": {
    "repo": "hono",
    "path": "/abs/path/to/repo",
    "commit": "9f2a1c…",
    "generatedAt": "2026-11-25T18:04:00Z",
    "generator": "parser/parse.mjs@0.1.0"
  },
  "nodes": [
    { "kind": "File",   "id": "file:src/router.ts",
      "props": { "path": "src/router.ts", "loc": 412 } },

    { "kind": "Symbol", "id": "sym:src/router.ts#matchRoute",
      "props": { "name": "matchRoute", "file": "src/router.ts",
                 "line": 88, "exported": true, "kindOf": "function" } },

    { "kind": "Test",   "id": "test:src/router.test.ts#matches wildcards",
      "props": { "name": "matches wildcards", "file": "src/router.test.ts" } },

    { "kind": "Commit", "id": "commit:9f2a1c7",
      "props": { "sha": "9f2a1c7", "ts": 1764091200, "subject": "fix(router): …",
                 "conventional": "fix", "isRevert": false } }
  ],
  "edges": [
    { "type": "CALLS",      "from": "sym:src/router.ts#matchRoute",
                            "to":   "sym:src/trie.ts#insert" },
    { "type": "DEFINED_IN", "from": "sym:src/router.ts#matchRoute",
                            "to":   "file:src/router.ts" },
    { "type": "IMPORTS",    "from": "file:src/router.ts", "to": "file:src/trie.ts" },
    { "type": "COVERS",     "from": "test:src/router.test.ts#matches wildcards",
                            "to":   "sym:src/router.ts#matchRoute" },
    { "type": "TOUCHED",    "from": "commit:9f2a1c7",
                            "to":   "file:src/router.ts" }
  ]
}
```

## Identity

IDs are deterministic and content-free, so re-running the parser on the same commit
produces the same graph and `MERGE` stays idempotent:

| Kind | ID format |
|---|---|
| File | `file:<repo-relative posix path>` |
| Symbol | `sym:<file path>#<name>@<line>` |
| Test | `test:<file path>#<test name>@<line>` |
| Commit | `commit:<short sha>` |

**The start line is part of a symbol's identity**, and it has to be. An earlier version
keyed on `(file, name)` alone; on hono that merged 703 ids — one of them holding 179
distinct declarations — and the surviving node inherited every discarded declaration's
outgoing calls. Two classes in one file each defining `read()` would report each other's
callers. Those are wrong edges, and a wrong edge is worse than a missing one.

## The test-callback naming contract

`parser/parse.mjs` names an anonymous test callback after its title, as `"<fn> <title>"` —
so `it("splits a path", () => {...})` becomes the symbol `it splits a path`. Without this
the callback has no name, every call made inside a test body is dropped, and `COVERS`
describes fixtures instead of tests.

`ingest/coverage.py` then recognises a Test by that prefix. **The two lists must stay in
sync across the language boundary:**

| Side | Constant | Contains |
|---|---|---|
| `parser/parse.mjs` | `TEST_FNS` | `it`, `test`, `describe`, `bench`, `suite`, `fit`, `xit` |
| `schema.py` | `TEST_CALLBACK_PREFIXES` | `it `, `test `, `bench `, `fit `, `xit ` |

The parser's list is deliberately wider: `describe` and `suite` are valid *enclosing
symbols* (calls inside them need an owner) but are grouping blocks, not tests, so they are
excluded on the Python side. Editing either list without the other silently changes the
test counts.

## Rules

- **Every edge endpoint must exist in `nodes`.** The ingester validates this and refuses a
  file that dangles — a dangling edge creates a phantom node under `MERGE`, which is
  silently wrong data, the worst failure mode this project has.
- **`CALLS` comes from `ts-morph` symbol resolution**, never from name matching. Two
  functions with the same name in different files are different nodes.
- **Causal edges are not in this file.** `BROKE` / `FIXED_BY` are Phase 2 and carry a
  `confidence` property; they are produced separately so the measured and heuristic
  pipelines never get confused with one another.
- **`TOUCHED` lands on a File, never a Symbol.** Git knows which files a commit
  changed; symbol line numbers come from HEAD and have drifted for any older
  commit. A Commit->Symbol edge would be a guess dressed as a measurement, so
  symbol-level attribution is derived through the file at query time.
- Unresolved call targets are **dropped, not guessed**. A missing edge is recoverable; a
  wrong one is not.
