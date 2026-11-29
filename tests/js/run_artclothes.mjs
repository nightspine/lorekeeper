// artclothes.js: what each scene figure wears, as the figure lines and the Fix form's "Clothes are wrong" rows show it.
//   node tests/js/run_artclothes.mjs [vectors.json]   (vectors: [{clothes, text, kept}] from art.Illustrator.clothes_in)
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { CLOTHES_CHARS, clothesAsked, clothesButton, clothesFault, clothesIn, clothesOf, dressedFigures, figureText, panelsOf } =
  await import(join(here, "../../src/lorekeeper/web/static/js/artclothes.js"));
const { cleanFaults, fixBody } = await import(join(here, "../../src/lorekeeper/web/static/js/artfix.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("the line without clothes is today's line", () => {
  assert.equal(figureText("A", "Mina"), "Figure A is Mina");
  assert.equal(figureText("B", null), "Figure B");
  assert.equal(figureText("A", "Mina", "   "), "Figure A is Mina");
});
test("the line with clothes", () => {
  assert.equal(figureText("A", "Mina", "a grey travelling dress and a cloak"), "Figure A is Mina, in a grey travelling dress and a cloak.");
  assert.equal(figureText("A", "Mina", "a nightdress."), "Figure A is Mina, in a nightdress.");
  assert.equal(figureText("C", null, "plain working clothes"), "Figure C, in plain working clothes.");
  assert.equal(figureText("A", "Jonathan", "a travelling coat", [2, 3]), "Figure A is Jonathan, in a travelling coat (panels 2 and 3).");
  assert.equal(figureText("A", "Jonathan", "a coat.", [1, 2, 4]), "Figure A is Jonathan, in a coat (panels 1, 2 and 4).");
  assert.equal(figureText("A", "Jonathan", "a coat", [5]), "Figure A is Jonathan, in a coat (panel 5).");
});
test("clothes are read from a record or reply, checked", () => {
  assert.equal(clothesOf({ clothes: "  a dark  coat " }), "a dark coat");
  assert.equal(clothesOf({ clothes: 3 }), "");
  assert.equal(clothesOf({}), "");
  assert.equal(clothesOf(null), "");
  assert.equal(clothesOf({ clothes: "x".repeat(CLOTHES_CHARS + 1) }), "");
  assert.equal(clothesOf({ clothes: "x".repeat(CLOTHES_CHARS) }).length, CLOTHES_CHARS);
  assert.deepEqual(panelsOf({ panels: [3, 1, 3, 0, 2.5, "4", 13] }), [1, 3]);
  assert.deepEqual(panelsOf({ panels: "1" }), []);
});
test("the sheet shows clothes only while the prompt carries them", () => {
  const body = "Figure A, a young woman in a grey travelling dress and a dark cloak, stands on the cliff.";
  assert.equal(clothesIn("a grey travelling dress and a cloak", body), true);
  assert.equal(clothesIn("a grey travelling dress and a cloak", "Figure A, a young woman in a white nightdress, stands."), false);
  assert.equal(clothesIn("a grey travel-dress", "a grey travelling dress"), true);   // endings allowed
  assert.equal(clothesIn("the", body), false);                                       // no content word: nothing carried
});
test("the Fix form offers only dressed figures, in label order", () => {
  const figs = [{ label: "B", entity: "count", clothes: "a long black cloak" }, { label: "A", entity: "jonathan" },
    { label: "Z", entity: "x", clothes: "a coat" }, { label: "C", clothes: "a hat" }, null];
  assert.deepEqual(dressedFigures(figs), [{ label: "B", entity: "count", clothes: "a long black cloak" }, { label: "C", entity: "", clothes: "a hat" }]);
  assert.deepEqual(dressedFigures(undefined), []);
  assert.equal(clothesButton("A", "Mina"), "Clothes are wrong for Mina");
  assert.equal(clothesButton("A", null), "Clothes are wrong for figure A");
});
test("the clothes row is a major fault for that figure, and fits the route's limits", () => {
  const r = clothesFault("A", "a grey travelling dress and a cloak.");
  assert.deepEqual(r, { what: "Figure A should be wearing: a grey travelling dress and a cloak.", where: "figure A", severity: "major" });
  const long = clothesFault("B", "w".repeat(CLOTHES_CHARS));
  assert.ok(long.what.length <= 200, String(long.what.length));        // art.FAULT_CHARS: the whole clothes text fits
  assert.equal(cleanFaults([long])[0].what.replace(/\.$/, ""), long.what.replace(/\.$/, ""));
  // sent as the other faults are, the closing stop dropped (art._cut_words)
  assert.deepEqual(fixBody([r], "").faults[0], { what: r.what.replace(/\.$/, ""), where: "figure A", severity: "major" });
  assert.equal(clothesAsked([r], "A"), true);
  assert.equal(clothesAsked([r], "B"), false);
  assert.equal(clothesAsked([{ what: "Figure A should be wearing: x.", where: "" }], "A"), false);
  assert.equal(clothesAsked(null, "A"), false);
});

const file = process.argv[2];
if (file) {
  const vectors = JSON.parse(readFileSync(file, "utf8"));
  test(`clothesIn matches art.Illustrator.clothes_in on ${vectors.length} cases`, () => {
    for (const v of vectors) assert.equal(clothesIn(v.clothes, v.text), v.kept, JSON.stringify(v));
  });
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
