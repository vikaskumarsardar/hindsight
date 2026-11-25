"""Phase 0 gates, native binding via Python. Results feed VERIFIED.md."""
import os, sys, shutil, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pylib"))
import relate

P, F = 0, 0
def t(tid, label, fn):
    global P, F
    try:
        d = fn()
        print(f"PASS {tid}  {label}" + (f"  :: {d}" if d else "")); P += 1
    except Exception as e:
        print(f"FAIL {tid}  {label}\n      {type(e).__name__}: {e}"); F += 1

print(f"=== native gates: relate {getattr(relate,'__version__','1.2.0')} / py{os.sys.version_info.major}.{os.sys.version_info.minor} ===\n")

DIR, RL = "./phase0/store_dir", "./phase0/store.rl"
for p in (DIR, RL):
    shutil.rmtree(p, ignore_errors=True)
    if os.path.isfile(p): os.remove(p)

def g2a():
    c = relate.connect(DIR)
    c.execute("CREATE (:Marker {id: $i, note: $s})", {"i": 42, "s": "survives restart"})
    c.commit(); c.flush(); c.close()
    return "directory store written + flushed"
t("G2a", "directory store: write + flush + close", g2a)

def g2b():
    c = relate.connect(DIR)
    r = c.execute("MATCH (m:Marker) RETURN m.id AS id, m.note AS note").single()
    c.close()
    if int(r["id"]) != 42: raise AssertionError(f"marker lost: {dict(r)}")
    return f'recovered id={r["id"]} note="{r["note"]}"'
t("G2b", "REOPEN IN FRESH PROCESS HANDLE: data survives  [SUBMISSION REQ]", g2b)

def g2c():
    c = relate.connect(RL)
    c.execute("CREATE (:Single {v: $v})", {"v": 7}); c.commit(); c.flush(); c.close()
    exists = os.path.isfile(RL)
    c2 = relate.connect(RL)
    v = c2.execute("MATCH (s:Single) RETURN s.v AS v").single()["v"]
    c2.close()
    return f"single-file .rl is_file={exists}, recovered v={v}"
t("G2c", "single-file .rl store round-trip", g2c)

def g3():
    c = relate.connect(":memory:")
    c.execute("UNWIND range(0,9) AS i CREATE (:Symbol {name: 's' + toString(i)})")
    c.execute("UNWIND range(0,8) AS i "
              "MATCH (a:Symbol {name:'s'+toString(i)}), (b:Symbol {name:'s'+toString(i+1)}) "
              "CREATE (a)-[:CALLS]->(b)")
    rows = c.execute("MATCH (a:Symbol {name:'s0'})-[:CALLS*1..4]->(b) "
                     "RETURN b.name AS name ORDER BY name").fetchall()
    got = ",".join(r["name"] for r in rows); c.close()
    if got != "s1,s2,s3,s4": raise AssertionError(f"expected s1..s4, got {got}")
    return f"s0 depth1..4 -> {got}"
t("G3", "variable-length paths (native confirm)", g3)

def g7():
    c = relate.connect(":memory:")
    c.execute("CREATE INDEX FOR (s:Sym) ON (s.id)")
    N, E, B = 50000, 150000, 10000
    t0 = time.time()
    for s in range(0, N, B):
        c.execute("UNWIND $rows AS r CREATE (:Sym {id: r.id})",
                  {"rows": [{"id": s + i} for i in range(B)]})
    tn = int((time.time() - t0) * 1000)
    t0 = time.time()
    for s in range(0, E, B):
        rows = [{"a": (s+i) % N, "b": ((s+i)*7 + 1) % N} for i in range(B)]
        c.execute("UNWIND $rows AS r MATCH (x:Sym {id:r.a}), (y:Sym {id:r.b}) "
                  "CREATE (x)-[:CALLS]->(y)", {"rows": rows})
    te = int((time.time() - t0) * 1000)
    t0 = time.time()
    n = c.execute("MATCH (a:Sym {id:1})-[:CALLS*1..4]->(b) "
                  "RETURN count(DISTINCT b) AS n").single()["n"]
    tq = int((time.time() - t0) * 1000)
    c.close()
    return f"{N} nodes {tn}ms | {E} edges {te}ms | 4-hop -> {n} nodes in {tq}ms"
t("G7", "BULK LOAD + 4-HOP TIMING", g7)

def g8():
    """A second WRITABLE open must be refused -- that is the documented lease."""
    a = relate.connect(DIR)
    try:
        b = relate.connect(DIR)
        b.execute("MATCH (m:Marker) RETURN m").fetchall(); b.close()
        raise AssertionError("second writable open was ALLOWED; lease not enforced")
    except relate.OperationalError as e:
        return f"refused as documented: {type(e).__name__}"
    finally:
        a.close()
t("G8", "single-writer lease on second writable open", g8)

def g8b():
    """A read_only reader MUST work while a writer holds a DIRECTORY store.

    This previously swallowed its own failure and printed PASS regardless, which is how
    the single-file behaviour in G8c went unnoticed while the project shipped `.rl`.
    """
    a = relate.connect(DIR)
    try:
        r = relate.connect(DIR, read_only=True)
        v = r.execute("MATCH (m:Marker) RETURN m.id AS id").single()["id"]; r.close()
        return f"directory store: reader OK while writer holds it, id={v}"
    finally:
        a.close()
t("G8b", "read_only reader, DIRECTORY store  [MCP DESIGN]", g8b)

def g8c():
    """A single-file .rl refuses read-only readers too. Asserted so it cannot regress
    silently into the served configuration."""
    F = "./phase0/lockcheck.rl"
    if os.path.isfile(F):
        os.remove(F)
    a = relate.connect(F)
    a.execute("CREATE (:Y {v:1})"); a.commit(); a.flush()
    try:
        r = relate.connect(F, read_only=True); r.close()
        raise AssertionError("single-file .rl now ALLOWS concurrent readers -- "
                             "re-check whether the store must still be a directory")
    except relate.OperationalError:
        return "single-file .rl refuses readers (storage locked), as expected"
    finally:
        a.close()
t("G8c", "single-file .rl refuses concurrent readers", g8c)

print(f"\n=== {P} passed, {F} failed ===")
