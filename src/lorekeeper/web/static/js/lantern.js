// The lantern's words (the Reader's floating position bar), dependency-free so a node test can prove that every one of them
// is built from what the position has reached and nothing else: the steps' own sentences (steps.js: a chapter after the
// position is only a number) and the view's people (gating.js), never the index or the chapter list.
import { nextName, tickInfo, whereText } from "./steps.js";

/** The bar's accessible name: where the reader is, in the steps' own sentence; without chapter steps just the label. */
export const lanternLabel = (st, p) => (st.list.length ? `Reading position. ${whereText(st, p)}` : "Reading position");

/** The label of "I finished Chapter N", or null when there is nothing left to finish. */
export const finishLabel = (st) => (st.list.length && st.next ? `I finished ${nextName(st)}` : null);

/** The people button on a phone: how many people and creatures the view holds and the first `faces` of them as initials.
 *  `people` is the view's own list in the order the Overview shows it; `initials` makes the letters. null when empty. */
export function peopleSummary(people, initials, faces = 2) {
  if (!people.length) return null;
  const n = people.length;
  return {
    count: n,
    faces: people.slice(0, faces).map((e) => initials(e.name)),
    label: `Who's who, ${n} ${n === 1 ? "person or creature" : "people and creatures"} you've met`,
  };
}

/** The track's chapter ticks (the bar's rail): one span per chapter, titled by `name` (the Reader's chapterName, which
 *  names a chapter the position has not entered by its number only). `left(c)` is its place along the rail in percent. */
export function trackTicks(h, chapters, { name, reached, isPart, left }) {
  return chapters.map((c) => h(`span.tick${isPart(c) && reached(c) ? ".part" : ""}`, { style: { left: `${left(c)}%` }, title: name(c) }));
}
/** After a move: rename each tick as `name` says now and tint the ones the position has reached. */
export function markTrackTicks(ticks, chapters, { name, reached, isPart }) {
  ticks.forEach((t, i) => {
    const c = chapters[i];
    if (!c) return;
    const n = name(c);
    if (n != null && t.title !== n) t.title = n;
    const r = reached(c);
    t.classList.toggle("part", isPart(c) && r);
    t.classList.toggle("read", r);
  });
}
/** The chapter-step ticks (the Overview card's and the Jump sheet's row): state, tooltip and accessible name from
 *  steps.js tickInfo, which gives a chapter ahead of the position only its number. Returns whether any tick changed. */
export function markStepTicks(buttons, st, p) {
  let moved = false;
  buttons.forEach((b, i) => {
    const c = st.list[i];
    if (!c) return;
    const t = tickInfo(c, st, p);
    if (b.dataset.state === t.state) return;
    moved = true;
    b.dataset.state = t.state;
    b.title = t.title;
    b.setAttribute("aria-label", t.label);
  });
  return moved;
}
