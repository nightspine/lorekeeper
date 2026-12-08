// The books opened most recently in the Reader, remembered per browser for Home (Continue reading and where you are in
// each book) and the phone app bar's title. An entry holds only what the person set themselves: the book's title, the position they moved to, the
// chapter of the book that position falls in, and the address that reopens it there. Nothing from the index (no
// counts, no names, nothing past the position) is ever stored or shown.

import { bookReach } from "./chaptershown.js";

const KEY = "lk-reading", MAX = 5, EVENT = "lk-reading";

const valid = (e) => e && typeof e.key === "string" && typeof e.title === "string" && Number.isFinite(e.p)
  && typeof e.hash === "string" && e.hash.startsWith("#/reader?");

/** Newest first, at most five. */
export function readingList() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(v) ? v.filter(valid).slice(0, MAX) : [];
  } catch { return []; }
}

function save(list) {
  try { localStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX))); } catch { return; }
  window.dispatchEvent(new CustomEvent(EVENT));
}

/** The Reader calls this whenever the position or the book changes. */
export function rememberReading({ key, title, p, chapter = null, reach = null, hash }) {
  // `reach`: the start block of that chapter (-1 before the first), so pages with no Reader position can tell which
  // chapters the person has reached and name the rest by number only (chaptershown.js).
  const entry = { key, title, p: Math.min(1, Math.max(0, p)), chapter: chapter || null, ...(Number.isInteger(reach) ? { reach } : {}), hash, at: Date.now() };
  if (!valid(entry)) return;
  const list = readingList();
  const same = list[0]?.key === key && list[0].p === entry.p && list[0].chapter === entry.chapter && list[0].reach === entry.reach && list[0].hash === hash && list[0].title === title;
  if (same) return;
  save([entry, ...list.filter((e) => e.key !== key)]);
}

/** Drop entries whose index is no longer in the library. */
export function keepReading(keys) {
  const list = readingList();
  const kept = list.filter((e) => keys.has(e.key));
  if (kept.length !== list.length) save(kept);
}

/** The parts of a Reading entry's "where": the percentage as the Reader writes it and the chapter name the Reader stored
 *  for that position (null when it stored none), or `finished`. Only what the person's own position holds. */
export function readingParts(e) {
  if (e.p >= 0.995) return { finished: true, pct: "100%", chapter: null };
  return { finished: false, pct: `${(e.p * 100).toFixed(e.p < 0.1 && e.p > 0 ? 1 : 0)}%`, chapter: e.chapter || null };
}

/** "35%, in Chapter XI", or "Finished". The percentage reads like the Reader's. */
export function readingLine(e) {
  const { finished, pct, chapter } = readingParts(e);
  if (finished) return "Finished";
  return chapter ? `${pct}, in ${chapter}` : pct;
}

export function onReading(fn) {
  window.addEventListener(EVENT, fn);
  const other = (e) => { if (e.key === KEY) fn(); };   // another tab moved
  window.addEventListener("storage", other);
  return () => { window.removeEventListener(EVENT, fn); window.removeEventListener("storage", other); };
}

// ---- chapter titles on author tools ------------------------------------------------------------
// The build form's Sections, the Add pictures chapter list and the Runs monitor name an unread chapter by its number only
// until the person says they have read the book. One flag per book (its uploaded-book id), shared with the Runs
// monitor's "I've read this book" gate: localStorage `lk-reveal-<bookId>` = "1".

const revealKey = (bookId) => `lk-reveal-${bookId}`;
export function titlesRevealed(bookId) {
  if (!bookId) return false;
  try { return localStorage.getItem(revealKey(bookId)) === "1"; } catch { return false; }
}
export function setTitlesRevealed(bookId, on) {
  if (!bookId) return;
  try { on ? localStorage.setItem(revealKey(bookId), "1") : localStorage.removeItem(revealKey(bookId)); } catch {}
}

/** Where the person is in a catalog book on a page with no Reader position (chaptershown.js `at`): "all" when Book Orbit
 *  or the Reading list says it is finished, the newest Reading entry of one of its versions (or `extraKeys`), else null. */
export function reachOf(entry, extraKeys = []) {
  const keys = new Set([...(entry?.versions || []).map((v) => v.key), ...extraKeys].filter(Boolean));
  return bookReach(readingList(), keys, { finished: Boolean(entry?.finished) });
}
