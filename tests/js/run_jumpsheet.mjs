// Jump: opening it and pressing Enter or Space never moves the reader; the chapter being read stays marked.
//   node tests/js/run_jumpsheet.mjs
//
// The sheet is opened the way the Reader opens it, openJumpSheet() handing jumpSheet()'s parts to the real dom.js
// sheet(), on a small fake DOM that records which element sheet() actually focuses. Keys are pressed on that element
// the way a browser does: keydown bubbling up from it, then, unless a listener prevented it, the key's default action
// (Enter or Space on a button clicks it; Enter in a field inside a form submits the form).
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

// ---- a fake DOM: just what h(), icon() and sheet() touch ----
class FakeNode { constructor() { this.parentNode = null; } }
class FakeText extends FakeNode { constructor(t) { super(); this.data = String(t); } get textContent() { return this.data; } }
class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.dataset = {}; this.style = {};
    this.className = ""; this.id = ""; this.listeners = {};
    const cls = () => this.className.split(/\s+/).filter(Boolean);
    this.classList = {
      add: (...cs) => { for (const c of cs) if (!cls().includes(c)) this.className = [...cls(), c].join(" "); },
      remove: (...cs) => { this.className = cls().filter((c) => !cs.includes(c)).join(" "); },
      contains: (c) => cls().includes(c),
      toggle: (c, on) => { const want = on ?? !cls().includes(c); if (want) this.classList.add(c); else this.classList.remove(c); return want; },
    };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
  append(...cs) { for (const c of cs) { const n = c instanceof FakeNode ? c : new FakeText(c); n.parentNode?.childNodes.splice(n.parentNode.childNodes.indexOf(n), 1); n.parentNode = this; this.childNodes.push(n); } }
  replaceChildren(...cs) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...cs); }
  remove() { const p = this.parentNode; if (p) { p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null; } }
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  get firstElementChild() { return this.children[0] || null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(t) { this.replaceChildren(String(t)); }
  set innerHTML(_html) { this.replaceChildren(new FakeElement("svg")); }   // icon(): a fixed SVG, its markup is not under test
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === document.body; }
  focus() { document.activeElement = this; focusLog.push(this); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  matches(sel) {
    const m = /^([a-z0-9]*)((?:[.#][\w-]+)*)$/i.exec(sel.trim());
    if (!m) throw new Error(`fake DOM: unsupported selector ${sel}`);
    if (m[1] && m[1].toUpperCase() !== this.tagName) return false;
    return (m[2].match(/[.#][\w-]+/g) || []).every((p) => (p[0] === "." ? this.classList.contains(p.slice(1)) : this.id === p.slice(1)));
  }
  querySelector(sel) { return this.all().find((e) => sel.split(",").some((s) => e.matches(s))) || null; }
  querySelectorAll(sel) { return this.all().filter((e) => sel.split(",").some((s) => e.matches(s))); }
  closest(tag) { let n = this; while (n instanceof FakeElement) { if (n.tagName === tag) return n; n = n.parentNode; } return null; }
  // <dialog>
  showModal() { this.open = true; }
  close() { if (!this.open) return; this.open = false; fire(this, "close", { bubbles: false }); }
}
/** Dispatch an event on `target`, bubbling to its ancestors unless told not to. Returns the event. */
function fire(target, type, { bubbles = true, ...rest } = {}) {
  const ev = { type, target, defaultPrevented: false, stopped: false, ...rest,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } };
  for (let n = target; n instanceof FakeElement; n = bubbles ? n.parentNode : null) {
    ev.currentTarget = n;
    for (const fn of [...(n.listeners[type] || [])]) fn(ev);
    if (ev.stopped) break;
  }
  return ev;
}
let focusLog = [];
const frames = [];
globalThis.Node = FakeNode;
globalThis.HTMLElement = FakeElement;
globalThis.document = { createElement: (t) => new FakeElement(t), createTextNode: (t) => new FakeText(t), body: new FakeElement("body"), activeElement: null };
globalThis.window = { scrollY: 0, scrollTo() {}, scrollBy() {} };
globalThis.MutationObserver = class { observe() {} disconnect() {} };
globalThis.matchMedia = () => ({ matches: true });
globalThis.requestAnimationFrame = (fn) => frames.push(fn);
globalThis.LK_STRICT_DOM = true;
const flushFrames = () => { while (frames.length) frames.shift()(); };

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { sheet } = await import(join(js, "dom.js"));
const { openJumpSheet, pctTarget } = await import(join(js, "jumpsheet.js"));
let failed = 0;
const desc = (e) => (e ? `${e.tagName}.${e.className} "${e.textContent}"` : "nothing");
/** Same element, with a short message (assert.equal would print both fake DOM trees). */
const same = (a, b, msg) => assert.ok(a === b, `${msg ? `${msg}: ` : ""}got ${desc(a)}, wanted ${desc(b)}`);
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

/** Press a key on whatever has focus, as a browser does. */
function press(key) {
  const t = document.activeElement;
  const ev = fire(t, "keydown", { key });
  if (ev.defaultPrevented) return;
  if (t.tagName === "BUTTON" && (key === "Enter" || key === " ")) fire(t, "click");
  else if (t.tagName === "INPUT" && key === "Enter" && t.closest("FORM")) fire(t.closest("FORM"), "submit");
}

// Dracula at 50%: part way through Chapter XIV, chapters after it unread.
const ROWS = [
  { name: "Chapter XII Dr. Seward’s Diary", end: 0.42, now: false, reached: true },
  { name: "Chapter XIII Dr. Seward’s Diary—continued", end: 0.47, now: false, reached: true },
  { name: "Chapter XIV Mina Harker’s Journal", end: 0.51, now: true, reached: true },
  { name: "Chapter 15", end: 0.55, now: false, reached: false },
];
/** Open Jump as the Reader does (its `go` closes the sheet, then moves), from a ruler button that had focus. */
function open(p = 0.504, rows = ROWS) {
  document.body.replaceChildren();
  const opener = new FakeElement("button");
  document.body.append(opener);
  opener.focus();
  focusLog = [];
  const moves = [];
  let sh = null;
  const closeTop = () => sh?.close(true);
  sh = openJumpSheet(sheet, { p, rows, go: (to) => { closeTop(); moves.push(to); }, close: closeTop });
  const dlg = sh.el;
  const find = (pred) => dlg.all().find(pred);
  return {
    sh, dlg, moves, opener,
    heading: find((e) => e.tagName === "H2" && e.classList.contains("sheet-title")),
    field: find((e) => e.tagName === "INPUT" && e.classList.contains("jump-pct")),
    goBtn: find((e) => e.tagName === "BUTTON" && e.textContent === "Go"),
    nowBtn: find((e) => e.tagName === "BUTTON" && e.getAttribute("aria-current") === "true"),
    list: find((e) => e.tagName === "OL" && e.classList.contains("jump-list")),
    isOpen: () => Boolean(dlg.open) && dlg.isConnected,
  };
}

test("Jump opens with focus on the sheet's own heading, not the current row or the percent field", () => {
  const j = open();
  flushFrames();   // the list is centred a frame later: that must not move focus either
  const f = document.activeElement;
  same(f, j.heading, "focused on open");
  assert.equal(f.textContent, "Jump to");
  assert.equal(f.getAttribute("tabindex"), "-1");
  assert.ok(f.closest("DIALOG") === j.dlg && j.dlg.isConnected, "the heading is the open sheet's");
  assert.ok(f !== j.nowBtn && f !== j.field, `focused ${desc(f)}`);
  assert.ok(focusLog.length === 1 && focusLog[0] === j.heading, `focused on the way: ${focusLog.map(desc).join(", ")}`);
});

test("opening Jump and pressing Enter does not change the position", () => {
  for (const p of [0, 0.004, 0.504, 0.999, 1]) {
    const j = open(p);
    flushFrames();
    press("Enter");
    press("Enter");
    assert.deepEqual(j.moves, [], `p=${p}`);
    assert.ok(j.isOpen(), `p=${p}: the sheet stays open`);
    same(document.activeElement, j.heading, `p=${p}`);
  }
});

test("opening Jump and pressing Space does not change the position", () => {
  for (const p of [0, 0.504, 1]) {
    const j = open(p);
    flushFrames();
    press(" ");
    press(" ");
    assert.deepEqual(j.moves, [], `p=${p}`);
    assert.ok(j.isOpen(), `p=${p}`);
  }
});

test("the harness has teeth: Enter or Space on the current chapter's row moves the reader", () => {
  for (const key of ["Enter", " "]) {
    const j = open();
    j.nowBtn.focus();
    press(key);
    assert.deepEqual(j.moves, [0.51], JSON.stringify(key));
    assert.ok(!j.isOpen(), "a move closes the sheet");
  }
});

test("the sheet has no form, so no key in it can submit one", () => {
  const j = open();
  assert.equal(j.dlg.all().filter((e) => e.tagName === "FORM").length, 0);
  assert.equal(j.field.closest("FORM"), null);
});

test("Enter or Space in the untouched percent field moves nobody, so 50.4% is never snapped to 50%", () => {
  for (const key of ["Enter", " "]) {
    const j = open(0.504);
    assert.equal(j.field.value, "50");
    j.field.focus();
    press(key);
    assert.deepEqual(j.moves, [], JSON.stringify(key));
    assert.ok(j.isOpen(), JSON.stringify(key));
  }
});

test("Go on the untouched field, by click, Enter or Space, closes Jump and moves nobody", () => {
  for (const how of ["click", "Enter", " "]) {
    const j = open(0.504);
    if (how === "click") fire(j.goBtn, "click");
    else { j.goBtn.focus(); press(how); }
    assert.deepEqual(j.moves, [], how);
    assert.ok(!j.isOpen(), `${how}: closed`);
    same(document.activeElement, j.opener, `${how}: focus back where it was`);
  }
});

test("a typed percentage still moves, by Enter in the field or by Go", () => {
  const a = open(0.504);
  a.field.value = "30";
  a.field.focus();
  press("Enter");
  assert.deepEqual(a.moves, [0.3]);
  for (const how of ["click", "Enter", " "]) {
    const b = open(0.504);
    b.field.value = "75";
    if (how === "click") fire(b.goBtn, "click");
    else { b.goBtn.focus(); press(how); }
    assert.deepEqual(b.moves, [0.75], how);
  }
});

test("the chapter being read is marked, only it, and the list is scrolled to it", () => {
  const j = open();
  const current = j.dlg.all().filter((e) => e.getAttribute("aria-current") === "true");
  assert.equal(current.length, 1);
  assert.match(current[0].textContent, /^Chapter XIV Mina Harker’s Journal You’re here$/);
  const row = j.list.querySelector(".jump-row.now");
  assert.equal(j.list.all().filter((e) => e.tagName === "LI" && e.classList.contains("now")).length, 1);
  Object.assign(j.list, { scrollHeight: 1000, clientHeight: 300, scrollTop: 0 });
  Object.assign(row, { offsetTop: 600, offsetHeight: 40 });
  flushFrames();
  assert.equal(j.list.scrollTop, 470);
  same(document.activeElement, j.heading);
});

test("unread chapters keep their quiet divider before the first one", () => {
  const j = open();
  const lis = j.list.children;
  const at = lis.findIndex((e) => e.classList.contains("unread-divider"));
  assert.equal(lis[at + 1].textContent, "Chapter 15");
  assert.ok(lis[at + 1].classList.contains("ahead"));
  assert.equal(j.dlg.querySelector("p.jump-help").textContent, "Or choose the last chapter you've finished.");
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
