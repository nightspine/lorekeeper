// The bundled example's card, the one way in for a first run: Home and the Library show the same card with the same
// words and the same button, each adding its own line on how to bring a book of your own.
import { cover } from "./build.js";
import { h, icon } from "./dom.js";

export const EXAMPLE_BUTTON = "Open the example";

/** The Reader on the example index `d` (an `/api/library` entry). */
export function exampleHref(d) {
  return `#/reader?i=${encodeURIComponent(d.key)}`;
}

/** The full card for example `d`, or null without one. `then` is the nodes of the line under it. */
export function exampleCard(d, { then = null } = {}) {
  if (!d) return null;
  return h("section.demo-first", { "aria-labelledby": "demo-head" },
    h("div.demo-panel",
      cover({ title: d.title, authors: d.authors || [] }, "lg"),
      h("div.demo-text",
        h("span.chip.demo-tag", "Example"),
        h("h2", { id: "demo-head" }, `Read ${d.title} with a companion that never spoils`),
        h("p", "Mark the last chapter you finished. The cast, places and events appear only as far as you've read."),
        h("a.btn.primary", { href: exampleHref(d) }, icon("book-open"), EXAMPLE_BUTTON))),
    then ? h("p.demo-then", ...then) : null);
}

/** One line for the Library while no book has an index yet: the same example and the same button, smaller. */
export function exampleLine(d) {
  if (!d) return null;
  return h("section.demo-panel.compact", { "aria-label": "Try the companion" },
    cover({ title: d.title, authors: d.authors || [] }, "xs"),
    h("p.demo-line", `While your first index builds, try the companion on ${d.title}.`),
    h("a.btn.small", { href: exampleHref(d) }, EXAMPLE_BUTTON));
}
