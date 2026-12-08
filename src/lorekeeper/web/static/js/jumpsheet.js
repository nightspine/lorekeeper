// The Reader's Jump sheet: the percent field and the list of chapters. Kept apart from reader.js so node can check that
// opening it and pressing Enter never moves the reader (tests/js/run_jumpsheet.mjs).
//
// Nothing here acts on its own: focus goes to the sheet's heading (sheet() does that when `focus` is null), where Enter
// does nothing, and a move happens only through a chapter row, a number typed in the field, or the slots passed in.
import { h } from "./dom.js";
import { UNREAD_NOTE, firstUnread } from "./chaptershown.js";

/** Where the percent field sends the reader: a fraction 0..1 for a number the person typed, else null. The field opens
 *  holding the position rounded to a whole percent, so Enter in it untouched would snap the reader to that rounding
 *  (50.4% back to 50%): an untouched or empty field moves nobody. */
export function pctTarget(shown, typed) {
  const t = String(typed ?? "").trim();
  if (!t || t === String(shown)) return null;
  const n = Number(t);
  if (!Number.isFinite(n)) return null;
  return Math.min(100, Math.max(0, n)) / 100;
}

/**
 * The sheet's parts, for sheet()/openSheet().
 * @param {object} o
 * @param {number} o.p           the reading position (0..1), shown in the field as a whole percent
 * @param {Array}  o.rows        one per chapter of the exact map, in book order: {name, end, now, reached}, where `end`
 *                               is the position a row moves to (the chapter's end), `name` is already masked for a chapter
 *                               not reached, and `now` marks the chapter being read
 * @param {Function} o.go        moves the reader (closes the sheet first)
 * @param {Function} [o.close]   closes the sheet without moving
 * @param {Node} [o.head]        nodes put above the field (the phone's steps), beside it (Fine position), under it
 * @param {Node} [o.fine]
 * @param {string} [o.cover]     how much of the book the index covers, when it is partial
 * @returns {{title, className, focus: null, content, list, field}}
 */
export function jumpSheet({ p, rows, go, close = () => {}, head = null, fine = null, cover = null }) {
  const shown = String(Math.round((p || 0) * 100));
  const field = h("input.input.jump-pct#jump-pct", { type: "number", inputmode: "numeric", min: "0", max: "100", step: "1", "aria-label": "Percent of the book" });
  field.value = shown;
  const submit = (fromEnter) => {
    const to = pctTarget(shown, field.value);
    if (to != null) go(to);
    else if (!fromEnter) close();   // Go on an untouched field just closes; a stray Enter does nothing at all
  };
  field.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); submit(true); } });
  const items = (rows || []).map((r) => h(`li.jump-row${r.now ? ".now" : ""}${r.reached ? "" : ".ahead"}`,
    // One action per row: the chapter's end, as "I finished Chapter N" does. The row is never focused when the sheet
    // opens, so Enter cannot take it by accident.
    h("button.jump-go", { type: "button", "aria-current": r.now ? "true" : null, on: { click: () => go(r.end) } },
      h("span.jump-name", r.name), r.now ? [" ", h("span.jump-here", "You’re here")] : null)));
  // One quiet line before the first unread chapter, so the numbered rows read as held back, not as missing titles.
  const cut = firstUnread((rows || []).map((r) => r.reached));
  if (cut >= 0) items.splice(cut, 0, h("li.unread-divider", UNREAD_NOTE));
  const list = items.length ? h("ol.jump-list", { "aria-labelledby": "jump-list-head" }, items) : h("p.hint", "Chapter marks need the book file in the library.");
  const content = [head,
    h("div.jump-field", h("label.label", { for: "jump-pct" }, "Percent of the book"),
      h("div.jump-pct-row", field, h("button.btn.primary", { type: "button", on: { click: () => submit(false) } }, "Go"))),
    fine, cover ? h("p.jump-cover", cover) : null,
    items.length ? h("p.jump-help#jump-list-head", "Or choose the last chapter you've finished.") : null, list];
  return { title: "Jump to", className: "jump-sheet", focus: null, content, list, field };
}

/** Open Jump: builds the sheet with jumpSheet(o) and hands it to `open` (dom.js sheet(), or the Reader's wrapper around it),
 *  which focuses the sheet's own heading because `focus` is null; then, a frame later, scrolls the list to the chapter
 *  being read without focusing it. The Reader opens Jump only through here, so the node test drives this same path
 *  with the real sheet(). Returns what `open` returned. */
export function openJumpSheet(open, o) {
  const js = jumpSheet(o);
  const sh = open(js);
  requestAnimationFrame(() => centreCurrent(js.list));
  return sh;
}

/** Scroll the list so the current chapter's row sits in its middle (the list is the rows' offset parent). Never
 *  focuses it. */
export function centreCurrent(list) {
  const row = list?.querySelector?.(".jump-row.now");
  if (row && list.scrollHeight > list.clientHeight) list.scrollTop = row.offsetTop - (list.clientHeight - row.offsetHeight) / 2;
}
