// The Reader's chapter steps: which chapters are finished, which one the reader is in, and what each tick may say.
// Dependency-free so it can be tested in Node (tests/js/run_steps.mjs).
//
// The spoiler rule: a chapter is entered, and so named, only once the position reaches the start the Reader's chapter
// map gives it (the same start the ruler's chapterAt uses). The read route's table of contents can widen the first
// chapter back to block 0 (text before the first contents entry); that start is where the reading view's text begins,
// never a reason to name the chapter.
//
// Labels use the chapter number the book states (chapters.js, carried as `number` by the read route's table of
// contents and the chapter map), never a step's place: a prologue or a "Part I" divider never shifts them.

import { numbering } from "./chapters.js";

/** "Chapter XIV" out of "Chapter XIV Mina Harker's Journal", "Prologue" out of "Prologue: The Road". */
export const SELF_NAMED_SHORT = /^\s*(chapter|part|book|section|letter)\s+[\p{L}\p{N}]+|^\s*(prologue|epilogue|preface|introduction|foreword|afterword)\b/iu;

/**
 * The story chapters as steps, oldest first: { n (position in the map, 1-based), k (1..N among the steps, never shown
 * as a chapter number), number (the book's own chapter number, null for none), title, seq (the map's start block, the
 * key every per-chapter lookup uses), from, to } with `from`/`to` the reading positions where the chapter is entered
 * and where it ends.
 * @param map      the Reader's chapter map: [{ title, start, story, number? }]
 * @param toc      the read route's chapters ([{ n, title, firstSeq, lastSeq, number? }]) or null
 * @param pos      { blockStart(seq), blockEnd(seq) } of the Reader's position map
 * @param tidy     title clean-up (dom.js tidyTitle)
 */
export function stepList(map, toc, pos, tidy = (t) => t) {
  map = map || [];
  const src = toc && toc.length
    ? toc.map((c) => {
      const m = map[c.n - 1];
      // Entered at the map's start; the toc's firstSeq may sit earlier (text before the first contents entry).
      const seq = m && Number.isInteger(m.start) ? Math.max(m.start, c.firstSeq) : c.firstSeq;
      return { n: c.n, title: c.title || m?.title, seq, to: pos.blockEnd(c.lastSeq), story: m?.story !== false,
        number: given(c.number) !== undefined ? given(c.number) : given(m?.number) };
    })
    : map.map((c, i) => ({ n: i + 1, title: c.title, seq: c.start, to: map[i + 1] ? pos.blockStart(map[i + 1].start) : 1, story: c.story !== false,
      number: given(c.number) }));
  // An older server sends no numbers: work them out over the whole list, as the server would.
  if (src.some((c) => c.number === undefined)) {
    const nums = numbering(src.map((c) => ({ title: c.title || "", story: c.story })));
    src.forEach((c, i) => { if (c.number === undefined) c.number = nums[i].number; });
  }
  const all = src.map((c) => ({ ...c, title: tidy(c.title) || `Section ${c.n}`, from: pos.blockStart(c.seq), to: Math.min(1, c.to) }));
  const story = all.filter((c) => c.story);
  return (story.length ? story : all).map((c, i) => ({ ...c, k: i + 1 }));
}

/** A number from the server: an integer, null for "no number", undefined when the server sent none. */
const given = (x) => (Number.isInteger(x) && x > 0 ? x : x === null ? null : undefined);

/** "Chapter XI" for a title that names itself, "Prologue", else "Chapter 11" by the book's own number, else the title. */
export const stepName = (c) => (c.title.match(SELF_NAMED_SHORT)?.[0].trim().replace(/^\w/, (x) => x.toUpperCase()))
  || (c.number != null ? `Chapter ${c.number}` : c.title);

/** A chapter not entered yet: only its number, else its place among the steps ("Section 2"), never its title. */
export const aheadName = (c) => (c.number != null ? `Chapter ${c.number}` : `Section ${c.k}`);

/** Where position `p` is: the chapter entered (`cur`), the one to finish next, the last finished. */
export function stepState(list, p) {
  const eps = 1e-9;
  const cur = list.find((c) => c.from <= p + eps && p < c.to - eps) || null;
  const next = cur || list.find((c) => c.to > p + eps) || null;
  const last = [...list].reverse().find((c) => c.to <= p + eps) || null;
  return { list, cur, next, last };
}

/** The name of the chapter "I finished …" would finish: its own wording once entered, else only its number. */
export const nextName = (st) => (!st.next ? null : st.next === st.cur ? stepName(st.next) : aheadName(st.next));

/** Whether p lies inside the chapter being read, past its first block (not at its very start). */
const partWay = (st, p) => Boolean(st.cur && p > st.cur.from + 1e-6);

/**
 * The one chapter every "where you are" label names (the card, the ruler's chapter text, the Jump sheet's current row,
 * the Reading list): the chapter being read once part way into it; at a chapter boundary (the end of one chapter is the
 * first block of the next) and past the last story chapter (back matter), the last one finished; at the very start of
 * the first chapter, that chapter. Null before the first story chapter (front matter): the caller names what the map
 * has there. The "I finished …" button still names the next step to finish (nextName), which at a boundary is the
 * chapter just begun.
 */
export function hereStep(st, p) {
  if (partWay(st, p) || (st.cur && !st.last)) return st.cur;
  return st.last || null;
}

/** One sentence for where the reader is, naming only chapters entered or finished (the chapter hereStep names). */
export function whereText(st, p) {
  if (!st.list.length) return `You're ${Math.round(p * 100)}% of the way through.`;
  if (!st.next) return "You've finished the book.";
  if (partWay(st, p)) return `You're part way through ${stepName(st.cur)}.`;
  if (st.last) return `You're at the end of ${stepName(st.last)}.`;
  return `You haven't started ${nextName(st)} yet.`;
}

/** The ruler's label for a position with no chapter to name (no chapter map): the reader's own position as a
 *  percentage, never an anchor id and never a total of the book. */
export function aboutText(p) {
  return p < 0.01 ? "Near the start" : `About ${Math.round(p * 100)}% of the way through`;
}

/** What tick `c` shows: its state, its tooltip and its accessible name. Ahead of the position it names only a number. */
export function tickInfo(c, st, p) {
  const state = c.to <= p + 1e-9 ? "done" : c === st.cur ? "here" : "ahead";
  return {
    state,
    title: state === "ahead" ? "" : c.title,
    label: state === "done" ? `${c.title}, finished` : state === "here" ? `${c.title}, reading now. Mark it finished`
      : `${aheadName(c)}, not read yet. Mark it finished`,
  };
}

// ---- the tab counts --------------------------------------------------------------------------
// A tab's count is what the tab shows: never a total of something it hides, never 0 while it lists rows. The inputs are
// already gated at the position (the view and the rows built from it), so the counts never reach past it.

/** The events the Timeline shows under its chips: only turning points when `turns`; small moments only when `minor`.
 *  An index whose events carry no kind shows them all. */
export function timelineShown(events, { turns = false, minor = false } = {}) {
  const hasKinds = events.some((ev) => ev.kind);
  return events.filter((ev) => (!turns || ev.kind === "turn") && (minor || !hasKinds || ev.kind !== "minor"));
}

/** The Chapters tab's count: this book's rows, plus each earlier book's rows when "Whole series" shows them. */
export const chapterCount = (current, earlier = [], wholeSeries = false) =>
  current + (wholeSeries ? earlier.reduce((n, k) => n + k, 0) : 0);

const CAST_TYPES = new Set(["person", "creature"]);
/** The Connections tab's count: the ties its map draws by default, those between people and creatures; ties to places,
 *  groups and things only with "Places & things" on. `typeOf(id)` gives an entity's type (undefined: not in the view). */
export const mapTieCount = (relations, typeOf, things = false) =>
  relations.filter((r) => things ? typeOf(r.src) && typeOf(r.dst) : CAST_TYPES.has(typeOf(r.src)) && CAST_TYPES.has(typeOf(r.dst))).length;

// ---- the entry's Age tile ---------------------------------------------------------------------

const NUM = "(?:\\d{1,3}|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:-(?:one|two|three|four|five|six|seven|eight|nine))?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)";
const AGE = new RegExp(`\\b(?:aged\\s+${NUM}|${NUM}\\s+years\\s+old)\\b`, "i");
const AGE_START = new RegExp(`^(?:(?:is|was)\\s+)?(aged\\s+${NUM}|${NUM}\\s+years\\s+old)\\b`, "i");
/** Words that hand the age to someone else ("the father of a boy aged five", "with a son aged six"). */
const OTHER = /\b(of|with|has|had|have|her|his|their|its|whose|for|to|and|who|nursed|carries|carried)\b/i;

/**
 * The entry's age, only as its own text states it about the entry, else null. Conservative on purpose:
 * - the profile's first sentence, when the age phrase opens it, or follows "is"/"was" within four words that do not hand
 *   it to someone else ("Lucy is a young woman aged nineteen", not "She nursed a child aged five");
 * - or a detail that begins with the phrase ("Aged nineteen", "Is twenty years old").
 */
export function statedAge(profile, details = []) {
  const first = String(profile || "").trim().match(/^[^.!?]*[.!?]?/)?.[0] || "";
  const m = AGE.exec(first);
  if (m) {
    const before = first.slice(0, m.index);
    if (!before.trim()) return m[0];
    const verb = [...before.matchAll(/\b(?:is|was)\b/gi)].at(-1);
    if (verb) {
      const tail = before.slice(verb.index + verb[0].length).trim();
      const words = tail ? tail.split(/\s+/) : [];
      if (words.length <= 4 && !OTHER.test(tail) && !/[,;:]/.test(tail)) return m[0];
    }
  }
  for (const d of details) {
    const hit = AGE_START.exec(String(d || "").trim());
    if (hit) return hit[1];
  }
  return null;
}

/** The Overview's one sentence on a partial index the position has gone past (`exhausted`): "This index stops at
 *  Chapter II." The chapter named is the step the index's last anchor (`through`, a reading position) falls in, and it
 *  is named only when the reader has entered it: its start, and the index's end, at or before `p`. Anything else says
 *  only the share of the book. Null when the position is still inside what the index covers.
 * @param list      stepList()
 * @param p         the reading position
 * @param through   the reading position of the index's last anchor (coverage.through)
 * @param exhausted the view's coverage.exhausted
 */
export function indexEndText(list, p, through, exhausted) {
  if (!exhausted || !Number.isFinite(through)) return null;
  const tail = " Summaries after it aren’t written yet.";
  const eps = 1e-9;
  // A chapter ending exactly at the index's end is the one it stops at, not the next one starting there.
  const c = (list || []).filter((x) => x.from < through - eps).at(-1);
  if (c && c.from <= p + eps && through <= p + eps) return `This index stops at ${stepName(c)}.${tail}`;
  return `This index stops at ${Math.max(1, Math.round(through * 100))}% of the book.${tail}`;
}

/** "Book 2 in the Sherlock Holmes series", or "Book 2 of the Red Rising Saga" when the name already says what it is. */
export function seriesPlace(i, name) {
  const n = String(name || "").trim();
  if (/\b(series|saga|cycle|trilogy|chronicles|sequence|quartet|quintet)$/i.test(n)) return `Book ${i} of ${/^the\b/i.test(n) ? "" : "the "}${n}`;
  return `Book ${i} in the ${n.replace(/^the\s+/i, "")} series`;
}

/** How much of each entry a view shows: Map(id → {events, ties}), counting each visible event that names it once and
 *  each visible tie. Pass only what the view at the position holds, so nothing past it is counted. */
export function castStanding(events, relations) {
  const by = new Map();
  const get = (id) => { let t = by.get(id); if (!t) by.set(id, (t = { events: 0, ties: 0 })); return t; };
  for (const ev of events || []) for (const id of new Set(ev.entities || [])) get(id).events++;
  for (const r of relations || []) { get(r.src).ties++; get(r.dst).ties++; }
  return by;
}

/** Takes part in the story so far: named by two events, or by one and tied to someone. Anyone else is only mentioned
 *  (a figure in a story another tells, a name on a gravestone). */
export const takesPart = (t) => Boolean(t) && (t.events >= 2 || (t.events === 1 && t.ties > 0));

/** "Most known" order: those who take part first, then more events, then more ties, then more details; 0 on a tie so a
 *  stable sort keeps first appearance. `stand(id)` gives castStanding's entry. */
export function byStanding(stand) {
  const of = (id) => stand(id) || { events: 0, ties: 0 };
  return (a, b) => Number(takesPart(of(b.id))) - Number(takesPart(of(a.id))) || of(b.id).events - of(a.id).events
    || of(b.id).ties - of(a.id).ties || (b.facets || []).length - (a.facets || []).length;
}
