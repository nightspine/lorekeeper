// The invariant for pictures in the text, in both views: a picture or placeholder is placed only inside the chapter that
// holds the anchor of what it shows, whatever the timing.  node tests/js/run_figureplace.mjs
//
// A property test on The Devils' real chapter map (tests/fixtures/devils_chapter_map.json: block starts, story flags and
// where the index's events and chapter plates are anchored; no text). Book view: random reading sessions (jumps, page
// turns forward and back, sections loaded and dropped, chapters sharing a section, pictures arriving late, placeholders
// switched on late, "Pictures in the text" off and on) drive the real plan (figureplan.bookPlan) and the real placement
// (bookfigures.apply) on a small fake page DOM. Read tab: random chapters partly in the page, positions and scroll moves
// drive keymoments.screenPass on a small screen model. Also the exact repros of the bug (The Devils, chapter 30 into 31).
//
// The page on screen gets the key moments of the screen frontier F (the view at the end of the last block that ends on the
// page): a small layout model (a block takes one line, a figure two; a page holds `pageLen` lines from its first block)
// answers endOf / screenFrontier / later from the fake DOM as it is, so each figure put in pushes what follows it. The
// spoiler property: a figure whose anchor the position has not passed exists only in the page on screen, right after its
// anchor, with that anchor ending on the page. And reading The Devils forward page by page, every turning point's
// placeholder is on the page holding its passage, right after its anchor.
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = (f) => join(here, "../../src/lorekeeper/web/static/js", f);
const { bookPlan } = await import(js("figureplan.js"));
const { apply } = await import(js("bookfigures.js"));
const { screenPass } = await import(js("keymoments.js"));
const { plateSpot } = await import(js("chapters.js"));
const BOOK = JSON.parse(readFileSync(join(here, "../fixtures/devils_chapter_map.json"), "utf8"));
const RUNS = Number(process.env.RUNS || 300);

let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

// ---- a seeded random source, so a failure can be run again (SEED=...) ----
function rng(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

// ---- the book: map chapters as the Reader's map has them; an anchor of block s is revealed at the end of s ----
const total = BOOK.blocks;
const chapters = BOOK.chapters.map((c, i) => ({ title: `C${i + 1}`, start: c.start, story: c.story }));
const lastOf = (i) => (chapters[i + 1]?.start ?? total) - 1;
const chapterIndex = (seq) => { let i = -1; for (let k = 0; k < chapters.length && chapters[k].start <= seq; k++) i = k; return i; };
const span = (i) => [chapters[i].start, lastOf(i)];
const anchorId = (seq) => `b${seq}`;
const seqOfAnchor = (id) => Number(String(id).slice(1));
const map = {
  chapters, cum: new Array(total).fill(0), exact: true,
  blockStart: (s) => s, blockEnd: (s) => s + 1,
  anchorPos: (id) => { const s = seqOfAnchor(id); return Number.isFinite(s) ? s + 1 : null; },
};
const events = BOOK.events.map((e, k) => ({ id: `e${k}`, kind: e.kind === "plot" ? undefined : e.kind, seq: e.seq, ord: k, summary: `event ${k}` }));
for (const e of events) e.chapter = chapterIndex(e.seq) + 1;
const plates = BOOK.plates.map((p, k) => ({ rec: { id: `pl${k}`, kind: "plate", from: anchorId(p.seq), sources: [anchorId(p.seq)] }, chapter: p.chapter, seq: p.seq }));
const spotOf = (p) => ({ chapter: chapters[p.chapter], ...plateSpot(chapters, chapters[p.chapter], p.seq) });

/** The chapter (as a span) each item must stay in, worked out here from what it shows, independently of the plan. */
function ownOf(id) {
  const [kind, rest] = [id.slice(0, id.indexOf(":")), id.slice(id.indexOf(":") + 1)];
  if (kind === "ev") return span(chapterIndex(events[Number(rest.slice(1))].seq));
  if (kind === "plate-at") return span(chapterIndex(Number(rest)));
  return span(Number(rest) - 1);   // plate:n, comic:n (the map chapter n)
}
/** The anchor block of what an item shows (null: nothing is revealed by it). */
function anchorOf(id, state) {
  const [kind, rest] = [id.slice(0, id.indexOf(":")), id.slice(id.indexOf(":") + 1)];
  if (kind === "ev") return events[Number(rest.slice(1))].seq;
  if (kind === "plate-at") return Number(rest);
  if (kind === "plate") return Math.max(...state.platesShown().filter((p) => p.chapter === Number(rest) - 1).map((p) => p.seq));
  if (kind === "comic") return state.comicAt.get(Number(rest));
  return null;
}

// ---- a fake page: what bookfigures.apply and buildFigure use, nothing more ----
class El {
  constructor(doc, tag) { this.ownerDocument = doc; this.nodeType = 1; this.localName = tag; this.children = []; this.parentNode = null; this.attrs = {}; this.style = {}; this.dataset = {}; this.className = ""; }
  get childNodes() { return this.children; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  appendChild(c) { if (c.parentNode) c.remove(); c.parentNode = this; this.children.push(c); return c; }
  addEventListener() {}
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === this.ownerDocument.body; }
  remove() { if (this.parentNode) { const a = this.parentNode.children; a.splice(a.indexOf(this), 1); this.parentNode = null; } }
  after(n) { if (n.parentNode) n.remove(); const a = this.parentNode.children; a.splice(a.indexOf(this) + 1, 0, n); n.parentNode = this.parentNode; }
  get previousSibling() { const a = this.parentNode?.children; if (!a) return null; const i = a.indexOf(this); return i > 0 ? a[i - 1] : null; }
  replaceChildren(...ns) { for (const c of [...this.children]) c.remove(); for (const n of ns) this.appendChild(n); }
  querySelectorAll() { return []; }
  get textContent() { return this._text ?? this.children.map((c) => c.textContent ?? "").join(""); }
  set textContent(t) { this._text = String(t); }
  closest() { return null; }
}
function pageDoc(first, count) {
  const doc = { blocks: new Map() };
  doc.createElement = (t) => new El(doc, t);
  doc.createTextNode = (t) => ({ nodeType: 3, textContent: t, parentNode: null, remove() {} });
  doc.body = new El(doc, "body");
  doc.head = new El(doc, "head");
  doc.getElementById = () => doc.head.children[0] || null;
  for (let s = first; s < first + count; s++) { const p = new El(doc, "p"); p.setAttribute("data-lk-seq", s); doc.body.appendChild(p); doc.blocks.set(s, p); }
  doc.querySelector = (sel) => { const m = /data-lk-seq="(\d+)"/.exec(sel); return m ? doc.blocks.get(Number(m[1])) || null : null; };
  return doc;
}
/** Every figure in a page: [{ id, after }] (the block its box follows). */
function placed(doc) {
  const out = [];
  for (const box of doc.body.children) {
    if (box.className !== "lk-figs") continue;
    const after = Number(box.previousSibling?.getAttribute("data-lk-seq"));
    for (const f of box.children) out.push({ id: f.getAttribute("data-lk-fig"), after });
  }
  return out;
}

/** The page on screen as a layout: the page starts at block `from` and holds `cap` lines; a block takes one line, a box of
 *  figures two lines a figure. Returns { endOf(seq), later, frontier }, read from the fake DOM as it is now. */
function screen(doc, from, cap) {
  const lines = () => {
    const at = new Map();
    let y = 0, on = false;
    for (const n of doc.body.children) {
      const seq = Number(n.getAttribute("data-lk-seq"));
      if (n.localName === "p" && seq === from) on = true;
      if (!on) continue;
      if (n.localName === "p") { at.set(seq, { start: y, end: y + 1 }); y += 1; } else y += 2 * n.children.length;
    }
    return at;
  };
  const endOf = (seq) => {
    if (!doc.blocks.has(seq)) return null;
    if (seq < from) return "before";
    return lines().get(seq).end <= cap ? "on" : "after";
  };
  const later = () => [...lines()].filter(([, l]) => l.start >= cap).map(([q]) => q);
  const frontier = () => { let f = null; for (const [q, l] of lines()) if (l.end <= cap) f = q; return f ?? (from > 0 ? from - 1 : null); };
  return { endOf, later, frontier };
}
const momentsAt = (f) => events.filter((e) => e.seq <= f);

// ---- one Book view session ----
const seen = new Set();   // the kinds of figure the sessions placed (the test must not pass by placing nothing)
function bookSession(seed) {
  const r = rng(seed);
  const pick = (xs) => xs[Math.floor(r() * xs.length)];
  // Sections: mostly one per chapter, some holding two chapters (a spine file can hold several).
  const sections = [];
  for (let i = 0; i < chapters.length; i++) {
    if (sections.length && r() < 0.2) sections.at(-1).count = lastOf(i) - sections.at(-1).first + 1;
    else sections.push({ index: sections.length, first: chapters[i].start, count: lastOf(i) - chapters[i].start + 1 });
  }
  const sectionOf = (seq) => sections.find((x) => seq >= x.first && seq < x.first + x.count);
  const pageLen = new Map(sections.map((x) => [x.index, 4 + Math.floor(r() * 14)]));
  const pageStart = (sec, seq) => sec.first + Math.floor((seq - sec.first) / pageLen.get(sec.index)) * pageLen.get(sec.index);
  const state = {
    top: pick(chapters.filter((c) => c.story)).start, mode: "all", canDraw: r() < 0.5, picturesOn: true,
    pictured: new Set(), platesOn: new Set(), comicAt: new Map(),
    platesShown: () => plates.filter((p) => state.platesOn.has(p.rec.id) && p.seq < state.top),
  };
  const docs = new Map();
  const session = `s${seed}`;
  const plan = () => {
    if (state.mode === "none") return [];
    const visible = events.filter((e) => e.seq < state.top);   // the gated view: anchors before the position
    return bookPlan({
      map, moments: visible, eventPictures: (id) => (state.pictured.has(id) ? [{ rec: { id: `pic-${id}` } }] : []),
      plates: state.platesShown(), plateSpot: spotOf,
      comics: (n) => (state.comicAt.has(n) && state.comicAt.get(n) < state.top ? [{ rec: { id: `comic-${n}` } }] : []),
      mode: state.mode, canDraw: state.canDraw, picturesOn: state.picturesOn, picOf: (p) => ({ id: p.rec.id, src: `/api/art/x/${p.rec.id}` }),
      title: (c) => c.title,
    });
  };
  const screenPlan = (f) => (state.mode === "none" ? [] : bookPlan({ map, moments: momentsAt(f), mode: state.mode, canDraw: state.canDraw,
    picturesOn: state.picturesOn, picOf: () => ({}), title: (c) => c.title }).filter((it) => it.variant === "moment"));
  let scr = null;
  const paint = () => {
    const items = plan();
    const sec = sectionOf(state.top);
    if (!docs.has(sec.index)) docs.set(sec.index, pageDoc(sec.first, sec.count));
    // Foliate keeps the section on screen; sometimes a neighbour stays loaded, sometimes an old one is dropped.
    if (r() < 0.3) { const nb = sections[sec.index + (r() < 0.5 ? -1 : 1)]; if (nb && !docs.has(nb.index)) docs.set(nb.index, pageDoc(nb.first, nb.count)); }
    if (r() < 0.3) for (const k of [...docs.keys()]) if (k !== sec.index && r() < 0.5) docs.delete(k);
    for (const [k, doc] of docs) {
      const s = sections[k];
      const onScreen = k === sec.index;
      const sc = onScreen ? screen(doc, state.top, pageLen.get(s.index)) : null;
      if (onScreen) scr = sc;
      apply(doc, s, { figures: () => items, laterSeqs: () => (sc ? sc.later() : null), session,
        endOf: (d, q) => (sc ? sc.endOf(q) : null), screenFrontier: () => (sc ? sc.frontier() : null), screenFigures: screenPlan });
    }
    // The invariants, for every figure in every page loaded.
    for (const [k, doc] of docs) for (const f of placed(doc)) {
      seen.add(f.id.split(":")[0]); seen.count = (seen.count || 0) + 1;
      const own = ownOf(f.id);
      assert.ok(f.after >= own[0] && f.after <= own[1], `seed ${seed}: ${f.id} placed after block ${f.after}, outside its chapter ${own[0]}..${own[1]} (top ${state.top})`);
      const a = anchorOf(f.id, state);
      if (a == null || a < state.top) continue;
      // Not passed by the position: only a key moment of the page on screen, right after its anchor, ending on the page.
      assert.ok(f.id.startsWith("ev:") && k === sec.index, `seed ${seed}: ${f.id} (anchor ${a}) placed while the position is at block ${state.top}`);
      assert.equal(f.after, a, `seed ${seed}: ${f.id} not right after its anchor`);
      assert.equal(scr.endOf(a), "on", `seed ${seed}: ${f.id} (anchor ${a}) in the page while its anchor ends past the page (top ${state.top})`);
      seen.ahead = (seen.ahead || 0) + 1;
    }
    // No chapter-end draw button, in any page.
    for (const doc of docs.values()) for (const f of placed(doc)) assert.ok(!f.id.startsWith("draw:"), `seed ${seed}: ${f.id}`);
  };
  paint();
  for (let step = 0; step < 60; step++) {
    const op = r();
    const sec = sectionOf(state.top);
    if (op < 0.45) {   // a page turn forward: the first block that starts on the next page, else the next section
      const next = scr?.later()[0];
      state.top = Math.min(total - 1, next ?? sec.first + sec.count);
    } else if (op < 0.52) {   // a page turn back
      state.top = Math.max(0, pageStart(sec, state.top) - 1);
      state.top = pageStart(sectionOf(state.top), state.top);
    } else if (op < 0.6) state.top = Math.floor(r() * total);   // a jump
    else if (op < 0.72) {   // pictures arrive (an art run, the server sending more after a move)
      for (let k = 0; k < 4; k++) state.pictured.add(pick(events).id);
      for (let k = 0; k < 3; k++) state.platesOn.add(pick(plates).rec.id);
      const n = 1 + Math.floor(r() * chapters.length);
      const evs = events.filter((e) => e.chapter === n);
      if (evs.length) state.comicAt.set(n, evs.at(-1).seq);
    } else if (op < 0.8) state.canDraw = true;   // the image provider check answers late
    else if (op < 0.9) { state.mode = "none"; paint(); state.mode = r() < 0.8 ? "all" : "pictures"; }   // Aa: none, then back
    else if (op < 0.95) { state.picturesOn = false; paint(); state.picturesOn = true; }   // Pictures off and on
    else pageLen.set(sec.index, 3 + Math.floor(r() * 14));   // the Aa menu: a new text size re-lays the pages out
    paint();
  }
}

test("Book view: every figure stays in its own chapter, over random reading sessions on The Devils", () => {
  const base = Number(process.env.SEED || 1);
  for (let k = 0; k < RUNS; k++) bookSession(base + k);
  for (const kind of ["ev", "plate", "plate-at", "comic"]) assert.ok(seen.has(kind), `no ${kind} figure was ever placed`);
  assert.ok(!seen.has("draw"), "a chapter-end draw button was placed");
  assert.ok(seen.count > 10000, `only ${seen.count} placements checked`);
  assert.ok(seen.ahead > 500, `only ${seen.ahead} key moments of the page on screen checked`);
});

test("Read tab: screenPass never places a moment whose anchor ends below the screen, and places every one that ends on it", () => {
  const r = rng(Number(process.env.SEED || 7));
  for (let k = 0; k < RUNS * 20; k++) {
    // A screen of `cap` lines from the top block; a block takes one line, a figure three; the position is the top block.
    const top = Math.floor(r() * (total - 40)), cap = 6 + Math.floor(r() * 30);
    const figs = new Set();
    const endOf = (seq) => { if (seq < top) return "before"; let y = 0; for (let b = top; b <= seq; b++) y += 1 + (figs.has(b - 1) ? 3 : 0); return y <= cap ? "on" : "after"; };
    const read = events.filter((e) => e.seq < top && e.seq > top - 60).map((e) => ({ id: e.id, seq: e.seq }));
    const ahead = events.filter((e) => e.seq >= top && e.seq < top + cap + 20).map((e) => ({ id: e.id, seq: e.seq, ahead: true }));
    const placedHere = [];
    screenPass([...ahead, ...read], { endOf, place: (w) => { figs.add(w.seq); placedHere.push(w); }, drop: () => {} });
    for (const w of read) assert.ok(placedHere.includes(w), "a moment the position passed is always placed");
    for (const w of placedHere.filter((x) => x.ahead)) assert.equal(endOf(w.seq), "on", `event at ${w.seq} placed while it ends below the screen (top ${top})`);
    // Every one that still ends on the screen once the others are in is placed (none left out above one placed).
    const missing = ahead.filter((w) => !placedHere.includes(w) && endOf(w.seq) === "on" && placedHere.some((x) => x.ahead && x.seq > w.seq));
    assert.deepEqual(missing, []);
  }
});

test("Book view: a section not on screen gets each key moment the position passed right after its anchor", () => {
  const i = chapterIndex(1672), sec = { index: 0, first: chapters[i].start, count: lastOf(i) - chapters[i].start + 1 };
  const doc = pageDoc(sec.first, sec.count);
  const top = lastOf(i) + 5;   // read on past the chapter, which is not on screen any more
  const items = bookPlan({ map, moments: events.filter((e) => e.seq < top), mode: "all", canDraw: true, picOf: () => ({}), title: (c) => c.title });
  apply(doc, sec, { figures: () => items, laterSeqs: () => null, session: "behind" });
  const turns = events.filter((e) => e.kind === "turn" && chapterIndex(e.seq) === i);
  assert.ok(turns.length >= 4);
  for (const e of turns) assert.ok(placed(doc).some((f) => f.id === `ev:e${events.indexOf(e)}` && f.after === e.seq), `turning point at ${e.seq}`);
});

// ---- reading The Devils forward page by page, Paged: each turning point on the page holding its passage ----
test("Book view: reading forward page by page, every turning point's placeholder is right after its passage on the page holding it", () => {
  const sections = chapters.map((c, i) => ({ index: i, first: c.start, count: lastOf(i) - c.start + 1 }));
  const turns = events.filter((e) => e.kind === "turn");
  const metOnItsPage = new Set();
  for (const cap of [8, 13, 21]) {
    let top = chapters.find((c) => c.story).start;
    const docs = new Map();
    const screenPlan = (f) => bookPlan({ map, moments: momentsAt(f), mode: "all", canDraw: true, picOf: () => ({}), title: (c) => c.title }).filter((it) => it.variant === "moment");
    while (top < total) {
      const i = chapterIndex(top);
      const sec = sections[i];
      if (!docs.has(i)) docs.set(i, pageDoc(sec.first, sec.count));
      const doc = docs.get(i);
      const sc = screen(doc, top, cap);
      const items = bookPlan({ map, moments: events.filter((e) => e.seq < top), mode: "all", canDraw: true, picOf: () => ({}), title: (c) => c.title });
      apply(doc, sec, { figures: () => items, laterSeqs: () => sc.later(), session: `forward-${cap}`, endOf: (d, q) => sc.endOf(q), screenFrontier: () => sc.frontier(), screenFigures: screenPlan });
      const here = placed(doc);
      for (const e of turns) {
        if (e.seq < sec.first || e.seq >= sec.first + sec.count || sc.endOf(e.seq) !== "on" || e.seq < top) continue;
        // Its passage ends on this page: its placeholder is right after it, and on the page too unless it starts the next one.
        assert.ok(here.some((f) => f.id === `ev:e${events.indexOf(e)}` && f.after === e.seq), `cap ${cap}: turning point at ${e.seq} missing on the page from ${top}`);
        metOnItsPage.add(e.id);
      }
      for (const f of here) assert.ok(!f.id.startsWith("draw:"), "no chapter-end draw button");
      const next = sc.later()[0];
      top = next ?? sec.first + sec.count;
    }
  }
  assert.equal(metOnItsPage.size, turns.length, `${turns.length - metOnItsPage.size} turning points never met on the page holding them`);
  assert.equal(turns.length, 86);
});

// ---- the repros of the bug (The Devils, chapters 30 and 31: A Draw Is Enough 2875..3016, Part III 3017, Strange
// Bedfellows 3018..3074) ----
const ch30 = chapterIndex(2875), ch31 = chapterIndex(3018);
const devilsPage = (top, extra) => {
  const sec = { index: 0, first: chapters[ch31].start, count: lastOf(ch31) - chapters[ch31].start + 1 };
  const doc = pageDoc(sec.first, sec.count);
  return { doc, run: (items) => apply(doc, sec, { figures: () => items, laterSeqs: () => [3043, 3044, 3049, 3055, 3060, 3074], firstOnScreen: () => 3040, session: extra }) };
};

test("repro: after a jump into Strange Bedfellows no earlier chapter's plate is put on its next page", () => {
  const top = 3040;
  const shown = plates.filter((p) => p.seq < top);
  const items = bookPlan({ map, moments: [], plates: shown, plateSpot: spotOf, mode: "all", canDraw: false, picOf: (p) => ({ id: p.rec.id, src: "/x" }), title: (c) => c.title });
  assert.ok(items.filter((x) => x.variant === "plate").length >= 8);
  const { doc, run } = devilsPage(top, "repro-1");
  run(items);
  assert.deepEqual(placed(doc), []);
});

test("repro: placeholders of A Draw Is Enough stay in it after Pictures in the text None and back (read on into Strange Bedfellows)", () => {
  const top = 3040;
  const visible = events.filter((e) => e.seq < top);
  const make = () => bookPlan({ map, moments: visible, mode: "all", canDraw: true, picOf: () => ({}), title: (c) => c.title });
  const { doc, run } = devilsPage(top, "repro-2");
  run(make());
  run([]);          // None
  run(make());      // and back
  const mine = placed(doc).filter((f) => f.id.startsWith("ev:"));
  for (const f of mine) assert.ok(chapterIndex(events[Number(f.id.slice(4))].seq) === ch31, `${f.id} from chapter ${chapterIndex(events[Number(f.id.slice(4))].seq) + 1} in Strange Bedfellows`);
  assert.ok(visible.some((e) => chapterIndex(e.seq) === ch30 && e.kind === "turn"));
});

process.exit(failed ? 1 : 0);
