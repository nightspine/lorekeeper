// lingertimer.js: an Undo toast stays while hovered or holding focus.   node tests/js/run_lingertimer.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { lingerTimer } = await import(join(here, "../../src/lorekeeper/web/static/js/lingertimer.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const fake = () => { let n = 0; const live = new Set(); return { set: () => { live.add(++n); return n; }, clear: (t) => live.delete(t), live }; };

test("runs, hover holds, leaving restarts", () => {
  const f = fake(); const tm = lingerTimer(20000, () => {}, f);
  assert.equal(tm.running(), true);
  tm.enter(); assert.equal(tm.running(), false);
  tm.leave(false); assert.equal(tm.running(), true);
});
test("pointer leaves while focus is inside: stays held", () => {
  const f = fake(); const tm = lingerTimer(20000, () => {}, f);
  tm.focusIn(); tm.enter(); tm.leave(true);
  assert.equal(tm.running(), false);
  tm.focusOut(false, false); assert.equal(tm.running(), true);
});
test("focus moves within the toast, or leaves while hovered", () => {
  const f = fake(); const tm = lingerTimer(20000, () => {}, f);
  tm.focusIn(); tm.focusOut(true, false); assert.equal(tm.running(), false);   // to another control inside
  tm.focusOut(false, true); assert.equal(tm.running(), false);                  // out, but the pointer is over it
  tm.leave(false); assert.equal(tm.running(), true);
});
test("one timer at a time", () => {
  const f = fake(); const tm = lingerTimer(5, () => {}, f);
  tm.enter(); tm.leave(false); tm.leave(false);
  assert.equal(f.live.size, 1);
});
process.exit(failed ? 1 : 0);
