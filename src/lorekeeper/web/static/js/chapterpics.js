// Which pictures a Chapters-tab row shows: its plates, then the pictures of its events in reading order, then its latest
// comic. Dependency-free. The caller passes only pictures that are visible at the position (visiblePictures()), already
// placed in the row by the same rules the Timeline uses, so nothing past the position can come through here.
// A picture is { rec: { id, kind, target }, ord } where `ord` is its anchor's ordinal.

const byOrd = (a, b) => (a.ord ?? 0) - (b.ord ?? 0);

/**
 * @param plates  the row's plate pictures
 * @param events  visible event pictures whose event is one of the row's (one per event: the latest)
 * @param comics  the row's visible comics
 * @returns the row's pictures in order: plates, events (oldest anchor first), then the latest comic; no id twice
 */
export function rowPictures({ plates = [], events = [], comics = [] } = {}) {
  const seen = new Set();
  const out = [];
  const add = (p) => { const id = p?.rec?.id; if (id && !seen.has(id)) { seen.add(id); out.push(p); } };
  [...plates].sort(byOrd).forEach(add);
  [...events].sort(byOrd).forEach(add);
  const comic = [...comics].sort(byOrd).at(-1);
  if (comic) add(comic);
  return out;
}

/** The picture of an Overview "Chapters so far" row: its latest plate, else the latest event picture of the chapter. */
export function overviewPicture({ plates = [], events = [] } = {}) {
  return [...plates].sort(byOrd).at(-1) || [...events].sort(byOrd).at(-1) || null;
}

/** The sentence after a draw of a moment or a comic: where it lives. Null for a plate, a portrait, a place or a thing
 *  (their own sentences stay). */
export function doneWhere(kind) {
  return kind === "event" || kind === "comic" ? "Drawn. It shows under this moment on the Timeline and with the chapter's pictures." : null;
}
