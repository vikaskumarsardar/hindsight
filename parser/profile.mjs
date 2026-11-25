// Profiles candidate repos for Target A. Measures rather than trusting reputation.
import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, statSync, readFileSync } from "node:fs";
import { join, extname } from "node:path";

const sh = (cmd, args, cwd) => {
  try { return execFileSync(cmd, args, { cwd, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }); }
  catch { return ""; }
};

function walk(dir, out = []) {
  let entries;
  try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    if (e.name === "node_modules" || e.name === ".git" || e.name === "dist") continue;
    const p = join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

export function profile(repo) {
  const files = walk(repo);
  const ts = files.filter(f => [".ts", ".tsx", ".mts"].includes(extname(f)) && !f.endsWith(".d.ts"));
  const tests = ts.filter(f => /\.(test|spec)\.[cm]?tsx?$/.test(f));
  const src = ts.filter(f => !tests.includes(f));
  const loc = src.reduce((n, f) => {
    try { return n + readFileSync(f, "utf8").split("\n").length; } catch { return n; }
  }, 0);

  const log = sh("git", ["log", "--pretty=%s", "-n", "800"], repo).split("\n").filter(Boolean);
  const conv = log.filter(s => /^(feat|fix|refactor|perf|chore|docs|test|build|ci)(\(.+\))?!?:/.test(s));
  const fixes = log.filter(s => /^fix(\(.+\))?!?:/.test(s));
  const reverts = log.filter(s => /^revert/i.test(s));
  const total = parseInt(sh("git", ["rev-list", "--count", "HEAD"], repo).trim() || "0", 10);

  const pkgPath = join(repo, "package.json");
  let cov = "none", pkg = {};
  if (existsSync(pkgPath)) {
    try { pkg = JSON.parse(readFileSync(pkgPath, "utf8")); } catch {}
    const dev = { ...(pkg.devDependencies || {}), ...(pkg.dependencies || {}) };
    cov = ["vitest", "jest", "c8", "nyc"].filter(k => dev[k]).join("+") || "none";
  }

  return {
    name: pkg.name || repo.split("/").pop(),
    srcFiles: src.length,
    testFiles: tests.length,
    srcLoc: loc,
    commits: total,
    convRatio: log.length ? +(conv.length / log.length).toFixed(2) : 0,
    fixCommits: fixes.length,
    reverts: reverts.length,
    tsconfig: existsSync(join(repo, "tsconfig.json")),
    coverageTool: cov,
    monorepo: existsSync(join(repo, "packages")) || Array.isArray(pkg.workspaces),
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const rows = process.argv.slice(2).map(profile);
  const cols = ["name", "srcFiles", "testFiles", "srcLoc", "commits", "convRatio",
                "fixCommits", "reverts", "tsconfig", "coverageTool", "monorepo"];
  console.log(cols.join("\t"));
  for (const r of rows) console.log(cols.map(c => String(r[c])).join("\t"));
}
