// artgate.js: which pictures and which picture text may show at a reading position.
//   node tests/js/run_artgate.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const here = dirname(fileURLToPath(import.meta.url));
const { faceAskKey, faceWordsStale, gateFaceFacts, earlierFacesShown, latestFace, faceFactLines, firstAppearances, visibleFace, cleanPanels, lightboxHides, panelCaptions, refParts, sheetWorld, visibleArt, visibleAt, visibleWorld, unfinishedSources } = await import(join(here, "../../src/lorekeeper/web/static/js/artgate.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// Two books of a series whose anchor ids repeat (as the Sherlock indexes' ch1.para01 do), in a different order.
const ords = (ids) => new Map(ids.map((id, i) => [id, i]));
const book1 = ords(["ch1.para01", "ch1.para09", "ch2.para03", "ch3.para12"]);
const book2 = ords(["front.para01", "ch1.para01", "ch1.para20", "ch2.para07", "ch3.para02"]);
const pic = (id, from, kind = "portrait") => ({ id, kind, from, target: "t" });
const ids = (list) => list.map((r) => r.id).sort();
const set = { pictures: [pic("a", "ch1.para01"), pic("b", "ch1.para20", "event"), pic("c", "ch3.para02", "plate"), pic("d", "ch9.para99")] };

test("the frontier: at or before shows, after does not", () => {
  assert.deepEqual(ids(visibleArt(set, book2, book2.get("ch1.para20"), false)), ["a", "b"]);
  assert.deepEqual(ids(visibleArt(set, book2, book2.get("ch1.para01"), false)), ["a"]);
  assert.deepEqual(ids(visibleArt(set, book2, book2.get("ch3.para02"), false)), ["a", "b", "c"]);
});
test("before the first anchor nothing shows", () => {
  assert.deepEqual(visibleArt(set, book2, -1, false), []);
  assert.deepEqual(visibleArt(set, book2, null, false), []);
  assert.deepEqual(visibleArt(set, book2, undefined, false), []);
});
test("a finished earlier book shows whole", () => {
  assert.deepEqual(ids(visibleArt(set, book2, -1, true)), ["a", "b", "c"]);
});
test("an unknown anchor never shows, finished or not", () => {
  assert.ok(!ids(visibleArt(set, book2, 99, true)).includes("d"));
  assert.ok(!ids(visibleArt(set, book2, 99, false)).includes("d"));
});
test("colliding ids: a book is gated by its own anchors only", () => {
  // ch1.para01 is ordinal 0 in book 1 and 1 in book 2; book 1's map knows nothing of ch1.para20.
  const b1 = { pictures: [pic("x", "ch1.para01"), pic("y", "ch2.para03"), pic("z", "ch1.para20")] };
  assert.deepEqual(ids(visibleArt(b1, book1, book1.get("ch1.para01"), false)), ["x"]);
  assert.deepEqual(ids(visibleArt(b1, book1, -1, true)), ["x", "y"]);   // z is not an anchor of book 1
  assert.equal(visibleAt("ch1.para01", book2, 0, false), false);         // front.para01 only: book 2's ch1.para01 is ordinal 1
  assert.equal(visibleAt("ch1.para01", book1, 0, false), true);
});
test("malformed records are skipped", () => {
  const bad = { pictures: [null, { id: "n" }, { id: 3, kind: "plate", from: "ch1.para01" }, pic("ok", "ch1.para01")] };
  assert.deepEqual(ids(visibleArt(bad, book2, 4, false)), ["ok"]);
  assert.deepEqual(visibleArt(null, book2, 4, false), []);
  assert.deepEqual(visibleArt({ pictures: "x" }, book2, 4, false), []);
});
test("visibleAt follows the same rule", () => {
  assert.equal(visibleAt("ch2.para07", book2, 3, false), true);
  assert.equal(visibleAt("ch2.para07", book2, 2, false), false);
  assert.equal(visibleAt("ch2.para07", book2, -1, true), true);
  assert.equal(visibleAt("nope", book2, 9, true), false);
  assert.equal(visibleAt(undefined, book2, 9, true), false);
});

test("unfinishedSources: listed books that are not finished; the book being read never counts", () => {
  assert.deepEqual(unfinishedSources(["b1", "b2"], { book: "b3", finished: ["b1"] }), ["b2"]);
  assert.deepEqual(unfinishedSources(["b1", "b3"], { book: "b3", finished: ["b1"] }), []);
  assert.deepEqual(unfinishedSources([], { book: "b3", finished: [], earlier: ["b1"], fallback: true }), []);
  assert.deepEqual(unfinishedSources(undefined, { book: "b3", finished: ["b1"], earlier: ["b1", "b2"], fallback: true }), ["b2"]);
  assert.deepEqual(unfinishedSources(undefined, { book: "b3", finished: [], earlier: ["b1"] }), []);
});

const at = (id) => book2.get(id);
test("world note of this book: shown once its anchor is reached", () => {
  const w = { text: "Gaslit towns.", from: "ch2.para07" };
  assert.equal(visibleWorld(w, { ords: book2, position: at("ch1.para20") }), null);
  assert.deepEqual(visibleWorld(w, { ords: book2, position: at("ch2.para07") }), { text: "Gaslit towns.", own: true, from: "ch2.para07" });
});
test("an appended note waits for the earlier books it carries", () => {
  const w = { text: "Book one's world. And a new sea.", from: "ch1.para20", base: "Book one's world.", inherits: ["b1"] };
  const where = { ords: book2, position: at("ch3.para02"), book: "b2", earlier: ["b1"] };
  assert.equal(visibleWorld(w, { ...where, finished: [] }), null);
  assert.ok(visibleWorld(w, { ...where, finished: ["b1"] }));
  // No `inherits` on an appended note: every earlier book must be finished.
  const old = { ...w }; delete old.inherits;
  assert.equal(visibleWorld(old, { ...where, finished: [] }), null);
  assert.ok(visibleWorld(old, { ...where, finished: ["b1"] }));
});
test("an inherited note is never read as this book's, even when its anchor id collides", () => {
  // Its `from` is book 1's ch1.para01; book 2 also has a ch1.para01, already passed.
  const w = { text: "Book one's world.", from: "ch1.para01", inherited: true, inherits: ["b1"] };
  const where = { ords: book2, position: at("ch2.para07"), book: "b2", earlier: ["b1"] };
  assert.equal(visibleWorld(w, { ...where, finished: [] }), null);
  assert.deepEqual(visibleWorld(w, { ...where, finished: ["b1"] }), { text: "Book one's world.", own: false });
  const bare = { text: "Book one's world.", from: "ch1.para01", inherited: true };
  assert.equal(visibleWorld(bare, { ...where, finished: [] }), null);
});
test("no note, or an empty one, shows nothing", () => {
  assert.equal(visibleWorld(null, { ords: book2, position: 4 }), null);
  assert.equal(visibleWorld({ text: "  ", from: "ch1.para01" }, { ords: book2, position: 4 }), null);
});

test("the picture sheet's note: an automatic note is never shown and may be replaced", () => {
  const gate = { ords: book1, position: 3 };
  const r = sheetWorld({ text: "Mines and tunnels.", from: "ch1.para01" }, gate);
  assert.equal(r.world, null);
  assert.equal(r.canEditWorld, true);
  assert.deepEqual(sheetWorld(null, gate), { world: null, canEditWorld: true });
});
test("the picture sheet's note: the person's own visible note is shown and may be changed", () => {
  const r = sheetWorld({ text: "A walled city.", edited: true, from: "ch1.para09" }, { ords: book1, position: 1 });
  assert.equal(r.world?.text, "A walled city.");
  assert.equal(r.canEditWorld, true);
});
test("the picture sheet's note: the person's own note hidden at the position is neither shown nor written over", () => {
  const r = sheetWorld({ text: "A walled city.", edited: true, from: "ch2.para03" }, { ords: book1, position: 1 });
  assert.deepEqual(r, { world: null, canEditWorld: false });
  const hiddenBook = sheetWorld({ text: "A walled city.", edited: true, inherited: true, inherits: ["b1"], from: "ch1.para01" },
    { ords: book2, position: 4, book: "b2", finished: [], earlier: ["b1"] });
  assert.deepEqual(hiddenBook, { world: null, canEditWorld: false });
});
test("the picture sheet's note: an inherited own note is shown once its book is finished, but not changed here", () => {
  const r = sheetWorld({ text: "A walled city.", edited: true, inherited: true, inherits: ["b1"], from: "ch1.para01" },
    { ords: book2, position: 0, book: "b2", finished: ["b1"], earlier: ["b1"] });
  assert.equal(r.world?.text, "A walled city.");
  assert.equal(r.canEditWorld, false);
});

test("a figure's reference in every shape the server and the records give it", () => {
  const url = "/api/art/6211b79150ee/ink/pddfbb1ef";
  assert.deepEqual(refParts(url), { id: "pddfbb1ef", set: "ink", url });                  // the prompt reply and each picture
  assert.deepEqual(refParts({ url }), { id: "pddfbb1ef", set: "ink", url });
  assert.deepEqual(refParts({ id: "pddfbb1ef", set: "anime", url }), { id: "pddfbb1ef", set: "anime", url });
  assert.deepEqual(refParts("pddfbb1ef"), { id: "pddfbb1ef", set: null, url: null });     // as a record stores it
  assert.deepEqual(refParts({ set: "anime", id: "p1" }), { id: "p1", set: "anime", url: null });
  for (const bad of [null, 3, "", "https://evil.example/api/art/h/ink/p1", "/api/art/h/ink/p1?x=1", "/api/art/h/../p1",
    "/api/art/h/Ink/p1", "javascript:alert(1)", { url: "https://evil.example/x.png" }, { id: "../x" }, ["p1"]]) {
    const got = refParts(bad);
    assert.ok(got === null || (got.url === null && /^[A-Za-z0-9_-]{1,64}$/.test(got.id)), JSON.stringify(bad));
  }
  assert.equal(refParts({ id: "p1", url: "https://evil.example/x.png" }).url, null);       // an id kept, a foreign URL never
});

test("an open lightbox closes only when a picture has none of its ids shown", () => {
  const shown = new Set(["pold", "pother"]);
  assert.equal(lightboxHides([["pold", "pold"], ["pother", "pother"]], shown), false);
  // fixed: the new id is not in the art set yet, the one it opened with is
  assert.equal(lightboxHides([["pnew", "pold"]], shown), false);
  // fetched again: the new id is shown and the old one gone
  assert.equal(lightboxHides([["pnew", "pold"]], new Set(["pnew"])), false);
  // the position moved back before the picture: neither is shown
  assert.equal(lightboxHides([["pnew", "pold"], ["pother", "pother"]], new Set(["pother"])), true);
  assert.equal(lightboxHides([["pold", undefined]], new Set()), true);
  assert.equal(lightboxHides([], shown), false);
  assert.equal(lightboxHides(null, shown), false);
});

test("a comic's panels and their captions come only from the view the reader has now", () => {
  assert.deepEqual(cleanPanels(["e1", "e2", "e1", 3, "", null, "e3"]), ["e1", "e2", "e3"]);   // strings, each once
  assert.deepEqual(cleanPanels(["a", "b", "c", "d", "e", "f", "g"]), ["a", "b", "c", "d", "e", "f"]);   // at most six
  for (const bad of [null, undefined, "e1", { 0: "e1" }]) assert.deepEqual(cleanPanels(bad), []);
  const view = new Map([["e1", "Harker reaches the castle."], ["e3", "The Count reads the map."]]);
  const text = (id) => view.get(id) ?? null;
  // a panel whose event is not in the view is left out, and the others keep their own panel numbers
  assert.deepEqual(panelCaptions(["e1", "e2", "e3"], text), [{ n: 1, text: "Harker reaches the castle." }, { n: 3, text: "The Count reads the map." }]);
  assert.deepEqual(panelCaptions(["e1"], () => ""), []);
  assert.deepEqual(panelCaptions(["e1"], null), []);
  assert.deepEqual(panelCaptions(undefined, text), []);
});

const faceVectors = JSON.parse(readFileSync(join(here, "../fixtures/face_gate.json"), "utf8"));
test("a face: the shared vectors (shown.face_shown)", () => {
  const ords = new Map(Object.entries(faceVectors.ords));
  const firsts = firstAppearances(faceVectors.doc, ords);
  for (const c of faceVectors.cases) {
    assert.equal(visibleFace(c.rec, { here: c.here, ords, firsts, position: c.position, whole: c.whole, bookFinished: c.bookFinished }), c.expect, c.name);
  }
});
test("a face's facts: strings only, each once", () => {
  assert.deepEqual(faceFactLines({ faceFacts: [{ item: "f1", book: "b", text: "Dark hair." }, { text: " Dark hair. " }, { text: "" }, null, { text: 3 }, { text: "Grey eyes." }] }), ["Dark hair.", "Grey eyes."]);
  assert.deepEqual(faceFactLines({}), []);
});
test("between: book one's face shows in book two once the character appears there, book one unfinished, and is the one choice", () => {
  const ords = new Map(Object.entries(faceVectors.ords));
  const firsts = firstAppearances(faceVectors.doc, ords);
  const f1 = { id: "f1", kind: "face", target: "e1", from: "zz", book: "one", textHash: "h1", url: "/api/art/h1/ink/f1" };
  const ask = (position, finished = new Set()) => earlierFacesShown([f1], { before: new Set(["one"]), ords, firsts, position, finished });
  assert.deepEqual(ask(0), []);                      // e1 first appears at ordinal 1
  assert.deepEqual(ask(1), [f1]);                    // appeared, book one not finished
  assert.deepEqual(earlierFacesShown([f1], { before: new Set(), ords, firsts, position: 3 }), []);   // not an earlier book
  assert.deepEqual(earlierFacesShown([f1], { before: new Set(["one"]), have: new Set(["h1/f1"]), ords, firsts, position: 3 }), []);
  const own = { rec: { id: "f2", target: "e1" }, book: "two", ord: 4 };
  const early = { rec: f1, book: "one", ord: -1 };
  const rank = (p) => [p.book === "two" ? 1 : 0, p.ord];
  assert.equal(latestFace([early], "e1", rank), early);           // the earlier book's face stands for the character
  assert.equal(latestFace([early, own], "e1", rank), own);        // a later book's face takes over
  assert.equal(latestFace([early], "e2", rank), null);
});
test("a face's facts in the browser: this book's by the view, an earlier book's by the finished set, the prompt only when all pass", () => {
  const facts = [{ item: "b1.f1", book: "one", text: "Dark braided hair." }, { item: "b2.f1", book: "two", text: "Grey in her hair." }, { item: "b2.f2", book: "two", text: "Aged thirty." }];
  const gate = (o) => gateFaceFacts(facts, { book: "two", ...o });
  // book one unfinished: its sentence is out and the prompt (all) with it
  let g = gate({ viewIds: new Set(["b2.f1", "b2.f2"]), finished: new Set() });
  assert.deepEqual(g, { lines: ["Grey in her hair.", "Aged thirty."], all: false });
  // book one finished and both of this book's items in the view: everything shows
  g = gate({ viewIds: new Set(["b2.f1", "b2.f2"]), finished: new Set(["one"]) });
  assert.equal(g.all, true); assert.equal(g.lines.length, 3);
  // unticking book one takes its sentence and the prompt away again
  g = gate({ viewIds: new Set(["b2.f1", "b2.f2"]), finished: new Set() });
  assert.equal(g.all, false);
  // an item of this book not in the view yet (not revealed) is out
  g = gate({ viewIds: new Set(["b2.f1"]), finished: new Set(["one"]) });
  assert.deepEqual(g.lines, ["Dark braided hair.", "Grey in her hair."]); assert.equal(g.all, false);
  // a malformed sentence never shows and no facts is nothing to hide
  assert.equal(gateFaceFacts([{ text: "x" }, null], { book: "two" }).all, false);
  assert.deepEqual(gateFaceFacts(undefined, { book: "two" }), { lines: [], all: true });
});
test("a face sheet for an earlier book's face holds while visibleFace holds and drops when the character is not in this book yet", () => {
  const ords = new Map(Object.entries(faceVectors.ords));
  const firsts = firstAppearances(faceVectors.doc, ords);
  const rec = { id: "face", kind: "face", target: "e1", from: "x9", book: "one", textHash: "h1", url: "/api/art/h1/ink/f1" };
  const holds = (position, finished = new Set()) => earlierFacesShown([rec], { before: new Set(["one"]), ords, firsts, position, finished }).length === 1;
  assert.equal(holds(2), true);
  assert.equal(holds(0), false);              // moved back before the character's first appearance here
  assert.equal(holds(0, new Set(["one"])), true);   // but a finished book's face stays
});

test("an open face sheet's words are stale when the position or the finished books change, and only then", () => {
  const asked = faceAskKey({ p: "a5", finished: ["one", "two"] });
  assert.equal(faceWordsStale(asked, { p: "a5", finished: ["two", "one"] }), false);   // same, order aside
  assert.equal(faceWordsStale(asked, { p: "a5", finished: ["one"] }), true);           // a book unticked
  assert.equal(faceWordsStale(asked, { p: "a4", finished: ["one", "two"] }), true);    // moved back
  assert.equal(faceWordsStale(asked, { p: "a6", finished: ["one", "two"] }), true);    // moved on
  assert.equal(faceWordsStale(faceAskKey({ p: "a5" }), { p: "a5", finished: [] }), false);
});

test("a face move during a draw is caught when the draw ends: the key asked with at the start differs from the one now", () => {
  const asked = faceAskKey({ p: "a5", finished: ["one"] });      // the prompt on screen was asked with this
  const during = { p: "a5", finished: [] };                       // book one unticked while the draw was in flight
  assert.equal(faceWordsStale(asked, during), true);              // checked again when the draw fails: words down, asked again
  assert.equal(faceWordsStale(faceAskKey(during), during), false); // and not again once re-asked
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
