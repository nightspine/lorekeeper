// Key moments: which events of the book being read get a figure in the Read tab's text. Dependency-free, so Node tests it
// (tests/js/run_keymoments.mjs).
//
// The input is only what the gated view shows at the position (SPEC §7.4): an event past the position is never given, so
// nothing here can count, mark or place it. A chapter's key moments are worked out from its visible events alone, so a
// key moment never depends on an event the reader has not reached.
//
// The rule: every turning point (`kind: "turn"`) of the book being read is a key moment, with no cap and no gap, so each
// turning point the Timeline lists has its place in the text. A chapter with no turning point has no key moment and no
// placeholder (plain events are not offered for drawing here; the Timeline's own button still draws them).
// - the chapter's first turning point is its `main` one;
// - an event with a visible picture always shows it, key or not (a plain or small moment too: the picture exists);
// - a small moment never gets a placeholder.

const finite = (x) => typeof x === "number" && Number.isFinite(x);

/** Reading order: the anchor ordinal, then the anchor's block, then the order the events were given in (deterministic). */
function ordered(events) {
  return events.map((ev, i) => ({ ev, i })).sort((a, b) =>
    (a.ev.ord - b.ev.ord) || (a.ev.seq - b.ev.seq) || (a.i - b.i)).map((x) => x.ev);
}

/**
 * The key moments of the given events: [{ id, chapter, main }] in reading order.
 * events: [{ id, kind, entities, ord, seq, chapter }]: `ord` the anchor's ordinal, `seq` the block it resolves to,
 * `chapter` any key of the chapter it happens in (null or undefined: not placed in a chapter, never key).
 */
export function keyMoments(events) {
  const seen = new Set(), out = [];
  for (const ev of ordered(Array.isArray(events) ? events : [])) {
    if (!ev || typeof ev.id !== "string" || ev.kind !== "turn" || ev.chapter == null || !finite(ev.ord) || !finite(ev.seq) || seen.has(ev.id)) continue;
    seen.add(ev.id);
    out.push({ id: ev.id, chapter: ev.chapter, main: !out.some((k) => k.chapter === ev.chapter) });
  }
  return out;
}

/**
 * The figures of the text: [{ id, chapter, seq, ord, key, main, pictured }] in reading order, one per event shown.
 * - pictured: a Set of event ids with a visible picture (always shown);
 * - placeholders: whether key moments with no picture are shown as placeholders ("Pictures only" says no);
 * - picturesOn: the Reader's Pictures switch; off, nothing at all is shown (no picture, and no placeholder standing in
 *   for a picture that is only hidden).
 */
export function inlineMoments(events, { pictured = new Set(), placeholders = true, picturesOn = true } = {}) {
  if (!picturesOn) return [];
  const list = (Array.isArray(events) ? events : []).filter((ev) => ev && typeof ev.id === "string" && finite(ev.ord) && finite(ev.seq));
  const keys = new Map(keyMoments(list).map((k) => [k.id, k]));
  const out = [];
  for (const ev of ordered(list)) {
    const k = keys.get(ev.id);
    const pic = pictured.has(ev.id);
    if (!pic) {
      if (!k || !placeholders || ev.kind === "minor") continue;
    }
    out.push({ id: ev.id, chapter: ev.chapter ?? null, seq: ev.seq, ord: ev.ord, key: Boolean(k), main: Boolean(k?.main), pictured: pic });
  }
  // One figure per event (an id given twice is one event).
  const seen = new Set();
  return out.filter((x) => (seen.has(x.id) ? false : (seen.add(x.id), true)));
}

/**
 * Where a figure goes: the seq of the block it goes after, or END (its chapter's end, where the plates go).
 * anchorSeq: the block the event's anchor resolves to; belowSeq: the first loaded block at or after the anchor whose
 * bottom lies at or below the bottom of the reading viewport (null when none does: the loaded text ends on screen);
 * lastSeq: the last loaded block; nextSeq: the loaded block right after the anchor in the same chapter (null: the anchor
 * is the chapter's last block); whileReading: the figure became visible because the reader scrolled past its anchor.
 * Revealed while reading, it goes at the first paragraph boundary after its anchor that is below the screen, so the
 * reader meets it next and the text never jumps. Otherwise (at load, after a jump) after the paragraph that follows its
 * anchor: the position is the top block, so a figure right after the anchor would leave as soon as it came fully into
 * view (the anchor crossing the top line moves the position back before it); one paragraph further down the picture
 * and that paragraph can be on screen while the anchor is still above the line.
 */
export const END = "end";
export function figureSpot(anchorSeq, belowSeq, whileReading, lastSeq = null, nextSeq = null) {
  if (!finite(anchorSeq)) return null;
  if (!whileReading) return finite(nextSeq) ? nextSeq : END;
  if (finite(belowSeq)) return Math.max(anchorSeq, belowSeq);
  return finite(lastSeq) ? Math.max(anchorSeq, lastSeq) : anchorSeq;
}

/**
 * Where a key-moment figure goes in the Read tab's text, inside its own chapter only: the seq of a block of that chapter,
 * END (that chapter's end), or null while it must wait (or when the anchor is not in the chapter's loaded blocks).
 *   anchorSeq  the block the event's anchor resolves to
 *   chapter    { firstSeq, lastSeq, seqs, complete }: the chapter holding the anchor, the seqs of its blocks in the page
 *              (in order) and whether the whole chapter is in the page
 *   reading    the reader's last scroll revealed it (revealedByMove)
 *   below      the first block in the page whose bottom is below the screen (firstBelow), or null
 * The rule is figureSpot's; `below` counts only inside the chapter (below the screen may lie in the next one), and the
 * answer is checked against the chapter, so no figure ever goes in another chapter whatever the timing.
 */
export function scrollSpot(anchorSeq, chapter, { reading = false, below = null } = {}) {
  const seqs = Array.isArray(chapter?.seqs) ? chapter.seqs : [];
  const inC = (q) => finite(q) && q >= chapter.firstSeq && q <= chapter.lastSeq && seqs.includes(q);
  const i = seqs.indexOf(anchorSeq);
  if (!inC(anchorSeq) || i < 0) return null;
  const next = i + 1 < seqs.length ? seqs[i + 1] : null;
  if (!reading && next == null && !chapter.complete) return null;   // the block after it is still to come
  const spot = figureSpot(anchorSeq, reading && inC(below) ? below : null, reading, seqs.at(-1), next);
  return spot === END || inC(spot) ? spot : null;
}

/**
 * Where a chapter plate anchored past its own chapter (chapters.js plateSpot "after") goes in the Read tab's text, given
 * `seqs`, the blocks of the chapter holding its anchor that are in the page, in order, and `complete`, whether the whole
 * chapter is in the page. After the block that follows the anchor (right after the anchor the plate would leave as soon
 * as it came fully into view, as figureSpot explains), or END when the anchor is the chapter's last block; null while
 * the anchor or the block after it is still to come.
 */
export function plateAfter(anchorSeq, seqs, complete) {
  if (!finite(anchorSeq) || !Array.isArray(seqs)) return null;
  const i = seqs.indexOf(anchorSeq);
  if (i < 0) return null;
  if (i + 1 < seqs.length) return seqs[i + 1];
  return complete ? END : null;
}

/**
 * Whether the reader's own scroll revealed the event whose anchor is block `seq`: the last move was the reader scrolling on
 * (`reading`) and the anchor lies at or past `from`, the block the position was in when that move began (the last paint
 * before it). Decided afresh from the move alone, never from what happened earlier in the session: a figure planned again
 * later (a setting changed, a picture arriving, the chapter put back in the page) for an event read long ago goes after
 * its passage, not below the screen; one the last move revealed still goes below the screen, also when its picture arrives
 * a moment after the scroll.
 */
export function revealedByMove(seq, { reading = false, from = null } = {}) {
  return Boolean(reading) && finite(from) && finite(seq) && seq >= from;
}

/**
 * The Read tab's position when block `seq` is at the top (finished mode: the block itself is not read).
 * seq: the top block; total: the number of blocks; start, end: the block's start and end as fractions of the book;
 * line: the spoiler line a move may not pass without asking (Book Orbit's position, a block's start), or null.
 * Just inside the block, a millionth of the book in and at most half the block, never at its very start: the start is the
 * previous block's end, and the server is sent the position rounded down to 6 decimals, which would put it back before
 * that block's anchors, so the server would hold back a picture the view here already shows. Nothing in the block counts
 * as read: its anchors are revealed at its end. 0 at the first block, 1 only past the last, and the block's start when
 * the step in would cross the spoiler line (reaching the line's own block must not ask).
 */
export function positionAt(seq, total, start, end, line = null) {
  if (seq >= total) return 1;
  if (seq <= 0) return 0;
  const r = Math.min(start + 1e-6, start + (end - start) / 2);
  return finite(line) && start <= line + 1e-9 && r > line + 1e-9 ? start : r;
}

const SHAPES = { landscape: [16, 9], portrait: [3, 4], square: [1, 1] };
/** A picture record's box as "w / h" for CSS aspect-ratio: its own width and height, else its shape's, else landscape. */
export function figureAspect(rec) {
  const w = rec?.width, h = rec?.height;
  if (finite(w) && finite(h) && w > 0 && h > 0) return `${Math.round(w)} / ${Math.round(h)}`;
  const [a, b] = SHAPES[rec?.shape] || SHAPES.landscape;
  return `${a} / ${b}`;
}

/** The pictures-in-the-text setting: "all" (pictures and moments to draw, the default), "pictures" or "none". */
export function figureMode(v) {
  return v === "pictures" || v === "none" ? v : "all";
}
