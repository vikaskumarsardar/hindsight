// Extracts File/Symbol nodes and CALLS/DEFINED_IN/IMPORTS edges from a TypeScript repo.
//
// CALLS edges resolve forward from each call site through ts-morph's symbol table to a
// declaration. That is why these edges can be trusted: two functions sharing a name in
// different files resolve to different nodes, and a call we cannot resolve is dropped
// rather than guessed. A missing edge is recoverable; a wrong one silently corrupts every
// blast-radius answer built on it.
import { Project, SyntaxKind, Node } from "ts-morph";
import { execFileSync } from "node:child_process";
import { writeFileSync, existsSync, readFileSync } from "node:fs";
import { relative, join, posix, sep } from "node:path";

const DECL_KINDS = new Set([
  SyntaxKind.FunctionDeclaration,
  SyntaxKind.MethodDeclaration,
  SyntaxKind.ClassDeclaration,
  SyntaxKind.FunctionExpression,
  SyntaxKind.ArrowFunction,
  SyntaxKind.GetAccessor,
  SyntaxKind.SetAccessor,
]);

// Vitest/Jest/Mocha register tests as `it("title", () => {...})`. The callback is
// anonymous, so without this every call made *inside a test body* has no owning symbol
// and is dropped -- which meant COVERS described top-level fixtures rather than tests.
const TEST_FNS = new Set(["it", "test", "describe", "bench", "suite", "fit", "xit"]);

/** If this function is a test callback, the test's title names it. */
function testCallbackName(node) {
  const call = node.getParent();
  if (!call || !Node.isCallExpression(call)) return null;
  const callee = call.getExpression().getText().split(".")[0];
  if (!TEST_FNS.has(callee)) return null;
  const first = call.getArguments()[0];
  if (!first || !Node.isStringLiteral(first)) return null;
  const title = first.getLiteralValue().trim();
  return title ? `${callee} ${title}` : null;
}

const toPosix = (p) => p.split(sep).join(posix.sep);
const fileId = (p) => `file:${toPosix(p)}`;
// The declaration's start line is part of its identity. Without it, two declarations
// sharing a (file, name) merged into one node and the survivor inherited the other's
// outgoing calls -- a wrong edge, which this project treats as worse than a missing one.
// Measured on hono before the fix: 703 ids held more than one declaration, one of them 179.
const symId = (p, name, line) => `sym:${toPosix(p)}#${name}@${line}`;

/**
 * The line that identifies a declaration. For a function expression or arrow bound to a
 * variable, that is the VARIABLE's line, not the function's -- they differ whenever the
 * initializer wraps onto the next line (`export const f =\n  (x) => ...`, which is what
 * Prettier does to long signatures). Keying on the function's line split one symbol into
 * two: callers attached to the variable, callees to the arrow, and the chain was severed.
 */
function declLine(node) {
  if (Node.isArrowFunction(node) || Node.isFunctionExpression(node)) {
    const varDecl = node.getFirstAncestorByKind(SyntaxKind.VariableDeclaration);
    if (varDecl && !testCallbackName(node)) return varDecl.getStartLineNumber();
  }
  return node.getStartLineNumber();
}

/** Name a declaration the way a human would refer to it; null when it has no stable name. */
function declName(node) {
  if (Node.isVariableDeclaration(node)) return node.getName();
  if (Node.isPropertySignature(node) || Node.isPropertyDeclaration(node)) return node.getName();
  if (Node.isMethodSignature(node)) return node.getName();
  if (typeof node.getName === "function") {
    const n = node.getName();
    if (n) return n;
  }
  // A test callback is named by its title.
  const asTest = testCallbackName(node);
  if (asTest) return asTest;
  // An arrow/function expression assigned to a variable takes the variable's name.
  const varDecl = node.getFirstAncestorByKind(SyntaxKind.VariableDeclaration);
  if (varDecl) return varDecl.getName();
  return null;
}

/**
 * Finding 11: `isExported` does not exist on ArrowFunction, so the old ternary reported
 * false for `export const f = () => {}` -- the dominant TS idiom. Walk to the statement
 * that actually carries the modifier.
 */
function isExportedDecl(decl) {
  try {
    if (typeof decl.isExported === "function" && decl.isExported()) return true;
    const stmt = decl.getFirstAncestorByKind(SyntaxKind.VariableStatement);
    if (stmt && typeof stmt.isExported === "function") return stmt.isExported();
  } catch { /* some nodes have neither */ }
  return false;
}

/**
 * Kinds that may be the TARGET of a CALLS edge. Finding 6: resolution also lands on
 * parameters, binding elements and type members, and minting Symbol nodes for those put
 * 235 non-definitions (14% of all symbols) into the graph -- so "what breaks if I change
 * `next`?" would traverse a callback parameter. They also shared the `sym:<file>#<name>`
 * namespace with real definitions, silently merging a parameter with a function of the
 * same name. Anything not a definition is dropped, per this file's own rule.
 */
const TARGET_KINDS = new Set([
  SyntaxKind.FunctionDeclaration,
  SyntaxKind.MethodDeclaration,
  SyntaxKind.ClassDeclaration,
  SyntaxKind.FunctionExpression,
  SyntaxKind.ArrowFunction,
  SyntaxKind.GetAccessor,
  SyntaxKind.SetAccessor,
  SyntaxKind.VariableDeclaration,
  SyntaxKind.PropertyDeclaration,
]);

/** The named declaration that encloses a node — the "from" end of a CALLS edge. */
function enclosingDecl(node) {
  for (let cur = node.getParent(); cur; cur = cur.getParent()) {
    if (DECL_KINDS.has(cur.getKind())) {
      const name = declName(cur);
      if (name) return { node: cur, name };
    }
  }
  return null;
}

/**
 * Load a project's files. Real compiler options matter enormously: with a proper tsconfig
 * the checker resolves imports and types, and without one roughly half of all call sites
 * fail to resolve at all. Many repos use a solution-style root config (`"files": []` plus
 * references), so follow those references before giving up and globbing.
 */
function loadProject(repoPath) {
  const tryConfig = (cfgPath) => {
    try {
      const proj = new Project({ tsConfigFilePath: cfgPath, skipAddingFilesFromTsConfig: false });
      const n = proj.getSourceFiles().filter(f => !f.getFilePath().endsWith(".d.ts")).length;
      return n > 0 ? { project: proj, count: n } : null;
    } catch { return null; }
  };

  const root = join(repoPath, "tsconfig.json");
  if (existsSync(root)) {
    const direct = tryConfig(root);
    if (direct) return { project: direct.project, via: "tsconfig.json" };

    // Solution-style: pick whichever referenced project contributes the most files.
    try {
      const raw = readFileSync(root, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
      const refs = (JSON.parse(raw).references || []).map(r => r.path);
      let best = null, bestPath = null;
      for (const ref of refs) {
        const cand = ref.endsWith(".json") ? join(repoPath, ref) : join(repoPath, ref, "tsconfig.json");
        if (!existsSync(cand)) continue;
        const got = tryConfig(cand);
        if (got && (!best || got.count > best.count)) { best = got; bestPath = ref; }
      }
      if (best) return { project: best.project, via: `references:${bestPath}` };
    } catch { /* fall through to glob */ }
  }

  const project = new Project({
    compilerOptions: { allowJs: false, target: 99, module: 99, moduleResolution: 2 },
  });
  // Note: when several referenced projects exist, the one contributing the most files
  // wins -- which is usually the *spec* config. That is deliberate: test files must be in
  // the graph for COVERS to exist at all. Do not "fix" this to prefer the build config.
  project.addSourceFilesAtPaths([
    `${repoPath}/**/*.{ts,tsx,mts}`,
    `!${repoPath}/**/node_modules/**`,
    `!${repoPath}/**/dist/**`,
    `!${repoPath}/**/*.d.ts`,
  ]);
  return { project, via: "glob" };
}

export function parseRepo(repoPath, { limit = 0 } = {}) {
  // Check this first: the old code ran rev-parse *after* the whole parse, so a mistyped
  // path cost minutes before failing.
  // History is optional: the symbol and call layers need none of it. Only the Commit
  // and TOUCHED layers do, and ingest/history.py reports that separately.
  let commit = "no-git";
  try {
    commit = execFileSync("git", ["rev-parse", "--short", "HEAD"],
                          { cwd: repoPath, encoding: "utf8",
                            stdio: ["ignore", "pipe", "ignore"] }).trim() || "no-git";
  } catch {
    console.warn(`note: ${repoPath} is not a git repository — `
      + "parsing symbols and calls only; Commit/TOUCHED/FIXES layers will be empty");
  }

  const { project, via } = loadProject(repoPath);
  if (project.getSourceFiles().length === 0)
    throw new Error(`no TypeScript source files found under ${repoPath}`);

  let sourceFiles = project.getSourceFiles()
    .filter(sf => !sf.getFilePath().includes("/node_modules/"))
    .filter(sf => !sf.getFilePath().endsWith(".d.ts"));
  if (limit) sourceFiles = sourceFiles.slice(0, limit);

  const inRepo = new Set(sourceFiles.map(sf => sf.getFilePath()));
  const nodes = new Map();   // id -> node
  const edges = new Set();   // type \u0000 from \u0000 to
  const stats = { callSites: 0, noEnclosing: 0, unresolved: 0, external: 0,
                  notADefinition: 0, resolved: 0 };

  const addNode = (n) => { if (!nodes.has(n.id)) nodes.set(n.id, n); };
  // NUL cannot appear in a path or identifier, unlike "|" which a quoted member name
  // ("a|b"() {}) or a POSIX path can contain -- splitting on that truncated the target.
  // Self-edges are dropped: direct recursion is real but adds no blast-radius information.
  const addEdge = (type, from, to) => { if (from !== to) edges.add([type, from, to].join("\u0000")); };

  const rp = (abs) => toPosix(relative(repoPath, abs));

  // Pass 1 — declarations. Build the symbol table before resolving any call.
  for (const sf of sourceFiles) {
    const path = rp(sf.getFilePath());
    addNode({ kind: "File", id: fileId(path),
              props: { path, loc: sf.getEndLineNumber() } });

    for (const kind of DECL_KINDS) {
      for (const decl of sf.getDescendantsOfKind(kind)) {
        const name = declName(decl);
        if (!name) continue;                       // anonymous callbacks are not symbols
        const id = symId(path, name, declLine(decl));
        addNode({
          kind: "Symbol", id,
          props: {
            name, file: path,
            line: declLine(decl),
            exported: isExportedDecl(decl),
            kindOf: decl.getKindName(),
          },
        });
        addEdge("DEFINED_IN", id, fileId(path));
      }
    }
  }

  // Pass 2 — imports and calls, resolved through the type checker.
  for (const sf of sourceFiles) {
    const path = rp(sf.getFilePath());

    for (const imp of sf.getImportDeclarations()) {
      const target = imp.getModuleSpecifierSourceFile();
      if (!target || !inRepo.has(target.getFilePath())) continue;   // external dep
      addEdge("IMPORTS", fileId(path), fileId(rp(target.getFilePath())));
    }

    for (const call of sf.getDescendantsOfKind(SyntaxKind.CallExpression)) {
      stats.callSites++;
      const caller = enclosingDecl(call);
      if (!caller) { stats.noEnclosing++; continue; }   // top-level call, no owning symbol

      const expr = call.getExpression();
      let symbol;
      try { symbol = expr.getSymbol() ?? expr.getType().getSymbol(); }
      catch { stats.unresolved++; continue; }
      if (!symbol) { stats.unresolved++; continue; }  // unresolvable — drop, never guess
      // Follow re-exports to the original declaration. Without this a symbol imported
      // through a barrel file becomes its own node, splitting one function's callers
      // across several nodes and quietly understating every blast radius.
      try { symbol = symbol.getAliasedSymbol() ?? symbol; } catch { /* not an alias */ }

      // One call site falls in exactly one bucket, whatever its symbol's declaration
      // count: counting per declaration made an overloaded target inflate the totals
      // past 100% of call sites.
      let siteResolved = false, siteExternal = false, siteNotDefn = false;
      for (const decl of symbol.getDeclarations()) {
        const declFile = decl.getSourceFile().getFilePath();
        if (!inRepo.has(declFile)) { siteExternal = true; continue; }   // into a dependency
        if (!TARGET_KINDS.has(decl.getKind())) {
          siteNotDefn = true; continue;              // parameter/type member, not a definition
        }
        const targetName = declName(decl);
        if (!targetName) continue;
        const targetPath = rp(declFile);
        const targetId = symId(targetPath, targetName, declLine(decl));
        if (!nodes.has(targetId)) {
          addNode({
            kind: "Symbol", id: targetId,
            props: {
              name: targetName, file: targetPath,
              line: declLine(decl),
              exported: isExportedDecl(decl),
              kindOf: decl.getKindName(),
            },
          });
          addEdge("DEFINED_IN", targetId, fileId(targetPath));
        }
        siteResolved = true;
        addEdge("CALLS", symId(path, caller.name, declLine(caller.node)), targetId);
      }
      if (siteResolved) stats.resolved++;
      else if (siteNotDefn) stats.notADefinition++;
      else if (siteExternal) stats.external++;
      else stats.unresolved++;
    }
  }

  return {
    version: 1,
    source: {
      repo: repoPath.split(sep).pop(),
      path: repoPath,
      commit,
      generatedAt: new Date().toISOString(),
      generator: "parser/parse.mjs@0.2.0",
      loadedVia: via,
      stats,
    },
    nodes: [...nodes.values()],
    edges: [...edges].map(e => {
      const [type, from, to] = e.split("\u0000");
      return { type, from, to };
    }),
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const repo = process.argv[2];
  const out = process.argv[3] || "facts.json";
  const limit = Number(process.env.LIMIT || 0);
  if (!repo) { console.error("usage: node parser/parse.mjs <repo> [out.json]"); process.exit(1); }

  const t0 = Date.now();
  const facts = parseRepo(repo, { limit });
  writeFileSync(out, JSON.stringify(facts, null, 1));

  const byKind = {}, byType = {};
  for (const n of facts.nodes) byKind[n.kind] = (byKind[n.kind] || 0) + 1;
  for (const e of facts.edges) byType[e.type] = (byType[e.type] || 0) + 1;
  console.log(`parsed ${facts.source.repo}@${facts.source.commit} via ${facts.source.loadedVia} in ${Date.now() - t0}ms`);
  console.log("nodes:", JSON.stringify(byKind));
  console.log("edges:", JSON.stringify(byType));
  const st = facts.source.stats, pct = (n) => ((n / st.callSites) * 100).toFixed(1) + "%";
  console.log(`call sites: ${st.callSites} — resolved ${st.resolved} (${pct(st.resolved)}), `
    + `external ${pct(st.external)}, unresolved ${pct(st.unresolved)}, `
    + `not-a-definition ${pct(st.notADefinition)}, no-owner ${pct(st.noEnclosing)}`);
  console.log("->", out);
}
