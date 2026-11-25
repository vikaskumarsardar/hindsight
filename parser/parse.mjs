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

const toPosix = (p) => p.split(sep).join(posix.sep);
const fileId = (p) => `file:${toPosix(p)}`;
const symId = (p, name) => `sym:${toPosix(p)}#${name}`;

/** Name a declaration the way a human would refer to it; null when it has no stable name. */
function declName(node) {
  if (Node.isVariableDeclaration(node)) return node.getName();
  if (Node.isPropertySignature(node) || Node.isPropertyDeclaration(node)) return node.getName();
  if (Node.isMethodSignature(node)) return node.getName();
  if (typeof node.getName === "function") {
    const n = node.getName();
    if (n) return n;
  }
  // An arrow/function expression assigned to a variable takes the variable's name.
  const varDecl = node.getFirstAncestorByKind(SyntaxKind.VariableDeclaration);
  if (varDecl) return varDecl.getName();
  return null;
}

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
  project.addSourceFilesAtPaths([
    `${repoPath}/**/*.{ts,tsx,mts}`,
    `!${repoPath}/**/node_modules/**`,
    `!${repoPath}/**/dist/**`,
    `!${repoPath}/**/*.d.ts`,
  ]);
  return { project, via: "glob" };
}

export function parseRepo(repoPath, { limit = 0 } = {}) {
  const { project, via } = loadProject(repoPath);
  if (project.getSourceFiles().length === 0)
    throw new Error(`no TypeScript source files found under ${repoPath}`);

  let sourceFiles = project.getSourceFiles()
    .filter(sf => !sf.getFilePath().includes("/node_modules/"))
    .filter(sf => !sf.getFilePath().endsWith(".d.ts"));
  if (limit) sourceFiles = sourceFiles.slice(0, limit);

  const inRepo = new Set(sourceFiles.map(sf => sf.getFilePath()));
  const nodes = new Map();   // id -> node
  const edges = new Set();   // "type|from|to"

  const addNode = (n) => { if (!nodes.has(n.id)) nodes.set(n.id, n); };
  const addEdge = (type, from, to) => { if (from !== to) edges.add(`${type}|${from}|${to}`); };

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
        const id = symId(path, name);
        addNode({
          kind: "Symbol", id,
          props: {
            name, file: path,
            line: decl.getStartLineNumber(),
            exported: typeof decl.isExported === "function" ? decl.isExported() : false,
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
      const caller = enclosingDecl(call);
      if (!caller) continue;                        // top-level call, no owning symbol

      const expr = call.getExpression();
      let symbol;
      try { symbol = expr.getSymbol() ?? expr.getType().getSymbol(); } catch { continue; }
      if (!symbol) continue;                        // unresolvable — drop, never guess
      // Follow re-exports to the original declaration. Without this a symbol imported
      // through a barrel file becomes its own node, splitting one function's callers
      // across several nodes and quietly understating every blast radius.
      try { symbol = symbol.getAliasedSymbol() ?? symbol; } catch { /* not an alias */ }

      for (const decl of symbol.getDeclarations()) {
        const declFile = decl.getSourceFile().getFilePath();
        if (!inRepo.has(declFile)) continue;         // call into a dependency
        const targetName = declName(decl);
        if (!targetName) continue;
        const targetPath = rp(declFile);
        const targetId = symId(targetPath, targetName);
        if (!nodes.has(targetId)) {
          addNode({
            kind: "Symbol", id: targetId,
            props: {
              name: targetName, file: targetPath,
              line: decl.getStartLineNumber(),
              exported: typeof decl.isExported === "function" ? decl.isExported() : false,
              kindOf: decl.getKindName(),
            },
          });
          addEdge("DEFINED_IN", targetId, fileId(targetPath));
        }
        addEdge("CALLS", symId(path, caller.name), targetId);
      }
    }
  }

  const commit = execFileSync("git", ["rev-parse", "--short", "HEAD"],
                              { cwd: repoPath, encoding: "utf8" }).trim();

  return {
    version: 1,
    source: {
      repo: repoPath.split(sep).pop(),
      path: repoPath,
      commit,
      generatedAt: new Date().toISOString(),
      generator: "parser/parse.mjs@0.1.0",
      loadedVia: via,
    },
    nodes: [...nodes.values()],
    edges: [...edges].map(e => {
      const [type, from, to] = e.split("|");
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
  console.log("->", out);
}
