// bookmap.js: the Book view's mapping between foliate's pages and the index's blocks (seq).
//   node tests/js/run_bookmap.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { itemOf, positionFor, readerMoved, savedCfi, seqAtFraction, seqOnBlankPage, seqOnScreen, spineStarts, tagSeqs, tapTurn, targetFor } =
  await import(join(here, "../../src/lorekeeper/web/static/js/bookmap.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// A spine as the server sends it: a cover with no blocks, two chapters, a non-linear note, a third chapter.
const items = [
  { spineChild: 0, href: "OEBPS/cover.xhtml", linear: true, first: null, count: 0 },
  { spineChild: 1, href: "OEBPS/ch1.xhtml", linear: true, first: 0, count: 10 },
  { spineChild: 2, href: "OEBPS/ch2.xhtml", linear: true, first: 10, count: 5 },
  { spineChild: 3, href: "OEBPS/notes.xhtml", linear: false, first: null, count: 0 },
  { spineChild: 4, href: "OEBPS/ch3.xhtml", linear: true, first: 15, count: 7 },
];
const TOTAL = 22;

test("spine starts: an item with no blocks sits where the next seq is", () => {
  assert.deepEqual(spineStarts(items), [0, 0, 10, 15, 15]);
  assert.deepEqual(spineStarts([]), []);
});

test("tagging: equal counts tag first + i; any difference leaves the section unmapped, never guessed", () => {
  assert.deepEqual(tagSeqs(5, items[2], "OEBPS/ch2.xhtml"), { mapped: true, seqs: [10, 11, 12, 13, 14] });
  const off = tagSeqs(6, items[2]);
  assert.equal(off.mapped, false);
  assert.deepEqual(off.seqs, []);
  assert.match(off.reason, /found 6 blocks, the server has 5/);
  assert.equal(tagSeqs(4, items[2]).mapped, false);
  assert.equal(tagSeqs(5, items[2], "OEBPS/other.xhtml").mapped, false);
  assert.equal(tagSeqs(5, undefined).mapped, false);
  assert.deepEqual(tagSeqs(0, items[0]), { mapped: true, seqs: [] });
  assert.equal(tagSeqs(3, items[3]).mapped, false);   // a non-linear item: the server counts none
});

// at: -1 the block's first character lies before the visible range, 0 on screen, 1 after it.
const b = (seq, at, holds = false) => ({ seq, at, holds });

test("paginated: a paragraph carried over from the page before is still being read, never finished", () => {
  // Block 3 began on the previous page and ends on this one; 4 and 5 start here. Its end is on screen, unread: the
  // position stays inside 3, so nothing anchored at 3 shows yet (finished mode, as the Scroll reader's top block).
  assert.equal(seqOnScreen([b(2, -1), b(3, -1, true), b(4, 0), b(5, 0), b(6, 1)], "paginated", 10), 3);
  // The page begins exactly with block 4.
  assert.equal(seqOnScreen([b(3, -1), b(4, 0, true), b(5, 0), b(6, 1)], "paginated", 10), 4);
  // The page begins between blocks (after a picture): the first block that starts on it.
  assert.equal(seqOnScreen([b(3, -1), b(4, 0), b(5, 0)], "paginated", 10), 4);
});

test("paginated: a page inside one long block is that block; a page with no block is the next one", () => {
  assert.equal(seqOnScreen([b(3, -1), b(4, -1, true), b(5, 1)], "paginated", 10), 4);
  assert.equal(seqOnScreen([b(3, -1), b(4, -1), b(5, 1)], "paginated", 10), 5);   // a picture page between 4 and 5
  assert.equal(seqOnScreen([b(8, -1), b(9, -1)], "paginated", 10), 10);            // after the section's last block
  assert.equal(seqOnScreen([], "paginated", 10), 10);
});

test("scrolled: the block under the top line, as the Read tab takes it", () => {
  assert.equal(seqOnScreen([b(2, -1), b(3, -1, true), b(4, 0), b(5, 1)], "scrolled", 10), 3);
  assert.equal(seqOnScreen([b(2, -1), b(3, 0, true), b(4, 0)], "scrolled", 10), 3);
  assert.equal(seqOnScreen([b(2, -1), b(4, 0), b(5, 1)], "scrolled", 10), 4);   // the top line falls between blocks
  assert.equal(seqOnScreen([b(2, -1), b(5, 1)], "scrolled", 10), 5);
});

test("unmapped: the block at the fraction through the section, rounded down, within the section", () => {
  assert.equal(seqAtFraction(0, 10, 5), 10);
  assert.equal(seqAtFraction(0.39, 10, 5), 11);
  assert.equal(seqAtFraction(0.4, 10, 5), 12);
  assert.equal(seqAtFraction(1, 10, 5), 14);
  assert.equal(seqAtFraction(NaN, 10, 5), 10);
  assert.equal(seqAtFraction(0.5, 15, 0), 15);   // no blocks: the next seq
});

test("a page with no text never moves the position forward", () => {
  // Section 10..39 (30 blocks). The reader is at block 26 and turns on to a full-page picture at fraction 0.6: nothing
  // on it is read, so the position stays at 26 (never the next section's first block, never block 28).
  assert.equal(seqOnBlankPage(0.6, 10, 30, 26), 26);
  // foliate's blank page after the section's end, on the way to the next one: still 26; the next section's first text
  // page commits.
  assert.equal(seqOnBlankPage(1, 10, 30, 26), 26);
  assert.equal(seqOnBlankPage(1, 10, 30, 39), 39);
  // The same picture page reached going back from block 35: back to the block at that fraction, rounded down.
  assert.equal(seqOnBlankPage(0.6, 10, 30, 35), 28);
  // Going back past the section's start: its first block. Unknown position: the section's first block.
  assert.equal(seqOnBlankPage(0, 10, 30, 40), 10);
  assert.equal(seqOnBlankPage(0.6, 10, 30, null), 10);
  assert.equal(seqOnBlankPage(NaN, 10, 30, 20), 10);
  assert.equal(seqOnBlankPage(0.5, 15, 0, 20), 15);   // a section with no blocks: where the next seq is
  assert.equal(seqOnBlankPage(0.5, 15, 0, 12), 12);
});

test("in: the spine item holding the seq, with the seq to find and the fraction to fall back on", () => {
  assert.deepEqual(targetFor(0, items, TOTAL), { index: 1, seq: 0, fraction: 0 });
  assert.deepEqual(targetFor(12, items, TOTAL), { index: 2, seq: 12, fraction: 0.4 });
  assert.deepEqual(targetFor(15, items, TOTAL), { index: 4, seq: 15, fraction: 0 });   // past the non-linear note
  assert.deepEqual(targetFor(TOTAL, items, TOTAL), { index: 4, seq: null, fraction: 1 });   // the end of the book
  assert.deepEqual(targetFor(-3, items, TOTAL), { index: 1, seq: 0, fraction: 0 });
  assert.equal(targetFor(0, [items[0]], 0), null);
  assert.equal(itemOf(14, items), 2);
  assert.equal(itemOf(99, items), -1);
});

test("out then in comes back to the same block", () => {
  for (let seq = 0; seq < TOTAL; seq++) {
    const t = targetFor(seq, items, TOTAL);
    const first = spineStarts(items)[t.index];
    assert.equal(t.seq, seq);
    assert.equal(seqAtFraction(t.fraction, first, items[t.index].count), seq);
  }
});

// Word counts per block, for the position.
const words = [5, 10, 10, 20];
const cum = words.reduce((a, w) => [...a, (a.at(-1) || 0) + w], []);
const total = cum.at(-1);
const start = (s) => (s <= 0 ? 0 : cum[s - 1] / total), end = (s) => cum[s] / total;

test("the position: blocks before the one on screen are read, it is not", () => {
  assert.deepEqual(positionFor(0, 4, start(0), end(0)), { p: 0, asks: false });
  const { p } = positionFor(2, 4, start(2), end(2));
  assert.ok(p > start(2) && p < end(2));
  assert.deepEqual(positionFor(4, 4, 1, 1), { p: 1, asks: false });
});

test("Book Orbit's line: a page turn up to the line stays at it; one past it asks first", () => {
  const line = start(2);   // Book Orbit says the reader is at the start of block 2
  assert.deepEqual(positionFor(2, 4, start(2), end(2), line), { p: start(2), asks: false });
  const past = positionFor(3, 4, start(3), end(3), line);
  assert.equal(past.asks, true);
  assert.ok(past.p > line);
  assert.equal(positionFor(1, 4, start(1), end(1), line).asks, false);
});

test("only the reader's own moves are committed", () => {
  for (const r of ["page", "snap", "scroll", null, undefined, "navigation"]) assert.equal(readerMoved(r, false), true, String(r));
  assert.equal(readerMoved("anchor", false, false), false);    // a re-layout keeping the block being read
  assert.equal(readerMoved("selection", false, false), false);
  assert.equal(readerMoved("page", true), false);       // anything while a navigation this view asked for is under way
  assert.equal(readerMoved("anchor", true, true), false);
});

test("a selection or focus that carries the page on is a move, whatever foliate calls it", () => {
  // Shift+Right Arrow extends a selection onto the next page: foliate scrolls with reason "anchor" and the block on
  // screen changes, so it is committed (and asks before passing Book Orbit's line).
  assert.equal(readerMoved("anchor", false, true), true);
  assert.equal(readerMoved("selection", false, true), true);
});

test("tap zones: the left and right thirds turn the page, the middle does not", () => {
  assert.equal(tapTurn(10, 390), -1);
  assert.equal(tapTurn(195, 390), 0);
  assert.equal(tapTurn(380, 390), 1);
  assert.equal(tapTurn(10, 390, true), 1);
  assert.equal(tapTurn(10, 0), 0);
});

test("a saved page is used only for the block the position is in", () => {
  const saved = { seq: 12, p: 0.5, cfi: "epubcfi(/6/6!/4/2,/1:0,/1:5)" };
  assert.equal(savedCfi(saved, 12), saved.cfi);
  assert.equal(savedCfi(saved, 13), null);
  assert.equal(savedCfi({ seq: 12 }, 12), null);
  assert.equal(savedCfi({ seq: 12, cfi: "javascript:1" }, 12), null);
  assert.equal(savedCfi(null, 12), null);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
