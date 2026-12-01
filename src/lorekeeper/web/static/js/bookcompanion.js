// The Book view's companion: the Reader's other tabs one tap from the page, without leaving the book.
//
// Rules (dependency-free, tested in Node by tests/js/run_bookcompanion.mjs): which tabs are offered, whether the side pane
// fits, and the remembered choice. The buttons, the pane and the sheet are built by `createCompanion`, which is handed
// the DOM helpers and the Reader's callbacks; the Reader draws each tab itself (reader.js `openCompanion`), so nothing
// here knows what a tab shows and nothing past the position can come through it.

export const PREFS_KEY = "lk-read-prefs";
/** The reading area is at least this wide (px) for the side pane (the Reader's entry pane takes over from 1101px). */
export const PANE_MIN = 1101;

const ALL = [["overview", "Home"], ["cast", "Cast"], ["timeline", "Timeline"], ["links", "Map"], ["ask", "Ask"]];

/**
 * The tabs the companion offers. `ask`: the Reader has Ask and a model is available; `pane`: the side pane (narrow, so no
 * Map: its side panel would take the pane's place), else the phone sheet, which has all five.
 */
export function companionTabs({ ask = false, pane = false } = {}) {
  return ALL.filter(([k]) => (k !== "ask" || ask) && !(pane && k === "links")).map(([k, label]) => ({ k, label }));
}

/** The pane is offered above the Reader's own phone and tablet layouts. */
export const paneFits = (width) => Number.isFinite(width) && width >= PANE_MIN;

/** The tab to show: the one asked for when offered, else the first. */
export function pickTab(tabs, want) {
  return (tabs.find((t) => t.k === want) || tabs[0] || { k: "overview" }).k;
}

/** The remembered choice (the pane shown or hidden), in lk-read-prefs under `companion`. */
export function readCompanion(storage = globalThis.localStorage) {
  try { const v = JSON.parse(storage.getItem(PREFS_KEY) || "{}"); return Boolean(v && v.companion === true); } catch { return false; }
}
export function writeCompanion(on, storage = globalThis.localStorage) {
  try {
    const v = JSON.parse(storage.getItem(PREFS_KEY) || "{}");
    const o = v && typeof v === "object" ? v : {};
    if (on) o.companion = true; else delete o.companion;
    storage.setItem(PREFS_KEY, JSON.stringify(o));
  } catch { /* storage unavailable */ }
}

// ---- the page ------------------------------------------------------------------------------------------------------

/**
 * @param {object} d  { h, icon, sheet }
 * @param {object} o
 *   root           read.js's root element (its progress line gets the buttons while the Book view is on)
 *   canOpen()      whether the companion makes sense now (the Read tab with the Book view)
 *   tabs(pane)     companionTabs for the Reader now
 *   open(k, host)  the Reader draws tab k into `host` and keeps drawing it there until close() ; returns nothing
 *   show(k)        the Reader draws another tab into the same host
 *   close()        the Reader goes back to the Read tab's own panel
 *   relaid()       the page's width changed because the pane opened or closed (the Reader puts the page back on its block)
 *   openContents() the contents sheet (booktoc.js through reader.js)
 *   extraButtons() more buttons for the progress line, before Contents (search and bookmarks, bookmarks.js)
 */
export function createCompanion(d, o) {
  const { h, icon, sheet } = d;
  const tocBtn = h("button.btn.quiet.bk-btn.bk-contents", { type: "button", "aria-haspopup": "dialog", title: "Contents", on: { click: (ev) => { ev.currentTarget.focus({ preventScroll: true }); o.openContents(); } } }, icon("scroll"), h("span.bk-btn-label", "Contents"));
  const compBtn = h("button.btn.quiet.bk-btn.bk-companion", { type: "button", "aria-haspopup": "dialog", "aria-expanded": "false", title: "Companion", on: { click: (ev) => { ev.currentTarget.focus({ preventScroll: true }); toggle(); } } }, icon("layers"), h("span.bk-btn-label", "Companion"));
  const phone = () => matchMedia("(max-width: 640px)").matches;
  const wide = () => paneFits(window.innerWidth);
  const host = h("div.bk-comp-host");
  const strip = h("div.bk-comp-tabs", { role: "tablist", "aria-label": "Companion" });
  const hide = h("button.icon-btn.bk-comp-hide", { type: "button", "aria-label": "Hide the companion", title: "Hide the companion", on: { click: () => close(true) } }, icon("x"));
  const pane = h("aside.book-companion", { "aria-label": "Companion", hidden: true }, h("div.bk-comp-head", strip, hide), host);
  let sh = null, tab = "overview", paneOn = false;

  function paintStrip(tabs, into) {
    const els = tabs.map(({ k, label }) => h("button", { type: "button", role: "tab", id: `bk-comp-${k}`, "aria-selected": String(k === tab), tabindex: k === tab ? "0" : "-1",
      on: { click: () => choose(k), keydown: (ev) => {
        const i = tabs.findIndex((t) => t.k === k);
        const to = { ArrowRight: tabs[(i + 1) % tabs.length], ArrowLeft: tabs[(i + tabs.length - 1) % tabs.length], Home: tabs[0], End: tabs[tabs.length - 1] }[ev.key];
        if (to) { ev.preventDefault(); choose(to.k); into.querySelector(`#bk-comp-${to.k}`)?.focus(); }
      } } }, label));
    into.replaceChildren(...els);
  }
  let curStrip = strip;
  function choose(k) {
    tab = k;
    paintStrip(o.tabs(!sh), curStrip);
    o.show(k);
  }
  /** Open the pane or the sheet at `k` (the remembered tab by default). */
  function openAt(k, { remember = true, focus = true } = {}) {
    if (!o.canOpen()) return;
    const inSheet = !wide();
    const tabs = o.tabs(!inSheet);
    tab = (tabs.find((t) => t.k === k) || tabs[0]).k;
    compBtn.setAttribute("aria-expanded", "true");
    if (inSheet) {
      const stripEl = h("div.bk-comp-tabs", { role: "tablist", "aria-label": "Companion" });
      curStrip = stripEl;
      paintStrip(tabs, stripEl);
      const body = h("div.bk-comp-body", stripEl, host);
      sh = sheet({ title: "Companion", content: body, className: "bk-comp-sheet", focus: stripEl.querySelector('[aria-selected="true"]'), onClose: () => { sh = null; compBtn.setAttribute("aria-expanded", "false"); host.replaceChildren(); o.close(); } });
      o.open(tab, host);
    } else {
      curStrip = strip;
      paintStrip(tabs, strip);
      pane.hidden = false; paneOn = true;
      o.open(tab, host);
      o.relaid?.();
      if (remember) writeCompanion(true);
      if (focus) strip.querySelector('[aria-selected="true"]')?.focus({ preventScroll: true });
    }
  }
  function close(remember = false) {
    if (sh) { sh.close(true); return; }
    if (!paneOn) return;
    paneOn = false; pane.hidden = true; host.replaceChildren();
    compBtn.setAttribute("aria-expanded", "false");
    if (remember) writeCompanion(false);
    o.close();
    o.relaid?.();
    if (remember) compBtn.focus({ preventScroll: true });
  }
  /** The width crossed 1100px with the companion open: the pane becomes the sheet and the sheet the pane, on the same tab. */
  function rehome() {
    if (!(sh || paneOn)) return;
    if ((paneOn && wide()) || (sh && !wide())) return;
    const t = tab;
    close(false);
    openAt(t, { remember: false, focus: false });
  }
  matchMedia(`(min-width: ${PANE_MIN}px)`).addEventListener?.("change", rehome);
  function toggle() { if (sh || paneOn) close(true); else openAt(tab); }

  return {
    pane, tocBtn, compBtn, host,
    open: openAt, close, choose,
    isOpen: () => Boolean(sh) || paneOn,
    /** Whether tab `k` is one the open companion offers. */
    offers: (k) => o.tabs(paneOn).some((t) => t.k === k),
    /** The Reader showed tab `k` by itself (a link inside a tab): the tab row follows. */
    syncTab(k) { tab = k; paintStrip(o.tabs(paneOn), curStrip); },
    inPane: () => paneOn,
    /** Re-offer the tabs after Ask appears or goes. */
    retab() { if (sh || paneOn) { const t = o.tabs(paneOn); if (!t.some((x) => x.k === tab)) choose(pickTab(t, tab)); else paintStrip(t, curStrip); } },
    /** The remembered pane choice, applied when the Book view comes up on a wide screen. */
    wantPane: () => wide() && readCompanion(),
    /** The buttons go on the progress line while the Book view is on, before Jump (read.js's own buttons stay as they are). */
    mountButtons() {
      const row = o.root.querySelector(".read-bar-row");
      if (!row) return;
      const book = o.root.classList.contains("is-book");
      const jump = row.querySelector(".read-jump");
      for (const b of [...(o.extraButtons?.() || []), tocBtn, compBtn]) {
        if (!book) { b.remove(); continue; }
        if (b.parentNode !== row) row.insertBefore(b, jump);
      }
    },
  };
}
