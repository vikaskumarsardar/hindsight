"""Tests for the deterministic half of the pipeline.

These cover the functions that decide what ends up in the graph. A bug here does not
crash -- it produces a graph that is quietly wrong, which is the failure mode this project
can least afford, so the edge cases matter more than the happy paths.

Run: python3 -I tests/test_ingest.py
"""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "pylib"))

from ingest import causal, coverage, load
from store import queries
import schema


def commit(sha, ts, subject, conventional="", revert=False):
    return {"kind": "Commit", "id": f"commit:{sha}",
            "props": {"sha": sha, "ts": ts, "subject": subject,
                      "conventional": conventional, "isRevert": revert}}


def history(nodes, edges):
    return {"version": 1, "source": {"repo": "t"}, "nodes": nodes, "edges": edges}


DAY = 86400


class CausalMining(unittest.TestCase):
    def test_pairs_fix_with_preceding_commit(self):
        facts = history(
            [commit("aaa", 100 * DAY, "perf: speed up", "perf"),
             commit("bbb", 110 * DAY, "fix: undo breakage", "fix"),
             {"kind": "File", "id": "file:a.ts", "props": {"path": "a.ts"}}],
            [{"type": "TOUCHED", "from": "commit:aaa", "to": "file:a.ts"},
             {"type": "TOUCHED", "from": "commit:bbb", "to": "file:a.ts"}])
        _, edges = causal.mine(facts)
        self.assertEqual(len(edges), 1)
        self.assertEqual((edges[0]["from"], edges[0]["to"]), ("commit:bbb", "commit:aaa"))
        self.assertEqual(edges[0]["props"]["confidence"], "heuristic")
        self.assertEqual(edges[0]["props"]["gapDays"], 10.0)

    def test_skips_non_causal_suspect_and_looks_no_further(self):
        """A docs commit between cause and fix must not steal attribution."""
        facts = history(
            [commit("aaa", 100 * DAY, "perf: speed up", "perf"),
             commit("doc", 105 * DAY, "docs: typo", "docs"),
             commit("bbb", 110 * DAY, "fix: undo breakage", "fix"),
             {"kind": "File", "id": "file:a.ts", "props": {"path": "a.ts"}}],
            [{"type": "TOUCHED", "from": c, "to": "file:a.ts"}
             for c in ("commit:aaa", "commit:doc", "commit:bbb")])
        _, edges = causal.mine(facts)
        self.assertEqual([e["to"] for e in edges], ["commit:aaa"])

    def test_ignores_fix_older_than_the_window(self):
        facts = history(
            [commit("aaa", 0, "perf: old", "perf"),
             commit("bbb", 400 * DAY, "fix: much later", "fix"),
             {"kind": "File", "id": "file:a.ts", "props": {"path": "a.ts"}}],
            [{"type": "TOUCHED", "from": "commit:aaa", "to": "file:a.ts"},
             {"type": "TOUCHED", "from": "commit:bbb", "to": "file:a.ts"}])
        self.assertEqual(causal.mine(facts)[1], [])

    def test_ignores_sweeping_fix(self):
        """A fix touching many files is a refactor; it localises nothing."""
        files = [f"file:f{i}.ts" for i in range(causal.MAX_FILES_PER_FIX + 1)]
        nodes = [commit("aaa", 100 * DAY, "perf: x", "perf"),
                 commit("bbb", 101 * DAY, "fix: sweep", "fix")]
        nodes += [{"kind": "File", "id": f, "props": {"path": f[5:]}} for f in files]
        edges = [{"type": "TOUCHED", "from": "commit:aaa", "to": f} for f in files]
        edges += [{"type": "TOUCHED", "from": "commit:bbb", "to": f} for f in files]
        self.assertEqual(causal.mine(history(nodes, edges))[1], [])

    def test_no_self_pairing(self):
        facts = history(
            [commit("aaa", 100 * DAY, "fix: only commit", "fix"),
             {"kind": "File", "id": "file:a.ts", "props": {"path": "a.ts"}}],
            [{"type": "TOUCHED", "from": "commit:aaa", "to": "file:a.ts"}])
        self.assertEqual(causal.mine(facts)[1], [])

    def test_empty_history(self):
        self.assertEqual(causal.mine(history([], []))[1], [])


class CoverageDerivation(unittest.TestCase):
    """COVERS is per test, not per file, and only named test callbacks count.

    A helper defined in a test file is not a test; attributing coverage to it was the bug
    that made money query #2 answer with fixtures instead of tests.
    """

    def facts(self, edges, extra=()):
        nodes = [
            {"kind": "Symbol", "id": "sym:a.test.ts#it does a thing",
             "props": {"name": "it does a thing", "file": "a.test.ts"}},
            {"kind": "Symbol", "id": "sym:a.test.ts#buildFixture",
             "props": {"name": "buildFixture", "file": "a.test.ts"}},
            {"kind": "Symbol", "id": "sym:b.ts#impl",
             "props": {"name": "impl", "file": "b.ts"}},
            {"kind": "Symbol", "id": "sym:c.test.ts#it does another",
             "props": {"name": "it does another", "file": "c.test.ts"}},
        ] + list(extra)
        return {"version": 1, "source": {"repo": "t"}, "nodes": nodes, "edges": edges}

    def test_named_test_callback_yields_a_test_granular_edge(self):
        f = self.facts([{"type": "CALLS", "from": "sym:a.test.ts#it does a thing",
                         "to": "sym:b.ts#impl"}])
        tests, edges = coverage.static_covers(f)
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["props"]["confidence"], "static")
        self.assertEqual(tests[0]["id"], "test:a.test.ts#does a thing")
        self.assertEqual(tests[0]["props"]["name"], "does a thing")

    def test_helper_in_a_test_file_is_not_a_test(self):
        f = self.facts([{"type": "CALLS", "from": "sym:a.test.ts#buildFixture",
                         "to": "sym:b.ts#impl"}])
        self.assertEqual(coverage.static_covers(f)[1], [])

    def test_ignores_test_to_test_and_source_to_source(self):
        f = self.facts([
            {"type": "CALLS", "from": "sym:a.test.ts#it does a thing",
             "to": "sym:c.test.ts#it does another"},
            {"type": "CALLS", "from": "sym:b.ts#impl", "to": "sym:b.ts#impl"},
        ])
        self.assertEqual(coverage.static_covers(f)[1], [])

    def test_deduplicates_repeated_call_sites(self):
        f = self.facts([{"type": "CALLS", "from": "sym:a.test.ts#it does a thing",
                         "to": "sym:b.ts#impl"}] * 5)
        self.assertEqual(len(coverage.static_covers(f)[1]), 1)

    def test_no_tests_at_all(self):
        f = self.facts([{"type": "CALLS", "from": "sym:b.ts#impl", "to": "sym:b.ts#impl"}])
        self.assertEqual(coverage.static_covers(f), ([], []))


class FactsValidation(unittest.TestCase):
    def test_rejects_dangling_edge(self):
        """A dangling edge would MERGE a phantom node and corrupt every later traversal."""
        facts = {"nodes": [{"kind": "File", "id": "file:a.ts", "props": {}}],
                 "edges": [{"type": "IMPORTS", "from": "file:a.ts", "to": "file:ghost.ts"}]}
        with self.assertRaises(SystemExit) as cm:
            load.validate(facts)
        self.assertIn("missing endpoint", str(cm.exception))

    def test_rejects_unknown_edge_type(self):
        facts = {"nodes": [{"kind": "File", "id": "file:a.ts", "props": {}}],
                 "edges": [{"type": "HAUNTS", "from": "file:a.ts", "to": "file:a.ts"}]}
        with self.assertRaises(SystemExit) as cm:
            load.validate(facts)
        self.assertIn("unknown edge type", str(cm.exception))

    def test_rejects_wrong_endpoint_labels(self):
        """A label mismatch matches nothing at write time and is silently dropped,
        while the summary still counts it as written. Catch it before the write."""
        facts = {"nodes": [{"kind": "Test", "id": "test:a.test.ts#x", "props": {}},
                           {"kind": "File", "id": "file:b.ts", "props": {}}],
                 "edges": [{"type": "COVERS", "from": "test:a.test.ts#x", "to": "file:b.ts"}]}
        with self.assertRaises(SystemExit) as cm:
            load.validate(facts)
        self.assertIn("wrong endpoint labels", str(cm.exception))

    def test_accepts_clean_facts(self):
        facts = {"nodes": [{"kind": "File", "id": "file:a.ts", "props": {}},
                           {"kind": "File", "id": "file:b.ts", "props": {}}],
                 "edges": [{"type": "IMPORTS", "from": "file:a.ts", "to": "file:b.ts"}]}
        self.assertEqual(load.validate(facts), 2)

    def test_batches_cover_every_row_including_the_partial_last_one(self):
        rows = list(range(load.BATCH + 7))
        out = [r for b in load.batches(rows) for r in b]
        self.assertEqual(out, rows)


class ConfidenceIsStickyWhenMeasured(unittest.TestCase):
    """An observation must never be overwritten by an inference.

    The first attempt at this guard was a no-op: `SET e += map` followed by a CASE on
    e.confidence reads the value += just wrote, because Cypher SET clauses execute in
    order. This test exercises the real loader against a real store.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = os.path.join(self.dir, "s")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def facts(self, confidence):
        return {"version": 1, "source": {"repo": "t", "commit": "deadbee"},
                "nodes": [{"kind": "Test", "id": "test:a#x", "props": {"name": "x", "file": "a"}},
                          {"kind": "Symbol", "id": "sym:b#f",
                           "props": {"name": "f", "file": "b", "line": 1}}],
                "edges": [{"type": "COVERS", "from": "test:a#x", "to": "sym:b#f",
                           "props": {"confidence": confidence}}]}

    def stored_confidence(self):
        import relate
        conn = relate.connect(self.store, read_only=True)
        try:
            return conn.execute(
                "MATCH ()-[e:COVERS]->() RETURN e.confidence AS c").single()["c"]
        finally:
            conn.close()

    def test_static_load_does_not_downgrade_a_measured_edge(self):
        for conf in ("measured", "static"):
            path = os.path.join(self.dir, f"{conf}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self.facts(conf), fh)
            load.load(path, self.store)
        self.assertEqual(self.stored_confidence(), "measured")

    def test_measured_load_does_upgrade_a_static_edge(self):
        for conf in ("static", "measured"):
            path = os.path.join(self.dir, f"{conf}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self.facts(conf), fh)
            load.load(path, self.store)
        self.assertEqual(self.stored_confidence(), "measured")


class CallerSplit(unittest.TestCase):
    """The headline "N production callers - M tests will exercise it" split.

    Production callers are what a human must think about; test callers are what will
    catch them. Mixing the two buries the first in the second, so the predicate behind
    the split is worth pinning.
    """

    def row(self, file, name="f"):
        return {"id": f"sym:{file}#{name}@1", "name": name, "file": file,
                "line": 1, "hops": 1}

    def test_splits_production_tests_and_helpers(self):
        rows = [self.row("src/a.ts"),
                self.row("src/c.mts"),
                self.row("src/a.test.ts", "it does a thing"),
                self.row("src/b.spec.tsx", "test another thing"),
                self.row("src/a.test.ts", "describe a group"),
                self.row("src/a.test.ts", "buildFixture")]
        prod, tests, helpers = queries.split_callers(rows)
        self.assertEqual([r["file"] for r in prod], ["src/a.ts", "src/c.mts"])
        self.assertEqual([r["name"] for r in tests],
                         ["it does a thing", "test another thing"])
        # a describe block and a fixture builder are neither production nor tests;
        # counting them as tests inflated the headline figure.
        self.assertEqual(sorted(r["name"] for r in helpers),
                         ["buildFixture", "describe a group"])

    def test_depth_must_be_bounded(self):
        """depth=0 compiles to *1..0, matches nothing, and reads as "nothing breaks"."""
        for bad in (0, -1, 999):
            with self.assertRaises(ValueError):
                queries._depth(bad)
        self.assertEqual(queries._depth(4), 4)
        self.assertEqual(queries._depth(queries.MAX_DEPTH), queries.MAX_DEPTH)

    def test_every_suffix_the_ingester_uses_is_recognised_at_query_time(self):
        """These two layers must agree: ingest decides what becomes a Test node, the
        query layer decides what counts as production. One shared list, one test."""
        for suffix in schema.TEST_SUFFIXES:
            self.assertTrue(schema.is_test_path("src/thing" + suffix), suffix)
        self.assertFalse(schema.is_test_path("src/testing.ts"))   # not a test file
        self.assertFalse(schema.is_test_path("src/contest.ts"))
        self.assertFalse(schema.is_test_path(""))
        self.assertFalse(schema.is_test_path(None))


class WatchStateMachine(unittest.TestCase):
    """scripts/watch.py produces the only `measured` edges in the graph."""

    def setUp(self):
        sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
        import watch
        self.watch = watch
        self.state = ("worktree:abc+1111", "abc", "uncommitted work on abc", True)

    def facts(self, prev, now):
        return self.watch.diff_to_facts(prev, now, self.state)

    def test_green_to_red_is_a_break(self):
        _, edges = self.facts({"t.a": "pass"}, {"t.a": "fail"})
        self.assertEqual([e["type"] for e in edges], ["BROKE"])
        self.assertEqual(edges[0]["props"]["confidence"], "measured")

    def test_red_to_green_is_a_fix(self):
        _, edges = self.facts({"t.a": "fail"}, {"t.a": "pass"})
        self.assertEqual([e["type"] for e in edges], ["FIXED_BY"])

    def test_unchanged_results_record_nothing(self):
        for state in ("pass", "fail"):
            self.assertEqual(self.facts({"t.a": state}, {"t.a": state})[1], [])

    def test_a_newly_added_test_is_not_a_break(self):
        """A test that did not exist before has no previous state to differ from.
        Treating its first red as a break would blame the commit that introduced it."""
        self.assertEqual(self.facts({}, {"t.new": "fail"})[1], [])

    def test_a_deleted_test_records_nothing(self):
        self.assertEqual(self.facts({"t.gone": "pass"}, {})[1], [])

    def test_empty_suite_records_nothing(self):
        self.assertEqual(self.facts({}, {})[1], [])

    def test_uncommitted_work_omits_invented_commit_metadata(self):
        """A dirty tree has no author timestamp. Inventing one would clobber the real
        value history.py recorded for that sha, and prior_breakages orders by it."""
        nodes, _ = self.facts({"t.a": "pass"}, {"t.a": "fail"})
        commit = next(n for n in nodes if n["kind"] == "Commit")
        self.assertNotIn("ts", commit["props"])
        self.assertNotIn("conventional", commit["props"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
