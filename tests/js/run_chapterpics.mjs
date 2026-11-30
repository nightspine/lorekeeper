// chapterpics.js: what a Chapters row and the Overview show.   node tests/js/run_chapterpics.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { doneWhere, overviewPicture, rowPictures } = await import(join(here, "../../src/lorekeeper/web/static/js/chapterpics.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const pic = (id, kind, ord) => ({ rec: { id, kind, target: id }, ord });
const ids = (l) => l.map((p) => p.rec.id);

test("plates, then events in reading order, then the latest comic", () => {
  const out = rowPictures({ plates: [pic("pl2", "plate", 9), pic("pl1", "plate", 5)], events: [pic("e2", "event", 8), pic("e1", "event", 3)],
    comics: [pic("c1", "comic", 4), pic("c2", "comic", 7)] });
  assert.deepEqual(ids(out), ["pl1", "pl2", "e1", "e2", "c2"]);
});
test("a chapter being read: only events, as drawn from its row", () => {
  assert.deepEqual(ids(rowPictures({ events: [pic("pcba4699d", "event", 2), pic("pa2d122a9", "event", 6)] })), ["pcba4699d", "pa2d122a9"]);
});
test("nothing, and no id twice", () => {
  assert.deepEqual(rowPictures(), []);
  assert.deepEqual(ids(rowPictures({ plates: [pic("a", "plate", 1)], events: [pic("a", "plate", 1)] })), ["a"]);
});
test("overview: latest plate, else latest event picture", () => {
  assert.equal(overviewPicture({ plates: [pic("p1", "plate", 1), pic("p2", "plate", 4)], events: [pic("e", "event", 9)] }).rec.id, "p2");
  assert.equal(overviewPicture({ events: [pic("e1", "event", 2), pic("e2", "event", 5)] }).rec.id, "e2");
  assert.equal(overviewPicture({}), null);
});
test("doneWhere", () => {
  assert.equal(doneWhere("plate"), null);
  assert.match(doneWhere("event"), /Timeline and with the chapter's pictures/);
  assert.ok(doneWhere("comic"));
  assert.equal(doneWhere("portrait"), null);
});
process.exit(failed ? 1 : 0);
