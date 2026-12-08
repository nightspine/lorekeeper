// Who's who, split by where the reader is: "In this chapter" and "Met earlier". Dependency-free so a node test can prove
// the one rule that matters: nothing past the position is ever listed, in either part.
//
// Everything here is decided from positions the caller reads off the gated view (the entry's own `from`, the visible
// events that name it). An entry whose first appearance in THIS book lies past the position is dropped from both parts
// even if the caller handed it over, so a view bug cannot turn into a spoiler on this surface.

const EPS = 1e-9;

/**
 * @param people  the people and creatures of the view at the position, in the order they should be listed
 * @param here    the chapter step the reader is in ({from, to} as reading positions), or null (front matter, no map)
 * @param p       the reading position
 * @param at      { first(id): position of the entry's first appearance in the book being read, or null when it comes from
 *                  an earlier book (or is unknown); named(id): positions of the visible events of this book naming it }
 * @returns { inChapter, earlier } or null when there is no chapter to split by
 */
export function splitCast(people, here, p, at) {
  if (!here) return null;
  const inChapter = [], earlier = [];
  for (const e of people) {
    const first = at.first(e.id);
    if (Number.isFinite(first) && first > p + EPS) continue;           // never past the position
    const within = (x) => Number.isFinite(x) && x > here.from && x <= here.to + EPS && x <= p + EPS;
    const met = within(first);
    const named = (at.named(e.id) || []).some(within);
    (met || named ? inChapter : earlier).push(e);
  }
  return { inChapter, earlier };
}

/** "9 people you've met." / "1 person you've met." / "9 people and creatures you've met.", or null for nobody. */
export function castCount(people) {
  const n = people.length;
  if (!n) return null;
  const noun = people.every((e) => e.type === "person") ? (n === 1 ? "person" : "people") : (n === 1 ? "person or creature" : "people and creatures");
  return `${n} ${noun} you've met.`;
}
