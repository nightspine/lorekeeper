// The Book view's figures: which ones go in the pages and the chapter each belongs to. Dependency-free, so Node tests it
// on a real book's chapter map (tests/js/run_figureplace.mjs); read.js hands it the gated view's moments and visible
// pictures, bookfigures.js places the items in a page.
//
// The invariant (CLAUDE.md, "Pictures in the text"): a picture or placeholder is placed only inside the chapter that holds
// the anchor of what it shows. Every item carries `own`, that chapter's first and last block, and bookfigures.resolveSpot
// never puts it anywhere else, whatever the timing (a picture arriving late, a jump, page turns, a setting changed). A
// figure whose chapter is behind the reader stays there: the reader meets it going back.
//   key moment   the chapter holding the event's anchor; after the paragraph that follows the anchor, else that chapter's
//                last block
//   plate        the chapter it was drawn for (chapters.js plateSpot "end"), at its last block
//   plate-at     a plate anchored past its own chapter (plateSpot "after"): the chapter holding that anchor, after the
//                block that follows it, with "From <its chapter>." (its own chapter's end is above the anchor, where it
//                could never be revealed and on screen at once)
//   comic        the chapter it was drawn for, at its last block
//   draw         the chapter's end with no picture of it yet
import { inlineMoments } from "./keymoments.js";

const finite = (x) => typeof x === "number" && Number.isFinite(x);

/**
 * The chapters of the map as { n, title, firstSeq, lastSeq, story } (n 1-based, the read route's numbering).
 * map: { chapters: [{ title, start, story }], cum } (cum: one entry per block).
 */
export function mapChapters(map) {
  const chs = map?.chapters || [];
  const total = Array.isArray(map?.cum) ? map.cum.length : 0;
  return chs.map((c, i) => ({ n: i + 1, title: c.title, firstSeq: c.start, lastSeq: (chs[i + 1]?.start ?? total) - 1, story: c.story !== false }));
}

/** The chapter of `chapters` (mapChapters) holding block `seq`, else null. */
export function chapterHolding(chapters, seq) {
  if (!finite(seq)) return null;
  let at = null;
  for (const c of chapters) if (c.firstSeq <= seq) at = c; else break;
  return at && seq <= at.lastSeq ? at : null;
}

/**
 * The items for the pages: [{ id, seq, own: [first, last], variant, pics, summary, caption, note, label, alt, open, draw }].
 *   map            the Reader's exact chapter map: chapters, cum, anchorPos(id), blockStart(seq), blockEnd(seq)
 *   moments        the view's events of the book being read ({ id, kind, summary, ord, seq, chapter })
 *   eventPictures  id -> the event's visible pictures, oldest first
 *   plates         the visible plates of the book being read; plateSpot(p) where each goes (null: unplaced)
 *   comics         n -> the chapter's visible comics, oldest first
 *   mode           "all" | "pictures" (none is never asked)
 *   canDraw        an image provider can draw here (not a preview, not edit mode): placeholders in mode "all", and the
 *                  chapter-end draw button
 *   picturesOn     the Pictures switch
 *   drawChapter    whether the chapter-end draw button is offered (and its handler)
 *   picOf(p), title(c) the picture's page item and the chapter's caption; open, draw: the Reader's openers
 */
export function bookPlan(o) {
  const m = o.map;
  if (!m || !Array.isArray(m.cum)) return [];
  const chapters = mapChapters(m);
  const out = [];
  const pictures = new Map();
  const evs = Array.isArray(o.moments) ? o.moments : [];
  for (const ev of evs) { const p = o.eventPictures?.(ev.id) || []; if (p.length) pictures.set(ev.id, p); }
  const byId = new Map(evs.map((ev) => [ev.id, ev]));
  const want = inlineMoments(evs, { pictured: new Set(pictures.keys()), placeholders: o.mode === "all" && Boolean(o.canDraw), picturesOn: o.picturesOn !== false });
  for (const w of want) {
    const c = chapterHolding(chapters, w.seq);
    if (!c) continue;
    const pics = pictures.get(w.id) || [];
    const summary = byId.get(w.id)?.summary || "";
    // After the paragraph that follows its anchor, else the chapter's last block (Scroll's rule for a figure at load).
    out.push({ id: `ev:${w.id}`, seq: Math.min(w.seq + 1, c.lastSeq), own: [c.firstSeq, c.lastSeq], variant: "moment",
      pics: pics.length ? [o.picOf(pics.at(-1))] : [], summary, alt: summary, caption: summary, open: () => o.openFigure?.(w.id), draw: () => o.drawMoment?.(w.id) });
  }
  const spots = (o.plates || []).map((p) => [p, o.plateSpot ? o.plateSpot(p) : null]);
  const inChapter = (c, id) => {
    const at = m.anchorPos(id);
    return finite(at) && at > m.blockStart(c.firstSeq) + 1e-12 && at <= m.blockEnd(c.lastSeq) + 1e-12;
  };
  for (const c of chapters) {
    const own = [c.firstSeq, c.lastSeq];
    const title = o.title(c);
    const end = spots.filter(([p, sp]) => (sp ? sp.at === "end" && sp.chapter.start === c.firstSeq : inChapter(c, p.rec.from))).map(([p]) => p);
    if (end.length) {
      const drawnHere = end.every((p) => [p.rec.from, ...(Array.isArray(p.rec.sources) ? p.rec.sources : [])].every((id) => inChapter(c, id)));
      out.push({ id: `plate:${c.n}`, seq: c.lastSeq, own, variant: "plate", pics: end.map(o.picOf), caption: title, alt: title,
        note: drawnHere ? "Drawn from this chapter, up to where you are." : "", open: (i) => o.openPictures?.(end, i, title) });
    }
    const after = new Map();
    for (const [p, sp] of spots) {
      if (!sp || sp.at !== "after" || sp.seq < c.firstSeq || sp.seq > c.lastSeq) continue;
      if (!after.has(sp.seq)) after.set(sp.seq, { sp, pics: [] });
      after.get(sp.seq).pics.push(p);
    }
    for (const [q, g] of after) {
      const name = g.sp.title || g.sp.name || title;
      out.push({ id: `plate-at:${q}`, seq: Math.min(q + 1, c.lastSeq), own, variant: "plate", pics: g.pics.map(o.picOf), caption: name, alt: name,
        note: g.sp.name ? `From ${g.sp.name}.` : "", open: (i) => o.openPictures?.(g.pics, i, name) });
    }
    const comics = o.comics ? o.comics(c.n) : [];
    if (comics.length) out.push({ id: `comic:${c.n}`, seq: c.lastSeq, own, variant: "comic", label: "Comic", pics: [o.picOf(comics.at(-1))], caption: title,
      alt: `Comic: ${title}`, open: () => o.openPictures?.(comics, comics.length - 1, `Comic: ${title}`) });
    // The chapter's end has no picture of its own yet: a quiet way to ask for one (a tap moves the position to the end).
    if (c.story && o.drawChapter && o.canDraw && o.picturesOn !== false
      && !spots.some(([p, sp]) => (sp ? sp.chapter.start === c.firstSeq : inChapter(c, p.rec.from))))
      out.push({ id: `draw:${c.n}`, seq: c.lastSeq, own, variant: "draw", pics: [], draw: () => o.drawChapter(c.n) });
  }
  return out;
}
