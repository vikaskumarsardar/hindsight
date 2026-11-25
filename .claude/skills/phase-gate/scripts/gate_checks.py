#!/usr/bin/env python3
"""Deterministic phase-gate checks for hindsight.

These are the checks that must not be matters of judgement. Everything here either
passes or fails on evidence in the repo; nothing here asks whether the code *looks*
right. Run from anywhere: paths resolve against the repo root.
"""
import os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))

# Source the project writes. phase0/ is excluded: those smoke tests are the evidence
# VERIFIED.md cites, so they are allowed to probe API surface nothing has cited yet.
SOURCE_DIRS = ["parser", "ingest", "store", "agent", "scripts"]
SOURCE_FILES = ["schema.py"]
CODE_EXT = (".py", ".mjs", ".js", ".ts", ".mts")

# Distinctly-Relate API surface. Generic names (close, commit) are included because
# VERIFIED.md documents them; a name appearing here that is absent from VERIFIED.md
# means someone wrote Relate code from memory.
RELATE_API = [
    "relate.connect", "Database.open", "execute_arrow", "executemany",
    ".queryAsync(", ".checkpoint(", ".cursor(", ".fetchall(", ".fetchone(",
    ".fetchmany(", ".single(", ".consume(", ".graph(", ".rollback(",
    ".flush(", ".node_count(", ".relationship_count(", ".set_namespace(",
    "read_only", "readOnly", "initSync", "RelateDb",
]

LLM_IMPORTS = ["anthropic", "openai", "langchain", "google.generativeai",
               "cohere", "ollama", "transformers", "litellm"]

failures, notes = [], []


def source_files():
    for f in SOURCE_FILES:
        full = os.path.join(ROOT, f)
        if os.path.isfile(full):
            yield full
    for d in SOURCE_DIRS:
        full = os.path.join(ROOT, d)
        if not os.path.isdir(full):
            continue
        for dirpath, dirnames, filenames in os.walk(full):
            dirnames[:] = [x for x in dirnames
                           if x not in ("node_modules", "__pycache__", ".git", "pylib")]
            for fn in filenames:
                if fn.endswith(CODE_EXT):
                    yield os.path.join(dirpath, fn)


def rel(p):
    return os.path.relpath(p, ROOT)


def check_api_citations():
    """Rule 2: no Relate API call unless VERIFIED.md documents it."""
    vpath = os.path.join(ROOT, "VERIFIED.md")
    if not os.path.isfile(vpath):
        failures.append("VERIFIED.md is missing — the citation rule cannot be enforced")
        return
    verified = open(vpath, encoding="utf-8").read()
    uncited = {}
    for f in source_files():
        text = open(f, encoding="utf-8", errors="replace").read()
        for api in RELATE_API:
            if api in text and api.strip(".(") not in verified:
                uncited.setdefault(api, []).append(rel(f))
    if uncited:
        for api, files in sorted(uncited.items()):
            failures.append(f"un-cited Relate API {api!r} used in {', '.join(files)} "
                            f"— verify it and add it to VERIFIED.md")
    else:
        notes.append("every Relate API call in source is cited in VERIFIED.md")


def check_no_llm_in_ingest():
    """Rule 3: graph edges come from deterministic tools, never from a model."""
    hits = []
    for f in source_files():
        text = open(f, encoding="utf-8", errors="replace").read().lower()
        for lib in LLM_IMPORTS:
            if re.search(rf"(import|require|from)\s+[^\n]*{re.escape(lib)}", text):
                hits.append(f"{rel(f)} imports {lib}")
    if hits:
        failures.extend(h + " — edges must come from ts-morph, coverage or git" for h in hits)
    else:
        notes.append("no LLM client imported in the ingest path")


def check_causal_edges_labelled():
    """Rule 5: heuristic and measured causal edges must stay distinguishable."""
    offenders = []
    for f in source_files():
        text = open(f, encoding="utf-8", errors="replace").read()
        if any(k in text for k in ("BROKE", "FIXED_BY", "FIXES")) and "confidence" not in text:
            offenders.append(rel(f))
    if offenders:
        failures.extend(f"{o} writes causal edges without a confidence property "
                        f"— heuristic and measured edges must not be conflated"
                        for o in offenders)
    elif any(True for _ in source_files()):
        notes.append("causal edges carry a confidence property (or none are written yet)")


def check_edge_props_persisted():
    """Emitting a confidence property is not the same as storing one.

    load.py previously dropped edge properties entirely while coverage.py emitted them,
    and a source-level grep could not see the difference. This checks the actual store.
    """
    import glob
    # Both store modes: single-file .rl and directory stores (the served store is a
    # directory, because .rl refuses concurrent readers -- see VERIFIED.md G8c).
    stores = sorted(glob.glob(os.path.join(ROOT, "*.rl"))
                    + [d for d in glob.glob(os.path.join(ROOT, "*-store")) if os.path.isdir(d)])
    if not stores:
        notes.append("edge confidence in store: no .rl store present, skipped")
        return
    sys.path.insert(0, os.path.join(ROOT, "pylib"))
    try:
        import relate
    except ImportError:
        notes.append("edge confidence in store: relate not importable, skipped")
        return
    for st in stores:
        try:
            conn = relate.connect(st, read_only=True)
            total = conn.execute(
                "MATCH ()-[e]->() WHERE type(e) IN ['COVERS','FIXES','BROKE','FIXED_BY'] "
                "RETURN count(e) AS n").single()["n"]
            labelled = conn.execute(
                "MATCH ()-[e]->() WHERE type(e) IN ['COVERS','FIXES','BROKE','FIXED_BY'] "
                "AND e.confidence IS NOT NULL RETURN count(e) AS n").single()["n"]
            conn.close()
        except Exception as exc:
            notes.append(f"edge confidence in {os.path.basename(st)}: unreadable ({type(exc).__name__})")
            continue
        if int(total) and int(labelled) < int(total):
            failures.append(f"{os.path.basename(st)}: {int(total) - int(labelled)} of {int(total)} "
                            f"evidence edges stored without a confidence property")
        elif int(total):
            notes.append(f"edge confidence in {os.path.basename(st)}: {int(labelled)}/{int(total)} labelled")


def check_smoke_tests():
    suites = [
        (["python3", "-I", "tests/test_ingest.py"], "unit tests"),
        (["python3", "-I", "phase0/smoke.py"], "native gates (python)"),
        (["node", "phase0/smoke-wasm.mjs"], "wasm gates (node)"),
    ]
    for cmd, label in suites:
        script = os.path.join(ROOT, cmd[-1])
        if not os.path.isfile(script):
            notes.append(f"{label}: not present, skipped")
            continue
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            failures.append(f"{label}: timed out after 300s")
            continue
        out = r.stdout + r.stderr
        bad = [ln for ln in out.splitlines()
               if ln.startswith("FAIL ") or ln.startswith("FAILED") or ln.startswith("ERROR")]
        if r.returncode != 0 and not bad:
            # A suite that crashes before printing prints no FAIL line. Grepping stdout
            # alone reported `ok ... ran` for a module that could not even be imported.
            tail = " | ".join(out.strip().splitlines()[-2:])[:160] or f"exit {r.returncode}"
            failures.append(f"{label}: exited {r.returncode} without running — {tail}")
            continue
        if bad:
            failures.append(f"{label}: {len(bad)} failing — " + "; ".join(b[:80] for b in bad[:3]))
        else:
            summary = next((ln for ln in out.splitlines()
                            if "passed" in ln or ln.strip().startswith("OK")
                            or ln.startswith("Ran ")), "ran")
            notes.append(f"{label}: {summary.strip('= ')}")


def main():
    print(f"phase-gate deterministic checks\nrepo: {ROOT}\n")
    check_api_citations()
    check_no_llm_in_ingest()
    check_causal_edges_labelled()
    check_edge_props_persisted()
    check_smoke_tests()

    for n in notes:
        print(f"  ok    {n}")
    for f in failures:
        print(f"  FAIL  {f}")

    print()
    if failures:
        print(f"BLOCKED — {len(failures)} deterministic check(s) failed. "
              f"Fix these before the gate can pass; do not reason around them.")
        return 1
    print("PASS — deterministic checks clean. Proceed to the independent review.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
