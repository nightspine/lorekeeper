// artremoved.js: the Delete confirm's words, the removed list's checks and "Removed 12 minutes ago".
//   node tests/js/run_artremoved.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { finishedMemoryKey, removedAt, cleanRemoved, deleteMessage, deleteTitle, removedAgo, removedCaption, UNDO_LINGER } =
  await import(join(here, "../../src/lorekeeper/web/static/js/artremoved.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("deleteTitle names the picture by the caption", () => {
  assert.equal(deleteTitle("Chapter 60: Dragon's Maw", "plate"), "Delete the picture of Chapter 60: Dragon's Maw?");
  assert.equal(deleteTitle("Mina, Chapter 3", "portrait"), "Delete Mina's portrait?");
  assert.equal(deleteTitle("The Castle, Chapter 2", "place"), "Delete the picture of The Castle?");
  assert.equal(deleteTitle("", "plate"), "Delete this picture?");
  assert.equal(deleteTitle(null), "Delete this picture?");
});
test("an unread chapter stays masked because the caption is", () => {
  assert.equal(deleteTitle("Chapter 7", "plate"), "Delete the picture of Chapter 7?");
});
test("deleteMessage adds one line for the version just drawn", () => {
  assert.ok(deleteMessage(true).startsWith("This is the version you just drew."));
  assert.ok(!deleteMessage(false).includes("just drew"));
});
test("removedAgo", () => {
  const now = 1_800_000_000_000;
  assert.equal(removedAgo(now / 1000 - 10, now), "Removed just now");
  assert.equal(removedAgo(now / 1000 - 12 * 60, now), "Removed 12 minutes ago");
  assert.equal(removedAgo(now - 60 * 60 * 1000, now), "Removed 1 hour ago");
  assert.equal(removedAgo(now - 3 * 86400 * 1000, now), "Removed 3 days ago");
  assert.equal(removedAgo(null, now), "Removed");
});
test("cleanRemoved keeps only the key's own file urls and at most 20", () => {
  const ok = { entry: "915571bcf510", at: 1, what: "x", kind: "plate", target: "t", chapter: "Chapter 60", style: "ink", url: "/api/library/k%201/art/removed/915571bcf510/file" };
  const bad = { ...ok, entry: "../x" };
  const evil = { ...ok, url: "https://evil.example/x.png" };
  const out = cleanRemoved([ok, bad, evil, null], "k 1");
  assert.equal(out.length, 2);
  assert.equal(out[0].url, ok.url);
  assert.equal(out[1].url, null);
  assert.equal(cleanRemoved(Array(30).fill(ok), "k 1").length, 20);
  assert.deepEqual(cleanRemoved({}, "k"), []);
  const url = "/api/library/k/art/removed/915571bcf510/file";
  const one = { entry: "915571bcf510", url };
  assert.equal(cleanRemoved({ removed: [one] }, "k").length, 1);   // the server's shape
  assert.equal(cleanRemoved({ items: [one] }, "k").length, 1);
  assert.equal(cleanRemoved([one], "k").length, 1);
});
test("removedCaption and linger", () => {
  assert.equal(removedCaption({ chapter: "Chapter 60: Dragon's Maw" }), "Chapter 60: Dragon's Maw");
  assert.equal(removedCaption({ kind: "portrait", target: "Mina" }), "Mina, portrait");
  assert.equal(removedCaption({}), "A picture");
  assert.equal(UNDO_LINGER, 20000);
});
test("removedAt: null asks nothing, all is the whole book, {p} carries the finished books", () => {
  assert.equal(removedAt(null), null);
  assert.equal(removedAt(undefined, ["a"]), null);
  assert.deepEqual(removedAt("all", ["a"]), { p: 1, finished: ["all"] });
  assert.deepEqual(removedAt({ p: 0.5, seq: 3 }, ["a", "b"]), { p: 0.5, finished: ["a", "b"] });
  assert.deepEqual(removedAt({ p: 0.5 }), { p: 0.5, finished: [] });
});
test("finishedMemoryKey: the series id and series book key, never the index key", () => {
  const idx = [{ key: "idx-1.lore.json", series: { id: "red-rising", book: "morning-star" } }, { key: "solo.lore.json", series: null }];
  assert.deepEqual(finishedMemoryKey(idx, "idx-1.lore.json"), { seriesId: "red-rising", book: "morning-star" });
  assert.equal(finishedMemoryKey(idx, "solo.lore.json"), null);
  assert.equal(finishedMemoryKey(idx, "missing"), null);
  assert.equal(finishedMemoryKey(null, "x"), null);
});
process.exit(failed ? 1 : 0);
