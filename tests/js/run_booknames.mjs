// booknames.js: lit names inside a page document, against a small fake DOM (Node has none).
//   node tests/js/run_booknames.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
globalThis.fetch = async () => ({ ok: true, text: async () => ".lk-name { text-decoration: underline; }" });
const { apply, clear, names } = await import(join(here, "../../src/lorekeeper/web/static/js/booknames.js"));
let failed = 0;
let chain = Promise.resolve();
const test = (name, fn) => { chain = chain.then(async () => { try { await fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } }); };

class N {
  constructor(type, name) { this.nodeType = type; this.nodeName = name; this.localName = name; this.parentNode = null; this.childNodes = []; this.attrs = {}; this.on = {}; }
  appendChild(c) { return this.insertBefore(c, null); }
  insertBefore(c, ref) {
    c.parentNode?.removeChild(c);
    const i = ref ? this.childNodes.indexOf(ref) : -1;
    c.parentNode = this;
    if (i < 0) this.childNodes.push(c); else this.childNodes.splice(i, 0, c);
    return c;
  }
  removeChild(c) { const i = this.childNodes.indexOf(c); if (i >= 0) this.childNodes.splice(i, 1); c.parentNode = null; return c; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(t, f) { this.on[t] = f; }
  set id(v) { this.attrs.id = String(v); }
  get id() { return this.attrs.id ?? ""; }
  set textContent(v) { this.childNodes = []; this.appendChild(text(v)); }
  get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map((c) => c.textContent).join(""); }
}
const text = (d) => { const n = new N(3, "#text"); n.data = d; return n; };
const el = (name, attrs = {}, ...kids) => { const n = new N(1, name); Object.assign(n.attrs, attrs); kids.forEach((k) => n.appendChild(typeof k === "string" ? text(k) : k)); return n; };
function all(n, out = []) { for (const c of n.childNodes) if (c.nodeType === 1) { out.push(c); all(c, out); } return out; }
function page(...blocks) {
  const head = el("head"), body = el("body", {}, ...blocks), root = el("html", {}, head, body);
  return { head, documentElement: root, createElement: (t) => new N(1, t), createTextNode: text,
    getElementById: (id) => all(root).find((x) => x.attrs.id === id) || null,
    querySelectorAll: (sel) => all(root).filter((x) => x.getAttribute("data-lk-seq") != null) };
}
const html = (n) => n.childNodes.map((c) => (c.nodeType === 3 ? c.data : `<${c.nodeName}${c.attrs.class ? "." + c.attrs.class.split(" ").pop() : ""}>${html(c)}</${c.nodeName}>`)).join("");

// Block b ends at (b + 1) / 10. "Mina Murray" is revealed at the end of block 3, "Count Dracula" at 7.
const view = { entities: [
  { id: "mina", type: "person", name: "Mina Murray", aliases: [] },
  { id: "drac", type: "person", name: "Count Dracula", aliases: [] },
  { id: "whitby", type: "place", name: "Whitby", aliases: [] }] };
const reveal = { "Mina Murray": 0.4, "Count Dracula": 0.8, Whitby: 0.4 };
const opened = [];
const ctx = (extra = {}) => ({ view, blockEnd: (s) => (s + 1) / 10, prefs: {}, nameAt: (id, v) => reveal[v] ?? Infinity,
  openEntry: (id) => opened.push(["entry", id]), openCard: (ids, e) => opened.push(["card", ids]), ...extra });
const blocks = () => [3, 4, 9].map((s) => el("p", { "data-lk-seq": String(s) }, "Mina ", el("em", {}, "Murray"), " saw Mina Murray at Whitby with Count Dracula."));

test("a name is lit only in blocks at or after its reveal; places only with the toggle", () => {
  const d = page(...blocks(), el("p", { "data-lk-seq": "1" }, "Mina Murray here."));
  apply(d, { index: 0 }, ctx());
  const ps = all(d.documentElement).filter((x) => x.localName === "p");
  assert.equal(html(ps[0]), "Mina <em>Murray</em> saw <span.lk-t-person>Mina Murray</span> at Whitby with Count Dracula.");
  assert.equal(html(ps[3]), "Mina Murray here.");   // block 1 ends before the reveal
  assert.match(html(ps[2]), /<span\.lk-t-person>Count Dracula<\/span>/);   // block 9 is past 0.8
  assert.ok(!/Count Dracula<\/span>/.test(html(ps[0])));   // block 3 ends at 0.4
  apply(d, { index: 0 }, ctx({ prefs: { places: true } }));
  assert.match(html(ps[0]), /<span\.lk-t-place>Whitby<\/span>/);
});

test("clear restores the original text nodes exactly", () => {
  const d = page(...blocks());
  const p = all(d.documentElement).find((x) => x.localName === "p");
  const before = [...p.childNodes];
  apply(d, {}, ctx());
  assert.notDeepEqual(p.childNodes, before);
  clear(d);
  assert.equal(p.childNodes.length, before.length);
  p.childNodes.forEach((c, i) => assert.equal(c, before[i]));
  assert.ok(!all(d.documentElement).some((x) => x.attrs.class?.includes("lk-name")));
});

test("a move back takes names out; a second apply with the same view changes nothing", () => {
  const d = page(...blocks());
  const p = all(d.documentElement).find((x) => x.localName === "p");
  apply(d, {}, ctx());
  const first = [...p.childNodes];
  apply(d, {}, ctx());
  p.childNodes.forEach((c, i) => assert.equal(c, first[i]));
  apply(d, {}, ctx({ nameAt: () => Infinity }));
  assert.ok(!/lk-name|<span/.test(html(p)));
  assert.equal(p.textContent, "Mina Murray saw Mina Murray at Whitby with Count Dracula.");
});

test("spans are role=button, focusable, and stop the tap from turning the page", () => {
  const d = page(...blocks());
  apply(d, {}, ctx());
  const s = all(d.documentElement).find((x) => x.localName === "span");
  assert.equal(s.attrs.role, "button"); assert.equal(s.attrs.tabindex, "0"); assert.equal(s.attrs["data-ids"], "mina");
  const ev = (key) => ({ key, stopped: false, prevented: false, preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; } });
  let e = ev(); s.on.click(e);
  assert.ok(e.stopped && e.prevented); assert.deepEqual(opened.pop(), ["card", ["mina"]]);
  e = ev("Enter"); s.on.keydown(e); assert.ok(e.stopped); assert.equal(opened.length, 1); opened.length = 0;
  e = ev("a"); s.on.keydown(e); assert.ok(!e.stopped && !opened.length);
  e = ev(" "); s.on.keydown(e); assert.ok(e.stopped); opened.length = 0;
});

test("without openCard the entry opens; without nameAt nothing is lit", () => {
  const d = page(...blocks());
  apply(d, {}, ctx({ openCard: null }));
  all(d.documentElement).find((x) => x.localName === "span").on.click({ preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(opened.pop(), ["entry", "mina"]);
  apply(d, {}, ctx({ nameAt: null }));
  assert.ok(!all(d.documentElement).some((x) => x.localName === "span"));
});

test("text inside links is left alone, and index text never becomes markup", () => {
  const evil = { entities: [{ id: "x", type: "person", name: "<img src=x onerror=1>", aliases: ["Eve"] }] };
  const d = page(el("p", { "data-lk-seq": "5" }, el("a", { href: "#" }, "Eve"), " and Eve <b>."));
  apply(d, {}, ctx({ view: evil, nameAt: () => -Infinity }));
  const spans = all(d.documentElement).filter((x) => x.localName === "span");
  assert.equal(spans.length, 1);
  assert.equal(spans[0].textContent, "Eve");
  assert.ok(!all(d.documentElement).some((x) => x.localName === "img" || x.localName === "b"));
});

test("a nested tagged block keeps its own text; the style is injected once", async () => {
  const d = page(el("div", { "data-lk-seq": "4" }, "Mina Murray", el("p", { "data-lk-seq": "5" }, "Mina Murray")));
  apply(d, {}, ctx()); apply(d, {}, ctx());
  assert.equal(all(d.documentElement).filter((x) => x.localName === "span").length, 2);
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(all(d.documentElement).filter((x) => x.attrs.id === "lk-booknames").length, 1);
});

test("the page on screen is lit from a view gated at its last block; later blocks and other sections keep the position's view", () => {
  const base = { entities: [view.entities[0]] };   // the position's view holds only Mina
  const screen = { entities: [view.entities[0], view.entities[1]] };   // gated at block 8, that block counted: Count Dracula too
  const asked = [];
  const mk = (last) => ctx({ view: base, lastOnScreen: () => last, viewAt: (seq) => { asked.push(seq); return screen; } });
  const blk = (s) => el("p", { "data-lk-seq": String(s) }, "Mina Murray saw Count Dracula.");
  const d = page(blk(7), blk(8), blk(9));
  apply(d, { index: 0 }, mk(8));
  const ps = all(d.documentElement).filter((x) => x.localName === "p");
  assert.deepEqual(asked, [8]);
  assert.match(html(ps[0]), /<span\.lk-t-person>Count Dracula<\/span>/);   // on screen, past its reveal: lit before the page turn
  assert.match(html(ps[1]), /<span\.lk-t-person>Count Dracula<\/span>/);
  assert.ok(!/Count Dracula<\/span>/.test(html(ps[2])));   // past the last block on screen: the position's view
  assert.match(html(ps[2]), /<span\.lk-t-person>Mina Murray<\/span>/);
  // A section that is not on screen (lastOnScreen null) never asks for the wider view.
  const d2 = page(blk(7), blk(8));
  asked.length = 0;
  apply(d2, { index: 1 }, mk(null));
  assert.deepEqual(asked, []);
  assert.ok(!/Count Dracula<\/span>/.test(html(all(d2.documentElement).filter((x) => x.localName === "p")[0])));
});
test("a name the wider view reveals is still lit only where its own reveal point allows", () => {
  const screen = { entities: view.entities.slice(0, 2) };
  const d = page(el("p", { "data-lk-seq": "5" }, "Count Dracula came."), el("p", { "data-lk-seq": "8" }, "Count Dracula came."));
  apply(d, { index: 0 }, ctx({ view: { entities: [] }, lastOnScreen: () => 8, viewAt: () => screen }));
  const ps = all(d.documentElement).filter((x) => x.localName === "p");
  assert.ok(!/<span/.test(html(ps[0])));   // block 5 ends at 0.6, before 0.8
  assert.match(html(ps[1]), /<span\.lk-t-person>Count Dracula<\/span>/);
});
test("names is the decorator shape", () => { assert.equal(names.apply, apply); assert.equal(names.clear, clear); });

await chain;
process.exit(failed ? 1 : 0);
