// The Book view's typography and theme rules, dependency-free (tested by tests/js/run_booktype.mjs): the Aa menu's
// choices in, the values foliate takes out (renderer attributes and the CSS that wins over the book's own).

export const BOOK_FONTS = { book: "Book's own", serif: "Serif", sans: "Sans" };
export const BOOK_THEMES = { match: "Match the app", day: "Day", sepia: "Sepia", night: "Night", black: "Black" };
export const MARGINS = { narrow: "Narrow", medium: "Medium", wide: "Wide" };
export const TWO_COLUMNS_AT = 1100;   // the reading area's width, in px, from which pages show two columns
const SIDE = { narrow: [12, 24], medium: [20, 44], wide: [32, 88] };   // [phone, wider] side margin in px
const THEME_ORDER = ["match", "day", "sepia", "night", "black"];

/** A saved choice cleaned to a known one, else `fallback`. */
export const pick = (value, choices, fallback) => (Object.prototype.hasOwnProperty.call(choices, value) ? value : fallback);

/** The Book view's own preferences from the saved ones: every value known, defaults where missing. */
export function bookPrefs(saved = {}) {
  return {
    bfont: pick(saved.bfont, BOOK_FONTS, "serif"),
    btheme: pick(saved.btheme, BOOK_THEMES, "match"),
    margin: pick(saved.margin, MARGINS, "medium"),
    justify: saved.justify === true,
    hyphens: saved.hyphens !== false,
  };
}

/** The theme in force: "match" follows the app (data-theme "light" is Day, else Night). */
export function resolveTheme(choice, appTheme) {
  const c = pick(choice, BOOK_THEMES, "match");
  if (c !== "match") return c;
  return appTheme === "light" ? "day" : "night";
}
/** The theme choices in menu order. */
export const themeChoices = () => THEME_ORDER.slice();

/** The side margin in px. */
export const marginPx = (margin, phone) => SIDE[pick(margin, MARGINS, "medium")][phone ? 0 : 1];

/** Two columns only in paginated mode with a wide enough reading area; one otherwise. */
export function columnCount(areaWidth, flow) {
  return flow === "paginated" && areaWidth >= TWO_COLUMNS_AT ? 2 : 1;
}

/** Scrolled mode is allowed on every screen; anything but "scrolled" is pages. */
export const flowOf = (flow) => (flow === "scrolled" ? "scrolled" : "paginated");

/** The font-family rule's value, or null to leave the book's own. */
export function fontStack(bfont, serifStack) {
  if (bfont === "book") return null;
  if (bfont === "sans") return "Manrope, system-ui, sans-serif";
  return serifStack || "Georgia, serif";
}

/**
 * The CSS that makes the Reader's text settings and the theme win over the book's own on size, line height, typeface and
 * colours, while the book keeps everything else (its italics, centring, indents, small caps).
 * `origin` is where Manrope is served from (the pages are their own document).
 */
export function bookCss({ size, lh, font, colors, justify = false, hyphens = true, origin = "" }) {
  const { bg, text, link, line } = colors;
  const face = (file, range) => `@font-face { font-family: 'Manrope'; font-style: normal; font-weight: 400 800; font-display: swap;
  src: url(${origin}/static/fonts/${file}) format('woff2'); unicode-range: ${range}; }`;
  const family = font ? `font-family: ${font} !important; ` : "";
  const hy = hyphens ? "auto" : "manual";
  return `
${face("manrope-latin-ext.woff2", "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1E00-1E9F, U+1EF2-1EFF, U+20A0-20AB, U+20AD-20C4, U+2C60-2C7F, U+A720-A7FF")}
${face("manrope-latin.woff2", "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD")}
html { color-scheme: ${colors.scheme}; font-size: ${size}px !important; background: ${bg} !important; color: ${text} !important;
  -webkit-text-size-adjust: none; text-size-adjust: none; }
body { ${family}font-size: 1rem !important; line-height: ${lh} !important; color: ${text} !important;
  background: transparent !important; overflow-wrap: break-word; }
body * { color: inherit !important; background-color: transparent !important; border-color: ${line} !important; }
${font ? "body *:not(code):not(pre):not(kbd):not(samp) { font-family: inherit !important; }\n" : ""}p, li, dd, dt, blockquote, div { line-height: ${lh} !important; }
p, li, dd, dt { font-size: 1rem !important; }
h1, h2, h3, h4, h5, h6 { line-height: 1.3 !important; }
a, a * { color: ${link} !important; }
p, li, dd, dt, blockquote { hyphens: ${hy} !important; -webkit-hyphens: ${hy} !important; }
${justify ? `p:not([align]):not([style*="text-align"]):not([class*="cent"]):not([class*="right"]):not([class*="poem"]):not([class*="verse"]), li { text-align: justify !important; text-justify: inter-word; }\n` : ""}
img, svg { background: transparent !important; }
/* A forced break at the very start of a section would leave the first column empty (WebKit honours it there). */
body > :first-child, body > :first-child > :first-child, body > :first-child > :first-child > :first-child {
  break-before: auto !important; -webkit-column-break-before: auto !important; page-break-before: auto !important; }
`;
}

/** WCAG contrast ratio of two #rrggbb colours (for the theme tests). */
export function contrast(a, b) {
  const lum = (hex) => {
    const n = parseInt(hex.slice(1), 16);
    return [n >> 16, (n >> 8) & 255, n & 255].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; })
      .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** The stored prefs with `mine` laid over them: keys this view does not own (another part's) are kept. */
export const mergePrefs = (stored, mine) => ({ ...(stored && typeof stored === "object" ? stored : {}), ...mine });

/**
 * The block to report after the pages were re-laid out around the same place (size, spacing, typeface, margins, theme):
 * the first block on the page, which can only start at or before the block being read, so it is never later than it.
 */
export const reflowSeq = (committed, onPage) => (Number.isInteger(onPage) && (!Number.isInteger(committed) || onPage <= committed) ? onPage : committed);

/** Whether a tap in the page's margin (outside the text) may turn the page: never while text is selected. */
export const marginTurns = (flow, selected) => flow === "paginated" && !selected;

/** Whether an arrow key turns the page (Shift+arrow extends a selection instead). */
export const arrowTurns = (key, shift) => (key === "ArrowLeft" || key === "ArrowRight") && !shift;

/**
 * What a pure re-layout (typography, theme, flow, the pane opening, the window resizing, fonts loading) does to the
 * reading place. `anchor` is the block the reader was last on by a real move (a turn, a jump, the ruler, a sync); the
 * pages go to the page holding it and the page's first block is the position. The anchor is never replaced, so any number
 * of re-layouts at the same settings return to the same page and the same block.
 */
export function afterRelayout(anchor, pageFirst) {
  return { anchor, seq: reflowSeq(anchor, pageFirst) };
}
