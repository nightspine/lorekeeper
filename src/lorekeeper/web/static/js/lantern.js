// The lantern's words (the Reader's floating position bar), dependency-free so a node test can prove that every one of them
// is built from what the position has reached and nothing else: the steps' own sentences (steps.js: a chapter after the
// position is only a number) and the view's people (gating.js), never the index or the chapter list.
import { nextName, whereText } from "./steps.js";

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
