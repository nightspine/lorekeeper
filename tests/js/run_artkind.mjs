// artkind.js: an entry picture's frame and default shape by the entry's type.   node tests/js/run_artkind.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
const here = dirname(fileURLToPath(import.meta.url));
const { KIND_OF_TYPE, SHAPE_OF, frameFor, pictureNoun, shapeFor } = await import(join(here, "../../src/lorekeeper/web/static/js/artkind.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("a group is still kind portrait on the wire", () => {
  assert.deepEqual(KIND_OF_TYPE, { person: "portrait", creature: "portrait", group: "portrait", place: "place", object: "thing" });
});
test("shape by type: person portrait, creature square, group landscape", () => {
  assert.equal(shapeFor("portrait", "person"), "portrait");
  assert.equal(shapeFor("portrait", "creature"), "square");
  assert.equal(shapeFor("portrait", "group"), "landscape");
});
test("an unknown or missing type keeps the kind's shape", () => {
  for (const t of [null, undefined, ""]) assert.equal(shapeFor("portrait", t), "portrait", String(t));
});
test("any other type framed as a group is landscape, as on the server", () => {
  for (const t of ["concept", "term", "organization"]) {
    assert.equal(frameFor("portrait", t), "group", t);
    assert.equal(shapeFor("portrait", t), "landscape", t);
  }
});
test("other kinds keep SHAPE_OF whatever the type", () => {
  for (const [k, v] of Object.entries(SHAPE_OF)) for (const t of [null, "person", "creature", "group"]) {
    if (k === "portrait" && t) continue;
    assert.equal(shapeFor(k, t), v, `${k}/${t}`);
  }
  assert.equal(shapeFor("place", "place"), "landscape");
  assert.equal(shapeFor("thing", "object"), "landscape");
  assert.equal(shapeFor("comic", null), "portrait");
  assert.equal(shapeFor("nonsense", null), "landscape");
});
test("frame mirrors art.frame_for", () => {
  assert.equal(frameFor("portrait", "person"), "bust");
  assert.equal(frameFor("portrait", null), "bust");
  assert.equal(frameFor("portrait", undefined), "bust");
  assert.equal(frameFor("portrait", "creature"), "creature");
  assert.equal(frameFor("portrait", "group"), "group");
  assert.equal(frameFor("portrait", "organization"), "group");
  assert.equal(frameFor("place", "place"), "place");
  assert.equal(frameFor("thing", "object"), "thing");
  for (const k of ["plate", "event", "comic"]) assert.equal(frameFor(k, "group"), "scene");
  assert.equal(frameFor("nonsense", "person"), null);
});
test("a group's pictures are never portraits", () => {
  assert.equal(pictureNoun("person"), "portrait");
  assert.equal(pictureNoun("creature"), "portrait");
  for (const t of ["group", "place", "object", null]) assert.equal(pictureNoun(t), "picture", String(t));
});
process.exit(failed ? 1 : 0);
