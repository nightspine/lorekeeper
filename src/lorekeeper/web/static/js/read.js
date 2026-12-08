// The reading view: the book's own text inside the Reader, one chapter at a time with the next one loaded at the end
// and the previous one when scrolling up. The reading position follows the scroll, and names the reader has already met
// are lit and open a small card.
//
// The spoiler rule (SPEC §7.4) holds here as everywhere in the Reader:
// - The position is taken in finished mode from the block at the top of the reading viewport: the blocks above it are
//   read, the top block itself is not. It is handed to the Reader through `ctx.moveTo`, so every tab, count, picture and
//   Ask follow it, and a move past Book Orbit's line asks first as every deliberate move does.
// - Only names of the gated view at that position are lit, and a name is lit in a block only if that name's own `from`
//   anchor is at or before the block (through the Reader's anchor map, where an unresolved anchor takes the next resolved
//   one's place, so it can only light later, never earlier). The card shows the entry as gated at the position.
// - The book text is the person's own EPUB served back to them, and it is rendered through text nodes only.

import { api } from "./api.js";
import { setAppbarTitle } from "./app.js";
import { clear, describe, h, icon, scrollPageBy, sheet, tidyTitle, typeTag } from "./dom.js";
import { ALWAYS, WITH_TOGGLE, litForms, litSpans, matcher } from "./readnames.js";
import { artImg, SIZES as ART_SIZES } from "./art.js";
import { END, figureAspect, figureMode, figureSpot, inlineMoments, noteReveals, plateAfter, positionAt } from "./keymoments.js";
import { variantUrl } from "./artsrc.js";
import { escapeGoesBack } from "./wayback.js";
import { arrowTurns, mergePrefs, BOOK_FONTS, BOOK_THEMES, MARGINS, bookPrefs, columnCount, flowOf, fontStack, marginPx, resolveTheme, themeChoices } from "./booktype.js";

const PREFS_KEY = "lk-read-prefs";
const AT_KEY = "lk-read-at";
const WPM = 250;
const THROTTLE = 250;
const SIZES = [15, 16, 17, 18, 19, 20, 21, 22];
const LINES = { tight: ["Compact", 1.45], normal: ["Normal", 1.65], loose: ["Loose", 1.85] };
const WIDTHS = { narrow: ["Narrow", "32em"], medium: ["Medium", "38em"], wide: ["Wide", "46em"] };
const FIGURES = { all: ["Pictures and moments to draw"], pictures: ["Pictures only"], none: ["None"] };
// The Book view (bookview.js, a preview): the EPUB itself in pages through foliate-js. Scroll stays the default.
const READERS = { scroll: ["Scroll"], book: ["Book (preview)"] };
const FLOWS = { paginated: ["Pages"], scrolled: ["Scrolled"] };
const BOOK_KEYS = new Set(["bfont", "btheme", "margin", "justify", "hyphens"]);
const asChoices = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, [v]]));
function readPrefs() {
  try { const v = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch { return {}; }
}
// Merged into what is stored, so keys other parts of the Reader keep there (the companion pane's) survive.
function savePrefs(p) { try { localStorage.setItem(PREFS_KEY, JSON.stringify(mergePrefs(readPrefs(), p))); } catch {} }
function readAt() {
  try { const v = JSON.parse(localStorage.getItem(AT_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch { return {}; }
}

/**
 * The reading view. `ctx` is what the Reader hands over:
 *   key(), map(), view(), p()          the index key, its PositionMap, the gated view and the position (0..1)
 *   moveTo(p)                          a deliberate move (asks before discarding typed text, and past Book Orbit's line)
 *   settle(p)                          put the position at p quietly (only within the address's rounding, on opening,
 *                                      and never past `line()`)
 *   line()                             the spoiler line a move may not pass without asking (Book Orbit's), or null
 *   doc(), priorDocs(), series()       the index being read, the finished earlier books' indexes, whether it is a series
 *   entity(id)                         the entry as the view shows it now, or null
 *   portrait(id)                       the URL of its latest visible picture, or null
 *   plates()                           the visible chapter plates of the book being read ([{rec, ...}] from visiblePictures)
 *   plateSpot(p)                       where plate `p` goes: { chapter, at: "end" } at its chapter's end, or
 *                                      { chapter, at: "after", seq, title, name } after its anchor block; null unknown
 *   platesNode(pics, title)            the Reader's plate block (opens the lightbox)
 *   openEntry(id, from)                the entry pane or drawer
 *   canAsk(), ask(text)                Ask, when a model is available
 *   jump()                             the Reader's Jump sheet (chapters and a percent field)
 *   percent(p)                         the ruler's percentage text for p ("3.9", "34"), used by the progress line
 *   chapterName({ n, title })          what a chapter of the read route's contents may be called at the position: its
 *                                      title once reached, else only its number (chaptershown.js)
 *   wayBack(), goBack()                the way back to the tab Read was opened from ({full, short, label, shortLabel},
 *                                      wayback.js), and going there
 *   entryOpen()                        whether the entry pane or drawer is open (Escape closes it rather than going back)
 */
export function createReading(ctx) {
  // For tests only: with window.__lkTest set before the page loads, the time each piece of work takes is kept.
  const times = window.__lkTest ? (window.__lkTest.readTimes = []) : null;
  const timed = (name, fn) => (times ? (...a) => { const t = performance.now(); try { return fn(...a); } finally { times.push([name, performance.now() - t, t]); } } : fn);
  const prefs = { size: null, line: "normal", font: "serif", width: "medium", places: false, figures: "all", reader: "scroll", flow: "paginated", ...readPrefs() };
  Object.assign(prefs, bookPrefs(prefs));
  const root = h("div.read-view", { dataset: { font: prefs.font } });
  const flow = h("div.read-flow", { role: "document", "aria-label": "Book text" });
  const status = h("div.read-status");
  // The Book view's place: foliate's element goes in it while Book is chosen (made on activating, gone on leaving).
  const bookHost = h("div.book-host", { hidden: true, role: "document", "aria-label": "Book pages" });
  const barTrack = h("span.read-track", { "aria-hidden": "true" }, h("span.read-fill"));
  const barPct = h("span.read-pct");
  const barLeft = h("span.read-left");
  const aaBtn = h("button.btn.quiet.read-aa", { type: "button", "aria-haspopup": "dialog", "aria-label": "Text settings", title: "Text settings" }, h("span.read-aa-glyph", { "aria-hidden": "true" }, "Aa"));
  const jumpBtn = h("button.btn.quiet.read-jump", { type: "button", "aria-haspopup": "dialog", title: "Jump to a chapter" }, "Jump");
  // The way back to the tab Read was opened from, named by that tab ("Overview", "Cast & World"; the short name on a
  // phone). First in the bar; a skip link at the top of the view reaches it without walking through every name.
  const backFull = h("span.read-back-full"), backShort = h("span.read-back-short");
  const backBtn = h("button.btn.quiet.read-back", { type: "button", tabindex: "0", on: { click: () => ctx.goBack?.() } },
    icon("chevron-left"), h("span.sr-only", "Back to "), backFull, backShort);
  // A button with an explicit tabindex: Safari leaves links and plain buttons out of the Tab order by default.
  const skip = h("button.read-skip", { type: "button", tabindex: "0", on: { click: () => backBtn.focus({ preventScroll: true }) } }, "Skip the text to the reading controls");
  // The reveal steps the ruler used to carry here: one paragraph's worth of reveal back or on, through the same move as
  // everywhere (so Book Orbit's line and a form with typed text still ask). Wide screens only; a phone has the scroll.
  const stepBtn = (dir, label, name) => h("button.icon-btn.read-step", { type: "button", "aria-label": label, title: label, on: { click: () => ctx.step?.(dir) } }, icon(name));
  const steps = h("span.read-steps", stepBtn(-1, "Previous reveal", "skip-back"), stepBtn(1, "Next reveal", "skip-fwd"));
  const bar = h("div.read-bar", barTrack, h("div.read-bar-row", backBtn, h("p.read-progress", { "aria-live": "off" }, barPct, barLeft), steps, jumpBtn, aaBtn));
  root.append(skip, status, flow, bookHost, bar);
  function paintBack() {
    const w = ctx.wayBack?.();
    backBtn.hidden = !w;
    if (!w) return;
    if (backFull.textContent !== w.full) backFull.textContent = w.full;
    if (backShort.textContent !== w.short) backShort.textContent = w.short;
    backBtn.title = w.label;
  }

  const st = {
    active: false, chapters: [], loading: new Set(), topSeq: null, myP: null, moving: null, wantP: null,
    lightKey: null, forms: [], re: null, owners: new Map(), card: null, lastView: null, plateKey: new Map(), gen: 0,
    timer: 0, last: 0, topY: null, pending: null, failed: null, total: 0, appbar: null,
    // The Book view: the open foliate view (bookview.js), which mode is active, and a counter so a slow open that was
    // left (another tab, Scroll chosen again) never mounts.
    book: null, mode: null, bookGen: 0,
    // Pictures in the text: the figure of each event shown ({ el, sig }), the block each was put after (kept for the
    // session, so a figure never moves once placed), the boxes after blocks, and whether the last move was the reader
    // scrolling on (a figure revealed then goes below the screen, never above the line being read).
    figs: new Map(), spots: new Map(), figBoxes: new Map(), reading: false, figList: [], revealed: new Map(),
    // The Book view: whether each figure arrived while the reader was turning pages forward (decided when first planned),
    // and the block on top at the last plan.
    arrive: new Map(), readFrom: null,
  };

  // ---- preferences -------------------------------------------------------------------------------
  const phone = () => matchMedia("(max-width: 640px)").matches;
  function applyPrefs() {
    const size = SIZES.includes(prefs.size) ? prefs.size : phone() ? 17 : 18;
    root.style.setProperty("--read-size", `${size}px`);
    root.style.setProperty("--read-lh", String((LINES[prefs.line] || LINES.normal)[1]));
    root.style.setProperty("--read-width", (WIDTHS[prefs.width] || WIDTHS.medium)[1]);
    root.dataset.font = prefs.font === "sans" ? "sans" : "serif";
    layoutBook();
  }
  applyPrefs();
  function setPref(k, v) {
    if (k === "reader" || k === "flow") {
      const was = isBook();
      prefs[k] = v; savePrefs(prefs);
      if (k === "reader" && st.active && was !== isBook()) { leave({ keepMenu: true }); activate(); }
      else if (k === "flow" && st.book) layoutBook();
      return;
    }
    if (BOOK_KEYS.has(k) || (isBook() && st.active)) { prefs[k] = v; savePrefs(prefs); applyPrefs(); if (k === "figures" || k === "places") refreshBook(); return; }
    keepPlace(() => { prefs[k] = v; savePrefs(prefs); applyPrefs(); });
    if (k === "places") { st.lightKey = null; relight(); }
    if (k === "figures") { for (const c of st.chapters) paintPlates(c); paintFigures(); }
  }

  // ---- geometry ----------------------------------------------------------------------------------
  /** The line under everything pinned at the top (the app bar, the ruler, the phone's tabs): the reading viewport starts here. */
  function topLine() {
    // Where each pinned bar sits once it is stuck (its `top` plus its height), so the line is the same before the page
    // has scrolled far enough for them to stick: a jump made from the top of the page lands where reading will see it.
    let y = 0;
    const reader = root.closest(".reader");
    for (const n of [document.getElementById("appbar"), reader?.querySelector(".ruler"), reader?.querySelector(".rd-list > .view-tabs")]) {
      if (!n || !n.getClientRects().length) continue;
      const cs = getComputedStyle(n);
      if (cs.position !== "sticky" && cs.position !== "fixed") continue;
      const top = parseFloat(cs.top);
      if (Number.isFinite(top)) y = Math.max(y, top + n.offsetHeight);
    }
    return y;
  }
  const bottomLine = () => Math.min(window.innerHeight, bar.getBoundingClientRect().top || window.innerHeight);
  const blockEls = () => st.chapters.flatMap((c) => c.blocks.map((b) => b.el));
  /** The first block whose bottom lies below the top line: the block being read. null when every block is above it. */
  function topBlock(line = topLine()) {
    const els = blockEls();
    let lo = 0, hi = els.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (els[mid].getBoundingClientRect().bottom > line + 0.5) hi = mid; else lo = mid + 1; }
    return lo < els.length ? els[lo] : null;
  }
  /** Keep the block being read where it is on screen while `fn` changes what is above it (Safari has no scroll anchoring). */
  function keepPlace(fn) {
    const ref = st.active ? topBlock() : null;
    const before = ref?.getBoundingClientRect().top;
    fn();
    if (ref && ref.isConnected) {
      const d = ref.getBoundingClientRect().top - before;
      if (Math.abs(d) > 0.5) scrollPageBy(d);   // also under an open sheet (the Aa menu on a phone pins the page)
    }
  }

  // ---- chapters ----------------------------------------------------------------------------------
  const map = () => ctx.map();
  const totalBlocks = () => map()?.cum?.length || 0;
  function chapterOfSeq(seq) { return st.chapters.find((c) => c.firstSeq <= seq && seq <= c.lastSeq) || null; }

  async function fetchChapter(q) {
    const gen = st.gen;
    const r = await api.readChapter(ctx.key(), { ...q, at: ctx.at?.() ?? null });
    if (gen !== st.gen) return null;
    return r;
  }
  const SLICE = 30;
  const MAX_CHAPTERS = 4;
  /** `drip`: a chapter put below the reader is added a slice of paragraphs per frame (it loads two screens ahead, so
   *  the slices are in before they are seen), so no single frame lays out a whole chapter. */
  function build(r, { drip = false } = {}) {
    const c = { n: r.chapter.n, title: r.chapter.title, firstSeq: r.chapter.firstSeq, lastSeq: r.chapter.lastSeq, prev: r.prev, next: r.next, blocks: [] };
    const title = dividerName(c);
    c.plates = h("div.read-plates");
    const blocks = (Array.isArray(r.blocks) ? r.blocks : []).filter((b) => Number.isInteger(b?.seq) && typeof b.text === "string");
    c.blocks = blocks.map((b) => {
      const el = h(b.heading ? "h3.read-h" : "p.read-p", { dataset: { seq: String(b.seq) } }, b.text);
      return { seq: b.seq, text: b.text, el, sig: "" };
    });
    c.rest = drip ? c.blocks.splice(SLICE) : [];
    c.divider = h("span", title);
    c.el = h("section.read-ch", { "aria-label": title, dataset: { n: String(c.n) } },
      h("div.read-divider", c.divider), c.blocks.map((b) => b.el), c.plates);
    return c;
  }
  /** A chapter's divider: its title once the position reaches it, else its number only (the next chapter is loaded
   *  before it is entered). The book's own heading paragraph inside the text is the book itself and stays as written. */
  function dividerName(c) {
    return (ctx.chapterName ? ctx.chapterName(c) : tidyTitle(c.title)) || `Section ${c.n}`;
  }
  function paintDividers() {
    for (const c of st.chapters) {
      const name = dividerName(c);
      if (c.divider.textContent === name) continue;
      c.divider.textContent = name;
      c.el.setAttribute("aria-label", name);
    }
  }
  const place = timed("place", placeNow);
  function placeNow(c) {
    const i = st.chapters.findIndex((x) => x.n > c.n);
    if (i < 0) { st.chapters.push(c); flow.append(c.el); } else { st.chapters.splice(i, 0, c); flow.insertBefore(c.el, st.chapters[i + 1].el); }
    paintEnd();
    timed("light", lightChapter)(c);
    timed("plates", paintPlates)(c, { fresh: true });
    paintFigures();
    if (c.rest.length) requestAnimationFrame(() => drip(c));
  }
  function drip(c, all = false) {
    if (!c.rest.length || !c.el.isConnected) return;
    const next = c.rest.splice(0, all ? c.rest.length : SLICE);
    c.plates.before(...next.map((b) => b.el));
    c.blocks.push(...next);
    lightBlocks(next);
    if (!c.rest.length) paintPlates(c);   // a plate placed after a block that was still to come
    paintFigures();                        // a figure after a block that was still to come
    if (c.rest.length) requestAnimationFrame(() => drip(c));
  }
  function paintEnd() {
    flow.querySelector(".read-end")?.remove();
    const last = st.chapters.at(-1);
    if (last && !last.next) flow.append(h("div.read-end", h("p", "The end of the book."),
      h("div.read-end-links",
        ctx.openTab ? h("button.btn.small", { type: "button", on: { click: () => ctx.openTab("overview") } }, "Back to the recap") : null,
        ctx.openTab ? h("button.btn.small.quiet", { type: "button", on: { click: () => ctx.openTab("chapters") } }, "All the chapters") : null)));
  }
  /** Open at the block holding `seq` (a fresh start: every loaded chapter goes). */
  async function openAt(seq) {
    st.gen++;
    st.chapters = []; st.plateKey = new Map(); st.loading.clear(); st.pending = null; st.reading = false;
    st.figs = new Map(); st.spots = new Map(); st.figBoxes = new Map(); st.figList = []; st.revealed = new Map();
    clear(flow);
    clear(status, h("p.read-loading", "Opening the book…"));
    const total = totalBlocks();
    const at = Math.max(0, Math.min(seq, total - 1));
    let r;
    try { r = await fetchChapter({ seq: at }); } catch (e) { if (st.active) showError(e, () => openAt(seq)); return; }
    if (!r || !st.active) return;
    clear(status);
    place(build(r));
    scrollToSeq(seq);
    st.topSeq = seq;
    maybeLoadMore();
    paintBar();
  }
  function showError(e, retry) {
    const missing = e?.code === "no-book-file" || e?.status === 404;
    clear(status, h("div.notice.warn", icon("alert"), h("div",
      h("b", missing ? "The book file isn't here. " : "Couldn't open the book text. "),
      missing ? "Reading in Lorekeeper needs the EPUB this index was built from in the library." : e?.message || "",
      missing ? null : h("button.linkish", { type: "button", on: { click: retry } }, " Try again"))));
  }
  /** Put block `seq` at the top of the reading viewport (past the last block: the end of the book). */
  function scrollToSeq(seq) {
    const c = chapterOfSeq(seq);
    if (c?.rest.length) drip(c, true);
    const b = c?.blocks.find((x) => x.seq >= seq);
    const target = b?.el || (seq >= totalBlocks() ? flow.querySelector(".read-end") : null) || flow;
    const line = topLine() + (b ? 2 : 0);
    window.scrollTo(0, Math.max(0, target.getBoundingClientRect().top + window.scrollY - line));
    // Too near the end of what is loaded to reach the top: the page is too short until the next chapter comes. Until
    // then the scroll says nothing about the position, and the jump is made again once there is room.
    const short = Math.abs(target.getBoundingClientRect().top - line) > 2 && st.chapters.at(-1)?.next;
    st.pending = short ? seq : null;
  }
  async function loadNeighbour(dir) {
    const edge = dir > 0 ? st.chapters.at(-1) : st.chapters[0];
    const want = dir > 0 ? edge?.next : edge?.prev;
    if (!want || st.loading.has(want.n) || st.chapters.some((c) => c.n === want.n)) return;
    if (!roomFor(dir)) return;
    st.loading.add(want.n);
    let r;
    try { r = await fetchChapter({ chapter: want.n }); } catch { st.loading.delete(want.n); if (dir > 0) st.pending = null; return; }
    st.loading.delete(want.n);
    if (!r || !st.active || st.chapters.some((c) => c.n === r.chapter.n)) return;
    const c = timed("build", build)(r, { drip: dir > 0 });
    if (dir < 0) keepPlace(() => place(c)); else place(c);
    trim(dir);
    if (dir > 0 && st.pending != null) scrollToSeq(st.pending);
  }
  /** At most MAX_CHAPTERS stay in the page: the one farthest from the reader goes (kept in place when it is above). While
   *  that one is the chapter being read, nothing more is loaded on that side until the reader moves on, so a run of
   *  short chapters never keeps loading. The one exception: the text in the page ends on screen (forward) or starts
   *  below the top line (back), so the reader could not scroll on without the next chapter; that is a screenful of text
   *  at most. */
  function roomFor(dir) {
    if (st.chapters.length < MAX_CHAPTERS) return true;
    const drop = dir > 0 ? st.chapters[0] : st.chapters.at(-1);
    if (drop !== chapterOfSeq(st.topSeq ?? -1)) return true;
    const r = flow.getBoundingClientRect();
    return dir > 0 ? r.bottom <= window.innerHeight : r.top >= topLine();
  }
  function trim(dir) {
    while (st.chapters.length > MAX_CHAPTERS) {
      const drop = dir > 0 ? st.chapters[0] : st.chapters.at(-1);
      const cur = chapterOfSeq(st.topSeq ?? -1);
      if (drop === cur) break;
      if (dir > 0) keepPlace(() => { drop.el.remove(); st.chapters.shift(); });
      else { drop.el.remove(); st.chapters.pop(); paintEnd(); }
    }
  }
  function maybeLoadMore() {
    if (!st.active || !st.chapters.length) return;
    const r = flow.getBoundingClientRect();
    if (r.bottom - window.innerHeight < window.innerHeight * 2) loadNeighbour(1);
    if (r.top > -window.innerHeight) loadNeighbour(-1);
  }

  // ---- the position follows the scroll -----------------------------------------------------------
  const check = timed("check", checkNow);
  function checkNow() {
    st.last = performance.now();
    if (st.traversing || !st.active || !st.chapters.length || document.querySelector("dialog[open]")) return;
    if (st.pending != null) { maybeLoadMore(); return; }
    const line = topLine();
    const el = topBlock(line);
    st.topY = el ? el.getBoundingClientRect().top : null;
    const seq = el ? +el.dataset.seq : (st.chapters.at(-1).blocks.at(-1)?.seq ?? st.chapters.at(-1).firstSeq - 1) + 1;
    maybeLoadMore();
    if (seq === st.topSeq) return;
    st.topSeq = seq;
    st.reading = true;   // the figures this move reveals go below the screen
    rememberAt(seq);
    commit(readP(seq));
    paintBar();
  }
  const onScroll = () => {
    if (st.timer || st.traversing) return;
    const wait = Math.max(0, THROTTLE - (performance.now() - st.last));
    st.timer = setTimeout(() => { st.timer = 0; check(); }, wait);
  };
  const onScrollEnd = () => { if (st.traversing) return; clearTimeout(st.timer); st.timer = 0; check(); };
  // Back and Forward: the browser puts back the scroll of the entry it goes to, and in Chrome the hashchange that
  // switches the tab comes a task later. A scroll in between says nothing about reading, so the text listens to none
  // from popstate until the hashchange is handled; if Read is still showing then, it goes back to its own paragraph.
  function onPop() {
    st.traversing = true;
    clearTimeout(st.timer); st.timer = 0;
    clearTimeout(st.travTimer);
    st.travTimer = setTimeout(endTraverse, 400);   // a traversal with no hashchange (two entries with one address)
  }
  function endTraverse() {
    clearTimeout(st.travTimer); st.travTimer = 0;
    if (!st.traversing) return;
    st.traversing = false;
    if (st.active && st.topSeq != null) requestAnimationFrame(() => { if (st.active && !st.traversing) scrollToSeq(st.topSeq); });
  }
  /** Hand the position to the Reader, one move at a time; a refused move (typed text kept, Book Orbit's line) brings the
   *  text back to where the Reader's position is. */
  async function commit(p) {
    st.myP = p;
    if (Math.abs(p - ctx.p()) < 1e-12) return;
    if (st.moving) { st.wantP = p; return; }
    st.moving = true;
    try { await ctx.moveTo(p); } finally { st.moving = false; }
    if (!st.active) return;
    if (st.wantP != null) { const next = st.wantP; st.wantP = null; return commit(next); }
    if (Math.abs(ctx.p() - p) > 1e-9) follow();
  }
  /** The Reader's position moved by another way (the ruler, a step, Jump, a Book Orbit sync, a refusal): go there. */
  function follow() {
    if (st.mode === "book") { followBook(); return; }
    const p = ctx.p();
    st.myP = p;
    st.reading = false;   // a jump: what it reveals goes one paragraph after its anchor
    const m = map();
    const seq = p >= 1 - 1e-12 ? totalBlocks() : m.seqAt(p);
    if (seq == null) return;
    st.topSeq = seq;
    rememberAt(seq);
    if (chapterOfSeq(seq) || (seq >= totalBlocks() && st.chapters.at(-1) && !st.chapters.at(-1).next)) { scrollToSeq(seq); maybeLoadMore(); }
    else openAt(seq);
    paintBar();
  }
  /** The position when block `seq` is at the top: just inside it, never across Book Orbit's line (keymoments.positionAt). */
  function readP(seq) {
    const m = map();
    return positionAt(seq, totalBlocks(), m.blockStart(seq), m.blockEnd(seq), ctx.line());
  }
  /** The exact block the reader was at, so reopening (whose address rounds the position) finds the same paragraph. */
  function rememberAt(seq, cfi = null) {
    try { const all = readAt(); all[ctx.key()] = { seq, p: map().blockStart(seq), ...(cfi ? { cfi } : {}) }; localStorage.setItem(AT_KEY, JSON.stringify(all)); } catch {}
  }
  function startSeq() {
    const p = ctx.p();
    const m = map();
    const saved = readAt()[ctx.key()];
    // The address keeps the position to a tenth of a percent: the remembered block wins while it agrees with that, and
    // never when it lies past a spoiler line (Book Orbit's position, not yet allowed ahead): going past that asks first,
    // and opening the text is not an answer to that question.
    const line = ctx.line();
    const pastLine = (q) => line != null && q > line + 1e-9;
    if (saved && Number.isInteger(saved.seq) && saved.seq < totalBlocks() && Math.abs(saved.p - p) < 0.0011
      && !pastLine(m.blockStart(saved.seq))) return saved.seq;
    return p >= 1 - 1e-12 ? totalBlocks() : m.seqAt(p) ?? 0;
  }

  // ---- lit names ---------------------------------------------------------------------------------
  /** Where a visible name is revealed, as a fraction of the book (the end of the block its anchor resolves to). */
  function nameAt(id, value) {
    const m = map();
    for (const d of ctx.priorDocs()) if ((d?.entities || []).some((e) => e.id === id && (e.names || []).some((n) => n.value === value))) return -Infinity;
    if (!st.ords || st.ords.doc !== ctx.doc()) st.ords = { doc: ctx.doc(), map: new Map((ctx.doc().anchors || []).map((a, i) => [a.id, i])) };
    const ent = (ctx.doc().entities || []).find((e) => e.id === id);
    let thr = Infinity;
    for (const n of ent?.names || []) {
      if (n.value !== value) continue;
      const i = st.ords.map.get(n.from);
      if (i != null) thr = Math.min(thr, m.eff[i]);
    }
    if (thr !== Infinity || (ent?.names || []).some((n) => n.value === value)) return thr;
    // Not this book's own name: in a series it comes from a finished earlier book (or its carried copy). Otherwise it is
    // lit only from the position on, which is always safe.
    return ctx.series() ? -Infinity : ctx.p();
  }
  const relight = timed("relight", relightNow);
  function relightNow() {
    const v = ctx.view();
    if (!v) return;
    if (v !== st.lastView || st.lightKey == null) {
      st.lastView = v;
      const types = new Set([...ALWAYS, ...(prefs.places ? WITH_TOGGLE : [])]);
      const forms = litForms(v, types, nameAt);
      const key = forms.map(([f, o]) => `${f}\u0001${[...o].map(([id, t]) => `${id}:${t}`).join(",")}`).join("\u0002");
      if (key === st.lightKey) return;
      st.lightKey = key;
      st.forms = forms;
      st.owners = new Map(forms);
      st.re = matcher(forms);
      st.types = new Map(v.entities.map((e) => [e.id, e.type]));
      for (const c of st.chapters) lightChapter(c);
    }
  }
  function lightChapter(c) { lightBlocks(c.blocks); }
  function lightBlocks(blocks) {
    const m = map();
    for (const b of blocks) {
      const spans = litSpans(b.text, st.re, st.owners, m.blockEnd(b.seq));
      const sig = spans.map((x) => `${x.start}-${x.end}-${x.ids.join("+")}`).join(" ");
      if (sig === b.sig) continue;
      b.sig = sig;
      const parts = [];
      let at = 0;
      for (const x of spans) {
        if (x.start > at) parts.push(b.text.slice(at, x.start));
        const type = st.types?.get(x.ids[0]) || "person";
        parts.push(h(`span.rd-name.t-${type}`, { role: "button", tabindex: "0", dataset: { ids: x.ids.join(" ") } }, b.text.slice(x.start, x.end)));
        at = x.end;
      }
      if (at < b.text.length) parts.push(b.text.slice(at));
      // A card opened from a name in this block keeps its name to return focus to; it may be a new element now.
      clear(b.el, parts);
    }
  }

  // ---- chapter plates ----------------------------------------------------------------------------
  // A chapter's plate sits at its end, before the next chapter: a generated plate is revealed at the chapter's last anchor,
  // so it comes in as the reader crosses into the next chapter, and scrolling up a little to look at it does not move the
  // position back (it is not a paragraph). At the chapter's start it could only be seen by going back into the chapter,
  // which takes it away again. A plate anchored past its chapter's end (at its own recap's anchor, often the next
  // chapter's first long paragraph) goes after the block that follows that anchor block instead (keymoments.js
  // plateAfter; at that chapter's end when the anchor is its last block), captioned with its chapter: it is revealed only
  // once the reader is past the anchor, so at its own chapter's end, above the anchor, it could never be on screen, and
  // right after the anchor it would leave as soon as it came fully into view (the anchor crossing the top line moves the
  // position back before it). A plate whose following block is still to come waits for it.
  /** `fresh`: the chapter was just put in the page (a chapter put above the reader is kept in place by its caller). */
  function paintPlates(c, { fresh = false } = {}) {
    const m = map();
    const lo = m.blockStart(c.firstSeq), hi = m.blockEnd(c.lastSeq);
    const inChapter = (id) => { const at = m.anchorPos(id); return Number.isFinite(at) && at > lo + 1e-12 && at <= hi + 1e-12; };
    const inC = (seq) => c.firstSeq <= seq && seq <= c.lastSeq;
    // "None" in the Aa menu's "Pictures in the text" takes the chapter-end plates and comics out of the text too.
    const shown = figureMode(prefs.figures) !== "none";
    const spots = new Map((shown ? ctx.plates() : []).map((p) => [p, ctx.plateSpot ? ctx.plateSpot(p) : null]));
    // The chapter's latest visible comic sits beside its plates at the chapter's end (the Timeline row's comic).
    const comics = shown && ctx.comics ? ctx.comics(c.n) : [];
    // At this chapter's end: plates drawn for it whose anchor is inside it (else, unplaced, those anchored in it).
    const pics = [...spots].filter(([p, sp]) => (sp ? sp.at === "end" && inC(sp.chapter.start) : inChapter(p.rec.from))).map(([p]) => p);
    // Anchored in this chapter past their own: one group per anchor block, after the block that follows it (else at this
    // chapter's end), only once that block is in the page.
    const seqs = c.blocks.map((x) => x.seq);
    const at = new Map();
    for (const [p, sp] of spots) {
      if (!sp || sp.at !== "after" || !inC(sp.seq)) continue;
      const to = plateAfter(sp.seq, seqs, !c.rest.length);
      if (to == null) continue;
      const b = to === END ? null : c.blocks.find((x) => x.seq === to);
      if (!b && to !== END) continue;
      if (!at.has(sp.seq)) at.set(sp.seq, { b, to, sp, pics: [] });
      at.get(sp.seq).pics.push(p);
    }
    const key = pics.map((p) => p.rec.id).join(",") + "|" + [...at].map(([q, g]) => `${q}>${g.to}:${g.pics.map((p) => p.rec.id).join(",")}`).join(";")
      + "|" + comics.map((p) => p.rec.id).join(",");
    if (st.plateKey.get(c.n) === key || (key === "||" && !c.plates.firstChild && !c.atPlates?.length)) { st.plateKey.set(c.n, key); return; }
    st.plateKey.set(c.n, key);
    const title = tidyTitle(c.title) || `Section ${c.n}`;
    // Said only when it is so: every passage the picture was written from lies in this chapter (a visible picture's
    // anchors are all at or before the position).
    const own = pics.length && pics.every((p) => [p.rec.from, ...(Array.isArray(p.rec.sources) ? p.rec.sources : [])].every(inChapter));
    const node = pics.length ? ctx.platesNode(pics, title) : null;
    const comic = comics.length && ctx.comicNode ? ctx.comicNode(comics, title) : null;
    const inline = [...at.values()].map((g) => ({ b: g.b, el: h("div.read-plates.read-plates-at", { dataset: { at: String(g.sp.seq), after: String(g.to) } },
      ctx.platesNode(g.pics, g.sp.title || g.sp.name || title), g.sp.name ? h("p.read-plate-note", `From ${g.sp.name}.`) : null) }));
    const paint = () => {
      clear(c.plates, node, node && own ? h("p.read-plate-note", "Drawn from this chapter, up to where you are.") : null, comic);
      for (const el of c.atPlates || []) el.remove();
      // Several groups after one place keep their anchors' order; END is after the chapter-end plates.
      const last = new Map();
      c.atPlates = inline.map((x) => {
        const ref = last.get(x.b) || (x.b ? x.b.el : c.plates);
        ref.after(x.el); last.set(x.b, x.el);
        return x.el;
      });
    };
    if (fresh) paint(); else keepPlace(paint);
  }

  // ---- pictures of key moments in the text -------------------------------------------------------
  // After an event's anchor paragraph: its visible picture (the latest, as the Timeline shows), or for a key moment with
  // none (keymoments.js: every turning point) a quiet placeholder with "Draw this moment". Only the view's events
  // and visiblePictures() are given, so nothing past the position is placed, counted or named. Nothing here moves the
  // block being read: every change is made inside keepPlace, and a figure revealed by scrolling on goes at the first
  // paragraph break below the screen (the reader meets it next) and stays there; one already visible at load or after a
  // jump goes after the paragraph that follows its anchor (right after the anchor it could never be seen whole: the anchor
  // crossing the top line moves the position back before it). Moving back before an anchor takes its figure away.
  function blockOf(seq) { return chapterOfSeq(seq)?.blocks.find((b) => b.seq === seq) || null; }
  /** The first block in the page whose bottom is at or below the bottom of the reading viewport (null: the text ends on
   *  screen); measured once per paint. */
  function firstBelow() {
    const line = bottomLine();
    const els = blockEls();
    let lo = 0, hi = els.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (els[mid].getBoundingClientRect().bottom >= line - 0.5) hi = mid; else lo = mid + 1; }
    return lo < els.length ? +els[lo].dataset.seq : null;
  }
  function figureNode(w, pics) {
    const sum = w.summary || "";
    if (pics.length) {
      const p = pics.at(-1);
      const fig = h("figure.read-fig", { dataset: { ev: w.id } });
      const img = artImg(ctx.pictureSrc(p), sum, "read-fig-img", { sizes: ART_SIZES.plate, px: 720 });
      // A file that fails to load leaves nothing (kept in place, as everything here).
      img?.addEventListener("error", () => keepPlace(() => { fig.hidden = true; }));
      // The box has the picture's shape before the file arrives, so loading it never moves the text.
      const aspect = figureAspect(p.rec);
      const [aw, ah] = aspect.split(" / ").map(Number);
      const btn = h("button.read-fig-pic", { type: "button", style: { aspectRatio: aspect },
        "aria-label": `Open the picture: ${sum}`, on: { click: () => openFigure(w.id) } }, img);
      btn.style.setProperty("--ar", String(aw / ah));
      clear(fig, btn, sum ? h("figcaption.read-fig-cap", sum) : null);
      return fig;
    }
    return h("div.read-fig.read-fig-empty", { dataset: { ev: w.id }, role: "group", "aria-label": "A key moment with no picture yet" },
      h("span.read-fig-icon", { "aria-hidden": "true" }, icon("sparkle")),
      h("p.read-fig-sum", { title: sum }, sum),
      h("button.btn.small.read-fig-draw", { type: "button", on: { click: () => ctx.drawMoment(w.id) } }, "Draw this moment"));
  }
  /** The lightbox on a figure's picture, its arrows through the pictures of that chapter's figures in reading order. */
  function openFigure(id) {
    const w = st.figList.find((x) => x.id === id);
    if (!w) return;
    const same = st.figList.filter((x) => x.chapter === w.chapter && x.pics.length);
    const pics = same.map((x) => x.pics.at(-1));
    const i = same.findIndex((x) => x.id === id);
    if (i >= 0) ctx.openPictures(pics, i);
  }
  const paintFigures = timed("figures", paintFiguresNow);
  function paintFiguresNow() {
    if (!st.chapters.length || !ctx.moments) return;
    const mode = figureMode(prefs.figures);
    let want = [];
    const evs = ctx.moments(new Set(st.chapters.map((c) => c.n)));
    // Which of the visible events the reader's scroll revealed (their anchor at or past the block the position was in at
    // the last paint), noted when each is first seen and kept, since its picture may come later than the event.
    noteReveals(st.revealed, evs, { reading: st.reading, fromSeq: st.paintedSeq });
    if (mode !== "none") {
      const byId = new Map(evs.map((ev) => [ev.id, ev]));
      const pics = new Map();
      for (const ev of evs) { const p = ctx.eventPictures(ev.id); if (p.length) pics.set(ev.id, p); }
      want = inlineMoments(evs, { pictured: new Set(pics.keys()), placeholders: mode === "all" && ctx.canDrawMoments(),
        picturesOn: ctx.picturesOn ? ctx.picturesOn() : true })
        .map((w) => ({ ...w, summary: byId.get(w.id)?.summary || "", pics: pics.get(w.id) || [] }));
    }
    st.figList = want;
    const ops = [];
    // Figures no longer shown (the position moved back, a setting, a picture deleted) go, and forget their place.
    const keep = new Set(want.map((w) => w.id));
    for (const [id, f] of st.figs) if (!keep.has(id)) { ops.push(() => f.el.remove()); st.figs.delete(id); st.spots.delete(id); }
    // Where each goes: its kept place, else by the rule (once its anchor block is in the page).
    let below, refocus = null;
    const groups = new Map();
    // Revealed by scrolling on: below the screen. Anything else (at load, after a jump, a picture or the draw button
    // arriving for a moment read long ago) goes one paragraph after its anchor, kept in place.
    const now = (w) => st.reading && st.revealed.get(w.id) === true;
    for (const w of want) {
      // A kept place: a block's seq, or "end:<chapter n>" for its chapter's end.
      let after = st.spots.get(w.id);
      if (after == null) {
        const c = chapterOfSeq(w.seq);
        const i = c ? c.blocks.findIndex((x) => x.seq === w.seq) : -1;
        if (i < 0) continue;
        const reading = now(w);
        // Not revealed by scrolling: after the paragraph that follows the anchor, else the chapter's end (only once the
        // chapter is all in the page; a block still to come is waited for).
        const next = c.blocks[i + 1]?.seq ?? null;
        if (!reading && next == null && c.rest.length) continue;
        if (reading && below === undefined) below = firstBelow();
        // Only inside the figure's own chapter: below the screen may lie in the next chapter, and the Timeline lists the
        // event under the chapter its anchor is in. The chapter's last block when the screen's foot is past it.
        const inC = reading && below != null && below >= c.firstSeq && below <= c.lastSeq;
        const spot = figureSpot(w.seq, inC ? below : null, reading, c.blocks.at(-1)?.seq ?? w.seq, next);
        after = spot === END ? `end:${c.n}` : spot;
        st.spots.set(w.id, after);
      }
      const atEnd = typeof after === "string" ? st.chapters.find((c) => `end:${c.n}` === after) || null : null;
      const b = atEnd ? null : blockOf(after);
      if (!b && !atEnd) continue;   // its chapter left the page: it comes back with it
      if (!groups.has(after)) groups.set(after, { b, c: atEnd, list: [] });
      const sig = `${w.pics.length ? w.pics.at(-1).rec.id : "-"}|${w.summary}`;
      let f = st.figs.get(w.id);
      if (!f || f.sig !== sig) {
        const old = f?.el;
        f = { el: figureNode(w, w.pics), sig };
        st.figs.set(w.id, f);
        // A Draw button that had focus: the picture that replaces it takes focus (after every move below).
        if (old?.contains(document.activeElement)) refocus = f.el;
        if (old) ops.push(() => old.replaceWith(f.el));
      }
      groups.get(after).list.push(f.el);
    }
    for (const [after, g] of groups) {
      let box = st.figBoxes.get(after);
      if (!box) { box = h("div.read-figs", { dataset: { after: String(after) } }); st.figBoxes.set(after, box); }
      const home = g.b ? g.b.el.parentNode : g.c.el;
      const connected = box.isConnected && box.parentNode === home;
      const same = connected && box.children.length === g.list.length && g.list.every((el, i) => box.children[i] === el);
      if (same) continue;
      ops.push(() => {
        if (!box.isConnected || box.parentNode !== home) {
          if (g.c) g.c.plates.before(box);   // the chapter's end, just before its plates
          else {
            // Right after the block, past a plate already placed after it.
            let at = g.b.el;
            while (at.nextElementSibling?.classList.contains("read-plates-at")) at = at.nextElementSibling;
            at.after(box);
          }
        }
        box.replaceChildren(...g.list);
      });
    }
    for (const [after, box] of st.figBoxes) if (!groups.has(after)) { st.figBoxes.delete(after); if (box.isConnected) ops.push(() => box.remove()); }
    if (ops.length) keepPlace(() => { for (const f of ops) f(); });
    if (refocus?.isConnected) refocus.querySelector("button")?.focus({ preventScroll: true });
    const m = map();
    st.paintedSeq = m?.cum ? (ctx.p() >= 1 - 1e-12 ? totalBlocks() : m.seqAt(ctx.p())) : null;
  }

  // ---- the card ----------------------------------------------------------------------------------
  /** The entity for a card: from the view at the position, else (a name in the pages on screen that the position's view does
   *  not hold yet) from the view gated at the end of the name's own block, only while that block is on screen. */
  function cardEntity(id, seq) {
    const e = ctx.entity(id);
    if (e) return e;
    if (st.mode !== "book" || !Number.isInteger(seq) || !ctx.viewAt || !st.book) return null;
    const last = st.book.lastOnScreen?.();
    if (!Number.isInteger(last) || seq > last || (st.topSeq != null && seq < st.topSeq)) return null;
    const e2 = ctx.viewAt(seq)?.entities.find((x) => x.id === id);
    return e2 ? { ...e2, early: true } : null;
  }
  function cardBody(ids, seq = null) {
    const ents = ids.map((id) => cardEntity(id, seq)).filter(Boolean);
    if (!ents.length) return null;
    return ents.map((e) => {
      // An entity only the page's own paragraph reveals has no entry to open yet (the entry drawer reads the position's view).
      const src = e.early ? null : ctx.portrait(e.id);
      const line = describe(e);
      const img = src ? h("img.rd-card-face", { src, alt: "", loading: "lazy", decoding: "async", draggable: "false", on: { error: (ev) => ev.target.remove() } }) : null;
      return h(`div.rd-card-ent.t-${e.type}`,
        h("div.rd-card-head", img, h("div.rd-card-names", h("h3.rd-card-name", { tabindex: "-1" }, e.name), typeTag(e.type))),
        line ? h("p.rd-card-line", line) : null,
        e.early ? null : h("div.rd-card-actions",
          h("button.btn.primary", { type: "button", on: { click: () => { const from = st.card ? cardFrom(st.card) : null; closeCard(false); ctx.openEntry(e.id, from); } } }, "Open entry"),
          ctx.canAsk() ? h("button.btn.quiet", { type: "button", on: { click: () => { closeCard(false); ctx.ask(`What do I know about ${e.name} so far?`); } } }, `Ask about ${e.name}`) : null));
    });
  }
  /** The name a card was opened from, found again when a relight has rebuilt its paragraph (by block and place in it). */
  function cardFrom(c) {
    if (c.from?.isConnected) return c.from;
    if (st.mode === "book") return bookHost;   // the page's name was rebuilt (a relight): the card stays where it was
    const block = flow.querySelector(`[data-seq="${c.seq}"]`);
    const same = block ? [...block.querySelectorAll(".rd-name")].filter((n) => n.dataset.ids === c.ids.join(" ")) : [];
    c.from = same[Math.min(c.nth, same.length - 1)] || block || null;
    return c.from;
  }
  function openCard(nameEl) {
    // A name in the Scroll text (.rd-name, data-seq) or in a page of the Book view (.lk-name, data-lk-seq, in the frame).
    const inPage = nameEl.classList.contains("lk-name");
    const blockEl = nameEl.closest("[data-seq], [data-lk-seq]");
    const seq = +(blockEl?.dataset.seq ?? blockEl?.dataset.lkSeq);
    const same = (n) => (n.dataset?.ids ?? n.getAttribute("data-ids")) === (nameEl.dataset?.ids ?? nameEl.getAttribute("data-ids"));
    const nth = [...(blockEl?.querySelectorAll(inPage ? ".lk-name" : ".rd-name") || [])].filter(same).indexOf(nameEl);
    const ids = (nameEl.getAttribute("data-ids") || "").split(" ").filter(Boolean);
    const body = cardBody(ids, seq);
    if (!body) return;
    closeCard(false);
    const title = cardEntity(ids[0], seq)?.name || nameEl.textContent;
    if (phone()) {
      const sh = sheet({ title, content: h("div.rd-card.in-sheet", body), className: "rd-card-sheet", onClose: () => { if (st.card?.sheet === sh) st.card = null; } });
      st.card = { ids, from: nameEl, seq, nth, sheet: sh };
      return;
    }
    const pop = h("div.rd-card.pop", { role: "dialog", "aria-label": title },
      h("button.icon-btn.rd-card-close", { type: "button", "aria-label": "Close", title: "Close", on: { click: () => closeCard(true) } }, icon("x")), body);
    root.append(pop);
    st.card = { ids, from: nameEl, seq, nth, pop };
    placeCard();
    pop.querySelector(".rd-card-name")?.focus({ preventScroll: true });
  }
  /** An element's box in the app's viewport; one inside the Book view's frame is moved by the frame's own offset. */
  function rectOf(el) {
    const r = el.getBoundingClientRect();
    const fe = el.ownerDocument?.defaultView?.frameElement;
    if (!fe || el.ownerDocument === document) return r;
    const f = fe.getBoundingClientRect();
    return { left: r.left + f.left, right: r.right + f.left, top: r.top + f.top, bottom: r.bottom + f.top, width: r.width, height: r.height };
  }
  /** Beside the name: under its line, else above it, never past the reading column's edges. */
  function placeCard() {
    const c = st.card;
    if (!c?.pop) return;
    const box = root.getBoundingClientRect();
    const r = rectOf(cardFrom(c) || flow);
    const w = Math.min(340, box.width - 16);
    c.pop.style.width = `${w}px`;
    const left = Math.max(8, Math.min(r.left - box.left, box.width - w - 8));
    const ph = c.pop.offsetHeight;
    const below = r.bottom + 8 + ph < bottomLine();
    c.pop.style.left = `${left}px`;
    c.pop.style.top = `${(below ? r.bottom + 8 : Math.max(topLine() + 8, r.top - 8 - ph)) - box.top}px`;
  }
  function closeCard(focus = true) {
    const c = st.card;
    if (!c) return;
    st.card = null;
    if (c.sheet) c.sheet.close(true);
    c.pop?.remove();
    if (focus) cardFrom(c)?.focus({ preventScroll: true });
  }
  /** The position moved: the card shows the entry as it is now, or closes when the entry is no longer revealed. */
  function refreshCard() {
    const c = st.card;
    if (!c) return;
    const body = cardBody(c.ids, c.seq);
    if (!body) { closeCard(false); return; }
    const host = c.sheet ? c.sheet.el.querySelector(".rd-card") : c.pop;
    const had = host?.contains(document.activeElement) ? document.activeElement.textContent : null;
    if (c.sheet) clear(host, body);
    else { clear(host, host.firstChild, body); placeCard(); }
    if (had != null) [...host.querySelectorAll("button, h3")].find((n) => n.textContent === had)?.focus({ preventScroll: true });
  }
  flow.addEventListener("click", (ev) => { const n = ev.target.closest?.(".rd-name"); if (n) openCard(n); });
  flow.addEventListener("keydown", (ev) => {
    const n = ev.target.closest?.(".rd-name");
    if (n && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); openCard(n); }
  });
  const onDocDown = (ev) => { if (st.card?.pop && !st.card.pop.contains(ev.target) && !ev.target.closest?.(".rd-name")) closeCard(false); };

  // ---- the progress line -------------------------------------------------------------------------
  function paintBar() {
    const p = ctx.p();
    root.style.setProperty("--read-f", String(p));
    // The ruler's figure exactly (one decimal under 10%), so the two never disagree.
    const pct = ctx.percent ? ctx.percent(p) : Math.floor(p * 100);
    // On a phone the line is two short ones: "4.9%" and "15 min left" (the full words stay in the tooltip).
    barPct.textContent = phone() ? `${pct}%` : `${pct}% of the book`;
    barPct.title = `${pct}% of the book`;
    const m = map();
    const seq = st.topSeq;
    const c = seq != null ? (st.mode === "book" ? mapChapterOf(seq) : chapterOfSeq(seq)) : null;
    let left = "";
    if (c && m?.cum) {
      const words = m.cum[c.lastSeq] - (seq > 0 ? m.cum[seq - 1] : 0);
      const min = Math.ceil(words / WPM);
      const full = words <= 0 ? "" : min <= 1 ? "Under a minute left in this chapter" : `${min} minutes left in this chapter`;
      left = phone() && full ? (min <= 1 ? "<1 min left" : `${min} min left`) : full;
      barLeft.title = full;
    } else if (seq != null && seq >= totalBlocks()) left = "Finished";
    barLeft.textContent = left;
    // The same name as the divider and the ruler: a chapter the position has not entered is only its number.
    const title = c ? dividerName(c) : null;
    if (st.active && phone()) setAppbarTitle(title);
  }

  // ---- the Book view (a preview: the EPUB in pages, bookview.js) --------------------------------------------------
  // The same position rules as the scroll: the block being read is handed to the Reader through `commit` (so a move
  // past Book Orbit's line asks first and a refused one brings the pages back), `lk-read-at` keeps {seq, p, cfi} so a
  // reload opens on the same page, and any other move (ruler, steps, Jump, a sync) sends the pages there.
  const isBook = () => prefs.reader === "book";
  /** Pages, or scrolled when chosen (on a phone too). */
  const bookFlow = () => flowOf(prefs.flow);
  /** The map chapter holding `seq`, shaped as the read route's chapters ({n, title, firstSeq, lastSeq}). */
  function mapChapterOf(seq) {
    const chs = map()?.chapters || [];
    let i = -1;
    for (let k = 0; k < chs.length; k++) if (chs[k].start <= seq) i = k; else break;
    if (i < 0) return null;
    return { n: i + 1, title: chs[i].title, firstSeq: chs[i].start, lastSeq: (chs[i + 1]?.start ?? totalBlocks()) - 1 };
  }
  // Index content in the pages: lit names (booknames.js) and figures (bookfigures.js), the same rules as the Scroll text.
  // The plan is worked out once per refresh from the gated view alone; bookfigures.js decides only where in a page it goes.
  const mapSeqEnd = (c) => c.lastSeq;
  function figSrc(p, w) { const u = ctx.pictureSrc(p); return variantUrl(u, w) || u; }
  function picOf(p) { return { id: p.rec.id, src: figSrc(p, 1280), aspect: figureAspect(p.rec) }; }
  function bookItems() {
    const m = map();
    // A figure whose reveal block was passed by turning pages (at or after the block the reader last opened or jumped to,
    // `st.readFrom`) is met in the pages on screen, not behind them, whenever its picture arrives; decided when first planned.
    if (!ctx.moments || !m?.exact || figureMode(prefs.figures) === "none") { st.figList = []; return []; }
    const mode = figureMode(prefs.figures);
    const anchorSeq = (id) => { const at = m.anchorPos(id); return Number.isFinite(at) ? m.seqAt(Math.max(0, at - 1e-9)) : null; };
    const arrived = (id, revealSeq) => {
      if (!st.arrive.has(id)) st.arrive.set(id, Boolean(st.reading) && st.readFrom != null && Number.isInteger(revealSeq) && revealSeq >= st.readFrom);
      return st.arrive.get(id);
    };
    const fromName = (c) => (ctx.chapterName ? ctx.chapterName({ n: c.n, title: c.title }) : tidyTitle(c.title)) || `Section ${c.n}`;
    const out = [];
    const evs = ctx.moments(null);
    const byId = new Map(evs.map((ev) => [ev.id, ev]));
    const pics = new Map();
    for (const ev of evs) { const p = ctx.eventPictures(ev.id); if (p.length) pics.set(ev.id, p); }
    const want = inlineMoments(evs, { pictured: new Set(pics.keys()), placeholders: mode === "all" && ctx.canDrawMoments(),
      picturesOn: ctx.picturesOn ? ctx.picturesOn() : true }).map((w) => ({ ...w, summary: byId.get(w.id)?.summary || "", pics: pics.get(w.id) || [] }));
    st.figList = want;
    for (const w of want) {
      const c = mapChapterOf(w.seq);
      if (!c) continue;
      // After the paragraph that follows its anchor, else the chapter's last block (Scroll's rule for a figure at load).
      const next = w.seq + 1 <= mapSeqEnd(c) ? w.seq + 1 : w.seq;
      out.push({ id: `ev:${w.id}`, seq: next, end: mapSeqEnd(c), variant: "moment", pics: w.pics.length ? [picOf(w.pics.at(-1))] : [], summary: w.summary, alt: w.summary, caption: w.summary,
        arrived: arrived(`ev:${w.id}`, w.seq), own: [c.firstSeq, mapSeqEnd(c)], fromName: fromName(c),
        open: () => openFigure(w.id), draw: () => ctx.drawMoment(w.id) });
    }
    // Chapter-end plates, plates anchored past their chapter and the chapter's comic.
    const spots = ctx.plates().map((p) => [p, ctx.plateSpot ? ctx.plateSpot(p) : null]);
    const chs = m.chapters || [];
    const open = (list, cap) => (i) => ctx.openPictures(list, i, cap);
    for (let i = 0; i < chs.length; i++) {
      const c = { n: i + 1, title: chs[i].title, firstSeq: chs[i].start, lastSeq: (chs[i + 1]?.start ?? m.cum.length) - 1, story: chs[i].story !== false };
      const lo = m.blockStart(c.firstSeq), hi = m.blockEnd(c.lastSeq);
      const inChapter = (id) => { const at = m.anchorPos(id); return Number.isFinite(at) && at > lo + 1e-12 && at <= hi + 1e-12; };
      const title = tidyTitle(c.title) || `Section ${c.n}`;
      const end = spots.filter(([p, sp]) => (sp ? sp.at === "end" && sp.chapter.start === c.firstSeq : inChapter(p.rec.from))).map(([p]) => p);
      if (end.length) {
        const own = end.every((p) => [p.rec.from, ...(Array.isArray(p.rec.sources) ? p.rec.sources : [])].every(inChapter));
        out.push({ id: `plate:${c.n}`, seq: c.lastSeq, variant: "plate", pics: end.map(picOf), caption: title, alt: title,
          note: own ? "Drawn from this chapter, up to where you are." : "", open: open(end, title),
          arrived: arrived(`plate:${c.n}`, Math.max(...end.map((p) => anchorSeq(p.rec.from) ?? -1))), own: [c.firstSeq, c.lastSeq], fromName: fromName(c) });
      }
      const after = new Map();
      for (const [p, sp] of spots) {
        if (!sp || sp.at !== "after" || sp.seq < c.firstSeq || sp.seq > c.lastSeq) continue;
        if (!after.has(sp.seq)) after.set(sp.seq, { sp, pics: [] });
        after.get(sp.seq).pics.push(p);
      }
      for (const [q, g] of after) {
        const name = g.sp.title || g.sp.name || title;
        out.push({ id: `plate-at:${q}`, seq: q + 1 <= c.lastSeq ? q + 1 : c.lastSeq, variant: "plate", pics: g.pics.map(picOf), caption: name, alt: name,
          note: g.sp.name ? `From ${g.sp.name}.` : "", open: open(g.pics, name),
          arrived: arrived(`plate-at:${q}`, Math.max(...g.pics.map((p) => anchorSeq(p.rec.from) ?? -1))), own: [c.firstSeq, c.lastSeq], fromName: fromName(c) });
      }
      const comics = ctx.comics ? ctx.comics(c.n) : [];
      if (comics.length) out.push({ id: `comic:${c.n}`, seq: c.lastSeq, variant: "comic", label: "Comic", pics: [picOf(comics.at(-1))], caption: title, alt: `Comic: ${title}`,
        open: () => ctx.openPictures(comics, comics.length - 1, `Comic: ${title}`),
        arrived: arrived(`comic:${c.n}`, Math.max(...comics.map((p) => anchorSeq(p.rec.from) ?? -1))), own: [c.firstSeq, c.lastSeq], fromName: fromName(c) });
      // The chapter's end has no picture of its own yet: a quiet way to ask for one (a tap moves the position to the end).
      // It shows nothing of the book beyond what the page already holds: the chapter is on the page by its title.
      if (c.story && !spots.some(([p, sp]) => (sp ? sp.chapter.start === c.firstSeq : inChapter(p.rec.from))) && ctx.canDrawMoments() && (!ctx.picturesOn || ctx.picturesOn()) && ctx.drawChapter)
        out.push({ id: `draw:${c.n}`, seq: c.lastSeq, end: c.lastSeq, variant: "draw", pics: [], draw: () => ctx.drawChapter(c.n) });
    }
    for (const id of [...st.arrive.keys()]) if (!out.some((x) => x.id === id)) st.arrive.delete(id);
    return out;
  }
  /** What the decorators in the pages are given: the gated view, the position and the Reader's own openers. */
  function bookContext() {
    const m = map();
    return {
      view: ctx.view(), frontierSeq: st.topSeq, blockEnd: (seq) => m.blockEnd(seq), prefs: { places: prefs.places },
      viewAt: (seq) => (ctx.viewAt ? ctx.viewAt(seq) : null),
      nameAt, openEntry: (id) => ctx.openEntry(id, null), openCard: (ids, el) => { if (el) openCard(el); },
      figures: () => (st.plan ||= bookItems()), canDraw: () => ctx.canDrawMoments?.() ?? false, picturesOn: () => (ctx.picturesOn ? ctx.picturesOn() : true),
      drawMoment: (id) => ctx.drawMoment(id),
    };
  }
  /** The view, the position, the pictures or the Aa choices changed: the pages' content is worked out again. */
  function refreshBook() {
    if (st.mode !== "book" || !st.book) return;
    st.plan = null;
    st.book.refresh();
  }
  /** The page colours of the chosen theme, from the tokens in book.css (Day and Night follow the app by default). */
  function bookColors() {
    const theme = resolveTheme(prefs.btheme, document.documentElement.dataset.theme);
    if (bookHost.dataset.bkTheme !== theme) bookHost.dataset.bkTheme = theme;
    const cs = getComputedStyle(bookHost);
    const v = (k, d) => cs.getPropertyValue(k).trim() || d;
    return { scheme: v("--bk-scheme", theme === "day" || theme === "sepia" ? "light" : "dark"), bg: v("--bk-bg", "#14171C"), text: v("--bk-text", "#D6DAE0"),
      link: v("--bk-link", "#5CE1D6"), line: v("--bk-line", "rgba(127,127,127,.3)") };
  }
  /** The book's box fills the screen between the pinned bars and the progress line; foliate takes the Aa values. */
  function sizeBook() {
    const top = topLine();
    const tabbar = phone() ? (document.querySelector(".tabbar")?.getBoundingClientRect().height || 0) : 0;
    const barH = bar.getBoundingClientRect().height || 44;
    bookHost.style.height = `${Math.max(240, window.innerHeight - top - barH - tabbar)}px`;
  }
  function layoutBook() {
    if (!st.book) return;
    sizeBook();
    const size = SIZES.includes(prefs.size) ? prefs.size : phone() ? 17 : 18;
    const font = fontStack(prefs.bfont, getComputedStyle(root).getPropertyValue("--font-book").trim());
    const f = bookFlow();
    st.book.setFlow(f);
    st.book.setLayout({ margin: marginPx(prefs.margin, phone()), gap: 6, maxInline: Math.round(size * 40), columns: columnCount(bookHost.getBoundingClientRect().width, f),
      css: st.bookCss({ size, lh: (LINES[prefs.line] || LINES.normal)[1], font, colors: bookColors(), justify: prefs.justify, hyphens: prefs.hyphens, origin: location.origin }) });
  }
  /** Bring the book's box to the top line, under the pinned bars (the page around it does not move after). */
  function placeBook() {
    const y = bookHost.getBoundingClientRect().top + window.scrollY - topLine();
    if (Math.abs(window.scrollY - y) > 1) window.scrollTo(0, Math.max(0, y));
  }
  async function openBook(seq) {
    const gen = ++st.bookGen;
    clear(status, h("p.read-loading", "Opening the book…"));
    let mod, view, figures, names;
    try {
      mod = await import("./bookview.js");
      figures = (await import("./bookfigures.js")).figures;
      names = (await import("./booknames.js").catch(() => null))?.names ?? null;
      view = await mod.createBookView({
        key: ctx.key(), host: bookHost, flow: bookFlow(),
        decorate: [figures, names].filter(Boolean), context: () => bookContext(),
        onMove: (s) => onBookMove(s),
        current: () => st.topSeq,
        onKey: (ev) => onKey(ev),
      });
    } catch (e) {
      if (gen === st.bookGen && st.active) showError(e, () => openBook(st.topSeq ?? seq));
      return;
    }
    if (gen !== st.bookGen || !st.active || st.mode !== "book") { view.destroy(); return; }
    st.book = view; st.bookCss = mod.bookCss;
    clear(status);
    layoutBook();
    placeBook();
    // A move made while it opened (a Book Orbit sync, the ruler) wins over the place it was asked to open at.
    const at = st.topSeq ?? seq;
    st.readFrom = at; st.reading = false;
    await view.open(at, readAt()[ctx.key()]);
    if (st.book !== view) return;
    refreshBook();
    if (st.topSeq !== at) { followBook(); return; }   // moved again while the page was found
    rememberAt(at, view.cfi());
  }
  /** The reader turned a page (or scrolled): the block on screen is the position, as the scroll's top block is. */
  function onBookMove(seq) {
    if (!st.active || st.mode !== "book") return;
    if (seq === st.topSeq) { rememberAt(seq, st.book?.cfi()); return; }
    st.topSeq = seq;
    st.reading = true;   // pages turned forward: what this move reveals is met in the pages on screen
    // Kept as the place to reopen only once the Reader takes the move: a refused one (Book Orbit's line, typed text
    // kept) goes back to the last page it took, not to the start of the paragraph.
    st.bookAt = { seq, cfi: st.book?.cfi() ?? null };
    commit(readP(seq)).then(() => { keepBookAt(); refreshBook(); });
    paintBar();
  }
  /** The page the pages show was taken by the Reader: remembered for a reload and a refused move. */
  function keepBookAt() {
    const at = st.bookAt;
    if (!at || st.mode !== "book" || at.seq !== st.topSeq || st.myP == null || Math.abs(ctx.p() - st.myP) > 1e-9) return;
    st.bookAt = null;
    rememberAt(at.seq, at.cfi);
  }
  /** The Reader moved by another way, or refused a page turn: the pages go to the block at its position. */
  function followBook() {
    const p = ctx.p();
    st.myP = p;
    const m = map();
    const seq = p >= 1 - 1e-12 ? totalBlocks() : m.seqAt(p);
    if (seq == null) return;
    st.topSeq = seq;
    st.reading = false;   // a jump or another move: what it reveals keeps its own place
    st.readFrom = seq;
    paintBar();
    st.bookAt = null;
    // The last page taken when it still holds this block (a refused page turn comes back to it), else the block's page.
    st.book?.open(seq, readAt()[ctx.key()]).then(() => { if (st.book && st.topSeq === seq) { rememberAt(seq, st.book.cfi()); refreshBook(); } });
  }
  const onBookResize = () => { if (st.mode === "book") { layoutBook(); } };
  // The reading area changes width without the window doing so (the entry pane opens): columns follow it.
  let bookFrame = 0;
  const bookRo = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    if (st.mode !== "book" || bookFrame) return;
    bookFrame = requestAnimationFrame(() => { bookFrame = 0; if (st.mode === "book") layoutBook(); });
  }) : null;
  const themeWatch = typeof MutationObserver === "function" ? new MutationObserver(() => { if (st.mode === "book") layoutBook(); }) : null;
  function activateBook(seq) {
    st.mode = "book";
    root.classList.add("is-book");
    bookColors();   // the page theme on the ground before the pages are there
    flow.hidden = true;
    bookHost.hidden = false;
    window.addEventListener("resize", onBookResize);
    bookRo?.observe(bookHost);
    themeWatch?.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    sizeBook();
    placeBook();
    openBook(seq);
  }
  function leaveBook() {
    st.bookGen++;
    st.book?.destroy();
    st.book = null;
    bookHost.replaceChildren();
    bookHost.hidden = true;
    flow.hidden = false;
    root.classList.remove("is-book");
    window.removeEventListener("resize", onBookResize);
    bookRo?.disconnect();
    themeWatch?.disconnect();
  }

  // ---- the Aa menu -------------------------------------------------------------------------------
  function prefsPanel() {
    const seg = (label, choices, k) => h("div.read-pref", h("span.read-pref-label", label),
      h("div.read-seg", { role: "group", "aria-label": label }, Object.entries(choices).map(([v, [text]]) =>
        h("button.read-seg-btn", { type: "button", "aria-pressed": String(prefs[k] === v), on: { click: (ev) => {
          setPref(k, v);
          ev.currentTarget.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === ev.currentTarget)));
        } } }, text))));
    const size = () => (SIZES.includes(prefs.size) ? prefs.size : phone() ? 17 : 18);
    const sizeOut = h("output.read-size-out", `${size()}px`);
    const step = (d) => { const n = Math.min(22, Math.max(15, size() + d)); setPref("size", n); sizeOut.textContent = `${n}px`; };
    const places = h("input#read-places", { type: "checkbox", checked: Boolean(prefs.places), on: { change: (ev) => setPref("places", ev.target.checked) } });
    const book = isBook();
    // Choosing Scroll or Book changes which rows apply: the menu is drawn again, focus kept on the choice made.
    const panel = h("div.read-prefs",
      h("div.read-pref", h("span.read-pref-label", "Reader"),
        h("div.read-seg", { role: "group", "aria-label": "Reader" }, Object.entries(READERS).map(([v, [text]]) =>
          h("button.read-seg-btn", { type: "button", "aria-pressed": String(prefs.reader === v || (v === "scroll" && !book)), on: { click: () => {
            setPref("reader", v);
            const next = prefsPanel();
            panel.replaceWith(next);
            placePrefs();
            [...next.querySelectorAll(".read-seg-btn")].find((x) => x.textContent === text)?.focus({ preventScroll: true });
          } } }, text)))),
      book ? seg("Book layout", FLOWS, "flow") : null,
      h("div.read-pref", h("span.read-pref-label", "Text size"), h("div.read-size",
        h("button.btn.quiet.read-size-btn", { type: "button", "aria-label": "Smaller text", on: { click: () => step(-1) } }, "A−"), sizeOut,
        h("button.btn.quiet.read-size-btn", { type: "button", "aria-label": "Larger text", on: { click: () => step(1) } }, "A+"))),
      book ? seg("Typeface", asChoices(BOOK_FONTS), "bfont") : seg("Typeface", { serif: ["Book serif"], sans: ["Manrope"] }, "font"),
      seg("Line spacing", LINES, "line"),
      book ? seg("Margins", asChoices(MARGINS), "margin") : seg("Width", WIDTHS, "width"),
      book ? switchPref("Justify text", "justify") : null,
      book ? switchPref("Hyphenation", "hyphens") : null,
      book ? themePref() : null,
      h("label.read-pref.read-check", { for: "read-places" }, places, h("span", "Light places and groups")),
      figuresPref(),
      book ? h("p.read-pref-note", "The book's own pages, a preview. Names and pictures come in as you read.") : null);
    return panel;
  }
  /** A labelled on/off row for a Book setting. */
  function switchPref(label, k) {
    const box = h("input", { type: "checkbox", role: "switch", checked: Boolean(prefs[k]), "aria-label": label, on: { change: (ev) => setPref(k, ev.target.checked) } });
    return h("label.read-pref.read-pref-switch", h("span.read-pref-label", label), box);
  }
  /** The page theme: swatches in the theme's own colours (the pages and the ground behind them, nothing else). */
  function themePref() {
    const label = "Page theme";
    return h("div.read-pref.read-pref-stack", h("span.read-pref-label", label),
      h("div.read-pref-themes", { role: "group", "aria-label": label }, themeChoices().map((v) =>
        h("button.read-theme", { type: "button", dataset: { bkTheme: v === "match" ? "" : v }, "aria-pressed": String(prefs.btheme === v), on: { click: (ev) => {
          setPref("btheme", v);
          ev.currentTarget.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === ev.currentTarget)));
        } } }, BOOK_THEMES[v]))));
  }
  /** "Pictures in the text": the label over its three choices (they are long, so they wrap rather than widen the menu). */
  function figuresPref() {
    const label = "Pictures in the text";
    const cur = figureMode(prefs.figures);
    return h("div.read-pref.read-pref-stack", h("span.read-pref-label", label),
      h("div.read-seg.read-seg-wide", { role: "group", "aria-label": label }, Object.entries(FIGURES).map(([v, [text]]) =>
        h("button.read-seg-btn", { type: "button", "aria-pressed": String(cur === v), on: { click: (ev) => {
          setPref("figures", v);
          ev.currentTarget.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === ev.currentTarget)));
        } } }, text))));
  }
  function openPrefs() {
    closeCard(false);
    if (phone()) { sheet({ title: "Text", content: prefsPanel() }); return; }
    if (st.prefsPop) { closePrefs(); return; }
    const pop = h("div.rd-card.pop.read-prefs-pop", { role: "dialog", "aria-label": "Text settings" },
      h("button.icon-btn.rd-card-close", { type: "button", "aria-label": "Close", title: "Close", on: { click: () => closePrefs(true) } }, icon("x")),
      h("h3.rd-card-name", { tabindex: "-1" }, "Text"), prefsPanel());
    root.append(pop);
    st.prefsPop = pop;
    aaBtn.setAttribute("aria-expanded", "true");
    placePrefs();
    pop.querySelector(".rd-card-name").focus({ preventScroll: true });
  }
  /** Above the Aa button, its right edge with the button's. */
  function placePrefs() {
    const pop = st.prefsPop;
    if (!pop) return;
    const b = aaBtn.getBoundingClientRect(), box = root.getBoundingClientRect();
    const w = Math.min(340, box.width - 16);
    pop.style.width = `${w}px`;
    pop.style.left = `${Math.max(8, b.right - box.left - w)}px`;
    pop.style.top = `${b.top - box.top - pop.offsetHeight - 8}px`;
  }
  function closePrefs(focus = false) {
    st.prefsPop?.remove(); st.prefsPop = null;
    aaBtn.setAttribute("aria-expanded", "false");
    if (focus) aaBtn.focus();
  }
  aaBtn.addEventListener("click", openPrefs);
  jumpBtn.addEventListener("click", () => { closeCard(false); closePrefs(); ctx.jump(); });
  const onPrefsDown = (ev) => { if (st.prefsPop && !st.prefsPop.contains(ev.target) && !aaBtn.contains(ev.target)) closePrefs(); };

  // ---- keys --------------------------------------------------------------------------------------
  function onKey(ev) {
    if (!st.active || ev.defaultPrevented || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    if (ev.key === "Escape") {
      if (st.prefsPop) { ev.preventDefault(); closePrefs(true); return; }
      if (st.card?.pop) { ev.preventDefault(); closeCard(true); return; }
      // Nothing else to close: Escape goes back to the tab Read was opened from.
      const t = ev.target;
      if (ctx.goBack && escapeGoesBack({ key: ev.key, active: st.active, defaultPrevented: ev.defaultPrevented, shiftKey: ev.shiftKey,
        cardOpen: Boolean(st.card), menuOpen: Boolean(st.prefsPop), dialogOpen: Boolean(document.querySelector("dialog[open]")),
        entryOpen: Boolean(ctx.entryOpen?.()), inField: Boolean(t?.closest?.("input, textarea, select, [contenteditable]")) })) {
        ev.preventDefault(); ctx.goBack();
      }
      return;
    }
    const t = ev.target;
    if (document.querySelector("dialog[open]") || t.closest?.("input, textarea, select, [contenteditable], .rd-card, .entry-pane, .read-bar")) return;
    if (st.mode === "book") {
      if (ev.key === " " && t.closest?.("button, a, [role='button'], summary")) return;
      // The arrows keep their meaning elsewhere in the Reader (the tabs, the steps): they turn pages only from the pages
      // themselves or with nothing focused.
      // A tap in the book's margins leaves focus on the tab panel around it: that is still "the pages".
      const onPage = t === document.body || t === document.documentElement || t.ownerDocument !== document || bookHost.contains(t) || t.matches?.(".rd-panel, main");
      const go = { PageDown: "next", PageUp: "prev", " ": ev.shiftKey ? "prev" : "next", ...(onPage && arrowTurns(ev.key, ev.shiftKey) ? { ArrowRight: "right", ArrowLeft: "left" } : {}) }[ev.key];
      if (!go || !st.book) return;
      ev.preventDefault();
      st.book[go]();
      return;
    }
    const page = Math.max(80, bottomLine() - topLine() - 48);
    const by = { PageDown: page, PageUp: -page, " ": ev.shiftKey ? -page : page }[ev.key];
    if (by == null) return;
    if (ev.key === " " && t.closest?.("button, a, [role='button'], summary")) return;
    ev.preventDefault();
    window.scrollBy({ top: by, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  }

  // ---- life cycle --------------------------------------------------------------------------------
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    // The column changed width (the entry pane opened, the window was resized): the block being read stays where it was.
    if (!st.active || st.topSeq == null) return;
    const b = chapterOfSeq(st.topSeq)?.blocks.find((x) => x.seq === st.topSeq);
    if (b && st.topY != null) { const d = b.el.getBoundingClientRect().top - st.topY; if (Math.abs(d) > 0.5) scrollPageBy(d); }
    placeCard();
  }) : null;
  /** The position to open at, put just inside the remembered block quietly when the address rounded it (readP). */
  function startAt() {
    const seq = startSeq();
    st.topSeq = seq; st.myP = ctx.p();
    // The remembered block, when the address rounded the position into the block before it: the position is put just
    // inside that block (readP: a millionth in, or its start at Book Orbit's line) quietly, not a move by hand, so a Book
    // Orbit sync still applies.
    const exact = seq < totalBlocks() ? readP(seq) : 1;
    const line = ctx.line();
    if (map().seqAt(ctx.p()) !== seq && seq < totalBlocks() && Math.abs(exact - ctx.p()) < 0.0011 && (line == null || exact <= line + 1e-9)) { st.myP = exact; queueMicrotask(() => { const l = ctx.line(); if (st.active && st.myP === exact && (l == null || exact <= l + 1e-9)) ctx.settle(exact); }); }
    return seq;
  }
  function activate() {
    st.active = true;
    st.appbar = document.getElementById("appbar-title")?.textContent ?? null;
    document.documentElement.classList.add("lk-reading");
    if (isBook()) {
      document.addEventListener("keydown", onKey);
      document.addEventListener("pointerdown", onPrefsDown, true);
      applyPrefs();
      activateBook(startAt());
      paintBar();
      paintBack();
      return;
    }
    st.mode = "scroll";
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("scrollend", onScrollEnd);
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", endTraverse);
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDocDown, true);
    document.addEventListener("pointerdown", onPrefsDown, true);
    ro?.observe(flow);
    applyPrefs();
    st.lightKey = null; st.lastView = null;
    relight();
    const seq = startAt();
    const loaded = chapterOfSeq(seq);
    st.reading = false;   // what is shown on coming back goes one paragraph after its anchor
    if (loaded) { requestAnimationFrame(() => { if (st.active) {
      // The pictures as they are now (the position may have moved on another tab), before the text is put in place.
      paintDividers(); for (const c of st.chapters) paintPlates(c); paintFigures();
      scrollToSeq(seq); maybeLoadMore();
    } }); }
    else openAt(seq);
    paintBar();
    paintBack();
  }
  function leave({ keepMenu = false } = {}) {
    if (!st.active) return;
    st.active = false;
    if (st.mode === "book") leaveBook();
    st.mode = null;
    clearTimeout(st.timer); st.timer = 0;
    closeCard(false); if (!keepMenu) closePrefs();
    document.documentElement.classList.remove("lk-reading");
    window.removeEventListener("scroll", onScroll);
    window.removeEventListener("scrollend", onScrollEnd);
    window.removeEventListener("popstate", onPop);
    window.removeEventListener("hashchange", endTraverse);
    st.traversing = false; clearTimeout(st.travTimer); st.travTimer = 0;
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("pointerdown", onDocDown, true);
    document.removeEventListener("pointerdown", onPrefsDown, true);
    ro?.disconnect();
    setAppbarTitle(null);
  }

  return {
    root,
    /** Called on every Reader repaint while the Read tab is chosen. The text is never rebuilt: only what changed is. */
    mount: timed("mount", function (host) {
      for (const n of [...host.childNodes]) if (n !== root) n.remove();
      if (root.parentNode !== host) host.append(root);
      if (!st.active) { activate(); return; }
      if (st.mode === "book") {
        if (st.myP != null && Math.abs(ctx.p() - st.myP) > 1e-9 && !st.moving) followBook();
        else keepBookAt();
        refreshBook();
        paintBar();
        paintBack();
        return;
      }
      if (st.myP != null && Math.abs(ctx.p() - st.myP) > 1e-9 && !st.moving) follow();
      relight();
      paintDividers();
      for (const c of st.chapters) paintPlates(c);
      paintFigures();
      refreshCard();
      paintBar();
      paintBack();
    }),
    /** The reading area changed width (the companion pane): the pages go back to the block being read, quietly. */
    refit() { if (st.mode === "book" && st.book && st.topSeq != null) st.book.relayout(); },
    /** Another tab was chosen. */
    leave,
    /** Another index was opened: nothing loaded for the last one stays. */
    reset() {
      leave();
      st.gen++;
      st.chapters = []; st.plateKey = new Map(); st.lightKey = null; st.lastView = null; st.topSeq = null; st.myP = null; st.ords = null;
      st.figs = new Map(); st.spots = new Map(); st.figBoxes = new Map(); st.figList = []; st.reading = false; st.revealed = new Map(); st.arrive = new Map(); st.readFrom = null;
      clear(flow); clear(status);
    },
    dispose() { this.reset(); root.remove(); },
    /** The Reader is opening index `key` on the Read tab: in the Book view its EPUB, spine, engine and zip index are
     *  fetched now, beside the index, so the first page is not waiting for them. */
    prefetch(key) {
      if (!isBook()) return;
      import("./bookview.js").then((m) => m.prefetch(key)).catch(() => {});
    },
  };
}

