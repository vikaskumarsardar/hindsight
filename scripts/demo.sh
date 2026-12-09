#!/usr/bin/env bash
# Plays the demo end to end so recording needs no typing and no improvisation.
#
#   PACE=1 ./scripts/demo.sh     # normal, ~87 seconds — hit record, then run this
#   PACE=1.2 ./scripts/demo.sh   # ~102s: the recording pace. The rules cap video at 2 min.
#   PACE=0 ./scripts/demo.sh     # no pauses, to check it still works
#   PACE=2 ./scripts/demo.sh     # slower, if you are narrating live
#
# Reads the committed demo-store, so it needs no network and no build.
set -u
cd "$(dirname "$0")/.."
PACE="${PACE:-1}"
PY="python3 -I"

b() { printf '\033[1;36m%s\033[0m\n' "$*"; }     # section banner
d() { printf '\033[2m%s\033[0m\n' "$*"; }        # dim caption
p() { [ "$PACE" = 0 ] || sleep "$(echo "$1 * $PACE" | bc -l)"; }
run() { printf '\033[1;32m$ %s\033[0m\n' "$*"; eval "$@"; }

clear 2>/dev/null || true   # harmless when there is no TTY, e.g. piped output
b "hindsight — a graph that remembers what your code did to you"
d "Relate by Neo4j Hackathon 2026 · theme: Context, Connected"
echo; p 3

b "1. The graph"
d "Built from hono: 31k lines of TypeScript and 1,500 commits of history."
d "It is committed to the repo, so this needs no build and no network."
echo; p 3
run "$PY store/queries.py ./demo-store"
p 5

echo; b "2. What breaks if I change this?"
d "splitPath is eight lines that split a string on '/'."
echo; p 3
# head -22 stops at "tests reaching it": the prior-breakages block this also prints
# is beat 3's subject, and without the cut it pushes the headline off a 24-row screen.
run "$PY store/queries.py ./demo-store splitPath src/utils/url.ts | head -22"
p 10
d "Four hops out it reaches the router, three middlewares and the framework core —"
d "through files that never mention splitPath. Grep cannot find that."
d "Production callers and tests are counted separately: 13 to think about, 120 to catch you."
p 6

echo; b "3. Has this broken before?"
d "Break/fix pairs mined from 1,500 commits."
echo; p 3
run "$PY store/queries.py ./demo-store text src/context.ts 2>/dev/null | tail -8"
p 8
d "Labelled HEURISTIC: git knows a commit said 'fix:', not that one caused the other."
d "When scripts/watch.py sees a test actually go red then green, that edge is MEASURED."
d "The graph never blurs the two."
p 6

echo; b "4. Why you can trust the edges"
d "Not a promise — a build check."
echo; p 3
run "make gate 2>&1 | tail -9"
p 9
d "No LLM may be imported into the ingest path. Every evidence edge must carry a"
d "confidence label, checked in the store. No Relate API may be used unless a test"
d "actually exercises it. Unresolvable calls are dropped, so the numbers are a floor."
p 6

echo; b "5. Point it at your own code"
d "One command builds a project's graph and wires the agent in that project to it:"
echo
printf '\033[1;32m  make link REPO=~/code/your-project STORE=~/.hindsight/stores/your-project\033[0m\n'
echo
d "It writes that project's .mcp.json for you. Shown here against the demo store,"
d "since the path above is an example:"
echo
run "make --no-print-directory mcp-config STORE=./demo-store PROJECT=~/code/your-project"
p 5
d "The store lives outside the repo, so nothing needs to be gitignored."

echo; p 4
b "github.com/vikaskumarsardar/hindsight"
p 3
