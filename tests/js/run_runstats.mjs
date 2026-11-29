// runstats.js: the Runs page's whole-run totals, the Started cell and the phone jump row.
//   node tests/js/run_runstats.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { addEvent, newTally, runTotals, runSections, startedLabel, startedTitle } =
  await import(join(here, "../../src/lorekeeper/web/static/js/runstats.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };
const fold = (evs) => evs.reduce(addEvent, newTally());

const first = [
  { type: "queued", t: 990 }, { type: "running", t: 1000 },
  { type: "start", t: 1001, chunks: 4, done: 0, words: 4000, words_done: 0 },
  { type: "chunk_done", t: 1060, words: 1000, seconds: 50, usage: { output_tokens: 500, seconds: 40, cost_usd: 0.01, refusals: 0 } },
  { type: "chunk_done", t: 1120, words: 1000, seconds: 50, usage: { output_tokens: 1000, seconds: 80, cost_usd: 0.02, refusals: 1 } },
  { type: "stopped", t: 1130 }, { type: "log", t: 5000, line: "late" },
];

test("one attempt: its time, its speed, its usage", () => {
  const r = runTotals(fold(first), { now: 9999, live: false });
  assert.equal(r.elapsed, 130);
  assert.equal(r.rate, 20);
  assert.deepEqual(r.usage, { output_tokens: 1000, seconds: 80, cost_usd: 0.02, refusals: 1 });
});

test("a resume adds to the totals; it never starts them at 0", () => {
  const evs = [...first, { type: "queued", t: 2000, resume: true }, { type: "running", t: 2010, resume: true },
    { type: "start", t: 2011, chunks: 4, done: 2, words: 4000, words_done: 2000 }];
  const live = runTotals(fold(evs), { now: 2015, live: true });
  assert.equal(live.elapsed, 135);   // 130 before, 5 so far
  assert.equal(live.rate, 20);       // the parts done in the first attempt still count
  assert.equal(live.usage.cost_usd, 0.02);
  const more = [...evs, { type: "chunk_done", t: 2070, words: 1000, seconds: 25, usage: { output_tokens: 300, seconds: 20, cost_usd: 0.005, refusals: 0 } },
    { type: "done", t: 2100 }];
  const r = runTotals(fold(more), { now: 9999, live: false });
  assert.equal(r.elapsed, 220);
  assert.equal(r.words, 3000);
  assert.equal(r.seconds, 125);
  assert.equal(r.usage.output_tokens, 1300);
  assert.equal(r.usage.seconds, 100);
  assert.ok(Math.abs(r.usage.cost_usd - 0.025) < 1e-9);
  assert.equal(r.usage.refusals, 1);
});

test("a run cut off by a restart ends at its last event", () => {
  const evs = [{ type: "running", t: 100 }, { type: "chunk_done", t: 160, words: 600, seconds: 60, usage: { cost_usd: 0.1 } },
    { type: "log", t: 170, line: "x" }];
  assert.equal(runTotals(fold(evs), { now: 9999, live: false }).elapsed, 70);
  // resumed later: the gap between is not counted
  const r = runTotals(fold([...evs, { type: "queued", t: 500 }, { type: "running", t: 510 }]), { now: 520, live: true });
  assert.equal(r.elapsed, 80);
  assert.equal(r.usage.cost_usd, 0.1);
});

test("a resume from an earlier checkpoint drops the parts it redoes", () => {
  const evs = [{ type: "running", t: 0 }, { type: "chunk_done", t: 10, words: 100, seconds: 10 }, { type: "chunk_done", t: 20, words: 300, seconds: 10 },
    { type: "running", t: 30 }, { type: "start", t: 31, done: 1 }];
  const r = runTotals(fold(evs));
  assert.equal(r.words, 100);
  assert.equal(r.rate, 10);
});

test("the same log sent twice (a reconnecting stream) folds once", () => {
  const numbered = first.map((e, n) => ({ n, ...e }));
  const once = runTotals(fold(numbered), { now: 9999, live: false });
  const twice = runTotals(fold([...numbered, ...numbered]), { now: 9999, live: false });
  assert.deepEqual(twice, once);
  // and a reconnect partway, then the rest
  const part = runTotals(fold([...numbered.slice(0, 4), ...numbered]), { now: 9999, live: false });
  assert.deepEqual(part, once);
});

test("nothing started: no elapsed, no speed, no usage", () => {
  const r = runTotals(fold([{ type: "queued", t: 5 }]), { now: 50, live: false });
  assert.equal(r.elapsed, null);
  assert.equal(r.rate, 0);
  assert.equal(r.usage, null);
  assert.equal(runTotals(newTally()).elapsed, null);
});

test("bad input is ignored", () => {
  const r = runTotals(fold([null, "x", { type: "running", t: "soon" }, { type: "chunk_done", words: -5, seconds: NaN, usage: "x" }]));
  assert.equal(r.rate, 0);
  assert.equal(r.usage, null);
});

test("startedLabel: always date and time, the year only when it is another year", () => {
  const t = Date.UTC(2026, 9, 28, 14, 5) / 1000;
  const now = Date.UTC(2026, 10, 29) / 1000;
  assert.equal(startedLabel(t, { now, locale: "en-GB", timeZone: "UTC" }), "28 Oct, 14:05");
  const us = startedLabel(t, { now, locale: "en-US", timeZone: "UTC" });
  assert.match(us, /^Oct 28, 2:05\sPM$/);
  assert.doesNotMatch(us, / at /);   // date and time joined by a comma, never Safari's " at "
  assert.match(startedLabel(t, { now: Date.UTC(2027, 0, 2) / 1000, locale: "en-GB", timeZone: "UTC" }), /2026/);
  // two runs of one book on one day read differently
  assert.notEqual(startedLabel(t, { now, locale: "en-GB", timeZone: "UTC" }), startedLabel(t + 3600, { now, locale: "en-GB", timeZone: "UTC" }));
  assert.equal(startedLabel(0), "");
  assert.equal(startedLabel(undefined), "");
});

test("startedTitle: the full date and time", () => {
  const t = Date.UTC(2026, 9, 28, 14, 5, 9) / 1000;
  const s = startedTitle(t, { locale: "en-GB", timeZone: "UTC" });
  assert.match(s, /^Started Wednesday,? 28 October 2026/);
  assert.match(s, /14:05:09/);
  assert.equal(startedTitle(null), "");
});

test("runSections: a build has five sections, a drawing run two", () => {
  assert.deepEqual(runSections().map((s) => s[1]), ["Progress", "Totals", "Discoveries", "Parts", "Log"]);
  assert.deepEqual(runSections({ side: true }).map((s) => s[0]), ["progress", "log"]);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
