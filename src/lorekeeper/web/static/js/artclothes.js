// What each figure of a scene wears, as the picture's record or the prompt reply says: the figure lines of the sheet and of
// "How this was drawn", and the Fix form's "Clothes are wrong" rows. Dependency-free so Node can test it
// (tests/js/run_artclothes.mjs). Clothes come from a model: plain text only, always shown through h() by the caller.

/** art.CLOTHES_CHARS: the most a clothes text may be. */
export const CLOTHES_CHARS = 160;

const squash = (v) => (typeof v === "string" ? v.replace(/\s+/g, " ").trim() : "");

/** A figure's clothes as a record or reply carries them: a trimmed string of at most CLOTHES_CHARS, else "" (none). */
export function clothesOf(f) {
  const c = squash(f?.clothes);
  return c && c.length <= CLOTHES_CHARS ? c : "";
}

/** A comic figure's panels (the panels those clothes are worn in), whole numbers 1..12, each once, in order; else []. */
export function panelsOf(f) {
  if (!Array.isArray(f?.panels)) return [];
  return [...new Set(f.panels.filter((n) => Number.isInteger(n) && n >= 1 && n <= 12))].sort((a, b) => a - b);
}

// portraits._content / _missing / _same, with ask.STOP (only its words of three letters or more matter here)
const STOP = new Set(`about above after again against all and any are aren because been before being below between both but
can could did does doing don down during each few for from further had has have having her here hers herself him himself his
how into its itself just let more most myself nor not now off once only other our ours ourselves out over own same she should
some such than that the their theirs them themselves then there these they this those through too under until very was were
what when where which while who whom whose why will with would you your yours yourself yourselves tell happened happen happens
happening know known said say says someone something anything anyone anybody everyone remember remind reminds recall please
explain describe describes mean means yet far book books chapter chapters novel story part volume read`.split(/\s+/));
const words = (t) => String(t || "").toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
const content = (t) => words(t).filter((w) => w.length >= 3 && !STOP.has(w));
function same(w, t) {
  if (w === t) return true;
  let n = 0;
  while (n < w.length && n < t.length && w[n] === t[n]) n++;
  return n >= 4 && n >= Math.min(w.length, t.length) - 2;
}

/** Whether `text` still carries a figure's clothes, the server's rule (art.Illustrator.clothes_in): at most half of their
 *  content words missing from it, endings allowed. The sheet shows a clothes line only while the prompt as typed carries it,
 *  since the server records none it no longer does. */
export function clothesIn(clothes, text) {
  const want = content(clothes);
  if (!want.length) return false;
  const have = words(text);
  const gone = want.filter((w) => !have.some((t) => same(w, t)));
  return 2 * gone.length <= want.length;
}

const panelWords = (ps) => (ps.length === 1 ? `panel ${ps[0]}` : `panels ${ps.slice(0, -1).join(", ")} and ${ps[ps.length - 1]}`);

/**
 * The line for one figure: "Figure A is Mina" (today's line) or, with clothes, "Figure A is Mina, in a grey travelling dress
 * and a cloak." ("Figure A, in …" when the name is not visible; "… (panels 2 and 3)." for a comic figure whose clothes hold
 * only for some panels). `name` comes from the reader's own view, null when the entity is not visible there.
 */
export function figureText(label, name, clothes = "", panels = []) {
  const who = name ? `Figure ${label} is ${name}` : `Figure ${label}`;
  const c = squash(clothes);
  if (!c) return who;
  const end = /[.!?]$/.test(c) ? "" : ".";
  return panels.length ? `${who}, in ${c.replace(/[.!?]+$/, "")} (${panelWords(panels)}).` : `${who}, in ${c}${end}`;
}

/** The figures whose clothes the Fix form can offer to correct: [{ label, entity, clothes }] in label order. */
export function dressedFigures(figures) {
  if (!Array.isArray(figures)) return [];
  return figures.filter((f) => f && typeof f.label === "string" && /^[A-F]$/.test(f.label) && clothesOf(f))
    .map((f) => ({ label: f.label, entity: typeof f.entity === "string" ? f.entity : "", clothes: clothesOf(f) }))
    .sort((a, b) => (a.label < b.label ? -1 : 1));
}

/** The quiet button's words for one figure: "Clothes are wrong for Mina", else "Clothes are wrong for figure A". */
export const clothesButton = (label, name) => (name ? `Clothes are wrong for ${name}` : `Clothes are wrong for figure ${label}`);

/** The fault row "Clothes are wrong" adds: major, where "figure A", prefilled for the person to change. */
export function clothesFault(label, clothes) {
  const c = squash(clothes).replace(/[.!?]+$/, "");
  return { what: `Figure ${label} should be wearing: ${c}.`, where: `figure ${label}`, severity: "major" };
}

/** Whether the fault rows already hold that figure's clothes row (its button is then hidden): read from the rows' text, so
 *  it holds after the form is painted again with what was typed. */
export const clothesAsked = (rows, label) => Array.isArray(rows) && rows.some((r) => r && r.where === `figure ${label}`
  && typeof r.what === "string" && r.what.startsWith(`Figure ${label} should be wearing`));
