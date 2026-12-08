// The Runs page's cards and monitor rack (static/js/runrack.js): numbers about a run only, lamps for done / working /
// waiting / failed, and a track that never passes what is done. Run by tests/test_js_runrack.py.
import assert from "node:assert/strict";
import { lampOf, rackTiles, runCard, runFraction } from "../../src/lorekeeper/web/static/js/runrack.js";

const t = (name, fn) => { fn(); console.log("ok", name); };
const job = (status, progress) => ({ status, progress });

t("a finished run is whole, a queued one has no total", () => {
  assert.equal(runFraction(job("done", { chunks: 12, index: 3 })), 1);
  assert.equal(runFraction(job("queued", {})), null);
});
t("parts done count the part at `index` only after chunk_done", () => {
  assert.equal(runFraction(job("running", { chunks: 10, index: 4, last: "chunk" })), 0.4);
  assert.equal(runFraction(job("running", { chunks: 10, index: 4, last: "chunk_done" })), 0.5);
  assert.equal(runFraction(job("running", { chunks: 10, last: "chunk", done: 3 })), 0.3);
});
t("the fraction is clamped to 0..1 and never passes the parts there are", () => {
  assert.equal(runFraction(job("running", { chunks: 4, index: 9, last: "chunk_done" })), 1);
  assert.equal(runFraction(job("stopped", { chunks: 4, index: -3, last: "chunk" })), 0);
});
t("pictures run by pictures drawn, and with no total there is no track", () => {
  assert.equal(runFraction(job("running", { art: [13, 52], phase: "art", last: "art" })), 0.25);
  assert.equal(runFraction(job("running", { art: [12, 0], phase: "art", last: "art" })), null);
  assert.equal(runFraction(job("running", { chunks: 10, index: 2, art: [1, 2], last: "chunk" })), 0.2);   // reading still, not the pictures stage
});
t("a total held back (no chunks) gives no fraction, never a guess", () => {
  assert.equal(runFraction(job("running", { index: 2, last: "chunk_done" })), null);
});
t("lamps: done lit, working live, waiting unlit, failed bad", () => {
  assert.deepEqual(["done", "running", "stopping", "queued", "stopped", "interrupted", "failed", "huh"].map(lampOf),
    ["lit", "live", "live", "unlit", "unlit", "unlit", "bad", "unlit"]);
});

const base = { side: false, chapterMode: true, steps: { at: 2, count: 6, label: "Fact-checking" }, parts: [11, 27], elapsed: 700, remaining: 1090,
  rate: 5173.4, usage: { cost_usd: 0.132, output_tokens: 3000, seconds: 55, refusals: 0 }, local: false, now: "" };
const by = (tiles, k) => tiles.find((x) => x.key === k);

t("a running run: stage, chapters, time and cost, each with words as well as a lamp", () => {
  const r = rackTiles({ ...base, status: "running" });
  assert.deepEqual(r.map((x) => x.key), ["stage", "parts", "time", "cost"]);
  assert.deepEqual([by(r, "stage").value, by(r, "stage").sub, by(r, "stage").lamp], ["Fact-checking", "Step 3 of 6", "live"]);
  assert.deepEqual([by(r, "parts").label, by(r, "parts").value, by(r, "parts").sub, by(r, "parts").lamp], ["Chapters", "11 of 27", "41% done", "live"]);
  assert.deepEqual([by(r, "time").value, by(r, "time").sub], ["11m 40s", "About 18m 10s left"]);
  assert.deepEqual([by(r, "cost").value, by(r, "cost").sub], ["$0.132", "54.5 tokens a second"]);
});
t("whole-word parts say Parts", () => assert.equal(by(rackTiles({ ...base, status: "running", chapterMode: false }), "parts").label, "Parts"));
t("done: every tile lit, all steps", () => {
  const r = rackTiles({ ...base, status: "done", parts: [27, 27], steps: { at: -1, count: 6, label: "" } });
  assert.deepEqual(r.map((x) => x.lamp), ["lit", "lit", "lit", "lit"]);
  assert.equal(by(r, "stage").sub, "All 6 steps");
});
t("failed: the stage is bad and says where; unfinished chapters stay unlit-or-live, never lit", () => {
  const r = rackTiles({ ...base, status: "failed", steps: { at: 2, count: 6, label: "Fact-checking" }, remaining: NaN });
  assert.deepEqual([by(r, "stage").value, by(r, "stage").sub, by(r, "stage").lamp], ["Failed", "At fact-checking", "bad"]);
  assert.deepEqual(r.map((x) => x.lamp), ["bad", "unlit", "unlit", "lit"].map((v, i) => (i === 3 ? "unlit" : v)));   // only the stage is bad; nothing else is working or done
});
t("queued: nothing is lit and the clock is a dash", () => {
  const r = rackTiles({ ...base, status: "queued", parts: [0, 0], elapsed: null, usage: null, rate: 0, steps: { at: -1, count: 6, label: "" } });
  assert.deepEqual(r.map((x) => x.lamp), ["unlit", "unlit", "unlit", "unlit"]);
  assert.equal(by(r, "time").value, "—");
  assert.equal(by(r, "cost").value, "—");
});
t("a local run costs nothing and says so; a total held back shows the count alone", () => {
  const r = rackTiles({ ...base, status: "running", local: true, usage: null, parts: [4, 0] });
  assert.deepEqual([by(r, "cost").value, by(r, "cost").sub], ["Local", "Runs on this computer, no charge"]);
  assert.deepEqual([by(r, "parts").value, by(r, "parts").sub], ["4", ""]);
});
t("the parts count never passes the total", () => assert.equal(by(rackTiles({ ...base, status: "running", parts: [40, 27] }), "parts").value, "27 of 27"));
t("a pictures run has a pictures tile with its cost and no parts", () => {
  const r = rackTiles({ ...base, status: "running", side: true, art: [12, 52, 0.4], usage: null });
  assert.deepEqual(r.map((x) => x.key), ["stage", "pictures", "time", "cost"]);
  assert.deepEqual([by(r, "pictures").value, by(r, "pictures").sub], ["12 of 52", "$0.400 on pictures"]);
  assert.equal(by(r, "cost").value, "$0.400");
});
t("the line naming the chapter being read is only carried through, and only while running", () => {
  assert.match(by(rackTiles({ ...base, status: "running", now: "Reading Chapter 12" }), "stage").sub, /Reading Chapter 12$/);
  assert.equal(by(rackTiles({ ...base, status: "failed", now: "Reading Chapter 12" }), "stage").sub.includes("Chapter 12"), false);
});
t("a card is the lamp, the words given and the fraction", () => {
  const c = runCard(job("running", { chunks: 10, index: 4, last: "chunk_done" }), { partText: "part 6 of 10", stateLabel: "Running" });
  assert.deepEqual(c, { lamp: "live", state: "Running", part: "part 6 of 10", fraction: 0.5 });
});
