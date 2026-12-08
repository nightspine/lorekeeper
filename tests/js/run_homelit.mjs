// homelit.js and reading.js readingParts: Home's hero track shows only the person's own position.
//   node tests/js/run_homelit.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { clampP, litTrack, heroFacts } = await import(join(js, "homelit.js"));
// reading.js imports chaptershown.js only; it touches localStorage lazily inside functions.
const { readingParts, readingLine } = await import(join(js, "reading.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

test("the lit part and the orb share one position and never pass it", () => {
  for (const p of [0, 0.001, 0.0449, 0.38, 0.5, 0.994, 0.995, 1]) {
    const t = litTrack(p);
    assert.ok(t.pct <= p * 100 + 0.05, `lit ${t.pct}% is past ${p}`);
    assert.equal(t.width, `${t.pct}%`);
  }
});
test("positions outside the book are clamped, not drawn", () => {
  assert.equal(litTrack(1.7).pct, 100);
  assert.equal(litTrack(-0.3).pct, 0);
  assert.equal(litTrack(NaN).pct, 0);
  assert.equal(litTrack(undefined).pct, 0);
  assert.equal(clampP(Infinity), 0);
});
test("the label is the percentage read and nothing else", () => {
  assert.equal(litTrack(0.38).label, "38% read");
  assert.equal(litTrack(0.045).label, "4.5% read");
  assert.equal(litTrack(1).label, "Finished");
});
test("the hero shows only what the person's own position holds", () => {
  const entry = { key: "k", title: "Dracula", p: 0.38, chapter: "Chapter XII", reach: 700, hash: "#/reader?i=k&p=380", at: 1,
    // anything else a hand-edited or newer entry might carry is not read
    next: "Chapter XIII: The Doom", names: ["Lucy"], total: 41 };
  const f = heroFacts(entry);
  assert.deepEqual(Object.keys(f).sort(), ["chapter", "hash", "p", "title"]);
  assert.equal(f.chapter, "Chapter XII");
  assert.equal(JSON.stringify(f).includes("Doom"), false);
  assert.equal(JSON.stringify(f).includes("Lucy"), false);
});
test("an entry with no stored chapter names none", () => {
  assert.equal(heroFacts({ title: "T", p: 0.2, hash: "#/reader?i=k" }).chapter, null);
  assert.deepEqual(readingParts({ p: 0.2 }), { finished: false, pct: "20%", chapter: null });
});
test("readingParts keeps readingLine's words", () => {
  assert.equal(readingLine({ p: 0.38, chapter: "Chapter XII" }), "38%, in Chapter XII");
  assert.equal(readingLine({ p: 0.045, chapter: null }), "4.5%");
  assert.equal(readingLine({ p: 0.999, chapter: "Chapter XXVII" }), "Finished");
  assert.deepEqual(readingParts({ p: 0.999, chapter: "Chapter XXVII" }), { finished: true, pct: "100%", chapter: null });
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
