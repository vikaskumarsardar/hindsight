"""Track A — mine break/fix pairs from git history.

The honest version of "have we broken this before?".

What git actually knows: a commit whose subject says `fix(...)` touched some files, and
some earlier commit last touched those same files. What git does NOT know is which test
broke, or whether the earlier commit truly caused the defect. So this produces:

    (fix:Commit)-[:FIXES {file, confidence: "heuristic", ...}]->(suspect:Commit)

and nothing stronger. Test-level causality (`BROKE` / `FIXED_BY`, confidence "measured")
comes from Track B, which watches real test runs; the two are kept as different edge types
precisely so a reader can never mistake one for the other.

Why this is still worth having: in the TypeScript ecosystem conventional commits are close
to universal, so `fix:` is a dense, cheap signal. hono alone yields 524 fix commits across
1500. Replaying test suites across history would be more accurate and would cost days.
"""
import json, os, sys
from collections import defaultdict

_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, _ROOT)
from schema import write_facts

# A fix landing years after the suspect commit says nothing useful about causality --
# the file simply changed hands. 180 days is generous for "this is still the same code".
MAX_GAP_DAYS = 180
MAX_SUSPECTS_PER_FIX = 3          # a fix touching 40 files is a refactor, not a bug fix
MAX_FILES_PER_FIX = 10

# A commit that only touched prose or tooling cannot have caused a behavioural defect.
# Skipping these as suspects is the single biggest precision win available here: without
# it, a typo fix landing between the real cause and its fix steals the attribution.
NON_CAUSAL_TYPES = {"docs", "chore", "style", "ci", "build", "test"}


def mine(history_facts):
    commits = {n["id"]: n["props"] for n in history_facts["nodes"] if n["kind"] == "Commit"}

    # file -> [(ts, commit_id)], newest first (git log order is already newest first)
    touched = defaultdict(list)
    for e in history_facts["edges"]:
        if e["type"] != "TOUCHED":
            continue
        c = commits.get(e["from"])
        if c:
            touched[e["to"]].append((c["ts"], e["from"]))
    for f in touched:
        touched[f].sort(key=lambda t: -t[0])

    edges, seen = [], set()
    for cid, props in commits.items():
        if props.get("conventional") != "fix" and not props.get("isRevert"):
            continue

        files = [e["to"] for e in history_facts["edges"]
                 if e["type"] == "TOUCHED" and e["from"] == cid]
        if not files or len(files) > MAX_FILES_PER_FIX:
            continue              # a sweeping change tells us nothing specific

        suspects = []
        for fid in files:
            # the commit that last touched this file strictly before the fix
            for ts, prev in touched.get(fid, []):
                if ts > props["ts"] or prev == cid:
                    continue      # strictly later, or the fix itself; equal is fine --
                                  # rebases and squashes give identical timestamps
                if commits[prev].get("conventional") in NON_CAUSAL_TYPES:
                    continue        # prose/tooling change -- look further back
                gap_days = (props["ts"] - ts) / 86400.0
                if gap_days <= MAX_GAP_DAYS:
                    suspects.append((gap_days, fid, prev))
                break

        suspects.sort(key=lambda s: s[0])     # nearest in time is the best suspect
        for gap_days, fid, prev in suspects[:MAX_SUSPECTS_PER_FIX]:
            key = (cid, prev)
            if key in seen:
                continue
            seen.add(key)
            edges.append({
                "type": "FIXES", "from": cid, "to": prev,
                "props": {
                    "file": fid.removeprefix("file:"),
                    "gapDays": round(gap_days, 1),
                    "confidence": "heuristic",
                    "basis": "revert" if props.get("isRevert") else "conventional-fix",
                },
            })

    referenced = {e["from"] for e in edges} | {e["to"] for e in edges}
    nodes = [n for n in history_facts["nodes"] if n["id"] in referenced]
    return nodes, edges


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/causal.py <history.json> <out.json>")
    with open(sys.argv[1], encoding="utf-8") as fh:
        history = json.load(fh)
    nodes, edges = mine(history)
    write_facts(sys.argv[2], history["source"], nodes, edges, "ingest/causal.py@0.1.0")

    by_basis = {}
    for e in edges:
        b = e["props"]["basis"]
        by_basis[b] = by_basis.get(b, 0) + 1
    print(f"mined {len(edges)} FIXES edges (all heuristic) over {len(nodes)} commits -> {sys.argv[2]}")
    print("  basis:", ", ".join(f"{k}={v}" for k, v in sorted(by_basis.items())))
    if edges:
        med = sorted(e["props"]["gapDays"] for e in edges)[len(edges) // 2]
        print(f"  median gap between suspect and fix: {med} days")
