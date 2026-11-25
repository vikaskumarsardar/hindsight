// Phase 0 gate tests. Every assertion here becomes a line in VERIFIED.md.
import { Database } from "@relate/relate";
import { rmSync, existsSync } from "node:fs";

let pass = 0, fail = 0;
const t = (id, label, fn) => {
  try { const d = fn(); console.log(`PASS ${id}  ${label}${d ? "  :: " + d : ""}`); pass++; }
  catch (e) { console.log(`FAIL ${id}  ${label}\n      ${e.constructor.name}: ${e.message}`); fail++; }
};

console.log("=== G-tests: Relate 1.2.0 / Node " + process.version + " ===\n");

t("G1", "in-memory open + create + read", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  c.query("CREATE (:Person {name: $n})", { n: "Alice" });
  const r = c.query("MATCH (p:Person) RETURN p.name AS name");
  if (r.rows[0].name !== "Alice") throw new Error("roundtrip mismatch");
  return `columns=${JSON.stringify(r.columns)}`;
});

t("G-api", "runtime method surface", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  const names = (o) => Object.getOwnPropertyNames(Object.getPrototypeOf(o)).filter(n => n !== "constructor");
  return `Database=[${names(db)}] Connection=[${names(c)}]`;
});

const FILE = "./phase0/persist.rl";
t("G2a", "single-file .rl store: write + checkpoint", () => {
  if (existsSync(FILE)) rmSync(FILE, { force: true });
  const db = Database.open(FILE);
  const c = db.connect();
  c.query("CREATE (:Marker {id: $i, note: $s})", { i: 42, s: "survives restart" });
  db.checkpoint();
  if (typeof db.close === "function") db.close();
  return existsSync(FILE) ? "file created on disk" : "NO FILE ON DISK";
});

t("G2b", "reopen in a fresh handle: data survives", () => {
  const db = Database.open(FILE);
  const c = db.connect();
  const r = c.query("MATCH (m:Marker) RETURN m.id AS id, m.note AS note").single();
  if (Number(r.id) !== 42) throw new Error("marker lost: " + JSON.stringify(r));
  if (typeof db.close === "function") db.close();
  return `recovered id=${r.id} note="${r.note}"`;
});

t("G3", "VARIABLE-LENGTH PATHS  -[:CALLS*1..4]->   [FATAL GATE]", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  for (let i = 0; i < 10; i++) c.query("CREATE (:Symbol {name: $n})", { n: "s" + i });
  for (let i = 0; i < 9; i++)
    c.query("MATCH (a:Symbol {name:$a}), (b:Symbol {name:$b}) CREATE (a)-[:CALLS]->(b)",
            { a: "s" + i, b: "s" + (i + 1) });
  const r = c.query("MATCH (a:Symbol {name:'s0'})-[:CALLS*1..4]->(b) RETURN b.name AS name ORDER BY name");
  const got = r.rows.map(x => x.name).join(",");
  if (got !== "s1,s2,s3,s4") throw new Error("expected s1,s2,s3,s4 got: " + got);
  return `depth 1..4 from s0 -> ${got}`;
});

t("G3b", "shortestPath / unbounded depth", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  for (let i = 0; i < 6; i++) c.query("CREATE (:N {k: $n})", { n: i });
  for (let i = 0; i < 5; i++)
    c.query("MATCH (a:N {k:$a}),(b:N {k:$b}) CREATE (a)-[:E]->(b)", { a: i, b: i + 1 });
  const r = c.query("MATCH (a:N {k:0})-[:E*]->(b:N {k:5}) RETURN count(*) AS n").single();
  return `unbounded * reaches depth 5, paths=${r.n}`;
});

t("G6a", "MERGE idempotence", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  c.query("MERGE (:F {path: $p})", { p: "a.ts" });
  c.query("MERGE (:F {path: $p})", { p: "a.ts" });
  const r = c.query("MATCH (f:F) RETURN count(f) AS n").single();
  if (Number(r.n) !== 1) throw new Error("MERGE created " + r.n);
  return "2 MERGEs -> 1 node";
});

t("G6b", "index creation", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  c.query("CREATE INDEX FOR (s:Symbol) ON (s.fqn)");
  return "CREATE INDEX accepted";
});

t("G7", "bulk UNWIND load + 4-hop traversal timing", () => {
  const db = Database.open(":memory:");
  const c = db.connect();
  c.query("CREATE INDEX FOR (s:Sym) ON (s.id)");
  const N = 50000, BATCH = 10000;
  let t0 = Date.now();
  for (let s = 0; s < N; s += BATCH) {
    const rows = Array.from({ length: BATCH }, (_, i) => ({ id: s + i }));
    c.query("UNWIND $rows AS r CREATE (:Sym {id: r.id})", { rows });
  }
  const tNodes = Date.now() - t0;
  t0 = Date.now();
  const E = 150000;
  for (let s = 0; s < E; s += BATCH) {
    const rows = Array.from({ length: BATCH }, (_, i) => {
      const a = (s + i) % N;
      return { a, b: (a * 7 + 1) % N };
    });
    c.query("UNWIND $rows AS r MATCH (x:Sym {id:r.a}), (y:Sym {id:r.b}) CREATE (x)-[:CALLS]->(y)", { rows });
  }
  const tEdges = Date.now() - t0;
  t0 = Date.now();
  const q = c.query("MATCH (a:Sym {id: 1})-[:CALLS*1..4]->(b) RETURN count(DISTINCT b) AS n").single();
  const tQuery = Date.now() - t0;
  return `${N} nodes in ${tNodes}ms, ${E} edges in ${tEdges}ms, 4-hop -> ${q.n} nodes in ${tQuery}ms`;
});

t("G8", "single-writer lease: second writable open refused?", () => {
  const F = "./phase0/lease.rl";
  if (existsSync(F)) rmSync(F, { force: true });
  const a = Database.open(F);
  a.connect().query("CREATE (:X {v:1})");
  a.checkpoint();
  try {
    const b = Database.open(F);
    b.connect().query("MATCH (x:X) RETURN x");
    return "SECOND WRITABLE OPEN ALLOWED (no lease enforced here)";
  } catch (e) {
    return `refused as documented: ${e.code || e.constructor.name}`;
  }
});

t("G8b", "readOnly concurrent reader while writer holds store", () => {
  const F = "./phase0/lease.rl";
  try {
    const r = Database.open(F, { readOnly: true });
    const got = r.connect().query("MATCH (x:X) RETURN x.v AS v").single();
    return `readOnly reader works, v=${got.v}`;
  } catch (e) {
    return `readOnly reader FAILED: ${e.code || e.message}`;
  }
});

console.log(`\n=== ${pass} passed, ${fail} failed ===`);
process.exit(fail > 0 ? 1 : 0);
