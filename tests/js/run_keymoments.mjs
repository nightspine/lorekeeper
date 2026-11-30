// keymoments.js: the Read tab's figures for key moments.
//   node tests/js/run_keymoments.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { END, KEY_CAP, KEY_GAP_BLOCKS, figureAspect, figureMode, figureSpot, inlineMoments, keyMoments, noteReveals, plateAfter, positionAt } = await import(join(here, "../../src/lorekeeper/web/static/js/keymoments.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// An event: its anchor's ordinal and block go up together, as in a book.
let n = 0;
const ev = (id, kind, seq, chapter = "c1", entities = []) => ({ id, kind, seq, ord: seq, chapter, entities, i: n++ });
const ids = (xs) => xs.map((x) => x.id);

test("the constants are the brief's", () => {
  assert.equal(KEY_CAP, 2);
  assert.equal(KEY_GAP_BLOCKS, 20);
});

test("the main moment is the chapter's first turning point in reading order", () => {
  const evs = [ev("a", undefined, 10, "c1", ["x", "y", "z"]), ev("b", "turn", 12), ev("c", "turn", 14)];
  assert.deepEqual(keyMoments(evs), [{ id: "b", chapter: "c1", main: true }]);
});

test("reading order is the anchor ordinal, whatever order the events come in", () => {
  const evs = [ev("late", "turn", 40), ev("early", "turn", 5)];
  assert.deepEqual(ids(keyMoments(evs)), ["early", "late"]);
  assert.equal(keyMoments(evs)[0].main, true);
});

test("one more turning point only at least KEY_GAP_BLOCKS blocks after the previous key one", () => {
  const near = [ev("t1", "turn", 10), ev("t2", "turn", 10 + KEY_GAP_BLOCKS - 1)];
  assert.deepEqual(ids(keyMoments(near)), ["t1"]);
  const far = [ev("t1", "turn", 10), ev("t2", "turn", 10 + KEY_GAP_BLOCKS - 1), ev("t3", "turn", 10 + KEY_GAP_BLOCKS)];
  assert.deepEqual(ids(keyMoments(far)), ["t1", "t3"]);
  assert.deepEqual(keyMoments(far).map((k) => k.main), [true, false]);
});

test("at most KEY_CAP a chapter", () => {
  const evs = [0, 30, 60, 90, 120].map((s, i) => ev(`t${i}`, "turn", s));
  assert.deepEqual(ids(keyMoments(evs)), ["t0", "t1"]);
});

test("a chapter with no turning point: the non-minor event naming the most entries, ties to the earliest", () => {
  const evs = [ev("p1", undefined, 1, "c1", ["a"]), ev("m", "minor", 2, "c1", ["a", "b", "c", "d"]),
    ev("p2", undefined, 3, "c1", ["a", "b"]), ev("p3", "plot", 4, "c1", ["c", "d"])];
  assert.deepEqual(keyMoments(evs), [{ id: "p2", chapter: "c1", main: true }]);
  // A name listed twice counts once.
  assert.deepEqual(ids(keyMoments([ev("q1", undefined, 1, "c1", ["a", "a", "a"]), ev("q2", undefined, 2, "c1", ["a", "b"])])), ["q2"]);
  // No entries at all: still the earliest non-minor event.
  assert.deepEqual(ids(keyMoments([ev("r1", undefined, 1), ev("r2", undefined, 2)])), ["r1"]);
});

test("a chapter of small moments only has no key moment", () => {
  assert.deepEqual(keyMoments([ev("m1", "minor", 1, "c1", ["a"]), ev("m2", "minor", 30, "c1", ["a", "b"])]), []);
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
  assert.deepEqual(prev, ["t1", "t2"]);
});

test("a prefix with no turning point keeps the fallback; once the turn is reached it is the main moment and the fallback goes", () => {
  const all = [ev("busy", undefined, 5, "c1", ["a", "b", "c"]), ev("quiet", undefined, 8, "c1", ["a"]), ev("turn", "turn", 30, "c1", ["a"])];
  assert.deepEqual(keyMoments(all.slice(0, 2)), [{ id: "busy", chapter: "c1", main: true }]);
  assert.deepEqual(ids(inlineMoments(all.slice(0, 2))), ["busy"]);
  assert.deepEqual(keyMoments(all), [{ id: "turn", chapter: "c1", main: true }]);
  assert.deepEqual(ids(inlineMoments(all)), ["turn"]);
  // A picture of the old fallback still shows; it is no longer a key moment.
  assert.deepEqual(inlineMoments(all, { pictured: new Set(["busy"]) }).map((x) => [x.id, x.key]), [["busy", false], ["turn", true]]);
});

test("Pictures off: no figure at all, no picture and no draw line standing in for one", () => {
  const evs = [ev("t1", "turn", 10), ev("p", undefined, 12, "c1", ["a"]), ev("t2", "turn", 40)];
  assert.deepEqual(inlineMoments(evs, { picturesOn: false }), []);
  assert.deepEqual(inlineMoments(evs, { picturesOn: false, pictured: new Set(["t1", "p"]) }), []);
  assert.deepEqual(inlineMoments(evs, { picturesOn: false, placeholders: false, pictured: new Set(["t1"]) }), []);
  assert.deepEqual(ids(inlineMoments(evs, { picturesOn: true, pictured: new Set(["p"]) })), ["t1", "p", "t2"]);
});

test("the same input gives the same output, ties broken by the order given", () => {
  const a = ev("same1", "turn", 7), b = ev("same2", "turn", 7);
  assert.deepEqual(ids(keyMoments([a, b])), ["same1"]);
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

test("inline: a visible plate takes the main moment's place, a picture of it still shows", () => {
  const evs = [ev("t1", "turn", 10, "c1"), ev("t2", "turn", 40, "c1"), ev("u1", "turn", 60, "c2")];
  assert.deepEqual(ids(inlineMoments(evs, { plated: new Set(["c1"]) })), ["t2", "u1"]);
  assert.deepEqual(ids(inlineMoments(evs, { plated: new Set(["c1"]), pictured: new Set(["t1"]) })), ["t1", "t2", "u1"]);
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

test("figureSpot: at load or after a jump, after the paragraph that follows the anchor, else the chapter's end", () => {
  assert.equal(figureSpot(12, 40, false, 90, 13), 13);
  assert.equal(figureSpot(12, null, false, 90, 13), 13);
  // The anchor is its chapter's last block: at the chapter's end.
  assert.equal(figureSpot(12, 40, false, 90, null), END);
  assert.equal(END, "end");
});

test("figureSpot: revealed while reading, the first boundary below the screen after the anchor", () => {
  assert.equal(figureSpot(12, 40, true, 90), 40);
  // The anchor itself reaches below the screen (a long paragraph): right after it.
  assert.equal(figureSpot(12, 12, true, 90), 12);
  assert.equal(figureSpot(12, 3, true, 90), 12);
  // Nothing below the screen (the text ends on screen): after the last loaded block.
  assert.equal(figureSpot(12, null, true, 90), 90);
  assert.equal(figureSpot(12, null, true, null), 12);
  assert.equal(figureSpot(null, 40, true, 90), null);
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

test("noteReveals: an event the scroll reveals keeps that mark until its picture comes, a moment read before does not", () => {
  const log = new Map();
  const a = ev("a", "turn", 10), b = ev("b", "turn", 51);
  // At load (not reading): what is visible was not revealed by scrolling.
  noteReveals(log, [a], { reading: false, fromSeq: null });
  assert.equal(log.get("a"), false);
  // The reader scrolls from block 49 past block 51: b is revealed by the scroll.
  noteReveals(log, [a, b], { reading: true, fromSeq: 49 });
  assert.equal(log.get("b"), true);
  // A later paint (the art set came back with b's picture; the position is now at block 53): b keeps its mark, and a,
  // read long before, stays unmarked even though the reader is scrolling.
  noteReveals(log, [a, b], { reading: true, fromSeq: 53 });
  assert.equal(log.get("b"), true);
  assert.equal(log.get("a"), false);
  // This is the decision read.js makes with figureSpot: b below the screen, a after its anchor.
  assert.equal(figureSpot(b.seq, 60, log.get("b"), 90), 60);
  assert.equal(figureSpot(a.seq, 60, log.get("a"), 90, 11), 11);
});

test("noteReveals: moving back forgets an event; seen again after a jump it is not marked", () => {
  const log = new Map();
  const b = ev("b", "turn", 51);
  noteReveals(log, [b], { reading: true, fromSeq: 49 });
  noteReveals(log, [], { reading: true, fromSeq: 60 });
  assert.equal(log.has("b"), false);
  noteReveals(log, [b], { reading: false, fromSeq: 40 });
  assert.equal(log.get("b"), false);
  // No previous paint: never marked.
  assert.equal(noteReveals(new Map(), [b], { reading: true, fromSeq: null }).get("b"), false);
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

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
