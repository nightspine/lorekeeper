// Pictures and placeholders inside the Book view's pages (a decorator for createBookView's `decorate`, see bookview.js).
//
// Which figures exist, their order and the block each follows are decided by read.js from the gated view alone (keymoments.js,
// the same rules as the Scroll reader): `ctx.figures()` returns the items of the position's view. This file only places
// them in a page and builds their nodes. A figure goes into a section that is not on screen after its target block, and
// into the section on screen only where the page being read keeps its first block (below). A figure keeps its place for
// the session once placed.
//
// The page on screen also gets the key moments of the screen frontier F (`ctx.screenFigures(F)`): the view gated at the end
// of the last block whose end is on screen (`ctx.screenFrontier(doc)`), F at or past the position. Each goes right after its
// anchor's block, and only while that block ends on the page on screen (`ctx.endOf(doc, seq)`: "before", "on" or "after"
// the page). They are placed one at a time in reading order and each anchor is measured again after the ones before it went
// in: a figure only pushes what follows it, so an anchor placed stays on the page, and nothing whose anchor ends past the
// page is ever in the document (its caption, its count, its existence). One that a re-layout pushed off the page goes.
//
// The invariant: a figure goes only inside its own chapter (`own`, the chapter holding the anchor of what it shows), never
// in another one, whatever the timing; one whose chapter is behind the reader stays there.
//
// The rules (`resolveSpot`) are dependency-free so Node tests them (tests/js/run_bookfigures.mjs); the node building uses
// only createElement/textContent in the page's own document, never innerHTML.

const finite = (x) => typeof x === "number" && Number.isFinite(x);

/** Whether `own` is a chapter span [first, last] of blocks. */
const span = (own) => Array.isArray(own) && finite(own[0]) && finite(own[1]) && own[0] <= own[1];
/** Whether block `seq` lies in the span `own`. */
export const inOwn = (seq, own) => span(own) && finite(seq) && seq >= own[0] && seq <= own[1];

/**
 * The block a figure goes after, or null while it must wait. Never a block outside `own`, the chapter that holds the anchor
 * of what the figure shows (figureplan.js): whatever the timing, a figure goes only in its own chapter, and one whose
 * chapter is behind the reader stays there (the reader meets it going back).
 *   target    the block it would follow by Scroll's rule (at or after its anchor, inside `own`)
 *   own       [first, last]: the blocks of its own chapter (required: without it, nothing is placed)
 *   kept      the place it already has in this session (wins when given and inside `own`)
 *   displayed whether this page's section is the one on screen
 *   later     the seqs of the section's blocks that start on a later page than the one on screen, in order (displayed only)
 *   onPage    the target block ends on the page on screen (displayed only): the figure goes right after it; only what
 *             follows it on the page moves, never the page's first block
 * A section can hold several chapters, so on the page on screen a figure goes at the first block of a later page only when
 * that block is still in its chapter; else it waits (the page being read never re-lays out under the reader).
 */
export function resolveSpot({ target, own, kept = null, displayed = false, later = [], onPage = false }) {
  if (!span(own)) return null;
  if (finite(kept)) return inOwn(kept, own) ? kept : null;
  if (!inOwn(target, own)) return null;
  if (!displayed) return target;
  if (onPage) return target;
  // On screen: the target itself when it already starts on a later page (it is then below the page), else the first block
  // that does, after the target, while that block is still in the figure's chapter. None: wait (the next page turn tries again).
  if (later.includes(target)) return target;
  const next = later.find((s) => s > target);
  return inOwn(next, own) ? next : null;
}

/** The block element to insert after: the block itself, lifted out of a list or table it sits in. */
const CONTAINERS = new Set(["ul", "ol", "dl", "table", "tbody", "thead", "tfoot", "tr", "li", "dd", "dt"]);
export function insertionPoint(block) {
  let at = block;
  while (at.parentNode && at.parentNode.nodeType === 1 && CONTAINERS.has(String(at.parentNode.localName || "").toLowerCase())) at = at.parentNode;
  return at;
}

const stores = new WeakMap();   // document -> { spots: Map(id -> seq), boxes: Map(seq -> el), figs: Map(id -> { el, sig, seq }) }
const kept = new Map();         // id -> seq, for the session (a section reloaded gets the same places)
let keptFor = null;

function storeOf(doc) {
  let s = stores.get(doc);
  if (!s) { s = { boxes: new Map(), figs: new Map() }; stores.set(doc, s); }
  return s;
}

function el(doc, tag, cls, text) {
  const e = doc.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

/** The absolute URL of an app path (the page is a blob: document, so a relative one would not resolve). */
function absolute(src) {
  try { return new URL(src, globalThis.location?.href).href; } catch { return null; }
}

function pictureBox(doc, item, i, open) {
  const p = item.pics[i];
  const src = absolute(p.src);
  const btn = el(doc, "button", "lk-fig-pic");
  btn.type = "button";
  btn.style.aspectRatio = p.aspect || "16 / 9";
  btn.setAttribute("aria-label", `Open the picture: ${item.alt || item.caption || ""}`.trim());
  if (src) {
    const img = el(doc, "img", "lk-fig-img");
    img.setAttribute("src", src);
    img.setAttribute("alt", item.alt || "");
    img.setAttribute("loading", "lazy");
    img.setAttribute("decoding", "async");
    img.setAttribute("draggable", "false");
    // A file that fails to load leaves nothing.
    // Only this picture goes; the figure goes when none of its pictures is left.
    img.addEventListener("error", () => {
      btn.hidden = true;
      const f = btn.closest(".lk-fig");
      if (f && ![...f.querySelectorAll(".lk-fig-pic")].some((b) => !b.hidden)) f.hidden = true;
    });
    btn.appendChild(img);
  }
  btn.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); open(i); });
  return btn;
}

/** The node for one item, in the page's document. Opening and drawing are the Reader's (outside the frame). */
export function buildFigure(doc, item) {
  const open = (i) => item.open?.(i);
  if (item.pics?.length) {
    const fig = el(doc, "figure", `lk-fig lk-fig-${item.variant || "moment"}`);
    fig.setAttribute("data-lk-fig", item.id);
    if (item.label) fig.appendChild(el(doc, "span", "lk-fig-label", item.label));
    if (item.pics.length === 1 || item.variant !== "plate") fig.appendChild(pictureBox(doc, item, item.pics.length - 1, open));
    else {
      const row = el(doc, "div", "lk-fig-row");
      for (let i = 0; i < Math.min(3, item.pics.length); i++) row.appendChild(pictureBox(doc, item, i, open));
      fig.appendChild(row);
      if (item.pics.length > 3) {
        const more = el(doc, "button", "lk-fig-more", `${item.pics.length - 3} more`);
        more.type = "button";
        more.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); open(3); });
        fig.appendChild(more);
      }
    }
    // One quiet line for a plate anchored past its own chapter: "From <chapter>." in the caption's own look, no title above it.
    const from = /^From /.test(item.note || "");
    if (from) fig.appendChild(el(doc, "figcaption", "lk-fig-cap", item.note));
    else {
      if (item.caption) fig.appendChild(el(doc, "figcaption", "lk-fig-cap", item.caption));
      if (item.note) fig.appendChild(el(doc, "span", "lk-fig-note", item.note));
    }
    return fig;
  }
  const box = el(doc, "div", "lk-fig lk-fig-empty");
  box.setAttribute("data-lk-fig", item.id);
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", "A key moment with no picture yet");
  box.appendChild(el(doc, "span", "lk-fig-icon", "✦")).setAttribute("aria-hidden", "true");
  const sum = el(doc, "p", "lk-fig-sum", item.summary || "");
  box.appendChild(sum);
  const b = el(doc, "button", "lk-fig-draw", "Draw this moment");
  b.type = "button";
  b.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); item.draw?.(); });
  box.appendChild(b);
  return box;
}

const sigOf = (it) => `${it.variant}|${(it.pics || []).map((p) => p.id).join(",")}|${it.summary || ""}|${it.caption || ""}|${it.note || ""}|${it.label || ""}`;

/** The style rules for the figures, once per page document. A placeholder's caption needs about 11em beside its button: on a
 *  narrow page (a phone) the button goes on its own line under the caption, which then has the card's width. The page is the
 *  book's own document, so this is by width, not by the app's media queries. */
const CSS = `
.lk-figs { break-inside: avoid; margin: 1.2em 0; text-indent: 0; text-align: start; }
.lk-fig { margin: 0 0 1em; padding: 0; break-inside: avoid; text-indent: 0; }
.lk-fig[hidden] { display: none; }
.lk-fig-pic { display: block; width: 100%; max-height: 70vh; padding: 0; margin: 0; border: 0; background: rgba(127,127,127,.15); cursor: pointer; overflow: hidden; border-radius: 6px; }
.lk-fig-img { display: block; width: 100%; height: 100%; object-fit: cover; }
.lk-fig-row { display: flex; gap: 8px; }
.lk-fig-row .lk-fig-pic { flex: 1 1 0; min-width: 0; }
.lk-fig-comic .lk-fig-pic { aspect-ratio: 4 / 3 !important; }
.lk-fig-cap, .lk-fig-note, .lk-fig-label { display: block; margin: .4em 0 0; font-size: .82em; line-height: 1.4; opacity: .75; font-family: inherit; }
.lk-fig-empty { display: flex; flex-wrap: wrap; align-items: center; gap: .6em .7em; padding: .8em 1em; border: 1px dashed currentColor; border-color: rgba(127,127,127,.5); border-radius: 6px; }
.lk-fig-icon { flex: none; opacity: .7; }
.lk-fig-sum { flex: 1 1 11em; min-width: 0; margin: 0; font-size: .85em; line-height: 1.4; text-indent: 0; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.lk-fig-more { min-height: 44px; padding: 0 4px; font: inherit; font-size: .85em; color: inherit; background: none; border: 0; text-decoration: underline; cursor: pointer; }
.lk-fig-draw { flex: none; min-height: 44px; padding: 0 14px; font: inherit; font-size: .85em; color: inherit; background: transparent; border: 1px solid rgba(127,127,127,.6); border-radius: 12px; cursor: pointer; }
`;
function sheetFor(doc) {
  if (doc.getElementById("lk-bookfigures")) return;
  const st = doc.createElement("style");
  st.id = "lk-bookfigures";
  st.textContent = CSS;
  (doc.head || doc.documentElement).appendChild(st);
}

/** Take every figure out of a page (the decorator's `clear`). */
export function clear(doc) {
  const s = stores.get(doc);
  if (!s) return;
  for (const b of s.boxes.values()) b.remove();
  s.boxes.clear(); s.figs.clear();
}

/**
 * Put the figures into one section's page. `ctx.figures()` gives the items of the position's view ({ id, seq (target
 * block), anchor, own, variant, pics, summary, caption, note, label, alt, open(i), draw() }); `ctx.laterSeqs(doc)` the
 * blocks starting on a later page when this section is the one on screen, else null; for that section `ctx.screenFrontier`,
 * `ctx.screenFigures` and `ctx.endOf` give the key moments of the page on screen (above). Returns whether anything in the
 * document changed.
 */
export function apply(doc, section, ctx) {
  const s = storeOf(doc);
  const items = typeof ctx.figures === "function" ? ctx.figures() : [];
  if (keptFor !== ctx.session) { kept.clear(); keptFor = ctx.session; }
  const lo = section.first, hi = section.first + section.count;
  const here = (q) => finite(q) && q >= lo && q < hi;
  const blockOf = (seq) => doc.querySelector(`[data-lk-seq="${seq}"]`);
  const later = ctx.laterSeqs?.(doc) ?? null;
  const displayed = Boolean(later);
  const endOf = (seq) => (displayed && typeof ctx.endOf === "function" ? ctx.endOf(doc, seq) : null);
  // The key moments of the page on screen that the position's view does not hold yet (their anchor is on this page).
  const known = new Set(items.map((i) => i.id));
  let ahead = [];
  if (displayed && typeof ctx.screenFigures === "function" && typeof ctx.screenFrontier === "function") {
    const f = ctx.screenFrontier(doc);
    if (finite(f)) ahead = (ctx.screenFigures(f) || []).filter((it) => !known.has(it.id) && it.variant === "moment" && finite(it.anchor)
      && it.anchor <= f && here(it.anchor) && inOwn(it.anchor, it.own)).sort((a, b) => a.anchor - b.anchor);
  }
  const want = new Map();
  for (const it of items) {
    const spot = resolveSpot({ target: it.seq, own: it.own, kept: kept.get(it.id), displayed, later: later || [],
      onPage: displayed && it.variant === "moment" && endOf(it.seq) === "on" });
    // The invariant again, at the last step: nothing goes in a block outside the figure's own chapter.
    if (!inOwn(spot, it.own) || !here(spot) || !blockOf(spot)) continue;
    kept.set(it.id, spot);
    want.set(it.id, { it, spot });
  }
  // Moments of the page already placed stay while their anchor still ends on this page (or before it).
  for (const it of ahead) {
    const at = kept.get(it.id);
    if (at === it.anchor && s.figs.has(it.id) && endOf(it.anchor) !== "after") want.set(it.id, { it, spot: at });
  }
  let changed = false;
  // Figures no longer wanted here go (and forget their place when no section shows them any more).
  for (const [id, f] of s.figs) if (!want.has(id)) { f.el.remove(); s.figs.delete(id); changed = true; }
  const alive = new Set([...items.map((i) => i.id), ...[...want.keys()]]);
  for (const id of [...kept.keys()]) if (!alive.has(id)) kept.delete(id);
  const groups = new Map();
  for (const w of want.values()) { if (!groups.has(w.spot)) groups.set(w.spot, []); groups.get(w.spot).push(w); }
  // One place's box: built or updated, after its block.
  const put = (spot, list) => {
    let box = s.boxes.get(spot);
    if (!box) {
      box = doc.createElement("div");
      box.className = "lk-figs";
      box.setAttribute("data-lk-after", String(spot));
      s.boxes.set(spot, box);
    }
    const nodes = list.map(({ it }) => {
      const sig = sigOf(it);
      let f = s.figs.get(it.id);
      if (!f || f.sig !== sig) { f = { el: buildFigure(doc, it), sig }; s.figs.set(it.id, f); }
      return f.el;
    });
    const same = box.isConnected && box.children.length === nodes.length && nodes.every((n, i) => box.children[i] === n);
    if (same) return false;
    sheetFor(doc);
    const at = insertionPoint(blockOf(spot));
    if (!box.isConnected || box.previousSibling !== at) at.after(box);
    box.replaceChildren(...nodes);
    return true;
  };
  // Order by place, so a figure goes in before the ones that follow it.
  for (const spot of [...groups.keys()].sort((a, b) => a - b)) if (put(spot, groups.get(spot))) changed = true;
  // The page's own moments not placed yet: one at a time, each anchor measured after the ones before it went in.
  for (const it of ahead) {
    if (want.has(it.id)) continue;
    if (endOf(it.anchor) !== "on" || !blockOf(it.anchor)) break;   // the rest end on a later page
    kept.set(it.id, it.anchor);
    want.set(it.id, { it, spot: it.anchor });
    if (!groups.has(it.anchor)) groups.set(it.anchor, []);
    groups.get(it.anchor).push({ it, spot: it.anchor });
    if (put(it.anchor, groups.get(it.anchor))) changed = true;
  }
  for (const [seq, b] of s.boxes) if (!groups.has(seq)) { b.remove(); s.boxes.delete(seq); changed = true; }
  return changed;
}

export const figures = { apply, clear };
