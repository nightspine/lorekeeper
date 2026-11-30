// mentions.js: how far the "Where it comes up" chart reaches, and its axis numbers.
//   node tests/js/run_mentions.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { axisNumbers, chartSpan } = await import(join(here, "../../src/lorekeeper/web/static/js/mentions.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// QA-053: during Chapter I of a 28-chapter book the chart is one column, and no axis number names chapter 28.
test("the chart stops at the chapter the position is in, whatever the book's total", () => {
  const data = { total: 28, chapters: [{ n: 1, count: 3 }], current: { n: 1, count: 3 } };
  assert.equal(chartSpan(data), 1);
  assert.deepEqual(axisNumbers(chartSpan(data)), [1]);
});
test("part way through chapter 9 the axis ends at 9", () => {
  const data = { total: 28, chapters: Array.from({ length: 9 }, (_, i) => ({ n: i + 1, count: i })), current: { n: 9, count: 8 } };
  assert.equal(chartSpan(data), 9);
  const nums = axisNumbers(chartSpan(data));
  assert.equal(nums.at(-1), 9);
  assert.ok(nums.every((n) => n <= 9), String(nums));
});
test("in a section that is not story, the last story chapter listed", () => {
  assert.equal(chartSpan({ total: 28, chapters: [{ n: 1 }, { n: 2 }, { n: 3 }], current: null }), 3);
});
test("nothing listed draws nothing", () => {
  assert.equal(chartSpan({ total: 28, chapters: [], current: null }), 0);
  assert.equal(chartSpan(null), 0);
});
test("axis numbers: first, a few between, last", () => {
  assert.deepEqual(axisNumbers(1), [1]);
  assert.deepEqual(axisNumbers(6), [1, 2, 3, 4, 5, 6]);
  assert.deepEqual(axisNumbers(28), [1, 10, 19, 28]);
  assert.deepEqual(axisNumbers(10), [1, 6, 10]);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
