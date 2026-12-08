// The Ask card (ask.js createAsk) built and driven in Node on a small fake DOM, with api.js stubbed.
// What it proves: the one line the card adds about where the reader is comes only from ctx.where() (the Reader's own
// sentence, which names chapters entered or finished), follows the position when it moves and holds nothing of its own;
// a source chip says what the Reader's label function says (so a passage at or past the position stays "The book") and
// never the cite's own chapter field; a source that cannot be opened is not a button; the card talks to the server only
// through askStatus and ask. Run by tests/test_js_askcard.py.
//   node tests/js/run_askcard.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import assert from "node:assert/strict";

class FakeNode {}
class FakeText extends FakeNode { constructor(t) { super(); this.data = String(t); this.parent = null; } get textContent() { return this.data; } }
class FakeElement extends FakeNode {
  constructor(tag) {
    super(); this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.dataset = {}; this.style = {};
    this.className = ""; this.listeners = {}; this.parent = null; this.hidden = false; this.value = ""; this.disabled = false;
    this.classList = { add: (c) => { this.className = `${this.className} ${c}`.trim(); }, toggle: () => {}, contains: (c) => this.className.split(/\s+/).includes(c) };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  async fire(ev, e = {}) { const evt = { preventDefault() {}, target: this, ...e }; for (const fn of this.listeners[ev] || []) await fn(evt); }
  append(...cs) { for (const c of cs) { if (c instanceof FakeNode) c.parent = this; this.childNodes.push(c); } }
  replaceChildren(...cs) { this.childNodes = []; this.append(...cs); }
  remove() { if (this.parent) this.parent.childNodes = this.parent.childNodes.filter((c) => c !== this); this.parent = null; }
  focus() { globalThis.document.activeElement = this; }
  contains(el) { for (let n = el; n; n = n.parent) if (n === this) return true; return false; }
  scrollIntoView() {}
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  get firstElementChild() { return this.children[0] || null; }
  set innerHTML(_) { this.childNodes = [new FakeElement("svg")]; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(t) { this.childNodes = t ? [new FakeText(t)] : []; }
  all(pred, out = []) { for (const c of this.children) { if (pred(c)) out.push(c); c.all(pred, out); } return out; }
  find(pred) { return this.all(pred)[0] || null; }
}
globalThis.Node = FakeNode;
globalThis.document = { createElement: (t) => new FakeElement(t), createTextNode: (t) => new FakeText(t), getElementById: () => null, documentElement: { dataset: {} }, activeElement: null };
globalThis.getComputedStyle = () => ({ lineHeight: "20px" });
globalThis.localStorage = { getItem: () => null, setItem: () => {} };

const calls = [];
globalThis.__askTest = { calls, status: { available: true, provider: "claude", label: "Claude", model: "m", modelLabel: "Claude Haiku 5.5", local: false }, answer: null };
const stub = (src) => `data:text/javascript,${encodeURIComponent(src)}`;
const API = stub(`export const api = {
  askStatus: async () => { globalThis.__askTest.calls.push("askStatus"); return globalThis.__askTest.status; },
  ask: async () => { globalThis.__askTest.calls.push("ask"); return globalThis.__askTest.answer; } };`);
const here = dirname(fileURLToPath(import.meta.url));
const jsDir = join(here, "../../src/lorekeeper/web/static/js");
let src = readFileSync(join(jsDir, "ask.js"), "utf8");
src = src.replace(/from "\.\/(\w+)\.js"/g, (m, name) => `from "${name === "api" ? API : pathToFileURL(join(jsDir, `${name}.js`)).href}"`);
const { createAsk } = await import(stub(src));

let failed = 0;
const test = async (name, fn) => { try { await fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

const ent = { id: "E1", name: "Holmes", aliases: [], profile: null, facets: [], history: [] };
const view = { entities: [ent], relations: [], relationHistory: [], events: [{ id: "V1" }], chapters: [{ id: "C1" }], recap: { id: "R1" } };
let where = "You're part way through Chapter XII.";
let openable = () => true;
const make = (extra = {}) => createAsk({
  key: () => "k", position: () => ({ key: "k", book: "b1", rank: 1, ord: 5, p: 0.4, order: "pub", finished: [], anchor: "a5" }),
  view: () => view, examples: () => [], canOpen: (c) => openable(c), open: () => {}, citeLabel: (c) => (c.kind === "passage" ? "The book" : null),
  hasBook: () => true, where: () => where, ...extra,
});
const ready = async (ask) => { const host = new FakeElement("div"); ask.mount(host); await ask.refreshStatus(); ask.mount(host); return host; };
const scopeOf = (root) => root.find((e) => e.className.split(/\s+/).includes("ask-scope"));
const submit = async (ask, text) => {
  const field = ask.root.find((e) => e.tagName === "TEXTAREA");
  field.value = text; await ask.root.find((e) => e.tagName === "FORM").fire("submit");
  await new Promise((r) => setTimeout(r, 0));
};

await test("the scope line is the Reader's own sentence and no other chapter text", async () => {
  where = "You're part way through Chapter XII.";
  const ask = make(); await ready(ask);
  const sc = scopeOf(ask.root);
  assert.equal(sc.hidden, false);
  assert.equal(sc.textContent, "Answers use only what you've read. You're part way through Chapter XII.");
});

await test("it follows the position and keeps nothing of the old one", async () => {
  where = "You're at the end of Chapter XII.";
  const ask = make(); await ready(ask);
  assert.match(scopeOf(ask.root).textContent, /end of Chapter XII\.$/);
  where = "You haven't started Chapter 14 yet.";   // moved back
  ask.check();
  assert.doesNotMatch(scopeOf(ask.root).textContent, /XII/);
  assert.match(scopeOf(ask.root).textContent, /Chapter 14 yet\.$/);
  where = "";   // no sentence to give: the line says only what answers use
  ask.check();
  assert.equal(scopeOf(ask.root).textContent, "Answers use only what you've read. ");
});

await test("without a model the scope line is hidden and the composer is gone", async () => {
  globalThis.__askTest.status = { available: false, reason: "no-model" };
  const ask = make(); await ready(ask);
  assert.equal(scopeOf(ask.root).hidden, true);
  assert.equal(ask.root.find((e) => e.tagName === "FORM").parent.hidden, true);
  globalThis.__askTest.status = { available: true, provider: "claude", label: "Claude", model: "m", modelLabel: "Claude Haiku 5.5", local: false };
});

await test("a source chip carries the Reader's label, never the cite's own chapter field", async () => {
  globalThis.__askTest.answer = { found: true, source: "both", note: null, answer: "He keeps it from Arthur.",
    cites: [{ kind: "passage", id: "p:b1:900", book: "b1", seq: 900, end: 902, chapter: "Chapter XX The Secret Door", number: 20 },
            { kind: "event", id: "V1", label: "Holmes keeps it from Watson" }] };
  const ask = make(); await ready(ask);
  await submit(ask, "Why?");
  const chips = ask.root.all((e) => e.className.split(/\s+/).includes("ask-cite"));
  assert.deepEqual(chips.map((c) => c.textContent), ["The book", "Holmes keeps it from Watson"]);
  assert.ok(!ask.root.textContent.includes("Secret Door"), "the cite's own chapter title is never printed");
  assert.ok(chips.every((c) => c.className.split(/\s+/).includes("chip")));
});

await test("a source that cannot be opened is not a button; one that can is", async () => {
  openable = (c) => c.kind === "event";
  const ask = make(); await ready(ask);
  await submit(ask, "Why?");
  const chips = ask.root.all((e) => e.className.split(/\s+/).includes("ask-cite"));
  assert.deepEqual(chips.map((c) => c.tagName), ["SPAN", "BUTTON"]);
  openable = () => true;
});

await test("the card asks the server only for its status and for answers", async () => {
  const ask = make(); await ready(ask);
  await submit(ask, "Who is Holmes?");
  assert.ok(calls.length > 0);
  assert.ok(calls.every((c) => c === "askStatus" || c === "ask"), calls.join());
});

process.exit(failed ? 1 : 0);
