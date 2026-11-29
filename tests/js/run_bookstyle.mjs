// bookstyle.js: which style a book's new-picture flows start from, and what the Picture style row and sheet say.
//   node tests/js/run_bookstyle.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { atKey, cleanBookStyle, previewsLine, startStyle, styleSentence, switchProviders } =
  await import(join(here, "../../src/lorekeeper/web/static/js/bookstyle.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("startStyle: the book's style when set and live, else the fallback", () => {
  assert.equal(startStyle("ink", "digital-art", ["ink", "watercolour"]), "ink");
  assert.equal(startStyle({ style: "ink" }, "digital-art", new Set(["ink"])), "ink");
  assert.equal(startStyle("linocut", "digital-art", ["ink"]), "digital-art");   // a deleted saved style
  assert.equal(startStyle(null, "digital-art", ["ink"]), "digital-art");
  assert.equal(startStyle({ style: null }, "watercolour", ["ink"]), "watercolour");
  assert.equal(startStyle("ink", "digital-art", null), "ink");   // the list not known yet: the server's word
  assert.equal(startStyle("Not A Slug", "digital-art", null), "digital-art");
  assert.equal(startStyle("ink", null, []), null);
});
test("cleanBookStyle checks the route's answer", () => {
  assert.deepEqual(cleanBookStyle({ style: "ink", name: " Ink ", text: "black  ink", builtin: true }), { style: "ink", name: "Ink", text: "black ink", builtin: true });
  assert.deepEqual(cleanBookStyle({ style: null }), { style: null, name: "", text: "", builtin: false });
  assert.deepEqual(cleanBookStyle({ style: "../x" }), { style: null, name: "", text: "", builtin: false });
  assert.equal(cleanBookStyle(null), null);
  assert.equal(cleanBookStyle("ink"), null);
  assert.equal(cleanBookStyle({ style: "my-style" }).name, "my style");
});
test("styleSentence", () => {
  assert.equal(styleSentence({ style: "ink", name: "Ink" }, "Digital art"), "Ink, for new pictures.");
  assert.equal(styleSentence({ style: null }, "Digital art"), "Not chosen, new pictures start from your Settings default, Digital art.");
  assert.equal(styleSentence(null, "Watercolour"), "Not chosen, new pictures start from your Settings default, Watercolour.");
});
test("previewsLine: drawn, not drawn, drawing, hidden", () => {
  const scene = { storyChapter: 1 };
  const ch = (m) => `Chapter ${m.storyChapter}`;
  const names = (p) => ({ gemini: "Gemini", openai: "OpenAI" })[p];
  assert.equal(previewsLine({ scene, providers: { gemini: {} } }, { names, chapter: ch }), "Shown drawn from a scene in Chapter 1 for Gemini.");
  assert.equal(previewsLine({ scene, providers: { gemini: {}, openai: {} } }, { names, chapter: ch }), "Shown drawn from a scene in Chapter 1 for Gemini and OpenAI.");
  assert.equal(previewsLine({ scene: null, providers: {} }), "Not drawn for this book yet.");
  assert.equal(previewsLine({ drawing: true, providers: {} }, { progress: [3, 9] }), "Drawing, 3 of 9.");
  assert.equal(previewsLine({ drawing: true, providers: {} }), "Drawing.");
  assert.equal(previewsLine({ hidden: true, scene: null, providers: {} }), "Drawn from a later scene. Open the book in the Reader to see it.");
  assert.match(previewsLine({ hidden: true, scene: null, providers: {} }, { atPosition: true }), /past where you are/);
  assert.equal(previewsLine(null), "");
});
test("switchProviders: keyed first, then those with previews, each once", () => {
  assert.deepEqual(switchProviders(["gemini"], { providers: { openai: {}, gemini: {} } }), ["gemini", "openai"]);
  assert.deepEqual(switchProviders([], null), []);
  assert.deepEqual(switchProviders(null, { providers: { openai: {} } }), ["openai"]);
});
test("atKey: the position in a cache key", () => {
  assert.equal(atKey(null), "");
  assert.equal(atKey({ p: null }), "");
  assert.equal(atKey({ p: "ch3.para2", finished: ["a", "b"] }), "ch3.para2|a,b");
  assert.equal(atKey({ p: 0.5 }), "0.5|");
});
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
