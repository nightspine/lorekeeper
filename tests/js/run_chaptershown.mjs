// chaptershown.js: a chapter after the position is named by its number only, never its title.
//   node tests/js/run_chaptershown.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { UNREAD_NOTE, bookReach, chapterReached, chapterShown, firstUnread, maskRunText, maskTitles, placed, totalsShown, unreadName } = await import(join(js, "chaptershown.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// A small book: front matter, a self-named prologue, numbered chapters, one unnumbered interlude, back matter.
// 1000 words: 50 of front matter, then chapters of 100 (the last 150), so a chapter's `from` is its start / 1000.
const toc = [
  { n: 1, title: "Contents", start: 0, words: 50, story: false, number: null },
  { n: 2, title: "Prologue: The Road", start: 2, words: 100, story: true, number: null },
  { n: 3, title: "Chapter I. A Scandal", start: 5, words: 100, story: true, number: 1 },
  { n: 4, title: "Pondicherry Lodge", start: 9, words: 100, story: true, number: 2 },
  { n: 5, title: "Mina Harker's Journal", start: 14, words: 100, story: true, number: 3 },
  { n: 6, title: "Interlude", start: 20, words: 100, story: true, number: null },
  { n: 7, title: "Part Two", start: 24, words: 100, story: true, number: null },
  { n: 8, title: "Jonathan Small", start: 25, words: 200, story: true, number: 4 },
  { n: 9, title: "Transcriber's Notes", start: 40, words: 150, story: false, number: null },
];
const book = placed(toc, 1000);
const titles = toc.map((c) => c.title);
const later = (at) => book.filter((c) => !chapterReached(c, at));
const noTitle = (s, cs) => { for (const c of cs) assert.ok(!String(s).includes(c.title), `"${s}" names ${c.title}`); };

test("placed: k is the place among story chapters (front and back matter by their place in the list)", () => {
  assert.deepEqual(book.map((c) => c.k), [1, 1, 2, 3, 4, 5, 6, 7, 9]);
});
test("placed: from counts the words before each chapter", () => {
  assert.deepEqual(book.map((c) => Math.round(c.from * 1000)), [0, 50, 150, 250, 350, 450, 550, 650, 850]);
});
test("placed: without word counts, from is left out (unknown means unread)", () => {
  const p = placed(toc.map(({ words, ...c }) => c));
  assert.ok(p.every((c) => c.from === undefined));
  assert.ok(p.every((c) => !chapterReached(c, { p: 0.99 })));
});

test("reached: the chapter being read and every earlier one keep their titles", () => {
  const at = { p: 0.3 };   // inside "Pondicherry Lodge"
  assert.deepEqual(book.map((c) => chapterShown(c, at)),
    ["Contents", "Prologue: The Road", "Chapter I. A Scandal", "Pondicherry Lodge", "Chapter 3", "Section 5", "Section 6", "Chapter 4", "Section 9"]);
});
test("unread: a numbered chapter is Chapter N by the book's own number", () => {
  assert.equal(chapterShown(book[7], { p: 0.1 }), "Chapter 4");
});
test("unread: an unnumbered chapter is Section k by its place, never an invented number", () => {
  assert.equal(chapterShown(book[5], { p: 0.1 }), "Section 5");
});
test("unread: self-named titles (Prologue, Part Two, Mina Harker's Journal) are hidden too", () => {
  const at = { p: 0 };
  assert.equal(chapterShown(book[1], at), "Section 1");
  assert.equal(chapterShown(book[6], at), "Section 6");
  assert.equal(chapterShown(book[4], at), "Chapter 3");
});
test("unread: front and back matter past the position", () => {
  assert.equal(chapterShown(book[0], { p: -1 }), "Section 1");
  assert.equal(chapterShown(book[8], { p: 0.5 }), "Section 9");
});
test("the start of a chapter is reached at its first word, not a word before", () => {
  assert.equal(chapterShown(book[3], { p: 0.25 }), "Pondicherry Lodge");
  assert.equal(chapterShown(book[3], { p: 0.25 - 1e-6 }), "Chapter 2");
});
test("seq: a Reading entry's reach (the start block of the chapter it is in) wins over p", () => {
  const at = { p: 0.99, seq: 9 };
  assert.equal(chapterShown(book[3], at), "Pondicherry Lodge");
  assert.equal(chapterShown(book[4], at), "Chapter 3");
  assert.equal(chapterShown(book[2], { seq: -1 }), "Chapter 1");
});
test("no position: every chapter is unread", () => {
  for (const c of book) assert.ok(!titles.includes(chapterShown(c, null)), chapterShown(c, null));
});
test("finished (\"all\"): every chapter keeps its title", () => {
  assert.deepEqual(book.map((c) => chapterShown(c, "all")), titles);
});
test("a series: a finished earlier book is all; a later book has no position", () => {
  assert.equal(chapterShown(book[8], "all"), "Transcriber's Notes");
  assert.equal(chapterShown(book[2], null), "Chapter 1");
});
test("tidy applies to a reached title only", () => {
  assert.equal(chapterShown(book[2], "all", (t) => t.toUpperCase()), "CHAPTER I. A SCANDAL");
  assert.equal(chapterShown(book[2], null, (t) => t.toUpperCase()), "Chapter 1");
});
test("unreadName never falls back on the title", () => {
  assert.equal(unreadName({ title: "Secret" }), "A later chapter");
  assert.equal(unreadName({ title: "Secret", n: 7 }), "Section 7");
});

test("bookReach: the newest Reading entry of one of the book's keys", () => {
  const list = [{ key: "other", p: 0.9 }, { key: "a", p: 0.3, reach: 9 }, { key: "b", p: 0.8 }];
  assert.deepEqual(bookReach(list, ["a", "b"]), { p: 0.3, seq: 9 });
  assert.deepEqual(bookReach(list, new Set(["b"])), { p: 0.8 });
});
test("bookReach: Finished (Book Orbit or the Reading list) is all; nothing known is null", () => {
  assert.equal(bookReach([], ["a"], { finished: true }), "all");
  assert.equal(bookReach([{ key: "a", p: 1 }], ["a"]), "all");
  assert.equal(bookReach([{ key: "z", p: 0.5 }], ["a"]), null);
  assert.equal(bookReach(null, ["a"]), null);
});

test("maskTitles: a run's log line names an unread chapter by its number only", () => {
  const at = { p: 0.3 };
  const line = maskTitles("[4/9] Mina Harker's Journal", book, at);
  assert.equal(line, "[4/9] Chapter 3");
  assert.equal(maskTitles("[3/9] Pondicherry Lodge", book, at), "[3/9] Pondicherry Lodge");
  noTitle(maskTitles("pictures: Jonathan Small and Part Two, then Transcriber's Notes", book, at), later(at));
});
test("maskTitles: whole words only, case-insensitive, longest first", () => {
  const cs = placed([{ n: 1, title: "Chapter I", start: 0, story: true, number: 1 }, { n: 2, title: "Chapter II", start: 5, story: true, number: 2 },
    { n: 3, title: "The Sign", start: 9, story: true, number: 3 }, { n: 4, title: "The Sign of Four", start: 12, story: true, number: 4 }]);
  const at = { seq: 0 };
  assert.equal(maskTitles("Chapter I then Chapter II", cs, at), "Chapter I then Chapter 2");
  assert.equal(maskTitles("the sign of four", cs, at), "Chapter 4");
  assert.equal(maskTitles("The Signs", cs, at), "The Signs");
});
test("maskTitles: nothing changes when finished, everything is masked with no position", () => {
  const all = "Pondicherry Lodge, Jonathan Small";
  assert.equal(maskTitles(all, book, "all"), all);
  noTitle(maskTitles(all, book, null), book.filter((c) => c.title.length >= 3));
});

test("maskRunText: an unknown or empty chapter list withholds the text, whatever the line looks like", () => {
  for (const none of [null, undefined, []]) {
    assert.equal(maskRunText("[3/9] Pondicherry Lodge", none, { p: 0.3 }), null);
    assert.equal(maskRunText("pictures: a scene from Jonathan Small", none, null), null);
  }
  assert.equal(maskRunText("whatever", [], "all"), "whatever");
  assert.equal(maskRunText("[4/9] Mina Harker's Journal", book, { p: 0.3 }), "[4/9] Chapter 3");
  assert.equal(maskRunText(null, [], null), null);
});

test("firstUnread: the first row not reached, from flags or rows; -1 when all are", () => {
  assert.equal(firstUnread([true, true, false, false]), 2);
  assert.equal(firstUnread([{ reached: true }, { reached: false }]), 1);
  assert.equal(firstUnread([false, false]), 0);
  assert.equal(firstUnread([true, true]), -1);
  assert.equal(firstUnread([]), -1);
  assert.equal(firstUnread(null), -1);
  assert.match(UNREAD_NOTE, /^Not read yet\./);
});

test("totalsShown: a version's entry and detail totals only for a finished book that the server sent them for", () => {
  const v = { key: "dracula", complete: true, entities: 133, facts: 354, events: 400 };
  assert.equal(totalsShown("all", v), true);
  for (const at of [null, { p: 0 }, { p: 0.35, seq: 1200 }, { p: 0.994 }]) assert.equal(totalsShown(at, v), false, JSON.stringify(at));
  // the Reading list's own rule decides "all": Finished at 99.5%, or Book Orbit's read status
  assert.equal(totalsShown(bookReach([{ key: "dracula", p: 0.995 }], ["dracula"]), v), true);
  assert.equal(totalsShown(bookReach([{ key: "dracula", p: 0.35 }], ["dracula"]), v), false);
  assert.equal(totalsShown(bookReach([], ["dracula"], { finished: true }), v), true);
  assert.equal(totalsShown(bookReach([], ["dracula"]), v), false);
  // finished, but the server held them back (it does not know the position yet): nothing to show
  assert.equal(totalsShown("all", { key: "dracula", complete: true }), false);
  assert.equal(totalsShown("all", null), false);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
