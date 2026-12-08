// The lit track on Home's hero card. It shows one thing, the position the person set themselves, as a fraction of the
// book: lit up to it with an orb on it, dark after it, with no tick, name or count beyond it (Home never reads an index,
// so there is nothing past the position to show). Dependency-free; tests/js/run_homelit.mjs.

/** The fraction clamped to 0..1; anything that is not a number is 0. */
export const clampP = (p) => (Number.isFinite(p) ? Math.min(1, Math.max(0, p)) : 0);

/** CSS percentage for the lit part and the orb (one decimal, so 38% is "38%"), and the label a screen reader gets. */
export function litTrack(p) {
  const f = clampP(p);
  const pct = Math.round(f * 1000) / 10;
  const say = pct >= 100 ? "Finished" : `${Number.isInteger(pct) ? pct : pct.toFixed(1)}% read`;
  return { pct, width: `${pct}%`, label: say };
}

/** What the hero card shows of a Reading entry: its book, where the person is and the address that reopens it. */
export function heroFacts(entry) {
  return { title: entry.title, chapter: entry.chapter || null, p: clampP(entry.p), hash: entry.hash };
}
