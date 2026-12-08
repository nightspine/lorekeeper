// castsplit.js: "In this chapter" and "Met earlier" hold only what the position has reached.
//   node tests/js/run_castsplit.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { castCount, castParts, splitCast } = await import(join(js, "castsplit.js"));
const { view } = await import(join(js, "gating.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// The Dracula example. A reading position for an anchor is its place among the anchors (the app uses block positions;
// only the order matters here), a chapter is a run of anchors sharing the contents entry in their id (tocNN.paraMM).
const book = JSON.parse(readFileSync(join(here, "../../examples/dracula/dracula.json"), "utf8"));
const N = book.anchors.length;
const ord = new Map(book.anchors.map((a, i) => [a.id, i]));
const pos = (anchor) => (ord.get(anchor) + 1) / N;                       // the position just after that anchor's block
const chapterKey = (anchor) => anchor.split(".")[0];
const chapters = [];
for (const [i, a] of book.anchors.entries()) {
  const key = chapterKey(a.id);
  if (!chapters.length || chapters.at(-1).key !== key) chapters.push({ key, from: i / N, to: (i + 1) / N });
  else chapters.at(-1).to = (i + 1) / N;
}
const stepAt = (p) => chapters.find((c) => c.from < p && p <= c.to + 1e-12) || null;   // the chapter the position is in
const rawOf = (id) => book.entities.find((x) => x.id === id);

const peopleOf = (v) => v.entities.filter((e) => e.type === "person" || e.type === "creature");
// the view's events carry no anchor (the Reader reads it off the reveal map); the raw index gives it
const eventFrom = new Map(book.events.map((ev) => [ev.id, ev.from]));
const eventsNaming = (v, id) => v.events.filter((ev) => ev.entities.includes(id)).map((ev) => pos(eventFrom.get(ev.id)));
const run = (anchor) => {
  const v = view([book], { book: book.work?.id ?? "dracula", anchor });
  const p = anchor ? pos(anchor) : 0;
  const people = peopleOf(v);
  const here = stepAt(p);
  return { v, p, people, here, out: splitCast(people, here, p, { first: (id) => pos(rawOf(id).from), named: (id) => eventsNaming(v, id) }) };
};

const stops = [
  ["0% (before the first anchor)", null],
  ["the first anchor", book.anchors[0].id],
  ["mid-chapter", book.anchors[Math.floor(N * 0.38)].id],
  ["a chapter's first paragraph", book.anchors.find((a, i) => i > N * 0.3 && chapterKey(a.id) !== chapterKey(book.anchors[i - 1].id)).id],
  ["the last indexed chapter", book.anchors[N - 3].id],
  ["the last anchor", book.anchors.at(-1).id],
];
for (const [name, anchor] of stops) {
  test(`at ${name}: nothing past the position is listed, in either part`, () => {
    const { p, people, out } = run(anchor);
    if (anchor == null) { assert.equal(out, null, "no chapter before the first anchor"); return; }
    assert.ok(out, "a chapter to split by");
    const all = [...out.inChapter, ...out.earlier];
    for (const e of all) assert.ok(pos(rawOf(e.id).from) <= p + 1e-12, `${e.name} first appears after the position`);
    // nobody is dropped or listed twice: the two parts are exactly the people of the view
    assert.deepEqual(all.map((e) => e.id).sort(), people.map((e) => e.id).sort());
    assert.equal(new Set(all.map((e) => e.id)).size, all.length);
  });
  test(`at ${name}: "In this chapter" is people first met in this chapter or named by a visible event in it`, () => {
    const { p, v, here, out } = run(anchor);
    if (!out) return;
    for (const e of out.inChapter) {
      const first = pos(rawOf(e.id).from);
      const metHere = first > here.from && first <= here.to;
      const eventHere = eventsNaming(v, e.id).some((x) => x > here.from && x <= here.to && x <= p + 1e-12);
      assert.ok(metHere || eventHere, `${e.name} is not in this chapter`);
    }
    for (const e of out.earlier) {
      const first = pos(rawOf(e.id).from);
      assert.ok(!(first > here.from && first <= here.to), `${e.name} was met in this chapter but is listed as met earlier`);
    }
  });
}
test("mid-chapter the split is not empty on either side", () => {
  const { out } = run(book.anchors[Math.floor(N * 0.38)].id);
  assert.ok(out.inChapter.length > 0 && out.earlier.length > 0, `${out.inChapter.length} / ${out.earlier.length}`);
});
test("someone first met in this chapter, past the position, is in neither part even when handed over", () => {
  // Hand splitCast the people of the whole book at a mid-chapter position: the ones whose first appearance is past
  // the position must vanish, not turn up under "Met earlier".
  const anchor = book.anchors[Math.floor(N * 0.38)].id;
  const p = pos(anchor), here = stepAt(p);
  const everyone = book.entities.filter((e) => e.type === "person" || e.type === "creature");
  const out = splitCast(everyone, here, p, { first: (id) => pos(rawOf(id).from), named: () => [] });
  const ahead = everyone.filter((e) => pos(e.from) > p + 1e-12);
  assert.ok(ahead.length > 5, "the fixture has people ahead of the position");
  for (const e of ahead) assert.ok(![...out.inChapter, ...out.earlier].some((x) => x.id === e.id), `${e.name} leaked`);
  const metThisChapter = everyone.filter((e) => pos(e.from) > here.from && pos(e.from) <= here.to && pos(e.from) <= p + 1e-12);
  assert.deepEqual(out.inChapter.map((e) => e.id).sort(), metThisChapter.map((e) => e.id).sort());
});
test("an event past the position never puts someone in this chapter", () => {
  const anchor = book.anchors[Math.floor(N * 0.38)].id;
  const p = pos(anchor), here = stepAt(p);
  const old = book.entities.find((e) => e.type === "person" && pos(e.from) <= here.from);
  const out = splitCast([old], here, p, { first: () => pos(old.from), named: () => [here.to + 0.001, p + 0.0005] });
  assert.equal(out.inChapter.length, 0);
  assert.equal(out.earlier.length, 1);
});
test("someone from an earlier book (no position in this one) is met earlier", () => {
  const out = splitCast([{ id: "x", name: "X", type: "person" }], { from: 0.2, to: 0.4 }, 0.3, { first: () => null, named: () => [] });
  assert.deepEqual(out.earlier.map((e) => e.id), ["x"]);
});
test("no chapter to split by gives no split", () => {
  assert.equal(splitCast([{ id: "x" }], null, 0.3, { first: () => 0.1, named: () => [] }), null);
});
test("the count sentence", () => {
  assert.equal(castCount([]), null);
  assert.equal(castCount([{ type: "person" }]), "1 person you've met.");
  assert.equal(castCount([{ type: "person" }, { type: "person" }]), "2 people you've met.");
  assert.equal(castCount([{ type: "person" }, { type: "creature" }]), "2 people and creatures you've met.");
});

// ---- nobody in the current chapter yet: the sections are decided independently ----
test("an empty current chapter keeps 'Met earlier' with everyone met and leaves out 'In this chapter'", () => {
  const rows = [{ id: "a" }, { id: "b" }, { id: "c" }];
  const parts = castParts(rows, new Set(), null);                      // split mode, nobody in this chapter
  assert.deepEqual(parts.inChapter, []);
  assert.deepEqual(parts.earlier.map((e) => e.id), ["a", "b", "c"]);
  assert.equal(parts.earlierHead, true, "the split is on, so the earlier list says so");
  const flat = castParts(rows, null, null);                            // A to Z, a search
  assert.equal(flat.earlierHead, false);
  assert.deepEqual(flat.earlier.map((e) => e.id), ["a", "b", "c"]);
});
test("castParts keeps the order, never invents a row, and sinks only the named-by-nothing ones", () => {
  const rows = [{ id: "a" }, { id: "b" }, { id: "c" }, { id: "d" }];
  const parts = castParts(rows, new Set(["b"]), new Set(["d"]));
  assert.deepEqual(parts.inChapter.map((e) => e.id), ["b"]);
  assert.deepEqual(parts.earlier.map((e) => e.id), ["a", "c"]);
  assert.deepEqual(parts.quiet.map((e) => e.id), ["d"]);
  assert.equal(parts.inChapter.length + parts.earlier.length + parts.quiet.length, rows.length);
});
test("on Dracula, at a position with nobody in the chapter yet, everyone visible is 'Met earlier'", () => {
  let found = 0;
  for (let i = 0; i < N; i++) {
    const out = run(book.anchors[i].id);
    if (!out.out || out.out.inChapter.length || !out.out.earlier.length) continue;
    found++;
    const parts = castParts(out.out.earlier, new Set(), null);
    assert.equal(parts.earlier.length, out.people.length);
    assert.equal(parts.earlierHead, true);
    for (const e of parts.earlier) assert.ok(pos(rawOf(e.id).from) <= out.p + 1e-12, `${e.name} is past the position`);
  }
  assert.ok(found > 0, "no such position on the example");
});

process.exit(failed ? 1 : 0);
