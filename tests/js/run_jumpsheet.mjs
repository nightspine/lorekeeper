// jumpsheet.js: opening Jump and pressing Enter never moves the reader; the chapter being read stays marked.
//   node tests/js/run_jumpsheet.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

// Just enough DOM for h() and a key press: elements with classes, attributes, listeners, a value and children.
class FakeNode {}
class FakeText extends FakeNode { constructor(t) { super(); this.data = t; } get textContent() { return this.data; } }
class FakeElement extends FakeNode {
  constructor(tag) {
    super(); this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.dataset = {}; this.style = {};
    this.className = ""; this.listeners = {}; this.id = ""; this.value = "";
    this.classList = { add: (c) => { this.className = `${this.className} ${c}`.trim(); }, contains: (c) => this.className.split(/\s+/).includes(c) };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, ev = {}) {
    const e = { type, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...ev };
    for (const fn of this.listeners[type] || []) fn(e);
    return e;
  }
  append(...cs) { for (const c of cs) this.childNodes.push(c); }
  replaceChildren() { this.childNodes = []; }
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
}
globalThis.Node = FakeNode;
globalThis.document = { createElement: (t) => new FakeElement(t), createTextNode: (t) => new FakeText(t) };
globalThis.LK_STRICT_DOM = true;

const here = dirname(fileURLToPath(import.meta.url));
const { jumpSheet, pctTarget } = await import(join(here, "../../src/lorekeeper/web/static/js/jumpsheet.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

/** What a browser does with Enter on the focused element: keydown first, then, unless that was prevented, a click on a
 *  button (its default action). Nothing else Enter does here can move the reader. */
function pressEnter(el) {
  const e = el.dispatch("keydown", { key: "Enter" });
  if (!e.defaultPrevented && el.tagName === "BUTTON") el.dispatch("click");
}
/** sheet() focuses `focus` when one is given, else its own heading, a tabindex=-1 h2 with no handlers. */
const focusedOnOpen = (js) => js.focus || new FakeElement("h2");

// Dracula at 50%: part way through Chapter XIV, chapters after it unread.
const rows = [
  { name: "Chapter XII Dr. Seward’s Diary", end: 0.42, now: false, reached: true },
  { name: "Chapter XIII Dr. Seward’s Diary—continued", end: 0.47, now: false, reached: true },
  { name: "Chapter XIV Mina Harker’s Journal", end: 0.51, now: true, reached: true },
  { name: "Chapter 15", end: 0.55, now: false, reached: false },
];
function open(p = 0.504) {
  const moves = [], closes = [];
  const js = jumpSheet({ p, rows, go: (to) => moves.push(to), close: () => closes.push(1) });
  const els = js.content.filter(Boolean).flatMap((n) => (n instanceof FakeElement ? [n, ...n.all()] : []));
  return { js, moves, closes, els };
}

test("opening Jump and pressing Enter does not change the position", () => {
  for (const p of [0, 0.004, 0.504, 0.999, 1]) {
    const { js, moves } = open(p);
    pressEnter(focusedOnOpen(js));
    pressEnter(focusedOnOpen(js));
    assert.deepEqual(moves, [], `p=${p}`);
  }
});

test("the harness has teeth: Enter on the current chapter's row would move the reader", () => {
  const { moves, els } = open();
  const now = els.find((e) => e.tagName === "BUTTON" && e.getAttribute("aria-current") === "true");
  pressEnter(now);
  assert.deepEqual(moves, [0.51]);
});

test("nothing in the sheet is focused on open: not a row, not the field", () => {
  assert.equal(open().js.focus, null);
});

test("Enter in the untouched percent field moves nobody, so 50.4% is never snapped to 50%", () => {
  const { js, moves, closes } = open(0.504);
  assert.equal(js.field.value, "50");
  pressEnter(js.field);
  assert.deepEqual(moves, []);
  assert.deepEqual(closes, []);
});

test("Go on the untouched field closes the sheet and moves nobody", () => {
  const { moves, closes, els } = open(0.504);
  const goBtn = els.find((e) => e.tagName === "BUTTON" && e.textContent === "Go");
  goBtn.dispatch("click");
  assert.deepEqual(moves, []);
  assert.deepEqual(closes, [1]);
});

test("a typed percentage still moves, by Enter or by Go", () => {
  const a = open(0.504);
  a.js.field.value = "30";
  pressEnter(a.js.field);
  assert.deepEqual(a.moves, [0.3]);
  const b = open(0.504);
  b.js.field.value = "75";
  b.els.find((e) => e.tagName === "BUTTON" && e.textContent === "Go").dispatch("click");
  assert.deepEqual(b.moves, [0.75]);
});

test("the chapter being read is marked, and only it", () => {
  const { els } = open();
  const current = els.filter((e) => e.getAttribute("aria-current") === "true");
  assert.equal(current.length, 1);
  assert.match(current[0].textContent, /^Chapter XIV Mina Harker’s Journal You’re here$/);
  const li = els.filter((e) => e.tagName === "LI" && e.classList.contains("now"));
  assert.equal(li.length, 1);
});

test("unread chapters keep their quiet divider before the first one", () => {
  const { els } = open();
  const lis = els.filter((e) => e.tagName === "LI");
  const at = lis.findIndex((e) => e.classList.contains("unread-divider"));
  assert.equal(lis[at + 1].textContent, "Chapter 15");
  assert.ok(lis[at + 1].classList.contains("ahead"));
});

test("pctTarget: only a typed number that differs from the one shown", () => {
  assert.equal(pctTarget("50", "50"), null);
  assert.equal(pctTarget("50", " 50 "), null);
  assert.equal(pctTarget("50", ""), null);
  assert.equal(pctTarget("50", "abc"), null);
  assert.equal(pctTarget("50", "49"), 0.49);
  assert.equal(pctTarget("50", "150"), 1);
  assert.equal(pctTarget("50", "-5"), 0);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
