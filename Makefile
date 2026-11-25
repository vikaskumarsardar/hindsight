# One command per step, so a judge (or you, at midnight on Dec 9) does not have to
# remember argument order. REPO and STORE are overridable:
#   make graph REPO=/path/to/repo STORE=./myrepo.rl

REPO  ?= /tmp/claude-1000/-home-user-Desktop-hackathons/87a6a679-5481-4933-9ef4-eed84333df01/scratchpad/targets/hono
STORE ?= ./hono.rl
NAME  ?= $(notdir $(basename $(STORE)))
PY    := python3 -I

.PHONY: help setup parse history coverage load graph query clean gate

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/' | expand -t24

setup:   ## install Node and Python dependencies
	npm install
	pip install --target ./pylib relate-db

parse:   ## extract symbols and calls from REPO
	node parser/parse.mjs $(REPO) out-$(NAME).json

history: ## mine git history from REPO
	$(PY) ingest/history.py $(REPO) out-$(NAME)-history.json 1500

coverage: ## derive test coverage edges
	$(PY) ingest/coverage.py out-$(NAME).json out-$(NAME)-coverage.json

load:    ## load all fact files into STORE
	@for f in out-$(NAME).json out-$(NAME)-history.json out-$(NAME)-coverage.json; do \
		[ -f $$f ] && $(PY) ingest/load.py $$f $(STORE); \
	done

graph: parse history coverage load  ## full pipeline: REPO -> STORE
	@$(PY) store/queries.py $(STORE)

query:   ## blast radius: make query SYM=text FILE=src/context.ts
	$(PY) store/queries.py $(STORE) $(SYM) $(FILE)

gate:    ## run the phase-gate deterministic checks
	$(PY) .claude/skills/phase-gate/scripts/gate_checks.py

clean:   ## remove generated facts and stores
	rm -f out-*.json *.rl
	rm -rf phase0/store_dir phase0/store.rl phase0/lease.rl
