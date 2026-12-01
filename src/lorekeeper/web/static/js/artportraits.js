// The portraits a scene draws first, in words. No imports beyond artestimate.js, so it can be tested in Node
// (tests/js/run_artportraits.mjs). The server decides who is owed one (`portraitsFirst` on the prompt reply); this only
// words it. Names come from the reader's view only: an entity not visible there is "a character".
import { money } from "./artestimate.js";

const ID_RE = /^[A-Za-z0-9_.:-]{1,128}$/;

/** The reply's `portraitsFirst` as [{entity, anchor}]: only well-formed items, each entity once; anything else is none. */
export function cleanPortraitsFirst(list) {
  if (!Array.isArray(list)) return [];
  const seen = new Set(), out = [];
  for (const x of list) {
    if (!x || typeof x.entity !== "string" || !ID_RE.test(x.entity) || seen.has(x.entity)) continue;
    seen.add(x.entity);
    out.push({ entity: x.entity, anchor: typeof x.anchor === "string" ? x.anchor : null });
  }
  return out;
}

/** The reply's `portraitsPrice`: a number, or null when it is not one (unknown). */
export function portraitsPriceOf(v) {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null;
}

/** "Lucy", "Lucy and Renfield", "Lucy, Renfield and a character". */
export function nameList(names) {
  if (names.length <= 1) return names[0] || "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The scene's price plus its portraits', or null when either is unknown. With nothing owed (or declined) the scene's own. */
export function totalPrice(scene, portraits, count) {
  if (!count) return scene;
  return scene == null || portraits == null ? null : scene + portraits;
}

/** The quiet line under the price. `list` is the cleaned `portraitsFirst`, `name(entity)` the view's name or null. Declined:
 *  the scene is drawn without them. Empty string when none are owed. */
export function portraitsLine({ list, price, declined = false, name = () => null }) {
  const n = list.length;
  if (!n) return "";
  if (declined) return `The scene is drawn without ${n === 1 ? "the portrait it would draw first" : `the ${n} portraits it would draw first`}.`;
  const names = nameList(list.map((x) => name(x.entity) || "a character"));
  return `Also draws ${n} portrait${n === 1 ? "" : "s"} first: ${names}, ${money(price)}.`;
}

/** The done view's sentence: "Drew 2 portraits first." (nothing when none were drawn). */
export function drewLine(drawn) {
  const n = Array.isArray(drawn) ? drawn.length : 0;
  return n ? `Drew ${n} portrait${n === 1 ? "" : "s"} first.` : "";
}

/** Does a portraits price asked for `asked` ({quality, model}) still hold for `now`? It depends on the quality and the image
 *  model that draws the portraits, never on the scene's shape. Nothing asked is never a match. */
export function priceStands(asked, now) {
  return Boolean(asked) && asked.quality === now.quality && asked.model === now.model;
}
