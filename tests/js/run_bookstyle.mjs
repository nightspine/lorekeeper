// bookstyle.js: which style a book's new-picture flows start from, and what the Picture style row and sheet say.
//   node tests/js/run_bookstyle.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { atKey, cleanBookStyle, isMissingRoute, cleanPreviews, previewsLine, startStyle, styleSentence, switchProviders } =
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
const H = "a".repeat(64);
const answer = (extra = {}) => ({
  scene: { kind: "event", target: "e14", chapter: "Chapter XIV Dr. Seward's Diary", storyChapter: 14, chosen: "person" },
  providers: { gemini: { ink: { url: `/api/previews/${H}/gemini/ink?v=12`, stale: false } } },
  moments: [{ kind: "event", target: "e1", chapter: "Chapter I", storyChapter: 1, summary: "Harker arrives." }],
  drawing: false, bookStyle: { style: "ink", name: "Ink" }, ...extra,
});
test("cleanPreviews: a hidden answer keeps no scene, no providers and no file URL", () => {
  const r = cleanPreviews(answer({ hidden: true }), { p: "toc5.para3", finished: [] });
  assert.equal(r.hidden, true);
  assert.equal(r.scene, null);
  assert.deepEqual(r.providers, {});
  assert.ok(!JSON.stringify(r).includes("/api/previews/"));
  assert.ok(!JSON.stringify(r).includes("Seward"));
  assert.equal(r.moments.length, 1);   // the moments the position may see still list
  assert.equal(r.bookStyle.style, "ink");
});
test("cleanPreviews: a shown answer keeps the scene and adds the position to file URLs", () => {
  const r = cleanPreviews(answer(), { p: "toc20.para1", finished: ["b1"] });
  assert.equal(r.hidden, false);
  assert.equal(r.scene.storyChapter, 14);
  assert.equal(r.providers.gemini.ink.url, `/api/previews/${H}/gemini/ink?v=12&p=toc20.para1&finished=b1`);
  // no position (the book page): the URL as served
  assert.equal(cleanPreviews(answer()).providers.gemini.ink.url, `/api/previews/${H}/gemini/ink?v=12`);
  // a URL already carrying a position is left alone
  const pre = cleanPreviews(answer({ providers: { gemini: { ink: { url: `/api/previews/${H}/gemini/ink?v=12&p=x1`, stale: true } } } }), { p: "y2" });
  assert.equal(pre.providers.gemini.ink.url, `/api/previews/${H}/gemini/ink?v=12&p=x1`);
  assert.equal(pre.providers.gemini.ink.stale, true);
});
test("cleanPreviews: files of another shape, provider or style are left out", () => {
  const r = cleanPreviews(answer({ providers: {
    gemini: { ink: { url: `/api/previews/${H}/openai/ink?v=1` }, watercolour: { url: "https://evil.example/x.png" } },
    "Bad!": { ink: { url: `/api/previews/${H}/Bad!/ink?v=1` } },
  } }));
  assert.deepEqual(r.providers, {});
  assert.equal(cleanPreviews(null), null);
  assert.equal(cleanPreviews(answer({ hidden: "yes" })).hidden, false);   // only true hides
});

test("isMissingRoute: an older server or a book with no pictures is silent, anything else is a failure", () => {
  assert.equal(isMissingRoute({ status: 404 }), true);                        // no such route: an older server
  assert.equal(isMissingRoute({ status: 404, code: "" }), true);
  assert.equal(isMissingRoute({ status: 404, code: "no-edition" }), true);
  assert.equal(isMissingRoute({ status: 404, code: "not-found" }), true);
  assert.equal(isMissingRoute({ status: 500 }), false);                       // QA-034: the route's own server error
  assert.equal(isMissingRoute({ status: 502, code: "x" }), false);
  assert.equal(isMissingRoute({ status: 404, code: "other" }), false);
  assert.equal(isMissingRoute(new TypeError("Failed to fetch")), false);      // a dropped connection
  assert.equal(isMissingRoute(null), false);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
