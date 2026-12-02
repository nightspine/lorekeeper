// openversion.js: Home opens the book's default version at the Reading entry's position.
//   node tests/js/run_openversion.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { currentHash, defaultVersion } = await import(join(here, "../../src/lorekeeper/web/static/js/openversion.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

const book = { versions: [{ key: "old", isDefault: false }, { key: "new", isDefault: true }] };
const entry = (key, hash) => ({ key, hash });

test("an older key is swapped for the default, the rest kept", () => {
  assert.equal(currentHash(book, entry("old", "#/reader?i=old&p=0.42&fin=a&tab=cast")), "#/reader?i=new&p=0.42&fin=a&tab=cast");
});
test("the default key stays as it is", () => {
  const h = "#/reader?p=0.1&i=new";
  assert.equal(currentHash(book, entry("new", h)), h);
});
test("keys with odd characters are encoded", () => {
  const b = { versions: [{ key: "a/x", isDefault: false }, { key: "b y&z", isDefault: true }] };
  assert.equal(currentHash(b, entry("a/x", "#/reader?i=a%2Fx&p=0.5")), "#/reader?i=b+y%26z&p=0.5");
});
test("an entry that is not one of the book's versions is left alone", () => {
  const h = "#/reader?i=other&p=0.3";
  assert.equal(currentHash(book, entry("other", h)), h);
});
test("no default flag: the first version", () => {
  const b = { versions: [{ key: "a" }, { key: "b" }] };
  assert.equal(defaultVersion(b).key, "a");
  assert.equal(currentHash(b, entry("b", "#/reader?i=b&p=0.3")), "#/reader?i=a&p=0.3");
});
test("no versions, no i= and no entry change nothing", () => {
  assert.equal(currentHash({ versions: [] }, entry("old", "#/reader?i=old")), "#/reader?i=old");
  assert.equal(currentHash(book, entry("old", "#/reader")), "#/reader");
  assert.equal(currentHash(book, null), undefined);
});
if (failed) process.exit(1);
