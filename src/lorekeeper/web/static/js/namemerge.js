// Rules for choosing an entry's name and merging two entries by hand (editor.js uses them; tests/js/run_namemerge.mjs
// checks them). Dependency-free. Everything here works on the gated view at the reader's position, plus, for the
// quiet line under the names, the raw names of the entry the edit forms already show.

const fold = (t) => String(t ?? "").replace(/\s+/g, " ").trim().toLowerCase();
export const sameName = (a, b) => fold(a) === fold(b);

/** True when `name` (a view name) is already the display name: "Use as the name" is hidden on it. */
export const isDisplayName = (value, display) => sameName(value, display);

/**
 * The primary name the book used before the display name takes over, for the quiet line under the names.
 * `names` are the raw names of the entry in one book ({value, kind, from}), `ords` maps an anchor id to its ordinal,
 * `display` is the name shown now. Returns { name, seq-less } as `{ shown, before }`: `shown` the display name's own
 * entry, `before` the latest primary with another value that comes strictly earlier, or null when there is none.
 */
export function earlierPrimary(names, ords, display) {
  const at = (n) => ords.get(n.from);
  const chosen = names.filter((n) => n.kind === "primary" && sameName(n.value, display) && at(n) != null)
    .sort((a, b) => at(a) - at(b))[0] || null;   // the point where the book first uses it as the name
  if (!chosen) return { shown: null, before: null };
  const before = names.filter((n) => n.kind === "primary" && !sameName(n.value, display) && at(n) != null && at(n) < at(chosen))
    .sort((a, b) => at(b) - at(a))[0] || null;
  return { shown: chosen, before };
}

/** The quiet line: "Shown from Chapter 7, where the book first uses it; before that, the stranger." */
export function shownFromLine(where, beforeValue) {
  return `Shown from ${where}, where the book first uses it; before that, ${beforeValue}.`;
}

/** [keep, drop]: the entry met first keeps its id. `view.entities` lists entries in order of first appearance. */
export function keepAndDrop(view, aId, bId) {
  const order = view.entities.map((e) => e.id);
  const a = view.entities.find((e) => e.id === aId), b = view.entities.find((e) => e.id === bId);
  return order.indexOf(aId) <= order.indexOf(bId) ? [a, b] : [b, a];
}

/** What the search offers for `me`: entries visible now, never itself, the same type first, the rest in the view's order.
 *  An entry matches on its name or any alias the view shows. */
export function candidates(view, meId, query = "", limit = 12) {
  const me = view.entities.find((e) => e.id === meId);
  if (!me) return [];
  const q = fold(query);
  return view.entities.filter((e) => e.id !== meId && (!q || [e.name, ...e.aliases].some((n) => fold(n).includes(q))))
    .map((e, i) => [e, i]).sort((a, b) => (b[0].type === me.type) - (a[0].type === me.type) || a[1] - b[1])
    .map((t) => t[0]).slice(0, limit);
}

/** Counts of what one entry holds at the position: details, connections and events, as the view lists them. */
export function visibleCounts(view, id) {
  const e = view.entities.find((x) => x.id === id);
  return {
    details: e ? e.facets.length : 0,
    connections: view.relations.filter((r) => r.src === id || r.dst === id).length,
    events: view.events.filter((ev) => ev.entities.includes(id)).length,
  };
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const countsLine = (c) => `${plural(c.details, "detail", "details")}, ${plural(c.connections, "connection", "connections")}, ${plural(c.events, "event", "events")}`;

/** The names the merged entry can show, each once: the two display names first. */
export function nameOptions(keep, drop) {
  const out = [];
  for (const n of [keep.name, drop.name]) if (!out.some((x) => sameName(x, n))) out.push(n);
  return out;
}

/**
 * The warnings before the confirm. `meetings` gives, for an entry id, where the book first meets it (any stable string,
 * such as "book:anchor"); `distinct` is a list of [a, b] pairs marked "not the same" (absent when the server does not say).
 */
export function mergeWarnings(keepId, dropId, meetings, distinct = []) {
  const out = [];
  const a = meetings(keepId), b = meetings(dropId);
  if (a != null && b != null && a !== b) out.push("If the book reveals later that these are the same, merging shows it from the start.");
  if ((distinct || []).some((p) => (p[0] === keepId && p[1] === dropId) || (p[0] === dropId && p[1] === keepId))) {
    out.push("You had marked these as not the same; merging removes that.");
  }
  return out;
}
