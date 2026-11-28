// Rules for choosing a name and merging by hand (js/namemerge.js).
import assert from "node:assert/strict";
import { candidates, countsLine, earlierPrimary, isDisplayName, keepAndDrop, mergeWarnings, nameOptions, shownFromLine, visibleCounts } from "../../src/lorekeeper/web/static/js/namemerge.js";

let n = 0;
const test = (name, fn) => { fn(); n += 1; };
const ords = new Map([["a1", 0], ["a5", 4], ["a9", 8]]);
const names = [{ value: "The stranger", kind: "primary", from: "a1" }, { value: "Gabriel", kind: "primary", from: "a9" }, { value: "Gabe", kind: "alias", from: "a5" }];

test("display name check folds case and spaces", () => assert.ok(isDisplayName(" gabriel ", "Gabriel")));
test("earlier primary before the chosen name's point", () => {
  const r = earlierPrimary(names, ords, "Gabriel");
  assert.equal(r.shown.from, "a9"); assert.equal(r.before.value, "The stranger");
  assert.equal(shownFromLine("Chapter 7", r.before.value), "Shown from Chapter 7, where the book first uses it; before that, The stranger.");
});
test("no earlier primary, nothing to say", () => assert.equal(earlierPrimary(names, ords, "The stranger").before, null));
test("a later primary is not an earlier one", () => assert.equal(earlierPrimary(names, ords, "The stranger").before, null));
test("an unknown display name gives nothing", () => assert.deepEqual(earlierPrimary(names, ords, "Nobody"), { shown: null, before: null }));

const view = {
  entities: [
    { id: "a", type: "person", name: "Mina", aliases: ["Wilhelmina"], facets: [1, 2] },
    { id: "b", type: "place", name: "Whitby", aliases: [], facets: [] },
    { id: "c", type: "person", name: "Lucy", aliases: [], facets: [1] },
  ],
  relations: [{ src: "a", dst: "c" }, { src: "b", dst: "c" }],
  events: [{ entities: ["a", "c"] }, { entities: ["c"] }],
};
test("keep is the entry met first, whatever the order asked", () => {
  assert.equal(keepAndDrop(view, "c", "a")[0].id, "a");
  assert.equal(keepAndDrop(view, "a", "c")[1].id, "c");
});
test("search: same type first, never itself, aliases match", () => {
  assert.deepEqual(candidates(view, "a").map((e) => e.id), ["c", "b"]);
  assert.deepEqual(candidates(view, "c", "wilhel").map((e) => e.id), ["a"]);
  assert.deepEqual(candidates(view, "a", "zzz"), []);
});
test("counts are what the view lists", () => {
  assert.deepEqual(visibleCounts(view, "c"), { details: 1, connections: 2, events: 2 });
  assert.equal(countsLine({ details: 1, connections: 2, events: 0 }), "1 detail, 2 connections, 0 events");
});
test("name options are the two display names, once", () => {
  assert.deepEqual(nameOptions(view.entities[0], view.entities[2]), ["Mina", "Lucy"]);
  assert.deepEqual(nameOptions({ name: "X" }, { name: "x" }), ["X"]);
});
test("warnings: different meeting points, and a pair marked not the same", () => {
  const at = { a: "1", b: "2", c: "1" };
  assert.deepEqual(mergeWarnings("a", "c", (i) => at[i], []), []);
  assert.equal(mergeWarnings("a", "b", (i) => at[i], []).length, 1);
  const both = mergeWarnings("a", "b", (i) => at[i], [["b", "a"]]);
  assert.equal(both.length, 2); assert.match(both[1], /not the same/);
  assert.deepEqual(mergeWarnings("a", "c", (i) => at[i], [["a", "c"]]), ["You had marked these as not the same; merging removes that."]);
  assert.deepEqual(mergeWarnings("a", "b", () => null, undefined), []);
});
console.log(`namemerge: ${n} passed`);
