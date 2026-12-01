// artportraits.js: the portraits a scene draws first, in words.   node tests/js/run_artportraits.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { cleanPortraitsFirst, portraitsPriceOf, nameList, totalPrice, portraitsLine, drewLine, priceStands } =
  await import(join(here, "../../src/lorekeeper/web/static/js/artportraits.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("the list keeps only well-formed items, once each", () => {
  assert.deepEqual(cleanPortraitsFirst([{ entity: "lucy", anchor: "a1" }, { entity: "lucy" }, { entity: 5 }, null, { entity: "bad id" }]),
    [{ entity: "lucy", anchor: "a1" }]);
  assert.deepEqual(cleanPortraitsFirst(undefined), []);
  assert.deepEqual(cleanPortraitsFirst({}), []);
});
test("the price is a number or unknown", () => {
  assert.equal(portraitsPriceOf(0.07), 0.07);
  assert.equal(portraitsPriceOf(null), null);
  assert.equal(portraitsPriceOf("0.07"), null);
});
test("names", () => {
  assert.equal(nameList(["Lucy"]), "Lucy");
  assert.equal(nameList(["Lucy", "Renfield"]), "Lucy and Renfield");
  assert.equal(nameList(["A", "B", "C"]), "A, B and C");
});
test("the total is the scene's plus the portraits', unknown if either is", () => {
  assert.equal(totalPrice(0.04, 0.07, 2), 0.04 + 0.07);
  assert.equal(totalPrice(0.04, null, 2), null);
  assert.equal(totalPrice(null, 0.07, 1), null);
  assert.equal(totalPrice(0.04, null, 0), 0.04);
});
test("the line names the portraits and prices them", () => {
  const list = [{ entity: "lucy" }, { entity: "renfield" }];
  const name = (e) => ({ lucy: "Lucy", renfield: "Renfield" })[e] || null;
  assert.equal(portraitsLine({ list, price: 0.07, name }), "Also draws 2 portraits first: Lucy and Renfield, about 7 cents.");
  assert.equal(portraitsLine({ list: [{ entity: "x" }], price: null, name }), "Also draws 1 portrait first: a character, price unknown.");
  assert.equal(portraitsLine({ list: [], price: 0 }), "");
});
test("a name not visible is never shown", () => {
  assert.equal(portraitsLine({ list: [{ entity: "secret" }], price: 0.03, name: () => null }), "Also draws 1 portrait first: a character, about 3 cents.");
});
test("declined", () => {
  assert.match(portraitsLine({ list: [{ entity: "a" }, { entity: "b" }], price: 0.07, declined: true }), /^The scene is drawn without the 2 portraits/);
});
test("the done line", () => {
  assert.equal(drewLine([{}, {}]), "Drew 2 portraits first.");
  assert.equal(drewLine([{}]), "Drew 1 portrait first.");
  assert.equal(drewLine([]), "");
  assert.equal(drewLine(undefined), "");
});
test("the portraits price holds across shape, not across quality or model", () => {
  const asked = { quality: "standard", model: "g/m1" };
  assert.equal(priceStands(asked, { quality: "standard", model: "g/m1" }), true);
  assert.equal(priceStands(asked, { quality: "draft", model: "g/m1" }), false);
  assert.equal(priceStands(asked, { quality: "standard", model: "g/m2" }), false);
  assert.equal(priceStands(null, { quality: "standard", model: "g/m1" }), false);
});
process.exit(failed ? 1 : 0);
