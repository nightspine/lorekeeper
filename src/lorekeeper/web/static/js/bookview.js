// The Book view (a preview behind the Read tab's Aa menu): the person's own EPUB in foliate-js, paginated or scrolled,
// with the index's blocks tagged on its pages so the Reader's position is exact in both directions (rules in bookmap.js).
//
// - foliate-js (vendor/foliate, MIT, pinned) is imported only when this view opens.
// - Each section foliate loads is parsed with lorekeeper-client.js `blocksFromDocument`, the same block model as epub.py.
//   When its block count equals the server's for that spine item (`/book/spine`), block i gets `data-lk-seq = first + i`;
//   otherwise the section is unmapped, said once in the console, and positions there come from foliate's fraction.
// - Out: a relocation the reader made (a page turn, a swipe, a scroll) is reported as the seq being read (bookmap
//   seqOnScreen). A relocation this view asked for (`goTo`, opening) or a re-layout is never reported, so a move made
//   from outside never comes back as a second one.
// - The index's content (lit names, figures, chapter-end buttons) goes in only through `decorate` hooks, after tagging.

import { api } from "./api.js";
import { blocksFromDocument } from "./lorekeeper-client.js";
import { DOCUMENT_TYPES, activeType, cleanCss, cleanDocument } from "./booksafe.js";
import { afterRelayout, marginTurns } from "./booktype.js";
import { readerMoved, savedCfi, seqAtFraction, seqOnBlankPage, seqOnScreen, spineStarts, tagSeqs, tapTurn, targetFor } from "./bookmap.js";

const FOLIATE = new URL("../vendor/foliate/view.js", import.meta.url).href;
// The last book fetched, kept for the session so switching tabs or Scroll and Book is instant: its file and spine (one
// request each, shared by a prefetch and the open that follows), and one zip index made ahead by a prefetch, used once.
let files = { key: null, got: null, book: null };

function fetchBook(key) {
  if (files.key !== key || !files.got) {
    const got = Promise.all([api.bookFile(key), api.bookSpine(key)]).then(([file, spine]) => ({ file, spine }));
    files = { key, got, book: null };
    got.catch(() => { if (files.got === got) files = { key: null, got: null, book: null }; });
  }
  return files.got;
}
/** The book opened by foliate's makeBook with our guard on it, before any of its files is loaded. */
async function makeGuarded(makeBook, file) {
  const book = await makeBook(new File([file], "book.epub", { type: "application/epub+zip" }));
  guard(book);
  return book;
}
/** Fetch the book and the engine and read the zip's index now, while the Reader loads the index. */
export function prefetch(key) {
  const got = fetchBook(key);
  if (files.book) return;
  const made = Promise.all([got, import(FOLIATE)]).then(([{ file }, { makeBook }]) => makeGuarded(makeBook, file));
  files.book = made;
  made.catch(() => { if (files.book === made) files.book = null; });
}
/** A book made ahead for `key`, taken once (foliate's book belongs to the view that opens it), else a new one. */
async function bookFor(key, makeBook, file) {
  const made = files.key === key ? files.book : null;
  if (made) { files.book = null; try { return await made; } catch {} }
  return makeGuarded(makeBook, file);
}

/** The first character of an element's text as a point (node, offset); the element itself when it has none. */
function firstPoint(el) {
  const doc = el.ownerDocument;
  const walk = doc.createTreeWalker(el, 4 /* SHOW_TEXT */);
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    const i = t.data.search(/\S/);
    if (i >= 0) return [t, i];
  }
  return [el, 0];
}

// A second wall behind cleanDocument: each section says itself that it runs no script (a blob: document obeys its own
// Content-Security-Policy), so a way past the cleaning, such as markup the parser rebuilds differently, still runs nothing.
// It also loads nothing from outside the book (foliate turns the book's own files into blob: URLs): no remote picture,
// font or style sheet can tell anyone the book is being read. 'self' is for the app's own Manrope.
// The app's own picture files (/api/art/...) are the one thing a page may load from outside the book: the Reader's figures.
const ART = () => (globalThis.location?.origin && globalThis.location.origin !== "null" ? ` ${globalThis.location.origin}/api/art/` : "");
const policy = () => "default-src 'none'; script-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'; "
  + `img-src blob: data:${ART()}; media-src blob: data:; font-src blob: data: 'self'; style-src blob: data: 'self' 'unsafe-inline'`;

/** An EPUB document foliate is about to make a URL for, cleaned (booksafe.js) and given the policy, as text. */
export function safeDocument(text, type) {
  const parser = new DOMParser();
  let doc = parser.parseFromString(text, type);
  if (type !== "text/html" && (doc.querySelector("parsererror") || !doc.documentElement?.namespaceURI)) {
    // Not well-formed: as HTML, as foliate itself falls back, rather than a browser's error page of half a document.
    type = "text/html";
    doc = parser.parseFromString(text, type);
  }
  cleanDocument(doc);
  const root = doc.documentElement;
  if (root && type !== "image/svg+xml") {
    const ns = root.namespaceURI || "http://www.w3.org/1999/xhtml";
    let head = [...root.children].find((c) => c.localName === "head");
    if (!head) { head = doc.createElementNS(ns, "head"); root.insertBefore(head, root.firstChild); }
    const meta = doc.createElementNS(ns, "meta");
    meta.setAttribute("http-equiv", "Content-Security-Policy");
    meta.setAttribute("content", policy());
    head.insertBefore(meta, head.firstChild);
  }
  const out = type === "text/html" ? `<!DOCTYPE html>\n${root?.outerHTML ?? ""}` : new XMLSerializer().serializeToString(doc);
  return { text: out, type };
}

/** Hook the cleaning into everything foliate loads from the book, before it loads anything. */
function guard(book) {
  const t = book.transformTarget;
  if (!t) throw new Error("The book view could not check this book's files.");
  // A script file in the manifest is never loaded at all.
  t.addEventListener("load", ({ detail }) => { if (detail.isScript || /javascript|ecmascript/i.test(String(detail.type || ""))) detail.allow = false; });
  t.addEventListener("data", ({ detail }) => {
    const base = String(detail.type || "").toLowerCase().split(";")[0].trim();
    const text = (d) => (typeof d === "string" ? d : d && typeof d.text === "function" ? d.text() : "");
    if (DOCUMENT_TYPES.has(base)) {
      const doc = Promise.resolve(detail.data).then(text).then((x) => safeDocument(x, base));
      detail.data = doc.then((r) => r.text);
      detail.type = doc.then((r) => r.type);
    } else if (base === "text/css") detail.data = Promise.resolve(detail.data).then(text).then(cleanCss);
    else if (activeType(base)) detail.type = "text/plain";   // anything else a browser could run as a page: inert text
  });
}

/**
 * @param {object} o
 *   key            the index key (its book file and spine are fetched)
 *   host           the element the view goes in (before it opens, so it lays out at its real size)
 *   flow           "paginated" | "scrolled"
 *   onMove(seq)    the reader moved to the block `seq` (finished mode: the blocks before it are read)
 *   current()      the block the Reader is at now (a page with no text never moves past it)
 *   onKey(ev)      a key pressed while focus is inside the book's pages (the Reader's own keys)
 *   onUnmapped(i, reason)  a section whose blocks do not agree with the server (said once per section)
 *   decorate       [{ apply(doc, section, ctx), clear(doc) }]: what goes into each loaded section's page after tagging (lit
 *                  names, figures); `section` is { index, first, count }, `ctx` is `o.context()` plus `laterSeqs(doc)`
 *   context()      what the decorators need from the Reader now (the gated view, positions, openers)
 * @returns {Promise<object>} the view, opened at `seq` (or at the saved page `cfi` when it holds that block)
 */
export async function createBookView(o) {
  const { file, spine } = await fetchBook(o.key);
  const { makeBook } = await import(FOLIATE);
  const items = Array.isArray(spine?.items) ? spine.items : [];
  const total = Number.isInteger(spine?.blocks) ? spine.blocks : 0;
  const starts = spineStarts(items);
  const view = document.createElement("foliate-view");
  view.className = "book-foliate";
  const st = { ours: 0, flow: o.flow === "scrolled" ? "scrolled" : "paginated", mapped: new Map(), told: new Set(), seq: null, shown: null, destroyed: false, css: "", selected: false, relayoutUntil: 0, anchor: null, settleTimer: 0, docs: new Map() };

  // ---- tagging, before each section is laid out -------------------------------------------------------------------
  function tag(doc, index) {
    const blocks = blocksFromDocument(doc);
    const sec = view.book?.sections?.[index];
    const t = tagSeqs(blocks.length, items[index], sec?.id ?? null);
    st.mapped.set(index, t.mapped);
    if (t.mapped) blocks.forEach((b, i) => b.element.setAttribute("data-lk-seq", String(t.seqs[i])));
    else if (items[index]?.linear !== false && !st.told.has(index)) {
      st.told.add(index);
      console.warn(`Book view: section ${index} (${items[index]?.href ?? sec?.id ?? "?"}) is not mapped: ${t.reason}. Positions there come from the page's place in the section.`);
      o.onUnmapped?.(index, t.reason);
    }
  }
  // ---- decorators: index content in the pages (names, figures) ----------------------------------------------------------
  /** The blocks of `doc` that start on a later page than the one on screen (null when `doc` is not the page on screen). */
  function laterSeqs(doc) {
    const loc = view.lastLocation;
    const c = view.renderer?.getContents?.()[0];
    const range = loc?.range;
    if (!range || !c || c.doc !== doc || range.startContainer?.ownerDocument !== doc) return null;
    // The same extended range as seqNow: one ending on an element at offset 0 has that element wholly on the page.
    const eff = range.cloneRange();
    if (eff.endContainer.nodeType === 1 && eff.endOffset === 0 && eff.endContainer !== doc.body) eff.setEndAfter(eff.endContainer);
    const out = [];
    for (const el of doc.querySelectorAll("[data-lk-seq]")) {
      const [n, off] = firstPoint(el);
      let at;
      try { at = eff.comparePoint(n, off); } catch { at = 0; }
      if (at > 0) out.push(+el.dataset.lkSeq);
    }
    return out;
  }
  /** The last block that starts on the page on screen or before it (null when `doc` is not the page on screen, or `doc` is
   *  omitted and no page is shown): everything after it is on a later page. */
  function firstOnScreen(doc) {
    const loc = view.lastLocation;
    const c = view.renderer?.getContents?.()[0];
    const range = loc?.range;
    if (!range || !c || c.doc !== doc || range.startContainer?.ownerDocument !== doc) return null;
    const eff = range.cloneRange();
    if (eff.endContainer.nodeType === 1 && eff.endOffset === 0 && eff.endContainer !== doc.body) eff.setEndAfter(eff.endContainer);
    for (const el of doc.querySelectorAll("[data-lk-seq]")) {
      const [n, off] = firstPoint(el);
      let at;
      try { at = eff.comparePoint(n, off); } catch { at = 1; }
      if (at === 0 || el === range.startContainer || el.contains(range.startContainer)) return +el.dataset.lkSeq;
    }
    return null;
  }
  function lastOnScreen(doc = null) {
    const loc = view.lastLocation;
    const c = view.renderer?.getContents?.()[0];
    const range = loc?.range;
    const d = doc || c?.doc;
    if (!range || !c || !d || c.doc !== d || range.startContainer?.ownerDocument !== d) return null;
    const eff = range.cloneRange();
    if (eff.endContainer.nodeType === 1 && eff.endOffset === 0 && eff.endContainer !== d.body) eff.setEndAfter(eff.endContainer);
    let last = null;
    for (const el of d.querySelectorAll("[data-lk-seq]")) {
      const [n, off] = firstPoint(el);
      let at;
      try { at = eff.comparePoint(n, off); } catch { at = 0; }
      if (at <= 0) last = +el.dataset.lkSeq;
    }
    return last;
  }
  /** Where block `seq` of `doc` ends against the page on screen: "before", "on" or "after" it (null when `doc` is not the
   *  page on screen, the block is not in it, or the book runs right to left or vertically, where figures keep the old rule).
   *  Paginated: the page holding the left edge of the block's last line against the page on screen (foliate's columns run
   *  left to right, `renderer.size` px a page, with one page before the section's first, so x is on page floor(x/size) + 1;
   *  `renderer.page` is the one shown); scrolled: the last line's bottom against the view's box. Measured now, so a figure
   *  put in just before is counted. */
  function endOf(doc, seq) {
    const r = view.renderer;
    const c = r?.getContents?.()[0];
    if (!c || c.doc !== doc) return null;
    const el = doc.querySelector(`[data-lk-seq="${seq}"]`);
    if (!el) return null;
    const win = doc.defaultView;
    const cs = win?.getComputedStyle?.(doc.documentElement);
    if (!cs || /^vertical/.test(cs.writingMode || "") || cs.direction === "rtl") return null;
    const rs = el.getClientRects();
    const last = rs.length ? rs[rs.length - 1] : el.getBoundingClientRect();
    if (st.flow === "scrolled") {
      const fr = win.frameElement?.getBoundingClientRect();
      const vr = view.getBoundingClientRect();
      if (!fr) return null;
      const y = fr.top + last.bottom;
      return y <= vr.top + 1 ? "before" : y <= vr.bottom + 1 ? "on" : "after";
    }
    const size = r.size;
    if (!(size > 0)) return null;
    const at = Math.floor((last.left + 1) / size) + 1;
    const shown = r.page;
    return at < shown ? "before" : at === shown ? "on" : "after";
  }
  /** The screen frontier: the last block of `doc` whose end is on the page on screen or before it (null when `doc` is not
   *  the page on screen). Blocks end in reading order, so a binary search. */
  function screenFrontier(doc) {
    const els = [...doc.querySelectorAll("[data-lk-seq]")];
    if (!els.length || endOf(doc, +els[0].dataset.lkSeq) == null) return null;
    let lo = 0, hi = els.length;   // the first block ending after the page
    while (lo < hi) { const mid = (lo + hi) >> 1; if (endOf(doc, +els[mid].dataset.lkSeq) === "after") hi = mid; else lo = mid + 1; }
    return lo > 0 ? +els[lo - 1].dataset.lkSeq : null;
  }
  function decorate(doc, index) {
    const item = items[index];
    if (!o.decorate?.length || !item || !st.mapped.get(index)) return false;
    const section = { index, first: starts[index] ?? 0, count: item.count > 0 ? item.count : 0 };
    const ctx = { ...(o.context?.() ?? {}), laterSeqs, lastOnScreen, firstOnScreen, endOf, screenFrontier, session: o.key };
    let changed = false;
    for (const d of o.decorate) { try { if (d.apply(doc, section, ctx)) changed = true; } catch (e) { console.warn("Book view: a decorator failed", e); } }
    return changed;
  }
  /** Every loaded section again, after the view, the position or the Aa choices changed. */
  function refresh() {
    if (st.destroyed) return;
    for (const [index, doc] of [...st.docs]) {
      if (!doc.defaultView) { st.docs.delete(index); continue; }
      decorate(doc, index);
    }
    // On the page on screen content only goes after a block that ends on it (or on a later page), never before the page's
    // first block: foliate re-flows around the same place, and a relocation that keeps the block being read is ignored
    // (readerMoved), so nothing moves.
  }
  /** The page on screen only, at once (a page turn): its key moments are in before the browser paints the new page. */
  function decorateShown() {
    const c = view.renderer?.getContents?.()[0];
    if (c?.doc && st.docs.get(c.index) === c.doc) decorate(c.doc, c.index);
  }
  view.addEventListener("load", ({ detail: { doc, index } }) => {
    tag(doc, index);
    st.docs.set(index, doc);
    decorate(doc, index);
    doc.addEventListener("keydown", (ev) => o.onKey?.(ev));
    // A tap that only clears a selection (one was there when the finger went down) never turns the page.
    doc.addEventListener("pointerdown", () => { st.selected = Boolean(String(doc.getSelection?.() || "").trim()); }, true);
    doc.addEventListener("click", (ev) => onTap(ev, doc));
  });

  // ---- position out -----------------------------------------------------------------------------------------------
  function seqNow(detail) {
    const { index, range, fraction } = detail;
    const item = items[index];
    const first = starts[index] ?? 0;
    const count = item?.count > 0 ? item.count : 0;
    if (!count) return first;
    const doc = range?.startContainer?.ownerDocument;
    // No text on the page (a full-page picture, a blank page): it never moves the position forward (bookmap.js).
    if (!range || !/\S/.test(range.toString())) return seqOnBlankPage(fraction, first, count, o.current?.() ?? st.seq);
    if (!st.mapped.get(index) || !doc) return seqAtFraction(fraction, first, count);
    // The visible range ends at an element (a picture) with offset 0: that element is wholly on screen.
    const eff = range.cloneRange();
    if (eff.endContainer.nodeType === 1 && eff.endOffset === 0 && eff.endContainer !== doc.body) eff.setEndAfter(eff.endContainer);
    const blocks = [...doc.querySelectorAll("[data-lk-seq]")].map((el) => {
      const [n, off] = firstPoint(el);
      let at;
      try { at = eff.comparePoint(n, off); } catch { at = 1; }
      return { seq: +el.dataset.lkSeq, at, holds: el === range.startContainer || el.contains(range.startContainer) };
    });
    return seqOnScreen(blocks, st.flow, first + count);
  }
  function onRelocate({ detail }) {
    if (st.destroyed) return;
    // The block being read now, and whether it changed since the last relocation (this view's own navigations count
    // here, so a re-layout after one, keeping the page, is not taken for a move).
    const seq = seqNow(detail);
    // The new page's own key moments go in now, before it is painted (only what follows each one's passage moves).
    decorateShown();
    // A re-layout moves the pages around the same place: never a move by the reader. Once the reflows stop (fonts load,
    // the pane settles) `settle` puts the pages back on the layout anchor and reports the page's first block.
    if (detail.reason === "anchor" && st.anchor != null && performance.now() < st.relayoutUntil) { scheduleSettle(); return; }
    const changed = seq !== st.shown;
    st.shown = seq;
    if (!readerMoved(detail.reason, st.ours > 0, changed)) return;
    // Reported even when the block is the same (another page of one long paragraph): the Reader keeps that page.
    st.seq = seq;
    st.anchor = seq;   // a real move: the layout anchor follows it
    o.onMove?.(seq);
  }
  function scheduleSettle() {
    clearTimeout(st.settleTimer);
    st.settleTimer = setTimeout(() => { st.settleTimer = 0; settle(); }, 150);
  }
  /** Back on the page holding the layout anchor; that page's first block (never a later one) is the position. */
  async function settle() {
    if (st.destroyed || st.anchor == null) return;
    await goTo(st.anchor, { keep: true });
    if (st.destroyed) return;
    const r = afterRelayout(st.anchor, current());
    if (r.seq != null && r.seq !== st.seq) { st.seq = r.seq; o.onMove?.(r.seq); }
    else refresh();   // the page may now hold other blocks (a new size or width): what is lit follows it
  }

  // ---- page turns -------------------------------------------------------------------------------------------------
  function onTap(ev, doc) {
    if (st.flow !== "paginated" || ev.defaultPrevented || ev.button !== 0) return;
    if (ev.target.closest?.("a[href], button, input, select, textarea, audio, video, .lk-fig")) return;   // a picture, its caption or note never turns the page
    if (st.selected || String(doc.getSelection?.() || "").trim()) { st.selected = false; return; }   // a selection never turns the page
    const frame = doc.defaultView?.frameElement?.getBoundingClientRect();
    const box = view.getBoundingClientRect();
    if (!frame) return;
    const d = tapTurn(frame.left + ev.clientX - box.left, box.width);   // goLeft and goRight follow the book's direction
    if (d < 0) view.goLeft(); else if (d > 0) view.goRight();
  }

  // The empty margins beside a centred column are the view's own, not the page's: a tap there turns the page too.
  view.addEventListener("click", (ev) => {
    if (ev.defaultPrevented || ev.button !== 0 || ev.target !== view) return;
    const selected = view.renderer?.getContents?.().some((c) => String(c.doc?.getSelection?.() || "").trim());
    if (!marginTurns(st.flow, selected)) return;
    const box = view.getBoundingClientRect();
    const d = tapTurn(ev.clientX - box.left, box.width);
    if (d < 0) view.goLeft(); else if (d > 0) view.goRight();
  });

  // ---- position in ------------------------------------------------------------------------------------------------
  async function own(fn) {
    st.ours++;
    try { return await fn(); } finally { st.ours--; }
  }
  /** Show the page that starts with block `seq` or holds it (past the last block: the end of the book). */
  async function goTo(seq, { keep = false } = {}) {
    const t = targetFor(seq, items, total);
    if (!keep) { st.seq = seq; st.anchor = seq; }
    if (!t || !view.renderer) return;
    const anchor = (doc) => (t.seq != null && st.mapped.get(t.index) && doc.querySelector(`[data-lk-seq="${t.seq}"]`)) || t.fraction;
    await own(() => view.renderer.goTo({ index: t.index, anchor }));
    st.shown = current();   // the page now shown is the baseline: a focus or selection that keeps it is no move
  }
  /** The seq of the page on screen now, by the same rule as a page turn (null before anything is shown). */
  function current() {
    const loc = view.lastLocation;
    const c = view.renderer?.getContents?.()[0];
    if (!loc?.range || !c) return null;
    return seqNow({ index: c.index, range: loc.range, fraction: 0 });
  }

  // ---- open -------------------------------------------------------------------------------------------------------
  // In the page before foliate lays anything out: a detached view measures nothing.
  o.host.replaceChildren(view);
  try {
    await view.open(await bookFor(o.key, makeBook, file));
  } catch (e) { view.remove(); throw e; }
  // A link out of the book opens only as a web or mail address, in a new tab with no way back to this page.
  view.addEventListener("external-link", (ev) => {
    ev.preventDefault();
    const href = String(ev.detail?.href_ ?? ev.detail?.a?.getAttribute?.("href") ?? "");
    if (/^(https?:|mailto:)/i.test(href.trim())) window.open(href.trim(), "_blank", "noopener,noreferrer");
  });
  const r = view.renderer;
  r.setAttribute("flow", st.flow);
  r.removeAttribute("animated");
  r.addEventListener("relocate", onRelocate);

  return {
    el: view,
    total,
    items,
    /** Open at block `seq`, on the saved page when `saved` ({seq, cfi}) names that block and the page still holds it. */
    async open(seq, saved = null) {
      const cfi = savedCfi(saved, seq);
      if (cfi) {
        await own(() => view.goTo(cfi));
        if (current() === seq) { st.seq = seq; return; }
      }
      await goTo(seq);
    },
    goTo,
    /** The next and the previous page in reading order, and the page to the left or right on screen. */
    next: () => view.next(),
    prev: () => view.prev(),
    left: () => view.goLeft(),
    right: () => view.goRight(),
    /** The saved place of the page on screen (an EPUB CFI), or null. */
    cfi: () => (typeof view.lastLocation?.cfi === "string" ? view.lastLocation.cfi : null),
    /** Paginated or scrolled; the page keeps its place (foliate re-lays out around its anchor). */
    setFlow(flow) {
      st.flow = flow === "scrolled" ? "scrolled" : "paginated";
      if (r.getAttribute("flow") !== st.flow) {
        // Pages to scrolling or back re-lays everything out and loses the place: the block being read is opened again.
        st.ours++;   // nothing the re-layout reports is the reader moving
        st.relayoutUntil = performance.now() + 2500;
        r.setAttribute("flow", st.flow);
        (async () => {
          try {
            await new Promise((res) => setTimeout(res, 80));
            await settle();
          } finally { st.ours--; }
        })();
      }
    },
    /** The layout: margins and the column's width, in px (`gap` a percentage), and the CSS that wins over the book's. */
    setLayout({ margin, gap, maxInline, columns, css }) {
      // Armed before anything is written: a size change reflows inside the attribute write itself, and the fonts loading
      // afterwards relocates again.
      if (st.shown != null) st.relayoutUntil = performance.now() + 2500;
      const set = (k, v) => { if (r.getAttribute(k) !== String(v)) r.setAttribute(k, String(v)); };
      set("margin", `${margin}px`);
      set("gap", `${gap}%`);
      set("max-inline-size", `${maxInline}px`);
      set("max-column-count", columns);
      if (css !== st.css) { st.css = css; r.setStyles(css); }
      scheduleSettle();
    },
    /** The pages were resized from outside (the companion pane): back on the layout anchor's page. */
    relayout() { st.relayoutUntil = performance.now() + 2500; scheduleSettle(); },
    /** Put the decorators' content in every loaded section again (the view or the position changed). */
    refresh,
    /** The last block that starts on the page on screen or before it, null when nothing is shown yet. */
    lastOnScreen: () => lastOnScreen(),
    /** Whether section `index` was tagged (a section not loaded yet is undefined). */
    mapped: (index) => st.mapped.get(index),
    destroy() {
      st.destroyed = true;
      clearTimeout(st.settleTimer);
      for (const doc of st.docs.values()) for (const d of o.decorate || []) { try { d.clear(doc); } catch {} }
      try { view.close(); } catch {}
      view.remove();
    },
  };
}

// The pages' CSS (typeface, size, spacing, colours) is built by booktype.js, which has no dependencies.
export { bookCss } from "./booktype.js";
