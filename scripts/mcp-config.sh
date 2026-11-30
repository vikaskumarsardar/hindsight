#!/usr/bin/env bash
# Prints the .mcp.json to paste into a project, with every path already absolute.
#
#   ./scripts/mcp-config.sh <store> [project-dir]
#
# Relative paths are the reason this exists. `make graph STORE=./x` resolves ./x against
# the hindsight checkout, because that is where make runs. The MCP server resolves ./x
# against wherever the agent starts it, usually the project root. The same string means
# two different directories, and the failure shows up as a confusing "no such database".
# This resolves both once, here, and hands back a copy-paste answer.
set -eu

HS="$(cd "$(dirname "$0")/.." && pwd)"
STORE_IN="${1:?usage: scripts/mcp-config.sh <store> [project-dir]}"
PROJECT_IN="${2:-$PWD}"

abs() {
  local p="$1"
  case "$p" in
    "~") p="$HOME" ;;
    "~/"*) p="$HOME/${p#\~/}" ;;
  esac
  case "$p" in
    /*) printf '%s' "$p" ;;
    *)  printf '%s' "$(cd "$(dirname "$p")" && pwd)/$(basename "$p")" ;;
  esac
}

STORE="$(abs "$STORE_IN")"
PROJ="$(abs "$PROJECT_IN")"

if [ ! -d "$STORE" ]; then
  {
    echo "note: no store at $STORE yet. Build it first with:"
    echo "      make graph REPO=$PROJ STORE=$STORE"
    echo
  } >&2
fi

cat <<JSON
{
  "mcpServers": {
    "hindsight": {
      "command": "python3",
      "args": ["-I", "$HS/agent/server.py"],
      "env": {
        "HINDSIGHT_STORE": "$STORE",
        "HINDSIGHT_JOURNAL": "$PROJ/.hindsight-outcomes.jsonl"
      }
    }
  }
}
JSON
