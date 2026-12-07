// The book page and the series page: a breadcrumb, a compact head, label / value rows on hairlines, and tables.
import { api } from "./api.js";
import { parseHash, setAppbarTitle } from "./app.js";
import { bookNo, buildDialog, builtWith, cover, modal, NO_EPUB, numWord, startBuild, statusChip } from "./build.js";
import { picturesForm } from "./art.js";
import { loadBookStyle, pictureStyleRow } from "./bookpreviews.js";
import { cleanRemoved, removedAgo, finishedMemoryKey, removedAt, removedCaption } from "./artremoved.js";
import { rememberedFinished } from "./finished.js";
import { withPosition } from "./serverat.js";
import { openShare } from "./community.js";
import { clear, crumbs, fmtInt, h, icon, loadError, loading, STATUS_LABEL, toast } from "./dom.js";
import { rowAction } from "./library.js";
import { chapterShown, placed, totalsShown } from "./chaptershown.js";
import { reachOf, titlesRevealed } from "./reading.js";
import { titlesToggle } from "./chaptertitles.js";

const when = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");
const KIND_LABEL = { fiction: "Fiction", "non-fiction": "Non-fiction", "self-help": "Self-help" };
/** "Recently removed pictures": a row under Picture style, only when the server lists something. Restore is the undo route. */
function removedRow(key, at) {
  const box = h("div.rm-wrap");
  let gone = false;
  // The position is the Reading list's, turned into the server's query; unknown: nothing is asked and nothing shown.
  let pos = null;
  async function load() {
    if (!removedAt(at)) return;
    if (!pos) {
      // the earlier books this browser marked finished are kept under the series id and the series book key (as the Reader does)
      let mem = null;
      try { mem = finishedMemoryKey((await api.library())?.indexes, key); } catch { mem = null; }
      if (gone) return;
      pos = removedAt(at, mem ? rememberedFinished(window.localStorage, mem.seriesId, mem.book) || [] : []);
    }
    let list = [];
    try { const r = await api.artRemoved(key, pos); list = cleanRemoved(r, key); } catch { list = []; }
    if (gone) return;
    paint(list);
  }
  function paint(list) {
    if (!list.length) { clear(box); return; }
    clear(box, row("Recently removed pictures", h("ul.rm-list", list.map((it) => {
      const err = h("p.hint.field-error", { role: "alert" });
      const btn = h("button.btn", { type: "button" }, "Restore");
      btn.addEventListener("click", async () => {
        btn.disabled = true; err.textContent = "";
        try { await api.undo(key, it.entry); toast("Picture restored"); await load(); }
        catch (e) { err.textContent = e.message; btn.disabled = false; }
      });
      const caption = removedCaption(it);
      return h("li.rm-item",
        it.url ? h("img.rm-thumb", { src: withPosition(it.url, pos, key), alt: "", width: 48, height: 48, loading: "lazy", decoding: "async", on: { error: (e) => e.target.remove() } }) : h("span.rm-thumb"),
        h("div.rm-text", h("span.rm-cap", caption), h("span.subtle.rm-when", removedAgo(it.at)), err),
        btn);
    }))));
  }
  load();
  return { el: box, dispose() { gone = true; } };
}

const row = (label, value, action = null) => h("div.set-row", h("span.set-lbl", label), h("div.set-val", value), action ? h("div.set-act", action) : null);

export function mountBook(root) {
  const key = decodeURIComponent(parseHash().parts[0] || "");
  const wrap = h("div.page.book-page");
  root.append(wrap);
  let timer, painted = false, building = false, disposed = false, sig = "";
  let previews = null, removed = null;   // the Picture style row of the version shown (its own poll while a previews run draws)
  clear(wrap, loading("Opening the book…"));

  /** `force` repaints even while the series form has focus (after the form or a version change saved). */
  async function load({ force = false } = {}) {
    let b;
    try { b = await api.book(key); } catch (e) {
      if (disposed) return;
      if (painted) {   // a failed background reload keeps what is shown, silently, and tries again while it is building
        if (building) { clearTimeout(timer); timer = setTimeout(load, 5000); }
        return;
      }
      if (e.status === 404) return clear(wrap, h("div.load-error.start", h("h2", "Book not found"),
        h("p.muted", "This book isn't in the library any more."), h("a.btn.primary", { href: "#/library" }, "Back to the library")));
      const failed = loadError("open the book", e, () => { clear(wrap, loading("Opening the book…")); load(); });
      failed.classList.add("start");
      return clear(wrap, failed);
    }
    if (disposed) return;
    painted = true; building = b.status === "building";
    // A background reload repaints only when something changed, and waits while the series form is being edited:
    // it tries again in 5 s, so a run that ends meanwhile still shows. A save forces the repaint.
    const next = JSON.stringify(b);
    const editing = wrap.querySelector(".series-form")?.contains(document.activeElement);
    clearTimeout(timer);
    if (next !== sig && (force || !editing)) { sig = next; paint(b); }
    else if (next !== sig) { timer = setTimeout(load, 5000); return; }
    if (b.status === "building") timer = setTimeout(load, 5000);
  }

  function paint(b) {
    const d = b.versions.find((v) => v.isDefault);
    const missing = b.preflight?.missingEarlier || [];
    const absent = b.preflight?.notInLibrary || [];
    const through = d && d.throughSeq != null ? d.throughSeq : -1;
    // A chapter after where the person is (their Reading list position for this book, or Finished) is named by its
    // number only; with no known position every chapter is (chaptershown.js).
    const at = reachOf(b);
    // Entry and detail totals only once the book is finished (every version's, or none: one column set for the table).
    const totals = b.versions.length > 0 && b.versions.every((v) => totalsShown(at, v));
    const chapters = placed(b.chapters || [], b.words || null);
    const named = (c) => chapterShown(c, at);
    const story = chapters.filter((c) => c.story !== false);
    const kind = d?.bookKind;
    previews?.dispose();
    previews = d ? pictureStyleRow(d.key, row) : null;
    removed?.dispose();
    removed = d ? removedRow(d.key, at) : null;

    const seriesForm = b.source === "upload" ? (() => {
      const name = h("input.input", { id: "s-name", value: b.series?.name || "", placeholder: "Series name, e.g. Sherlock Holmes", "aria-label": "Series name" });
      const index = h("input.input.w-90", { id: "s-index", value: b.series?.index || "", placeholder: "No.", inputmode: "decimal", "aria-label": "Number in the series" });
      return h("form.series-form", { on: { submit: async (e) => {
        e.preventDefault();
        try { await api.setSeries(b.key, name.value, index.value); toast(name.value ? "Series saved" : "Removed from series"); sig = ""; load({ force: true }); }
        catch (ex) { toast(ex.message, "error"); }
      } } }, name, index, h("button.btn", { type: "submit" }, "Save"));
    })() : null;

    const seriesValue = b.seriesInfo
      ? h("ul.series-books", b.seriesInfo.books.map((x) => h(`li${x.key === b.key ? ".here" : ""}`,
        h("span.subtle.num", `${x.series.index ?? "?"}.`),
        h("a", { href: `#/book/${encodeURIComponent(x.key)}`, "aria-current": x.key === b.key ? "page" : null }, x.title),
        statusChip(x))))
      : null;

    const main = b.status === "building"
      ? h("a.btn", { href: `#/studio/job/${b.job.id}` }, "View progress")
      : h(`button.btn${d ? "" : ".primary"}`, { type: "button", disabled: !b.canBuild, on: { click: () => startBuild(b) } },
        b.versions.length ? "Rebuild index" : "Build index");

    setAppbarTitle(b.title);
    clear(wrap,
      crumbs([{ label: "Library", href: "#/library" },
        ...(b.seriesInfo ? [{ label: b.seriesInfo.name, href: `#/series/${encodeURIComponent(b.seriesInfo.id)}` }] : []),
        { label: b.title }]),
      h("header.bk-head",
        cover(b, "sm"),
        h("div.bk-head-main",
          h("h1", b.title),
          h("p.by", [b.authors.join(", ") || "Unknown author", b.series ? `${b.series.name}${bookNo(b.series) ? `, ${bookNo(b.series)}` : ""}` : null].filter(Boolean).join(", ")),
          h("div.btns",
            d ? h("a.btn.primary", { href: `#/reader?i=${encodeURIComponent(d.key)}` }, "Read") : null,
            main,
            d && b.canBuild && b.status !== "building" ? picturesButton(d, b) : null,
            d ? h("a.btn.quiet", { href: `/api/library/${encodeURIComponent(d.key)}`, download: "" }, icon("download"), "Download index") : null))),
      missing.length ? h("div.notice.warn", h("div",
        `${missing.length === 1 ? `Book ${numWord(missing[0].index)}, ${missing[0].title},` : `${missing.length} earlier books`} ${missing.length === 1 ? "has" : "have"} no index yet. `,
        "Build ", missing.length === 1 ? "it" : "them", " first so this book can build on them.")) : null,
      absent.length ? h("div.notice.warn", h("div",
        `Book${absent.length === 1 ? "" : "s"} ${absent.map(numWord).join(", ")} of ${b.series.name} ${absent.length === 1 ? "isn't" : "aren't"} in your library, so this book can't build on ${absent.length === 1 ? "it" : "them"}. `,
        h("a", { href: "#/settings/bookorbit" }, "Connect Book Orbit"), " or add the EPUB.")) : null,
      !b.canBuild ? h("div.notice.info", h("div", NO_EPUB)) : null,

      h("div.set-rows",
        row("Index", h("span", statusChip(b), d?.model ? h("span.subtle", ` ${builtWith(d.model)[0].toUpperCase()}${builtWith(d.model).slice(1)}.`) : null)),
        story.length ? row("Coverage", h("div.coverage-wrap",
          h("div.coverage-strip", { role: "img", "aria-label": d ? (d.complete ? "The whole story is covered" : `Covered up to ${chapters.filter((c) => c.story !== false && c.start <= through).length} of ${story.length} chapters`) : "Nothing covered yet" },
            chapters.filter((c) => c.words > 0).map((c) => {
              if (c.story === false) return h("span.cov.extra", { title: `${named(c)}: not part of the story` });
              const covered = d && (d.complete || c.start <= through);
              return h(`span.cov${covered ? ".on" : ""}`, { title: `${named(c)}${covered ? ": covered" : ": not yet"}` });
            })),
          h("div.coverage-ends", h("span", named(story[0])), h("span", named(story[story.length - 1]))))) : null,
        row("Book", [b.words ? `${fmtInt(b.words)} words` : null, story.length ? `${fmtInt(story.length)} chapters` : null].filter(Boolean).join(", ") || "Unknown length"),
        kind ? row("Kind", KIND_LABEL[kind] || kind) : null,
        row("From", b.source === "bookorbit" ? "Book Orbit" : "Uploaded here"),
        row(b.seriesInfo ? "In this series" : "Series", seriesValue || seriesForm || "Standalone"),
        b.seriesInfo && seriesForm ? row("Change series", seriesForm) : null,
        previews?.el,
        removed?.el),

      h("section.page-sec", { "aria-labelledby": "versions-h" },
        h("h2#versions-h", "Versions"),
        b.versions.length ? h("div.table-wrap", h("table.data.versions",
          h("thead", h("tr", ["Version", "Covers", ...(totals ? ["Entries", "Details"] : []), "Updated"].map((t) => h("th", { scope: "col" }, t)),
            h("th", { scope: "col" }, h("span.sr-only", "Actions")))),
          h("tbody", b.versions.map((v) => h(`tr${v.isDefault ? ".selected" : ""}`,
            h("td.c-ver", h("b", v.model || "Unknown"), h("span.subtle", `${v.source === "community" ? `, shared by ${v.sharedBy || "someone"}` : v.source === "generated" ? ", built here" : `, from ${v.source}`}${v.isDefault ? ", used for reading" : ""}`)),
            h("td.c-cov", v.complete ? "Whole book" : v.coverage != null ? `${v.coverage}%` : "Partial"),
            totals ? [h("td.num.c-n", fmtInt(v.entities)), h("td.num.c-n", fmtInt(v.facts)),
              h("td.c-counts", `${fmtInt(v.entities)} ${v.entities === 1 ? "entry" : "entries"}, ${fmtInt(v.facts)} ${v.facts === 1 ? "detail" : "details"}`)] : null,
            h("td.c-upd", when(v.updated)),
            h("td.cell-actions",
              h("a", { href: `#/reader?i=${encodeURIComponent(v.key)}` }, "Read"),
              v.isDefault ? null : h("button.linkish", { type: "button", on: { click: async () => {
                try { await api.setDefault(b.key, v.key); toast("Default version changed"); sig = ""; load({ force: true }); } catch (e) { toast(e.message, "error"); }
              } } }, "Make default"),
              v.source === "generated" ? h("button.linkish", { type: "button", on: { click: () => openShare(v.key, b.title) } }, "Share") : null,
              v.source === "community" ? h("button.linkish", { type: "button", on: { click: async () => {
                try { await api.communityUninstall(v.key); toast("Removed"); sig = ""; load({ force: true }); } catch (e) { toast(e.message, "error"); }
              } } }, "Remove") : null)))))) : h("p.muted", "No index yet."),
        b.versions.length > 1 ? h("p.hint", "The default version is what the Reader and connected apps receive.") : null),

      b.runs.length ? h("section.page-sec", { "aria-labelledby": "runs-h" },
        h("h2#runs-h", "Runs"),
        h("div.table-wrap", h("table.data",
          h("thead", h("tr", h("th", { scope: "col" }, "State"), h("th", { scope: "col" }, "Model"), h("th", { scope: "col" }, "Started"))),
          h("tbody", b.runs.map((j) => h("tr",
            h("td", h(`span.badge.${j.status}`, STATUS_LABEL[j.status] || j.status)),
            h("td", h("a", { href: `#/studio/job/${j.id}` }, j.config.model || "Default model")),
            h("td.subtle", new Date(j.created * 1000).toLocaleString()))))))) : null);
  }

  /** "Add pictures" (or "More pictures" once the index has an art set): the Pictures choices in a small dialog that starts
   *  an "Add pictures" run on the index as it is, then opens that run. */
  function picturesButton(d, b) {
    const btn = h("button.btn.quiet", { type: "button", on: { click: () => openPictures(d, b) } }, icon("sparkle"), h("span.lbl", "Add pictures"));
    // Whether the book has pictures comes from the stored-files inventory (SPEC §7.5), not from a manifest: no picture or prompt is fetched.
    api.artSets().then((sets) => { if (Array.isArray(sets) && sets.some((e) => e.key === d.key && e.styles?.length) && btn.isConnected) btn.querySelector(".lbl").textContent = "More pictures"; }).catch(() => {});
    return btn;
  }
  function openPictures(d, b) {
    const m = modal("Add pictures", { width: 640 });
    // The chapter rows: a chapter past where the person is by its number only, until "Show chapter titles" (the same
    // per-book flag as the Runs monitor's "I've read this book") says otherwise. Rows are matched by plan number `n`.
    const at = reachOf(b);
    const byN = new Map(placed(b.chapters || [], b.words || null).map((c) => [c.n, c]));
    const chapterName = (c) => (titlesRevealed(b.localId) ? c.title : chapterShown(byN.get(c.n) || { n: c.n, title: c.title }, at));
    // Start is off while nothing would be drawn; the form's estimate line says why ("Choose at least one chapter, or portraits.").
    let start = null, sending = false;
    const err = h("p.hint.field-error", { role: "alert" });
    const form = picturesForm({ always: true, idPrefix: "bk-art", chapters: true, chapterName,
      titlesControl: titlesToggle(b.localId, () => form.renameChapters()), book: d.key, bookStyle: loadBookStyle(d.key).then((x) => x?.style || null), estimate: (q) => api.artEstimate({ key: d.key, build: 1, ...q }),
      onChange: () => { if (start && !sending) { start.disabled = off(); err.textContent = ""; } } });
    // Off until the image providers are known and there is one, and while the choices draw nothing.
    const off = () => Boolean(form.reason() || !form.ready());
    start = h("button.btn.primary", { type: "button", disabled: true, on: { click: async () => {
      const art = form.config();
      if (!art) { err.textContent = form.reason() || form.unready() || "Pictures can't be drawn yet."; return; }
      if (form.reason()) { err.textContent = form.reason(); return; }
      sending = true;
      start.disabled = true; err.textContent = "";
      try {
        const job = await api.artRun(d.key, art);
        m.close();
        toast("Drawing pictures");
        if (job?.id) location.hash = `#/studio/job/${encodeURIComponent(job.id)}`;
      } catch (e) {
        // A missing image key or text model: the sentence says which, and the link goes where it is added.
        err.replaceChildren(e.message, ...(e.code === "no-key" ? [" ", h("a", { href: "#/settings/cloud" }, "Open Settings")] : []));
        sending = false; start.disabled = off();
      }
    } } }, icon("sparkle"), "Start drawing");
    m.body.append(h("p.muted", { style: { margin: 0 } }, "Pictures for the index as it is now, drawn one chapter at a time. The image provider sees only the written prompts."),
      form.el, err, h("div.confirm-actions", h("button.btn", { type: "button", on: { click: () => m.close() } }, "Cancel"), start));
  }

  load();
  return () => { disposed = true; clearTimeout(timer); previews?.dispose(); removed?.dispose(); };
}

export function mountSeries(root) {
  const id = decodeURIComponent(parseHash().parts[0] || "");
  const wrap = h("div.page.series-page");
  root.append(wrap);
  let timer, painted = false, building = false, disposed = false, sig = "";
  clear(wrap, loading("Loading the series…"));

  async function load() {
    let data;
    try { data = await api.catalog(); } catch (e) {
      if (disposed) return;
      if (painted) {   // a failed background reload keeps what is shown, silently, and tries again while it is building
        if (building) { clearTimeout(timer); timer = setTimeout(load, 5000); }
        return;
      }
      const failed = loadError("load the series", e, () => { clear(wrap, loading("Loading the series…")); load(); });
      failed.classList.add("start");
      return clear(wrap, failed);
    }
    if (disposed) return;
    painted = true;
    const g = data.series.find((x) => x.id === id);
    if (!g) return clear(wrap, h("div.load-error.start", h("h2", "Series not found"),
      h("p.muted", "None of the books in your library belongs to this series any more."), h("a.btn.primary", { href: "#/library" }, "Back to the library")));
    const byKey = Object.fromEntries(data.books.map((b) => [b.key, b]));
    const books = g.books.map((k) => byKey[k]).filter(Boolean);
    clearTimeout(timer);
    building = books.some((b) => b.status === "building");
    if (building) timer = setTimeout(load, 5000);
    const next = JSON.stringify([g, books]);
    if (next === sig) return;
    sig = next;
    paint(g, books);
  }

  function paint(g, books) {
    const firstGap = books.findIndex((b) => b.status === "missing");
    // Books after the first gap were built (or would be built) without everything before them.
    const todo = books.filter((b, i) => b.canBuild && (b.status === "missing" || (firstGap >= 0 && i > firstGap && b.status !== "building")));
    const indexed = books.filter((b) => b.status === "complete" || b.status === "partial").length;
    const fromBo = books.some((b) => b.source === "bookorbit");
    const focusKey = document.activeElement?.closest?.("[data-key]")?.dataset.key;

    clear(wrap,
      crumbs([{ label: "Library", href: "#/library" }, { label: g.name }]),
      h("header.bk-head",
        h("div.bk-head-main",
          h("h1", g.name),
          h("p.by", `${numWord(books.length)[0].toUpperCase()}${numWord(books.length).slice(1)} book${books.length === 1 ? "" : "s"}${g.authors.length ? ` by ${g.authors.join(", ")}` : ""}, ${indexed === books.length ? (books.length === 1 ? "indexed" : "all indexed") : indexed ? `${numWord(indexed)} indexed` : "none indexed"}. Order ${fromBo ? "from Book Orbit" : "set here"}.`))),
      todo.length ? h("div.notice.warn.series-cta",
        h("div", `Each book's index builds on the ones before it. Finishing the series in order queues ${todo.map((b) => b.title).join(", then ")}.`),
        h("button.btn.primary", { type: "button", on: { click: () => buildDialog(todo.map((b) => ({ key: b.key, title: b.title, words: b.words })),
          { title: `Build ${g.name} in order` }) } }, todo.length === 1 ? "Build 1 book" : `Build ${todo.length} in order`)) : null,
      h("div.table-wrap", h("table.data.books",
        h("caption.sr-only", `${g.name}, in reading order`),
        h("thead", h("tr", h("th.c-num", { scope: "col" }, "Book"), h("th.c-title", { scope: "col" }, "Title"),
          h("th.c-status", { scope: "col" }, "Index"), h("th.c-act", { scope: "col" }, h("span.sr-only", "Action")))),
        h("tbody", books.map((b, i) => h("tr.book", { dataset: { key: b.key } },
          h("td.c-num.subtle.num", String(b.series?.index ?? i + 1)),
          h("td.c-title", h("span.t", cover(b, "xs"), h("span.t-text",
            h("a.t-open", { href: `#/book/${encodeURIComponent(b.key)}`, dataset: { role: "open" } }, b.title),
            h("span.t-sub", b.status === "building" ? `Building with ${b.job?.model || "the default model"}`
              : b.status === "missing" ? (b.canBuild ? (b.authors.join(", ") || "No index yet") : "No EPUB to index")
                : [(() => { const m = builtWith(b.versions.find((v) => v.isDefault)?.model); return m ? m[0].toUpperCase() + m.slice(1) : b.authors.join(", "); })(),
                  firstGap >= 0 && i > firstGap ? ". Built without an earlier book" : ""].join(""))))),
          h("td.c-status", statusChip(b)),
          h("td.c-act", (() => { const a = rowAction(b); a.removeAttribute("tabindex"); return a; })())))))));
    if (focusKey) wrap.querySelector(`[data-key="${CSS.escape(focusKey)}"] a, [data-key="${CSS.escape(focusKey)}"] button`)?.focus({ preventScroll: true });
  }
  load();
  return () => { disposed = true; clearTimeout(timer); };
}
