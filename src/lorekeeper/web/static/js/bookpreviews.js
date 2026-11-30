// A book's picture style: the style new pictures of that book start from (saved on the server per edition), chosen on
// a grid of every style drawn from a scene of this book, per image provider (web/previews.py). Reachable from the book
// page's "Picture style" row and from the Reader's menu, at any time after the build.
//
// Nothing is drawn unless the person asks: a card's Draw, "Draw the N missing", or a scene chosen with its own Draw.
// Everything said about the scene comes from the previews route (its chapter by its place among the story chapters, and
// the moments' summaries in the scene sheet: index content, shown through h() only). With the Reader's position
// (`at`: { p, finished }) the route offers moments up to it and shows a scene drawn further on only at a position that
// reaches it; without one (the book page) only the opening's moments, and a later scene reads as hidden.
import { api } from "./api.js";
import { artDefaults, imageProviders, styleLabel } from "./art.js";
import { money } from "./artestimate.js";
import { cleanBookStyle, isMissingRoute, previewsLine, styleSentence } from "./bookstyle.js";
import { confirmDialog } from "./build.js";
import { clear, h, sheet, toast } from "./dom.js";
import { bookPreviewsState, forgetBookPreviews, loadStyles, providerName, sceneChapter, sceneLine, stylePicker } from "./styles.js";

const ACTIVE = ["running", "queued", "stopping"];
const isPreviewsJob = (j, key) => j && (j.kind === "previews" || j.config?.kind === "previews") && (j.index === key || j.config?.index_key === key);
const cap1 = (t) => t.charAt(0).toUpperCase() + t.slice(1);

/** The previews run drawing for `key` now, or null. */
async function previewsJob(key) {
  try { return (await api.jobs()).find((j) => isPreviewsJob(j, key) && ACTIVE.includes(j.status)) || null; } catch { return null; }
}
const progressOf = (job) => (Array.isArray(job?.progress?.previews) ? job.progress.previews : null);
/** The book's style, checked; null for an older server (no route) or a failed request. */
export const loadBookStyle = (key) => api.bookStyle(key).then(cleanBookStyle).catch(() => null);
/** The same for the book page's row, telling "no picture style here" from a failure: { style } checked; { missing: true }
 *  when the route is not there (an older server: a 404 with no code, since this route's own errors carry one) or the book
 *  can have no pictures (404 `no-edition`: its book file is not here; `not-found`); { failed: true } for anything else
 *  (a dropped connection, a server error, an answer that is not one), which a retry may mend. */
const askBookStyle = (key) => api.bookStyle(key).then((r) => { const style = cleanBookStyle(r); return style ? { style } : { failed: true }; },
  (e) => (isMissingRoute(e) ? { missing: true } : { failed: true }));
const NO_PREVIEWS = "This book's previews couldn't be loaded.";

/** Queue a previews run; true when it was queued. The toast goes to `host` (the sheet's own stack) when given. */
async function drawPreviews(key, body, at, host = null) {
  try {
    await api.previewsDraw(key, body, at);
    toast("Drawing style previews", "ok", host ? { host } : undefined);
    forgetBookPreviews(key);
    return true;
  } catch (e) { toast(e.message, "error", host ? { host } : undefined); return false; }
}

/**
 * The book page's row for the index `key`: returns { el, dispose() }. `row(label, value, action)` builds the page's
 * label / value row. It says the book's style, a quiet line on the previews, Change (opening the sheet) and
 * "Remove previews"; while a previews run draws it follows it (every 5 s).
 */
export function pictureStyleRow(key, row) {
  const value = h("div.pv-state", h("span.subtle", "Looking…"));
  const actions = h("div.pv-acts");
  const el = row("Picture style", value, actions);
  let timer = null, gone = false, sig = "", lastStyle = null;

  async function load(fresh = false) {
    clearTimeout(timer);
    const [got, ps] = await Promise.all([askBookStyle(key), bookPreviewsState(key, { fresh })]);
    const data = ps.data, pfailed = ps.failed;
    if (gone) return;
    if (got.missing) { el.remove(); return; }   // an older server: the page says nothing
    // A failed request keeps the row: with the style known from before it stays as it was, else it says so with a retry.
    const style = got.style || lastStyle;
    if (!style) { sig = ""; paintFailed(); return; }
    lastStyle = style;
    const job = data?.drawing ? await previewsJob(key) : null;
    if (gone) return;
    const next = JSON.stringify([style, data, job?.id, progressOf(job), pfailed]);
    if (next !== sig) { sig = next; paint(style, data, job, pfailed); }
    if (data?.drawing) timer = setTimeout(() => load(true), 5000);
  }

  function paint(style, data, job, pfailed = false) {
    const focus = el.contains(document.activeElement) ? document.activeElement.dataset.act : null;
    const line = previewsLine(data, { progress: progressOf(job), names: providerName, chapter: sceneChapter });
    clear(value,
      h("span", styleSentence(style, styleLabel(artDefaults().style))),
      line ? h("span.subtle.pv-note", line, data?.drawing && job ? [" ", h("a", { href: `#/studio/job/${encodeURIComponent(job.id)}` }, "View progress")] : null) : null,
      pfailed ? h("span.subtle.pv-note", { role: "status" }, NO_PREVIEWS) : null);
    const btn = (act, label, cls, on) => h(`button.${cls}`, { type: "button", dataset: { act }, on: { click: on } }, label);
    const have = Object.keys(data?.providers || {}).length > 0;
    clear(actions,
      btn("change", "Change", "btn", () => openBookStyle(key, { onChange: () => { sig = ""; load(true); } })),
      pfailed ? btn("retry", "Try again", "btn", () => { sig = ""; load(true); }) : null,
      !data?.drawing && have ? btn("remove", "Remove previews", "linkish.danger", remove) : null);
    if (focus) (actions.querySelector(`[data-act="${focus}"]`) || actions.querySelector("button"))?.focus({ preventScroll: true });
  }

  function paintFailed() {
    const focus = el.contains(document.activeElement);
    clear(value, h("span.subtle", "The picture style could not be loaded."));
    clear(actions, h("button.btn", { type: "button", dataset: { act: "retry" }, on: { click: () => {
      clear(value, h("span.subtle", "Looking…")); load(true);
    } } }, "Try again"));
    if (focus) actions.querySelector("button")?.focus({ preventScroll: true });
  }

  async function remove() {
    if (!(await confirmDialog({ title: "Remove the style previews?", message: "The style cards for this book go back to the shared scene. You can draw them again later.",
      confirmLabel: "Remove previews" }))) return;
    try { await api.previewsRemove(key); toast("Style previews removed"); forgetBookPreviews(key); sig = ""; load(true); }
    catch (e) { toast(e.message, "error"); }
  }

  load();
  return { el, dispose: () => { gone = true; clearTimeout(timer); } };
}

/**
 * The Picture style sheet for the index `key`: every style as a card, drawn from a scene of this book for the provider
 * shown (the shared scene, marked "Not drawn for this book", where it has none), Draw per card and "Draw the N missing"
 * with the price, where the scene is from and "Choose another scene". Choosing a card saves it as the book's style at
 * once and draws nothing. `opts`:
 *   at          the Reader's position ({ p, finished }); none on the book page
 *   onChange(style)   after the book's style was saved, and after a run was queued
 * Returns the sheet (with `at`, the position it was opened at, so the Reader can close it when that no longer holds).
 */
export function openBookStyle(key, { at = null, onChange = null } = {}) {
  let failedNow = false, style = null, est = null, job = null, timer = null, closed = false, saving = 0, drawers = [];
  const lede = h("p.hint.pv-style-lede", "New pictures of this book start in the style you choose here. Pictures already drawn stay as they are.");
  const failNote = h("p.hint.pv-failed", { role: "status", hidden: true });
  const body = h("div.pv-style-body", lede, failNote);
  const sh = sheet({ title: "Picture style", content: body, className: "style-sheet pv-style-sheet",
    onClose: () => { closed = true; clearTimeout(timer); } });
  sh.at = at;
  const host = sh.toasts;
  let picker = null;
  /** The estimate's row for provider `p` (only providers with a key have one): { price each, pictures still to draw }. */
  const rowOf = (p) => (est?.providers || []).find((r) => r.provider === p) || null;
  /** The image providers that can draw now (with a key): the switch offers them, and drawing needs one. */
  const keyed = () => drawers;

  function cardExtra(s, { prov, ofBook, stale }) {
    const data = current;
    const r = rowOf(prov);
    if (!prov || !r || !data || data.hidden || data.drawing || (ofBook && !stale)) return null;
    const price = r.price == null ? "price unknown" : money(r.price);
    return h("div.pv-card-draw",
      h("button.btn.small.pv-draw", { type: "button", dataset: { act: "draw" }, "aria-label": `Draw ${s.name} for this book with ${providerName(prov)}, ${price}`,
        on: { click: (e) => { e.currentTarget.disabled = true; draw({ styles: [s.slug], providers: [prov] }); } } }, "Draw"),
      h("span.subtle.pv-card-price", cap1(price)));
  }
  function headExtra(prov, data) {
    if (!data) return null;
    const r = rowOf(prov);
    const line = data.drawing ? previewsLine(data, { progress: progressOf(job) })
      : data.hidden ? previewsLine(data, { atPosition: Boolean(at && at.p != null) })
        : data.scene && prov && data.providers[prov] ? sceneLine(data.scene)
          : "Not drawn for this book yet.";
    const n = r?.pictures || 0;
    const total = r && r.price != null ? r.price * n : null;
    return h("div.pv-style-head",
      h("p.hint.style-book-line", { role: "status" }, line,
        data.drawing && job ? [" ", h("a", { href: `#/studio/job/${encodeURIComponent(job.id)}` }, "View progress")] : null),
      !keyed().length && !data.drawing ? h("p.hint", "Drawing previews needs a Gemini or OpenAI key. ", h("a", { href: "#/settings/cloud" }, "Add one in Settings, Cloud models"), ".") : null,
      h("div.pv-style-acts",
        !data.drawing && !data.hidden && prov && r && n > 0 ? h("button.btn.pv-missing", { type: "button", dataset: { act: "missing" },
          on: { click: (e) => { e.currentTarget.disabled = true; draw({ providers: [prov] }); } } },
        `Draw the ${n} missing, ${total == null ? "price unknown" : money(total)}`) : null,
        !data.drawing && data.moments.length && keyed().length ? h("button.linkish.pv-scene", { type: "button", dataset: { act: "scene" },
          on: { click: () => chooseScene(data) } }, "Choose another scene") : null));
  }

  let current = null;
  async function load(fresh = false) {
    clearTimeout(timer);
    const [ps, e, provs] = await Promise.all([bookPreviewsState(key, { fresh, at }), api.previewsEstimate(key, { at }).catch(() => null),
      imageProviders({ fresh })]);
    if (closed) return;
    const data = ps.data;
    drawers = provs.map((x) => x.id).filter((x) => typeof x === "string");
    job = data?.drawing ? await previewsJob(key) : null;
    if (closed) return;
    current = data; est = e;
    failedNow = ps.failed;
    paintFailed(ps.failed);
    if (picker) picker.reload(data, { offered: keyed(), failed: failedNow });
    if (data?.drawing) timer = setTimeout(() => load(true), 5000);
  }

  /** One quiet line with Try again when the book's previews could not be loaded; the cards keep the shared samples. */
  function paintFailed(failed) {
    const focus = failNote.contains(document.activeElement);
    failNote.hidden = !failed;
    clear(failNote, failed ? [NO_PREVIEWS, " ", h("button.linkish", { type: "button", dataset: { act: "retry" }, on: { click: () => load(true) } }, "Try again")] : []);
    if (focus && failed) failNote.querySelector("button")?.focus({ preventScroll: true });
  }

  async function draw(req) {
    if (await drawPreviews(key, req, at, host)) { onChange?.(style); await load(true); }
    else if (!closed && picker) picker.reload(current, { offered: keyed(), failed: failedNow });   // the Draw buttons come back
  }

  async function pick(s) {
    const was = style?.style || null, n = ++saving;
    try {
      const r = cleanBookStyle(await api.setBookStyle(key, s.slug));
      if (n !== saving) return;
      style = r || { style: s.slug, name: s.name, text: s.text || "", builtin: s.builtin === true };
      toast(`Picture style: ${style.name || s.name}`, "ok", { host });
      onChange?.(style);
    } catch (e) {
      if (n !== saving) return;
      toast(e.message, "error", { host });
      picker?.set(was);
    }
  }

  /** A sheet over this one listing the moments (chapter and summary, the one drawn now marked), and Draw with its price. */
  function chooseScene(data) {
    const now = data.scene?.target || null;
    let choice = data.moments.some((m) => m.target === now) ? now : data.moments[0]?.target;
    const price = h("p.hint.pv-sheet-price", { role: "status" });
    const go = h("button.btn.primary", { type: "button" }, "Draw");
    const cancel = h("button.btn", { type: "button" }, "Cancel");
    let asked = 0;
    async function estimate() {
      const n = ++asked;
      price.textContent = "Working out the price…";
      const same = choice === now;
      const r = await api.previewsEstimate(key, { scene: choice, redraw: same, at }).catch((e) => ({ error: e.message }));
      if (n !== asked || !ss.el.open) return;
      if (r.error) { price.textContent = r.error; return; }
      price.textContent = `${r.pictures} picture${r.pictures === 1 ? "" : "s"}, ${money(r.price)}.`;
    }
    const rows = h("div.prows", { role: "radiogroup", "aria-label": "Scenes" }, data.moments.map((m, i) => {
      const r = h("input", { type: "radio", name: "pv-scene", value: m.target, id: `pv-scene-${i}`, checked: m.target === choice,
        on: { change: () => { if (!r.checked) return; choice = m.target; rows.querySelectorAll(".prow").forEach((x) => x.classList.toggle("on", x.contains(r))); estimate(); } } });
      return h(`label.prow${m.target === choice ? ".on" : ""}`, { for: `pv-scene-${i}` }, r,
        h("span.pr-text", h("span.pr-title", sceneChapter(m), m.target === now ? h("span.pv-now", "Drawn now") : null),
          m.summary ? h("span.pr-line", m.summary) : null));
    }));
    const lede = at && at.p != null ? "Scenes up to where you are." : "Scenes from the book's first two chapters.";
    const ss = sheet({ title: "Choose a scene", stack: true,
      content: [h("p.hint.pv-sheet-lede", lede), rows],
      footer: h("div.pv-sheet-foot", price, h("div.confirm-actions", cancel, go)), className: "pv-sheet" });
    cancel.addEventListener("click", () => ss.close());
    go.addEventListener("click", async () => {
      go.disabled = true;
      if (await drawPreviews(key, choice === now ? { scene: choice, redraw: true } : { scene: choice }, at, host)) {
        ss.close(true);
        onChange?.(style);
        load(true);
      } else go.disabled = false;
    });
    estimate();
    requestAnimationFrame(() => rows.querySelector("input:checked")?.focus({ preventScroll: true }));
  }

  (async () => {
    const [s0] = await Promise.all([loadBookStyle(key), loadStyles()]);
    if (closed) return;
    style = s0 || { style: null, name: "", text: "", builtin: false };
    await load();
    if (closed) return;
    picker = stylePicker({ value: style.style, book: key, at, providers: keyed(), missing: true, preloaded: true, cardExtra, headExtra, onPick: pick });
    body.append(picker.el);
    picker.reload(current, { offered: keyed(), failed: failedNow });
    requestAnimationFrame(() => { if (!closed) (sh.el.querySelector(".style-card.on .style-pick") || sh.el.querySelector(".style-pick"))?.focus({ preventScroll: true }); });
  })();
  return sh;
}
