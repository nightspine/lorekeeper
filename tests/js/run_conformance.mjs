// Runs every conformance case through the browser gating module. Exit code = number of failures.
//   node tests/js/run_conformance.mjs conformance/
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const { view } = await import(join(here, "../../src/lorekeeper/web/static/js/gating.js"));

const canon = (v) => JSON.stringify(v, (k, x) =>
  x && typeof x === "object" && !Array.isArray(x) ? Object.fromEntries(Object.entries(x).sort()) : x);

const dir = resolve(process.argv[2] || join(here, "../../conformance"));
let failures = 0;
for (const name of readdirSync(dir).filter((f) => f.endsWith(".json")).sort()) {
  const path = join(dir, name);
  const c = JSON.parse(readFileSync(path, "utf8"));
  const load = (p) => JSON.parse(readFileSync(resolve(dirname(path), p), "utf8"));
  const actual = view(c.indexes.map(load), c.position, c.series ? load(c.series) : null,
    c.order ?? null, c.finished ?? null);
  const ok = canon(actual) === canon(c.expect);
  if (!ok) failures++;
  console.log(`${ok ? "ok  " : "FAIL"} ${name}`);
}

// Server-side gating cases (SPEC §7.5, conformance/server/): the browser's own rules give the same answers.
const js = join(here, "../../src/lorekeeper/web/static/js");
const cs = await import(join(js, "chaptershown.js"));
const ag = await import(join(js, "artgate.js"));
const mn = await import(join(js, "mentions.js"));
const serverDir = join(dir, "server");
let serverNames = [];
try { serverNames = readdirSync(serverDir).filter((f) => f.endsWith(".json")).sort(); } catch { /* no server cases */ }
function serverCase(c) {
  if (c.rule === "chapter-names") return cs.placed(c.chapters, c.totalWords ?? null).map((x) => cs.chapterShown(x, c.at));
  if (c.rule === "masked-text") {
    const placed = cs.placed(c.chapters, c.totalWords ?? null);
    return c.texts.map((t) => cs.maskTitles(t, placed, c.at));
  }
  if (c.rule === "art") {
    const ords = new Map(c.anchors.map((a, i) => [a, i]));
    const whole = c.position === "all";
    const pos = whole ? c.anchors.length - 1 : c.position.anchor == null ? -1 : ords.get(c.position.anchor) ?? -1;
    const opts = { book: c.book ?? null, finished: c.finished || [], earlier: c.earlier || [] };
    const visible = ag.visibleArt(c.manifest, ords, pos, whole);
    const prompts = visible.filter((r) => !ag.unfinishedSources(r.inherits, { ...opts, fallback: opts.earlier.length > 0 }).length);
    const world = ag.visibleWorld(c.manifest.world, { ords, position: pos, ...opts });
    return { pictures: visible.map((r) => r.id), prompts: prompts.map((r) => r.id), world: world != null };
  }
  if (c.rule === "mentions-chart") {
    // The chart is computed by the server; the client's part is to draw no column past the position, even when a
    // reply carries the book's whole length: the span of the expected rows, with a `total` added, stays the same.
    const ns = [...c.expect.chapters.map((x) => x.n), c.expect.current?.n].filter(Number.isInteger);
    const span = ns.length ? Math.max(...ns) : 0;
    const total = c.chapters.filter((x) => x.story).length;
    return mn.chartSpan({ ...c.expect, total }) === span ? c.expect : { span: mn.chartSpan({ ...c.expect, total }) };
  }
  throw new Error(`unknown rule ${c.rule}`);
}
for (const name of serverNames) {
  const c = JSON.parse(readFileSync(join(serverDir, name), "utf8"));
  let ok;
  try { ok = canon(serverCase(c)) === canon(c.expect); } catch (e) { ok = false; console.log(e.message); }
  if (!ok) failures++;
  console.log(`${ok ? "ok  " : "FAIL"} server/${name}`);
}
process.exit(failures);
