// The way back from the Read tab to the Reader's other tabs, and how history entries map to tabs. Dependency-free so
// tests/js/run_wayback.mjs can run it in Node.
//
// History: opening Read from another tab pushes one entry, `{lkTab: "read", lkPushed: true, lkFrom: <tab>}`, after
// writing `{lkTab: <tab>}` into the entry it leaves. Every other tab switch rewrites the current entry's `lkTab` only.
// Back and Forward between two entries of the same index that this page wrote arrive as a hashchange the Reader
// handles as a tab switch, keeping everything it shows now (the entry's `p` and other choices are older).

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

/** Whether a Back or Forward that lands on address `next`, with history state `state`, is a tab switch inside the Reader
 *  showing index `key`: the Reader route, the same index, and an entry this page wrote (it carries `lkTab`). Whatever
 *  else differs in the entry (its older `p`, edit mode, the series book, Finished, the reading order) is the past: the
 *  page keeps what it shows now and writes it over the entry. A link or a typed address (no `lkTab`), another index or
 *  another route is a new page. */
export function tabSwitchEntry(next, state, key) {
  if (!next || next.route !== "reader" || (next.parts || []).length) return false;
  if (!state || typeof state.lkTab !== "string") return false;
  const i = plain(next.params).i;
  return Boolean(key) && i === key;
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

/** Where the way back from Read goes, given the current entry's state: `back` when the entry was pushed for Read opened
 *  from another tab (go with history.back(), so entries don't pile up; a reload keeps the entry's state, so this holds
 *  after a reload too, as browser Back does), else a plain switch to Overview (Read opened by address or from the
 *  rail's Reading list). */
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
