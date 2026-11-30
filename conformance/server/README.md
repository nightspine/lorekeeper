# Server-side gating cases (SPEC §7.4, §7.5, §7.6)

What a server that knows the reader's position may send, and what a client may show, outside the index document. Each
file is one case with a `rule`, its inputs and `expect`. `lorekeeper conformance` runs them against `lorekeeper.shown`
(the server's rules); `node tests/js/run_conformance.mjs` runs them against the browser's (`js/chaptershown.js`,
`js/artgate.js`, `js/mentions.js`). Expected outputs were taken from the browser's rules as they stood when the cases
were written; after an intended change, `lorekeeper conformance --update` writes them from the Python module, and the
diff is reviewed line by line.

## Positions

`at` (chapter rules) is one of:

- `"all"`: the reader has finished the book. Nothing is held back.
- `null`: no known position. Every chapter is unread.
- `{"p": f}`: the fraction of the book's words before the reader (0..1). A chapter is reached when the fraction where it
  starts (its words counted back from the end of the book, with `totalWords`) is at most `f` (within 1e-9). Without
  `totalWords` and every chapter's `words`, a fraction cannot place a chapter, so all are unread.
- `{"seq": n}`: the block the reader is at (-1 before the first block). A chapter is reached when its `start` is at most
  `n`. When both `p` and `seq` are given, `seq` decides.

`position` (art rule) is `{"anchor": id}` (the reader's anchor in the book of the set, §3.7 finished mode),
`{"anchor": null}` (before the first anchor), or `"all"` (the book of the set is finished). Turning a block or a word
fraction into an anchor is §3.7's, covered by `conformance/locators/`.

## Rules

**`chapter-names`**: `chapters` in book order, each `{title, start, words?, story, number}` (`number` the book's own
chapter number or null), `totalWords?`, `at`. `expect` is the name each chapter may be sent under: its title when
reached, else `"Chapter N"` by `number`, else `"Section k"`, `k` its place among the story chapters (among all entries,
for one with `story: false`).

**`masked-text`**: the same inputs plus `texts`, text the server did not write (a run's log line). `expect` is each text
with every unread chapter's title replaced by its unread name: case-insensitive, whole words (no letter or digit on
either side), longest title first. A title under 3 characters is left as written in free text, since it cannot be
matched safely (SPEC §7.5); in a structured field (`chapter-names`) it is always replaced.

**`art`**: one book's art set. `book` (series book key, null for a standalone book), `earlier` (the books before it in
the reading order used), `anchors` (that book's anchor ids in order), `position`, `finished` (earlier books finished),
`manifest` (`pictures`, each `{id, kind, from, inherits?}`, and an optional `world` note). `expect`:

- `pictures`: the ids that may be sent, in manifest order. A picture needs a string `id`, `kind` and `from`, and its
  `from` must be an anchor of this book at or before the position (any anchor of it when `"all"`).
- `prompts`: the visible pictures whose drawing text (prompt, figures, fixes and the like) may be sent too: every book
  in its `inherits` (other than `book`) is finished; a picture with no `inherits` in a book with earlier books counts as
  inheriting from all of them.
- `world`: whether the background note may be sent. An inherited note (`inherited: true`) shows once the books it comes
  from (`inherits`, else every earlier book) are finished, and is never compared with this book's anchors; a note of this
  book also needs its `from` reached.

**`mentions-chart`**: `chapters` (`{title, start, story, number}`), `mentions` (the block seq of each time the entry is
named), `seq` (the reader's block; mentions are counted through it). `expect` is `{chapters, current}`: one row
`{n, title, number, count}` per story chapter (`n` its column, 1..) up to the one the position is in, a section that is
not story counted in the column of the story chapter before it (after the last story chapter, only that chapter's own
section counts); `current` `{n, number, count}` for the story chapter being read, else null. Nothing else: no row past
the position and no total of the book's chapters (SPEC §7.5, chapter counts): an implementation whose chart carries a
`total` fails the case. In JS the case checks that the chart draws no column past the last
row even when a reply carries a `total`.
