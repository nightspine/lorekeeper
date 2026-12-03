// Lit names inside the pages of the Book view (decorator for createBookView's `decorate`, see bookview.js).
//
// The rule is the Scroll reader's (readnames.js): people and creatures always, places, groups and things only with "Light
// places and groups", whole word, case-sensitive, longest first, and a form is lit in a block only when its source name's
// own `from` resolves at or before the block's end. Nothing is written into a page before it is visible; `clear` puts the
// book's own text nodes back exactly. Nodes are made with createElement and createTextNode in the page's document, index
// text only ever goes in through textContent/data. Spans carry an underline and nothing else, so they never change layout.
//
// ctx (from the view): { view, blockEnd(seq), prefs: {places}, openEntry(id) } plus two optional members:
//   nameAt(id, value)  where a visible name is revealed, as a fraction of the book (read.js `nameAt`); without it nothing is lit
//   openCard(ids, el)  the Reader's name card for a lit name (read.js `openCard`); without it the first entry opens
//   viewAt(seq)        the view gated at the end of block `seq`, that block counted (read.js); with `lastOnScreen(doc)` from the
//                      page view (the last block starting on the page on screen) the page on screen is lit from it

import { ALWAYS, WITH_TOGGLE, litForms, litSpans, matcher } from "./readnames.js";

const CSS_URL = new URL("../css/booknames.css", import.meta.url);
const SKIP = new Set(["a", "script", "style", "svg", "math", "head", "title", "textarea", "noscript", "template"]);
const TYPE = /^[a-z]{1,16}$/;

let cssText = null;       // the stylesheet, fetched once
let cssPending = null;
const marks = new WeakMap();   // document → Map(block element → { sig, swaps: [{ orig, parts }] })
const memos = new Map();   // slot ("base" | "screen") -> { key, re, owners }

function sheetFor(doc) {
  const put = () => {
    if (!cssText || doc.getElementById?.("lk-booknames")) return;
    const st = doc.createElement("style");
    st.id = "lk-booknames";
    st.textContent = cssText;
    (doc.head || doc.documentElement).appendChild(st);
  };
  if (cssText != null) return put();
  cssPending ||= fetch(CSS_URL).then((r) => (r.ok ? r.text() : "")).then((t) => { cssText = t; }).catch(() => { cssText = ""; });
  cssPending.then(put);
}

/** The forms to light for a view and these choices, reused while nothing about them changed (one memo per slot). */
function formsFor(ctx, view, slot = "base") {
  const types = new Set([...ALWAYS, ...(ctx.prefs?.places ? WITH_TOGGLE : [])]);
  const forms = litForms(view, types, ctx.nameAt);
  const key = forms.map(([f, o]) => `${f}\u0001${[...o].map(([id, t]) => `${id}:${t}`).join(",")}`).join("\u0002");
  let memo = memos.get(slot);
  if (!memo || key !== memo.key) memos.set(slot, (memo = { key, re: matcher(forms), owners: new Map(forms) }));
  return { ...memo, types: new Map(view.entities.map((e) => [e.id, e.type])) };
}

/** The text nodes that belong to this block alone (not to a block inside it, a link or a lit name already there). */
function ownTexts(block, rec) {
  const out = [];
  // Nodes this decorator put in stand for the text node they replaced, so the block reads as the book wrote it.
  const stands = new Map();
  for (const s of rec?.swaps || []) for (const p of s.parts) stands.set(p, s);
  const seen = new Set();
  const walk = (n) => {
    for (const c of Array.from(n.childNodes || [])) {
      const s = stands.get(c);
      if (s) { if (!seen.has(s)) { seen.add(s); out.push(s.orig); } continue; }
      if (c.nodeType === 3) { out.push(c); continue; }
      if (c.nodeType !== 1) continue;
      if (SKIP.has(String(c.localName || c.nodeName).toLowerCase()) || c.getAttribute("data-lk-seq") != null) continue;
      walk(c);
    }
  };
  walk(block);
  return out;
}

function restore(rec) {
  for (const { orig, parts } of rec.swaps) {
    const first = parts[0];
    if (first?.parentNode) first.parentNode.insertBefore(orig, first);
    for (const p of parts) p.parentNode?.removeChild(p);
  }
  rec.swaps = [];
  rec.sig = "";
}

export function clear(doc) {
  const m = marks.get(doc);
  if (!m) return;
  for (const [, rec] of m) restore(rec);
  m.clear();
}

export function apply(doc, section, ctx) {
  if (!doc || !ctx?.view || typeof ctx.nameAt !== "function" || typeof ctx.blockEnd !== "function") { if (doc) clear(doc); return; }
  const base = formsFor(ctx, ctx.view);
  // On the page on screen, names are worked out from a view gated at the end of the last block on it, that block counted
  // (the position's own view stops at the top block, so a name first used on this spread would stay dark until the page
  // turn). A block after that, and every block of a section not on screen, keeps the position's view.
  const last = typeof ctx.lastOnScreen === "function" ? ctx.lastOnScreen(doc) : null;
  const screenView = Number.isInteger(last) && typeof ctx.viewAt === "function" ? ctx.viewAt(last) : null;
  const screen = screenView ? formsFor(ctx, screenView, "screen") : null;
  let m = marks.get(doc);
  if (!m) marks.set(doc, (m = new Map()));
  sheetFor(doc);
  const open = (el) => {
    const ids = (el.getAttribute("data-ids") || "").split(" ").filter(Boolean);
    if (!ids.length) return;
    if (ctx.openCard) ctx.openCard(ids, el); else ctx.openEntry?.(ids[0]);
  };
  for (const block of Array.from(doc.querySelectorAll("[data-lk-seq]"))) {
    const seq = Number(block.getAttribute("data-lk-seq"));
    if (!Number.isInteger(seq)) continue;
    let rec = m.get(block);
    if (rec && rec.swaps.some((s) => !s.parts[0]?.parentNode)) { restore(rec); }   // the page rebuilt this block: start over
    const texts = ownTexts(block, rec);
    // The plain text of the block's own nodes, one character each (whitespace as a space, so offsets stay put).
    let at = 0;
    const where = texts.map((t) => { const s = at; at += t.data.length; return { t, s, e: at }; });
    const flat = texts.map((t) => t.data.replace(/\s/g, " ")).join("");
    const end = ctx.blockEnd(seq);
    const { re, owners, types } = screen && seq <= last ? screen : base;
    // A match must sit inside one text node; one across an inline element is left unlit (it can only under-light).
    const spans = (Number.isFinite(end) || end === Infinity) ? litSpans(flat, re, owners, end) : [];
    const per = new Map();
    for (const x of spans) {
      const w = where.find((n) => x.start >= n.s && x.end <= n.e);
      if (w) (per.get(w.t) || per.set(w.t, []).get(w.t)).push({ ...x, start: x.start - w.s, end: x.end - w.s });
    }
    const sig = [...per].map(([t, xs]) => `${where.findIndex((n) => n.t === t)}:${xs.map((x) => `${x.start}-${x.end}-${x.ids.join("+")}`).join(",")}`).join("|");
    if (rec && rec.sig === sig) continue;
    if (rec) restore(rec); else m.set(block, (rec = { sig: "", swaps: [] }));
    rec.sig = sig;
    for (const [t, xs] of per) {
      const text = t.data;
      const parts = [];
      let from = 0;
      for (const x of xs) {
        if (x.start > from) parts.push(doc.createTextNode(text.slice(from, x.start)));
        const type = types.get(x.ids[0]);
        const span = doc.createElement("span");
        span.setAttribute("class", `lk-name lk-t-${TYPE.test(type || "") ? type : "person"}`);
        span.setAttribute("role", "button");
        span.setAttribute("tabindex", "0");
        span.setAttribute("data-ids", x.ids.join(" "));
        span.textContent = text.slice(x.start, x.end);
        // A tap or key on a name opens its card and goes no further: the page must not turn under it.
        span.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); open(span); });
        span.addEventListener("keydown", (ev) => {
          if (ev.key !== "Enter" && ev.key !== " ") return;
          ev.preventDefault(); ev.stopPropagation(); open(span);
        });
        parts.push(span);
        from = x.end;
      }
      if (from < text.length) parts.push(doc.createTextNode(text.slice(from)));
      const host = t.parentNode;
      if (!host) continue;
      for (const p of parts) host.insertBefore(p, t);
      host.removeChild(t);
      rec.swaps.push({ orig: t, parts });
    }
  }
}

export const names = { apply, clear };
