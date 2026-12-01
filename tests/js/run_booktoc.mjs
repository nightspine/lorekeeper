// booktoc.js: the Book view's contents as the Reader may name them at the position.
//   node tests/js/run_booktoc.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { flattenToc, jumpQuestion, tocRows } = await import(join(here, "../../src/lorekeeper/web/static/js/booktoc.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

const toc = [
  { label: "Title Page", href: "t.xhtml" },
  { label: "Jonathan Harker's Journal", href: "c1.xhtml", subitems: [{ label: "3 May. Bistritz", href: "c1.xhtml#a" }] },
  { label: "The Secret Name", href: "c2.xhtml" },
  { label: "The Dark Tower", href: "c3.xhtml", subitems: [{ label: "A nested one", href: "c3.xhtml#b" }, { label: "Another nested", href: "c3.xhtml#c" }] },
];
const seqs = { "t.xhtml": 0, "c1.xhtml": 3, "c1.xhtml#a": 5, "c2.xhtml": 40, "c3.xhtml": 90, "c3.xhtml#b": 95, "c3.xhtml#c": 99 };
const chapters = [{ start: 3, number: 1 }, { start: 40, number: 2 }, { start: 90, number: 3 }];
const chapterOf = (seq) => { let c = null; for (const x of chapters) if (x.start <= seq) c = x; return c; };
const rows = (atSeq) => tocRows(flattenToc(toc), { seqOf: (h) => seqs[h] ?? null, chapterOf, atSeq });

test("flattenToc keeps reading order and depth, ignores junk", () => {
  const f = flattenToc([...toc, null, 4, { label: 7 }]);
  assert.deepEqual(f.map((x) => [x.label, x.depth]).slice(0, 4), [["Title Page", 0], ["Jonathan Harker's Journal", 0], ["3 May. Bistritz", 1], ["The Secret Name", 0]]);
  assert.equal(f.length, 8);
  assert.deepEqual(flattenToc(null), []);
});

test("a reached entry keeps its label, an unread one only its number", () => {
  const r = rows(10);
  assert.deepEqual(r.map((x) => x.label), ["Title Page", "Jonathan Harker's Journal", "3 May. Bistritz", "Chapter 2", "Chapter 3"]);
  assert.ok(!JSON.stringify(r).includes("Secret Name") && !JSON.stringify(r).includes("Dark Tower"));
});

test("no title past the position leaks in any field", () => {
  for (const at of [-1, 0, 4, 39, 89]) {
    const text = JSON.stringify(rows(at));
    assert.ok(!text.includes("Secret Name") || at >= 40, `at ${at}`);
    assert.ok(!text.includes("Dark Tower") || at >= 90, `at ${at}`);
  }
});

test("nested unread entries of one chapter collapse into the first", () => {
  const r = rows(10);
  assert.equal(r.filter((x) => x.label === "Chapter 3").length, 1);
});

test("the current row is the last reached one", () => {
  const r = rows(41);
  assert.deepEqual(r.filter((x) => x.current).map((x) => x.label), ["The Secret Name"]);
  assert.equal(rows(-1).some((x) => x.current), false);
});

test("an entry at the block being read counts as reached", () => {
  assert.equal(rows(40).find((x) => x.seq === 40).reached, true);
  assert.equal(rows(39).find((x) => x.seq === 40).reached, false);
});

test("an entry that cannot be placed is disabled and never named", () => {
  const r = tocRows([{ label: "Secret Epilogue", href: "zz" }], { seqOf: () => null, atSeq: 500 });
  assert.equal(r[0].disabled, true);
  assert.equal(r[0].label, "Section 1");
});

test("a chapter with no number is named by its place", () => {
  const r = tocRows([{ label: "Hidden", href: "a" }], { seqOf: () => 9, chapterOf: () => ({ number: null, start: 9 }), atSeq: 1 });
  assert.equal(r[0].label, "Section 1");
});

test("the jump question names only the number", () => {
  const q = jumpQuestion(rows(10).find((x) => !x.reached));
  assert.equal(q.title, "Jump ahead to Chapter 2?");
  assert.equal(q.message, "Everything up to it will count as read.");
  assert.ok(!JSON.stringify(q).includes("Secret"));
});

test("an entry placed only to its section counts as reached once the whole section is read", () => {
  const entries = [{ label: "Dr. Seward's Diary", href: "c3.xhtml#late" }];
  const rows = (atSeq) => tocRows(entries, { seqOf: () => ({ seq: 90, safe: 120 }), chapterOf: () => ({ number: 3, start: 90 }), atSeq });
  assert.equal(rows(100)[0].reached, false);
  assert.equal(rows(100)[0].label, "Chapter 3");
  assert.ok(!JSON.stringify(rows(100)).includes("Seward"));
  assert.equal(rows(120)[0].reached, true);
  assert.equal(rows(120)[0].label, "Dr. Seward's Diary");
  assert.equal(rows(100)[0].seq, 90);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
