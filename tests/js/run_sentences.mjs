// sentences.js: the Overview's two-sentence recap never stops on a title or an initial.
//   node tests/js/run_sentences.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const { ABBREVIATIONS, firstSentences, sentences } = await import(join(here, "../../src/lorekeeper/web/static/js/sentences.js"));
const { HONORIFICS } = await import(join(here, "../../src/lorekeeper/web/static/js/readnames.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.message}`); } };

test("a title's full stop does not end the sentence (the Overview's Dracula recap)", () => {
  const recap = "Dracula's voyage brought deaths at Whitby, and Lucy Westenra has been weakening under an unexplained illness. "
    + "Dr. Seward, who loves her, has called in Van Helsing. They fear for her.";
  assert.equal(firstSentences(recap), "Dracula's voyage brought deaths at Whitby, and Lucy Westenra has been weakening under an unexplained illness. "
    + "Dr. Seward, who loves her, has called in Van Helsing.");
});

for (const [t, rest] of [["Mr.", "Hawkins"], ["Mrs.", "Harker"], ["St.", "George's Day"], ["Prof.", "Moriarty"], ["Capt.", "Morstan"]]) {
  test(`"${t}" keeps its name in the same sentence`, () => {
    assert.deepEqual(sentences(`He left on the eve of ${t} ${rest}. Then night fell.`), [`He left on the eve of ${t} ${rest}. `, "Then night fell."]);
  });
}

test("an initial keeps its name", () => {
  assert.deepEqual(sentences("A letter came from J. Smith of Exeter. He read it twice."), ["A letter came from J. Smith of Exeter. ", "He read it twice."]);
  assert.equal(firstSentences("The note was signed A. B. Hawkins. It was short. Nothing else.", 1), "The note was signed A. B. Hawkins.");
});

test("an ordinary word that is also a title still ends a sentence", () => {
  assert.deepEqual(sentences("He thought of his brother. The old man slept."), ["He thought of his brother. ", "The old man slept."]);
  assert.deepEqual(sentences("She waited for the doctor. He came at dawn."), ["She waited for the doctor. ", "He came at dawn."]);
});

test("a lower-case abbreviation-like word ends a sentence", () => {
  assert.deepEqual(sentences("He said no. She left."), ["He said no. ", "She left."]);
});

test("! and ? end sentences, closing quotes stay with them", () => {
  assert.deepEqual(sentences("He cried “Go!” Why? Because."), ["He cried “Go!” ", "Why? ", "Because."]);
});

test("text with no full stop, or nothing, comes back as it is", () => {
  assert.equal(firstSentences("No full stop here"), "No full stop here");
  assert.equal(firstSentences(""), "");
  assert.equal(firstSentences(null), "");
  assert.equal(firstSentences("One. Two without an end"), "One. Two without an end");
});

test("the abbreviations are titles the name rules know, plus suffixes, never whole words", () => {
  for (const w of ["dr", "mr", "mrs", "st", "prof"]) assert.ok(ABBREVIATIONS.has(w) && HONORIFICS.has(w), w);
  for (const w of ["brother", "the", "old", "doctor", "father"]) assert.ok(!ABBREVIATIONS.has(w), w);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");
