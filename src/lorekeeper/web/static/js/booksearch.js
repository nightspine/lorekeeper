// Search and bookmarks in the Book view: the rules. Dependency-free, tested in Node by tests/js/run_booksearch.mjs.
//
// Spoilers (SPEC §7.4): a search covers only the blocks up to the block being read (`atSeq`, inclusive: the page on
// screen is seen), never anything after it, and nothing it reports (a result, a snippet, a count, a chapter title)
// comes from later text. A result in a chapter not reached is not possible by construction, but the chapter's name still
// goes through the shown-chapter rule. A bookmark past the position shows no text.

export const MAX_RESULTS = 200;
export const MAX_NOTE = 200;
export const MIN_QUERY = 2;

/** Lower-case, accents folded, whitespace runs collapsed. Returns the folded text and, per folded char, its index in `text`. */
export function fold(text) {
  let out = "";
  const at = [];
  let i = 0;
  for (const ch of String(text ?? "")) {
    const base = ch.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
    for (const c of base.replace(/[‘’ʼ]/g, "'").replace(/[“”]/g, '"').replace(/\s/g, " ")) {
      if (c === " " && out.endsWith(" ")) continue;
      out += c; at.push(i);
    }
    i += ch.length;
  }
  return { text: out, at };
}

const WORD = /[\p{L}\p{N}]/u;

/** The query as searched: folded, trimmed; "" when too short to search. */
export function cleanQuery(q) {
  const t = fold(q).text.trim();
  return [...t].length >= MIN_QUERY ? t : "";
}

/** Every match of `query` (as cleanQuery gave it) in `text`: [{ start, end }] in `text`'s own indices. */
export function findAll(text, query, { whole = false } = {}) {
  const f = fold(text);
  const out = [];
  if (!query) return out;
  let from = 0;
  for (;;) {
    const i = f.text.indexOf(query, from);
    if (i < 0) break;
    const j = i + query.length;
    from = j;
    if (whole && ((i > 0 && WORD.test(f.text[i - 1])) || (j < f.text.length && WORD.test(f.text[j])))) continue;
    const start = f.at[i];
    const last = f.at[j - 1];
    const end = last + (String.fromCodePoint(String(text).codePointAt(last)).length);
    out.push({ start, end });
  }
  return out;
}

/** A short snippet around a match: { before, match, after }, with ellipses where the text is cut. */
export function snippet(text, m, width = 48) {
  const t = String(text);
  let a = Math.max(0, m.start - width), b = Math.min(t.length, m.end + width);
  if (a > 0) { const sp = t.indexOf(" ", a); if (sp >= 0 && sp < m.start) a = sp + 1; }
  if (b < t.length) { const sp = t.lastIndexOf(" ", b); if (sp > m.end) b = sp; }
  return { before: (a > 0 ? "…" : "") + t.slice(a, m.start), match: t.slice(m.start, m.end), after: t.slice(m.end, b) + (b < t.length ? "…" : "") };
}

/**
 * Search `chapters` ([{ n, blocks: [{ seq, text }] }], in book order) for `query`. Only blocks with seq <= `atSeq` are
 * read; any other is skipped without a look. Returns { results: [{ seq, n, snip, index }], total, capped } where `total`
 * counts matches up to the position and `capped` says the list stops at MAX_RESULTS.
 */
export function searchChapters(chapters, query, { atSeq, whole = false, limit = MAX_RESULTS } = {}) {
  const results = [];
  let total = 0;
  if (!query || !Number.isInteger(atSeq)) return { results, total, capped: false };
  for (const c of chapters || []) {
    for (const b of c.blocks || []) {
      if (!Number.isInteger(b.seq) || b.seq > atSeq || typeof b.text !== "string") continue;
      const ms = findAll(b.text, query, { whole });
      ms.forEach((m, index) => { total += 1; if (results.length < limit) results.push({ seq: b.seq, n: c.n, snip: snippet(b.text, m), index }); });
    }
  }
  return { results, total, capped: total > results.length };
}

/** Results grouped by chapter, keeping order: [{ n, items }]. */
export function groupByChapter(results) {
  const groups = [];
  for (const r of results) {
    const g = groups[groups.length - 1];
    if (g && g.n === r.n) g.items.push(r); else groups.push({ n: r.n, items: [r] });
  }
  return groups;
}

/** "3 results up to where you are." / "No results up to where you are." / "200 of 340 results ..." */
export function countLine(total, shown = total) {
  if (!total) return "No results up to where you are.";
  const n = total === 1 ? "1 result" : `${shown < total ? `${shown} of ${total}` : total} results`;
  return `${n} up to where you are.`;
}

/** The first words of a block, for a bookmark row. */
export function firstWords(text, n = 12) {
  const w = String(text ?? "").trim().split(/\s+/).filter(Boolean);
  return w.slice(0, n).join(" ") + (w.length > n ? "…" : "");
}

/** A note as the server keeps it: whitespace collapsed, at most MAX_NOTE characters. */
export function cleanNote(t) { return [...String(t ?? "").replace(/\s+/g, " ").trim()].slice(0, MAX_NOTE).join(""); }

/**
 * The bookmark rows. `list` is the server's list (oldest first); `atSeq` the block being read; `textOf(seq)` the block's
 * text or null; `chapterOf(seq)` { name, number } the shown-chapter rule's answer for the block's chapter. A bookmark
 * past the position (seq > atSeq) is `ahead`: no text, "Ahead of where you are", the chapter named as an unread one.
 * Sorted in reading order.
 */
export function bookmarkRows(list, { atSeq, textOf = () => null, chapterOf = () => ({ name: "" }) } = {}) {
  return (Array.isArray(list) ? list : []).filter((b) => b && Number.isInteger(b.seq) && typeof b.id === "string")
    .map((b) => {
      const ahead = isAhead(b.seq, atSeq);
      const ch = chapterOf(b.seq) || { name: "" };
      return { id: b.id, seq: b.seq, p: b.p, note: !ahead && typeof b.note === "string" ? b.note : "", ahead, chapter: ch.name || "", text: ahead ? "" : firstWords(textOf(b.seq) || ""), created: b.created };
    })
    .sort((a, b) => a.seq - b.seq || String(a.created).localeCompare(String(b.created)));
}

/** Whether block `seq` lies past the block being read (unknown position: ahead). Asked again at the moment of a tap. */
export const isAhead = (seq, atSeq) => !(Number.isInteger(atSeq) && Number.isInteger(seq) && seq <= atSeq);

/** A cached chapter ({ blocks, upto, whole }) cut to the position: nothing past `atSeq` stays kept. */
export function cutCache(entry, atSeq) {
  if (!entry) return entry;
  if (!Number.isInteger(atSeq)) return { blocks: [], upto: -1, whole: false };
  if (atSeq >= entry.upto) return entry;
  return { ...entry, blocks: entry.blocks.filter((b) => b.seq <= atSeq), upto: atSeq, whole: false };
}

/** The chapters ([{ n, start, story }]) a search reads at `atSeq`: story chapters that have started, never front or back matter. */
export function searchable(chapters, atSeq) {
  return (chapters || []).filter((c) => c && c.story !== false && Number.isInteger(c.start) && Number.isInteger(atSeq) && c.start <= atSeq);
}

/** The question asked before jumping to a bookmark ahead: only its chapter's number-only name. */
export function bookmarkQuestion(row) {
  return { title: `Jump ahead to ${row.chapter || "a later part"}?`, message: "Everything up to it will count as read.", confirmLabel: "Jump ahead", cancelLabel: "Stay here" };
}

/** Whether the block being read already has a bookmark (the button then reads as "Bookmarked"). */
export function bookmarkAt(list, seq) { return (Array.isArray(list) ? list : []).find((b) => b?.seq === seq) || null; }
