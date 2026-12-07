// Search and bookmarks in the Book view: the buttons on the progress line and the sheet they open.
//
// The rules are in booksearch.js (dependency-free, tested in Node). Here: the page. Spoilers (SPEC §7.4): the search reads
// only the text up to the block being read (the chapters before it whole, its own chapter cut at that block; text past
// it is never kept, counted or shown), every chapter is named by the Reader's shown-chapter rule, and a bookmark ahead
// of the position shows no text. Everything is built with textContent (the h() helper).

import { api } from "./api.js";
import { bookmarkAt, bookmarkQuestion, bookmarkRows, cleanNote, cleanQuery, countLine, cutCache, groupByChapter, isAhead, MAX_NOTE, searchable, searchChapters } from "./booksearch.js";

const HIT_STYLE = "@keyframes lk-hit{0%,35%{background:rgba(224,160,70,.42)}100%{background:rgba(224,160,70,0)}}.lk-hit{animation:lk-hit 2.6s ease-out 1;border-radius:3px}";

/**
 * @param {object} d  { h, icon, sheet, toast, confirmDialog }
 * @param {object} o  the Reader's side
 *   key()            the index key
 *   atSeq()          the block being read (integer), or null when unknown
 *   at()             the position as the server is told it (api.readChapter's `at`)
 *   chapterOf(seq)   { n, name, lastSeq }: the map chapter holding seq, `name` by the shown-chapter rule
 *   cfi()            the page's CFI or null
 *   pAt(seq)         the fraction of words before block seq
 *   goTo(seq)        move the Reader there (moveTo and its questions); resolves when the move was taken or refused
 *   canUse()         the Book view is on with the exact map
 *   root             read.js's root (for the page's document)
 */
export function createBookTools(d, o) {
  const { h, icon, sheet, toast, confirmDialog } = d;
  const st = { key: null, list: null, loading: null, cache: new Map(), sh: null, tab: "search", query: "", whole: false, gen: 0 };

  const searchBtn = h("button.btn.quiet.bk-btn.bk-search", { type: "button", "aria-haspopup": "dialog", "aria-label": "Search this book", title: "Search this book", on: { click: (ev) => { ev.currentTarget.focus({ preventScroll: true }); openSheet("search"); } } }, icon("search"), h("span.bk-btn-label", "Search"));
  const markBtn = h("button.btn.quiet.bk-btn.bk-mark", { type: "button", title: "Bookmark this page", "aria-label": "Bookmark this page", on: { click: (ev) => { ev.currentTarget.focus({ preventScroll: true }); markHere(); } } }, icon("bookmark"), h("span.bk-btn-label", "Bookmark"));

  // ---- bookmarks, kept on the server per index ----
  async function load(force = false) {
    const key = o.key();
    if (st.key !== key) { st.key = key; st.list = null; st.loading = null; st.cache.clear(); }
    if (st.list && !force) return st.list;
    if (!st.loading || force) {
      (st.loading = api.bookmarks(key).then((r) => { if (st.key === key) st.list = Array.isArray(r?.bookmarks) ? r.bookmarks : []; return st.list; }).catch(() => { if (st.key === key) st.list = st.list || []; return st.list; }));
    }
    return st.loading;
  }
  function paintMark() {
    const seq = o.atSeq();
    const on = Boolean(st.list && Number.isInteger(seq) && bookmarkAt(st.list, clamp(seq)));
    markBtn.classList.toggle("on", on);
    markBtn.setAttribute("aria-pressed", String(on));
    markBtn.title = on ? "Bookmarked. Show bookmarks" : "Bookmark this page";
    markBtn.setAttribute("aria-label", markBtn.title);
  }
  const clamp = (seq) => Math.min(seq, o.lastSeq?.() ?? seq);
  async function markHere() {
    const at = o.atSeq();
    if (!Number.isInteger(at) || !o.canUse()) return;
    await load();
    const seq = clamp(at);
    if (bookmarkAt(st.list, seq)) { openSheet("marks"); return; }
    const key = o.key();
    let row;
    try { row = await api.addBookmark(key, { seq, ...(o.cfi() ? { cfi: o.cfi() } : {}), p: o.pAt(seq) }); }
    catch (e) { toast(e?.status === 422 && e.message ? e.message : "Couldn't add the bookmark.", "error"); return; }
    if (st.key !== key) return;
    st.list = [...(st.list || []), row];
    paintMark(); paintMarks();
    toast(`Bookmarked in ${o.chapterOf(seq)?.name || "the book"}.`, "ok", { action: { label: "Undo", run: () => removeRow(row.id, { quiet: true }) } });
  }
  async function removeRow(id, { quiet = false } = {}) {
    const key = o.key();
    const was = st.list;
    st.list = (st.list || []).filter((b) => b.id !== id);
    paintMark(); paintMarks();
    try { await api.deleteBookmark(key, id); }
    catch { if (st.key === key) { st.list = was; paintMark(); paintMarks(); } toast("Couldn't delete the bookmark.", "error"); return; }
    if (!quiet) { /* the row is simply gone */ }
  }
  async function saveNote(row, text) {
    const note = cleanNote(text);
    if (note === (row.note || "")) return true;
    try { const r = await api.noteBookmark(o.key(), row.id, note); st.list = (st.list || []).map((b) => (b.id === row.id ? { ...b, ...r } : b)); return true; }
    catch { toast("Couldn't save the note.", "error"); return false; }
  }

  // ---- the book's text up to the position, for search ----
  /** A chapter's blocks, cut at `upto`: nothing after it is ever kept. */
  async function chapterText(n, upto) {
    const key = o.key();
    const hit = st.cache.get(n);
    if (hit && hit.key === key && (hit.upto >= upto || hit.whole)) return hit.blocks;
    const r = await api.readChapter(key, { chapter: n, at: o.at() });
    const last = Number.isInteger(r?.chapter?.lastSeq) ? r.chapter.lastSeq : Infinity;
    const blocks = (Array.isArray(r?.blocks) ? r.blocks : []).filter((b) => Number.isInteger(b?.seq) && typeof b.text === "string" && b.seq <= upto).map((b) => ({ seq: b.seq, text: b.text }));
    st.cache.set(n, { key, blocks, upto, whole: last <= upto });
    return blocks;
  }
  async function loadAll(upto, gen) {
    const list = searchable(o.chapters?.(), upto);
    const out = [];
    for (let i = 0; i < list.length; i += 4) {
      out.push(...(await Promise.all(list.slice(i, i + 4).map((c) => chapterText(c.n, upto).then((blocks) => ({ n: c.n, blocks })).catch(() => ({ n: c.n, blocks: [] }))))));
      if (gen !== st.gen) return null;
    }
    return out;
  }
  /** Nothing past the position stays kept: a move back cuts every cached chapter at once. */
  function trim(at) { for (const [n, e] of st.cache) st.cache.set(n, cutCache(e, at)); }

  // ---- the sheet ----
  let ui = null;
  function openSheet(tab) {
    if (!o.canUse() || !Number.isInteger(o.atSeq())) return;
    if (st.sh) { choose(tab); ui.field.focus?.(); return; }
    st.tab = tab;
    const field = h("input.input.bks-field", { type: "search", placeholder: "Search up to where you are", "aria-label": "Search the book up to where you are", autocomplete: "off", autocapitalize: "off", spellcheck: "false", enterkeyhint: "search", value: st.query });
    const whole = h("input", { type: "checkbox", checked: st.whole, on: { change: () => { st.whole = whole.checked; run(); } } });
    const status = h("p.bks-status", { role: "status", "aria-live": "polite" });
    const results = h("div.bks-results");
    const searchPane = h("div.bks-pane", h("div.bks-bar", field, h("label.bks-whole", whole, h("span", "Whole words"))), status, results);
    const marksPane = h("div.bks-pane", h("div.bks-marks"));
    const tabs = h("div.bk-comp-tabs.bks-tabs", { role: "tablist", "aria-label": "Search and bookmarks" },
      ...[["search", "Search"], ["marks", "Bookmarks"]].map(([k, label]) => h("button", { type: "button", role: "tab", id: `bks-tab-${k}`, "aria-controls": `bks-pane-${k}`, on: { click: () => choose(k), keydown: (ev) => {
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft" || ev.key === "Home" || ev.key === "End") { ev.preventDefault(); const to = k === "search" ? "marks" : "search"; choose(to); tabs.querySelector(`#bks-tab-${to}`).focus(); }
      } } }, label)));
    searchPane.id = "bks-pane-search"; searchPane.setAttribute("role", "tabpanel"); searchPane.setAttribute("aria-labelledby", "bks-tab-search");
    marksPane.id = "bks-pane-marks"; marksPane.setAttribute("role", "tabpanel"); marksPane.setAttribute("aria-labelledby", "bks-tab-marks");
    const body = h("div.bks-body", tabs, searchPane, marksPane);
    let timer = 0, lastAt = o.atSeq();
    field.addEventListener("input", () => { st.query = field.value; clearTimeout(timer); timer = setTimeout(run, 220); });
    field.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); clearTimeout(timer); run(); } });
    // The position can move while the sheet is open (a sync, the ruler): what is shown follows it, never keeping a result past it.
    const watch = setInterval(() => { const a = o.atSeq(); if (a !== lastAt) { lastAt = a; if (!Number.isInteger(a)) { st.sh?.close(true); return; } run(); paintMarks(); paintMark(); } }, 400);
    ui = { field, status, results, searchPane, marksPane, tabs, run: () => run() };
    st.sh = sheet({ title: "Search and bookmarks", content: body, className: "bks-sheet", focus: tab === "search" ? field : null,
      onClose: () => { clearInterval(watch); clearTimeout(timer); st.gen++; st.sh = null; ui = null; } });
    choose(tab);
    if (tab === "search") run();
  }
  function choose(tab) {
    st.tab = tab;
    if (!ui) return;
    ui.searchPane.hidden = tab !== "search"; ui.marksPane.hidden = tab !== "marks";
    ui.tabs.querySelectorAll("button").forEach((b) => { const on = b.id === `bks-tab-${tab}`; b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1; });
    if (tab === "marks") { load().then(() => { paintMarks(); paintMark(); }); paintMarks(); }
    else run();
  }
  async function run() {
    if (!ui) return;
    const gen = ++st.gen;
    const upto = o.atSeq();
    const q = cleanQuery(st.query);
    ui.results.replaceChildren();
    if (!q) { ui.status.textContent = st.query.trim() ? "Type at least two letters." : ""; return; }
    if (!Number.isInteger(upto)) return;
    ui.status.textContent = "Searching…";
    const chapters = await loadAll(upto, gen);
    if (!chapters || gen !== st.gen || !ui) return;
    const now = o.atSeq();
    const r = searchChapters(chapters, q, { atSeq: Number.isInteger(now) ? Math.min(now, upto) : -1, whole: st.whole });
    ui.status.textContent = countLine(r.total, r.results.length);
    const frag = [];
    for (const g of groupByChapter(r.results)) {
      const name = o.chapterOf(g.items[0].seq)?.name || `Section ${g.n}`;
      frag.push(h("section.bks-group", h("h3.bks-chap", name),
        h("ul.bks-list", g.items.map((it) => h("li", h("button.bks-hit", { type: "button", on: { click: () => go(it.seq, true) } },
          h("span.bks-snip", it.snip.before, h("mark", it.snip.match), it.snip.after)))))));
    }
    ui.results.replaceChildren(...frag);
  }
  async function go(seq, hit = false) {
    // Asked again now: the position may have moved back since the row was drawn.
    if (isAhead(seq, o.atSeq()) && !(await confirmDialog({ ...bookmarkQuestion({ chapter: o.chapterOf(seq)?.name || "" }), danger: false }))) return;
    st.sh?.close(true);
    await o.goTo(seq);
    if (hit) flash(seq);
  }
  /** The block briefly lit in the page: a class on it, no layout change. */
  function flash(seq, tries = 12) {
    const view = o.root.querySelector("foliate-view");
    const docs = (view?.renderer?.getContents?.() || []).map((c) => c.doc).filter(Boolean);
    for (const doc of docs) {
      const el = doc.querySelector(`[data-lk-seq="${seq}"]`);
      if (!el) continue;
      if (!doc.querySelector("style[data-lk-hit]")) { const s = doc.createElement("style"); s.dataset.lkHit = "1"; s.textContent = HIT_STYLE; (doc.head || doc.documentElement).append(s); }
      el.classList.remove("lk-hit"); void el.offsetWidth; el.classList.add("lk-hit");
      setTimeout(() => el.classList.remove("lk-hit"), 2800);
      return;
    }
    if (tries > 0) setTimeout(() => flash(seq, tries - 1), 150);
  }

  // ---- the bookmarks list ----
  function paintMarks() {
    if (!ui) return;
    const box = ui.marksPane.querySelector(".bks-marks");
    const at = o.atSeq();
    const here = Number.isInteger(at) ? clamp(at) : null;
    const textOf = (seq) => { if (isAhead(seq, at)) return null; for (const c of st.cache.values()) { const b = c.blocks.find((x) => x.seq === seq); if (b) return b.text; } return null; };
    const rows = bookmarkRows(st.list, { atSeq: Number.isInteger(at) ? at : null, textOf, chapterOf: (seq) => o.chapterOf(seq) });
    // A bookmark's first words are text before the position: fetch the chapters it needs (never one past the position).
    for (const r of rows) if (!r.ahead && !r.text && !textOf(r.seq)) {
      const ch = o.chapterOf(r.seq);
      if (ch && !st.fetching?.has(ch.n)) { (st.fetching ||= new Set()).add(ch.n); chapterText(ch.n, here).then(() => { st.fetching.delete(ch.n); paintMarks(); }).catch(() => st.fetching.delete(ch.n)); }
    }
    const add = h("button.btn.bks-add", { type: "button", disabled: here == null || Boolean(bookmarkAt(st.list, here)), on: { click: () => markHere() } }, icon("bookmark"),
      h("span", here != null && bookmarkAt(st.list, here) ? "This page is bookmarked" : "Bookmark this page"));
    const focused = box.contains(document.activeElement) ? document.activeElement.dataset?.id || document.activeElement.closest?.("[data-id]")?.dataset.id : null;
    box.replaceChildren(add, rows.length ? h("ul.bks-marklist", rows.map((r) => markRow(r))) : h("p.bks-empty", st.list ? "No bookmarks yet." : "Loading…"));
    if (focused) box.querySelector(`[data-id="${focused}"] .bks-go`)?.focus({ preventScroll: true });
  }
  function markRow(r) {
    const li = h("li.bks-mark", { class: r.ahead ? "ahead" : "", dataset: { id: r.id } });
    const goBtn = h("button.bks-go", { type: "button", on: { click: () => jump(r) } },
      h("span.bks-mark-chap", r.chapter || "Bookmark"),
      r.ahead ? h("span.bks-mark-text.quiet", "Ahead of where you are") : (r.text ? h("span.bks-mark-text", r.text) : null),
      r.note ? h("span.bks-mark-note", r.note) : null);
    const noteBtn = r.ahead ? null : h("button.icon-btn.bks-edit", { type: "button", "aria-label": r.note ? "Edit the note" : "Add a note", title: r.note ? "Edit the note" : "Add a note", on: { click: () => editNote(li, r) } }, icon("pen"));
    const del = h("button.icon-btn.bks-del", { type: "button", "aria-label": "Delete the bookmark", title: "Delete the bookmark", on: { click: () => removeRow(r.id) } }, icon("trash"));
    li.append(...[goBtn, noteBtn, del].filter(Boolean));
    return li;
  }
  function editNote(li, r) {
    if (li.querySelector(".bks-note")) return;
    const input = h("input.input.bks-note", { type: "text", maxlength: String(MAX_NOTE), value: r.note, "aria-label": "Note", placeholder: "A note" });
    let done = false;
    const finish = async (save) => {
      if (done) return; done = true;
      if (save) await saveNote(r, input.value);
      paintMarks();
      ui?.marksPane.querySelector(`[data-id="${r.id}"] .bks-edit`)?.focus({ preventScroll: true });
    };
    input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); finish(true); } else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); finish(false); } });
    input.addEventListener("blur", () => finish(true));
    li.append(input);
    input.focus();
  }
  const jump = (r) => go(r.seq, false);

  return {
    searchBtn, markBtn,
    /** The buttons for the progress line; the bookmark list is fetched once the Book view is on. */
    buttons() { if (o.canUse()) { load().then(paintMark); paintMark(); } return [searchBtn, markBtn]; },
    /** The position moved (called from the Reader's paint, synchronously): cut what is kept and redraw the open sheet now. */
    refresh() {
      const at = o.atSeq();
      if (Number.isInteger(at)) trim(at); else st.cache.clear();
      paintMark();
      if (!ui) return;
      if (!Number.isInteger(at) || !o.canUse()) { st.sh?.close(true); return; }
      ui.run(); paintMarks();
    },
    close() { st.sh?.close(true); },
  };
}
