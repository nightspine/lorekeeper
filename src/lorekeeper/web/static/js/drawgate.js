// Whether the Reader offers drawing ("Draw this moment" in the text, "Draw a picture" on the Timeline, the Chapters tab and
// an entry), from the server's /api/providers answer. Dependency-free, tested by tests/js/run_drawgate.mjs against answers
// the real route gives (tests/test_js_drawgate.py).
//
// One rule for every place: drawing is offered when an image provider is set up, or when the book already has pictures (the
// picture sheet then says a key is needed). "Set up" means a provider that can draw now (its key's check passed) or one
// with a key whose check fails or has not passed yet: the sheet then says what is wrong with the key. A key check that
// fails for a moment (a timeout, a quota, the provider down) must never take every draw button out of the book.

/** A provider row that draws: its image table, or (an older server) Gemini or OpenAI by id. */
export const drawsPictures = (p) => Boolean(p && (p.images || p.id === "gemini" || p.id === "openai"));
/** The image models a provider offers ([{ id, label, price, levels }]), as the server lists them; [] without a table. */
export function imageModels(p) {
  const ms = p?.images && Array.isArray(p.images.models) ? p.images.models : [];
  return ms.filter((m) => m && typeof m.id === "string" && m.id);
}
/** A provider whose key works and that draws: the picture sheet draws with it. */
export const drawsNow = (p) => drawsPictures(p) && p.ok === true;
/** The providers with a key set whose check failed or has not passed yet. */
export const brokenProviders = (all) => (Array.isArray(all) ? all : []).filter((p) => p && p.configured && !p.ok);

/** The /api/providers list split as art.js `modelProviders()` answers it: { image, broken } (the text list is art.js's). */
export function providerLists(all) {
  const list = Array.isArray(all) ? all : [];
  return { image: list.filter(drawsNow), broken: brokenProviders(list) };
}

/** An image provider is set up: { image, broken } as art.js `modelProviders()` answers (one that draws now, or a broken
 *  one that has image models). */
export function imageSetUpIn({ image = [], broken = [] } = {}) {
  return image.length > 0 || broken.some((p) => imageModels(p).length > 0);
}

/**
 * The Reader's drawing flags from one providers answer ({ image, broken }, null while it is still coming) and the book:
 *   pictures  the book has an art set with a picture
 *   book      the book file is here and its map is exact (a prompt is written from the passage)
 *   preview   a community preview (never draws)
 *   known     { hasProvider, setUp } from an earlier answer, used while `providers` is null
 * Returns { hasProvider, setUp, canDraw }: `hasProvider` an image provider can draw now (Redraw in the lightbox),
 * `setUp` one is set up (placeholders need it), `canDraw` the draw buttons are offered.
 */
export function drawState(providers, { pictures = false, book = false, preview = false, known = null } = {}) {
  // While the answer is still coming, what an earlier answer said stands (`known`: { hasProvider, setUp }), else nothing.
  const hasProvider = providers ? providers.image.length > 0 : Boolean(known?.hasProvider);
  const setUp = providers ? imageSetUpIn(providers) : Boolean(known?.setUp);
  return { hasProvider, setUp, canDraw: (setUp || Boolean(pictures)) && Boolean(book) && !preview };
}

/** What the picture sheet says when no provider can draw now: why, in one sentence. A configured key whose check fails
 *  gets its own words ("isn't working right now") and the server's reason, never "add a key". */
export function noDrawText(broken) {
  const p = (Array.isArray(broken) ? broken : []).find((x) => imageModels(x).length > 0);
  if (!p) return { title: "Pictures need a Gemini or OpenAI key.", reason: "", link: "Add one in Settings, Cloud models" };
  const name = typeof p.label === "string" && p.label ? p.label : p.id;
  const reason = typeof p.error === "string" ? p.error.trim().slice(0, 300) : "";
  return { title: `Your ${name} key isn't working right now, so nothing can be drawn.`, reason, link: "Check it in Settings, Cloud models" };
}
