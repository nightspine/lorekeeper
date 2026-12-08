// keymoments.js: the Read tab's figures for key moments.
//   node tests/js/run_keymoments.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { END, figureAspect, figureMode, figuresHint, inlineMoments, keyMoments, plateAfter, positionAt, screenPass } = await import(join(here, "../../src/lorekeeper/web/static/js/keymoments.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// An event: its anchor's ordinal and block go up together, as in a book.
let n = 0;
const ev = (id, kind, seq, chapter = "c1", entities = []) => ({ id, kind, seq, ord: seq, chapter, entities, i: n++ });
const ids = (xs) => xs.map((x) => x.id);

test("the main moment is the chapter's first turning point in reading order", () => {
  const evs = [ev("a", undefined, 10, "c1", ["x", "y", "z"]), ev("b", "turn", 12), ev("c", "turn", 14)];
  assert.deepEqual(keyMoments(evs), [{ id: "b", chapter: "c1", main: true }, { id: "c", chapter: "c1", main: false }]);
});

test("reading order is the anchor ordinal, whatever order the events come in", () => {
  const evs = [ev("late", "turn", 40), ev("early", "turn", 5)];
  assert.deepEqual(ids(keyMoments(evs)), ["early", "late"]);
  assert.equal(keyMoments(evs)[0].main, true);
});

test("every turning point is a key moment: no cap, no gap", () => {
  const evs = [0, 1, 2, 3, 4].map((s, i) => ev(`t${i}`, "turn", s));
  assert.deepEqual(keyMoments(evs).map((k) => k.main), [true, false, false, false, false]);
  assert.equal(keyMoments(evs).length, 5);
});

test("a chapter with no turning point has no key moment, whatever its other events", () => {
  const evs = [ev("p1", undefined, 1, "c1", ["a", "b", "c"]), ev("p2", "plot", 3, "c1", ["a"]), ev("m", "minor", 4, "c1", ["a"])];
  assert.deepEqual(keyMoments(evs), []);
  assert.deepEqual(inlineMoments(evs), []);
  assert.deepEqual(inlineMoments(evs, { pictured: new Set(["p1"]) }).map((x) => [x.id, x.key]), [["p1", false]]);
});

test("chapters are worked out on their own, in reading order", () => {
  const evs = [ev("b1", "turn", 50, "c2"), ev("a1", undefined, 3, "c1", ["x"]), ev("b2", "turn", 80, "c2"), ev("a2", "turn", 9, "c1")];
  assert.deepEqual(keyMoments(evs), [{ id: "a2", chapter: "c1", main: true }, { id: "b1", chapter: "c2", main: true }, { id: "b2", chapter: "c2", main: false }]);
});

test("an event with no chapter or no position is never key", () => {
  assert.deepEqual(keyMoments([ev("x", "turn", 5, null), { id: "y", kind: "turn", chapter: "c1", entities: [] }]), []);
});

test("only the events given count: a gated view's prefix never makes an earlier key moment change", () => {
  // The chapter's turns arrive one at a time as the reader goes on: the key moments only ever grow.
  const all = [ev("t1", "turn", 10), ev("p", undefined, 15, "c1", ["a", "b", "c"]), ev("t2", "turn", 35), ev("t3", "turn", 70)];
  let prev = [];
  for (let k = 1; k <= all.length; k++) {
    const now = ids(keyMoments(all.slice(0, k)));
    assert.ok(prev.every((x) => now.includes(x)), `${prev} then ${now}`);
    prev = now;
  }
  assert.deepEqual(prev, ["t1", "t2", "t3"]);
});

test("a prefix with no turning point has no key moment; the turn is one once reached", () => {
  const all = [ev("busy", undefined, 5, "c1", ["a", "b", "c"]), ev("turn", "turn", 30, "c1", ["a"])];
  assert.deepEqual(keyMoments(all.slice(0, 1)), []);
  assert.deepEqual(ids(inlineMoments(all)), ["turn"]);
  assert.deepEqual(inlineMoments(all, { pictured: new Set(["busy"]) }).map((x) => [x.id, x.key]), [["busy", false], ["turn", true]]);
});

test("the same input gives the same output, ties broken by the order given", () => {
  const a = ev("same1", "turn", 7), b = ev("same2", "turn", 7);
  assert.deepEqual(ids(keyMoments([a, b])), ["same1", "same2"]);
  assert.deepEqual(keyMoments([a, b]), keyMoments([a, b]));
});

test("inline: key moments without a picture are placeholders, a picture always shows", () => {
  const evs = [ev("t1", "turn", 10), ev("p", undefined, 12, "c1", ["a"]), ev("m", "minor", 14), ev("t2", "turn", 40)];
  const out = inlineMoments(evs, { pictured: new Set(["p", "m"]) });
  assert.deepEqual(out.map((x) => [x.id, x.key, x.main, x.pictured]),
    [["t1", true, true, false], ["p", false, false, true], ["m", false, false, true], ["t2", true, false, false]]);
});

test("inline: a small moment never gets a placeholder", () => {
  const out = inlineMoments([ev("m1", "minor", 1, "c1", ["a", "b"])]);
  assert.deepEqual(out, []);
});

test("inline: a visible plate hides no turning point's place", () => {
  const evs = [ev("t1", "turn", 10, "c1"), ev("t2", "turn", 40, "c1"), ev("u1", "turn", 60, "c2")];
  assert.deepEqual(ids(inlineMoments(evs, { plated: new Set(["c1"]) })), ["t1", "t2", "u1"]);
});

test("inline: Pictures only shows the pictures alone", () => {
  const evs = [ev("t1", "turn", 10), ev("t2", "turn", 40), ev("p", undefined, 50)];
  assert.deepEqual(ids(inlineMoments(evs, { placeholders: false, pictured: new Set(["t2", "p"]) })), ["t2", "p"]);
  assert.deepEqual(inlineMoments(evs, { placeholders: false }), []);
});

test("inline: one figure per event, in reading order", () => {
  const a = ev("a", "turn", 20), b = ev("b", undefined, 5);
  const out = inlineMoments([a, b, a], { pictured: new Set(["b"]) });
  assert.deepEqual(ids(out), ["b", "a"]);
  assert.deepEqual(out.map((x) => x.seq), [5, 20]);
});

test("inline: only events given: a picture of an event not given is never shown", () => {
  assert.deepEqual(inlineMoments([ev("a", "turn", 5)], { pictured: new Set(["hidden"]) }).map((x) => x.id), ["a"]);
});

test("plateAfter: a plate anchored past its chapter goes after the block that follows its anchor", () => {
  assert.equal(plateAfter(4380, [4379, 4380, 4381, 4382], true), 4381);
  assert.equal(plateAfter(4380, [4379, 4380, 4381], false), 4381);
  // The anchor is the chapter's last block: at the chapter's end, once the chapter is all in the page.
  assert.equal(plateAfter(4382, [4379, 4380, 4381, 4382], true), END);
  // The block after the anchor, or the anchor itself, is still to come: wait.
  assert.equal(plateAfter(4382, [4379, 4380, 4381, 4382], false), null);
  assert.equal(plateAfter(4390, [4379, 4380], false), null);
  assert.equal(plateAfter(4390, [4379, 4380], true), null);
  assert.equal(plateAfter(null, [1, 2], true), null);
  assert.equal(plateAfter(1, null, true), null);
});

test("screenPass: read moments always; the screen's own one at a time, each measured after the ones before it went in", () => {
  // A screen of 10 lines: blocks take 1 line, a figure 3. The position is block 20 (the top); blocks 20.. are on screen.
  const figs = new Set();
  const endOf = (seq) => { if (seq < 20) return "before"; let y = 0; for (let b = 20; b <= seq; b++) y += 1 + (figs.has(b - 1) ? 3 : 0); return y <= 10 ? "on" : "after"; };
  const out = [];
  screenPass([{ id: "r", seq: 5 }, { id: "a", seq: 22, ahead: true }, { id: "b", seq: 25, ahead: true }, { id: "c", seq: 27, ahead: true }, { id: "d", seq: 31, ahead: true }], {
    endOf, place: (w) => { figs.add(w.seq); out.push(`+${w.id}`); }, drop: (w) => out.push(`-${w.id}`),
  });
  // 22 ends on line 3 and gets a figure (lines 4-6); 25 then ends on line 9: placed; 27 would end on line 14: dropped, and
  // so is everything after it (the rest wait for the next look).
  assert.deepEqual(out, ["+r", "+a", "+b", "-c", "-d"]);
});
test("screenPass: an unknown measure places nothing of the screen's own", () => {
  const out = [];
  screenPass([{ id: "a", seq: 3, ahead: true }, { id: "r", seq: 1 }], { endOf: () => null, place: (w) => out.push(w.id), drop: () => {} });
  assert.deepEqual(out, ["r"]);
});
test("positionAt: just inside the top block, a millionth in and at most half of it", () => {
  // Block 5 of 10, from 0.3 to 0.4 of the book: a millionth in.
  const p = positionAt(5, 10, 0.3, 0.4);
  assert.ok(p > 0.3 && p < 0.4, String(p));
  assert.ok(Math.abs(p - (0.3 + 1e-6)) < 1e-12, String(p));
  // Rounded down to 6 decimals as the server is sent it, it is still inside the block, never back at the block before.
  assert.ok(Math.floor(p * 1e6 + 1e-7) / 1e6 >= 0.3, String(p));
  // A tiny block (a millionth of the book): half of it.
  const tiny = positionAt(5, 10, 0.3, 0.3 + 1e-6);
  assert.ok(Math.abs(tiny - (0.3 + 5e-7)) < 1e-15, String(tiny));
  assert.ok(tiny < 0.3 + 1e-6);
});

test("positionAt: 0 at the first block, 1 only past the last", () => {
  assert.equal(positionAt(0, 10, 0, 0.1), 0);
  assert.equal(positionAt(-1, 10, 0, 0.1), 0);
  assert.equal(positionAt(10, 10, 1, Infinity), 1);
  assert.equal(positionAt(11, 10, 1, Infinity), 1);
  const last = positionAt(9, 10, 0.9, 1);
  assert.ok(last > 0.9 && last < 1, String(last));
});

test("positionAt: the block's start when stepping in would cross the spoiler line", () => {
  // Book Orbit's line is this block's start: the block's start, so reaching the synced paragraph does not ask.
  assert.equal(positionAt(5, 10, 0.3, 0.4, 0.3), 0.3);
  // The line further on: a millionth in, as without a line.
  assert.ok(Math.abs(positionAt(5, 10, 0.3, 0.4, 0.35) - (0.3 + 1e-6)) < 1e-12);
  // The line before the block (already past it, by an allowed move): unchanged, never pulled back.
  assert.ok(Math.abs(positionAt(5, 10, 0.3, 0.4, 0.2) - (0.3 + 1e-6)) < 1e-12);
  // No line, or a line that is not a number.
  assert.ok(positionAt(5, 10, 0.3, 0.4, null) > 0.3);
  assert.ok(positionAt(5, 10, 0.3, 0.4, undefined) > 0.3);
});

test("figureAspect: the record's own size, else its shape, else landscape", () => {
  assert.equal(figureAspect({ width: 1536, height: 1024 }), "1536 / 1024");
  assert.equal(figureAspect({ width: 0, height: 1024, shape: "portrait" }), "3 / 4");
  assert.equal(figureAspect({ shape: "square" }), "1 / 1");
  assert.equal(figureAspect({ width: "1536", height: 1024 }), "16 / 9");
  assert.equal(figureAspect(null), "16 / 9");
});

test("figureMode: the setting's three values, the default for anything else", () => {
  assert.equal(figureMode("pictures"), "pictures");
  assert.equal(figureMode("none"), "none");
  assert.equal(figureMode("all"), "all");
  assert.equal(figureMode(undefined), "all");
  assert.equal(figureMode("<b>"), "all");
});

test("figuresHint: under 'Pictures in the text', why the text has no moments to draw (nothing on the default)", () => {
  assert.equal(figuresHint("all"), "");
  assert.equal(figuresHint(undefined), "");
  assert.match(figuresHint("pictures"), /^Moments with no picture yet are hidden/);
  assert.match(figuresHint("none"), /^No pictures or moments/);
  for (const v of ["pictures", "none"]) assert.ok(figuresHint(v).length <= 60, "one short line");
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
