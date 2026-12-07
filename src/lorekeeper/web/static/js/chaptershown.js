// What a chapter may be called. Dependency-free so it can be tested in Node (tests/js/run_chaptershown.mjs).
//
// The rule (SPEC §7.4 applied to the table of contents): a chapter whose start is at or before the position is reached
// and keeps its title; any chapter after it is unread and shows its number only ("Chapter 7", the book's own number),
// else its place ("Section 3"), never its title, in text, tooltips, accessible names, options or palette items. A
// self-naming title ("Prologue", "Part Two", "Mina Harker's Journal") is a title like any other and is hidden too.
//
// `at`, where the person is in that book:
//   "all"            the book is finished (Book Orbit says so, the Reading list says Finished, or it is a finished
//                    earlier book of a series): every chapter is reached
//   null             no known position: nothing is read, every chapter is unread
//   { p, seq }       a reading position: `p` the fraction of the book's words read (compared with a chapter's `from`, the
//                    fraction where it starts), `seq` the start block of the chapter that position is in (compared with
//                    a chapter's `start`; -1 before the first chapter). `seq` wins when both sides have it.

import { aheadName } from "./steps.js";

const EPS = 1e-9;

/** Whether chapter `c` ({ start?, from? }) is reached at `at`. Unknown means unread. */
export function chapterReached(c, at) {
  if (at === "all") return true;
  if (!at || !c) return false;
  if (Number.isInteger(at.seq) && Number.isInteger(c.start)) return c.start <= at.seq;
  if (Number.isFinite(at.p) && Number.isFinite(c.from)) return c.from <= at.p + EPS;
  return false;
}

/** The name chapter `c` ({ title, number, k | n, start?, from? }) may show at `at`: its title once reached, else only its
 *  number ("Chapter 7"), else its place ("Section 3"). */
export function chapterShown(c, at, tidy = (t) => t) {
  if (chapterReached(c, at)) return (tidy(c.title || "") || "").trim() || unreadName(c);
  return unreadName(c);
}

/** The quiet line a list of every chapter shows once, before its first unread row, so the rows after it read as held
 *  back on purpose rather than as missing titles. */
export const UNREAD_NOTE = "Not read yet. Titles appear when you get there.";

/** Where that line goes in a list in book order: the index of the first row not reached (`reached` a list of booleans,
 *  or of rows with a `reached` flag), or -1 when every row is reached. */
export function firstUnread(reached) {
  return (reached || []).findIndex((r) => !(typeof r === "object" && r !== null ? r.reached : r));
}

/** "Chapter 7" by the book's own number, else "Section k" by its place; never the title. */
export function unreadName(c) {
  const k = Number.isInteger(c?.k) ? c.k : Number.isInteger(c?.n) ? c.n : null;
  if (c?.number != null || k != null) return aheadName({ number: c?.number ?? null, k });
  return "A later chapter";
}

/**
 * The chapters with `k` (their place: among the story chapters for a story chapter, else among all) and, when
 * `totalWords` and each chapter's `words` are known, `from` (the fraction of the book's words before it; the chapters
 * run to the book's end, so it is counted back from the end). Input order is book order.
 */
export function placed(chapters, totalWords = null) {
  const list = chapters || [];
  let story = 0;
  const words = list.map((c) => (Number.isFinite(c?.words) ? c.words : null));
  const known = Number.isFinite(totalWords) && totalWords > 0 && words.every((w) => w != null);
  let after = known ? words.reduce((a, w) => a + w, 0) : 0;
  return list.map((c, i) => {
    const k = c?.story === false ? i + 1 : ++story;
    const from = known ? Math.max(0, (totalWords - after) / totalWords) : c?.from;
    if (known) after -= words[i];
    return { ...c, k, ...(Number.isFinite(from) ? { from } : {}) };
  });
}

/**
 * Where the person is in a book on a page with no Reader position: the newest Reading list entry (`entries`, newest
 * first, as reading.js keeps them) for one of `keys` (the book's index keys), "all" when the book is finished, null when
 * nothing is known.
 */
export function bookReach(entries, keys, { finished = false } = {}) {
  if (finished) return "all";
  const set = keys instanceof Set ? keys : new Set(keys || []);
  const e = (entries || []).find((x) => x && set.has(x.key));
  if (!e || !Number.isFinite(e.p)) return null;
  if (e.p >= 0.995) return "all";   // the Reading list calls it Finished
  return { p: e.p, ...(Number.isInteger(e.reach) ? { seq: e.reach } : {}) };
}

/**
 * Whether a version's whole-book totals (its entries, details and events) may be shown at `at` (a `bookReach` answer):
 * only for a finished book, and only when the server sent them (it holds them back too). How large the cast grows is
 * past the position as much as a chapter title is; coverage ("Whole book", "Partial, 18%") is shown at any position.
 */
export const totalsShown = (at, v) => at === "all" && v != null && Number.isFinite(v.entities) && Number.isFinite(v.facts);

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * `text` with every unread chapter's title (and its tidied form) replaced by its unread name, for text the app did not
 * write itself (a run's log line, the chapter a run is reading). Longest titles first, whole words only; titles under 3
 * characters are left alone (they would match ordinary words), and their chapters still show only the number elsewhere.
 */
export function maskTitles(text, chapters, at, tidy = (t) => t) {
  if (!text || at === "all") return text;
  const hide = [];
  for (const c of chapters || []) {
    if (chapterReached(c, at)) continue;
    const name = unreadName(c);
    for (const t of new Set([c.title, tidy(c.title || "")].map((x) => String(x || "").trim()))) if (t.length >= 3) hide.push([t, name]);
  }
  if (!hide.length) return text;
  hide.sort((a, b) => b[0].length - a[0].length);
  const by = new Map(hide.map(([t, n]) => [t.toLowerCase(), n]));
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${hide.map(([t]) => esc(t)).join("|")})(?![\\p{L}\\p{N}])`, "giu");
  return String(text).replace(re, (m) => by.get(m.toLowerCase()) ?? "a later chapter");
}

/**
 * `maskTitles` for text a run produces, where an unknown chapter list is not an empty one: with no chapters (the list
 * failed to load, or the book is gone) nothing can be told apart from a title, so the text is withheld (null).
 */
export function maskRunText(text, chapters, at, tidy = (t) => t) {
  if (text == null) return text;
  if (at === "all") return text;
  if (!Array.isArray(chapters) || !chapters.length) return null;
  return maskTitles(text, chapters, at, tidy);
}
