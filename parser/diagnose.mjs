// Why were calls dropped? Edge *recall* is a quality claim, so it needs measuring
// rather than assuming. Run after changing resolution logic in parse.mjs.
import { Project, SyntaxKind } from "ts-morph";

const DECL = new Set([SyntaxKind.FunctionDeclaration, SyntaxKind.MethodDeclaration,
  SyntaxKind.ClassDeclaration, SyntaxKind.FunctionExpression, SyntaxKind.ArrowFunction,
  SyntaxKind.GetAccessor, SyntaxKind.SetAccessor]);

const repo = process.argv[2];
const glob = process.argv[3] || "**/*.{ts,tsx,mts}";
const p = new Project({ compilerOptions: { target: 99, module: 99, moduleResolution: 2 } });
p.addSourceFilesAtPaths([`${repo}/${glob}`, `!${repo}/**/node_modules/**`, `!${repo}/**/*.d.ts`]);
const files = p.getSourceFiles();
const inRepo = new Set(files.map(f => f.getFilePath()));
console.log("source files:", files.length);

const r = { calls: 0, noEnclosing: 0, noSymbol: 0, noDecls: 0, external: 0, internal: 0 };
for (const sf of files) {
  for (const call of sf.getDescendantsOfKind(SyntaxKind.CallExpression)) {
    r.calls++;
    let enc = null;
    for (let c = call.getParent(); c; c = c.getParent()) if (DECL.has(c.getKind())) { enc = c; break; }
    if (!enc) { r.noEnclosing++; continue; }
    const expr = call.getExpression();
    let sym;
    try { sym = expr.getSymbol() ?? expr.getType().getSymbol(); } catch { sym = null; }
    if (!sym) { r.noSymbol++; continue; }
    const decls = sym.getDeclarations();
    if (!decls.length) { r.noDecls++; continue; }
    if (decls.some(d => inRepo.has(d.getSourceFile().getFilePath()))) r.internal++;
    else r.external++;
  }
}
console.log(JSON.stringify(r, null, 2));
const pct = (n) => ((n / r.calls) * 100).toFixed(1) + "%";
console.log(`\nresolved to an internal declaration: ${r.internal} (${pct(r.internal)})`);
console.log(`dropped at top level (no owning symbol): ${r.noEnclosing} (${pct(r.noEnclosing)})`);
console.log(`unresolvable by the checker: ${r.noSymbol + r.noDecls} (${pct(r.noSymbol + r.noDecls)})`);
