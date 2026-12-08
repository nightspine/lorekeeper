// bookfigures.js placement rules: where a figure goes in a page (dependency-free).  node tests/js/run_bookfigures.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { resolveSpot, insertionPoint } = await import(join(here, "../../src/lorekeeper/web/static/js/bookfigures.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

// The examples' chapter A is blocks 0..40; a figure's `own` is the chapter holding the anchor of what it shows.
const A = [0, 40];
test("a section not on screen: after the target", () => assert.equal(resolveSpot({ target: 12, own: A }), 12));
test("no own chapter: nothing is placed", () => {
  assert.equal(resolveSpot({ target: 12 }), null);
  assert.equal(resolveSpot({ target: 12, own: null, displayed: true, later: [14] }), null);
  assert.equal(resolveSpot({ target: 12, own: [20, 10] }), null);
});
test("a kept place wins, only inside its own chapter", () => {
  assert.equal(resolveSpot({ target: 12, own: A, kept: 9, displayed: true, later: [20] }), 9);
  assert.equal(resolveSpot({ target: 12, own: A, kept: 44, displayed: true, later: [44] }), null);
});
test("no target, or a target outside its chapter: nothing", () => {
  assert.equal(resolveSpot({ target: null, own: A }), null);
  assert.equal(resolveSpot({ target: 41, own: A }), null);
});
test("on screen, target already on a later page: there", () => assert.equal(resolveSpot({ target: 14, own: A, displayed: true, later: [14, 15] }), 14));
test("on screen, target on the page: the first block of a later page", () => assert.equal(resolveSpot({ target: 11, own: A, displayed: true, later: [14, 15] }), 14));
test("on screen, later blocks all before the target: wait", () => assert.equal(resolveSpot({ target: 20, own: A, displayed: true, later: [14, 15] }), null));
test("on screen, no later page in the section: wait", () => assert.equal(resolveSpot({ target: 11, own: A, displayed: true, later: [] }), null));
test("on screen, the next page starts past the chapter: wait, never the next chapter or the page being read", () => {
  assert.equal(resolveSpot({ target: 14, own: [0, 20], displayed: true, later: [30, 31] }), null);
  assert.equal(resolveSpot({ target: 14, own: [0, 20], displayed: true, later: [18, 30] }), 18);
});
test("a figure of an earlier chapter is never pulled onto a later page of the section on screen", () => {
  // The Devils: A Draw Is Enough's plate (its last block, 3016) while Strange Bedfellows (3018..3074) is on screen.
  assert.equal(resolveSpot({ target: 3016, own: [2875, 3016], displayed: true, later: [3043, 3044, 3049] }), null);
  // ...and in its own section, not on screen, it goes after its own block.
  assert.equal(resolveSpot({ target: 3016, own: [2875, 3016] }), 3016);
  // A turning point on a chapter's last page, met after the page turn: it stays in its chapter.
  assert.equal(resolveSpot({ target: 2630, own: [2485, 2630], displayed: true, later: [2642, 2652] }), null);
});
test("on screen, a target block that ends on the page being read: right after it, only inside its own chapter", () => {
  // A key moment of the page on screen: right after its passage (only what follows it on the page moves).
  assert.equal(resolveSpot({ target: 11, own: A, displayed: true, later: [14, 15], onPage: true }), 11);
  assert.equal(resolveSpot({ target: 41, own: [0, 41], displayed: true, later: [50], onPage: true }), 41);
  // Never outside its chapter, and a kept place still wins.
  assert.equal(resolveSpot({ target: 44, own: A, displayed: true, later: [50], onPage: true }), null);
  assert.equal(resolveSpot({ target: 11, own: A, kept: 12, displayed: true, later: [14], onPage: true }), 12);
  // Not on the page: the old rule (a later page, else wait).
  assert.equal(resolveSpot({ target: 11, own: A, displayed: true, later: [14, 15], onPage: false }), 14);
});
const node = (name, parent = null) => ({ nodeType: 1, localName: name, parentNode: parent });
test("a block in a list goes after the list", () => {
  const ul = node("ul", node("body")); const li = node("li", ul);
  assert.equal(insertionPoint(li), ul);
});
test("a plain paragraph goes after itself", () => { const p = node("p", node("body")); assert.equal(insertionPoint(p), p); });

process.exit(failed ? 1 : 0);
