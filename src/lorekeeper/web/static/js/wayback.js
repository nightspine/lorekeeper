// The way back from the Read tab to the Reader's other tabs, and how history entries map to tabs. Dependency-free so
// tests/js/run_wayback.mjs can run it in Node.
//
// History: opening Read from another tab pushes one entry, `{lkTab: "read", lkPushed: true, lkFrom: <tab>}`, after
// writing `{lkTab: <tab>}` into the entry it leaves. Every other tab switch rewrites the current entry's `lkTab` only.
// Back and Forward between two entries of the same index arrive as a hashchange that changes only `tab` and `p`: the
// Reader handles it as a tab switch, keeping the position it has now (the `p` in the entry is older).

/** The Reader's tabs, with the name the tab row shows and the short name it shows on a phone. */
export const TAB_NAMES = {
  overview: ["Overview", "Home"], read: ["Read", "Read"], chapters: ["Chapters", "Chapters"], cast: ["Cast & World", "Cast"],
  timeline: ["Timeline", "Timeline"], links: ["Connections", "Map"], ask: ["Ask", "Ask"],
};
const isTab = (t) => typeof t === "string" && Object.hasOwn(TAB_NAMES, t);

/** Params as a plain object, whatever was passed (URLSearchParams, an object, a query string). */
function plain(params) {
  if (params == null) return {};
  if (typeof params === "string") params = new URLSearchParams(params);
  if (typeof params.entries === "function" && typeof params.get === "function") return Object.fromEntries(params.entries());
  return { ...params };
}

/** Whether going from address `a` to address `b` (each `{route, parts, params}`) changes only the tab and the position:
 *  the same Reader route and every other parameter equal. Such a change is a tab switch, not a new page. */
export function tabOnlyChange(a, b) {
  if (!a || !b || a.route !== "reader" || b.route !== "reader") return false;
  if ((a.parts || []).join("/") !== (b.parts || []).join("/")) return false;
  const pa = plain(a.params), pb = plain(b.params);
  for (const k of ["tab", "p"]) { delete pa[k]; delete pb[k]; }
  const keys = new Set([...Object.keys(pa), ...Object.keys(pb)]);
  for (const k of keys) if (pa[k] !== pb[k]) return false;
  return Boolean(pa.i);
}

/** The tab a history entry shows: the tab recorded in its state, else the address's (only Read and Ask are written
 *  there), else Overview. */
export function entryTab(state, params) {
  if (isTab(state?.lkTab)) return state.lkTab;
  const t = plain(params).tab;
  return t === "read" || t === "ask" ? t : "overview";
}

/** The state of the entry pushed when Read is opened from tab `from`. */
export function readEntry(from) {
  return { lkTab: "read", lkPushed: true, lkFrom: isTab(from) && from !== "read" ? from : "overview" };
}

/** Where the way back from Read goes, given the current entry's state: `back` when Read was opened from another tab in
 *  this page (go with history.back(), so entries don't pile up), else a plain switch to Overview (Read opened by
 *  address, from the rail's Reading list, or after a reload). */
export function wayBack(state) {
  if (state?.lkPushed === true && state.lkTab === "read" && isTab(state.lkFrom) && state.lkFrom !== "read") return { tab: state.lkFrom, back: true };
  return { tab: "overview", back: false };
}

/** What the way-back control says: "Back to Cast & World" (the tab row's own name for it), short on a phone. */
export function wayBackLabel(tab) {
  const [full, short] = TAB_NAMES[isTab(tab) ? tab : "overview"];
  return { full, short, label: `Back to ${full}`, shortLabel: `Back to ${short}` };
}

/** Whether Escape in the reading view goes back: nothing else is open that Escape would close (a card, the Aa menu, a
 *  sheet or dialog, the entry), focus is not in a field, no modifier is held and nobody handled the key already. */
export function escapeGoesBack(o) {
  if (!o || o.key !== "Escape" || !o.active) return false;
  if (o.defaultPrevented || o.altKey || o.ctrlKey || o.metaKey || o.shiftKey) return false;
  if (o.cardOpen || o.menuOpen || o.dialogOpen || o.entryOpen) return false;
  if (o.inField) return false;
  return true;
}
