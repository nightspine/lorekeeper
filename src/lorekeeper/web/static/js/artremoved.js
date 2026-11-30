// Dependency-free helpers for deleting a picture and for the book page's "Recently removed pictures".
// Text only: nothing here reads the index, and every name comes from the lightbox's caption or the server's gated list.

/** How long the Undo toast after Delete, Redraw and Fix stays (ms). */
export const UNDO_LINGER = 20000;

const KIND_WORD = { portrait: "portrait", place: "picture", thing: "picture" };

/**
 * The Delete confirm's title, naming the picture by the caption the lightbox shows (a chapter title or an entry name,
 * never the prompt; the caller passes visible names only). "Delete the picture of Chapter 60: Dragon's Maw?",
 * "Delete Mina's portrait?". A caption that starts as "<name>, <chapter>" (a portrait's) names the person.
 */
export function deleteTitle(caption, kind = "") {
  const cap = String(caption || "").replace(/\s+/g, " ").trim();
  if (!cap) return "Delete this picture?";
  if (kind === "portrait") {
    const name = cap.split(",")[0].trim();
    return `Delete ${name}'s portrait?`;
  }
  if (kind === "place" || kind === "thing") return `Delete the picture of ${cap.split(",")[0].trim()}?`;
  return `Delete the picture of ${cap}?`;
}

/** The confirm's message; one extra line when the lightbox is showing what was just drawn. */
export function deleteMessage(justDrew) {
  return `${justDrew ? "This is the version you just drew. " : ""}It goes from this art set. Undo brings it back.`;
}

/** "Removed just now", "Removed 12 minutes ago", "Removed 3 hours ago", "Removed 2 days ago". `at` is seconds or ms since epoch. */
export function removedAgo(at, now = Date.now()) {
  const t = Number(at);
  if (!Number.isFinite(t) || t <= 0) return "Removed";
  const ms = t < 1e11 ? t * 1000 : t;
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 45) return "Removed just now";
  const unit = (n, w) => `Removed ${n} ${w}${n === 1 ? "" : "s"} ago`;
  if (s < 3600) return unit(Math.max(1, Math.round(s / 60)), "minute");
  if (s < 86400) return unit(Math.round(s / 3600), "hour");
  return unit(Math.round(s / 86400), "day");
}

/** The route's item, checked: only what is shown is kept, and `url` only as the removed-file route of this key. */
export function cleanRemoved(list, key) {
  const base = `/api/library/${encodeURIComponent(key)}/art/removed/`;
  const out = [];
  // the server answers {removed: [...]}; {items: [...]} and a bare array are accepted too
  const rows = Array.isArray(list) ? list : Array.isArray(list?.removed) ? list.removed : Array.isArray(list?.items) ? list.items : [];
  for (const x of rows) {
    if (!x || typeof x.entry !== "string" || !/^[0-9a-f]{6,64}$/.test(x.entry)) continue;
    const url = typeof x.url === "string" && x.url.startsWith(base) && !x.url.includes("..") ? x.url : null;
    const text = (v) => (typeof v === "string" ? v.slice(0, 200) : "");
    out.push({ entry: x.entry, at: x.at ?? null, what: text(x.what), kind: text(x.kind), target: text(x.target),
      chapter: text(x.chapter), style: text(x.style), url });
    if (out.length >= 20) break;
  }
  return out;
}

/** One row's caption: the chapter or entry name the server gave (already masked), else "A picture". */
export function removedCaption(it) {
  const name = (it.chapter || it.target || "").trim();
  if (!name) return "A picture";
  return it.kind === "portrait" ? `${name}, portrait` : name;
}

/**
 * The position the removed list is asked at, from the book page's `reachOf` value and the earlier books this browser marked
 * finished for the series. null when the position is unknown: the page then asks for nothing and shows no section (it must
 * not lean on the server's held position). "all" is the whole book; `{p}` carries its fraction and the finished books.
 */
export function removedAt(reach, finished = []) {
  if (reach === "all") return { p: 1, finished: ["all"] };
  if (reach && Number.isFinite(reach.p)) return { p: reach.p, finished: Array.isArray(finished) ? [...finished] : [] };
  return null;
}

/**
 * The series id and series book key the Reader remembers finished earlier books under (`lk-finished`, `<series id>/<book>`),
 * for the index `key`, from the library list. null for a standalone index. The index key itself is never that book key.
 */
export function finishedMemoryKey(indexes, key) {
  const s = (Array.isArray(indexes) ? indexes : []).find((i) => i && i.key === key)?.series;
  return s && typeof s.id === "string" && typeof s.book === "string" && s.id && s.book ? { seriesId: s.id, book: s.book } : null;
}
