// finished.js: which earlier series books count as read, remembered per book, asked once.
//   node tests/js/run_finished.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const F = await import(join(here, "../../src/lorekeeper/web/static/js/finished.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

/** A localStorage stand-in. `broken` throws on every call, as a private window or a full store can. */
function memStore(init = {}, { broken = false } = {}) {
  const m = new Map(Object.entries(init));
  return {
    getItem: (k) => { if (broken) throw new Error("denied"); return m.has(k) ? m.get(k) : null; },
    setItem: (k, v) => { if (broken) throw new Error("denied"); m.set(k, String(v)); },
    raw: (k) => m.get(k),
  };
}
const read = (st) => JSON.parse(st.raw(F.FIN_KEY) || "{}");

test("the key is series id and book key", () => {
  assert.equal(F.FIN_KEY, "lk-finished");
  assert.equal(F.finKey("sherlock", "sign"), "sherlock/sign");
});

test("no choice means no earlier book is finished", () => {
  assert.deepEqual(F.chosenFinished(["scarlet"], null), []);
  assert.deepEqual(F.chosenFinished(["scarlet"], undefined), []);
  assert.deepEqual(F.chosenFinished(["scarlet"], ""), []);
});
test("a choice keeps only the books before this one, in order", () => {
  assert.deepEqual(F.chosenFinished(["a", "b", "c"], "c,a,zzz"), ["a", "c"]);
  assert.deepEqual(F.chosenFinished([], "a"), []);
});

test("an address fin wins, and is remembered the first time it is used", () => {
  assert.deepEqual(F.startFinished({ address: "scarlet", remembered: null, askable: ["scarlet"] }), { fin: "scarlet", remember: ["scarlet"], ask: false });
  assert.deepEqual(F.startFinished({ address: "", remembered: null, askable: ["scarlet"] }), { fin: "", remember: [], ask: false });
  // something remembered already: the address is shown, the memory is not overwritten
  assert.deepEqual(F.startFinished({ address: "", remembered: ["scarlet"], askable: ["scarlet"] }), { fin: "", remember: null, ask: false });
});
test("without fin the remembered answer is used and nothing is asked", () => {
  assert.deepEqual(F.startFinished({ address: null, remembered: ["a", "b"], askable: ["a", "b"] }), { fin: "a,b", remember: null, ask: false });
  assert.deepEqual(F.startFinished({ address: null, remembered: [], askable: ["a"] }), { fin: "", remember: null, ask: false });
});
test("with neither: none, and ask only when there is an earlier book to ask about", () => {
  assert.deepEqual(F.startFinished({ address: null, remembered: null, askable: ["a"] }), { fin: null, remember: null, ask: true });
  assert.deepEqual(F.startFinished({ address: null, remembered: null, askable: [] }), { fin: null, remember: null, ask: false });
  assert.deepEqual(F.startFinished(), { fin: null, remember: null, ask: false });
});

test("ask only about earlier books whose index is here", () => {
  const have = new Set(["one", "three"]);
  assert.deepEqual(F.askAbout(["one", "two", "three"], (k) => have.has(k)), ["one", "three"]);
  assert.deepEqual(F.askAbout([], () => true), [], "the first book of the order");
  assert.deepEqual(F.askAbout(["two"], (k) => have.has(k)), [], "no earlier index here: not asked");
});

test("remember and read back per book; [] is an answer", () => {
  const st = memStore();
  assert.equal(F.rememberedFinished(st, "s", "b2"), null);
  assert.equal(F.rememberFinished(st, "s", "b2", ["b1"]), true);
  assert.equal(F.rememberFinished(st, "s", "b3", []), true);
  assert.deepEqual(F.rememberedFinished(st, "s", "b2"), ["b1"]);
  assert.deepEqual(F.rememberedFinished(st, "s", "b3"), []);
  assert.equal(F.rememberedFinished(st, "other", "b2"), null, "another series");
  assert.deepEqual(read(st), { "s/b2": ["b1"], "s/b3": [] });
  F.rememberFinished(st, "s", "b2", []);   // a box unticked
  assert.deepEqual(F.rememberedFinished(st, "s", "b2"), []);
});
test("a broken or garbled store never throws and forgets", () => {
  const bad = memStore({}, { broken: true });
  assert.equal(F.rememberedFinished(bad, "s", "b"), null);
  assert.equal(F.rememberFinished(bad, "s", "b", ["a"]), false);
  assert.equal(F.seedFromReading(bad, [{ key: "k", hash: "#/reader?i=k&book=b&fin=a" }], () => "s"), 0);
  assert.equal(F.rememberedFinished(null, "s", "b"), null);
  for (const raw of ["not json", "[1,2]", "null", '{"s/b": "a"}', '{"s/b": [1]}']) {
    const st = memStore({ [F.FIN_KEY]: raw });
    assert.equal(F.rememberedFinished(st, "s", "b"), null, raw);
  }
  const mixed = memStore({ [F.FIN_KEY]: JSON.stringify({ "s/b": ["a", "a"], "s/c": "x", "": ["a"] }) });
  assert.deepEqual(F.readFinished(mixed), { "s/b": ["a"] });
});

test("migration: Reading-list addresses with fin seed the memory", () => {
  const st = memStore();
  const series = { k2: "sherlock", k3: "sherlock", k9: "hp", solo: null };
  const entries = [
    { key: "k2", hash: "#/reader?i=k2&p=300&book=sign&order=publication&fin=scarlet" },
    { key: "k3", hash: "#/reader?i=k3&p=10&book=hound&order=publication&fin=" },
    { key: "k9", hash: "#/reader?i=k9&p=10&book=chamber&order=publication" },   // never ticked: no seed, so it is asked
    { key: "solo", hash: "#/reader?i=solo&p=10" },
    { key: "gone", hash: "#/reader?i=gone&book=x&fin=y" },   // left the library
  ];
  assert.equal(F.seedFromReading(st, entries, (k) => series[k] ?? null), 2);
  assert.deepEqual(read(st), { "sherlock/sign": ["scarlet"], "sherlock/hound": [] });
  assert.equal(F.rememberedFinished(st, "hp", "chamber"), null);
});
test("migration keeps a book's remembered answer and runs again harmlessly", () => {
  const st = memStore({ [F.FIN_KEY]: JSON.stringify({ "sherlock/sign": [] }) });
  const entries = [{ key: "k2", hash: "#/reader?i=k2&book=sign&fin=scarlet" }];
  assert.equal(F.seedFromReading(st, entries, () => "sherlock"), 0);
  assert.deepEqual(F.rememberedFinished(st, "sherlock", "sign"), []);
  const st2 = memStore();
  assert.equal(F.seedFromReading(st2, entries, () => "sherlock"), 1);
  assert.equal(F.seedFromReading(st2, entries, () => "sherlock"), 0);
  assert.deepEqual(F.rememberedFinished(st2, "sherlock", "sign"), ["scarlet"]);
});
test("migration ignores anything that is not a Reader address", () => {
  const st = memStore();
  const n = F.seedFromReading(st, [null, {}, { key: "k", hash: "#/library?book=b&fin=a" }, { key: "k", hash: 7 }, { key: "k", hash: "#/reader?book=b&fin=a" }], () => "s");
  assert.equal(n, 1, "the entry's own key stands in for a missing i");
  assert.deepEqual(read(st), { "s/b": ["a"] });
  assert.equal(F.seedFromReading(memStore(), "nope", () => "s"), 0);
});

test("the question's words", () => {
  assert.deepEqual(F.question([{ key: "scarlet", title: "A Study in Scarlet" }], "Sherlock Holmes"),
    { title: "Have you read A Study in Scarlet?", yes: "Yes, I've read it", no: "No" });
  assert.deepEqual(F.question([{ key: "a", title: "A" }, { key: "b", title: "B" }], "Sherlock Holmes"),
    { title: "Which earlier books of Sherlock Holmes have you read?", yes: "Done", no: "None of them" });
  assert.match(F.question([{ key: "a", title: "A" }, { key: "b", title: "B" }], "").title, /of this series/);
});

test("a superseded book switch never writes the previous book's finished books back", () => {
  // book 2 has "scarlet" ticked; switch to book 1 (load #5), then to book 3 (load #6) before #5 returns stale
  assert.equal(F.afterFailedSwitch({ was: "scarlet", current: null, started: 5, now: 6 }), null, "newer load started: keep what it has");
  assert.equal(F.afterFailedSwitch({ was: "scarlet", current: "x", started: 5, now: 6 }), "x");
  // the only load failed (an error opening the index): the book on screen keeps its choice
  assert.equal(F.afterFailedSwitch({ was: "scarlet", current: null, started: 5, now: 5 }), "scarlet");
  assert.equal(F.afterFailedSwitch({ was: null, current: null, started: 5, now: 5 }), null);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
