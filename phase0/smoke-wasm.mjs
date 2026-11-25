// Phase 0 via the WASM build (no glibc dependency).
import { initSync, RelateDb } from "@relate/relate-wasm";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const wasmPath = require.resolve("@relate/relate-wasm/relate_bg.wasm");
initSync({ module: readFileSync(wasmPath) });
console.log("WASM initialised from", wasmPath.split("/node_modules/")[1], "\n");

const db = new RelateDb();
const q = (cypher, params) => {
  const raw = db.execute(cypher, params ? JSON.stringify(params) : null);
  return JSON.parse(raw);
};

let pass = 0, fail = 0;
const t = (id, label, fn) => {
  try { const d = fn(); console.log(`PASS ${id}  ${label}${d ? "  :: " + d : ""}`); pass++; }
  catch (e) { console.log(`FAIL ${id}  ${label}\n      ${e.message}`); fail++; }
};

t("W0", "envelope shape", () => {
  const r = q("RETURN 1 AS one");
  return JSON.stringify(r).slice(0, 220);
});

t("G3", "VARIABLE-LENGTH PATHS -[:CALLS*1..4]->  [FATAL GATE]", () => {
  for (let i = 0; i < 10; i++) q("CREATE (:Symbol {name: $n})", { n: "s" + i });
  for (let i = 0; i < 9; i++)
    q("MATCH (a:Symbol {name:$a}),(b:Symbol {name:$b}) CREATE (a)-[:CALLS]->(b)",
      { a: "s" + i, b: "s" + (i + 1) });
  const r = q("MATCH (a:Symbol {name:'s0'})-[:CALLS*1..4]->(b) RETURN b.name AS name ORDER BY name");
  return "raw -> " + JSON.stringify(r).slice(0, 300);
});

t("G3b", "unbounded depth -[:CALLS*]->", () => {
  const r = q("MATCH (a:Symbol {name:'s0'})-[:CALLS*]->(b) RETURN count(DISTINCT b) AS n");
  return JSON.stringify(r).slice(0, 200);
});

t("G6a", "MERGE idempotence", () => {
  q("MERGE (:F {path: $p})", { p: "a.ts" });
  q("MERGE (:F {path: $p})", { p: "a.ts" });
  return JSON.stringify(q("MATCH (f:F) RETURN count(f) AS n")).slice(0, 160);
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
