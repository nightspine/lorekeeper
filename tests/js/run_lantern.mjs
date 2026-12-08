// lantern.js: the Reader's floating position bar says only what the position has reached.
//   node tests/js/run_lantern.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

// ---- a small fake DOM: just what dom.js h() and lantern.js touch (the real Reader is not mountable in Node) ----
class FakeNode {}
class FakeText extends FakeNode { constructor(t) { super(); this.data = String(t); } }
class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.dataset = {}; this.style = {}; this.className = ""; this.id = "";
    const cls = () => this.className.split(/\s+/).filter(Boolean);
    this.classList = { add: (...cs) => { for (const c of cs) if (!cls().includes(c)) this.className = [...cls(), c].join(" "); },
      contains: (c) => cls().includes(c),
      toggle: (c, on) => { const want = on ?? !cls().includes(c); this.className = (want ? [...cls().filter((x) => x !== c), c] : cls().filter((x) => x !== c)).join(" "); return want; } };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  get title() { return this.attrs.title ?? ""; }
  set title(v) { this.attrs.title = String(v); }
  addEventListener() {}
  append(...cs) { this.childNodes.push(...cs); }
}
globalThis.Node = FakeNode;
globalThis.document = { createElement: (t) => new FakeElement(t), createTextNode: (t) => new FakeText(t) };

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { finishLabel, lanternLabel, markStepTicks, markTrackTicks, peopleSummary, trackTicks } = await import(join(js, "lantern.js"));
const { h } = await import(join(js, "dom.js"));
const { chapterReached, chapterShown, placed } = await import(join(js, "chaptershown.js"));
const { stepList, stepState } = await import(join(js, "steps.js"));
const { view } = await import(join(js, "gating.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

// Four blocks to a chapter: Chapter I at 0, II at .25, III at .5, IV at .75, each with a title the bar must not leak early.
const pos = { blockStart: (b) => b / 16, blockEnd: (b) => (b + 1) / 16 };
const secret = ["The Mansion", "Vault of Whispers", "Count Orlok", "Last Light"];
const map = secret.map((t, i) => ({ title: `Chapter ${["I", "II", "III", "IV"][i]}: ${t}`, start: i * 4, story: true }));
const list = stepList(map, null, pos);
const labels = (p) => { const st = stepState(list, p); return [lanternLabel(st, p), finishLabel(st)].filter(Boolean).join(" | "); };

for (const [name, p, reached] of [["at 0%", 0, []], ["part way into Chapter II", 0.3, [0, 1]], ["at the end of Chapter II", 0.5 - 1e-6, [0, 1]], ["in the last chapter", 0.8, [0, 1, 2, 3]]]) {
  test(`the bar's words ${name} name no chapter the position has not entered`, () => {
    const said = labels(p);
    secret.forEach((t, i) => { if (!reached.includes(i)) assert.ok(!said.includes(t), `${t} leaked in: ${said}`); });
    for (const w of ["Mansion", "Vault", "Orlok", "Light"].filter((_, i) => !reached.includes(i))) assert.ok(!said.includes(w), `${w} leaked in: ${said}`);
  });
}
test("the bar's words, position by position", () => {
  assert.equal(labels(0), "Reading position. You haven't started Chapter I yet. | I finished Chapter I");
  assert.equal(labels(0.3), "Reading position. You're part way through Chapter II. | I finished Chapter II");
  assert.equal(labels(1), "Reading position. You've finished the book.");
});
test("finishing: nothing to finish at the end, and no steps no label", () => {
  assert.equal(finishLabel(stepState(list, 1)), null);
  assert.equal(finishLabel(stepState([], 0.4)), null);
  assert.equal(lanternLabel(stepState([], 0.4), 0.4), "Reading position");
});

// ---- the ticks, mounted: a chapter the position has not entered is only a number, in the tooltip and the accessible name ----
// Eight chapters of 1,000 words each, the way the Reader places its chapter map (chaptershown.js placed), named by the
// Reader's own rule: chapterShown at the position. The tick builders are the ones reader.js calls (and a source check
// below keeps it calling them with chapterName), so a bypass in either place shows up here.
const titles = ["Chapter I The Mansion", "Chapter II Vault of Whispers", "Chapter III Count Orlok", "Chapter IV Last Light", "Chapter V The Fall of Rain", "Chapter VI Under the Mill", "Chapter VII Black Harbour", "Chapter VIII The Quiet Door"];
const hidden = ["Mansion", "Vault", "Whispers", "Orlok", "Last Light", "Rain", "Mill", "Harbour", "Quiet", "Door"];
const mapChapters = titles.map((title, i) => ({ title, start: i * 10, story: true, words: 1000, number: i + 1 }));
const placedMap = new Map(placed(mapChapters, 8000).map((c) => [c.start, c]));
const nameAt = (p) => (c) => chapterShown(placedMap.get(c.start), { p }, (t) => t);
const reachedAt = (p) => (c) => chapterReached(placedMap.get(c.start), { p });
const isPart = (c) => /^(part|book)\b/i.test(c.title);
const leaks = (texts) => texts.flatMap((t) => hidden.filter((w) => t.includes(w)).map((w) => `${w} in "${t}"`));
const mount = (p) => trackTicks(h, mapChapters, { name: nameAt(p), reached: reachedAt(p), isPart, left: (c) => c.start });
const move = (ticks, p, name = nameAt(p)) => markTrackTicks(ticks, mapChapters, { name, reached: reachedAt(p), isPart });
const numbersOnly = (t) => /^(Chapter \d+|Section \d+)$/.test(t);
test("track ticks as mounted at the start: only the chapter the position stands at is named, every other one a number", () => {
  const ticks = mount(0);
  assert.equal(ticks.length, 8);
  assert.deepEqual(leaks(ticks.slice(1).map((t) => t.title)), []);
  ticks.slice(1).forEach((t, i) => assert.ok(numbersOnly(t.title), `tick ${i + 1}: "${t.title}"`));
});
test("track ticks after a position change: reached ones are named and tinted, the rest stay numbers", () => {
  const ticks = mount(0);
  move(ticks, 0.3);                                    // inside Chapter III (3,000 of 8,000 words)
  ticks.forEach((t, i) => {
    const reached = i <= 2;
    assert.equal(t.classList.contains("read"), reached, `tint ${i}`);
    if (reached) assert.equal(t.title, titles[i]);
    else assert.ok(numbersOnly(t.title), `tick ${i}: "${t.title}"`);
  });
  assert.deepEqual(leaks(ticks.filter((_, i) => i > 2).map((t) => t.title)), []);
  move(ticks, 0.05);                                   // a move back puts the titles away again
  ticks.forEach((t, i) => { if (i > 0) assert.ok(numbersOnly(t.title), `after moving back, tick ${i}: "${t.title}"`); });
  assert.deepEqual(leaks(ticks.slice(1).map((t) => t.title)), []);
  assert.ok(!ticks[3].classList.contains("read"));
});
test("a bypass of the name rule is caught: with the title handed straight over, the check finds the leak", () => {
  const ticks = mount(0);
  move(ticks, 0.3, (c) => c.title);                    // what a regression would do
  assert.ok(leaks(ticks.slice(3).map((t) => t.title)).length > 0, "the leak check must notice a bypass");
  assert.throws(() => ticks.slice(3).forEach((t) => assert.ok(numbersOnly(t.title), t.title)));
});
test("step ticks (the card's row and the Jump sheet's): title and accessible name of a chapter ahead are numbers only", () => {
  const list = stepList(mapChapters.map((c) => ({ ...c })), null, { blockStart: (b) => b / 80, blockEnd: (b) => (b + 10) / 80 });
  const buttons = list.map(() => new FakeElement("button"));
  for (const p of [0, 0.3, 0.55, 0.999, 0.1]) {                  // forward, to near the end, and back again
    markStepTicks(buttons, stepState(list, p), p);
    buttons.forEach((b, i) => {
      const c = list[i];
      const state = b.dataset.state;
      if (c.to <= p + 1e-9) assert.equal(state, "done");
      if (state === "ahead") {
        const said = [b.title, b.getAttribute("aria-label")];
        assert.deepEqual(leaks(said), [], `tick ${i} at ${p}`);
        assert.ok(/^Chapter \d+, not read yet\. Mark it finished$/.test(b.getAttribute("aria-label")), b.getAttribute("aria-label"));
        assert.equal(b.title, "");
      }
    });
  }
});
test("reader.js builds and repaints its ticks only through these helpers, naming chapters with chapterName", () => {
  const src = readFileSync(join(js, "reader.js"), "utf8");
  assert.ok(src.includes("trackTicks(h, s.map.chapters, { name: chapterName,"), "tick construction bypasses chapterName");
  assert.ok(src.includes("markTrackTicks(el.chTicks || [], s.map.chapters, { name: chapterName,"), "tick repaint bypasses chapterName");
  assert.ok(src.includes("markStepTicks(bs, st, s.p)"), "step ticks bypass tickInfo");
  assert.ok(!/\.tick[^\n]*title:\s*c\.title/.test(src), "a tick is titled with the raw chapter title");
});

// The people button counts the view's people and creatures and no one else: checked against the Dracula example, where
// the expected number is worked out from the raw index (an entity counts once its own `from` anchor is at or before the
// position), independent of gating.js.
const dracula = JSON.parse(readFileSync(join(here, "../../examples/dracula/dracula.json"), "utf8"));
const ord = new Map(dracula.anchors.map((a, i) => [a.id, i]));
const initials = (n) => n.split(/\s+/).map((w) => w[0]).slice(0, 2).join("");
const metAt = (anchor) => dracula.entities.filter((e) => (e.type === "person" || e.type === "creature") && (anchor == null ? false : ord.get(e.from) <= ord.get(anchor)));
const peopleOf = (v) => v.entities.filter((e) => e.type === "person" || e.type === "creature");
const stops = [null, dracula.anchors[0].id, dracula.anchors[Math.floor(dracula.anchors.length * 0.1)].id, dracula.anchors[Math.floor(dracula.anchors.length / 2)].id, dracula.anchors.at(-1).id];
let last = -1;
for (const [i, anchor] of stops.entries()) {
  test(`people button at stop ${i} (${anchor ?? "before the first anchor"}) counts only people the position has reached`, () => {
    const v = view([dracula], { book: dracula.work?.id ?? "dracula", anchor });
    const sum = peopleSummary(peopleOf(v), initials);
    const want = metAt(anchor);
    assert.equal(sum ? sum.count : 0, want.length);
    if (anchor == null) assert.equal(sum, null);
    if (sum) {
      assert.ok(sum.count >= last, "the count only grows as the reader goes on");
      last = sum.count;
      assert.ok(sum.faces.length <= 2);
      // every face and the label come from a person the position has reached; the total in the book is never said
      const total = dracula.entities.filter((e) => e.type === "person" || e.type === "creature").length;
      if (anchor !== stops.at(-1)) assert.ok(sum.count < total, "a count that included people still ahead would equal the total");
      assert.ok(sum.label.includes(String(sum.count)) && !sum.label.includes(String(total)) || sum.count === total);
      const names = new Set(peopleOf(v).map((e) => initials(e.name)));
      for (const f of sum.faces) assert.ok(names.has(f));
    }
  });
}
test("one person is singular", () => {
  assert.equal(peopleSummary([{ name: "Mina Murray" }], initials).label, "Who's who, 1 person or creature you've met");
});
process.exit(failed ? 1 : 0);
