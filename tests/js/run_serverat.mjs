// serverat.js: the position query sent with every request the server gates (manifest, picture files, toc, edition, read).
//   node tests/js/run_serverat.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { WHOLE, floorP, currentAt, positionPairs, positionQuery, withPosition } = await import(join(js, "serverat.js"));
const { isArtBase, variantUrl, srcsetFor, sizedUrl } = await import(join(js, "artsrc.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("the book being read sends p, finished and its index", () => {
  assert.equal(positionQuery(currentAt(0.03, []), "k1"), "p=0.03&finished=&i=k1");
  assert.equal(positionQuery(currentAt(0.4, ["b1", "b2"]), "k2"), "p=0.4&finished=b1%2Cb2&i=k2");
});
test("p is floored at 6 decimals, never rounded up", () => {
  assert.equal(floorP(0.9534053744127404), 0.953405);
  assert.equal(floorP(0.30000000000000004), 0.3);
  assert.equal(floorP(0.57), 0.57);
  assert.equal(floorP(0.9999999), 0.999999);
  assert.equal(floorP(1), 1);
  assert.equal(floorP(0), 0);
  assert.equal(floorP("a3"), "a3");
  assert.equal(positionQuery(currentAt(0.9534053744127404, []), "k"), "p=0.953405&finished=&i=k");
  assert.deepEqual(currentAt(0.9999999, []).finished, ["all"]);
  for (const v of [0.1234567, 0.7777777, 0.0000009, 0.5000001]) assert.ok(floorP(v) <= v);
});
test("a move back changes the query", () => {
  assert.notEqual(positionQuery(currentAt(0.4, []), "k"), positionQuery(currentAt(0.1, []), "k"));
});
test("a finished book, or the end, is finished=all", () => {
  assert.equal(positionQuery(WHOLE, "book1"), "finished=all&i=book1");
  assert.equal(positionQuery(currentAt(1, ["b1"]), "k"), "p=1&finished=all%2Cb1&i=k");
  assert.deepEqual(currentAt(0.99995, []).finished, ["all"]);
});
test("no position, no query", () => {
  assert.equal(positionQuery(null, "k"), "");
  assert.equal(positionQuery({}, "k"), "");
  assert.equal(withPosition("/api/x", null), "/api/x");
});
test("withPosition keeps the url's own query", () => {
  assert.equal(withPosition("/api/x?style=ink", currentAt(0.2), "k"), "/api/x?style=ink&p=0.2&finished=&i=k");
  assert.deepEqual(positionPairs({ p: "a3", finished: ["x"] }), [["p", "a3"], ["finished", "x"]]);
});
test("a picture file url with a position still gets its variants", () => {
  const u = `/api/art/${"a".repeat(64)}/ink/p1234abcd?${positionQuery(currentAt(0.3), "k")}`;
  assert.equal(isArtBase(u), true);
  assert.equal(variantUrl(u, 320), `${u}&w=320`);
  assert.ok(srcsetFor(u).startsWith(`${u}&w=160 160w`));
  assert.equal(sizedUrl(u, 640), `${u}&w=640`);
  assert.equal(isArtBase(`${u}&w=160`), false);
});
process.exit(failed ? 1 : 0);
