// steps.js: the Reader's chapter steps and the entry's Age tile.
//   node tests/js/run_steps.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { aboutText, byStanding, castStanding, chapterCount, hereStep, indexEndText, mapTieCount, nextName, seriesPlace, statedAge, timelineShown, stepList, stepName, stepState, takesPart, tickInfo, whereText } = await import(join(here, "../../src/lorekeeper/web/static/js/steps.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// Ten blocks of ten words: block b starts at b/10 and ends at (b+1)/10.
const pos = { blockStart: (b) => b / 10, blockEnd: (b) => (b + 1) / 10 };
// Two blocks before the first contents entry ("Prologue: The Road" at block 2); the read route widens it to block 0.
const map = [{ title: "Prologue: The Road", start: 2, story: true }, { title: "The Body in the Library", start: 5, story: true }];
const toc = [{ n: 1, title: "Prologue: The Road", firstSeq: 0, lastSeq: 4 }, { n: 2, title: "The Body in the Library", firstSeq: 5, lastSeq: 9 }];

for (const [label, t] of [["with the table of contents", toc], ["with the chapter map only", null]]) {
  const list = stepList(map, t, pos);
  test(`${label}: a chapter is entered at the chapter map's start`, () => {
    assert.deepEqual(list.map((c) => [c.seq, c.from, c.to, c.k]), [[2, 0.2, 0.5, 1], [5, 0.5, 1, 2]]);
  });
  for (const p of [0, 0.1, 0.2 - 1e-6]) {
    test(`${label}: before the first chapter (p=${p}) its tick and the sentences name only its number`, () => {
      const st = stepState(list, p);
      assert.equal(st.cur, null);
      const info = tickInfo(list[0], st, p);
      assert.equal(info.state, "ahead");
      assert.equal(info.title, "");
      assert.ok(!/Prologue|Road/.test(info.label), info.label);
      // A prologue has no chapter number, so it is a section by its place, never by its title.
      assert.equal(nextName(st), "Section 1");
      assert.equal(whereText(st, p), "You haven't started Section 1 yet.");
      assert.equal(info.label, "Section 1, not read yet. Mark it finished");
      assert.ok(!/Body|Library/.test(tickInfo(list[1], st, p).label));
    });
  }
  test(`${label}: once entered the chapter is named, the next one still is not`, () => {
    const st = stepState(list, 0.3);
    assert.equal(st.cur, list[0]);
    assert.equal(tickInfo(list[0], st, 0.3).title, "Prologue: The Road");
    assert.equal(nextName(st), "Prologue");
    assert.equal(whereText(st, 0.3), "You're part way through Prologue.");
    assert.equal(tickInfo(list[1], st, 0.3).title, "");
  });
  test(`${label}: at the end of a chapter it is finished and the next is entered`, () => {
    const st = stepState(list, 0.5);
    assert.equal(tickInfo(list[0], st, 0.5).state, "done");
    assert.equal(st.last, list[0]);
    assert.equal(st.cur, list[1]);
    assert.equal(whereText(st, 0.5), "You're at the end of Prologue.");
    // The book's own count: the prologue takes no number, so the first titled chapter is Chapter 1.
    assert.equal(stepName(list[1]), "Chapter 1");
  });
  test(`${label}: the end of the book`, () => {
    const st = stepState(list, 1);
    assert.equal(st.next, null);
    assert.equal(nextName(st), null);
    assert.equal(whereText(st, 1), "You've finished the book.");
  });
}
test("front matter is not a step", () => {
  const list = stepList([{ title: "Contents", start: 0, story: false }, { title: "Chapter I", start: 1, story: true }], null, pos);
  assert.deepEqual(list.map((c) => [c.title, c.k]), [["Chapter I", 1]]);
});

// Isako-like titles: a plain-titled opener, then chapters named by number words.
const isako = ["The Company", "One", "Two", "Three"].map((title, i) => ({ title, start: i * 2 + 1, story: true }));
const pos20 = { blockStart: (b) => b / 8, blockEnd: (b) => (b + 1) / 8 };
test("numbers are the book's own, not the step's place", () => {
  const list = stepList(isako, null, pos20);
  assert.deepEqual(list.map((c) => [c.k, c.number]), [[1, null], [2, 1], [3, 2], [4, 3]]);
  assert.equal(stepName(list[0]), "The Company");
  assert.equal(stepName(list[2]), "Chapter 2");
  const st = stepState(list, list[2].from + 0.01);
  assert.equal(whereText(st, list[2].from + 0.01), "You're part way through Chapter 2.");
  assert.equal(tickInfo(list[3], st, list[2].from + 0.01).label, "Chapter 3, not read yet. Mark it finished");
  const before = stepState(list, 0);
  assert.equal(nextName(before), "Section 1");
  assert.ok(!/Company/.test(tickInfo(list[0], before, 0).label));
});
test("the server's numbers win, and null means no number", () => {
  const map2 = isako.map((c, i) => ({ ...c, number: i === 0 ? null : i + 10 }));
  const list = stepList(map2, null, pos20);
  assert.deepEqual(list.map((c) => c.number), [null, 11, 12, 13]);
  const toc2 = isako.map((c, i) => ({ n: i + 1, title: c.title, firstSeq: c.start, lastSeq: c.start + 1, number: i === 1 ? 7 : null }));
  assert.deepEqual(stepList(isako, toc2, pos20).map((c) => c.number), [null, 7, null, null]);
});
test("a step's number does not change with which chapters are story steps", () => {
  const withFront = [{ title: "Contents", start: 0, story: false }, ...isako];
  const list = stepList(withFront, null, pos20);
  assert.deepEqual(list.map((c) => [c.k, c.number]), [[1, null], [2, 1], [3, 2], [4, 3]]);
});

// QA-040: the card, the ruler and the Jump sheet name one chapter (hereStep); the button names the next step.
// A Scarlet-like book: front matter, three story chapters, then a licence as back matter.
const scarlet = [
  { title: "Contents", start: 0, story: false },
  { title: "Chapter I. Mr. Sherlock Holmes", start: 1, story: true },
  { title: "Chapter II. The Science of Deduction", start: 3, story: true },
  { title: "Chapter III. The Lauriston Garden Mystery", start: 5, story: true },
  { title: "The Full Project Gutenberg License", start: 8, story: false },
];
const scarletToc = scarlet.map((c, i) => ({ n: i + 1, title: c.title, firstSeq: c.start, lastSeq: (scarlet[i + 1]?.start ?? 10) - 1 }));
for (const [label, t] of [["with the table of contents", scarletToc], ["with the chapter map only", null]]) {
  const list = stepList(scarlet, t, pos);
  const [one, two, three] = list;
  test(`${label}: the end of Chapter II is the start of Chapter III, and every label agrees`, () => {
    const p = two.to;
    assert.equal(p, three.from);
    const st = stepState(list, p);
    assert.equal(hereStep(st, p), two);
    assert.equal(whereText(st, p), "You're at the end of Chapter II.");
    // Chapter II is finished, so the next step really is Chapter III.
    assert.equal(nextName(st), "Chapter III");
    assert.equal(tickInfo(two, st, p).state, "done");
  });
  test(`${label}: part way into a chapter every label names it`, () => {
    const p = three.from + 0.05;
    const st = stepState(list, p);
    assert.equal(hereStep(st, p), three);
    assert.equal(whereText(st, p), "You're part way through Chapter III.");
    assert.equal(nextName(st), "Chapter III");
  });
  test(`${label}: the first chapter, at its start and part way`, () => {
    const st0 = stepState(list, one.from);
    assert.equal(hereStep(st0, one.from), one);
    assert.equal(whereText(st0, one.from), "You haven't started Chapter I yet.");
    assert.equal(nextName(st0), "Chapter I");
    const st1 = stepState(list, one.from + 0.05);
    assert.equal(hereStep(st1, one.from + 0.05), one);
  });
  test(`${label}: front matter names no story chapter`, () => {
    const st = stepState(list, 0.05);
    assert.equal(hereStep(st, 0.05), null);
    assert.equal(nextName(st), "Chapter 1");
  });
  test(`${label}: at the end of the last chapter and in the back matter, the last story chapter`, () => {
    for (const p of [three.to, 0.9, 1]) {
      const st = stepState(list, p);
      assert.equal(hereStep(st, p), three, `p=${p}`);
      assert.equal(whereText(st, p), "You've finished the book.");
      assert.equal(nextName(st), null);
    }
  });
}

// QA-041: a tab counts what it shows.
test("the Timeline count is the events shown under the chips", () => {
  const evs = [{ id: 1, kind: "turn" }, { id: 2 }, { id: 3, kind: "minor" }, { id: 4, kind: "minor" }];
  assert.equal(timelineShown(evs).length, 2);
  assert.equal(timelineShown(evs, { minor: true }).length, 4);
  assert.equal(timelineShown(evs, { turns: true }).length, 1);
  // No kinds at all: every event shows.
  assert.equal(timelineShown([{ id: 1 }, { id: 2 }]).length, 2);
});
test("the Chapters count is this book's rows, plus the earlier books' only when the whole series shows", () => {
  assert.equal(chapterCount(23, [], false), 23);
  assert.equal(chapterCount(23, [40], false), 23);
  assert.equal(chapterCount(23, [40, 12], true), 75);
  assert.equal(chapterCount(0, [], true), 0);
});

test("the Connections count is the ties the map draws: people and creatures, places and things only when asked", () => {
  const types = { mina: "person", drac: "person", wolf: "creature", castle: "place", box: "thing" };
  const rels = [{ src: "mina", dst: "drac" }, { src: "drac", dst: "wolf" }, { src: "drac", dst: "castle" }, { src: "box", dst: "castle" },
    { src: "mina", dst: "ghost" }];   // an entity not in the view is never counted
  const typeOf = (id) => types[id];
  assert.equal(mapTieCount(rels, typeOf), 2);
  assert.equal(mapTieCount(rels, typeOf, true), 4);
  assert.equal(mapTieCount([], typeOf, true), 0);
});

test("age: the profile's first sentence about the entry", () => {
  assert.equal(statedAge("Lucy is a young woman aged nineteen. She lives in Whitby."), "aged nineteen");
  assert.equal(statedAge("Darrow was sixteen years old when he married."), "sixteen years old");
  assert.equal(statedAge("Nineteen years old, Lucy is engaged."), "Nineteen years old");
});
test("age: never someone else's", () => {
  assert.equal(statedAge("She nursed a child aged five."), null);
  assert.equal(statedAge("Arthur is the father of a boy aged five."), null);
  assert.equal(statedAge("Mina is a teacher, with a pupil aged ten."), null);
  assert.equal(statedAge("Mina is a teacher. Her pupil is aged ten."), null);
  assert.equal(statedAge("The house is two hundred years old."), null);
  assert.equal(statedAge(null, ["Lives with a sister aged six."]), null);
});
test("age: a detail that begins with it", () => {
  assert.equal(statedAge("A solicitor.", ["Aged twenty-two", "Lives in Exeter."]), "Aged twenty-two");
  assert.equal(statedAge("", ["Is thirty years old."]), "thirty years old");
  assert.equal(statedAge(undefined, []), null);
});

test("without a chapter to name, the ruler says only how far the reader is, never an anchor id or a total", () => {
  assert.equal(aboutText(0.35), "About 35% of the way through");
  assert.equal(aboutText(0.004), "Near the start");
  assert.equal(aboutText(1), "About 100% of the way through");
  for (const p of [0.004, 0.2, 0.355, 0.999]) assert.ok(!/para|toc|\bof \d/.test(aboutText(p)), aboutText(p));
});

// A partial index the reader has read past: the Overview names where it stops, never a chapter past the position.
{
  const three = [{ title: "Chapter I. The Start", start: 0, story: true }, { title: "Chapter II. The Middle", start: 3, story: true },
    { title: "Chapter III. The End", start: 6, story: true }];
  const list = stepList(three, null, pos);   // Chapter I 0–0.3, II 0.3–0.6, III 0.6–1
  test("index end: past it, the sentence names the chapter it stops in", () => {
    assert.equal(indexEndText(list, 0.75, 0.45, true), "This index stops at Chapter II. Summaries after it aren’t written yet.");
  });
  test("index end: an index ending with a chapter's last block names that chapter, not the next", () => {
    assert.equal(indexEndText(list, 0.75, 0.6, true), "This index stops at Chapter II. Summaries after it aren’t written yet.");
  });
  test("index end: inside what the index covers there is nothing to say", () => {
    assert.equal(indexEndText(list, 0.4, 0.45, false), null);
    assert.equal(indexEndText(list, 0.4, NaN, true), null);
  });
  test("index end: never a chapter the reader has not entered, whatever the inputs claim", () => {
    // `exhausted` with the index's end past the position cannot happen in a real view; the sentence still names nothing
    // ahead: only a share of the book.
    for (const [p, through] of [[0.2, 0.45], [0.5, 0.75], [0.0, 0.1], [0.59, 0.65]]) {
      const t = indexEndText(list, p, through, true);
      assert.ok(!/Chapter/.test(t), `${p} ${through}: ${t}`);
      assert.match(t, /^This index stops at \d+% of the book\./);
    }
    // And whatever it names is a chapter entered at p.
    for (const p of [0.31, 0.45, 0.61, 0.9, 1]) for (const through of [0.05, 0.3, 0.31, 0.5, 0.6, 0.61, 0.9]) {
      const t = indexEndText(list, p, through, through <= p);
      const named = t && t.match(/Chapter (\w+)/);
      if (!named) continue;
      const c = list.find((x) => stepName(x) === named[0]);
      assert.ok(c && c.from <= p, `${p} ${through}: ${t}`);
    }
  });
}
test("series byline: in the X series, unless the name says what it is", () => {
  assert.equal(seriesPlace(2, "Sherlock Holmes"), "Book 2 in the Sherlock Holmes series");
  assert.equal(seriesPlace(1, "The Expanse"), "Book 1 in the Expanse series");
  assert.equal(seriesPlace(2, "Red Rising Saga"), "Book 2 of the Red Rising Saga");
  assert.equal(seriesPlace(3, "The Wheel of Time Series"), "Book 3 of The Wheel of Time Series");
  assert.equal(seriesPlace(1, "Millennium Trilogy"), "Book 1 of the Millennium Trilogy");
});
test("standing counts only what the view holds: one per event naming an entry, one per tie end", () => {
  const by = castStanding([{ entities: ["a", "b"] }, { entities: ["a", "a"] }, { entities: ["c"] }], [{ src: "b", dst: "d" }]);
  assert.deepEqual(by.get("a"), { events: 2, ties: 0 });
  assert.deepEqual(by.get("b"), { events: 1, ties: 1 });
  assert.deepEqual(by.get("c"), { events: 1, ties: 0 });
  assert.deepEqual(by.get("d"), { events: 0, ties: 1 });
  assert.equal(by.get("e"), undefined);
});
test("takes part: two events, or one with a tie; a name only mentioned does not", () => {
  assert.ok(takesPart({ events: 2, ties: 0 }));
  assert.ok(takesPart({ events: 1, ties: 1 }));
  assert.ok(!takesPart({ events: 1, ties: 0 }));
  assert.ok(!takesPart({ events: 0, ties: 3 }));
  assert.ok(!takesPart(undefined));
});
test("most known: those who take part first, then events, ties and details; a full tie keeps the list's order", () => {
  const by = castStanding([{ entities: ["hawkins", "jonathan"] }, { entities: ["jonathan"] }, { entities: ["attila"] }, { entities: ["lucy"] }, { entities: ["lucy"] }],
    [{ src: "hawkins", dst: "jonathan" }]);
  const ents = [{ id: "attila", facets: [1, 2, 3, 4] }, { id: "dracula", facets: [1, 2, 3, 4, 5, 6, 7, 8] }, { id: "hawkins", facets: [] },
    { id: "lucy", facets: [] }, { id: "jonathan", facets: [1] }, { id: "renfield", facets: [] }];
  const order = [...ents].sort(byStanding((id) => by.get(id))).map((e) => e.id);
  // Jonathan (2 events, a tie), Lucy (2 events), Hawkins (1 event and a tie), then the mentioned: Attila (one event),
  // Dracula (no event: details only break ties among the mentioned), Renfield.
  assert.deepEqual(order, ["jonathan", "lucy", "hawkins", "attila", "dracula", "renfield"]);
  const flat = [{ id: "x", facets: [] }, { id: "y", facets: [] }, { id: "z", facets: [] }];
  assert.deepEqual([...flat].sort(byStanding(() => undefined)).map((e) => e.id), ["x", "y", "z"]);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
