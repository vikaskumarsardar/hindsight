# Reproducible from a clean checkout:
#   make setup && make target && make graph
#
# REPO/STORE are overridable:  make graph REPO=/path/to/repo STORE=./my-store

EMPTY   :=
SPACE   := $(EMPTY) $(EMPTY)
TARGETS ?= .targets
REPO    ?= $(TARGETS)/hono
STORE   ?= ./hono-store
# facts files are named after the repo, not the store
NAME    ?= $(subst $(SPACE),_,$(notdir $(REPO)))
PY      := python3 -I

# A DIRECTORY store, not a single .rl file. Relate allows concurrent read-only readers
# against a directory store but returns "storage locked" for a single file, and the MCP
# server must be able to read while an ingest writes. Measured both ways: VERIFIED.md.

.PHONY: help setup target parse history coverage causal load rebuild graph query watch inspect demo record render-demo link mcp-config gate test clean

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/' | expand -t26

setup:    ## install Node and Python dependencies
	npm install
	pip install --target ./pylib "relate-db>=1.2,<2" "mcp>=1.2,<3"

target:   ## clone the demo repo (hono) if it is not already here
	@test -d "$(REPO)" || (mkdir -p "$(TARGETS)" && \
		git clone --filter=blob:none --quiet https://github.com/honojs/hono.git "$(REPO)")
	@echo "target repo: $(REPO)"

parse:    ## extract symbols and calls from REPO
	node parser/parse.mjs "$(REPO)" "out-$(NAME).json"

history:  ## mine git history from REPO
	$(PY) ingest/history.py "$(REPO)" "out-$(NAME)-history.json" 1500

coverage: ## derive test coverage edges
	$(PY) ingest/coverage.py "out-$(NAME).json" "out-$(NAME)-coverage.json"

causal:   ## mine break/fix pairs from conventional commits
	$(PY) ingest/causal.py "out-$(NAME)-history.json" "out-$(NAME)-causal.json"

load:     ## load every fact file into STORE (merge; does not remove stale nodes)
	@set -e; for f in out-$(NAME).json out-$(NAME)-history.json \
	                  out-$(NAME)-coverage.json out-$(NAME)-causal.json; do \
		if [ -f "$$f" ]; then $(PY) ingest/load.py "$$f" "$(STORE)"; fi; \
	done

# A rebuild, not a merge. Symbol ids embed the declaration line, so re-ingesting a repo
# after any edit would otherwise leave the old nodes behind alongside the new ones --
# ghost symbols that still answer queries. Building into a scratch store and swapping
# keeps an already-connected reader alive on the old directory until it reconnects.
rebuild:  ## load into a scratch store and swap it in atomically
	@rm -rf "$(STORE).new"
	@set -e; for f in out-$(NAME).json out-$(NAME)-history.json \
	                  out-$(NAME)-coverage.json out-$(NAME)-causal.json; do \
		if [ -f "$$f" ]; then $(PY) ingest/load.py "$$f" "$(STORE).new"; fi; \
	done
	@rm -rf "$(STORE).old"
	@if [ -e "$(STORE)" ]; then mv "$(STORE)" "$(STORE).old"; fi
	@mv "$(STORE).new" "$(STORE)"
	@rm -rf "$(STORE).old"
	@echo "swapped in a freshly built $(STORE)"

graph: target parse history coverage causal rebuild  ## full pipeline: REPO -> STORE
	@$(PY) store/queries.py "$(STORE)"

query:    ## blast radius: make query SYM=text FILE=src/context.ts
	$(PY) store/queries.py "$(STORE)" $(SYM) $(FILE)

test:     ## run the unit tests
	$(PY) tests/test_ingest.py

watch:    ## run the suite, record measured BROKE/FIXED_BY, load them into STORE
	-$(PY) scripts/watch.py
	@if [ -f out-watch.json ]; then $(PY) ingest/load.py out-watch.json "$(STORE)"; fi

link:     ## one-shot setup: build a project's graph AND write its .mcp.json
	@test -n "$(REPO)" || (echo "usage: make link REPO=~/code/x STORE=~/.hindsight/stores/x" >&2; exit 1)
	@$(MAKE) --no-print-directory graph REPO="$(REPO)" STORE="$(STORE)"
	@./scripts/mcp-config.sh "$(STORE)" "$(REPO)" > "$(REPO)/.mcp.json"
	@echo
	@echo "wrote $(REPO)/.mcp.json — restart your agent in $(REPO)"

mcp-config: ## print .mcp.json for a project: make mcp-config STORE=... PROJECT=...
	@./scripts/mcp-config.sh "$(STORE)" "$(if $(PROJECT),$(PROJECT),$(REPO))"

render-demo: ## render the demo to a video without capturing the screen (any display server)
	$(PY) scripts/render-demo.py $(if $(OUT),$(OUT),$(HOME)/Videos/hindsight-demo.mp4)

record:   ## screen-record the demo (X11 only; on Wayland use OBS or render-demo)
	@./scripts/record.sh "$(if $(OUT),$(OUT),$(HOME)/Videos/hindsight-demo.mp4)"

demo:     ## play the recorded demo end to end (PACE=0 to check it, PACE=2 to narrate)
	@./scripts/demo.sh

gate:     ## run the phase-gate deterministic checks
	$(PY) .claude/skills/phase-gate/scripts/gate_checks.py

clean:    ## remove generated facts and stores (keeps demo-store and .targets)
	rm -f out-*.json
	rm -rf hono-store *-store.new *-store.old *.rl phase0/store_dir phase0/store.rl \
	       phase0/lease.rl phase0/lockcheck.rl

inspect:  ## query the committed demo store without building anything
	$(PY) store/queries.py ./demo-store $(SYM) $(FILE)
