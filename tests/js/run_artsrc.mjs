// artsrc.js: picture variant URLs.   node tests/js/run_artsrc.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
const here = dirname(fileURLToPath(import.meta.url));
const { WIDTHS, fallbackWidth, isArtBase, isCardUrl, sizedSrcset, sizedUrl, srcsetFor, variantUrl } = await import(join(here, "../../src/lorekeeper/web/static/js/artsrc.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const base = "/api/art/6211b79150ee/ink/pa1b2c3d4";
test("widths are the contract's", () => assert.deepEqual(WIDTHS, [160, 320, 640, 1280]));
test("srcset lists every width", () => assert.equal(srcsetFor(base), WIDTHS.map((w) => `${base}?w=${w} ${w}w`).join(", ")));
test("only picture file urls get variants", () => {
  for (const u of [`${base}?w=160`, "/api/art/x/refs/abcdef", "https://x.test/a.png", "", null, "/api/art/a/b/c/d"]) { assert.equal(isArtBase(u), false, String(u)); assert.equal(srcsetFor(u), null); }
});
test("a width not served is refused", () => { assert.equal(variantUrl(base, 200), null); assert.equal(variantUrl(base, 320), `${base}?w=320`); });
test("fallback width covers 2x", () => { assert.equal(fallbackWidth(24), 160); assert.equal(fallbackWidth(80), 160); assert.equal(fallbackWidth(81), 320); assert.equal(fallbackWidth(5000), 1280); });
const H = "a".repeat(64), SHA = "b".repeat(64);
test("card urls get a width, keeping their own query", () => {
  assert.equal(sizedUrl("/api/styles/moody-noir/preview?v=1795984638517", 320), "/api/styles/moody-noir/preview?v=1795984638517&w=320");
  assert.equal(sizedUrl("/api/styles/moody-noir/reference?v=abcdef012345", 160), "/api/styles/moody-noir/reference?v=abcdef012345&w=160");
  assert.equal(sizedUrl("/api/styles/moody-noir/preview", 640), "/api/styles/moody-noir/preview?w=640");
  assert.equal(sizedUrl(`/api/previews/${H}/gemini/ink?v=12&p=a3&finished=one`, 320), `/api/previews/${H}/gemini/ink?v=12&p=a3&finished=one&w=320`);
  assert.equal(sizedUrl(`/api/art/${H}/refs/${SHA}`, 160), `/api/art/${H}/refs/${SHA}?w=160`);
  assert.equal(sizedUrl(base, 320), `${base}?w=320`);
});
test("anything else is shown as given", () => {
  for (const u of ["/static/styles/ink.webp", "blob:http://x/1", "https://x.test/a.png", `/api/previews/${H}/gemini/ink?v=1&w=320`,
                   "/api/styles/x/preview?thumb=1", `/api/art/${H}/refs/short`, "/api/styles/x/other", null, ""]) {
    assert.equal(sizedUrl(u, 320), null, String(u)); assert.equal(isCardUrl(u), false, String(u)); assert.equal(sizedSrcset(u), null);
  }
  assert.equal(sizedUrl("/api/styles/x/preview", 200), null);
});
test("sized srcset lists every width", () => {
  const u = "/api/styles/x/preview?v=3";
  assert.equal(sizedSrcset(u), WIDTHS.map((w) => `${u}&w=${w} ${w}w`).join(", "));
  assert.equal(sizedSrcset(base), srcsetFor(base));
});
process.exit(failed ? 1 : 0);
