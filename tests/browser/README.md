# Browser sweeps

`sweep_position.mjs` opens the Reader at 50% with a slow Book Orbit stub (3%) and every interaction that could send a position
before the answer; it fails if any request goes past 3%. Run it against a local server on a library with a series book, its EPUB
and an unfinished earlier book: `node tests/browser/sweep_position.mjs` (see the header for `LK`, `KEY`, `PW`). It needs Playwright
and is not part of CI.
