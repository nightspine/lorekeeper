// Whether the Reader offers drawing (static/js/drawgate.js), on real GET /api/providers answers that
// tests/test_js_drawgate.py makes with the server's own route: { ok, unreachable, rejected, none }.
//   node tests/js/run_drawgate.mjs <answers.json>
// Also checks that the Reader, art.js and the picture sheet use this rule rather than one of their own (the bug: the
// Reader counted only providers whose key check passed, so a failing check took every "Draw this moment" out of a book
// with no pictures yet, while imageSetUp() and the docs counted the key as set up).
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { drawState, imageSetUpIn, noDrawText, providerLists } from "../../src/lorekeeper/web/static/js/drawgate.js";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
let bad = 0;
const check = (ok, what) => { console.log(`${ok ? "ok  " : "FAIL"} ${what}`); if (!ok) bad++; };

const file = process.argv[2];
if (!file) { console.log("usage: node run_drawgate.mjs <answers.json> (made by tests/test_js_drawgate.py)"); process.exit(2); }
const answers = JSON.parse(readFileSync(file, "utf8"));
const lists = (k) => providerLists(answers[k].providers);
const book = { book: true, preview: false };

// A key whose check passes: drawing now.
let st = drawState(lists("ok"), { ...book, pictures: false });
check(st.hasProvider && st.setUp && st.canDraw, "a working Gemini key: set up, draws now, draw buttons offered in a book with no pictures");

// A key whose check fails (the provider unreachable, or the key rejected): set up, cannot draw now, buttons still offered.
for (const k of ["unreachable", "rejected"]) {
  const l = lists(k);
  check(l.image.length === 0 && l.broken.some((p) => p.id === "gemini"), `${k}: Gemini is listed as broken, not as drawing now`);
  check(imageSetUpIn(l), `${k}: an image provider counts as set up`);
  st = drawState(l, { ...book, pictures: false });
  check(!st.hasProvider && st.setUp && st.canDraw, `${k}: no pictures yet, the draw buttons are still offered (the production bug)`);
  st = drawState(l, { ...book, pictures: true });
  check(st.canDraw && st.setUp, `${k}: with pictures, offered too`);
  const t = noDrawText(l.broken);
  check(/Gemini key isn't working right now/.test(t.title) && !/need a Gemini or OpenAI key/.test(t.title), `${k}: the sheet says the key isn't working, not "add a key": ${t.title}`);
  check(t.reason === (answers[k].providers.find((p) => p.id === "gemini").error || "").trim(), `${k}: the sheet gives the server's reason`);
  check(/^Check it in Settings/.test(t.link), `${k}: the link says to check the key`);
}

// No key at all: nothing set up. A book with pictures keeps its draw buttons (the sheet says a key is needed), one without has none.
st = drawState(lists("none"), { ...book, pictures: false });
check(!st.hasProvider && !st.setUp && !st.canDraw, "no key, no pictures: nothing offered");
st = drawState(lists("none"), { ...book, pictures: true });
check(!st.setUp && st.canDraw, "no key, the book has pictures: offered, not set up (placeholders need a set-up provider)");
check(/need a Gemini or OpenAI key/.test(noDrawText(lists("none").broken).title), "no key: the sheet says a key is needed");

// Never without the book file or in a preview; nothing while the answer is still coming.
check(!drawState(lists("ok"), { book: false, pictures: true }).canDraw, "no book file: nothing offered");
check(!drawState(lists("ok"), { book: true, preview: true, pictures: true }).canDraw, "a community preview: nothing offered");
st = drawState(null, { ...book, pictures: false });
check(!st.hasProvider && !st.setUp && !st.canDraw, "before the providers answer: not set up");

// The wiring: one rule everywhere.
const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/[^\n]*/g, "$1");
const reader = strip(readFileSync(join(js, "reader.js"), "utf8"));
const art = strip(readFileSync(join(js, "art.js"), "utf8"));
const assigns = [...reader.matchAll(/s\.art\.canDraw\s*=(?!=)\s*([^;\n]*)/g)].map((m) => m[1]);
check(assigns.length > 0 && assigns.every((rhs) => /drawState\(/.test(rhs) || /^false\b/.test(rhs.trim()) || /\.canDraw\b/.test(rhs)),
  `reader.js sets s.art.canDraw only from drawState() (${assigns.map((x) => x.trim()).join(" | ")})`);
check(!/s\.art\.hasProvider\s*\|\|\s*s\.art\.styles/.test(reader), "reader.js no longer decides from working providers alone");
check(/providerLists\(/.test(art) && /noDrawText\(/.test(art), "art.js splits the list and words the sheet with drawgate.js");

if (bad) { console.log(`${bad} failed`); process.exit(1); }
console.log("all passed");
