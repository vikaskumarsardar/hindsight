"""The graph vocabulary and the facts-file contract, in one place.

Everything here was previously duplicated across the ingesters, the query layer and the
quality gate. That is dangerous rather than merely untidy: the test-suffix list decides
both what becomes a `Test` node at ingest time *and* which callers count as "production"
at query time, so two copies drifting apart would silently skew the headline numbers.

docs/facts-schema.md is the prose version of this file; they must agree.
"""
import json

# Node labels, in load order. Edges are written after all nodes exist.
NODE_LABELS = ("File", "Symbol", "Test", "Commit")

# Endpoint labels are pinned per edge type so a malformed facts file cannot MERGE a node
# of the wrong label into existence.
EDGE_SPEC = {
    "CALLS":      ("Symbol", "Symbol"),
    "DEFINED_IN": ("Symbol", "File"),
    "IMPORTS":    ("File",   "File"),
    "COVERS":     ("Test",   "Symbol"),
    "TOUCHED":    ("Commit", "File"),
    "FIXES":      ("Commit", "Commit"),
    # Measured from observed test runs, a different epistemic class from FIXES, which is
    # mined from commit messages. Separate types keep the two legible.
    "BROKE":      ("Commit", "Test"),
    "FIXED_BY":   ("Test",   "Commit"),
}

# Edge types that carry evidence, and therefore must carry a `confidence` property.
EVIDENCE_EDGES = ("COVERS", "FIXES", "BROKE", "FIXED_BY")

TEST_SUFFIXES = (".test.ts", ".test.tsx", ".test.mts", ".spec.ts", ".spec.tsx", ".spec.mts")

# A test callback is named "<fn> <title>" by parser/parse.mjs. `describe`/`suite` are
# grouping blocks, not tests: counting them inflates test counts and merges a group's
# coverage into a test's. This list is the Python half of a contract whose other half is
# TEST_FNS in parser/parse.mjs -- see docs/facts-schema.md.
TEST_CALLBACK_PREFIXES = ("it ", "test ", "bench ", "fit ", "xit ")


def is_test_callback(name):
    """A named test callback, as opposed to a helper that merely lives in a test file.

    `describe`/`suite` are excluded for the same reason they are excluded from Test
    nodes: they are grouping blocks. Counting them inflates every "N tests will exercise
    it" figure -- by 43 of 140 on hono's splitPath.
    """
    return (name or "").startswith(TEST_CALLBACK_PREFIXES)


def is_test_path(path):
    """True for a test file. Used at ingest time and at query time; they must agree."""
    return any((path or "").endswith(suffix) for suffix in TEST_SUFFIXES)


def write_facts(path, source, nodes, edges, generator):
    """Write a facts file. Four producers emit this envelope; it is defined once."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({
            "version": 1,
            "source": dict(source, generator=generator),
            "nodes": nodes,
            "edges": edges,
        }, fh, indent=1)
