// lantern.js: the Reader's floating position bar says only what the position has reached.
//   node tests/js/run_lantern.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const js = join(here, "../../src/lorekeeper/web/static/js");
const { finishLabel, lanternLabel, peopleSummary } = await import(join(js, "lantern.js"));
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
