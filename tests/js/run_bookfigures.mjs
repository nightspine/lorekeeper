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
const node = (name, parent = null) => ({ nodeType: 1, localName: name, parentNode: parent });
test("a block in a list goes after the list", () => {
  const ul = node("ul", node("body")); const li = node("li", ul);
  assert.equal(insertionPoint(li), ul);
});
test("a plain paragraph goes after itself", () => { const p = node("p", node("body")); assert.equal(insertionPoint(p), p); });

process.exit(failed ? 1 : 0);
