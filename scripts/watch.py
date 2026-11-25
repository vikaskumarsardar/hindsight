"""Track B — observe real test outcomes and record causality that was measured, not mined.

Track A infers break/fix pairs from commit messages. This watches what actually happens:
run the suite, compare each test's result with the previous run, and when a test goes
green -> red, the commit in the working tree BROKE it; red -> green, that commit FIXED it.

That is a different epistemic class from Track A, so it gets different edge types
(BROKE / FIXED_BY, versus FIXES) and confidence "measured". Keeping them separate is the
point: a reader can tell at a glance whether the graph observed something or guessed it.

Usage:
  python3 -I scripts/watch.py                 # run, diff against last run, emit facts
  python3 -I scripts/watch.py --reset         # forget history and start a new baseline
"""
import hashlib, json, os, subprocess, sys, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
STATE = os.path.join(ROOT, ".hindsight-watch.json")
OUT = os.path.join(ROOT, "out-watch.json")


def current_state():
    """Identify what was actually tested, which is the working tree -- not HEAD.

    Attributing results to HEAD alone produced a self-contradiction: breaking a file,
    observing it, fixing it and observing again recorded the *same* commit as having both
    broken and fixed the test, stamped "measured". Uncommitted work gets its own identity
    so a break and its fix are distinguishable.

    Returns (node_id, sha, label, dirty).
    """
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip() or "unknown"
    diff = subprocess.run(["git", "diff", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, errors="replace").stdout
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                            capture_output=True, text=True, errors="replace").stdout
    if not (diff.strip() or status.strip()):
        return f"commit:{sha}", sha, commit_subject(sha), False
    tree = hashlib.sha1((diff + status).encode("utf-8", "replace")).hexdigest()[:8]
    return (f"worktree:{sha}+{tree}", sha,
            f"uncommitted work on {sha} (tree {tree})", True)


def commit_subject(sha):
    r = subprocess.run(["git", "log", "-1", "--pretty=%s", sha], cwd=ROOT,
                       capture_output=True, text=True)
    return r.stdout.strip() or "(uncommitted working tree)"


def run_suite():
    """Run the project's own tests and return {test_id: 'pass'|'fail'}.

    Run in-process so results are per-test rather than a single exit code -- the whole
    point is knowing *which* test changed state.
    """
    loader = unittest.TestLoader()
    suite = loader.discover(os.path.join(ROOT, "tests"), top_level_dir=ROOT)

    class Collector(unittest.TextTestResult):
        outcomes = {}

        def addSuccess(self, test):
            super().addSuccess(test); Collector.outcomes[test.id()] = "pass"

        def addFailure(self, test, err):
            super().addFailure(test, err); Collector.outcomes[test.id()] = "fail"

        def addError(self, test, err):
            super().addError(test, err); Collector.outcomes[test.id()] = "fail"

        def addSkip(self, test, reason):
            super().addSkip(test, reason)      # skipped tests carry no signal

    Collector.outcomes = {}
    runner = unittest.TextTestRunner(resultclass=Collector, verbosity=0,
                                     stream=open(os.devnull, "w"))
    runner.run(suite)
    return dict(Collector.outcomes)


def load_state():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as fh:
            return json.load(fh)
    return {"runs": [], "last": {}}


def diff_to_facts(prev, now, state):
    """green -> red is a break; red -> green is a fix. Anything else is not news."""
    cid, sha, label, dirty = state
    nodes, edges = {}, []
    # Only a real commit carries real metadata. For uncommitted work, leave ts and
    # conventional unset rather than inventing them -- load.py coalesces, so a blank
    # here can never overwrite the genuine values history.py recorded.
    props = {"sha": sha, "subject": label}
    if not dirty:
        props["ts"] = int(subprocess.run(["git", "log", "-1", "--pretty=%ct", sha], cwd=ROOT,
                                         capture_output=True, text=True).stdout.strip() or 0)
    nodes[cid] = {"kind": "Commit", "id": cid, "props": props}

    for test_id, outcome in now.items():
        before = prev.get(test_id)
        if before == outcome or before is None:
            continue
        tid = f"test:{test_id}"
        nodes[tid] = {"kind": "Test", "id": tid,
                      "props": {"name": test_id.rsplit(".", 1)[-1], "file": test_id}}
        if before == "pass" and outcome == "fail":
            edges.append({"type": "BROKE", "from": cid, "to": tid,
                          "props": {"confidence": "measured", "observedAt": int(time.time())}})
        elif before == "fail" and outcome == "pass":
            edges.append({"type": "FIXED_BY", "from": tid, "to": cid,
                          "props": {"confidence": "measured", "observedAt": int(time.time())}})
    return list(nodes.values()), edges


def main():
    if "--reset" in sys.argv:
        if os.path.exists(STATE):
            os.remove(STATE)
        print("watch: state reset")

    state = load_state()
    st = current_state()
    cid, sha, label, dirty = st
    now = run_suite()
    passed = sum(1 for v in now.values() if v == "pass")
    print(f"watch: {len(now)} tests at {label} — {passed} pass, {len(now) - passed} fail")

    nodes, edges = diff_to_facts(state.get("last", {}), now, st)
    if not state.get("last"):
        print("watch: baseline recorded (no previous run to compare against)")
    for e in edges:
        verb = "BROKE" if e["type"] == "BROKE" else "FIXED"
        tid = e["to"] if e["type"] == "BROKE" else e["from"]
        print(f"  {verb}: {tid.removeprefix('test:')}")

    if edges:
        # Merge rather than overwrite: each run only knows about the transitions it saw,
        # and an observation is evidence. Overwriting would throw away the BROKE edge the
        # moment the fix is observed -- losing exactly the pair that makes the graph useful.
        prev_nodes, prev_edges = {}, []
        if os.path.exists(OUT):
            try:
                old = json.load(open(OUT, encoding="utf-8"))
                prev_nodes = {n["id"]: n for n in old.get("nodes", [])}
                prev_edges = old.get("edges", [])
            except (json.JSONDecodeError, KeyError):
                pass            # a corrupt journal must not stop the run
        merged_nodes = {**prev_nodes, **{n["id"]: n for n in nodes}}
        seen = {(e["type"], e["from"], e["to"], e["props"].get("observedAt")) for e in prev_edges}
        merged_edges = prev_edges + [
            e for e in edges
            if (e["type"], e["from"], e["to"], e["props"].get("observedAt")) not in seen]
        json.dump({"version": 1,
                   "source": {"repo": "hindsight", "commit": sha, "dirty": dirty,
                              "generator": "scripts/watch.py@0.1.0"},
                   "nodes": list(merged_nodes.values()), "edges": merged_edges},
                  open(OUT, "w", encoding="utf-8"), indent=1)
        print(f"watch: +{len(edges)} measured edge(s), {len(merged_edges)} total -> {OUT}")
    else:
        print("watch: no state changes to record")

    state["last"] = now
    state["runs"] = (state.get("runs", []) + [{"sha": cid, "ts": int(time.time()),
                                               "pass": passed, "fail": len(now) - passed}])[-50:]
    json.dump(state, open(STATE, "w", encoding="utf-8"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
