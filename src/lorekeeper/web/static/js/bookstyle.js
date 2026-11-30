// A book's picture style: the style new pictures of that book start from (saved on the server per edition,
// GET/PUT /api/library/{key}/art/style), and the sentences the book page and the style sheet say about it.
// Dependency-free so Node can test it (tests/js/run_bookstyle.mjs).

import { floorP } from "./serverat.js";

const SLUG_RE = /^[a-z0-9-]{1,64}$/;
const squash = (t) => String(t ?? "").split(/\s+/).filter(Boolean).join(" ");

/** The route's answer, checked: { style: slug | null, name, text, builtin }. Null for anything that is not one. */
export function cleanBookStyle(r) {
  if (!r || typeof r !== "object") return null;
  const style = typeof r.style === "string" && SLUG_RE.test(r.style) ? r.style : null;
  if (!style) return { style: null, name: "", text: "", builtin: false };
  const name = typeof r.name === "string" && r.name.trim() ? squash(r.name).slice(0, 80) : style.replace(/-/g, " ");
  return { style, name, text: typeof r.text === "string" ? squash(r.text).slice(0, 400) : "", builtin: r.builtin === true };
}

/**
 * Which style a new-picture flow of a book starts from: the book's style when one is set and still a live style
 * (`live`: the slugs offered now, a Set or an array; null when not known yet, and then the server's word is taken, since
 * it answers null for a style that is gone), else `fallback` (the Settings default, or what the flow had before).
 */
export function startStyle(bookStyle, fallback, live = null) {
  const slug = typeof bookStyle === "string" ? bookStyle : bookStyle && typeof bookStyle.style === "string" ? bookStyle.style : null;
  if (!slug || !SLUG_RE.test(slug)) return fallback;
  if (live == null) return slug;
  const has = live instanceof Set ? live.has(slug) : Array.isArray(live) ? live.includes(slug) : false;
  return has ? slug : fallback;
}

/** The book page's sentence: "Ink, for new pictures." or "Not chosen, new pictures start from your Settings default, Digital art." */
export function styleSentence(bookStyle, defaultName) {
  if (bookStyle?.style) return `${bookStyle.name || bookStyle.style}, for new pictures.`;
  return `Not chosen, new pictures start from your Settings default, ${defaultName}.`;
}

const listing = (names) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/**
 * The quiet line on the previews, from the checked previews answer (`data`: { scene, providers, hidden, drawing }):
 *   drawing   "Drawing, 3 of 9." (`progress` [done, total] of the run), else "Drawing."
 *   hidden    the stored scene lies past what this page may show: with a position "past where you are", without one
 *             (the book page) "Open the book in the Reader to see it."
 *   drawn     "Shown drawn from a scene in Chapter 1 for Gemini." (`names`: provider id → name; `chapter`: the scene's chapter)
 *   else      "Not drawn for this book yet."
 */
export function previewsLine(data, { progress = null, atPosition = false, names = (x) => x, chapter = () => "the opening chapters" } = {}) {
  if (!data) return "";
  if (data.drawing) return Array.isArray(progress) && +progress[1] ? `Drawing, ${+progress[0] || 0} of ${+progress[1]}.` : "Drawing.";
  if (data.hidden) return atPosition ? "Drawn from a scene past where you are, so the cards show the shared scene."
    : "Drawn from a later scene. Open the book in the Reader to see it.";
  const have = Object.keys(data.providers || {});
  if (have.length && data.scene) return `Shown drawn from a scene in ${chapter(data.scene)} for ${listing(have.map(names))}.`;
  return "Not drawn for this book yet.";
}

/** The providers the sheet's switch offers: those with a key (the estimate's rows) and those the book has previews of, in
 *  that order, each once. */
export function switchProviders(keyed, data) {
  const out = [];
  for (const p of [...(keyed || []), ...Object.keys(data?.providers || {})]) if (typeof p === "string" && p && !out.includes(p)) out.push(p);
  return out;
}

/** Whether a failed request to a book's picture routes only means "nothing here": the route is not there (an older server:
 *  a 404 with no code, since these routes' own errors carry one) or the book can have no pictures (404 `no-edition`: its
 *  book file is not here; `not-found`). Anything else (a server error, a dropped connection) is a failure a retry may mend. */
export const isMissingRoute = (e) => Boolean(e) && e.status === 404 && (!e.code || e.code === "no-edition" || e.code === "not-found");

/** A cache key for a position ({ p, finished }), "" without one. */
export const atKey = (at) => (at && at.p != null ? `${at.p}|${(at.finished || []).join(",")}` : "");

// ---- the previews answer ----------------------------------------------------------------------------

/** A book preview's file: /api/previews/<textHash>/<provider>/<slug>?v=<created>, the only shape one is shown from. */
// The query may carry the Reader's position (`p`, `finished`): a scene drawn further on is served only to a position past it.
const BOOK_PREVIEW = /^\/api\/previews\/[0-9a-f]{64}\/([a-z0-9]{1,32})\/([a-z0-9-]{1,64})(\?v=\d{1,20}(&p=[A-Za-z0-9._%-]{1,80})?(&finished=[A-Za-z0-9._,%-]{0,2000})?)?$/;
const PROVIDER_RE = /^[a-z0-9]{1,32}$/;
const str = (v, max = 400) => (typeof v === "string" ? squash(v).slice(0, max) : "");
const storyNo = (v) => (Number.isInteger(v) && v > 0 && v < 100 ? v : null);

/** The previews answer, checked: { scene, providers: { id: { slug: { url, stale } } }, moments, drawing, hidden, bookStyle }.
 *  Every text is index content, shown through h() only; a file whose URL is not the shape above, or names another
 *  provider or style than the key it is listed under, is left out. `at`, the position it was asked at, goes on every
 *  file URL that does not carry one (the file route serves a later scene only to a position that reaches it). */
export function cleanPreviews(r, at = null) {
  if (!r || typeof r !== "object") return null;
  const sc = r.scene && typeof r.scene === "object" ? r.scene : null;
  const scene = sc && typeof sc.target === "string" && sc.target ? { kind: sc.kind === "event" ? "event" : "plate", target: sc.target,
    chapter: str(sc.chapter, 200), storyChapter: storyNo(sc.storyChapter), chosen: sc.chosen === "person" ? "person" : "auto" } : null;
  const providers = {};
  if (scene && r.providers && typeof r.providers === "object") {
    for (const [p, row] of Object.entries(r.providers)) {
      if (!PROVIDER_RE.test(p) || !row || typeof row !== "object") continue;
      const out = {};
      for (const [slug, it] of Object.entries(row)) {
        const m = SLUG_RE.test(slug) && it && typeof it.url === "string" ? BOOK_PREVIEW.exec(it.url) : null;
        if (m && m[1] === p && m[2] === slug) out[slug] = { url: withAt(it.url, at), stale: it.stale === true };
      }
      if (Object.keys(out).length) providers[p] = out;
    }
  }
  const moments = (Array.isArray(r.moments) ? r.moments : []).filter((m) => m && typeof m.target === "string" && m.target)
    .map((m) => ({ kind: m.kind === "event" ? "event" : "plate", target: m.target, chapter: str(m.chapter, 200), storyChapter: storyNo(m.storyChapter), summary: str(m.summary, 600) }));
  // A hidden scene shows nothing of itself: no scene, no files (the server says so; this holds it to that).
  const hidden = r.hidden === true;
  return { scene: hidden ? null : scene, providers: hidden ? {} : providers, moments, drawing: r.drawing === true, hidden,
    bookStyle: "bookStyle" in r ? cleanBookStyle(r.bookStyle) : undefined };
}
/** A file URL with the position added when it has none. */
function withAt(url, at) {
  if (!at || at.p == null || /[?&]p=/.test(url)) return url;
  const q = new URLSearchParams([["p", String(floorP(at.p))], ...(at.finished?.length ? [["finished", at.finished.join(",")]] : [])]).toString();
  return `${url}${url.includes("?") ? "&" : "?"}${q}`;
}
