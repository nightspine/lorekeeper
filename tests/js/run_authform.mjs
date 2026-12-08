// auth.js passwordForm: a submit the server accepts clears every field, says "Password saved" and calls onSaved;
// a refused one puts the server's message under the field it is about. The sign-in and change-password pages are one raised
// Lantern card each, with the brand at its head and nothing but the form in it. app.js and api.js are replaced by stubs.
//   node tests/js/run_authform.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import assert from "node:assert/strict";

// Just enough DOM for h(), icon() and toast().
class FakeNode {}
class FakeText extends FakeNode { constructor(t) { super(); this.data = String(t); } get textContent() { return this.data; } }
class FakeElement extends FakeNode {
  constructor(tag) {
    super(); this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.dataset = {}; this.style = {};
    this.className = ""; this.listeners = {}; this.parent = null;
    this.hidden = false; this.value = ""; this.type = ""; this.disabled = false; this.title = "";
    this.classList = { add: (c) => { this.className = `${this.className} ${c}`.trim(); }, contains: (c) => this.className.split(/\s+/).includes(c) };
  }
  get id() { return this.attrs.id ?? ""; }
  set id(v) { this.attrs.id = String(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  async fire(ev, e = {}) { const evt = { preventDefault() {}, target: this, ...e }; for (const fn of this.listeners[ev] || []) await fn(evt); }
  append(...cs) { for (const c of cs) { if (c instanceof FakeElement) c.parent = this; this.childNodes.push(c); } }
  replaceChildren() { this.childNodes = []; }
  remove() { if (this.parent) this.parent.childNodes = this.parent.childNodes.filter((c) => c !== this); this.parent = null; }
  focus() { globalThis.document.activeElement = this; }
  select() {}
  querySelector(sel) { return sel.startsWith("#") ? this.find((el) => el.id === sel.slice(1)) : null; }
  contains(el) { for (let n = el; n; n = n.parent) if (n === this) return true; return false; }
  matches() { return false; }
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  get firstElementChild() { return this.children[0] || null; }
  set innerHTML(_) { this.childNodes = [new FakeElement("svg")]; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(t) { this.childNodes = t ? [new FakeText(t)] : []; }
  find(pred) {
    for (const c of this.children) { if (pred(c)) return c; const d = c.find(pred); if (d) return d; }
    return null;
  }
}
const toasts = new FakeElement("div");
globalThis.Node = FakeNode;
globalThis.document = {
  createElement: (t) => new FakeElement(t), createTextNode: (t) => new FakeText(t),
  getElementById: (id) => (id === "toasts" ? toasts : null), documentElement: { dataset: {} }, activeElement: null,
};

// Stubs for the two modules auth.js imports that need a running app; the test sets what the server answers.
const calls = [];
globalThis.__authTest = { calls, answer: async () => ({ ok: true }), login: async () => ({ ok: true }) };
const stub = (src) => `data:text/javascript,${encodeURIComponent(src)}`;
const APP = stub(`export const state = { session: { user: { name: "admin" }, setup: false } };
export const parseHash = () => ({ params: new URLSearchParams() });
export const refreshSession = async () => {}; export const signOut = async () => {};`);
const API = stub(`export const api = { login: (u, p) => globalThis.__authTest.login(u, p), changePassword: (current, next) => { globalThis.__authTest.calls.push([current, next]); return globalThis.__authTest.answer(); } };
export const safeNext = (x) => x;`);

const here = dirname(fileURLToPath(import.meta.url));
const jsDir = join(here, "../../src/lorekeeper/web/static/js");
let src = readFileSync(join(jsDir, "auth.js"), "utf8");
src = src.replace(/from "\.\/(\w+)\.js"/g, (m, name) => {
  if (name === "app") return `from "${APP}"`;
  if (name === "api") return `from "${API}"`;
  return `from "${pathToFileURL(join(jsDir, `${name}.js`)).href}"`;
});
const { mountLogin, mountPassword, passwordForm } = await import(stub(src));

let failed = 0;
const test = async (name, fn) => { try { await fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const byId = (form, id) => form.find((el) => el.id === id);
const fill = (form, values) => { for (const [id, v] of Object.entries(values)) byId(form, id).value = v; };
const GOOD = { "pw-current": "the old one, twelve+", "pw-new": "a sentence you will remember", "pw-confirm": "a sentence you will remember" };

await test("a submit the server accepts clears the fields, toasts and calls onSaved", async () => {
  calls.length = 0; toasts.replaceChildren();
  let saved = 0;
  const form = passwordForm({ onSaved: () => { saved++; } });
  fill(form, GOOD);
  await form.fire("submit");
  assert.deepEqual(calls, [["the old one, twelve+", "a sentence you will remember"]]);
  for (const id of Object.keys(GOOD)) assert.equal(byId(form, id).value, "", `${id} cleared`);
  assert.equal(saved, 1);
  assert.match(toasts.textContent, /Password saved/);
  for (const id of Object.keys(GOOD)) assert.equal(byId(form, id).hasAttribute("aria-invalid"), false);
  const save = form.find((el) => el.tagName === "BUTTON" && el.textContent === "Save password");
  assert.ok(save, "the Save button is back to its idle label");
  assert.equal(save.disabled, false);
});

await test("without the current-password field the server gets an empty current one", async () => {
  calls.length = 0;
  let saved = 0;
  const form = passwordForm({ requireCurrent: false, onSaved: () => { saved++; } });
  assert.equal(byId(form, "pw-current"), null);
  fill(form, { "pw-new": GOOD["pw-new"], "pw-confirm": GOOD["pw-confirm"] });
  await form.fire("submit");
  assert.deepEqual(calls, [["", "a sentence you will remember"]]);
  assert.equal(saved, 1);
  assert.equal(byId(form, "pw-new").value, "");
});

await test("problems found in the browser never reach the server", async () => {
  calls.length = 0;
  let saved = 0;
  const form = passwordForm({ onSaved: () => { saved++; } });
  fill(form, { "pw-current": "", "pw-new": "short", "pw-confirm": "other" });
  await form.fire("submit");
  assert.equal(calls.length, 0);
  assert.equal(saved, 0);
  for (const id of ["pw-current", "pw-new", "pw-confirm"]) assert.equal(byId(form, id).getAttribute("aria-invalid"), "true", id);
  assert.equal(byId(form, "pw-status").textContent, "3 fields need attention.");
});

await test("a refused change puts the server's message under the field it is about and keeps the text", async () => {
  calls.length = 0;
  globalThis.__authTest.answer = async () => { throw new Error("The current password is wrong."); };
  let saved = 0;
  const form = passwordForm({ onSaved: () => { saved++; } });
  fill(form, GOOD);
  await form.fire("submit");
  globalThis.__authTest.answer = async () => ({ ok: true });
  assert.equal(calls.length, 1);
  assert.equal(saved, 0);
  assert.equal(byId(form, "pw-current").getAttribute("aria-invalid"), "true");
  assert.equal(byId(form, "pw-current-error").textContent, "The current password is wrong.");
  assert.equal(byId(form, "pw-new").value, GOOD["pw-new"]);
});

const cls = (el, c) => el.className.split(/\s+/).includes(c);
const page = (mount) => { const root = new FakeElement("div"); mount(root); return root; };
const cards = (root) => { const out = []; const walk = (n) => { for (const c of n.children) { if (cls(c, "card")) out.push(c); walk(c); } }; walk(root); return out; };

await test("the sign-in page is one raised card with the brand at its head and the form inside it", () => {
  const root = page(mountLogin);
  const found = cards(root);
  assert.equal(found.length, 1, "one card, never a card inside a card");
  const card = found[0];
  assert.ok(cls(card, "raised") && cls(card, "auth-card"));
  assert.equal(card.find((el) => cls(el, "auth-brand")) !== null, true, "the brand sits in the card");
  assert.equal(card.children[0].className.includes("auth-brand"), true, "and comes first");
  assert.equal(card.find((el) => el.tagName === "H1").textContent, "Sign in");
  assert.ok(card.find((el) => el.tagName === "FORM"), "the form is in the card");
  assert.equal(card.getAttribute("aria-labelledby"), "login-title");
  assert.ok(card.find((el) => el.id === "login-title"));
  // what stays outside the card is the forgot-password line, a hint and nothing from any book
  assert.ok(root.find((el) => cls(el, "auth-foot")));
});

await test("a refused sign-in keeps its field-level message and marks the password invalid", async () => {
  globalThis.__authTest.login = async () => { throw new Error("That username or password is not right."); };
  const root = page(mountLogin);
  root.find((el) => el.id === "login-user").value = "admin";
  root.find((el) => el.id === "login-pass").value = "nope";
  await root.find((el) => el.tagName === "FORM").fire("submit");
  globalThis.__authTest.login = async () => ({ ok: true });
  const err = root.find((el) => el.id === "login-error");
  assert.equal(err.textContent, "That username or password is not right.");
  assert.equal(root.find((el) => el.id === "login-pass").getAttribute("aria-invalid"), "true");
  assert.equal(root.find((el) => el.id === "login-pass").getAttribute("aria-describedby"), "login-error");
});

await test("the change-password page is one raised card that keeps the current-password field and the rule once", () => {
  const root = page(mountPassword);
  const found = cards(root);
  assert.equal(found.length, 1);
  assert.ok(cls(found[0], "raised"));
  assert.equal(found[0].children[0].className.includes("auth-brand"), true);
  assert.ok(byId(found[0], "pw-current"), "the route checks the current password, so the field stays");
  const rule = found[0].find((el) => el.id === "pw-new-hint");
  assert.match(rule.textContent, /12 to 128 characters/);
  assert.equal(byId(found[0], "pw-current-hint").textContent, "The one you just signed in with.");
  // field-level errors are still under their own fields
  for (const id of ["pw-current", "pw-new", "pw-confirm"]) assert.ok(byId(found[0], `${id}-error`), `${id} has its own message line`);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
process.exit(0);  // the "Password saved" toast leaves a timer behind
