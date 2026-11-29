// wayback.js: the way back from Read, and which hashchanges are a tab switch.
//   node tests/js/run_wayback.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { entryTab, escapeGoesBack, readEntry, tabSwitchEntry, wayBack, wayBackLabel } = await import(join(here, "../../src/lorekeeper/web/static/js/wayback.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const at = (q, route = "reader", parts = []) => ({ route, parts, params: new URLSearchParams(q) });

const mine = { lkTab: "cast" };
test("Back or Forward to an entry this page wrote for the same index is a tab switch", () => {
  assert.equal(tabSwitchEntry(at("i=a&p=480"), mine, "a"), true);
  assert.equal(tabSwitchEntry(at("i=a&p=500&tab=read"), { lkTab: "read", lkPushed: true, lkFrom: "cast" }, "a"), true);
});
test("an entry that recorded other choices is still a tab switch: the page keeps what it shows now", () => {
  for (const q of ["i=a&p=800&edit=1", "i=a&p=800", "i=a&p=800&book=x", "i=a&p=800&fin=x", "i=a&p=800&order=pub", "i=a&p=100&book=y&order=chron&fin=&edit=1"]) {
    assert.equal(tabSwitchEntry(at(q), mine, "a"), true, q);
  }
});
test("another index, a link or typed address, or another route is a new page", () => {
  assert.equal(tabSwitchEntry(at("i=b&p=500"), mine, "a"), false, "another index");
  assert.equal(tabSwitchEntry(at("i=a&p=500"), null, "a"), false, "no state: a link or a typed address");
  assert.equal(tabSwitchEntry(at("i=a&p=500"), { other: 1 }, "a"), false, "state without lkTab");
  assert.equal(tabSwitchEntry(at("show=ready", "library"), mine, "a"), false);
  assert.equal(tabSwitchEntry(at("catalog=c&p=1", "preview", ["x"]), mine, "a"), false);
  assert.equal(tabSwitchEntry(at("p=1"), mine, "a"), false, "no index in the address");
  assert.equal(tabSwitchEntry(at("i=a"), mine, null), false, "no index on screen");
  assert.equal(tabSwitchEntry(null, mine, "a"), false);
});
test("an entry's tab: its state first, else Read or Ask from the address, else Overview", () => {
  assert.equal(entryTab({ lkTab: "cast" }, "i=a"), "cast");
  assert.equal(entryTab({ lkTab: "read" }, new URLSearchParams("i=a")), "read");
  assert.equal(entryTab(null, "i=a&tab=read"), "read");
  assert.equal(entryTab(null, "i=a&tab=ask"), "ask");
  assert.equal(entryTab(null, "i=a&tab=cast"), "overview", "only Read and Ask are kept in the address");
  assert.equal(entryTab({ lkTab: "nonsense" }, "i=a"), "overview");
  assert.equal(entryTab({ lkTab: "__proto__" }, "i=a"), "overview");
});
test("Read opened from a tab goes back to that tab with history.back()", () => {
  assert.deepEqual(wayBack(readEntry("cast")), { tab: "cast", back: true });
  assert.deepEqual(wayBack(readEntry("links")), { tab: "links", back: true });
  assert.deepEqual(wayBack(readEntry("overview")), { tab: "overview", back: true });
});
test("Read opened by address or from the Reading list (no pushed entry) switches to Overview without history; a reload keeps a pushed entry's state, so it still goes back", () => {
  assert.deepEqual(wayBack(null), { tab: "overview", back: false });
  assert.deepEqual(wayBack({ lkTab: "read" }), { tab: "overview", back: false });
  assert.deepEqual(wayBack({ lkTab: "read", lkPushed: "yes", lkFrom: "cast" }), { tab: "overview", back: false });
  assert.deepEqual(wayBack({ lkTab: "cast", lkPushed: true, lkFrom: "chapters" }), { tab: "overview", back: false }, "the entry no longer shows Read");
});
test("a pushed entry never records Read as where it came from", () => {
  assert.deepEqual(readEntry("read"), { lkTab: "read", lkPushed: true, lkFrom: "overview" });
  assert.deepEqual(readEntry(undefined), { lkTab: "read", lkPushed: true, lkFrom: "overview" });
});
test("the way back is named by the tab row's own names", () => {
  assert.deepEqual(wayBackLabel("cast"), { full: "Cast & World", short: "Cast", label: "Back to Cast & World", shortLabel: "Back to Cast" });
  assert.equal(wayBackLabel("overview").short, "Home");
  assert.equal(wayBackLabel("links").full, "Connections");
  assert.equal(wayBackLabel("bogus").full, "Overview");
});
test("Escape goes back only when nothing else would take it", () => {
  const base = { key: "Escape", active: true };
  assert.equal(escapeGoesBack(base), true);
  assert.equal(escapeGoesBack({ ...base, key: "Esc" }), false);
  assert.equal(escapeGoesBack({ ...base, active: false }), false);
  for (const k of ["cardOpen", "menuOpen", "dialogOpen", "entryOpen", "inField", "defaultPrevented", "altKey", "ctrlKey", "metaKey", "shiftKey"]) {
    assert.equal(escapeGoesBack({ ...base, [k]: true }), false, k);
  }
  assert.equal(escapeGoesBack(null), false);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
