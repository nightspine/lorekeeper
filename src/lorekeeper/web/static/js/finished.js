// Which earlier books of a series the reader has finished, remembered per book (SPEC §7.1: absent means none).
// Dependency-free, so tests/js/run_finished.mjs runs it in Node. Every function that touches storage takes it as an
// argument (the Reader passes localStorage) and never throws: a private window or a full store only forgets.
//
//   localStorage "lk-finished" = { "<series id>/<book key>": ["<earlier book key>", ...] }
//
// No earlier book counts as read until the reader says so: an address `fin` (a reopened or shared link) wins, then the
// answer remembered for this book, then none, and the Reader asks once.

export const FIN_KEY = "lk-finished";
const MAX_BOOKS = 500;   // books remembered at most; the oldest answers go first

/** The memory key of one book of one series. */
export const finKey = (seriesId, book) => `${seriesId}/${book}`;

const okKey = (k) => typeof k === "string" && k.length > 0 && k.length <= 400;
const okList = (v) => Array.isArray(v) && v.length <= 200 && v.every((x) => typeof x === "string" && x.length > 0 && x.length <= 200);

/** The whole memory, invalid entries left out. */
export function readFinished(store) {
  try {
    const v = JSON.parse(store?.getItem(FIN_KEY) || "{}");
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    const out = {};
    for (const [k, list] of Object.entries(v)) if (okKey(k) && okList(list)) out[k] = [...new Set(list)];
    return out;
  } catch { return {}; }
}

function write(store, all) {
  try {
    const keys = Object.keys(all);
    for (const k of keys.slice(0, Math.max(0, keys.length - MAX_BOOKS))) delete all[k];
    store?.setItem(FIN_KEY, JSON.stringify(all));
    return true;
  } catch { return false; }
}

/** The earlier books remembered as finished for this book ([] is an answer: none), or null when nothing is remembered. */
export function rememberedFinished(store, seriesId, book) {
  if (!seriesId || !book) return null;
  const v = readFinished(store)[finKey(seriesId, book)];
  return v ? [...v] : null;
}

/** Remember the answer for this book (a list of earlier book keys; [] for none). The newest answer goes last. */
export function rememberFinished(store, seriesId, book, keys) {
  if (!seriesId || !book || !Array.isArray(keys)) return false;
  const list = [...new Set(keys.filter((x) => typeof x === "string" && x))];
  if (!okList(list)) return false;
  const all = readFinished(store);
  const k = finKey(seriesId, book);
  delete all[k];
  all[k] = list;
  return write(store, all);
}

/** An address's `fin` ("a,b", "" for none) as a list. */
export const finList = (fin) => String(fin ?? "").split(",").filter(Boolean);

/** The finished earlier books for the view: the books before this one in the order that the choice names. `fin` is the
 *  Reader's string ("a,b"; "" none); null (no choice yet) means none. */
export function chosenFinished(before, fin) {
  if (fin == null) return [];
  const chosen = new Set(finList(fin));
  return before.filter((b) => chosen.has(b));
}

/** The earlier books worth asking about: those before this one in the order whose index is here (`hasIndex(key)`).
 *  Finishing a book with no index reveals nothing, so it is not asked about; its box stays. */
export const askAbout = (before, hasIndex) => before.filter((k) => hasIndex(k));

/**
 * What a book starts with when it is opened.
 *   address     the address's `fin` (string, "" for none) or null when it has none
 *   remembered  rememberedFinished() for this book, or null
 *   askable     askAbout() for this book
 * Answers { fin, remember, ask }: `fin` the Reader's choice (null: none yet), `remember` a list to store now (an address
 * used for the first time) or null, `ask` whether to ask the reader.
 */
export function startFinished({ address = null, remembered = null, askable = [] } = {}) {
  if (address != null) return { fin: String(address), remember: remembered == null ? finList(address) : null, ask: false };
  if (remembered != null) return { fin: remembered.join(","), remember: null, ask: false };
  return { fin: null, remember: null, ask: askable.length > 0 };
}

/**
 * Seed the memory from the rail's Reading list (`lk-reading`), once per book: a reopening address that carries `fin`
 * is the choice the reader made before the default changed. `seriesOf(indexKey)` gives an index's series id (null when
 * it has none or left the library). A book that already has an answer keeps it. Returns how many books were seeded (0 when nothing could be stored).
 */
export function seedFromReading(store, entries, seriesOf) {
  if (!Array.isArray(entries)) return 0;
  const all = readFinished(store);
  let n = 0;
  for (const e of entries) {
    const hash = typeof e?.hash === "string" ? e.hash : "";
    const at = hash.indexOf("?");
    if (!hash.startsWith("#/reader?") || at < 0) continue;
    const q = new URLSearchParams(hash.slice(at + 1));
    const key = q.get("i") || e.key, book = q.get("book");
    if (!q.has("fin") || !key || !book) continue;
    const sid = seriesOf(key);
    if (!sid) continue;
    const k = finKey(sid, book);
    if (k in all || !okKey(k)) continue;
    const list = finList(q.get("fin"));
    if (!okList(list)) continue;
    all[k] = list;
    n++;
  }
  return n && write(store, all) ? n : 0;
}

/** The question's words. `books` are [{ key, title }] (the askable ones, in order); `series` the series name. */
export function question(books, series) {
  if (books.length === 1) return { title: `Have you read ${books[0].title}?`, yes: "Yes, I've read it", no: "No" };
  return { title: `Which earlier books of ${series || "this series"} have you read?`, yes: "Done", no: "None of them" };
}

/** One sentence under the question. */
export const questionHint = (one) => (one
  ? "What you know from it is added only if you have read it. You can change this later with the Finished boxes."
  : "What you know from the books you tick is added. You can change this later with the Finished boxes.");

/** What `s.finished` is after a switch to another book did not finish loading. The previous book's choice goes back only
 *  when no newer load started meanwhile (`now` is still the number this switch's load took, `started`): a superseded
 *  switch must not write one book's finished books into the next, where they would count as an address. */
export const afterFailedSwitch = ({ was, current, started, now }) => (now === started ? was : current);
