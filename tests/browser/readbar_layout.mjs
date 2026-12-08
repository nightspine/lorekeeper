// The Read tab's progress line must never break: at every width from a phone to a wide monitor, in the scroll view and the
// Book view, in both themes, its text is at most two short lines (cut with an ellipsis, never wrapped a word to a line),
// every item sits inside the pill, no two items overlap, the pill is centred on the reading column, the page does not scroll
// sideways, every button is a touch target (40px, 44px on a phone), text has 4.5:1 and icons 3:1 against the pill, and a
// keyboard focus is visible. The collapse it guards against: the pill (38em) was narrower than its fixed-size buttons, the
// progress text was squeezed to nothing and the row spilled out of the pill.
//
//   node tests/browser/readbar_layout.mjs                        # server on :8851, a library holding a book with an index and its EPUB
//   LK=http://localhost:8765 KEY=<index key> PW=<dir holding playwright> node tests/browser/readbar_layout.mjs
//
// Needs Playwright (PW, default ~/projects/lorekeeper/.claude/work/qa-review/tools) and a running server; no model calls. Not part
// of CI. One browser, closed in a finally block. LK_SHOTS=<dir> also writes a screenshot per case.
import { createRequire } from "node:module";
import { homedir } from "node:os";

const LK = process.env.LK || "http://localhost:8851";
const KEY = process.env.KEY || "generated--the-devils-86cff0229391.lore";
const PW = process.env.PW || `${homedir()}/projects/lorekeeper/.claude/work/qa-review/tools/`;
const EXE = process.env.CHROME || undefined;
const SHOTS = process.env.LK_SHOTS || "";
const WIDTHS = (process.env.WIDTHS || "320,360,390,414,480,560,640,768,1024,1280,1440,1920,2560").split(",").map(Number);

const { chromium } = createRequire(PW)("playwright");
const problems = [];
const bad = (id, msg) => problems.push(`${id}: ${msg}`);

// Run inside the page: every measurement the checks use.
const measure = () => {
  const vis = (e) => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e); return r.width > 1.5 && r.height > 1.5 && cs.display !== "none" && cs.visibility !== "hidden"; };
  const box = (e) => { const r = e.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height }; };
  const ctx = document.createElement("canvas").getContext("2d");
  const rgb = (css) => { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = "#000"; ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1); return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const contrast = (a, b) => { const x = lum(rgb(a)), y = lum(rgb(b)); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bar = document.querySelector(".read-bar"), row = bar.querySelector(".read-bar-row");
  const view = document.querySelector(".read-view");
  const bg = getComputedStyle(bar).backgroundColor;
  const names = (e) => (e.getAttribute("aria-label") || e.textContent || e.className).trim().replace(/\s+/g, " ").slice(0, 30);
  // The items: the row's own children, the tools' buttons, the track. Visually hidden ones (a 1px clip) are not items.
  const items = [];
  for (const c of row.children) {
    if (c.classList.contains("read-tools") || c.classList.contains("read-steps")) { for (const b of c.children) if (vis(b)) items.push({ name: names(b), el: b }); }
    else if (vis(c)) items.push({ name: names(c), el: c });
  }
  const track = bar.querySelector(".read-track"), fill = bar.querySelector(".read-fill");
  const out = {
    vw: innerWidth, scrollW: document.documentElement.scrollWidth,
    bar: box(bar), view: box(view), track: box(track), orbX: fill.getBoundingClientRect().right,
    items: items.map((i) => ({ name: i.name, ...box(i.el), button: i.el.matches("button"), color: getComputedStyle(i.el).color })),
    texts: [...bar.querySelectorAll(".read-pct, .read-left")].filter(vis).map((e) => {
      const cs = getComputedStyle(e), lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.25;
      const range = document.createRange(); range.selectNodeContents(e);
      const lines = new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
      return { name: e.className, w: e.getBoundingClientRect().width, h: e.getBoundingClientRect().height, lh, lines, text: e.textContent, color: cs.color, ratio: contrast(cs.color, bg), clipped: e.scrollWidth > e.clientWidth + 1 };
    }),
    iconRatios: items.filter((i) => i.el.matches("button")).map((i) => ({ name: i.name, ratio: contrast(getComputedStyle(i.el).color, bg) })),
    back: row.querySelector(".read-back:not([hidden])")?.textContent?.trim() || "",
    tools: bar.querySelectorAll(".read-tools .bk-btn").length, book: view.classList.contains("is-book"),
    labels: [...bar.querySelectorAll(".bk-btn-label, .read-label")].filter(vis).length,
  };
  return out;
};

const browser = await chromium.launch(EXE ? { executablePath: EXE } : {});
try {
  for (const theme of ["dark", "light"]) for (const mode of ["scroll", "paged"]) for (const w of WIDTHS) {
    const id = `${mode} ${w}px ${theme}`;
    const phone = w <= 640;
    const ctx = await browser.newContext({ viewport: { width: w, height: 820 }, deviceScaleFactor: 1, hasTouch: w < 500 });
    await ctx.addInitScript(([t, m]) => {
      try { localStorage.setItem("lk-theme", t); localStorage.setItem("lk-read-prefs", JSON.stringify(m === "paged" ? { reader: "book", flow: "paginated" } : { reader: "scroll" })); } catch { /* private mode */ }
    }, [theme, mode]);
    const page = await ctx.newPage();
    try {
      // From the Cast tab, so the way back carries the longest name ("Cast & World", short "Cast").
      await page.goto(`${LK}/#/reader?i=${encodeURIComponent(KEY)}&p=0.18&tab=cast`, { waitUntil: "networkidle" });
      await page.getByRole("tab", { name: "Read", exact: true }).first().click().catch(() => page.locator("a,button", { hasText: /^Read$/ }).first().click());
      await page.waitForSelector(".read-bar .read-pct:not(:empty)", { state: "attached", timeout: 20000 });
      if (mode === "paged") await page.waitForFunction(() => document.querySelector(".read-view.is-book") && document.querySelectorAll(".read-tools .bk-btn").length >= 4, null, { timeout: 20000 });
      await page.waitForTimeout(800);
      const m = await page.evaluate(measure);
      if (SHOTS) await page.screenshot({ path: `${SHOTS}/readbar-${mode}-${w}-${theme}.png` });
      if (mode === "paged" && (!m.book || m.tools < 4)) bad(id, `the Book view's tools are missing (${m.tools} of 4)`);
      if (!m.back) bad(id, "the way back is missing, so the longest label is not tested");
      // 0. The reveal steps are in the bar at every width, a phone included.
      for (const n of ["Previous reveal", "Next reveal"]) if (!m.items.some((i) => i.name === n)) bad(id, `"${n}" is not shown`);
      // 1. The text: at most two short lines, one line each, not squeezed.
      if (m.texts.length === 0) bad(id, "no progress text is shown");
      for (const t of m.texts) {
        if (t.lines > 1 || t.h > t.lh * 1.6) bad(id, `"${t.text}" wraps onto ${t.lines} lines (${Math.round(t.w)}px wide)`);
        if (t.w < 50) bad(id, `"${t.text}" is squeezed to ${Math.round(t.w)}px`);
        if (t.ratio < 4.5) bad(id, `"${t.text}" has contrast ${t.ratio.toFixed(2)}:1, under 4.5`);
      }
      // 2. Inside the pill; the track and the orb too.
      const P = m.bar, tol = 0.5;
      for (const i of m.items) if (i.l < P.l - tol || i.r > P.r + tol || i.t < P.t - tol || i.b > P.b + tol) bad(id, `"${i.name}" sticks out of the pill (${Math.round(i.l)}-${Math.round(i.r)} of ${Math.round(P.l)}-${Math.round(P.r)})`);
      if (m.track.l < P.l || m.track.r > P.r || m.track.b > P.b) bad(id, "the track is clipped by the pill");
      if (m.orbX - 9 < P.l || m.orbX + 9 > P.r) bad(id, "the orb is outside the pill");
      // 3. No two items overlap.
      for (let a = 0; a < m.items.length; a++) for (let b = a + 1; b < m.items.length; b++) {
        const x = m.items[a], y = m.items[b];
        const ox = Math.min(x.r, y.r) - Math.max(x.l, y.l), oy = Math.min(x.b, y.b) - Math.max(x.t, y.t);
        if (ox > 1 && oy > 1) bad(id, `"${x.name}" overlaps "${y.name}"`);
      }
      // 4. Centred on the reading column, not scrolling sideways.
      const dc = Math.abs((P.l + P.r) / 2 - (m.view.l + m.view.r) / 2);
      if (dc > 2 && !phone) bad(id, `the pill is ${Math.round(dc)}px off the centre of the reading column`);
      if (m.scrollW > m.vw + 1) bad(id, `the page scrolls sideways (${m.scrollW} > ${m.vw})`);
      if (P.l < -0.5 || P.r > m.vw + 0.5) bad(id, "the pill leaves the screen");
      // 5. Touch targets and contrast of controls.
      for (const i of m.items) if (i.button && (i.h < (phone ? 43.5 : 39.5) || i.w < (phone ? 43.5 : 39.5))) bad(id, `"${i.name}" is ${Math.round(i.w)}x${Math.round(i.h)}px, too small to touch`);
      for (const c of m.iconRatios) if (c.ratio < 3) bad(id, `"${c.name}" has contrast ${c.ratio.toFixed(2)}:1, under 3`);
      // 6. A keyboard focus shows.
      await page.keyboard.press("Tab");
      const ring = await page.evaluate(() => {
        const b = document.querySelector(".read-bar .read-aa"); b.focus();
        const cs = getComputedStyle(b); return { ok: b.matches(":focus-visible"), style: cs.outlineStyle, width: parseFloat(cs.outlineWidth) };
      });
      if (!ring.ok || ring.style === "none" || !(ring.width >= 2)) bad(id, "keyboard focus on Aa shows no ring");
      console.log(`${problems.some((p) => p.startsWith(id + ":")) ? "FAIL" : "ok  "} ${id}  back "${m.back}"  tools ${m.tools}  words ${m.labels}  text ${m.texts.map((t) => Math.round(t.w)).join("/")}`);
    } catch (e) {
      bad(id, `could not be measured: ${String(e).split("\n")[0]}`);
      console.log(`FAIL ${id}`);
    } finally { await ctx.close(); }
  }
} finally { await browser.close(); }
if (problems.length) { console.log(`\n${problems.length} problem(s):\n` + problems.join("\n")); process.exit(1); }
console.log("\nthe progress line holds at every width");
