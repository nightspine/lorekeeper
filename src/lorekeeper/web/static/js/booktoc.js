// The Book view's table of contents: foliate's own toc as the Reader may name it at the position.
//
// The rules (tocRows, jumpQuestion, flattenToc) are dependency-free and tested in Node (tests/js/run_booktoc.mjs). The
// sheet (openContents) is the only part that touches the page.
//
// Spoilers (SPEC §7.4): a toc entry whose start block is after the block being read is unread and shows only its number
// ("Chapter 7", the Reader's own chapter numbering where the entry matches a chapter of the chapter map, else
// "Section k" by its place), never its label, in text, titles, accessible names or the question asked before jumping to it.

import { UNREAD_NOTE, chapterReached, firstUnread, unreadName } from "./chaptershown.js";

/** foliate's nested toc ([{label, href, subitems?}]) as one list in reading order: [{label, href, depth}]. */
export function flattenToc(toc, depth = 0, out = []) {
  for (const it of Array.isArray(toc) ? toc : []) {
    if (!it || typeof it !== "object") continue;
    out.push({ label: typeof it.label === "string" ? it.label : "", href: typeof it.href === "string" ? it.href : "", depth });
    if (Array.isArray(it.subitems) && depth < 4) flattenToc(it.subitems, depth + 1, out);
  }
  return out;
}

/**
 * The rows the contents sheet shows.
 *   entries   flattenToc's list
 *   seqOf(href)   the block the entry starts at (a number), or null when it cannot be placed; or { seq, safe } where `safe`
 *                 is the last block that must be read before the entry counts as reached when `seq` is only the start of
 *                 the section it lies in (its fragment could not be placed exactly): never reached early, only late
 *   chapterOf(seq)  the Reader's map chapter holding that block: { number, start } (number may be null), or null
 *   atSeq     the block being read now (the position's block, as read.js keeps it)
 *   tidy(t)   the Reader's title tidier
 * Each row: { label (what may be shown), depth, seq, reached, current, disabled, key }. An unread row whose map chapter
 * is the one the unread row before it already names is left out (a nested section of a chapter not read yet would
 * only repeat "Chapter 7"). The current row is the last reached one.
 */
export function tocRows(entries, { seqOf, chapterOf = () => null, atSeq, tidy = (t) => t } = {}) {
  const at = Number.isInteger(atSeq) ? { seq: atSeq } : null;
  const rows = [];
  let lastUnread = null;
  (entries || []).forEach((e, i) => {
    const found = seqOf?.(e.href);
    const seq = Number.isInteger(found) ? found : Number.isInteger(found?.seq) ? found.seq : null;
    const gate = Number.isInteger(found?.safe) ? Math.max(seq, found.safe) : seq;
    const ch = seq != null ? chapterOf(seq) : null;
    const reached = seq != null && chapterReached({ start: gate }, at);
    let label;
    if (reached) label = (tidy(e.label || "") || "").trim() || unreadName({ number: ch?.number ?? null, k: i + 1 });
    else {
      const key = ch ? `c${ch.start}` : null;
      if (key && key === lastUnread) return;
      lastUnread = key;
      label = unreadName({ number: ch?.number ?? null, k: i + 1 });
    }
    if (reached) lastUnread = null;
    rows.push({ label, depth: Math.min(3, e.depth || 0), seq, reached, current: false, disabled: seq == null, key: `${i}` });
  });
  let cur = -1;
  rows.forEach((r, i) => { if (r.reached) cur = i; });
  if (cur >= 0) rows[cur].current = true;
  return rows;
}

/** What is asked before jumping to an unread entry: only its number, as the row shows it. */
export function jumpQuestion(row) {
  return { title: `Jump ahead to ${row.label}?`, message: "Everything up to it will count as read.", confirmLabel: "Jump ahead", cancelLabel: "Stay here" };
}

// ---- the sheet ----------------------------------------------------------------------------------------------------

/**
 * Open the contents sheet. `o`: sheet, h, clear (from dom.js, passed so the rules above stay importable in Node),
 * rows() the current rows, go(row) which asks where it must and moves, and onClose.
 * Returns { refresh, close }.
 */
export function openContents(o) {
  const { sheet, h } = o;
  const list = h("ol.bk-toc");
  const paint = () => {
    const rows = o.rows();
    const had = list.contains(document.activeElement) ? document.activeElement.closest(".bk-toc-item")?.dataset.key : null;
    const items = rows.map((r) => h("li", { class: `bk-toc-item${r.reached ? "" : " ahead"}`, style: `--depth:${r.depth}`, dataset: { key: r.key } },
      h("button.bk-toc-go", { type: "button", disabled: r.disabled, "aria-current": r.current ? "true" : null, on: { click: () => o.go(r) } },
        h("span.bk-toc-name", r.label), r.current ? h("span.bk-toc-here", "You're here") : null)));
    // One quiet line before the first unread entry, so numbered entries read as held back, not as missing titles.
    const at = firstUnread(rows.map((r) => r.reached || r.disabled));   // an entry with no place is neither
    if (at >= 0) items.splice(at, 0, h("li.unread-divider", UNREAD_NOTE));
    list.replaceChildren(...(rows.length ? items : [h("li.bk-toc-empty", "This book has no table of contents.")]));
    if (had != null) list.querySelector(`[data-key="${had}"] button`)?.focus({ preventScroll: true });
  };
  paint();
  const sh = sheet({ title: "Contents", content: list, focus: ".bk-toc-go[aria-current]", onClose: () => o.onClose?.() });
  requestAnimationFrame(() => list.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "center" }));
  return { refresh: paint, close: () => sh.close(true), sheet: sh };
}
