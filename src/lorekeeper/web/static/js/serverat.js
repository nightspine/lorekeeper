// Where the reader is, as the server wants to be told (SPEC §7.5): the query that goes on every request for something the
// server holds back past a position (the art manifest and its picture files, the table of contents, the edition, the
// book's own text). Dependency-free (Node tests it: tests/js/run_serverat.mjs).
//
// `at` is { p, finished }: `p` the fraction of the book's words read (0..1; an anchor id is passed through for the routes that
// take one), `finished` the keys of finished earlier series books, plus "all" when the book itself is finished. `key` is
// the index the position is for (`i`), which lets the server tell books of one series apart.

/** A finished book is whole: no fraction, `finished=all`. */
export const WHOLE = Object.freeze({ finished: ["all"] });

/** The reader's position for a book being read: `all` when it is finished, `finished` the earlier books read. */
export function currentAt(p, finished = [], { all = false } = {}) {
  const whole = all || p >= 0.9999;
  return { p: whole ? 1 : p, finished: [...(whole ? ["all"] : []), ...(finished || [])] };
}

/** `p` as the server is sent it: a fraction rounded *down* to 6 decimals (never up: doubt may only under-reveal), 0 and 1
 *  kept; anything that is not a finite number (an anchor id) passes through unchanged. */
export function floorP(p) {
  if (typeof p !== "number" && !(typeof p === "string" && /^[0-9]*\.?[0-9]+$/.test(p))) return p;
  const v = Number(p);
  if (!Number.isFinite(v)) return p;
  if (v <= 0) return 0;
  if (v >= 1) return 1;
  // 1e-7 absorbs binary noise (0.57 * 1e6 is 569999.9999999999) without ever adding a whole millionth
  const f = Math.floor(v * 1e6 + 1e-7) / 1e6;
  return f > v ? Math.floor(v * 1e6) / 1e6 : f;
}

/** Query pairs: `p` when there is one, `finished` ("a,b", empty when none is finished, so no server default is leaned on),
 *  `i` when the position is for one index. Nothing at all without a position. */
export function positionPairs(at, key = null) {
  const out = [];
  const hasP = at && at.p != null && at.p !== "";
  if (hasP) out.push(["p", String(floorP(at.p))]);
  const fin = at && Array.isArray(at.finished) ? at.finished : null;
  if (fin && (hasP || fin.length)) out.push(["finished", fin.join(",")]);
  if (out.length && key) out.push(["i", String(key)]);
  return out;
}

/** The same as a query string without the leading "?" ("" when there is no position). */
export const positionQuery = (at, key = null) => new URLSearchParams(positionPairs(at, key)).toString();

/** `url` with the position added to its own query. */
export function withPosition(url, at, key = null) {
  const q = positionQuery(at, key);
  return q ? `${url}${url.includes("?") ? "&" : "?"}${q}` : url;
}
