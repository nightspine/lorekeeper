// Sentence splitting for short previews (the Overview's two-sentence recap), dependency-free so node can test it:
//   node tests/js/run_sentences.mjs
// A full stop after a title or an initial ("Dr. Seward", "St. George", "J. Smith") does not end a sentence.
import { HONORIFICS } from "./readnames.js";

// Only the titles that are written abbreviated: HONORIFICS also holds whole words ("brother", "the", "old") that can end
// a sentence, so it is not used whole. Plus a few name suffixes and forms of address it does not carry.
const ABBREVIATED = ["mr", "mrs", "ms", "dr", "st", "prof", "capt", "mme", "mlle", "col", "sgt", "lt", "gen"];
export const ABBREVIATIONS = new Set([...ABBREVIATED.filter((w) => HONORIFICS.has(w)), "jr", "sr", "rev", "messrs", "mt", "ft"]);

const SENTENCE = /[^.!?]+[.!?]+["'’”)]*\s*/g;

/** True when `part` stops on a capitalised abbreviation or a single capital initial, so the next part goes on with it. */
function endsOnAbbreviation(part) {
  const m = /(?:^|[\s(“"‘'—-])(\p{Lu}\p{Ll}{0,5})\.\s*$/u.exec(part);
  if (!m) return false;
  const w = m[1];
  return w.length === 1 || ABBREVIATIONS.has(w.toLowerCase());
}

/** The sentences of `text`, a title or initial and the name after it kept in one sentence. */
export function sentences(text) {
  const s = String(text || "");
  const parts = s.match(SENTENCE);
  if (!parts) return s.trim() ? [s] : [];
  const tail = s.slice(parts.join("").length);
  if (tail.trim()) parts.push(tail);
  const out = [];
  for (const p of parts) {
    if (out.length && endsOnAbbreviation(out[out.length - 1])) out[out.length - 1] += p;
    else out.push(p);
  }
  return out;
}

/** The first `n` sentences of `text`, trimmed. */
export function firstSentences(text, n = 2) {
  return sentences(text).slice(0, n).join("").trim();
}
