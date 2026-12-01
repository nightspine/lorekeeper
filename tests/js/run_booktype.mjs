// booktype.js: prefs, themes, columns, margins and the pages' CSS. Theme colours are read from css/book.css and checked
// for 4.5:1 (text and links on the ground).
//   node tests/js/run_booktype.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "../../src/lorekeeper/web/static");
const T = await import(join(root, "js/booktype.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("bookPrefs: known values kept, anything else the default", () => {
  assert.deepEqual(T.bookPrefs({}), { bfont: "serif", btheme: "match", margin: "medium", justify: false, hyphens: true });
  assert.deepEqual(T.bookPrefs({ bfont: "book", btheme: "sepia", margin: "wide", justify: true, hyphens: false }),
    { bfont: "book", btheme: "sepia", margin: "wide", justify: true, hyphens: false });
  assert.equal(T.bookPrefs({ bfont: "comic", btheme: "red", margin: "huge", justify: "yes" }).bfont, "serif");
  assert.equal(T.bookPrefs({ btheme: "constructor" }).btheme, "match");   // not a property of the object chain
  assert.equal(T.bookPrefs({ justify: "yes" }).justify, false);
});
test("resolveTheme: match follows the app, a choice wins", () => {
  assert.equal(T.resolveTheme("match", "light"), "day");
  assert.equal(T.resolveTheme("match", "dark"), "night");
  assert.equal(T.resolveTheme("match", undefined), "night");
  assert.equal(T.resolveTheme("sepia", "dark"), "sepia");
  assert.equal(T.resolveTheme("black", "light"), "black");
  assert.equal(T.resolveTheme("nope", "light"), "day");
});
test("columns: two only in pages on a wide area", () => {
  assert.equal(T.columnCount(1100, "paginated"), 2);
  assert.equal(T.columnCount(1099, "paginated"), 1);
  assert.equal(T.columnCount(1600, "scrolled"), 1);
  assert.equal(T.columnCount(375, "paginated"), 1);
});
test("flowOf and margins", () => {
  assert.equal(T.flowOf("scrolled"), "scrolled");
  assert.equal(T.flowOf(undefined), "paginated");
  assert.ok(T.marginPx("narrow", true) < T.marginPx("medium", true) && T.marginPx("medium", true) < T.marginPx("wide", true));
  assert.ok(T.marginPx("medium", false) > T.marginPx("medium", true));
  assert.equal(T.marginPx("x", true), T.marginPx("medium", true));
});
test("fontStack: the book's own leaves the family alone", () => {
  assert.equal(T.fontStack("book", "Georgia"), null);
  assert.match(T.fontStack("sans", "Georgia"), /^Manrope/);
  assert.equal(T.fontStack("serif", "Iowan Old Style, Georgia"), "Iowan Old Style, Georgia");
});
const colors = { bg: "#111111", text: "#eeeeee", link: "#5CE1D6", line: "#444444", scheme: "dark" };
test("bookCss: typeface, justify and hyphens", () => {
  const own = T.bookCss({ size: 18, lh: 1.6, font: null, colors });
  assert.ok(!/font-family: [^;]*!important; font-size/.test(own.replace(/@font-face[^}]*}/g, "")), "no family rule");
  assert.match(own, /hyphens: auto/);
  assert.ok(!/text-align: justify/.test(own));
  const set = T.bookCss({ size: 20, lh: 1.8, font: "Georgia, serif", colors, justify: true, hyphens: false, origin: "http://x" });
  assert.match(set, /font-family: Georgia, serif !important/);
  assert.match(set, /text-align: justify/);
  assert.match(set, /hyphens: manual/);
  assert.match(set, /font-size: 20px/);
  assert.match(set, /url\(http:\/\/x\/static\/fonts\/manrope-latin\.woff2\)/);
});
test("themes: text and links pass 4.5:1 on the ground (css/book.css)", () => {
  const css = readFileSync(join(root, "css/book.css"), "utf8");
  for (const name of ["day", "sepia", "night", "black"]) {
    const m = css.match(new RegExp(`\\[data-bk-theme="${name}"\\]\\s*\\{([^}]*)\\}`));
    assert.ok(m, `${name} defined`);
    const v = (k) => m[1].match(new RegExp(`--bk-${k}:\\s*(#[0-9A-Fa-f]{6})`))?.[1];
    assert.ok(T.contrast(v("text"), v("bg")) >= 4.5, `${name} text ${T.contrast(v("text"), v("bg")).toFixed(2)}`);
    assert.ok(T.contrast(v("link"), v("bg")) >= 4.5, `${name} link ${T.contrast(v("link"), v("bg")).toFixed(2)}`);
  }
});
test("mergePrefs keeps keys it does not own", () => {
  assert.deepEqual(T.mergePrefs({ companion: true, size: 17 }, { size: 19, btheme: "sepia" }), { companion: true, size: 19, btheme: "sepia" });
  assert.deepEqual(T.mergePrefs(null, { size: 19 }), { size: 19 });
});
test("reflowSeq: the page's first block after a reflow, never later than the block being read", () => {
  assert.equal(T.reflowSeq(502, 499), 499);   // the page now starts a few paragraphs earlier
  assert.equal(T.reflowSeq(502, 502), 502);
  assert.equal(T.reflowSeq(502, 510), 502);   // never forward
  assert.equal(T.reflowSeq(502, null), 502);
  assert.equal(T.reflowSeq(null, 7), 7);
});
test("marginTurns: no turn while text is selected, none when scrolled", () => {
  assert.equal(T.marginTurns("paginated", false), true);
  assert.equal(T.marginTurns("paginated", true), false);
  assert.equal(T.marginTurns("scrolled", false), false);
});
test("arrowTurns: Shift+arrow extends a selection", () => {
  assert.equal(T.arrowTurns("ArrowRight", false), true);
  assert.equal(T.arrowTurns("ArrowLeft", true), false);
  assert.equal(T.arrowTurns("PageDown", false), false);
});
test("afterRelayout: the layout anchor is never replaced, so repeated re-layouts do not drift", () => {
  // A page model: the page holding the anchor starts 7 blocks earlier at these settings.
  const pageFirst = (anchor) => anchor - 7;
  let anchor = 509, seq = 509;
  const seen = [];
  for (let i = 0; i < 6; i++) { const r = T.afterRelayout(anchor, pageFirst(anchor)); anchor = r.anchor; seq = r.seq; seen.push(seq); }
  assert.deepEqual(seen, [502, 502, 502, 502, 502, 502]);
  assert.equal(anchor, 509);
  // The old rule fed the committed block back in as the next anchor and stepped back every time.
  let old = 509; const drift = [];
  for (let i = 0; i < 4; i++) { old = T.afterRelayout(old, pageFirst(old)).seq; drift.push(old); }
  assert.deepEqual(drift, [502, 495, 488, 481]);
  assert.equal(T.afterRelayout(509, 515).seq, 509);   // never forward
});
process.exit(failed ? 1 : 0);
