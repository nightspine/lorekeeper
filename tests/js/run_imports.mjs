// The module graph of web/static/js: every named import of a "./x.js" module must be exported by it (directly, by
// `export {..}`, by `export {..} from` or through `export * from`). A browser refuses to load a module whose import has no
// matching export, so a missing re-export (reader.js importing a name art.js does not pass on) would stop the Reader mounting.
//   node tests/js/run_imports.mjs
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "../../src/lorekeeper/web/static/js");
const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/[^\n]*/g, "$1");
const files = readdirSync(root).filter((f) => f.endsWith(".js"));
const src = new Map(files.map((f) => [f, strip(readFileSync(join(root, f), "utf8"))]));
const names = (list) => list.split(",").map((x) => x.trim()).filter(Boolean).map((x) => x.split(/\s+as\s+/));   // [[orig, alias?]]
const memo = new Map();
function exportsOf(file, seen = new Set()) {
  if (memo.has(file)) return memo.get(file);
  if (seen.has(file)) return new Set();
  seen.add(file);
  const s = src.get(file) || "";
  const out = new Set();
  for (const m of s.matchAll(/export\s+(?:async\s+)?(?:function\*?|const|let|var|class)\s+([A-Za-z_$][\w$]*)/g)) out.add(m[1]);
  for (const m of s.matchAll(/export\s*\{([^}]*)\}\s*(?:from\s*["']([^"']+)["'])?/g)) for (const [a, b] of names(m[1])) out.add(b || a);
  for (const m of s.matchAll(/export\s*\*\s*from\s*["']\.\/([^"']+)["']/g)) for (const n of exportsOf(m[1], seen)) out.add(n);
  if (/export\s+default\b/.test(s)) out.add("default");
  memo.set(file, out);
  return out;
}
let bad = 0;
for (const [file, s] of src) {
  for (const m of s.matchAll(/import\s*\{([^}]*)\}\s*from\s*["']\.\/([^"']+)["']/g)) {
    const target = m[2];
    if (!src.has(target)) { console.log(`FAIL ${file}: imports from missing module ${target}`); bad++; continue; }
    const have = exportsOf(target);
    for (const [orig] of names(m[1])) if (!have.has(orig)) { console.log(`FAIL ${file}: ${target} does not export ${orig}`); bad++; }
  }
}
if (bad) { console.log(`${bad} broken import(s)`); process.exit(1); }
console.log(`ok   every named import of ${files.length} modules has its export`);
