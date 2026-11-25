// Phase 0 via the WASM build (no glibc dependency).
import { initSync, RelateDb } from "@relate/relate-wasm";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const wasmPath = require.resolve("@relate/relate-wasm/relate_bg.wasm");
initSync({ module: readFileSync(wasmPath) });
console.log("WASM initialised from", wasmPath.split("/node_modules/")[1], "\n");

const db = new RelateDb();
// execute() reports failure in the envelope rather than throwing, so an unchecked
// call looks identical to a successful one. Every gate below must assert, or it can
// only ever print PASS -- which is exactly what it used to do.
const q = (cypher, params) => {
  const env = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  if (env.error) throw new Error(`engine error: ${JSON.stringify(env.error)}`);
  return env;
};
// rows arrive already keyed by column name, matching the native binding's Result.rows.
const rowsOf = (env) => env.rows || [];

let pass = 0, fail = 0;
const t = (id, label, fn) => {
  try { const d = fn(); console.log(`PASS ${id}  ${label}${d ? "  :: " + d : ""}`); pass++; }
  catch (e) { console.log(`FAIL ${id}  ${label}\n      ${e.message}`); fail++; }
};

t("W0", "envelope shape and value round-trip", () => {
  const r = q("RETURN 1 AS one");
  const rows = rowsOf(r);
  if (rows.length !== 1 || Number(rows[0].one) !== 1)
    throw new Error("expected one row with one=1, got " + JSON.stringify(r.rows));
  return `columns=${JSON.stringify(r.columns)}`;
});

t("G3", "VARIABLE-LENGTH PATHS -[:CALLS*1..4]->  [FATAL GATE]", () => {
  for (let i = 0; i < 10; i++) q("CREATE (:Symbol {name: $n})", { n: "s" + i });
  for (let i = 0; i < 9; i++)
    q("MATCH (a:Symbol {name:$a}),(b:Symbol {name:$b}) CREATE (a)-[:CALLS]->(b)",
      { a: "s" + i, b: "s" + (i + 1) });
  const r = q("MATCH (a:Symbol {name:'s0'})-[:CALLS*1..4]->(b) RETURN b.name AS name ORDER BY name");
  const got = rowsOf(r).map((x) => x.name).join(",");
  if (got !== "s1,s2,s3,s4") throw new Error(`expected s1,s2,s3,s4 got: ${got}`);
  return `depth 1..4 from s0 -> ${got}`;
});

t("G3b", "unbounded depth -[:CALLS*]->", () => {
  const r = q("MATCH (a:Symbol {name:'s0'})-[:CALLS*]->(b) RETURN count(DISTINCT b) AS n");
  const n = Number(rowsOf(r)[0].n);
  if (n !== 9) throw new Error(`expected all 9 downstream symbols, got ${n}`);
  return `unbounded * reaches ${n} symbols`;
});

t("G6a", "MERGE idempotence", () => {
  q("MERGE (:F {path: $p})", { p: "a.ts" });
  q("MERGE (:F {path: $p})", { p: "a.ts" });
  const n = Number(rowsOf(q("MATCH (f:F) RETURN count(f) AS n"))[0].n);
  if (n !== 1) throw new Error(`MERGE created ${n} nodes, expected 1`);
  return "2 MERGEs -> 1 node";
});

t("G6b", "CREATE INDEX", () => {
  q("CREATE INDEX FOR (s:Symbol) ON (s.name)");
  return "accepted";
});

t("G-persist", "RelateDb.open() for durable store under Node", () => {
  try {
    RelateDb.open("opfs://graph");
    return "open() returned (promise) — needs OPFS, browser-only";
  } catch (e) {
    return "unavailable under Node as expected: " + e.message.slice(0, 120);
  }
});

console.log(`\n=== ${pass} passed, ${fail} failed ===`);
process.exit(fail > 0 ? 1 : 0);
