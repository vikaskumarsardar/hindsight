"""Mine git history into Commit nodes and TOUCHED edges.

Emits the same facts shape the parser does, so ingest/load.py handles both and MERGE
keeps repeated runs idempotent.

TOUCHED links a commit to a **File**, not to a Symbol. Git records changed files and line
ranges; symbol line numbers in our graph come from HEAD. For any commit older than a few
days those ranges have drifted, so a Commit->Symbol edge would be a guess dressed as a
measurement. Symbol-level attribution is derived at query time through the file, which is
honest about what git actually knows.
"""
import os, re, subprocess, sys

_ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, _ROOT)
from schema import write_facts

CONVENTIONAL = re.compile(
    r"^(?P<type>feat|fix|refactor|perf|chore|docs|test|build|ci|style|revert)"
    r"(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s*(?P<desc>.*)$", re.I)
REVERT = re.compile(r"^revert[\s:\"']", re.I)
CODE_EXT = (".ts", ".tsx", ".mts")
SEP = "\x1e"


def git(repo, *args):
    """Run git, and by default fail loudly.

    The old version ignored the exit status, so pointing this at a directory that is not
    a git repository produced a valid-looking facts file with zero commits and exit 0 --
    a mistyped path became a silently empty graph layer.

    `-c core.quotePath=false` matters too: with git's default, a path containing
    non-ASCII is emitted quoted and octal-escaped ("src/caf\303\251.ts"), which does not
    end in .ts, so every commit touching that file silently disappeared.
    """
    r = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo,
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {repo}: "
                         f"{r.stderr.strip()[:200] or 'exit ' + str(r.returncode)}")
    return r.stdout


def path_prefix(repo):
    """How far `repo` sits below its git root.

    `git log` reports paths from the repository root while the parser reports them from
    `repo`. Pointing hindsight at a package inside a monorepo therefore produced two File
    nodes for one physical file -- `file:src/x.ts` from the parser and
    `file:packages/core/src/x.ts` from history -- so TOUCHED edges landed on an orphan and
    prior_breakages was silently always empty.
    """
    return git(repo, "rev-parse", "--show-prefix").strip()


def mine(repo, limit=1500):
    # --name-only, not --numstat: numstat needs blob contents, which on a partial
    # (--filter=blob:none) clone triggers a network fetch per commit and takes minutes.
    # Tree data is already local, and the added/deleted line counts were never used.
    prefix = path_prefix(repo)
    raw = git(repo, "log", f"-n{limit}", "--name-only", "--no-merges",
              f"--pretty=format:{SEP}%h|%ct|%s")
    nodes, edges, seen_files = [], [], set()

    for block in raw.split(SEP):
        block = block.strip("\n")
        if not block:
            continue
        head, _, rest = block.partition("\n")
        try:
            sha, ts, subject = head.split("|", 2)
        except ValueError:
            continue

        m = CONVENTIONAL.match(subject)
        nodes.append({
            "kind": "Commit", "id": f"commit:{sha}",
            "props": {
                "sha": sha, "ts": int(ts), "subject": subject[:300],
                "conventional": (m.group("type").lower() if m else ""),
                "isRevert": bool(REVERT.match(subject)) or (m is not None and m.group("type").lower() == "revert"),
            },
        })

        for line in rest.split("\n"):
            path = line.strip()
            if not path or not path.endswith(CODE_EXT):
                continue          # not code we model
            if prefix:
                if not path.startswith(prefix):
                    continue      # outside the sub-directory being graphed
                path = path[len(prefix):]       # re-root onto the parser's frame
            fid = f"file:{path}"
            if fid not in seen_files:
                seen_files.add(fid)
                nodes.append({"kind": "File", "id": fid, "props": {"path": path}})
            edges.append({"type": "TOUCHED", "from": f"commit:{sha}", "to": fid})

    return nodes, edges


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python3 ingest/history.py <repo> <out.json> [limit]")
    repo, out = sys.argv[1], sys.argv[2]
    limit = int(sys.argv[3]) if len(sys.argv) > 3 else 1500

    nodes, edges = mine(repo, limit)
    commits = [n for n in nodes if n["kind"] == "Commit"]
    write_facts(out, {
        "repo": os.path.basename(os.path.abspath(repo)), "path": os.path.abspath(repo),
        "commit": git(repo, "rev-parse", "--short", "HEAD").strip(),
    }, nodes, edges, "ingest/history.py@0.1.0")

    by_type = {}
    for c in commits:
        t = c["props"]["conventional"] or "(none)"
        by_type[t] = by_type.get(t, 0) + 1
    top = sorted(by_type.items(), key=lambda kv: -kv[1])[:6]
    print(f"mined {len(commits)} commits, {len(edges)} TOUCHED edges -> {out}")
    print("  conventional types:", ", ".join(f"{k}={v}" for k, v in top))
    print(f"  fix commits: {by_type.get('fix', 0)}   reverts: {sum(1 for c in commits if c['props']['isRevert'])}")
