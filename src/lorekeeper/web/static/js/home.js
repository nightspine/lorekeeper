// Home: the book read last as a hero card with its own lit track (Continue reading), the books that have an index as a
// shelf of cover cards with where the person is in each, and the rest of the library (Book Orbit and uploads with no
// index) as a side card that leads to the full Library. Positions come only from the Reading list (reading.js): what the
// person set themselves, never anything from an index, so nothing past a position is named or counted here, and the
// track is lit up to the position and dark after it (homelit.js), with no chapter list, tick or title beyond it.
import { api } from "./api.js";
import { parseHash } from "./app.js";
import { cover, partLine } from "./build.js";
import { currentHash } from "./openversion.js";
import { readingLine, readingList, readingParts, onReading } from "./reading.js";
import { heroFacts, litTrack } from "./homelit.js";
import { clear, fmtInt, h, icon, loadError, loading, toast } from "./dom.js";
import { exampleCard } from "./examplecard.js";

const isReady = (b) => b.status === "complete" || b.status === "partial";
const plural = (n, one, many = `${one}s`) => `${fmtInt(n)} ${n === 1 ? one : many}`;
const authors = (b) => (b.authors || []).join(", ");
const readerHref = (b) => {
  const d = b.versions.find((v) => v.isDefault) || b.versions[0];
  return d ? `#/reader?i=${encodeURIComponent(d.key)}` : null;
};
const bookHref = (b) => `#/book/${encodeURIComponent(b.key)}`;
const updatedAt = (b) => Math.max(0, ...b.versions.map((v) => Date.parse(v.updated) || 0));
const SIDE_MAX = 6;
// A title that is only an ISBN or a long number ("0062407805 (N)", "978-0-06-240780-2") is a file name, not a title:
// such a book stays in the Library but is never suggested here. A short number ("1984") is a real title.
const ISBN_ONLY = /^\s*(?:(?:isbn[:\s]*)?[\dXx][\d\s-]{8,}[\dXx]|\d{5,})\s*(?:\([^)]*\))?\s*$/i;
export const titleIsNumber = (t) => ISBN_ONLY.test(t || "");

/** The newest Reading entry for one of the book's versions, or null. */
function readingOf(b, list) {
  const keys = new Set(b.versions.map((v) => v.key));
  return list.find((e) => keys.has(e.key)) || null;
}

/** "35%, in Chapter XI", "Finished", "Not started", or how far the build is. */
function whereLine(b, entry) {
  if (b.status === "building") {
    const part = partLine(b.job?.progress, "building");
    return part ? `Building, ${part}` : "Building";
  }
  if (entry) return readingLine(entry);
  return b.finished ? "Finished in Book Orbit" : "Not started";
}

/** A shelf card's progress: a flat lit bar, no orb (the hero's track carries the one glow). Decorative: the line above says it. */
function bar(p) {
  return h("span.home-bar", { "aria-hidden": "true" }, h("i", { style: { width: litTrack(p).width } }));
}

/** The hero's track: lit to the position with the orb on it, dark after it. Its label is the only text. */
function track(p) {
  const t = litTrack(p);
  return h("div.home-track", { role: "img", "aria-label": t.label },
    h("span.lit", { style: { width: t.width } }), h("span.orb", { style: { left: t.width } }));
}

export function mountHome(root) {
  let disposed = false, timer, data = null, demo;
  const body = h("div.home-body");
  // With an empty library the side column's "Add an EPUB" uploads here, then opens the book in the Library.
  const upload = h("input", { type: "file", accept: ".epub,application/epub+zip", class: "sr-only", id: "home-upload" });
  upload.addEventListener("change", async () => {
    const f = upload.files[0];
    if (!f) return;
    const done = toast(`Uploading “${f.name}”… 0%`, "busy");
    const msg = document.querySelector("#toasts .toast:last-child .toast-msg");
    try {
      const b = await api.upload(f, (p) => { if (msg) msg.textContent = `Uploading “${f.name}”… ${Math.round(p * 100)}%`; });
      done(); toast(b.existing ? `Already in your library: “${b.title}”` : `Added “${b.title}”`);
      if (!disposed) location.hash = `#/library?book=${encodeURIComponent(`up:${b.id}`)}`;
    } catch (e) { done(); toast(e.message, "error"); }
    finally { upload.value = ""; }
  });
  root.append(h("div.home", body, upload));
  clear(body, loading("Loading your books…"));

  async function load() {
    clearTimeout(timer);
    try { data = await api.catalogShared(5000); } catch (e) {
      if (disposed) return;
      if (!data) clear(body, loadError("load your books", e, load));
      return;
    }
    if (disposed) return;
    // Screenshot flag, as on the Library: ?demo=none-ready pretends no book has an index yet.
    if (parseHash().params.get("demo") === "none-ready")
      data = { ...data, books: data.books.map((b) => (b.status === "missing" ? b : { ...b, status: "missing", versions: [], job: null })) };
    if (demo === undefined) {
      try {
        const lib = await api.library();
        const ex = (lib.indexes || []).filter((i) => i.source === "examples");
        demo = ex.find((i) => i.key.includes("dracula")) || ex[0] || null;
      } catch { demo = null; }
    }
    if (disposed) return;
    paint();
    // While something builds, its card's progress line follows the run.
    if (data.books.some((b) => b.status === "building")) timer = setTimeout(load, 5000);
  }

  function paint() {
    const list = readingList();
    const books = data.books;
    const mine = books.filter((b) => isReady(b) || b.status === "building")
      .map((b) => ({ b, entry: readingOf(b, list) }))
      .sort((x, y) => (y.entry?.at || 0) - (x.entry?.at || 0) || updatedAt(y.b) - updatedAt(x.b) || x.b.title.localeCompare(y.b.title));
    const hero = mine.find((m) => m.entry && isReady(m.b) && m.entry.p < 0.995) || null;
    const rest = books.filter((b) => b.status === "missing");
    body.classList.toggle("has-hero", Boolean(hero));
    body.classList.toggle("first-run", !mine.length);
    clear(body,
      h("div.home-main",
        h("header.home-head",
          h("h1", "Your books"),
          h("p.home-count", mine.length
            ? `${plural(mine.filter((m) => isReady(m.b)).length, "book")} with a companion${rest.length ? `, ${fmtInt(rest.length)} more in your library` : ""}.`
            : "Books you index show up here.")),
        hero ? heroCard(hero) : null,
        mine.length ? shelf(mine, hero) : firstRun()),
      side(rest));
  }

  function heroCard({ b, entry }) {
    const href = currentHash(b, entry);
    const f = heroFacts(entry);
    const where = readingParts(entry);
    return h("section.home-hero", { "aria-labelledby": "home-hero-title" },
      h("a.home-hero-cover", { href, tabindex: "-1", "aria-hidden": "true" }, cover(b, "lg", { priority: true })),
      h("div.home-hero-text",
        h("p.home-kicker", "Continue reading"),
        h("h2", { id: "home-hero-title" }, b.title),
        authors(b) ? h("p.home-author", authors(b)) : null,
        h("p.home-where", h("b", where.pct), f.chapter ? h("span", `in ${f.chapter}`) : null),
        track(f.p),
        h("div.home-hero-actions",
          h("a.btn.primary.lg.home-continue", { href }, icon("book-open"), "Continue reading"),
          h("a.link.home-details", { href: bookHref(b), "aria-label": `Book details, ${b.title}` }, "Book details"))));
  }

  function shelf(mine, hero) {
    const items = mine.filter((m) => m !== hero);
    if (!items.length) return null;
    return h("section.home-shelf", { "aria-labelledby": "home-shelf-head" },
      h("h2.home-sub", { id: "home-shelf-head" }, hero ? "More of your books" : "Pick up a book"),
      h("ul.home-grid", items.map(card)));
  }

  function card({ b, entry }) {
    const building = b.status === "building";
    const href = building ? (b.job ? `#/studio/job/${b.job.id}` : null) : (entry ? currentHash(b, entry) : readerHref(b));
    const where = whereLine(b, entry);
    const state = building ? "building" : entry ? "lit" : "new";
    return h("li.home-card",
      h(href ? "a.home-card-link" : "div.home-card-link", { href, "aria-label": `${b.title}, ${where}` },
        cover(b, "md"),
        h("span.home-card-title", b.title),
        h("span.home-card-where", { class: `is-${state}` }, where),
        entry && !building ? bar(entry.p) : null),
      h("a.link.home-details.home-card-details", { href: bookHref(b), "aria-label": `Book details, ${b.title}` }, "Details"));
  }

  /** No index yet: the bundled example, and the way to bring a book. */
  function firstRun() {
    const then = ["Index a book of your own from ", h("a", { href: "#/library" }, "your library"), "."];
    return h("section.home-first", exampleCard(demo, { then }) || h("p.home-then", ...then));
  }

  /** The rest of the library, second: a few books with no index yet and the way to all of them. */
  function side(rest) {
    const bo = rest.filter((b) => b.source === "bookorbit");
    // Worth indexing first: the next book of a series that already has one, then books finished in Book Orbit.
    const indexedSeries = new Map();
    for (const b of data.books) if (b.status !== "missing" && b.series?.name) {
      const n = b.series.index == null || b.series.index === "" ? NaN : Number(b.series.index);
      indexedSeries.set(b.series.name, Math.max(indexedSeries.get(b.series.name) ?? -Infinity, Number.isFinite(n) ? n : -Infinity));
    }
    // Only the first book after the last indexed one counts as "next".
    const next = new Map();
    for (const b of rest) {
      const top = b.series?.name ? indexedSeries.get(b.series.name) : undefined;
      const n = b.series?.index == null || b.series.index === "" ? NaN : Number(b.series.index);
      if (top !== undefined && top > -Infinity && Number.isFinite(n) && n > top && !(next.get(b.series.name)?.n <= n)) next.set(b.series.name, { n, key: b.key });
    }
    const why = (b) => {
      if (b.series?.name && next.get(b.series.name)?.key === b.key) return `Next in ${b.series.name}`;
      if (b.finished) return "Finished in Book Orbit";
      return null;
    };
    const rank = (b) => { const w = why(b); return w?.startsWith("Next") ? 0 : w ? 1 : b.cover ? 2 : 3; };
    const shown = rest.filter((b) => b.canBuild && !titleIsNumber(b.title))
      .sort((x, y) => rank(x) - rank(y) || (Number(x.series?.index) || 0) - (Number(y.series?.index) || 0) || x.title.localeCompare(y.title))
      .slice(0, SIDE_MAX);
    return h("aside.home-side", { "aria-labelledby": "home-side-head" },
      h("div.home-side-head",
        h("h2.home-sub", { id: "home-side-head" }, "Library"),
        data.books.length ? h("a.link.home-browse", { href: "#/library?show=missing" }, "Browse all", icon("chevron")) : null),
      h("p.home-side-line", rest.length
        ? `${plural(rest.length, "book")} without an index${bo.length ? `, ${fmtInt(bo.length)} from Book Orbit` : ""}. Choose one to build its companion.`
        : data.books.length ? "Every book in your library has an index." : "No books in your library yet."),
      shown.length ? h("ul.home-side-list", shown.map((b) =>
        h("li", h("a.home-side-row", { href: `#/library?book=${encodeURIComponent(b.key)}` },
          cover(b, "xs"),
          h("span.home-side-text", h("span.home-side-title", b.title),
            why(b) ? h("span.home-side-why", why(b)) : authors(b) ? h("span.home-side-author", authors(b)) : null))))) : null,
      h("div.home-side-actions",
        data.books.length ? h("a.btn.small", { href: "#/library" }, icon("library"), "Browse library")
          : h("label.btn.small", { for: "home-upload" }, icon("upload"), "Add an EPUB"),
        data.books.some((x) => x.source === "bookorbit") ? null : h("a.btn.small", { href: "#/settings/bookorbit" }, "Connect Book Orbit")));
  }

  const off = onReading(() => { if (data) paint(); });
  load();
  return () => { disposed = true; clearTimeout(timer); off(); };
}
