// "Show chapter titles": the one control on author tools (the build form's Sections, the Add pictures chapter list) that
// shows the titles of chapters the person has not reached. Bound to the same per-book flag as the Runs monitor's
// "I've read this book" gate (reading.js `titlesRevealed`, localStorage `lk-reveal-<bookId>`).
import { h } from "./dom.js";
import { setTitlesRevealed, titlesRevealed } from "./reading.js";

/** The control for uploaded book `bookId`, or null without one; `onChange(on)` after each change. */
export function titlesToggle(bookId, onChange = () => {}) {
  if (!bookId) return null;
  const box = h("input", { type: "checkbox", checked: titlesRevealed(bookId) });
  box.addEventListener("change", () => { setTitlesRevealed(bookId, box.checked); onChange(box.checked); });
  return h("label.titles-toggle", box, h("span", "Show chapter titles"),
    h("span.hint", "Until then a chapter you haven't reached shows only its number."));
}
