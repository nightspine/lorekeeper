// booksearch.js: search up to the position and the bookmark rows.
//   node tests/js/run_booksearch.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const S = await import(join(here, "../../src/lorekeeper/web/static/js/booksearch.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

const chapters = [
  { n: 1, blocks: [{ seq: 0, text: "Café au lait, said Mina." }, { seq: 1, text: "The count was far away." }] },
  { n: 2, blocks: [{ seq: 2, text: "Mina met the Count at last." }, { seq: 3, text: "Then the count smiled." }] },
  { n: 3, blocks: [{ seq: 4, text: "Dracula! Count Dracula." }] },
];

test("fold: accents, case, quotes, spaces", () => {
  assert.equal(S.fold("  Café’s   LAIT").text, " cafe's lait");
  assert.equal(S.cleanQuery(" É"), "");
  assert.equal(S.cleanQuery(" Éa "), "ea");
});
test("findAll maps back to the original text", () => {
  const t = "Café au lait";
  const [m] = S.findAll(t, S.cleanQuery("CAFE"));
  assert.equal(t.slice(m.start, m.end), "Café");
  assert.equal(S.findAll("a bandit", "and").length, 1);
  assert.equal(S.findAll("a bandit", "and", { whole: true }).length, 0);
  assert.equal(S.findAll("Mina's", "mina", { whole: true }).length, 1);
});
test("search never reads past the position", () => {
  const r = S.searchChapters(chapters, "dracula", { atSeq: 3 });
  assert.equal(r.total, 0); assert.deepEqual(r.results, []);
  const r2 = S.searchChapters(chapters, "dracula", { atSeq: 4 });
  assert.equal(r2.total, 2);
});
test("the block being read counts, the next does not", () => {
  assert.equal(S.searchChapters(chapters, "count", { atSeq: 2 }).total, 2);
  assert.equal(S.searchChapters(chapters, "count", { atSeq: 3 }).total, 3);
  assert.equal(S.searchChapters(chapters, "count", { atSeq: 1 }).total, 1);
});
test("no position, no results", () => {
  assert.equal(S.searchChapters(chapters, "count", {}).total, 0);
  assert.equal(S.searchChapters(chapters, "count", { atSeq: -1 }).total, 0);
});
test("cap", () => {
  const big = [{ n: 1, blocks: Array.from({ length: 50 }, (_, i) => ({ seq: i, text: "ab ab ab" })) }];
  const r = S.searchChapters(big, "ab", { atSeq: 99, limit: 20 });
  assert.equal(r.results.length, 20); assert.equal(r.total, 150); assert.equal(r.capped, true);
  assert.equal(S.countLine(150, 20), "20 of 150 results up to where you are.");
});
test("snippets and groups", () => {
  const t = "x ".repeat(60) + "needle" + " y".repeat(60);
  const sn = S.snippet(t, S.findAll(t, "needle")[0]);
  assert.equal(sn.match, "needle"); assert.ok(sn.before.startsWith("…")); assert.ok(sn.after.endsWith("…"));
  const g = S.groupByChapter(S.searchChapters(chapters, "count", { atSeq: 4 }).results);
  assert.deepEqual(g.map((x) => [x.n, x.items.length]), [[1, 1], [2, 2], [3, 1]]);
  assert.equal(S.countLine(0), "No results up to where you are.");
  assert.equal(S.countLine(1), "1 result up to where you are.");
});
test("bookmark rows: ahead ones show no text", () => {
  const list = [{ id: "b2", seq: 9, note: "later", created: 2 }, { id: "b1", seq: 1, note: "", created: 1 }];
  const rows = S.bookmarkRows(list, { atSeq: 3, textOf: (s) => `block ${s} words`, chapterOf: (s) => ({ name: s > 3 ? "Chapter 5" : "The Count" }) });
  assert.deepEqual(rows.map((r) => r.id), ["b1", "b2"]);
  assert.equal(rows[0].text, "block 1 words"); assert.equal(rows[0].ahead, false);
  assert.equal(rows[1].text, ""); assert.equal(rows[1].ahead, true); assert.equal(rows[1].chapter, "Chapter 5");
  assert.equal(S.bookmarkRows(list, { atSeq: null }).every((r) => r.ahead), true);
  assert.equal(S.bookmarkQuestion(rows[1]).title, "Jump ahead to Chapter 5?");
});
test("notes", () => {
  assert.equal(S.cleanNote("  a \n b  "), "a b");
  assert.equal([...S.cleanNote("x".repeat(300))].length, 200);
  assert.equal(S.bookmarkAt([{ seq: 4 }], 4).seq, 4);
  assert.equal(S.bookmarkAt([], 4), null);
});
test("a move back cuts the cache and flips rows to ahead", () => {
  const e = { blocks: [{ seq: 1, text: "a" }, { seq: 9, text: "b" }], upto: 9, whole: true };
  const c = S.cutCache(e, 4);
  assert.deepEqual(c.blocks.map((b) => b.seq), [1]); assert.equal(c.upto, 4); assert.equal(c.whole, false);
  assert.equal(S.cutCache(e, 20), e);
  assert.deepEqual(S.cutCache(e, null).blocks, []);
  assert.equal(S.isAhead(9, 4), true); assert.equal(S.isAhead(4, 4), false); assert.equal(S.isAhead(4, null), true);
  const rows = S.bookmarkRows([{ id: "b1", seq: 9, note: "secret" }], { atSeq: 4, textOf: () => "text" });
  assert.equal(rows[0].ahead, true); assert.equal(rows[0].note, ""); assert.equal(rows[0].text, "");
});
test("search reads story chapters that have started only", () => {
  const ch = [{ n: 1, start: 0, story: false }, { n: 2, start: 5, story: true }, { n: 3, start: 50 }, { n: 4, start: 90, story: false }];
  assert.deepEqual(S.searchable(ch, 60).map((c) => c.n), [2, 3]);
  assert.deepEqual(S.searchable(ch, null), []);
});
if (failed) process.exit(1);
