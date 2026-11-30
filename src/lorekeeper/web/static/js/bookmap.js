// The Book view's mapping rules (bookview.js), tested by tests/js/run_bookmap.mjs. Its one import, keymoments.js, has
// no dependency either, so it runs in Node.
//
// foliate-js renders the EPUB one spine item (section) at a time. The server's `/book/spine` says which seqs each item
// holds (`first..first+count-1`, the same parse the Read tab and the index use). A section is *mapped* when our block
// parse of the document foliate loaded finds exactly `count` blocks; then block i carries seq `first + i`. Otherwise the
// section is unmapped and positions inside it come from foliate's fraction through the section, never from a guess.
//
// Out (what is on screen → a seq, finished mode: the blocks before it are read, it is not):
// - paginated: the first block whose start is on the current page; when no block starts on it, the block the page
//   begins inside; when the page holds no block at all, the next block after it (everything before it is read);
// - scrolled: the block under the top line (the one the visible text begins inside), else the first one below it.
// In (a seq → where foliate goes): the spine item that holds the seq and the element tagged with it, or the fraction of
// the item for an unmapped one, so the page shown starts with that block or contains it.

import { positionAt } from "./keymoments.js";

/** Where each spine item's seqs start: `first` when it has blocks, else the seq that comes next (the count of every block
 *  before it), so an item with no blocks (a cover, a non-linear note) sits between its neighbours. */
export function spineStarts(items) {
  const out = [];
  let at = 0;
  for (const it of items || []) {
    const n = Number.isInteger(it?.count) && it.count > 0 ? it.count : 0;
    const first = n && Number.isInteger(it.first) ? it.first : at;
    out.push(first);
    at = first + n;
  }
  return out;
}

/**
 * Whether a loaded section's blocks agree with the server, and the seqs to tag them with.
 * @param {number} found  how many blocks our parse found in the document foliate loaded
 * @param {{count:number, first:number|null, href?:string}} item  the server's spine item for this section
 * @param {string} [href]  the section's path in the zip as foliate names it (checked when both are given)
 * @returns {{mapped: boolean, seqs: number[], reason?: string}}
 */
export function tagSeqs(found, item, href = null) {
  if (!item) return { mapped: false, seqs: [], reason: "no spine item" };
  if (href != null && item.href != null && href !== item.href) return { mapped: false, seqs: [], reason: `href ${href} is not ${item.href}` };
  const count = Number.isInteger(item.count) ? item.count : 0;
  if (found !== count) return { mapped: false, seqs: [], reason: `found ${found} blocks, the server has ${count}` };
  if (!count) return { mapped: true, seqs: [] };
  if (!Number.isInteger(item.first)) return { mapped: false, seqs: [], reason: "no first seq" };
  return { mapped: true, seqs: Array.from({ length: count }, (_, i) => item.first + i) };
}

/**
 * The seq being read in a mapped section, from where each tagged block starts relative to what is on screen.
 * @param {{seq:number, at:-1|0|1, holds:boolean}[]} blocks  in document order; `at` is where the block's first character
 *   lies against the visible range (-1 before it, 0 on screen, 1 after it); `holds` is true for the block the visible
 *   text begins inside
 * @param {"paginated"|"scrolled"} flow
 * @param {number} after  the seq after this section's last block (what is read once the whole section is)
 * @returns {number}
 */
export function seqOnScreen(blocks, flow, after) {
  const list = Array.isArray(blocks) ? blocks : [];
  const starts = list.find((b) => b.at === 0);
  const holder = list.find((b) => b.holds);
  const below = list.find((b) => b.at === 1);
  const pick = flow === "scrolled" ? holder || starts || below : starts || holder || below;
  return pick ? pick.seq : after;
}

/**
 * The seq being read in an unmapped section: the block at that fraction through the section's own seqs (rounded down,
 * so the block on screen is never counted as read).
 * @param {number} fraction  foliate's fraction through the section, 0..1
 * @param {number} first  the section's first seq (spineStarts)
 * @param {number} count  its block count
 */
export function seqAtFraction(fraction, first, count) {
  if (!(count > 0)) return first;
  const f = Number.isFinite(fraction) ? Math.min(1, Math.max(0, fraction)) : 0;
  return first + Math.min(count - 1, Math.floor(f * count));
}

/**
 * Where to send foliate for `seq`: the spine item holding it, with the seq to look for (a mapped section) and the
 * fraction to fall back on (an unmapped one). At or past the end of the book: the last item with blocks, at its end.
 * @returns {{index:number, seq:number|null, fraction:number}|null}  null without any block
 */
export function targetFor(seq, items, total) {
  const starts = spineStarts(items);
  const counts = (items || []).map((it) => (Number.isInteger(it?.count) && it.count > 0 ? it.count : 0));
  if (!Number.isInteger(seq) || seq < 0) seq = 0;
  if (seq >= total) {
    for (let i = counts.length - 1; i >= 0; i--) if (counts[i]) return { index: i, seq: null, fraction: 1 };
    return null;
  }
  for (let i = 0; i < counts.length; i++) {
    if (counts[i] && starts[i] <= seq && seq < starts[i] + counts[i]) return { index: i, seq, fraction: (seq - starts[i]) / counts[i] };
  }
  return null;
}

/** The spine item index holding `seq` (-1 when none does). */
export function itemOf(seq, items) {
  const starts = spineStarts(items);
  return (items || []).findIndex((it, i) => it?.count > 0 && starts[i] <= seq && seq < starts[i] + it.count);
}

/**
 * The Reader's position when block `seq` is the one being read (keymoments.positionAt, as the Read tab commits it): just
 * inside it (a millionth of the book, or half the block when that is less), so the blocks before it count as read and
 * it does not; 0 at the first block, 1 past the last. At Book Orbit's spoiler line (`line`), a position that would cross it stays at the block's start instead, and
 * `asks` says whether the move still lies past the line (the Reader then asks before moving).
 * @returns {{p:number, asks:boolean}}
 */
export function positionFor(seq, total, start, end, line = null) {
  const p = positionAt(seq, total, start, end, line);
  return { p, asks: Number.isFinite(line) && p > line + 1e-9 };
}

/** Whether a relocation foliate reports is the reader moving (to be committed), or the view's own doing (a navigation
 *  this view asked for, a re-layout keeping its anchor), which must never come back as a second move. */
export function readerMoved(reason, ours) {
  if (ours) return false;
  return reason !== "anchor" && reason !== "selection";
}

/** Which way a tap at `x` across a page of width `w` turns it: -1 the left third, 1 the right third, 0 the middle. */
export function tapTurn(x, w, rtl = false) {
  if (!(w > 0)) return 0;
  const d = x < w / 3 ? -1 : x > (2 * w) / 3 ? 1 : 0;
  return rtl ? -d : d;
}

/** A saved place `{seq, p, cfi}` is used to reopen at the same page only while it names the block the Reader's position
 *  is in (the address rounds the position to a tenth of a percent). */
export function savedCfi(saved, seq) {
  return saved && saved.seq === seq && typeof saved.cfi === "string" && saved.cfi.startsWith("epubcfi(") ? saved.cfi : null;
}
