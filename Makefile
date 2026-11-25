# Reproducible from a clean checkout:
#   make setup && make target && make graph
#
# REPO/STORE are overridable:  make graph REPO=/path/to/repo STORE=./my-store

TARGETS ?= .targets
REPO    ?= $(TARGETS)/hono
STORE   ?= ./hono-store
# facts files are named after the repo, not the store
NAME    ?= $(notdir $(REPO))
PY      := python3 -I

# A DIRECTORY store, not a single .rl file. Relate allows concurrent read-only readers
# against a directory store but returns "storage locked" for a single file, and the MCP
# server must be able to read while an ingest writes. Measured both ways: VERIFIED.md.

.PHONY: help setup target parse history coverage causal load graph query gate test clean

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/' | expand -t26

setup:    ## install Node and Python dependencies
	npm install
	pip install --target ./pylib "relate-db>=1.2,<2" "mcp>=1.2,<3"

target:   ## clone the demo repo (hono) if it is not already here
	@test -d $(REPO) || (mkdir -p $(TARGETS) && \
		git clone --filter=blob:none --quiet https://github.com/honojs/hono.git $(REPO))
	@echo "target repo: $(REPO)"

parse:    ## extract symbols and calls from REPO
	node parser/parse.mjs $(REPO) out-$(NAME).json

history:  ## mine git history from REPO
	$(PY) ingest/history.py $(REPO) out-$(NAME)-history.json 1500

coverage: ## derive test coverage edges
	$(PY) ingest/coverage.py out-$(NAME).json out-$(NAME)-coverage.json

causal:   ## mine break/fix pairs from conventional commits
	$(PY) ingest/causal.py out-$(NAME)-history.json out-$(NAME)-causal.json

load:     ## load every fact file into STORE
	@set -e; for f in out-$(NAME).json out-$(NAME)-history.json \
	                  out-$(NAME)-coverage.json out-$(NAME)-causal.json; do \
		if [ -f $$f ]; then $(PY) ingest/load.py $$f $(STORE); fi; \
	done

graph: target parse history coverage causal load  ## full pipeline: REPO -> STORE
	@$(PY) store/queries.py $(STORE)

query:    ## blast radius: make query SYM=text FILE=src/context.ts
	$(PY) store/queries.py $(STORE) $(SYM) $(FILE)

test:     ## run the unit tests
	$(PY) tests/test_ingest.py

gate:     ## run the phase-gate deterministic checks
	$(PY) .claude/skills/phase-gate/scripts/gate_checks.py

clean:    ## remove generated facts and stores (not the cloned target)
	rm -f out-*.json
	rm -rf *-store *.rl phase0/store_dir phase0/store.rl phase0/lease.rl
