// bookfigures.js placement rules: where a figure goes in a page (dependency-free).  node tests/js/run_bookfigures.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { resolveSpot, insertionPoint } = await import(join(here, "../../src/lorekeeper/web/static/js/bookfigures.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

test("a section not on screen: after the target", () => assert.equal(resolveSpot({ target: 12 }), 12));
test("a kept place wins", () => assert.equal(resolveSpot({ target: 12, kept: 9, displayed: true, later: [20] }), 9));
test("no target: nothing", () => assert.equal(resolveSpot({ target: null }), null));
test("on screen, target already on a later page: there", () => assert.equal(resolveSpot({ target: 14, displayed: true, later: [14, 15] }), 14));
test("on screen, target on the page: the first block of a later page", () => assert.equal(resolveSpot({ target: 11, displayed: true, later: [14, 15] }), 14));
test("on screen, later blocks all before the target: wait", () => assert.equal(resolveSpot({ target: 20, displayed: true, later: [14, 15] }), null));
test("on screen, no later page in the section: wait", () => assert.equal(resolveSpot({ target: 11, displayed: true, later: [] }), null));

test("on screen, the next page starts past the chapter: wait, never the next chapter or the page being read", () => {
  assert.equal(resolveSpot({ target: 14, displayed: true, later: [30, 31], limit: 20 }), null);
  assert.equal(resolveSpot({ target: 14, displayed: true, later: [18, 30], limit: 20 }), 18);
});
test("a figure that arrived by page turns waits for the section on screen and never goes behind the reader", () => {
  // its own section is not on screen: nothing there
  assert.equal(resolveSpot({ target: 41, arrived: true }), null);
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: false, later: [50] }), null);
  // the section on screen, whose blocks all come after the target: the first block that starts on a later page
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: true, later: [44, 46] }), 44);
  // no later page in the section yet: wait for the next turn
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: true, later: [] }), null);
  // its own chapter's limit never holds it back (it is met in the next chapter)
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: true, later: [44], limit: 41 }), 44);
  // a target already on a later page is the place; a kept place wins
  assert.equal(resolveSpot({ target: 45, arrived: true, displayed: true, later: [44, 45] }), 45);
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: true, later: [44], kept: 44 }), 44);
  assert.equal(resolveSpot({ target: 41, arrived: true, displayed: false, kept: 44 }), 44);
});
test("the chapter-end button: where its section is not on screen, after the chapter's last block; on screen only if that block starts on a later page", () => {
  assert.equal(resolveSpot({ target: 41, limit: 41 }), 41);
  assert.equal(resolveSpot({ target: 41, limit: 41, displayed: true, later: [38, 41, 50] }), 41);
  assert.equal(resolveSpot({ target: 41, limit: 41, displayed: true, later: [50] }), null);   // never in the next chapter, never on an earlier page
  // The block is on the page being read (or after its first block): the button goes right after it, only later text moves
  assert.equal(resolveSpot({ target: 41, limit: 41, displayed: true, later: [50], onScreenFrom: 36 }), 41);
  assert.equal(resolveSpot({ target: 41, limit: 41, displayed: true, later: [50], onScreenFrom: 41 }), 41);
  assert.equal(resolveSpot({ target: 41, limit: 41, displayed: true, later: [50], onScreenFrom: 42 }), null);   // the page starts after it
});
const node = (name, parent = null) => ({ nodeType: 1, localName: name, parentNode: parent });
test("a block in a list goes after the list", () => {
  const ul = node("ul", node("body")); const li = node("li", ul);
  assert.equal(insertionPoint(li), ul);
});
test("a plain paragraph goes after itself", () => { const p = node("p", node("body")); assert.equal(insertionPoint(p), p); });

process.exit(failed ? 1 : 0);
