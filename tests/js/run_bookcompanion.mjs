// bookcompanion.js: which tabs the companion offers, when the pane fits, and the remembered choice.
//   node tests/js/run_bookcompanion.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { companionTabs, paneFits, pickTab, readCompanion, writeCompanion } = await import(join(here, "../../src/lorekeeper/web/static/js/bookcompanion.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const store = (init = {}) => { const m = { ...init }; return { getItem: (k) => m[k] ?? null, setItem: (k, v) => { m[k] = String(v); }, m }; };

test("the sheet offers Home, Cast, Timeline, Map and Ask", () => {
  assert.deepEqual(companionTabs({ ask: true }).map((t) => t.label), ["Home", "Cast", "Timeline", "Map", "Ask"]);
  assert.deepEqual(companionTabs({}).map((t) => t.k), ["overview", "cast", "timeline", "links"]);
});
test("the side pane has no Map", () => {
  assert.deepEqual(companionTabs({ ask: true, pane: true }).map((t) => t.k), ["overview", "cast", "timeline", "ask"]);
});
test("the pane fits from 1101px", () => {
  assert.equal(paneFits(1100), false);
  assert.equal(paneFits(1101), true);
  assert.equal(paneFits(NaN), false);
});
test("pickTab keeps an offered tab, else the first", () => {
  const t = companionTabs({ pane: true });
  assert.equal(pickTab(t, "cast"), "cast");
  assert.equal(pickTab(t, "links"), "overview");
  assert.equal(pickTab([], "x"), "overview");
});
test("the choice is kept in lk-read-prefs beside the Read tab's own settings", () => {
  const s = store({ "lk-read-prefs": JSON.stringify({ size: 19, reader: "book" }) });
  assert.equal(readCompanion(s), false);
  writeCompanion(true, s);
  assert.deepEqual(JSON.parse(s.m["lk-read-prefs"]), { size: 19, reader: "book", companion: true });
  assert.equal(readCompanion(s), true);
  writeCompanion(false, s);
  assert.deepEqual(JSON.parse(s.m["lk-read-prefs"]), { size: 19, reader: "book" });
});
test("broken storage never throws", () => {
  assert.equal(readCompanion(store({ "lk-read-prefs": "{nope" })), false);
  writeCompanion(true, store({ "lk-read-prefs": "{nope" }));
  assert.equal(readCompanion({ getItem() { throw new Error("x"); } }), false);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
