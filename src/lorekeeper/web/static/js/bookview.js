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
// - Nothing of the index is put in the pages in this phase: the book text only, through foliate's own rendering.

import { api } from "./api.js";
import { blocksFromDocument } from "./lorekeeper-client.js";
import { DOCUMENT_TYPES, activeType, cleanCss, cleanDocument } from "./booksafe.js";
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
const POLICY = "default-src 'none'; script-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'; "
  + "img-src blob: data:; media-src blob: data:; font-src blob: data: 'self'; style-src blob: data: 'self' 'unsafe-inline'";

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
    meta.setAttribute("content", POLICY);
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
  const st = { ours: 0, flow: o.flow === "scrolled" ? "scrolled" : "paginated", mapped: new Map(), told: new Set(), seq: null, shown: null, destroyed: false, css: "" };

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
  view.addEventListener("load", ({ detail: { doc, index } }) => {
    tag(doc, index);
    doc.addEventListener("keydown", (ev) => o.onKey?.(ev));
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
    const changed = seq !== st.shown;
    st.shown = seq;
    if (!readerMoved(detail.reason, st.ours > 0, changed)) return;
    // Reported even when the block is the same (another page of one long paragraph): the Reader keeps that page.
    st.seq = seq;
    o.onMove?.(seq);
  }

  // ---- page turns -------------------------------------------------------------------------------------------------
  function onTap(ev, doc) {
    if (st.flow !== "paginated" || ev.defaultPrevented || ev.button !== 0) return;
    if (ev.target.closest?.("a[href], button, input, select, textarea, audio, video")) return;
    if (String(doc.getSelection?.() || "").trim()) return;   // a tap that ends a selection never turns the page
    const frame = doc.defaultView?.frameElement?.getBoundingClientRect();
    const box = view.getBoundingClientRect();
    if (!frame) return;
    const d = tapTurn(frame.left + ev.clientX - box.left, box.width);   // goLeft and goRight follow the book's direction
    if (d < 0) view.goLeft(); else if (d > 0) view.goRight();
  }

  // ---- position in ------------------------------------------------------------------------------------------------
  async function own(fn) {
    st.ours++;
    try { return await fn(); } finally { st.ours--; }
  }
  /** Show the page that starts with block `seq` or holds it (past the last block: the end of the book). */
  async function goTo(seq) {
    const t = targetFor(seq, items, total);
    st.seq = seq;
    if (!t || !view.renderer) return;
    const anchor = (doc) => (t.seq != null && st.mapped.get(t.index) && doc.querySelector(`[data-lk-seq="${t.seq}"]`)) || t.fraction;
    await own(() => view.renderer.goTo({ index: t.index, anchor }));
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
      if (r.getAttribute("flow") !== st.flow) r.setAttribute("flow", st.flow);
    },
    /** The layout: margins and the column's width, in px (`gap` a percentage), and the CSS that wins over the book's. */
    setLayout({ margin, gap, maxInline, columns, css }) {
      const set = (k, v) => { if (r.getAttribute(k) !== String(v)) r.setAttribute(k, String(v)); };
      set("margin", `${margin}px`);
      set("gap", `${gap}%`);
      set("max-inline-size", `${maxInline}px`);
      set("max-column-count", columns);
      if (css !== st.css) { st.css = css; r.setStyles(css); }
    },
    /** Whether section `index` was tagged (a section not loaded yet is undefined). */
    mapped: (index) => st.mapped.get(index),
    destroy() {
      st.destroyed = true;
      try { view.close(); } catch {}
      view.remove();
    },
  };
}

/**
 * The CSS that makes the Reader's text settings and theme win over the book's own on size, line height, typeface and
 * colours, while the book keeps everything else (its italics, centring, indents, small caps).
 */
export function bookCss({ size, lh, font, colors }) {
  const { bg, text, link, line } = colors;
  // The pages are their own document: Manrope (the app's self-hosted face) is declared again for them, from this server.
  const face = (file, range) => `@font-face { font-family: 'Manrope'; font-style: normal; font-weight: 400 800; font-display: swap;
  src: url(${location.origin}/static/fonts/${file}) format('woff2'); unicode-range: ${range}; }`;
  return `
${face("manrope-latin-ext.woff2", "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1E00-1E9F, U+1EF2-1EFF, U+20A0-20AB, U+20AD-20C4, U+2C60-2C7F, U+A720-A7FF")}
${face("manrope-latin.woff2", "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD")}
html { color-scheme: ${colors.scheme}; font-size: ${size}px !important; background: ${bg} !important; color: ${text} !important;
  -webkit-text-size-adjust: none; text-size-adjust: none; }
body { font-family: ${font} !important; font-size: 1rem !important; line-height: ${lh} !important; color: ${text} !important;
  background: transparent !important; overflow-wrap: break-word; }
body * { color: inherit !important; background-color: transparent !important; border-color: ${line} !important; }
p, li, dd, dt, blockquote, div { line-height: ${lh} !important; }
p, li, dd, dt { font-size: 1rem !important; }
h1, h2, h3, h4, h5, h6 { line-height: 1.3 !important; }
a, a * { color: ${link} !important; }
p { hyphens: auto; -webkit-hyphens: auto; }
img, svg { background: transparent !important; }
/* A forced break at the very start of a section would leave the first column empty (WebKit honours it there). */
body > :first-child, body > :first-child > :first-child, body > :first-child > :first-child > :first-child {
  break-before: auto !important; -webkit-column-break-before: auto !important; page-break-before: auto !important; }
`;
}
